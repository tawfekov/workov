"""Regression tests of the shipped installation, using only disposable model CLIs."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.runtime_fixture import KIT, RuntimeFixture, assert_only


@unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("node"),
                     "requires the Bash installer and POSIX stubs")
class InstalledRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.fx = RuntimeFixture(Path(tmp.name))
        cls.fx.install()
        cls.install_calls = cls.fx.calls()

    def setUp(self):
        self.fx.trace.unlink(missing_ok=True)
        # A previous poll can leave a model cache and a connected account.
        # Require every case to exercise the installed cold-start path.
        (self.fx.hub / "job/provider-models.json").unlink(missing_ok=True)
        (Path(self.fx.env["XDG_DATA_HOME"]) / "opencode/auth.json").unlink(missing_ok=True)

    def test_install_never_launches_a_provider(self):
        self.assertEqual(self.install_calls, [])
        config = self.fx.hub / "specs/worker-fleet.config.json"
        self.assertNotIn("runtimeProfile", json.loads(config.read_text(encoding="utf-8")))
        self.assertEqual(self.fx.run("git", "status", "--porcelain", cwd=self.fx.source).stdout, "")
        self.assertEqual(self.fx.run("git", "remote", "get-url", "origin").stdout.strip(), str(self.fx.origin))
        registry = json.loads((self.fx.home / ".workov/fleets.json").read_text(encoding="utf-8"))
        self.assertEqual([row["root"] for row in registry], [str(self.fx.project)])

    def test_preview_install_starts_unconfigured_and_preserves_a_saved_profile(self):
        with tempfile.TemporaryDirectory() as home:
            fx = RuntimeFixture(Path(home))
            fx.env["WORKOV_RUNTIME_PREVIEW"] = "1"
            install = ("bash", "install.sh", "--hub", fx.hub)
            fx.run(*install, cwd=KIT, timeout=240)
            cfg = fx.hub / "specs/worker-fleet.config.json"
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(data["runtimeProfile"], {"mode": "unconfigured"})
            data["runtimeProfile"] = {"mode": "single", "runtime": "codex"}
            cfg.write_text(json.dumps(data), encoding="utf-8-sig")
            before = cfg.read_bytes()
            fx.run(*install, cwd=KIT, timeout=240)
            self.assertEqual(cfg.read_bytes(), before)
            self.assertEqual(fx.calls(), [])

    def test_dashboard_poll_does_not_move_credentials_or_reload(self):
        auth = Path(self.fx.env["XDG_DATA_HOME"]) / "opencode/auth.json"
        config = Path(self.fx.env["XDG_CONFIG_HOME"]) / "opencode/opencode.jsonc"
        auth.parent.mkdir(parents=True, exist_ok=True)
        original = json.dumps({"fixture": {"type": "api", "key": "synthetic-only"}})
        auth.write_text(original, encoding="utf-8")
        result = self.fx.poll()
        self.assertEqual(result["project"], "shop")
        self.assertIn("fixture", result["connected"])
        self.assertIn(["read", "auth.json"], result["access"])
        self.assertFalse([entry for entry in result["access"] if entry[0] == "write"])
        self.assertEqual(auth.read_text(encoding="utf-8"), original)
        self.assertFalse(config.exists())
        self.assertNotIn("reload", [call["verb"] for call in self.fx.calls()])

    def test_opencode_planner(self):
        self.fx.configure("opencode", "test/plan")
        self.fx.dispatch()
        self.assertEqual(self.fx.calls(), [])
        result = self.fx.plan()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PLANNER_SESSION ses_fixture", result.stdout)
        self.assertEqual(self.fx.calls(), [dict(cli="opencode", verb="run", agent="wv-planner", model="test/plan")])

    def test_preview_polling_only_discovers_the_selected_runtime(self):
        config = self.fx.hub / "specs/worker-fleet.config.json"
        self.addCleanup(config.write_bytes, config.read_bytes())
        data = json.loads(config.read_text(encoding="utf-8"))
        with mock.patch.dict(self.fx.env, WORKOV_RUNTIME_PREVIEW="1"):
            for runtime, allowed in (("codex", {"codex"}), ("claude", {"claude"}),
                                     ("opencode", {"opencode"}), ("antigravity-cli", {"agy"}),
                                     ("antigravity-app", set()), ("unknown", set()), (None, set())):
                with self.subTest(runtime=runtime):
                    self.fx.trace.unlink(missing_ok=True)
                    data["runtimeProfile"] = ({"mode": "single", "runtime": runtime} if runtime
                                              else {"mode": "unconfigured"})
                    config.write_text(json.dumps(data), encoding="utf-8")
                    result = self.fx.poll()
                    self.assertEqual({call["cli"] for call in self.fx.calls()}, allowed)
                    if runtime != "opencode":
                        self.assertEqual(result["connected"], [])
                        self.assertFalse(any(name in ("opencode.jsonc", "auth.json") for _, name in result["access"]))
                    if runtime != "codex":
                        self.assertNotIn(["read", "models_cache.json"], result["access"])

    def test_unsupported_planner_never_falls_back(self):
        config = self.fx.hub / "specs/worker-fleet.config.json"
        self.addCleanup(config.write_bytes, config.read_bytes())
        self.fx.configure("codex", "default")
        for extra in ([], ["--model", "sonnet"], ["--model", "test/plan"]):
            with self.subTest(extra=extra):
                result = self.fx.plan(*extra)
                self.assertEqual(self.fx.calls(), [])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Unsupported planner runtime: codex", result.stderr)
                beat = self.fx.project / "job/status-writer-012.json"
                heartbeat = json.loads(beat.read_text(encoding="utf-8"))
                self.assertEqual(heartbeat["phase"], "waiting-user")
                self.assertEqual(heartbeat["note"], result.stderr.strip())

    def test_trace_detects_an_extra_launch_and_a_silent_skip(self):
        with self.assertRaises(AssertionError):
            assert_only(self.fx.calls(), "opencode")
        self.fx.run("opencode", "models")
        assert_only(self.fx.calls(), "opencode")
        self.assertEqual(self.fx.run("claude", "auth", "status", check=False).returncode, 86)
        with self.assertRaisesRegex(AssertionError, "claude"):
            assert_only(self.fx.calls(), "opencode")

    def test_installed_design_hook_waits_for_owner_review(self):
        self.fx.configure("opencode", "test/design")
        ticket = self.fx.project / "specs/tickets/013-retry"
        ticket.mkdir()
        (ticket / "rd.md").write_text("# Retry\n\n**Mockup:** required\n", encoding="utf-8")
        with (ticket.parent / "BOARD.md").open("a", encoding="utf-8") as board:
            board.write("\n| 013 | Retry | designing | solo | alongside |\n")
        # Remain in the hub process until the real asynchronous callback records the outcome.
        design = self.fx.dashboard("""
code, body = server["wv_stage_action"]("013", {"op":"design", "project":"shop"})
assert code == 200 and not body.get("queued"), body
root = Path(os.environ["WORKOV_HOME"]) / "fleets/shop"
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    design = server["wv_stage_mod"]().load_sf(root, "013")["design"]
    if design["state"] != "running":
        break
    time.sleep(.05)
print(json.dumps(design))
""")
        self.assertEqual(design["state"], "review")
        self.assertTrue((ticket / "mockup.html").is_file())
        self.assertEqual(self.fx.calls(), [dict(cli="opencode", verb="run", agent="wv-designer", model="test/design")])

    def test_only_selected_stub_is_available(self):
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, OPENAI_API_KEY="sentinel", WV_STAGE_FAKE="1"):
                fx = RuntimeFixture(Path(home), only="codex")
            self.assertNotIn("OPENAI_API_KEY", fx.env)
            self.assertNotIn("WV_STAGE_FAKE", fx.env)
            self.assertEqual(shutil.which("codex", path=fx.env["PATH"]), str(fx.bin / "codex"))
            for cli in ("claude", "opencode", "agy"):
                self.assertIsNone(shutil.which(cli, path=fx.env["PATH"]))
            fx.run("node", "-e", """
const assert = require("node:assert/strict")
const { spawnSync } = require("node:child_process")
assert.throws(() => spawnSync("/bin/echo", ["escape"]), /outside fixture/)
assert.throws(() => spawnSync("echo", [], {env:{PATH:"/bin"}}), /outside fixture/)
assert.throws(() => require.resolve("@anthropic-ai/claude-agent-sdk"), {code:"MODULE_NOT_FOUND"})
assert.throws(() => require.resolve("@opencode-ai/sdk"), {code:"MODULE_NOT_FOUND"})
""", cwd=fx.home)
