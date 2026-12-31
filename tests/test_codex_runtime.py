"""Tests of the Codex runtime (your ChatGPT plan): wv-dispatch.py, wv-codex.py, wv-settings.py, telemetry.py and the dashboard server.
python -m unittest tests.test_codex_runtime. No network, no model, no real Codex: `codex` is a stub and every folder is a temporary one."""
import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import test_claude_runtime
from tests.test_claude_runtime import BIN, CFG, DISPATCH, KIT, cfg_of, git_bash, load, make_fleet

SETTINGS = load("wv_settings_cx", "wv-settings.py")
SESSIONS = load("wv_sessions_cx", "wv-sessions.py")
SERVER = KIT / "hub-files" / ".claude" / "scripts" / "dashboard-server.py"
SID = "0199a213-81c0-7800-8aa1-bbab2a035a53"
PROMPT = "Build ticket 012 solo. Project folder (work only inside it): %s. Ticket folder path: specs/tickets/012-x."

# a stand-in for `codex exec --json ... -`: it logs its arguments and prompt, then answers like the real one
STUB = '''import json, os, sys
if "resume" in sys.argv and os.environ.get("REJECT_RESUME"):
    print(json.dumps({"type": "error", "message": "Unknown session"}))
    sys.exit(1)
prompt = sys.stdin.buffer.read().decode("utf-8")
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": sys.argv[1:], "prompt": prompt}) + "\\n")
say = lambda **k: print(json.dumps(k, separators=(",", ":")), flush=True)
say(type="thread.started", thread_id="%s")
say(type="turn.started")
if "resume" in sys.argv and os.environ.get("FAIL_RESUME"):
    say(type="turn.failed", error={"message": "No response"})
    sys.exit(0)  # even a wrapper that exits zero must not acknowledge an incomplete turn
if os.environ.get("STUB_FAIL"):
    say(type="turn.failed", error={"message": "You have hit your usage limit."})
    sys.exit(1)
if os.environ.get("STUB_INBOX") and "resume" not in sys.argv:
    with open(os.environ["STUB_INBOX"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"id": "aa", "text": "use the blue one"}) + "\\n" + json.dumps({"id": "bb", "text": "dropped"}) + "\\n")
say(type="item.completed", item={"id": "i1", "type": "agent_message", "text": "done"})
say(type="turn.completed", usage={"input_tokens": 1, "cached_input_tokens": 0, "output_tokens": 1})
''' % SID


def server(root, **extra):
    """The Codex functions of the shipped dashboard server, without starting it."""
    src = SERVER.read_text(encoding="utf-8")
    want = lambda n: (isinstance(n, ast.FunctionDef) and ("codex" in n.name or n.name in ("wv_role_runtime", "wv_newest_run", "wv_worker_state"))) or (  # noqa: E731
        isinstance(n, ast.Assign) and any("codex" in getattr(t, "id", "").lower() for t in n.targets))
    ns = {"re": re, "json": json, "os": os, "time": time, "subprocess": subprocess, "Path": Path, "WV_NOWIN": 0, "_wv_keep": lambda s, n: s[:n], "_wv_clip": lambda s, n: s[:n],
          "wv_config_path": lambda: root / "specs" / "worker-fleet.config.json", "wv_atomic_write": lambda p, t: Path(p).write_text(t, encoding="utf-8")}
    exec(compile(ast.Module([n for n in ast.parse(src).body if want(n)], []), str(SERVER), "exec"), ns)
    ns.update(extra)
    return ns


class Dispatcher(unittest.TestCase):
    def cfg(self, model=None):
        return {"models": {"worker": {"runtime": "codex", **({"codex": {"model": model}} if model else {})}}}

    def test_runtime_and_model(self):
        with tempfile.TemporaryDirectory() as d:
            for given, want in (("gpt-x.1", "gpt-x.1"), (None, "default"), ("bad model;rm", "default")):
                self.assertEqual(DISPATCH.worker_runtime(d, "001-x", self.cfg(given)), ("codex", want))

    def test_the_command_keeps_the_sandbox_on(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".git").mkdir()
            cmd = DISPATCH.codex_command(d, "C:/wt", "default")
            self.assertEqual(cmd[cmd.index("--sandbox") + 1], "workspace-write")
            self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", cmd)
            self.assertNotIn("-m", cmd)
            roots = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--add-dir"]
            self.assertIn(str(Path(d)), roots)
            self.assertIn(str(Path(d) / ".git"), roots, "without it a commit in the worktree is refused")
            self.assertEqual(DISPATCH.codex_command(d, "C:/wt", "gpt-x")[-2:], ["-m", "gpt-x"])

    def test_a_claude_limit_does_not_hold_a_worker_moved_to_codex(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "specs" / "tickets"
            (t / "012-x").mkdir(parents=True)
            (t / "BOARD.md").write_text("| 012 | X | ready | solo | now |\n", encoding="utf-8")
            with mock.patch.object(DISPATCH, "claude_limit_until", lambda b, n: time.time() + 999), mock.patch.object(DISPATCH, "mockup_missing", lambda r, n: False), \
                    mock.patch.object(DISPATCH.ws, "live", lambda *a: []):
                for runtime, want in (("codex", [("012", "012-x")]), ("claude", [])):
                    with mock.patch.object(DISPATCH, "worker_runtime", lambda b, s, c, r=runtime: (r, "")):
                        self.assertEqual(DISPATCH.due(d, 1), want)


class TicketWorktree(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"))
        self.enterContext(mock.patch.object(Path, "home", return_value=self.home))
        self.enterContext(mock.patch.object(DISPATCH, "hub_cfg", return_value={"models": {"worker": {"runtime": "codex"}}}))
        self.root = self.home / "shop"
        self.root.mkdir()
        self.git("init", "-b", "main")
        self.git("-c", "user.name=Test", "-c", "user.email=a@example.invalid", "commit", "--allow-empty", "-m", "base")
        self.wt = DISPATCH.ticket_wt(self.root, "012-x")
        self.brief = self.root / "job/briefs/012-worker.md"
        self.brief.parent.mkdir(parents=True)
        self.brief.write_text('Secret "quotes" & %PATH%', encoding="utf-8")
        self.board = self.root / "specs/tickets/BOARD.md"
        self.board.parent.mkdir(parents=True)
        self.board.write_text("| 012 | X | ready | solo | now |\n", encoding="utf-8")
        self.ledger = self.root / "job/router-state.json"
        self.prompt = self.root / "job/inbox/012-prompt.txt"

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def launch(self, num="012"):
        # Exercise the real Git and dispatcher paths. Intercept only worker launches.
        popen = subprocess.Popen
        workers = []

        def capture(cmd, **kw):
            if cmd[0] == "git":
                return popen(cmd, **kw)
            self.assertTrue(Path(kw["cwd"]).samefile(kw["env"]["PWD"]))
            workers.append((cmd, kw["cwd"]))

        with mock.patch.object(subprocess, "Popen", capture):
            started = DISPATCH.launch(str(self.root), "shop", num, num + "-x", False)
        self.assertEqual(started, bool(workers))
        return workers

    def assert_refused(self):
        for runtime in ("codex", "claude", "gemini"):
            with self.subTest(runtime=runtime), mock.patch.object(DISPATCH, "hub_cfg", return_value={"models": {"worker": {"runtime": runtime}}}), \
                    mock.patch.object(DISPATCH, "apply_permissions") as permissions, mock.patch.object(DISPATCH, "reset_heartbeat") as heartbeat:
                self.assertEqual(self.launch(), [])
                permissions.assert_not_called()
                heartbeat.assert_not_called()
                self.assertTrue(self.brief.exists())
                self.assertFalse(self.prompt.exists())
                self.assertFalse(self.ledger.exists())
                self.assertFalse((self.root / "job/logs").exists())
                self.assertIn("| ready |", self.board.read_text(encoding="utf-8"))

    def test_missing_registered_checkout_is_refused(self):
        self.git("worktree", "add", "-b", "feat/012-x", str(self.wt))
        shutil.rmtree(self.wt)
        self.assert_refused()

    def test_verified_worktree_is_reused_by_claude_and_antigravity(self):
        self.git("worktree", "add", "-b", "feat/012-x", str(self.wt))
        for runtime in ("claude", "gemini"):
            with self.subTest(runtime=runtime), mock.patch.object(DISPATCH, "hub_cfg", return_value={"models": {"worker": {"runtime": runtime}}}):
                (cmd, cwd), = self.launch()
                self.assertTrue(self.wt.samefile(cwd))
                self.assertIn("on branch feat/012-x", " ".join(cmd) if runtime == "gemini" else self.prompt.read_text(encoding="utf-8"))
                self.assertEqual(json.loads(self.ledger.read_text())["dispatched"][0]["settings"]["runtime"], runtime)

    def test_shorter_id_does_not_reuse_the_longer_ids_port_or_ledger(self):
        other = {"ticket": "1000-x", "port": 3101, "lastPhase": "waiting"}
        self.ledger.write_text(json.dumps({"dispatched": [other]}))
        self.board.write_text("| 100 | X | ready | solo | now |\n| 1000 | Y | ready | solo | now |\n")
        self.launch("100")
        original, new = json.loads(self.ledger.read_text())["dispatched"]
        self.assertEqual(original, other)
        self.assertEqual((new["ticket"], new["port"]), ("100-x", 3102))
        (cmd, _), = self.launch("1000")
        self.assertEqual(SESSIONS.worker_of(subprocess.list2cmdline(cmd))[1], "1000")

    def test_failed_creation_leaves_the_ticket_ready(self):
        self.git("branch", "-m", "master")
        self.assert_refused()

    def test_existing_directory_on_the_wrong_branch_is_refused(self):
        self.git("worktree", "add", "-b", "unrelated", str(self.wt))
        self.assert_refused()

    def test_the_project_checkout_cannot_be_the_ticket_worktree(self):
        self.git("checkout", "-b", "feat/012-x")
        heartbeat = self.root / "job/status.json"
        heartbeat.write_text('{"phase":"blocked"}', encoding="utf-8")
        self.assert_refused()
        self.assertEqual(json.loads(heartbeat.read_text(encoding="utf-8"))["phase"], "blocked")

    def test_a_replaced_worktree_is_refused_even_on_the_same_branch(self):
        self.git("worktree", "add", "-b", "feat/012-x", str(self.wt))
        (self.wt / ".git").unlink()
        self.git("init", "-b", "feat/012-x", str(self.wt))
        self.git("-C", str(self.wt), "-c", "user.name=Test", "-c", "user.email=a@example.invalid", "commit", "--allow-empty", "-m", "unrelated")
        self.assert_refused()

    def test_existing_registered_worktree_on_the_recorded_branch_is_reused(self):
        self.git("worktree", "add", "-b", "worker/012-x", str(self.wt))
        self.ledger.write_text('{"dispatched":[{"ticket":"012-x","branch":"worker/012-x"}]}', encoding="utf-8")
        (_, cwd), = self.launch()
        self.assertTrue(self.wt.samefile(cwd))
        self.assertIn("on branch worker/012-x", self.prompt.read_text(encoding="utf-8"))

    def test_the_launched_worker_is_recognised_and_its_prompt_stays_off_the_command_line(self):
        (cmd, cwd), = self.launch()
        self.assertTrue(self.wt.samefile(cwd))
        self.assertTrue(self.wt.samefile(cmd[cmd.index("-C") + 1]))
        self.assertFalse(any("Secret" in a for a in cmd))
        self.assertIn("Secret", self.prompt.read_text(encoding="utf-8"))
        self.assertEqual(SESSIONS.worker_of(subprocess.list2cmdline(cmd)), (SESSIONS.norm(str(self.root)), "012"))
        self.assertFalse(self.brief.exists())
        self.assertEqual(json.loads(self.ledger.read_text(encoding="utf-8"))["dispatched"][0]["lastPhase"], "building")


class Relay(unittest.TestCase):
    def run_relay(self, d, **env):
        d = Path(d)
        (d / "stub.py").write_text(STUB, encoding="utf-8")
        (d / "p.txt").write_text('Build it: "caf\u00e9" & %PATH%\nline two', encoding="utf-8")
        r = subprocess.run([sys.executable, str(BIN / "wv-codex.py"), str(d / "012.jsonl"), str(d / "p.txt"), "--tag", "x", "--", sys.executable, str(d / "stub.py"), "exec", "--json"],
                           capture_output=True, encoding="utf-8", timeout=60, env={**os.environ, "STUB_LOG": str(d / "log"), "PYTHONUTF8": "1", **env})
        calls = [json.loads(x) for x in (d / "log").read_text(encoding="utf-8").splitlines()]
        return r, calls

    def test_the_prompt_arrives_whole(self):
        with tempfile.TemporaryDirectory() as d:
            r, calls = self.run_relay(d)
            self.assertEqual((r.returncode, len(calls), calls[0]["args"]), (0, 1, ["exec", "--json", "-"]))
            self.assertEqual(calls[0]["prompt"].replace("\r\n", "\n"), 'Build it: "caf\u00e9" & %PATH%\nline two')
            self.assertEqual(json.loads(r.stdout.splitlines()[-1]), {"type": "wv.codex.end", "code": 0})

    def test_a_message_sent_while_it_works_continues_the_same_session(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "012.jsonl").write_text(json.dumps({"id": "old", "text": "from an earlier run"}) + "\n", encoding="utf-8")
            (Path(d) / "012.jsonl.discarded").write_text("bb\n", encoding="utf-8")
            r, calls = self.run_relay(d, STUB_INBOX=str(Path(d) / "012.jsonl"))
            self.assertEqual(calls[1]["args"], ["exec", "--json", "resume", SID, "-"])
            self.assertIn("use the blue one", calls[1]["prompt"])
            self.assertNotIn("dropped", calls[1]["prompt"])
            self.assertNotIn("earlier run", calls[1]["prompt"])
            self.assertEqual([json.loads(x)["id"] for x in (Path(d) / "012.jsonl.delivered").read_text(encoding="utf-8").splitlines()], ["aa"])
            self.assertEqual(len(calls), 2)

    def test_a_failure_ends_it_with_the_reason_in_the_log(self):
        with tempfile.TemporaryDirectory() as d:
            r, calls = self.run_relay(d, STUB_FAIL="1")
            self.assertEqual((r.returncode, len(calls)), (1, 1))
            self.assertIn("usage limit", r.stdout)

    def test_a_rejected_or_incomplete_resume_does_not_acknowledge_owner_messages(self):
        for failure in ("REJECT_RESUME", "FAIL_RESUME"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as d:
                inbox = Path(d) / "012.jsonl"
                r, _ = self.run_relay(d, STUB_INBOX=str(inbox), **{failure: "1"})
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse(Path(str(inbox) + ".delivered").exists())
                self.assertIn("use the blue one", inbox.read_text(encoding="utf-8"))
                self.assertIn("resend", r.stdout.lower())
                self.assertNotIn("use the blue one", r.stdout)


@unittest.skipUnless(git_bash() and shutil.which("python3"), "needs bash and python3")
class Router(unittest.TestCase):
    """The real router-loop.sh in a scratch HOME and hub, with a stub `codex` on PATH."""

    def setUp(self):
        self.rig = test_claude_runtime.RouterLoop("test_opencode_runtime_is_untouched")
        self.rig.setUp()
        self.addCleanup(self.rig.tearDown)
        (self.rig.stubs / "codex").touch(mode=0o755)
        (self.rig.stubs / "codex").write_text(
            '#!/usr/bin/env bash\necho "codex $*" >> "$CALLS"\ncat >> "$CALLS.in"\necho >> "$CALLS.in"\n'
            'echo \'{"type":"thread.started","thread_id":"cx-1"}\'\n'
            'if [ "${CLAUDE_FAIL:-0}" = 1 ]; then echo \'{"type":"turn.failed","error":{"message":"usage limit"}}\'; exit 1; fi\n'
            'echo \'{"type":"item.completed","item":{"type":"agent_message","text":"reconciled one project"}}\'\necho \'{"type":"turn.completed","usage":{}}\'\n', encoding="utf-8")

    def test_bom_config_selects_codex(self):
        out, calls = self.rig.run_loop("codex", cycles=1, encoding="utf-8-sig")
        self.assertEqual([c.split()[0] for c in calls], ["codex"], out)

    def test_a_cycle_runs_on_codex_and_the_next_one_continues_it(self):
        out, calls = self.rig.run_loop("codex")
        self.assertEqual([c.split()[0] for c in calls], ["codex", "codex"], out)
        self.assertIn("--sandbox workspace-write", calls[0])
        self.assertNotIn(" -m ", calls[0])
        self.assertNotIn("resume", calls[0])
        self.assertTrue(calls[1].endswith("resume cx-1 -"), calls[1])
        self.assertIn("router on Codex (default)", out)
        self.assertIn("router: reconciled one project", out)
        self.assertIn("codex cycle done", out)
        told = Path(str(self.rig.calls) + ".in").read_text(encoding="utf-8")
        self.assertIn("You are the fleet router. Read ", told)
        self.assertIn("NEVER spawn a worker", told)

    def test_a_failure_is_said_and_starts_fresh(self):
        out, calls = self.rig.run_loop("codex", fail=True)
        self.assertEqual(len(calls), 2, out)
        self.assertIn("codex cycle FAILED: usage limit", out)
        self.assertNotIn("resume", calls[1])

    def test_the_dashboard_sees_the_running_cycle(self):
        src = ast.parse(SERVER.read_text(encoding="utf-8"))
        ns = {"re": re}
        exec(compile(ast.Module([n for n in src.body if isinstance(n, ast.FunctionDef) and n.name == "_wv_owned_routers"], []), "s", "exec"), ns)
        rows = [(1, 0, '"C:/Git/bash.exe" C:/hub/.claude/scripts/router-loop.sh'), (2, 1, "C:/x/codex.exe exec --json --skip-git-repo-check --sandbox workspace-write -"),
                (3, 0, "C:/x/codex.exe exec --json --skip-git-repo-check --sandbox read-only -")]
        self.assertEqual(ns["_wv_owned_routers"](rows, "C:/hub", True), ([1], [2]))


class Settings(unittest.TestCase):
    def test_the_settings_page_may_set_the_runtime_of_the_router(self):
        w = load("wv_settings_cx", "wv-settings.py")
        for role, rt, ok in (("router", "codex", 1), ("router", "claude", 1), ("router", "", 1), ("router", "gemini", 0), ("planner", "codex", 0), ("worker", "codex", 1), ("tester", "claude", 0)):
            try:
                w.clean_models({role: {"runtime": rt}}, "global")
                self.assertTrue(ok, (role, rt))
            except ValueError:
                self.assertFalse(ok, (role, rt))

    def test_codex_is_for_the_worker(self):
        self.assertEqual(SETTINGS.clean_models({"worker": {"runtime": "codex", "codex": {"model": "gpt-x"}}}, "ticket")["worker"], {"runtime": "codex", "codex": {"model": "gpt-x"}})
        for bad in ({"planner": {"runtime": "codex"}}, {"worker": {"codex": {"model": "a b"}}}, {"worker": {"codex": {"effort": "high"}}}):
            with self.assertRaises(ValueError):
                SETTINGS.clean_models(bad, "project")


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_fleet(Path(self.tmp.name) / "hub")
        self.ns = server(self.root)
        env = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.root / "cx")})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)

    def answer(self, *result):
        self.ns["_wv_codex_hint_cache"][0] = 0.0
        self.ns["wv_codex_run"] = lambda *a, **k: result

    def test_choosing_codex_is_saved_and_leaving_it_keeps_the_choice(self):
        code, _r = self.ns["wv_set_codex"]("worker", "default")
        w = cfg_of(self.root)["models"]["worker"]
        self.assertEqual((code, w["runtime"], w["codex"]["model"], w["opencode"]["model"]), (200, "codex", "default", "p/worker"))
        self.assertEqual(self.ns["wv_role_runtime"](cfg_of(self.root), "worker"), "codex")
        self.assertEqual(self.ns["wv_set_codex"]("router", "gpt-x")[0], 200)
        for role, model in (("tester", "default"), ("worker", "a;b"), ("../x", "default")):
            self.assertEqual(self.ns["wv_set_codex"](role, model)[0], 400)

    def test_the_status_never_carries_the_key(self):
        self.answer(0, "", "Logged in using an API key - sk-proj-***ABCDE")
        h = self.ns["wv_codex_hint"]()
        self.assertEqual(h, {"installed": True, "loggedIn": True, "method": "api key"})
        self.answer(0, "Logged in using ChatGPT", "")
        self.assertEqual(self.ns["wv_codex_hint"]()["method"], "chatgpt")
        self.answer(1, "", "Not logged in")
        self.assertEqual(self.ns["wv_codex_hint"](), {"installed": True, "loggedIn": False, "method": ""})
        self.answer(127, "", "Codex CLI is not installed")
        self.assertFalse(self.ns["wv_codex_hint"]()["installed"])

    def test_the_models_come_from_codex_itself(self):
        self.assertEqual(self.ns["wv_codex_models"](), ["default"])
        (self.root / "cx").mkdir()
        (self.root / "cx" / "models_cache.json").write_text(json.dumps({"models": [{"slug": "gpt-a", "visibility": "list"}, {"slug": "gpt-hidden", "visibility": "hide"}, {"slug": "x y"}, 3]}), encoding="utf-8")
        self.assertEqual(self.ns["wv_codex_models"](["gpt-mine", None]), ["default", "gpt-a", "gpt-mine"])
        (self.root / "cx" / "models_cache.json").write_text("[]", encoding="utf-8")
        self.assertEqual(self.ns["wv_codex_models"](), ["default"])

    def test_the_test_button_says_what_codex_said(self):
        self.answer(0, '{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n', "")
        self.assertTrue(self.ns["wv_test_codex"]("default")[1]["ok"])
        self.answer(1, '{"type":"turn.failed","error":{"message":"You have hit your usage limit."}}\n', "noise")
        self.assertEqual(self.ns["wv_test_codex"]("default")[1], {"ok": False, "model": "default", "detail": "You have hit your usage limit."})

    def test_the_timeline_shows_the_steps(self):
        log = self.root / "job" / "logs"
        log.mkdir(parents=True)
        ev = lambda **k: json.dumps(k, separators=(",", ":"))  # noqa: E731
        cmd = {"id": "i1", "type": "command_execution", "command": "npm test"}
        (log / "012-worker-run.log").write_text("\n".join([
            '{"type":"system","subtype":"init"}', '{"type":"result"}', ev(type="thread.started", thread_id="a"), ev(type="item.started", item=cmd),
            ev(type="item.completed", item={**cmd, "aggregated_output": "2 failed", "exit_code": 1, "status": "failed"}),
            ev(type="item.completed", item={"id": "i2", "type": "file_change", "changes": [{"path": "a.ts", "kind": "update"}], "status": "completed"}),
            ev(type="item.completed", item={"id": "i3", "type": "agent_message", "text": "Fixed."}), ev(type="turn.completed", usage={}),
            ev(type="thread.started", thread_id="a"), ev(type="turn.failed", error={"message": "limit"}), "{broken"]), encoding="utf-8")
        (run,) = self.ns["wv_codex_worker_agents"]("012", self.root)
        self.assertEqual([(s["k"], s.get("name"), s.get("status")) for s in run["steps"]],
                         [("tool", "Shell", "error"), ("tool", "Edit", "completed"), ("text", None, None), ("note", None, None), ("note", None, None)])
        self.assertEqual((run["steps"][0]["out"], run["steps"][1]["input"]["file_path"], run["steps"][4]["text"]), ("2 failed", "a.ts", "stopped: limit"))

    def test_the_end_of_an_old_run_does_not_end_the_new_one(self):
        state = self.ns["wv_worker_state"]
        start, end = '{"type":"thread.started","thread_id":"a"}\n', '{"type": "wv.codex.end", "code": 0}\n'
        init = '{"type":"system","subtype":"init"}\n'
        self.assertEqual([state(start), state(start + end), state(start + end + start), state(start + end + init)],
                         [("codex", False), ("codex", True), ("codex", False), ("claude", False)])


class Telemetry(unittest.TestCase):
    def test_a_worker_is_counted_as_a_worker_of_its_ticket(self):
        sys.path.insert(0, str(SERVER.parent))
        self.addCleanup(sys.path.remove, str(SERVER.parent))
        spec = importlib.util.spec_from_file_location("telemetry_cx", SERVER.parent / "telemetry.py")
        T = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(T)
        self.assertEqual(T._codex_role(PROMPT % "/p" + " It reproduces a bug; review the diff.", "workspace-write"), "worker")
        self.assertEqual(T._codex_role("Please reproduce it", "workspace-write"), "reproducer")
        with tempfile.TemporaryDirectory() as d:
            home, root = Path(d) / "h", Path(d) / "shop"
            s = home / ".codex" / "sessions" / "2026"
            s.mkdir(parents=True)
            for name, cwd in (("a", str(root) + "-tickets" + os.sep + "012-x"), ("b", str(root) + "-other")):
                (s / (name + ".jsonl")).write_text("\n".join(json.dumps(x) for x in (
                    {"type": "session_meta", "timestamp": "2026-12-29T10:00:00Z", "payload": {"cwd": cwd, "id": name}},
                    {"type": "event_msg", "timestamp": "2026-12-29T10:01:00Z", "payload": {"type": "user_message", "message": PROMPT % root}},
                    {"type": "event_msg", "timestamp": "2026-12-29T10:02:00Z", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 7}}}})), encoding="utf-8")
            recs, _t = T._collect_codex(root, home)
            self.assertEqual([(r["role"], r["ticket"], r["in"], r["cr"], r["out"]) for r in recs], [("worker", "012", 60, 40, 7)])


if __name__ == "__main__":
    unittest.main()
