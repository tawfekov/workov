"""Planner regressions. Use throwaway fleets, real ticket files and local CLI stubs only."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

KIT = Path(__file__).resolve().parents[1]
NODE = subprocess.check_output(["node", "-p", "process.execPath"], text=True).strip() if shutil.which("node") else None


def load(name):
    spec = importlib.util.spec_from_file_location(name, KIT / "wv-bin" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless(NODE and shutil.which("bash") and os.name == "posix", "uses bash installer and executable POSIX stubs")
class InstalledPlanner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        home = Path(tmp.name)
        cls.hub = home / "Workov" / "hub"
        cls.bin = home / "bin"
        cls.bin.mkdir()
        (cls.bin / "node").symlink_to(NODE)
        (cls.bin / "python3").symlink_to(sys.executable)
        for runtime in ("opencode", "claude"):
            stub = cls.bin / runtime
            stub.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
cli = Path(sys.argv[0]).name
if sys.argv[1:] == ['reload']:
    sys.exit(0)
cfg = json.loads(os.getenv('OPENCODE_CONFIG_CONTENT', '{}'))
Path('invocation.json').write_text(json.dumps([cli, sys.argv[1:], cfg]))
if cli == 'opencode' and 'test/error' in sys.argv:
    print(json.dumps(dict(type='error', error=dict(data=dict(message='Provider unavailable')))), end='')
elif cli == 'opencode':
    print(json.dumps(dict(type='text', sessionID='ses_Q1234', part=dict(text='OpenCode response'))))
else:
    print(json.dumps(dict(type='system', subtype='init', session_id='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa')))
    print(json.dumps(dict(type='result', result='Claude response')))
""")
            stub.chmod(0o755)
        cls.env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), WORKOV_HOME=str(cls.hub.parent),
                       PATH=str(cls.bin) + os.pathsep + os.environ["PATH"], OPENCODE_CONFIG_CONTENT='{"agent":{"other":{}}}')
        subprocess.run(["bash", "install.sh", "--hub", str(cls.hub)], env=cls.env, cwd=KIT, check=True,
                       stdout=subprocess.DEVNULL, timeout=240)
        (cls.hub / "job" / "briefs").mkdir(parents=True, exist_ok=True)
        (cls.hub / "job/briefs/012.md").write_text("The request")
        subprocess.run([sys.executable, "-c", """
import runpy
server = runpy.run_path('.claude/scripts/dashboard-server.py')
choose = server['wv_set_planner']
choose.__globals__['wv_model_list'] = lambda: ['test/plan']
assert choose('test/plan')[0] == 200
"""], cwd=cls.hub, env=cls.env, check=True, timeout=30)
        cls.env["PATH"] = str(cls.bin)  # Only the test doubles are reachable.

    def launch(self, *args):
        result = subprocess.run([NODE, ".claude/scripts/plan.cjs", *args], env=self.env, cwd=self.hub,
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        cli, argv, config = json.loads((self.hub / "invocation.json").read_text())
        return cli, argv, config, result.stdout

    def test_dashboard_selection_applies_to_start_and_resume(self):
        for args in (["job/briefs/012.md"], ["--resume", "ses_Q1234", "--answer", "job/briefs/012.md"]):
            cli, argv, cfg, out = self.launch("012-topic", *args)
            self.assertEqual(cli, "opencode")
            self.assertEqual(argv[0], "run")
            self.assertEqual(argv[argv.index("-m") + 1], "test/plan")
            self.assertEqual(argv[argv.index("--format") + 1], "json")
            self.assertEqual(argv[argv.index("--agent") + 1], "wv-planner")
            self.assertIn("other", cfg["agent"])
            agent = cfg["agent"]["wv-planner"]
            self.assertEqual(agent["mode"], "primary")
            self.assertIn("ticket writer", agent["prompt"])
            self.assertNotIn("model: sonnet", agent["prompt"])
            self.assertIn("OpenCode response", out)
            self.assertIn("PLANNER_SESSION ses_Q1234", out)
            if "--resume" in args:
                self.assertEqual(argv[argv.index("--session") + 1], "ses_Q1234")
                self.assertIn("The request", argv[-1])
            else:
                self.assertNotIn("--session", argv)
                self.assertIn("job/briefs/012.md", argv[-1])

    def test_four_digit_ticket_override_and_claude_continuation(self):
        stage = self.hub / "job/stage/1000.json"
        stage.parent.mkdir(parents=True, exist_ok=True)
        stage.write_text(json.dumps({"settings": {"enabled": True, "models": {"planner": {
            "runtime": "claude", "claude": {"model": "opus"}}}}}))
        session = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        for args in (["job/briefs/1000.md"], ["--resume", session]):
            cli, argv, _, out = self.launch("1000-topic", *args)
            self.assertEqual(cli, "claude")
            self.assertEqual(argv[:5], ["-p", "--agent", "wv-planner", "--model", "opus"])
            self.assertIn("Claude response", out)
            self.assertIn("PLANNER_SESSION " + session, out)
            if "--resume" in args:
                self.assertEqual(argv[argv.index("--resume") + 1], session)
        self.assertTrue((self.hub / "job/logs/1000-planner.log").is_file())
        self.assertFalse((self.hub / "job/logs/100-planner.log").exists())

    def test_installed_queue_launches_pico_request_after_dispatch(self):
        # Only stub process discovery and model CLIs. Use the installed scripts and the actual slot DB.
        home = self.hub.parent.parent
        (self.bin / "ps").write_text("#!/bin/sh\nexit 0\n")
        (self.bin / "ps").chmod(0o755)
        env = dict(self.env, OPENCODE_DB=str(home / "empty.db"))
        (home / ".workov/fleets.json").write_text(json.dumps([{"root": str(self.hub), "name": "demo"}]), encoding="utf-8-sig")
        subprocess.run([NODE, "-e", """require('./app/pet/actions').draftTicket(process.argv[1], 'Calendar', 'Keep the API')""",
                        str(self.hub)], cwd=KIT, env=env, check=True)
        self.assertEqual(load("wv-stage").act(self.hub, "013", "dispatch")[0], 200)
        result = subprocess.run([sys.executable, "-I", str(home / ".wv-bin/wv-plan.py")], env=env, cwd=self.hub,
                                text=True, capture_output=True, check=True, timeout=15)
        self.assertIn("starting the writer of 013-calendar", result.stdout)
        output = self.hub / "job/plan-013.out"
        deadline = time.monotonic() + 10
        while "PLANNER_SESSION" not in output.read_text() and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertIn("PLANNER_SESSION ses_Q1234", output.read_text())
        cli, argv, _ = json.loads((self.hub / "invocation.json").read_text())
        self.assertEqual(cli, "opencode")
        self.assertIn("job/briefs/013.md", argv[-1])
        self.assertEqual((self.hub / "job/briefs/013.md").read_text().strip(), "Keep the API")

    def test_opencode_error_event_is_visible_even_without_a_trailing_newline(self):
        res = subprocess.run([NODE, ".claude/scripts/plan.cjs", "012-topic", "job/briefs/012.md", "--model", "test/error"],
                             cwd=self.hub, env=self.env, capture_output=True, timeout=20)
        self.assertNotEqual(res.returncode, 0)
        beat = json.loads((self.hub / "job/status-writer-012.json").read_text())
        self.assertEqual(beat["phase"], "waiting-user")
        self.assertIn("Provider unavailable", beat["note"])

    def test_missing_opencode_stops_with_actionable_heartbeat(self):
        env = dict(self.env, PATH="")
        res = subprocess.run([NODE, ".claude/scripts/plan.cjs", "012-topic", "job/briefs/012.md", "--model", "test/plan"],
                             cwd=self.hub, env=env, capture_output=True, timeout=20)
        self.assertNotEqual(res.returncode, 0)
        beat = json.loads((self.hub / "job/status-writer-012.json").read_text())
        self.assertEqual(beat["phase"], "waiting-user")
        self.assertIn("opencode", beat["note"].lower())
        self.assertIn("PATH", beat["note"])


@unittest.skipUnless(NODE, "Node required for Pico")
class DraftDispatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tickets = self.root / "specs/tickets"
        self.tickets.mkdir(parents=True)
        self.board = self.tickets / "BOARD.md"
        self.board.write_text("| # | Title | Status | Mode | Runs |\n| --- | --- | --- | --- | --- |\n"
                              "| 999 | Previous | done | solo | alongside |\n")
        self.plan = load("wv-plan")
        self.stage = load("wv-stage")
        self.brief = self.root / "job/briefs/1000.md"

    def dispatch(self):
        subprocess.run([NODE, "-e", """require('./app/pet/actions').draftTicket(process.argv[1], 'Calendar', 'Keep the API')""",
                        str(self.root)], cwd=KIT, check=True)
        code, result = self.stage.act(self.root, "1000", "dispatch")
        self.assertEqual((code, result.get("status")), (200, "specifying"), result)

    def pickup(self, *args):
        with mock.patch.object(self.plan.ws, "fleets", return_value=[("demo", str(self.root))]), \
                mock.patch.object(self.plan, "procs", return_value=[]), \
                mock.patch.object(self.plan.ws, "helper_jobs", return_value=set()), \
                mock.patch.object(self.plan.ws, "slots_used", return_value=0), \
                mock.patch.object(self.plan.ws, "pool_cap", return_value=1), \
                mock.patch.object(self.plan.ws, "agent_slot") as reservation, \
                mock.patch.object(self.plan.subprocess, "Popen") as run, \
                mock.patch.object(sys, "argv", ["wv-plan.py", *args]):
            reservation.return_value.__enter__.return_value = True
            self.plan._main()
            if args:
                run.assert_not_called()
                return
            run.assert_called_once()
            reservation.assert_called_once_with(str(self.root), "plan", "1000")
            return run.call_args.args[0]

    def test_dispatch_and_resume_opencode(self):
        self.dispatch()
        self.assertEqual(self.brief.read_text().strip(), "Keep the API")
        self.assertEqual(self.pickup()[2:], ["1000-calendar", "job/briefs/1000.md"])
        job = self.root / "job"
        beat = job / "status-writer-1000.json"
        beat.write_text(json.dumps({"phase": "waiting-user", "note": "Which date?"}))
        os.utime(beat, (1, 1))
        (job / "logs").mkdir(exist_ok=True)
        (job / "logs/1000-planner.log").write_text("[12:00:00] planner exited 0 · heartbeat waiting-user · resume with --resume ses_Q1234\n", encoding="utf-8")
        (self.tickets / "1000-calendar/user-decision.md").write_text("## Instructions\nMonday")
        self.assertEqual(self.pickup()[2:], ["1000-calendar", "--resume", "ses_Q1234", "--answer", "job/briefs/1000-answers.md"])
        self.assertIn("Monday", (job / "briefs/1000-answers.md").read_text())

    def test_legacy_recovery_is_scoped_and_only_writes_on_launch(self):
        self.dispatch()
        self.brief.unlink(missing_ok=True)
        rd = self.tickets / "1000-calendar/rd.md"
        original = rd.read_text()
        rd.write_text(original.replace("# 1000:", "# 100:"))
        ticket, = self.plan.tickets(str(self.root))
        self.assertEqual(self.plan.state_of(ticket, set()), "no brief")
        rd.write_text(original + "\n## Unrelated\nDo not include this.")
        self.pickup("--status")
        self.pickup("--dry")
        self.assertFalse(self.brief.exists())
        self.assertEqual(self.pickup()[2:], ["1000-calendar", "job/briefs/1000.md"])
        self.assertEqual(self.brief.read_text().strip(), "Keep the API")

    def test_manual_queue_uses_exact_heartbeat_and_honors_capacity(self):
        q = load("wv-plan-queue")
        q.QUEUE, q.DONE, q.LOCK = [self.root / name for name in ("queue", "done", "lock")]
        row = {"root": str(self.root), "ticket": "1000-calendar", "brief": "job/briefs/1000.md"}
        q.QUEUE.write_text(json.dumps([row]), encoding="utf-8-sig")
        (self.root / "job").mkdir()
        (self.root / "job/status-writer-100.json").write_text('{"phase":"waiting-user"}')
        (self.root / "job/status-writer-1000.json").write_text('{"phase":"done"}', encoding="utf-8-sig")
        with mock.patch.object(q.ss, "agent_slot") as slot, mock.patch.object(q.time, "sleep") as sleep, \
                mock.patch.object(q.subprocess, "run") as run:
            slot.return_value.__enter__.side_effect = [False, True]
            run.return_value.returncode = 0
            self.assertEqual(q.main(), 0)
            sleep.assert_any_call(60)
            slot.assert_called_with(str(self.root), "plan", "1000")
            run.assert_called_once()
            self.assertEqual(json.loads(q.DONE.read_text())[0]["phase"], "done")
