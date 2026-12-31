"""The runtime preview is a pure decision over already layered settings."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wv-bin"))
try:
    from wv_runtime.policy import describe, resolve_run, validate_edit, validate_profile
finally:
    sys.path.pop(0)


def single(runtime):
    return {"mode": "single", "runtime": runtime}


def worker(**choices):
    return {"effective": {"models": {"worker": choices}}, "sources": {}}


class RuntimePolicy(unittest.TestCase):
    def blocked(self, decision, code):
        self.assertEqual([b["code"] for b in decision["blockers"]], [code], decision)
        self.assertTrue(decision["blockers"][0]["message"])

    def test_all_profiles_preview_real_roles_without_claiming_qualification(self):
        models = {"codex": "gpt-x", "claude": "opus", "opencode": "test/model:free",
                  "antigravity-cli": "cli-id", "antigravity-app": "app-id"}
        catalog = describe()
        self.assertEqual(set(catalog["runtimes"]), set(models))
        for runtime, model in models.items():
            self.assertFalse(catalog["runtimes"][runtime]["qualified"])
            for role in ("planner", "designer", "router", "worker", "teammate", "tester", "reproducer",
                         "reviewer", "checker", "merger", "watchdog", "fix", "helper", "delegate"):
                with self.subTest(runtime=runtime, role=role):
                    self.assertIn(role, catalog["roles"])
                    resolved = {"effective": {"models": {role: {runtime: {"model": model}}}},
                                "sources": {f"models.{role}.{runtime}.model": "global"}}
                    decision = resolve_run(resolved, role, single(runtime))
                    self.assertEqual(decision, {"role": role, "runtime": runtime, "runtimeSource": "hub-profile",
                                                "model": model, "modelSource": "global", "blockers": []})

    def test_dormant_project_override_and_unselected_models_are_untouched(self):
        resolved = worker(runtime="opencode", opencode={"model": "test/other"}, codex={"model": "default"})
        resolved["sources"] = {"models.worker.runtime": "project", "models.worker.codex.model": "global"}
        before = copy.deepcopy(resolved)
        decision = resolve_run(resolved, "worker", single("codex"))
        self.assertEqual(decision["dormant"], [{"runtime": "opencode", "runtimeSource": "project"}])
        self.assertEqual((decision["runtime"], decision["model"]), ("codex", "default"))
        self.assertEqual((decision["runtimeSource"], decision["modelSource"]), ("hub-profile", "global"))
        self.assertEqual(resolved, before)
        self.assertEqual(resolve_run(resolved, "worker", {"mode": "custom"})["model"], "test/other")

    def test_custom_legacy_alias_preserves_sources_and_never_selects_app(self):
        resolved = worker(runtime="gemini", gemini={"model": "cli-custom"})
        resolved["sources"] = {"models.worker.runtime": "global", "models.worker.gemini.model": "ticket"}
        for profile in (None, {"mode": "custom"}):
            decision = resolve_run(resolved, "worker", profile)
            self.assertEqual((decision["runtime"], decision["runtimeSource"]), ("antigravity-cli", "global"))
            self.assertEqual((decision["model"], decision["modelSource"]), ("cli-custom", "ticket"))
        self.assertEqual(resolve_run(resolved, "worker", single("gemini"))["runtime"], "antigravity-cli")
        self.assertEqual(resolve_run(resolved, "worker", single("antigravity-app"))["model"], "default")
        self.assertEqual(resolved["effective"]["models"]["worker"]["runtime"], "gemini")

    def test_canonical_and_legacy_models_respect_layer_priority(self):
        resolved = worker(runtime="antigravity-cli", gemini={"model": "legacy"}, **{"antigravity-cli": {"model": "new"}})
        resolved["sources"]["models.worker.antigravity-cli.model"] = "global"
        for source, expected in (("kit", "new"), ("global", "new"), ("ticket", "legacy")):
            resolved["sources"]["models.worker.gemini.model"] = source
            self.assertEqual(resolve_run(resolved, "worker", None)["model"], expected)

    def test_custom_defaults_only_when_choice_absent(self):
        for role in ("planner", "designer"):
            result = resolve_run(worker(), role, None)
            self.assertEqual((result["runtime"], result["model"]), ("claude", "sonnet"))
        self.assertEqual(resolve_run(worker(opencode={"model": "a/b"}), "worker", None)["runtime"], "opencode")
        self.assertEqual(resolve_run(worker(), "reviewer", single("codex"))["model"], "default")

    def test_unconfigured_and_invalid_profiles_block_even_with_valid_legacy_settings(self):
        resolved = worker(runtime="codex")
        self.blocked(resolve_run(resolved, "worker", {"mode": "unconfigured"}), "unconfigured")
        for bad in (False, [], {}, {"mode": "other"}, {"mode": "custom", "runtime": "codex"}):
            with self.subTest(profile=bad):
                with self.assertRaises(ValueError):
                    validate_profile(bad)
                self.blocked(resolve_run(resolved, "worker", bad), "invalid_profile")
        with self.assertRaises(ValueError):
            validate_profile(None)

    def test_bad_runtime_is_never_an_implicit_choice(self):
        for value in (None, "", False, [], {}, "unknown", "agy", "CODEX"):
            with self.subTest(value=value):
                self.blocked(resolve_run(worker(), "worker", single(value)), "unknown_runtime")
                self.blocked(resolve_run(worker(runtime=value), "worker", None), "unknown_runtime")
                self.blocked(resolve_run(worker(runtime=value), "worker", single("codex")), "unknown_runtime")

    def test_unknown_roles_and_malformed_settings(self):
        for role in (None, [], "worker.test", "nobody"):
            self.blocked(resolve_run(worker(), role, single("codex")), "unknown_role")
        for bad in (None, {}, {"effective": {"models": False}}, {"effective": {"models": {"worker": []}}}):
            self.blocked(resolve_run(bad, "worker", single("codex")), "invalid_settings")

    def test_opencode_requires_explicit_provider_and_model(self):
        resolved = worker(runtime="claude", claude={"model": "opus"}, opencode={"fallbacks": ["test/other"]})
        decision = resolve_run(resolved, "worker", single("opencode"))
        self.blocked(decision, "missing_model")
        self.assertEqual(decision["runtime"], "opencode")
        self.assertIsNone(decision["model"])
        for model in ("no-provider", "provider/", "/bare", "a//b", "p/../x", "p/m\n", "--p/model"):
            bad = worker(runtime="opencode", opencode={"model": model})
            self.blocked(resolve_run(bad, "worker", None), "invalid_model")

    def test_custom_shows_explicit_opencode_alternatives_without_switching(self):
        resolved = worker(runtime="opencode", opencode={"model": "a/primary", "fallbacks": ["b/other"]})
        resolved["sources"]["models.worker.opencode.fallbacks"] = "global"
        decision = resolve_run(resolved, "worker", None)
        self.assertEqual((decision["model"], decision["fallbacks"]), ("a/primary", ["b/other"]))
        self.assertEqual(decision["fallbacksSource"], "global")
        self.assertNotIn("fallbacks", resolve_run(resolved, "worker", single("codex")))
        resolved["effective"]["models"]["worker"]["opencode"]["fallbacks"] = ["--bad"]
        self.blocked(resolve_run(resolved, "worker", None), "invalid_model")

    def test_invalid_explicit_models_never_use_a_default(self):
        for runtime in describe()["runtimes"]:
            for value in (None, "", False, [], {}, "bad model", "--flag", "a\n", "a" * 122):
                with self.subTest(runtime=runtime, value=value):
                    resolved = worker(**{runtime: {"model": value}})
                    self.blocked(resolve_run(resolved, "worker", single(runtime)), "invalid_model")
        self.blocked(resolve_run(worker(codex={"model": "some/provider"}), "worker", single("codex")), "invalid_model")
        self.blocked(resolve_run(worker(codex=[]), "worker", single("codex")), "invalid_model")

    def test_unsupported_capability_never_changes_runtime(self):
        profile = single("antigravity-app")
        result = resolve_run(worker(runtime="codex"), "worker", profile, required=["unattended"])
        self.blocked(result, "missing_capability")
        self.assertEqual(result["runtime"], "antigravity-app")
        self.assertIn("unattended", result["blockers"][0]["message"])

    def test_edit_validation_checks_new_choices_and_permits_removals(self):
        profile = single("codex")
        validate_edit({"worker": {"runtime": "codex", "codex": {"model": "gpt-x"}}}, profile)
        validate_edit({"worker": {"runtime": None, "opencode": {"model": None}}}, profile)
        validate_edit({"worker": {"runtime": "gemini"}}, single("antigravity-cli"))
        validate_edit({"worker": {"runtime": "opencode"}}, None)
        for change in ({"runtime": "opencode"}, {"opencode": {"model": "other/id"}}, {"delegateCli": "claude"},
                       {"runtime": []}, {"codex": {"model": "bad model"}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_edit({"worker": change}, profile)


if __name__ == "__main__":
    unittest.main()
