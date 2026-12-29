"""Tests of the Gemini runtime, which runs on Antigravity CLI (agy): wv-dispatch.py, wv-settings.py, patches/gemini-runtime.*
python -m unittest tests.test_gemini_runtime. No network, no model: every folder is a temporary one and agy is faked."""
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests.test_claude_runtime import DISPATCH, KIT, load, make_fleet, server_namespace, cfg_of

SETTINGS = load("wv_settings_gm", "wv-settings.py")
USAGE = json.dumps({"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": [
    {"name": "Gemini Models", "buckets": [{"remaining_fraction": 0.9968, "reset_time": "2026-11-30T08:43:07Z"}]},
    {"name": "Claude and GPT models", "buckets": [{"remaining_fraction": 1, "reset_time": "2026-11-30T08:44:03Z"}]}]}}})


def gemini_namespace(root):
    ns = server_namespace(root)
    ns.update({"os": __import__("os"), "subprocess": subprocess, "Path": Path, "WV_NOWIN": 0})
    exec((KIT / "patches" / "gemini-runtime.server.py.txt").read_text(encoding="utf-8"), ns)
    return ns


class DispatcherGemini(unittest.TestCase):
    def cfg(self, runtime, model=None):
        w = {"runtime": runtime}
        if model:
            w["gemini"] = {"model": model}
        return {"models": {"worker": w}}

    def test_gemini_runtime_and_model(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(DISPATCH.worker_runtime(d, "001-x", self.cfg("gemini", "gemini-3.8-flash-low")), ("gemini", "gemini-3.8-flash-low"))
            self.assertEqual(DISPATCH.worker_runtime(d, "001-x", self.cfg("gemini")), ("gemini", "gemini-3.8-flash-high"))
            self.assertEqual(DISPATCH.worker_runtime(d, "001-x", self.cfg("gemini", "bad model;rm")), ("gemini", "gemini-3.8-flash-high"))

    def test_other_runtimes_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(DISPATCH.worker_runtime(d, "001-x", self.cfg("opencode"))[0], "opencode")
            self.assertEqual(DISPATCH.worker_runtime(d, "001-x", self.cfg("claude"))[0], "claude")

    def test_launch_command_is_agy_print_with_auto_approval(self):
        calls = []
        real = DISPATCH.subprocess.Popen
        DISPATCH.subprocess.Popen = lambda cmd, **kw: calls.append((cmd, kw))
        wt = DISPATCH.worktree_of, DISPATCH.make_worktree
        DISPATCH.worktree_of, DISPATCH.make_worktree = lambda b, s: "C:/wt", lambda b, s: "C:/wt"
        try:
            DISPATCH.launch_gemini("C:/proj", "012", "012-x", "Build ticket 012 solo.", {}, None, 0x00000008 | 0x00000200 | 0x08000000, "gemini-3.8-flash-high")
        finally:
            DISPATCH.subprocess.Popen = real
            DISPATCH.worktree_of, DISPATCH.make_worktree = wt
        cmd, kw = calls[0]
        self.assertIn("--dangerously-skip-permissions", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-3.8-flash-high")
        self.assertTrue(cmd[cmd.index("--print") + 1].startswith("Build ticket 012 solo."))
        self.assertEqual(kw["cwd"], "C:/wt")
        if __import__("os").name == "nt":
            self.assertEqual(kw["creationflags"] & 0x00000008, 0, "DETACHED_PROCESS makes every command agy runs open a window")
            self.assertTrue(kw["creationflags"] & 0x08000000)


class WorktreeLookup(unittest.TestCase):
    def test_worktree_lookup_is_exact(self):
        porcelain = "\n".join(
            [
                "worktree C:/f/real", "HEAD aaa", "branch refs/heads/feat/016-x", "",
                "worktree C:/f/other", "HEAD bbb", "branch refs/heads/feat/016-x-worker", "",
            ]
        )
        real = subprocess.run
        subprocess.run = lambda *a, **k: type("R", (), {"stdout": porcelain})()
        try:
            self.assertEqual(DISPATCH.worktree_of("C:/f", "016-x"), "C:/f/real")
        finally:
            subprocess.run = real


class PlanLimitGate(unittest.TestCase):
    EVENT = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 4102444800}})

    def run_gate(self, login_after_refusal):
        import os
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            logs = Path(d) / "job" / "logs"
            logs.mkdir(parents=True)
            log = logs / "016-worker-run.log"
            log.write_text(self.EVENT + "\n", encoding="utf-8")
            (Path(home) / ".claude").mkdir()
            cred = Path(home) / ".claude" / ".credentials.json"
            cred.write_text("{}", encoding="utf-8")
            now = log.stat().st_mtime
            os.utime(cred, (now + 60, now + 60) if login_after_refusal else (now - 60, now - 60))
            real = Path.home
            Path.home = staticmethod(lambda: Path(home))
            try:
                return DISPATCH.claude_limit_until(d, "016")
            finally:
                Path.home = real

    def test_a_login_after_the_refusal_clears_it(self):
        self.assertEqual(self.run_gate(True), 0)

    def test_a_refusal_after_the_last_login_still_holds(self):
        self.assertEqual(self.run_gate(False), 4102444800)


class NewWorktreeBase(unittest.TestCase):
    def test_a_new_worktree_starts_from_the_remote_main_not_a_stale_local_one(self):
        def git(cwd, *a):
            return subprocess.run(["git", "-C", str(cwd)] + list(a), capture_output=True, text=True, check=True).stdout
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            git(d, "init", "-q", "-b", "main", "origin-repo")
            origin = d / "origin-repo"
            git(origin, "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
            git(d, "clone", "-q", str(origin), "proj")
            proj = d / "proj"
            (origin / "merged.txt").write_text("001 landed", encoding="utf-8")
            git(origin, "add", "."); git(origin, "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "-m", "merge 001")
            (d / "proj" / "specs" / "tickets" / "002-x").mkdir(parents=True)
            wt = DISPATCH.make_worktree(proj, "002-x")
            self.assertTrue((Path(wt) / "merged.txt").exists(), "the worktree must contain what was merged on the remote main")


class FinishedWorker(unittest.TestCase):
    """A worker that ended with a fresh results.json sends its ticket to review; a stale one, or a waiting question, does not."""

    def project(self, d, results_age, ask=None):
        import os
        tk = Path(d) / "specs" / "tickets"
        (tk / "002-x").mkdir(parents=True)
        (tk / "BOARD.md").write_text(
            "| # | Title | Status | Mode | Runs |\n| --- | --- | --- | --- | --- |\n| 002 | X | in-progress | solo | alongside |\n", encoding="utf-8"
        )
        (tk / "002-x" / "rd.md").write_text("# T\n\n**Status:** in-progress\n\n## Body\n\nx\n", encoding="utf-8")
        (Path(d) / "job" / "stage").mkdir(parents=True)
        started = time.time() - 3600
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t))  # noqa: E731
        sf = {"status": "in-progress", "stage": "building", "at": iso(started), "history": [{"at": iso(started), "status": "in-progress", "stage": "building"}]}
        if ask:
            sf["ask"] = ask
        (Path(d) / "job" / "stage" / "002.json").write_text(json.dumps(sf), encoding="utf-8")
        (Path(d) / "job" / "router-state.json").write_text(
            json.dumps({"dispatched": [{"ticket": "002-x", "branch": "feat/002-x", "lastPhase": "building", "lastPhaseAt": iso(time.time() - 1800) + "Z"}]}), encoding="utf-8"
        )
        res = tk / "002-x" / "results.json"
        res.write_text("{}", encoding="utf-8")
        os.utime(res, (started + results_age, started + results_age))

    def run_check(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            self.project(d, **kw)
            real = DISPATCH.ws.worker_procs
            DISPATCH.ws.worker_procs = lambda: set()
            try:
                DISPATCH.worker_finished(d)
            finally:
                DISPATCH.ws.worker_procs = real
            return json.loads((Path(d) / "job" / "stage" / "002.json").read_text(encoding="utf-8"))["status"]

    def test_fresh_results_move_the_ticket_to_review(self):
        self.assertEqual(self.run_check(results_age=600), "in-review")

    def test_results_from_before_this_run_do_not(self):
        self.assertEqual(self.run_check(results_age=-600), "in-progress")

    def blocked_after(self, results_age):
        with tempfile.TemporaryDirectory() as d:
            self.project(d, results_age=results_age)
            sp = Path(d) / "job" / "router-state.json"
            state = json.loads(sp.read_text(encoding="utf-8"))
            state["dispatched"][0]["model"] = "claude/sonnet"
            sp.write_text(json.dumps(state), encoding="utf-8")
            real = DISPATCH.ws.worker_procs
            DISPATCH.ws.worker_procs = lambda: set()
            try:
                DISPATCH.claude_worker_ended_early(d)
            finally:
                DISPATCH.ws.worker_procs = real
            return json.loads((Path(d) / "job" / "stage" / "002.json").read_text(encoding="utf-8"))["status"]

    def test_a_worker_that_exits_without_new_results_blocks_its_ticket(self):
        self.assertEqual(self.blocked_after(-600), "blocked")

    def test_a_worker_that_wrote_new_results_is_not_blocked(self):
        self.assertEqual(self.blocked_after(600), "in-progress")

    def test_a_ticket_waiting_for_an_answer_is_not_finished(self):
        self.assertEqual(self.run_check(results_age=600, ask={"kind": "worker-ended", "text": "x"}), "in-progress")


class DeliveryMissing(unittest.TestCase):
    EVAL = "# E\n\n### E-1: Required check\n\nx\n\n### E-13 (optional, real backend): Live list\n\nx\n"

    def project(self, d, skipped):
        tk = Path(d) / "specs" / "tickets"
        (tk / "002-x").mkdir(parents=True)
        (tk / "BOARD.md").write_text(
            "| # | Title | Status | Mode | Runs |\n| --- | --- | --- | --- | --- |\n| 002 | X | in-review | solo | alongside |\n", encoding="utf-8"
        )
        (tk / "002-x" / "rd.md").write_text("# T\n\n**Status:** in-review\n\n## Body\n\nx\n", encoding="utf-8")
        (tk / "002-x" / "eval.md").write_text(self.EVAL, encoding="utf-8")
        (tk / "002-x" / "results.json").write_text(json.dumps({"checks": [{"id": i, "status": "SKIP"} for i in skipped]}), encoding="utf-8")
        (Path(d) / "job" / "stage").mkdir(parents=True)

    def test_a_skipped_optional_check_does_not_hold_delivery(self):
        stage = load("wv_stage_dm1", "wv-stage.py")
        with tempfile.TemporaryDirectory() as d:
            self.project(d, ["E-13"])
            self.assertEqual(stage.missing_items(d, "002", {}), [])

    def test_a_skipped_required_check_still_holds_it_and_the_worker_is_not_offered(self):
        stage = load("wv_stage_dm2", "wv-stage.py")
        with tempfile.TemporaryDirectory() as d:
            self.project(d, ["E-1", "E-13"])
            self.assertEqual(len(stage.missing_items(d, "002", {})), 1)
            from tests.test_stages import prepare_branch, decision
            prepare_branch(Path(d), "002")
            stage.act(d, "002", "skip_review")
            stage.act(d, "002", "approve_delivery", decision(d, "002"))
            ask = json.loads((Path(d) / "job" / "stage" / "002.json").read_text(encoding="utf-8"))["ask"]
            self.assertEqual(ask["kind"], "missing")
            self.assertNotIn("ticket", [c["choice"] for c in ask["choices"]])
            self.assertIn("self", [c["choice"] for c in ask["choices"]])


class TicketBranch(unittest.TestCase):
    def test_the_dispatcher_uses_the_branch_the_ledger_records(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "job").mkdir()
            (Path(d) / "job" / "router-state.json").write_text(
                json.dumps({"dispatched": [{"ticket": "012-x", "branch": "worker/012-x"}, {"ticket": "013-y", "branch": "bad branch;rm"}]}), encoding="utf-8"
            )
            self.assertEqual(DISPATCH.branch_of(d, "012-x"), "worker/012-x")
            self.assertEqual(DISPATCH.branch_of(d, "013-y"), "feat/013-y")
            self.assertEqual(DISPATCH.branch_of(d, "014-z"), "feat/014-z")


class MockupGate(unittest.TestCase):
    HEAD = "# T\n\n**Status:** todo\n\n## Body\n\nx\n\n## Mockup\n\nA new screen.\n"

    def board(self, d):
        tk = Path(d) / "specs" / "tickets"
        (tk / "002-x").mkdir(parents=True)
        (tk / "BOARD.md").write_text(
            "| # | Title | Status | Mode | Runs |\n| --- | --- | --- | --- | --- |\n| 002 | X | todo | solo | alongside |\n", encoding="utf-8"
        )
        (tk / "002-x" / "rd.md").write_text(self.HEAD, encoding="utf-8")
        (Path(d) / "job" / "stage").mkdir(parents=True)

    def test_dispatching_a_todo_that_needs_a_mockup_goes_to_design(self):
        stage = load("wv_stage_mg", "wv-stage.py")
        with tempfile.TemporaryDirectory() as d:
            self.board(d)
            code, body = stage.act(d, "002", "dispatch")
            self.assertEqual((code, body["status"]), (200, "designing"))

    def test_an_approved_mockup_lets_it_through_to_the_queue(self):
        stage = load("wv_stage_mg2", "wv-stage.py")
        with tempfile.TemporaryDirectory() as d:
            self.board(d)
            t = Path(d) / "specs" / "tickets" / "002-x"
            (t / "mockup.html").write_text("<p>m</p>", encoding="utf-8")
            approved = self.HEAD.replace("**Status:** todo", "**Status:** todo\n**Approval:** approved by the owner on 2026-11-23")
            (t / "rd.md").write_text(approved, encoding="utf-8")
            code, body = stage.act(d, "002", "dispatch")
            self.assertEqual((code, body["status"]), (200, "ready"))


class SettingsGemini(unittest.TestCase):
    def test_worker_may_use_gemini_other_roles_may_not(self):
        out = SETTINGS.clean_models({"worker": {"runtime": "gemini", "gemini": {"model": "gemini-3.8-flash-high"}}}, "global")
        self.assertEqual(out["worker"]["runtime"], "gemini")
        with self.assertRaises(ValueError):
            SETTINGS.clean_models({"planner": {"runtime": "gemini"}}, "global")
        with self.assertRaises(ValueError):
            SETTINGS.clean_models({"worker": {"gemini": {"model": "bad model!"}}}, "global")


class ServerGemini(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_fleet(self.tmp.name)
        self.ns = gemini_namespace(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_set_gemini_only_for_the_worker(self):
        code, _r = self.ns["wv_set_gemini"]("worker", "gemini-3.8-flash-medium")
        self.assertEqual(code, 200)
        w = cfg_of(self.root)["models"]["worker"]
        self.assertEqual((w["runtime"], w["gemini"]["model"]), ("gemini", "gemini-3.8-flash-medium"))
        self.assertEqual(self.ns["wv_set_gemini"]("reviewer", "gemini-3.8-flash-high")[0], 400)
        self.assertEqual(self.ns["wv_set_gemini"]("worker", "x y")[0], 400)

    def test_rows_report_the_gemini_model(self):
        self.ns["wv_set_gemini"]("worker", "gemini-3.8-flash-medium")
        roles = [{"role": "worker"}, {"role": "router"}]
        extra = self.ns["wv_gemini_rows"](cfg_of(self.root), roles)
        self.assertEqual(roles[0]["gemini"], "gemini-3.8-flash-medium")
        self.assertNotIn("gemini", roles[1])
        self.assertIn("gemini-3.8-flash-high", extra["geminiModels"])

    def test_status_reads_the_weekly_quota_from_agy_usage(self):
        self.ns["wv_gemini_exe"] = lambda: "agy"
        self.ns["wv_gemini_run"] = lambda args, timeout=60: (0, USAGE, "")
        h = self.ns["wv_gemini_hint"]()
        self.assertEqual((h["installed"], h["loggedIn"], h["method"]), (True, True, "google"))
        self.assertEqual([(q["name"], q["left"]) for q in h["quota"]], [("Gemini Models", 100), ("Claude and GPT models", 100)])

    def test_status_when_signed_out_or_not_installed(self):
        self.ns["wv_gemini_exe"] = lambda: "agy"
        self.ns["wv_gemini_run"] = lambda args, timeout=60: (1, "", "not signed in")
        self.assertFalse(self.ns["wv_gemini_hint"]()["loggedIn"])
        self.ns["_wv_gemini_hint_cache"][0] = 0.0
        self.ns["wv_gemini_exe"] = lambda: ""
        h = self.ns["wv_gemini_hint"]()
        self.assertEqual((h["installed"], h["loggedIn"]), (False, False))

    def test_login_logout_switch_open_the_cli_and_explain(self):
        opened = []
        self.ns["wv_gemini_exe"] = lambda: "agy.exe"
        self.ns["subprocess"] = type("S", (), {"Popen": staticmethod(lambda *a, **k: opened.append(a))})
        self.ns["os"] = type("O", (), {"name": "nt", "environ": {}})()
        for fn, args, word in (("wv_gemini_login", (), "Sign in"), ("wv_gemini_login", (True,), "/logout"), ("wv_gemini_logout", (), "/logout")):
            code, r = self.ns[fn](*args)
            self.assertEqual(code, 200)
            self.assertIn(word, r["note"])
        self.assertEqual(len(opened), 3)


class PatchApplies(unittest.TestCase):
    def test_apply_is_idempotent_and_skips_missing_anchors(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".claude" / "scripts").mkdir(parents=True)
            (Path(d) / ".claude" / "dashboard").mkdir(parents=True)
            (Path(d) / ".claude" / "scripts" / "dashboard-server.py").write_text("print('nothing')\n", encoding="utf-8")
            (Path(d) / ".claude" / "dashboard" / "index.html").write_text("<p>x</p>", encoding="utf-8")
            r = subprocess.run(["node", str(KIT / "patches" / "gemini-runtime.cjs")], cwd=d, capture_output=True, text=True)
            self.assertIn("anchors not found, skipped", r.stdout)
            self.assertEqual((Path(d) / ".claude" / "scripts" / "dashboard-server.py").read_text(encoding="utf-8"), "print('nothing')\n")


if __name__ == "__main__":
    unittest.main()
