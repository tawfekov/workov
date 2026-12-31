"""One installed policy preview for shell, Node and the dashboard."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests.test_ended_workers import ds

KIT = Path(__file__).resolve().parents[1]
SINGLE = {"mode": "single", "runtime": "codex"}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8-sig")


class RuntimeCLI(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.hub, self.project = self.home / "Hub", self.home / "Shop"
        self.env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR") if k in os.environ}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home), WORKOV_RUNTIME_PREVIEW="1")
        self.config = self.hub / "specs/worker-fleet.config.json"
        self.projects = self.hub / "specs/projects.json"
        self.stage = self.project / "job/stage/1000.json"
        self.registry = self.home / ".workov/fleets.json"
        save(self.home / ".workov/hub.json", {"root": str(self.hub)})
        save(self.registry, [{"name": "Shop", "root": str(self.project)}])
        save(self.config, {"runtimeProfile": SINGLE, "secrets": {"key": "do-not-export"},
                           "models": {"router": {"codex": {"model": "hub-model"}}}})
        settings = {"models": {"router": {"codex": {"model": "illegal"}},
                               "worker": {"runtime": "opencode", "opencode": {"model": "test/other"}}}}
        save(self.projects, {"projects": [{"name": "Shop", "root": str(self.project), "fleet": {"settings": settings}}]})
        save(self.stage, {"settings": {"models": {"worker": {"codex": {"model": "ticket-model"}}}}})
        self.cli = self.home / ".wv-bin/wv-runtime.py"
        self.run_tool(sys.executable, "-I", KIT / "patches/install-files.py", "runtime", self.hub, "0")

    def run_tool(self, *args, data="", ok=True):
        p = subprocess.run(args, cwd=self.project, env=self.env, input=data, text=True,
                           timeout=15, capture_output=True)
        self.assertEqual(p.returncode == 0, ok, (p.returncode, p.stdout, p.stderr))
        self.assertNotIn("Traceback", p.stderr)
        self.assertNotIn("do-not-export", p.stdout + p.stderr)
        return p.stdout

    def request(self, role="worker", ok=True, **extra):
        data = {"role": role, "project": "Shop", "ticket": "1000", **extra}
        text = self.run_tool(sys.executable, "-I", self.cli, "resolve", data=json.dumps(data), ok=ok)
        return json.loads(text)

    def test_isolated_install_manifest_and_layered_resolution(self):
        manifest = json.loads((self.home / ".workov/runtime-files.json").read_text())
        for component in ("wv-runtime.py", "wv_runtime/__init__.py", "wv_runtime/policy.py"):
            self.assertIn(".wv-bin/" + component, manifest)
        # Neither cwd nor PYTHONPATH may shadow the installed policy.
        save(self.project / "wv_runtime/__init__.py", {})
        (self.project / "wv_runtime/policy.py").write_text("raise Exception('wrong resolver')")
        self.env["PYTHONPATH"] = str(self.project)
        catalog = json.loads(self.run_tool(sys.executable, "-I", self.cli, "describe"))
        self.assertEqual(len(catalog["runtimes"]), 5)
        decision = self.request()
        self.assertTrue(decision["preview"])
        self.assertEqual((decision["runtime"], decision["model"], decision["modelSource"]),
                         ("codex", "ticket-model", "ticket"))
        self.assertEqual(decision["dormant"][0]["runtimeSource"], "project")
        self.assertEqual(self.request("router")["model"], "hub-model")
        self.assertEqual(self.request(profile={"mode": "custom"})["runtime"], "opencode")
        self.assertEqual(self.request()["runtime"], "codex")

    def test_existing_hub_defaults_to_custom_and_strict_errors_do_not_fall_back(self):
        save(self.config, {})
        self.assertEqual(self.request()["runtime"], "opencode")
        for value in (None, {}, {"mode": "single", "runtime": "made-up"}):
            save(self.config, {"runtimeProfile": value})
            self.assertTrue(self.request(ok=False)["blockers"])
        save(self.config, {"runtimeProfile": {"mode": "unconfigured"}})
        self.assertTrue(self.request(ok=False)["blockers"])
        save(self.config, {"runtimeProfile": SINGLE})
        for f in (self.config, self.projects, self.stage, self.registry, self.home / ".workov/hub.json"):
            with self.subTest(path=f):
                before = f.read_bytes()
                f.write_text("{", encoding="utf-8")
                self.assertEqual(self.request(ok=False)["blockers"][0]["code"], "invalid_settings")
                f.write_bytes(before)

    def test_invalid_inputs_and_disabled_preview(self):
        for request in ("{", "null", "[]", '{"role": "worker", "base": "/tmp"}'):
            out = self.run_tool(sys.executable, "-I", self.cli, "resolve", data=request, ok=False)
            self.assertEqual(json.loads(out)["blockers"][0]["code"], "invalid_request")
        for kwargs in ({"ticket": "../1000"}, {"project": "Missing"}, {"role": "bogus"},
                       {"required": ["unavailable"]}, {"required": "tools"}):
            self.assertTrue(self.request(ok=False, **kwargs)["blockers"])
        del self.env["WORKOV_RUNTIME_PREVIEW"]
        self.assertEqual(self.request(ok=False)["blockers"][0]["code"], "preview_disabled")

    def test_registered_folder_matches_old_display_name_without_ambiguity(self):
        projects = json.loads(self.projects.read_text(encoding="utf-8-sig"))
        row = projects["projects"][0]
        row["name"] = "Old Shop"
        save(self.projects, projects)
        custom = {"mode": "custom"}
        self.assertEqual(self.request(project=str(self.project), profile=custom)["model"], "test/other")
        save(self.registry, [{"root": str(self.project)}])
        self.assertEqual(self.request(profile=custom)["model"], "test/other")
        for extra in ({"name": "Shop", "root": str(self.hub)}, dict(row)):
            save(self.projects, {"projects": [row, extra]})
            self.assertEqual(self.request(ok=False)["blockers"][0]["code"], "invalid_settings")

    def test_malformed_canonical_cli_model_cannot_revert_to_legacy_kit_model(self):
        for bad in (None, [], False, "bad"):
            save(self.config, {"models": {"worker": {"antigravity-cli": bad}}})
            result = self.request(profile={"mode": "single", "runtime": "antigravity-cli"}, ok=False)
            self.assertEqual(result["blockers"][0]["code"], "invalid_model")

    def test_clearing_an_absent_runtime_does_not_create_an_invalid_override(self):
        save(self.stage, {})
        self.run_tool(sys.executable, "-I", self.cli.with_name("wv-settings.py"), "set", "--hub", self.hub,
                      "--scope", "ticket", "--base", self.project, "--ticket", "1000", "--enabled", "true",
                      "--values", json.dumps({"models": {"worker": {"runtime": None}}}))
        self.assertEqual(self.request()["runtime"], "codex")

    @unittest.skipUnless(os.name == "posix" and shutil.which("node"), "requires POSIX stubs and Node")
    def test_node_skips_inactive_python_alias_but_honors_real_blockers(self):
        node = subprocess.check_output(["node", "-p", "process.execPath"], text=True).strip()
        tools = self.home / "bin"
        tools.mkdir()
        self.env["PATH"] = str(tools)
        alias = tools / "python3"
        alias.write_text("#!/bin/sh\nexit 1\n")
        alias.chmod(0o755)
        (tools / "python").symlink_to(sys.executable)
        helper = KIT / "overlay/.claude/scripts/wv-settings.cjs"
        code = 'console.log(JSON.stringify(require(process.argv[1]).runtimeDecision("worker", {ticket:"1000"})))'
        self.assertEqual(json.loads(self.run_tool(node, "-e", code, helper)), self.request())
        alias.write_text('#!/bin/sh\necho \'{"preview":true,"blockers":[{"code":"blocked"}]}\'\nexit 1\n')
        self.assertEqual(json.loads(self.run_tool(node, "-e", code, helper))["blockers"][0]["code"], "blocked")

    @unittest.skipUnless(shutil.which("node"), "Node unavailable")
    def test_node_dashboard_and_shell_agree_and_never_discover_providers(self):
        helper = KIT / "overlay/.claude/scripts/wv-settings.cjs"
        code = 'console.log(JSON.stringify(require(process.argv[1]).runtimeDecision("worker", {ticket:"1000"})))'
        expected = self.request()
        node = subprocess.check_output(["node", "-p", "process.execPath"], text=True).strip()
        self.assertEqual(json.loads(self.run_tool(node, "-e", code, helper)), expected)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(Path, "home", return_value=self.home), \
                mock.patch.object(ds, "wv_model_list", side_effect=AssertionError("unexpected discovery")):
            status, body = ds.wv_runtime_preview({"role": "worker", "ticket": "1000", "project": "Shop"})
            self.assertEqual(status, 200)
            self.assertEqual(body, expected)
            del os.environ["WORKOV_RUNTIME_PREVIEW"]
            self.assertEqual(ds.wv_runtime_preview({"role": "worker"})[0], 404)

    def test_conflicting_model_edit_does_not_change_ticket(self):
        before = self.stage.read_bytes()
        args = [sys.executable, "-I", self.cli.with_name("wv-settings.py"), "set", "--hub", self.hub,
                "--scope", "ticket", "--base", self.project, "--ticket", "1000", "--values"]
        self.run_tool(*args, json.dumps({"models": {"worker": {"runtime": "claude"}}}), ok=False)
        self.assertEqual(self.stage.read_bytes(), before)
        self.run_tool(*args, json.dumps({"models": {"worker": {"codex": {"model": "new"}}}}))
        self.assertEqual(self.request()["model"], "new")


if __name__ == "__main__":
    unittest.main()
