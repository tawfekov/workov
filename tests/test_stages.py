"""Unit tests of the stage engine (wv-bin/wv-stage.py): python -m unittest tests.test_stages  (no network, no model, no real project)."""
import importlib.util
import json
import os
import tempfile
import subprocess
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

BIN = Path(__file__).resolve().parent.parent / "wv-bin"
_s = importlib.util.spec_from_file_location("wv_stage", BIN / "wv-stage.py")
S = importlib.util.module_from_spec(_s)
_s.loader.exec_module(S)

BOARD = "# Ticket Board\n\nStatus: x\n\n| #   | Title | Status | Mode | Runs |\n| --- | --- | --- | --- | --- |\n%s\n"
RD = "# T\n\n**Status:** draft\n%s\n\n## Screenshots\n%s\n"


class Calls:
    def __init__(self):
        self.log = []

    def design(self, root, tid):
        self.log.append(("design", tid))

    def review(self, root, tid, by, model):
        self.log.append(("review", tid, by, model))

    def deliver(self, root, tid):
        self.log.append(("deliver", tid))


def make(rows, mockup="", shots="- the button"):
    root = Path(tempfile.mkdtemp(prefix="wvstage-"))
    (root / "specs" / "tickets").mkdir(parents=True)
    (root / "job").mkdir()
    lines = []
    for tid, st, runs in rows:
        lines.append("| %s | Title %s | %s | solo | %s |" % (tid, tid, st, runs))
        d = root / "specs" / "tickets" / (tid + "-t")
        d.mkdir()
        (d / "rd.md").write_text(RD % (mockup, shots), encoding="utf-8")
    (root / "specs" / "tickets" / "BOARD.md").write_text(BOARD % "\n".join(lines), encoding="utf-8")
    return root


def status(root, tid):
    return S.row(str(root), tid)["status"]


def due(root):
    """The dispatcher's real next-cycle selection, without any launch or live account."""
    spec = importlib.util.spec_from_file_location("wv_dispatch_stage", BIN / "wv-dispatch.py")
    dispatch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dispatch)
    with mock.patch.object(dispatch.ws, "live", return_value=[]), mock.patch.object(dispatch, "claude_limit_until", return_value=0):
        return dispatch.due(root, 2)


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), "-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                                    "-c", "commit.gpgsign=false", *args], text=True).strip()


def prepare_branch(root, tid, result=None):
    if not (root / ".git").exists():
        git(root, "init", "-q")
        git(root, "commit", "-q", "--allow-empty", "-m", "fixture")
    branch = "feat/" + S.tdir(root, tid).name
    git(root, "branch", "-f", branch)
    if result:
        report = {"state": result, "branch": branch, "commit": git(root, "rev-parse", branch), "finishedAt": S.now()}
        (root / "job" / ("review-" + tid + ".json")).write_text(json.dumps(report), encoding="utf-8")


def decision(root, tid):
    return {"choice": S.load_sf(root, tid)["ask"]["choices"][0]["choice"]}


class StageTest(unittest.TestCase):
    def setUp(self):
        # Simulated helpers must not consume slots or inspect the user's running workers.
        self.enterContext(mock.patch.object(S, "agent_slot", side_effect=lambda *args: nullcontext(True)))
        self.enterContext(mock.patch.object(S, "release_slot"))


class Capacity(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home)))
        (home / ".workov").mkdir()
        (home / ".workov/hub.json").write_text(json.dumps({"root": str(home)}))
        (home / "specs").mkdir()
        (home / "specs/worker-fleet.config.json").write_text('{"concurrency":{"maxParallelWorkers":1}}')
        # Run the real count + reservation protocol with a synthetic process list.
        self.ws = S._sessions()
        self.enterContext(mock.patch.object(S, "_sessions", return_value=self.ws))
        self.enterContext(mock.patch.object(self.ws, "live", return_value=[]))
        self.helpers = self.enterContext(mock.patch.object(self.ws, "_helper_processes", return_value=[]))
        self.r = make([("100", "in-review", "alongside"), ("1000", "designing", "alongside")])
        self.c = Calls()

    def test_occupied_or_unknown_slot_never_launches(self):
        self.helpers.return_value = [(self.ws.canonical(self.r), "review", "100")]
        self.assertFalse(S.slot_free())
        self.assertTrue(S.act(self.r, "1000", "design", hooks=self.c)[1]["queued"])
        self.assertEqual(S.act(self.r, "1000", "design", hooks=self.c)[0], 409)
        self.assertEqual(S.tick(self.r, live=[], hooks=self.c), [])
        self.helpers.side_effect = RuntimeError("Cannot count agents")
        with mock.patch.object(S.sys, "stderr") as log:
            self.assertFalse(S.slot_free())
            self.assertEqual(S.tick(self.r, live=[], hooks=self.c), [])
            self.assertIn("Cannot count agents", str(log.write.call_args_list))
        self.assertEqual(self.c.log, [])
        self.helpers.side_effect = None
        self.helpers.return_value = []
        self.assertEqual(len(S.tick(self.r, live=[], hooks=self.c)), 1)
        self.assertEqual(self.c.log, [("design", "1000")])

    def test_review_and_design_share_last_slot_and_concurrent_ticks_start_once(self):
        def together(fn):
            gate = threading.Barrier(2, timeout=10)

            def invoke(i):
                gate.wait()
                return fn(i)

            with ThreadPoolExecutor(max_workers=2) as pool:
                return list(pool.map(invoke, (0, 1)))

        calls = [("100", "review", {"by": "model", "model": "provider/model"}), ("1000", "design", {})]
        replies = together(lambda i: S.act(self.r, *calls[i], hooks=self.c))
        self.assertEqual([code for code, _ in replies], [200, 200])
        self.assertEqual(sum(body["queued"] for _, body in replies), 1)
        self.assertEqual(len(self.c.log), 1)
        self.assertEqual(S.tick(self.r, live=[], hooks=self.c), [])
        if self.c.log[0][0] == "review":
            S.event(self.r, "100", "review_result", {"state": "failed"})
        else:
            S.event(self.r, "1000", "design_done")
        together(lambda _: S.tick(self.r, live=[], hooks=self.c))
        self.assertCountEqual(self.c.log, [("review", "100", "model", "provider/model"), ("design", "1000")])

    def test_helper_liveness_distinguishes_project_and_ticket(self):
        # _helper_processes resolves symlinks and normalizes Windows path case.
        self.helpers.return_value = [
            (self.ws.canonical(self.r), "review", "100"),
            (self.ws.canonical(self.r / "other"), "review", "1000"),
        ]
        with mock.patch.object(S, "_GONE", {}), mock.patch.object(S.time, "time", return_value=1000) as clock:
            self.assertFalse(S.job_gone(self.r, "1000", "review", ""))
            self.assertFalse(S.job_gone(self.r, "100", "review", ""))
            clock.return_value += S.GONE_AFTER + 1
            self.assertTrue(S.job_gone(self.r, "1000", "review", ""))
            self.assertFalse(S.job_gone(self.r, "100", "review", ""))


class Safety(StageTest):
    def test_incomplete_or_duplicate_board_rows_never_advance(self):
        r = make([("1000", "TODO", "alongside")])
        board = S.board_path(r)
        rd = S.tdir(r, "1000") / "rd.md"
        line = "| 1000 | Title | TODO | solo | alongside |"
        for rows in ("| 1000 | Title | TODO |", line[:-1], line.replace("Title", ""), line + "\n" + line):
            board.write_text(BOARD % rows)
            before = board.read_bytes(), rd.read_bytes()
            self.assertNotEqual(S.act(r, "1000", "dispatch")[0], 200)
            with self.assertRaises(ValueError):
                S.set_status(r, "1000", "ready")
            self.assertEqual((board.read_bytes(), rd.read_bytes()), before)
            self.assertFalse(S.sf_path(r, "1000").exists())

    def test_dispatch_updates_exact_mixed_case_row_header_and_stage(self):
        r = make([("100", "DONE", "alongside"), ("1000", "ToDo", "after: 100"),
                  ("1001", "TODO", "after: 100, 1000")])
        rd = S.tdir(r, "1000") / "rd.md"
        rd.write_text("**Status:** TODO\n\n## Notes\n**Status:** TODO\n")
        self.assertEqual(S.deps_of("waits for 1000 + 100: reason"), ["1000", "100"])
        self.assertEqual(S.unmet(r, "1001"), ["1000"])
        self.assertEqual(S.act(r, "1001", "dispatch")[0], 409)
        self.assertEqual(S.act(r, "1000", "dispatch")[1]["status"], "ready")
        self.assertEqual(S.tick(r, live=[]), [])
        self.assertEqual(status(r, "1000"), "ready")
        self.assertEqual(due(r), [("1000", "1000-t")])
        self.assertEqual(rd.read_text(), "**Status:** ready\n\n## Notes\n**Status:** TODO\n")
        self.assertEqual(S.load_sf(r, "1000")["status"], "ready")
        self.assertIn("| 100 | Title 100 | DONE |", S.board_path(r).read_text())
        self.assertFalse(S.sf_path(r, "100").exists())
        self.assertEqual(S.annotate(r, S.rows(r))[-1]["waits"], ["1000"])

    def test_stage_bom_keeps_settings(self):
        r = make([("001", "draft", "alongside")])
        p = S.sf_path(r, "001")
        p.parent.mkdir()
        original = {"settings": {"runtime": "claude"}, "custom": ["é"]}
        p.write_text(json.dumps(original), encoding="utf-8-sig")
        S.set_status(r, "001", "todo")
        sf = S.load_sf(r, "001")
        self.assertEqual({k: sf[k] for k in original}, original)
        self.assertEqual(status(r, "001"), "todo")

    def test_invalid_stage_stops_before_board_or_spec_mutation(self):
        r = make([("001", "draft", "alongside")])
        p = S.sf_path(r, "001")
        p.parent.mkdir()
        files = [p, S.board_path(r), S.tdir(r, "001") / "rd.md"]
        for raw in (b'{', b'[]', b'{"history":{}}', b'\xff'):
            p.write_bytes(raw)
            before = [f.read_bytes() for f in files]
            with self.assertRaises(ValueError):
                S.set_status(r, "001", "todo")
            self.assertEqual(S.act(r, "001", "dispatch")[0], 409)
            self.assertEqual([f.read_bytes() for f in files], before)

    @unittest.skipIf(os.name == "nt", "symlinks require special privileges")
    def test_screenshot_copy_rejects_linked_files_and_ancestors(self):
        for linked in ("image", "evidence", "ticket", "delivery", "screens", "destination"):
            with self.subTest(linked=linked):
                r = make([("001", "in-review", "alongside")])
                td = S.tdir(r, "001")
                secret = td / "user-decision.md"
                secret.write_text("owner only")
                ev = td / "evidence"
                ev.mkdir()
                (ev / "E-1.log").write_text("passed")
                (td / "results.json").write_text(json.dumps({"checks": [
                    {"id": "E-1", "status": "PASS", "evidence": "evidence/E-1.log"}]}))
                out = td / "delivery/screens"
                if linked == "image":
                    (ev / "extra.png").symlink_to("../user-decision.md")
                    (ev / "safe.png").write_bytes(b"safe")
                    self.assertEqual(S.ensure_delivery_screens(r, "001"), ["01-safe.png"])
                    self.assertEqual([f.read_bytes() for f in out.iterdir()], [b"safe"])
                    continue
                (ev / "extra.png").write_bytes(b"safe")
                if linked == "destination":
                    out.mkdir(parents=True)
                    (out / "01-extra.png").symlink_to(secret)
                else:
                    path = {"evidence": ev, "ticket": td, "delivery": out.parent, "screens": out}[linked]
                    path.mkdir(parents=True, exist_ok=True)
                    path.rename(r / "outside")
                    path.symlink_to(r / "outside", target_is_directory=True)
                self.assertFalse(S.screens_present(r, "001"))
                self.assertEqual(S.ensure_delivery_screens(r, "001"), [])
                self.assertEqual(secret.read_text(), "owner only")
                self.assertFalse(any((r / "outside").rglob("01-extra.png")))

    def test_unavailable_or_broken_completion_checker_blocks_review(self):
        r = make([("001", "in-review", "alongside")])
        self.assertTrue(S.incomplete_note(r, "001"))
        cc = r / ".claude/scripts/completion-check.cjs"
        cc.parent.mkdir(parents=True)
        cc.write_text("process.exit(2)")
        self.assertTrue(S.incomplete_note(r, "001", fresh=True))

    def pending(self):
        r = make([("001", "in-review", "alongside")], shots="")
        S.act(r, "001", "review")
        prepare_branch(r, "001", "clean")
        c = Calls()
        S.tick(r, live=[], hooks=c)  # result on disk after restart
        S.tick(r, live=[], hooks=c)
        self.assertEqual(c.log, [])
        self.assertEqual(status(r, "001"), "in-review")
        self.assertEqual(S.load_sf(r, "001")["ask"]["kind"], "delivery")
        return r, c, decision(r, "001")

    def test_refusal_and_stale_clicks_never_publish(self):
        r, c, args = self.pending()
        self.assertEqual(S.act(r, "001", "approve_delivery", hooks=c)[0], 409)
        self.assertEqual(S.act(r, "001", "approve_delivery", {"choice": "stale"}, c)[0], 409)
        self.assertEqual(S.act(r, "001", "decline_delivery", args, c)[0], 200)
        self.assertEqual(S.act(r, "001", "approve_delivery", args, c)[0], 409)
        S.tick(r, live=[], hooks=c)
        self.assertEqual(status(r, "001"), "done")
        self.assertEqual(c.log, [])

    def test_changed_branch_commit_or_review_invalidate_approval(self):
        for changed in ("branch", "commit", "review", "report"):
            with self.subTest(changed=changed):
                r, c, args = self.pending()
                if changed == "branch":
                    git(r, "branch", "other")
                    (r / "job/router-state.json").write_text(json.dumps({"active": [{"ticket": "001-t", "branch": "other"}]}))
                elif changed == "commit":
                    git(r, "commit", "-q", "--allow-empty", "-m", "new work")
                    git(r, "branch", "-f", "feat/001-t")
                elif changed == "report":
                    (S.tdir(r, "001") / "review.md").write_text("New findings")
                else:
                    (r / "job/review-001.json").write_text('{"state":"findings"}')
                self.assertEqual(S.act(r, "001", "approve_delivery", args, c)[0], 409)
                self.assertEqual(status(r, "001"), "in-review")
                self.assertEqual(c.log, [])

    def test_later_review_at_same_sha_needs_its_own_approval(self):
        r, c, old = self.pending()
        self.assertEqual(S.act(r, "001", "review")[0], 200)
        prepare_branch(r, "001", "clean")
        self.assertEqual(S.event(r, "001", "review_result", {"state": "clean"}, c)[0], 200)
        self.assertEqual(S.act(r, "001", "approve_delivery", old, c)[0], 409)
        self.assertEqual(c.log, [])
        self.assertNotEqual(old, decision(r, "001"))

    def test_approved_restart_passes_pinned_commit_to_dashboard_process(self):
        r, c, args = self.pending()
        self.assertEqual(S.act(r, "001", "approve_delivery", args)[0], 200)
        server = (BIN.parent / "hub-files/.claude/scripts/dashboard-server.py").read_text(encoding="utf-8")
        commands = []
        ns = {"wv_stage_mod": lambda: S, "_wv_stage_fake": lambda: False,
              "_wv_stage_run": lambda root, cmd, log, done: commands.append(cmd)}
        exec(server[server.index("class _WvStageHooks:"):server.index("def wv_stage_action(")], ns)
        S.tick(r, live=[], hooks=ns["WV_STAGE_HOOKS"])
        S.tick(r, live=[], hooks=ns["WV_STAGE_HOOKS"])
        self.assertEqual(commands, [["node", ".claude/scripts/land.cjs", "deliver", "001", "feat/001-t",
                                    "--approved-commit", git(r, "rev-parse", "HEAD")]])

    def test_revision_change_during_missing_item_decision_stops_delivery(self):
        r = make([("001", "in-review", "alongside")])
        prepare_branch(r, "001")
        c = Calls()
        S.act(r, "001", "skip_review")
        S.act(r, "001", "approve_delivery", decision(r, "001"), c)
        self.assertEqual(S.load_sf(r, "001")["ask"]["kind"], "missing")
        git(r, "commit", "-q", "--allow-empty", "-m", "new work")
        git(r, "branch", "-f", "feat/001-t")
        self.assertEqual(S.act(r, "001", "missing", {"choice": "self"}, c)[0], 409)
        self.assertEqual(status(r, "001"), "in-review")
        self.assertEqual(c.log, [])

    def test_restart_cannot_publish_legacy_delivering_status(self):
        r = make([("001", "delivering", "alongside")], shots="")
        prepare_branch(r, "001", "clean")
        c = Calls()
        S.tick(r, live=[], hooks=c)
        self.assertEqual(status(r, "001"), "in-review")
        self.assertEqual(c.log, [])


class Suggest(unittest.TestCase):
    M = [{"id": "opencode-go/kimi-k2.7-code", "role": "worker", "worker": True}, {"id": "opencode-go/deepseek-v4-pro", "role": "reviewer"},
         {"id": "opencode-go/glm-5.3-flash", "role": "tester"}, {"id": "opencode-go/glm-5.3", "role": "router"}]

    def test_strongest_non_worker(self):
        self.assertEqual(S.suggest_reviewer(self.M, ["opencode-go"]), "opencode-go/deepseek-v4-pro")

    def test_provider_must_be_connected(self):
        self.assertIsNone(S.suggest_reviewer(self.M, ["other"]))
        m = self.M + [{"id": "anthropic/claude-opus-4", "role": ""}]
        self.assertEqual(S.suggest_reviewer(m, ["opencode-go", "anthropic"]), "anthropic/claude-opus-4")
        self.assertEqual(S.suggest_reviewer(m, ["opencode-go"]), "opencode-go/deepseek-v4-pro")

    def test_worker_only_falls_back_to_worker(self):
        self.assertEqual(S.suggest_reviewer([self.M[0]], None), "opencode-go/kimi-k2.7-code")
        self.assertIsNone(S.suggest_reviewer([], None))

    def test_never_flash_when_better_exists(self):
        self.assertNotIn("flash", S.suggest_reviewer([self.M[2], self.M[1]], None))

    def test_options_mark_one(self):
        cfg = {"models": {"worker": {"opencode": {"model": "opencode-go/kimi-k2.7-code"}}, "reviewer": {"opencode": {"model": "opencode-go/deepseek-v4-pro"}}}}
        o = S.review_options(cfg, False, ["opencode-go"], ["opencode-go/glm-5.3-flash"])
        self.assertEqual([m["suggested"] for m in o["models"]].count(True), 1)
        self.assertFalse(o["claude"]["enabled"])
        self.assertEqual(o["suggested"], "opencode-go/deepseek-v4-pro")


class Flow(StageTest):
    @mock.patch.object(S.subprocess, "Popen")
    def test_pause_resume_and_stop_only_exact_ticket(self, launch):
        r = make([("100", "in-progress", "alongside"), ("1000", "in-progress", "alongside")])
        self.assertEqual(S.act(r, "1000", "pause")[0], 200)
        self.assertEqual(launch.call_args.args[0][-3:], ["--ticket", "1000", str(r)])
        self.assertEqual([t["paused"] for t in S.annotate(r, S.rows(r))], [False, True])
        self.assertEqual(S.act(r, "100", "pause")[0], 200)
        self.assertEqual(launch.call_args.args[0][-3:], ["--ticket", "100", str(r)])
        self.assertEqual(S.paused_set(r), {"100", "1000"})
        self.assertEqual(S.act(r, "100", "resume")[0], 200)
        for ledger in ("router-state.json", "paused.json"):
            self.assertEqual(S.read_json(r / "job" / ledger)["paused"], ["1000"])
        S.stop_ticket_worker(r, "1000-invalid")
        self.assertEqual(launch.call_count, 2)

    @mock.patch.object(S, "stop_ticket_worker")
    def test_pause_and_resume(self, stop):
        r = make([("001", "ready", "alongside"), ("002", "draft", "alongside")])
        rr = str(r)
        tk = [{"id": "001", "status": "ready"}, {"id": "002", "status": "draft"}]
        S.annotate(rr, tk)
        self.assertFalse(tk[0]["paused"])
        self.assertIn("pause", [a["op"] for a in tk[0]["actions"]])      # a queued ticket can be paused
        self.assertEqual(S.act(rr, "001", "pause")[0], 200)
        S.annotate(rr, tk)
        self.assertTrue(tk[0]["paused"])
        self.assertEqual([a["op"] for a in tk[0]["actions"]][0], "resume")  # a paused ticket offers Resume first
        self.assertFalse(tk[1]["paused"])                                     # the other one is untouched
        self.assertIn("already paused", S.act(rr, "001", "pause")[1]["note"])   # pausing twice is harmless
        self.assertEqual(S.act(rr, "001", "resume")[0], 200)
        S.annotate(rr, tk)
        self.assertFalse(tk[0]["paused"])
        self.assertEqual(status(r, "001"), "ready")                           # pausing never changes the stage

    def test_happy_with_mockup(self):
        r = make([("001", "draft", "alongside")], mockup="**Mockup:** required")
        rr = str(r)
        c = Calls()
        self.assertEqual(S.act(rr, "001", "dispatch")[0], 200)
        self.assertEqual(status(r, "001"), "specifying")
        self.assertEqual(S.tick(rr, live=set()), [])  # the planner is still writing
        bp = r / "specs/tickets/BOARD.md"
        bp.write_text(bp.read_text().replace("| specifying", "| draft     "))  # the planner writes `draft` when its spec is done
        self.assertEqual(len(S.tick(rr, live=set(), hooks=c)), 1)
        self.assertEqual(status(r, "001"), "designing")
        S.act(rr, "001", "design", hooks=c)
        self.assertEqual(c.log, [("design", "001")])
        (r / "specs/tickets/001-t/mockup.html").write_text("<p>mockup</p>")     # what the designer leaves behind
        self.assertEqual(S.event(rr, "001", "design_done")[0], 200)
        self.assertEqual(status(r, "001"), "designing")                       # the mockup waits for the owner
        self.assertEqual(S.act(rr, "001", "approve_design")[0], 200)
        self.assertEqual(status(r, "001"), "todo")
        S.act(rr, "001", "dispatch")
        self.assertEqual(status(r, "001"), "ready")
        S.set_status(rr, "001", "in-progress")
        S.event(rr, "001", "worker_done")
        self.assertEqual(status(r, "001"), "in-review")
        S.act(rr, "001", "review", {"by": "model", "model": "p/m"}, hooks=c)
        sc = r / "specs/tickets/001-t/delivery/screens"
        sc.mkdir(parents=True)
        (sc / "01.png").write_bytes(b"x")
        prepare_branch(r, "001", "clean")
        S.event(rr, "001", "review_result", {"state": "clean"}, hooks=c)
        self.assertEqual(status(r, "001"), "in-review")
        self.assertNotIn(("deliver", "001"), c.log)
        args = decision(r, "001")
        self.assertEqual(S.act(rr, "001", "approve_delivery", args, hooks=c)[0], 200)
        self.assertEqual(S.act(rr, "001", "approve_delivery", args, hooks=c)[0], 409)
        self.assertEqual(c.log.count(("deliver", "001")), 1)
        self.assertEqual(status(r, "001"), "delivering")
        self.assertEqual(c.log[-1], ("deliver", "001"))
        S.event(rr, "001", "deliver_result", {"ok": True, "prUrl": "https://x/pr/1"})
        self.assertEqual(status(r, "001"), "done")
        self.assertEqual(S.load_sf(rr, "001")["prUrl"], "https://x/pr/1")

    def test_no_mockup_goes_to_todo_and_skip_design(self):
        r = make([("001", "specifying", "alongside"), ("002", "designing", "alongside")], mockup="**Mockup:** none")
        S.set_status(str(r), "001", "specifying", stage="plan")
        S.event(str(r), "001", "plan_done")
        self.assertEqual(status(r, "001"), "todo")
        S.act(str(r), "002", "skip_design")
        self.assertEqual(status(r, "002"), "todo")
        self.assertIn("Design skipped", S.read_rd(str(r), "002"))

    def test_skip_design_applies_only_to_the_current_requirement(self):
        r = make([("001", "designing", "alongside")], mockup="**Mockup:** required for signup")
        self.assertEqual(S.act(r, "001", "skip_design")[0], 200)
        self.assertEqual(S.act(r, "001", "dispatch")[1]["status"], "ready")
        self.assertFalse(S.mockup_required(r, "001"))
        self.assertFalse(S.mockup_approved(r, "001"))
        self.assertEqual(due(r), [("001", "001-t")])
        S.set_status(r, "001", "todo")
        rd = S.tdir(r, "001") / "rd.md"
        rd.write_text(rd.read_text().replace("signup", "checkout"))
        self.assertEqual(S.act(r, "001", "dispatch")[1]["status"], "designing")

    def test_named_model_retry_and_repeated_click(self):
        r = make([("001", "in-review", "alongside")])
        c = Calls()
        self.assertEqual(S.act(r, "001", "review", {"by": "model", "model": "provider/model"})[0], 200)
        self.assertEqual(S.event(r, "001", "review_result", {"state": "failed"})[0], 200)
        self.assertEqual(S.act(r, "001", "review_again", hooks=c)[0], 200)
        self.assertEqual(S.act(r, "001", "review_again", hooks=c)[0], 409)
        self.assertEqual(c.log, [("review", "001", "model", "provider/model")])

    def test_legacy_failed_model_review_offers_new_choice(self):
        r = make([("001", "in-review", "alongside")])
        S.set_status(r, "001", "in-review", review={"state": "failed", "by": "model"},
                     ask={"kind": "review-failed", "choices": [{"op": "review_again"}]})
        self.assertEqual(S.annotate(r, S.rows(r))[0]["actions"][0]["type"], "review-menu")
        self.assertEqual(S.act(r, "001", "review_again")[0], 409)
        self.assertEqual(S.act(r, "001", "review", {"by": "model", "model": "provider/model"})[0], 200)

    def test_dependency_blocks_dispatch(self):
        r = make([("001", "todo", "alongside"), ("002", "todo", "waits for 001: x")])
        code, body = S.act(str(r), "002", "dispatch")
        self.assertEqual(code, 409)
        self.assertIn("001", body["error"])
        t = S.annotate(str(r), [{"id": "002", "status": "todo", "runs": "waits for 001: x"}, {"id": "001", "status": "todo", "runs": "alongside"}])
        self.assertTrue(t[0]["actions"][0]["disabled"])
        S.set_status(str(r), "001", "done")
        self.assertEqual(S.act(str(r), "002", "dispatch")[0], 200)
        self.assertEqual(S.deps_of("after: 003, 005 - why"), ["003", "005"])

    def test_findings_fix_and_skip(self):
        r = make([("001", "in-review", "alongside"), ("002", "in-review", "alongside")])
        for t in ("001", "002"):
            S.act(str(r), t, "review", {"by": "claude"})
            S.event(str(r), t, "review_result", {"state": "findings", "findings": 2, "text": "1. bug A\n2. bug B"})
            self.assertTrue(S.load_sf(str(r), t)["ask"])
        S.act(str(r), "001", "fix")
        self.assertEqual((status(r, "001"), S.stage_of("ready", S.load_sf(str(r), "001"))), ("ready", "building"))
        self.assertIn("bug A", S.read_rd(str(r), "001"))
        prepare_branch(r, "002", "findings")
        S.act(str(r), "002", "skip_findings", hooks=Calls())
        S.act(r, "002", "approve_delivery", decision(r, "002"))
        self.assertEqual(status(r, "002"), "delivering")

    def test_missing_item_ask(self):
        r = make([("001", "in-review", "alongside"), ("002", "in-review", "alongside"), ("003", "in-review", "alongside")])
        for t in ("001", "002", "003"):
            prepare_branch(r, t)
            S.act(str(r), t, "skip_review")
            S.act(r, t, "approve_delivery", decision(r, t))
            self.assertEqual(S.load_sf(str(r), t)["ask"]["kind"], "missing")
            self.assertEqual(status(r, t), "delivering")
        c = Calls()
        S.act(str(r), "001", "missing", {"choice": "self"}, hooks=c)
        self.assertEqual(c.log, [("deliver", "001")])
        S.act(str(r), "002", "missing", {"choice": "ticket"})
        self.assertEqual(status(r, "002"), "ready")
        S.act(str(r), "003", "missing", {"choice": "done"})
        self.assertEqual(status(r, "003"), "done")

    def test_screens_present_delivers(self):
        r = make([("001", "in-review", "alongside")])
        sc = r / "specs/tickets/001-t/delivery/screens"
        sc.mkdir(parents=True)
        (sc / "01.png").write_bytes(b"x")
        c = Calls()
        prepare_branch(r, "001")
        S.act(str(r), "001", "skip_review", hooks=c)
        self.assertEqual(c.log, [])
        S.act(r, "001", "approve_delivery", decision(r, "001"), hooks=c)
        self.assertEqual(c.log, [("deliver", "001")])

    def test_reopen_from_done(self):
        r = make([("001", "done", "alongside")])
        self.assertEqual(S.act(str(r), "001", "note", {"note": ""})[0], 409)
        S.act(str(r), "001", "note", {"note": "there is a bug on save"})
        self.assertEqual(status(r, "001"), "ready")
        self.assertEqual(S.stage_of("ready", S.load_sf(str(r), "001")), "building")
        self.assertIn("there is a bug on save", S.read_rd(str(r), "001"))

    def test_needs_you_keeps_its_column(self):
        r = make([("001", "in-review", "alongside")])
        S.set_status(str(r), "001", "in-review")
        S.set_status(str(r), "001", "failed")
        self.assertEqual(S.stage_of("failed", S.load_sf(str(r), "001")), "review")
        t = S.annotate(str(r), [{"id": "001", "status": "failed", "runs": ""}])[0]
        self.assertTrue(t["needsYou"] and t["stage"] == "review")
        S.act(str(r), "001", "retry")
        self.assertEqual(status(r, "001"), "in-review")

    def test_worker_done_tick(self):
        r = make([("001", "in-progress", "alongside")])
        S.set_status(str(r), "001", "in-progress")
        d = r / "specs/tickets/001-t"
        self.assertEqual(S.tick(str(r), live=set()), [])
        time.sleep(1.1)
        (d / "results.json").write_text(json.dumps({"finishedAt": "2026-01-01T00:00:00Z"}))
        self.assertEqual(S.tick(str(r), live={"001"}), [])  # worker still live
        self.assertEqual(len(S.tick(str(r), live=set())), 1)
        self.assertEqual(status(r, "001"), "in-review")


class Guard(unittest.TestCase):
    def setUp(self):
        self.r = make([("001", "in-progress", "alongside"), ("002", "in-progress", "alongside")])
        self.root = str(self.r)
        S.set_status(self.root, "001", "in-progress")  # 002 stays a legacy ticket: no engine history
        self.later = time.time() + 60

    def board(self, tid, status):  # a board write by something that is not the engine
        bp = self.r / "specs/tickets/BOARD.md"
        bp.write_text(bp.read_text(encoding="utf-8").replace("| %s | Title %s | in-progress |" % (tid, tid), "| %s | Title %s | %s |" % (tid, tid, status)), encoding="utf-8")

    def test_foreign_stage_status_restored_and_logged(self):
        self.board("001", "done")
        self.assertEqual(S.guard(self.root, now_ts=self.later), ["001"])
        self.assertEqual(status(self.r, "001"), "in-progress")
        self.assertIn("001 board=done engine=in-progress", (self.r / "job/stage/violations.log").read_text(encoding="utf-8"))
        self.assertEqual(S.load_sf(self.root, "001")["status"], "in-progress")

    def test_legacy_ticket_never_flipped(self):
        self.board("002", "done")
        self.assertEqual(S.guard(self.root, now_ts=self.later), [])
        self.assertEqual(status(self.r, "002"), "done")
        self.assertFalse((self.r / "job/stage/violations.log").exists())

    def test_engine_and_other_statuses_left_alone(self):
        S.set_status(self.root, "001", "in-review")  # through the engine: sf matches
        self.assertEqual(S.guard(self.root, now_ts=self.later), [])
        S.set_status(self.root, "001", "in-progress")
        self.board("001", "blocked")  # not a stage-owned status: the worker's own flag
        self.assertEqual(S.guard(self.root, now_ts=self.later), [])
        self.assertEqual(status(self.r, "001"), "blocked")

    def test_grace_after_a_fresh_board_write(self):
        self.board("001", "done")
        self.assertEqual(S.guard(self.root), [])  # just written: a set_status caller may still be mid-write
        self.assertEqual(status(self.r, "001"), "done")

    def test_tick_runs_the_guard(self):
        import os
        self.board("001", "in-review")
        old = time.time() - 60
        os.utime(self.r / "specs/tickets/BOARD.md", (old, old))
        S.tick(self.root, live={"001"})
        self.assertEqual(status(self.r, "001"), "in-progress")


if __name__ == "__main__":
    unittest.main()
