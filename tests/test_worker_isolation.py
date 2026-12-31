"""Exercise dispatch, pause and automatic cleanup with disposable repositories and synthetic OpenCode sessions."""
import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from tests.test_codex_runtime import DISPATCH, SESSIONS as ws, load

stop = load("wv_stop_isolation", "wv-stop.py")


class Project(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.object(Path, "home", return_value=self.home))
        self.enterContext(mock.patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                                         OPENCODE_DB=str(self.home / "sessions.db")))
        self.root = self.home / "shop"
        self.board = self.root / "specs/tickets/BOARD.md"
        self.board.parent.mkdir(parents=True)
        self.registry = self.home / ".workov/fleets.json"
        self.registry.parent.mkdir()
        self.register(self.root)
        (self.registry.parent / "hub.json").write_text(json.dumps({"root": str(self.root)}))
        (self.root / "specs/worker-fleet.config.json").write_text('{"concurrency":{"maxParallelWorkers":1}}')

    def register(self, *projects):
        self.registry.write_text(json.dumps([{"name": d.name, "root": str(d)} for d in projects]), encoding="utf-8-sig")

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.root), *args], check=True, capture_output=True).stdout

    def init(self):
        self.git("init", "-b", "main")
        for f in ("a.txt", "b.txt", "binary", "delete"):
            (self.root / f).write_bytes(b"old\n")
            self.git("add", f)
        self.git("-c", "user.name=Test", "-c", "user.email=x@example.invalid", "commit", "-m", "base")

    def worktree(self, tid):
        folder = self.home / "shop-tickets" / (tid + "-build")
        self.git("worktree", "add", "-b", "feat/" + folder.name, str(folder))
        return folder


class Reaping(Project):
    def setUp(self):
        super().setUp()
        self.db = self.enterContext(contextlib.closing(sqlite3.connect(os.environ["OPENCODE_DB"])))
        self.db.execute("CREATE TABLE session_v2(id,title,directory,time_created,time_updated,parent_id,agent,time_archived)")
        self.enterContext(mock.patch.object(ws, "worker_procs", return_value=set()))
        self.board.write_text("| 012 | Example | done | solo | alongside |\n")

    def session(self, sid, root, tid="012"):
        now = int(time.time() * 1000)
        self.db.execute("INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?, NULL, 'worker', NULL)",
                        (sid, "Worker for ticket " + tid, str(root), now, now))
        self.db.commit()

    def test_sibling_and_stale_tree_not_owned_but_real_linked_worktree_is(self):
        self.init()
        sibling = self.home / "shop-admin"
        sibling.mkdir()
        self.session("ses_sibling", sibling)
        self.session("ses_neutral_prefix", ws.NEUTRAL + "-other")
        self.session("ses_lookalike", self.home / "shop-012-cart")
        wt = self.worktree("012")
        subdir = wt / "src"
        subdir.mkdir()
        self.session("ses_linked", subdir)
        self.assertEqual(list(ws.doomed()[1]), ["ses_linked"])
        (wt / ".git").unlink()
        self.git("init", "-b", "feat/012-build", cwd=wt)
        self.assertEqual(ws.doomed()[1], {})

    def test_nested_linked_checkout_takes_precedence_over_outer_project(self):
        self.init()
        app = self.home / "app"
        app.mkdir()
        self.git("init", "-b", "main", cwd=app)
        self.git("-c", "user.name=Test", "-c", "user.email=x@example.invalid", "commit", "--allow-empty", "-m", "app", cwd=app)
        (app / "specs/tickets").mkdir(parents=True)
        (app / "specs/tickets/BOARD.md").write_text("| 012 | App | in-progress | solo | alongside |\n")
        nested = self.root / "nested"
        self.git("worktree", "add", "-b", "feat/012-app", str(nested), cwd=app)
        (nested / "src").mkdir()
        self.session("ses_app", nested / "src")
        self.register(self.root, app)
        live, bad = ws.doomed()
        self.assertEqual([x["fleet"] for x in live], ["app"])
        self.assertEqual(bad, {})
        self.register(self.root)
        self.assertEqual(ws.doomed(), ([], {}))

    def test_independent_nested_repo_does_not_inherit_the_outer_board(self):
        self.init()
        nested = self.root / "unrelated"
        nested.mkdir()
        self.git("init", "-b", "main", cwd=nested)
        self.session("ses_nested", nested)
        self.session("ses_owned", self.board.parent)
        live, bad = ws.doomed()
        self.assertEqual([x["id"] for x in live], ["ses_owned"])
        self.assertEqual(list(bad), ["ses_owned"])

    def test_same_id_two_projects_and_neutral_ambiguity(self):
        other = self.home / "shop-admin"
        (other / "specs/tickets").mkdir(parents=True)
        (other / "specs/tickets/BOARD.md").write_text("| 012 | Other | IN-PROGRESS | solo | alongside |\n")
        self.register(self.root, other)
        self.session("ses_neutral", ws.NEUTRAL)
        self.session("ses_keep", other)
        self.session("ses_done", self.root)
        with mock.patch.object(sys, "argv", ["wv-sessions.py", "reap"]), mock.patch.object(subprocess, "run") as run:
            self.assertEqual(ws.main(), 0)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][1:], ["session", "delete", "ses_done"])

    def test_unreliable_board_never_authorizes_delete_even_for_duplicates(self):
        self.session("ses_a", self.root)
        self.session("ses_b", self.root)
        self.board.unlink()
        self.assertEqual(ws.doomed()[1], {})
        for data in (b"\xff", b"| 012 | X | done |", b"| 012 | X | merge? | solo | now |\n",
                     b"| 013 | X | done | solo | now |\n", b"| 012 | X | done | solo | now |\n| 013 |",
                     b"| 012 | X | done | solo | now |\n| 012 | X | ready | solo | now |\n"):
            with self.subTest(data=data):
                self.board.write_bytes(data)
                self.assertEqual(ws.doomed()[1], {})

    def test_mixed_case_and_four_digit_ids(self):
        self.session("ses_long", self.root, "1000")
        self.session("ses_short", self.root, "100")
        self.board.write_text("| 1000 | X | In-PrOgReSs | solo | now |\n| 100 | Y | DONE | solo | now |\n", encoding="utf-8-sig")
        self.assertEqual(list(ws.doomed()[1]), ["ses_short"])


class Pause(Project):
    def test_pause_scopes_processes_and_recoverable_patch_without_touching_either_index(self):
        self.init()
        wt, other = self.worktree("1000"), self.worktree("100")
        (wt / "a.txt").write_bytes(b"staged\n")
        self.git("add", "a.txt", cwd=wt)
        (wt / "b.txt").write_bytes(b"staged before edits\n")
        self.git("add", "b.txt", cwd=wt)
        (wt / "b.txt").write_bytes(b"unstaged\n")
        (wt / "binary").write_bytes(b"\xff\x00\x02")
        (wt / "delete").unlink()
        (wt / "untracked.bin").write_bytes(b"\x00\x01\xff\xfe")
        (other / "unrelated").write_bytes(b"do not stage")
        indexes = [Path(os.fsdecode(self.git("rev-parse", "--git-path", "index", cwd=d)).strip()) for d in (wt, other)]
        before = [idx.read_bytes() for idx in indexes]
        plist = [{"ProcessId": pid, "ParentProcessId": 0, "Name": "node", "CommandLine": f"node {d}/run.js"}
                 for pid, d in ((99999990, wt), (99999991, other))]
        history = self.registry.parent / "history"
        with mock.patch.object(stop, "procs", return_value=plist), mock.patch.object(stop, "kill") as kill, \
                mock.patch.object(stop, "neutral_sessions", return_value=[]), mock.patch.object(stop, "stop_sessions") as sessions:
            sessions.return_value = 0
            stop.stop_ticket(self.root, "1000", True)
            self.assertFalse(history.exists())
            kill.assert_not_called()
            self.assertEqual([idx.read_bytes() for idx in indexes], before)
            stop.stop_ticket(self.root, "1000", False)
            kill.assert_called_once()
            self.assertEqual(kill.call_args.args[0], 99999990)
            self.assertEqual([Path(d) for d in sessions.call_args.args[0]], [wt])
        self.assertEqual([idx.read_bytes() for idx in indexes], before)
        patch, = history.rglob("*.patch")
        recovered = self.worktree("101")
        self.git("apply", str(patch), cwd=recovered)
        self.git("apply", "--cached", str(patch.with_suffix(".patch.index")), cwd=recovered)
        self.assertEqual(self.git("show", ":b.txt", cwd=recovered), b"staged before edits\n")
        self.assertEqual(self.git("diff", "--cached", cwd=recovered), self.git("diff", "--cached", cwd=wt))
        for f in ("a.txt", "b.txt", "binary", "untracked.bin"):
            self.assertEqual((recovered / f).read_bytes(), (wt / f).read_bytes())
        self.assertFalse((recovered / "delete").exists())
        self.assertFalse((recovered / "unrelated").exists())
        self.assertEqual(stop.roots([]), [self.root.as_posix()])


class Scheduling(Project):
    def test_exact_dependencies_and_pause_id(self):
        for tid in ("1000", "100", "1001"):
            (self.board.parent / (tid + "-x")).mkdir()
        self.board.write_text("| 100 | X | READY | Solo | after: 1000 |\n| 1000 | Y | ready | solo | now |\n"
                              "| 1001 | Z | ready | solo | now |\n", encoding="utf-8-sig")
        (self.root / "job").mkdir()
        (self.root / "job/paused.json").write_text('{"paused":["1001-x"]}')
        with mock.patch.object(DISPATCH.ws, "live", return_value=[]), mock.patch.object(DISPATCH, "mockup_missing", return_value=False):
            self.assertEqual(DISPATCH.due(self.root, 3), [("1000", "1000-x")])
            self.board.write_text(self.board.read_text(encoding="utf-8-sig").replace("Y | ready", "Y | DONE"))
            self.assertEqual(DISPATCH.due(self.root, 3), [("100", "100-x")])

    @unittest.skipIf(os.name == "nt", "case-sensitive project paths")
    def test_workers_in_projects_differing_only_in_case_use_two_slots(self):
        other = self.home / "Shop"
        self.register(self.root, other)
        lines = [f"Build ticket 012 solo. Project folder (work only inside it): {d}. Ticket folder path x"
                 for d in (self.root, other)]
        with mock.patch.object(ws, "posix_cmds", return_value=lines):
            self.assertEqual(ws.worker_procs(), {(str(self.root), "012"), (str(other), "012")})
            self.assertEqual(ws.slots_used(), 2)

    @unittest.skipIf(os.name == "nt", "ps command-line fixtures")
    def test_helpers_with_the_same_number_are_separate_jobs(self):
        other = self.home / "other shop"
        lines = [f'node "{d}/.claude/scripts/review.cjs" 1000 --by claude' for d in (self.root, other)]
        with mock.patch.object(ws, "posix_cmds", return_value=lines):
            self.assertEqual(ws.slots_used(), 2)
            self.assertEqual(ws.helper_jobs(self.root), [("review", "1000")])
            self.assertEqual(ws.helper_jobs(other), [("review", "1000")])
            self.assertEqual(ws.helper_jobs(self.home / "third"), [])

    @unittest.skipIf(os.name == "nt", "ps command-line fixtures")
    def test_parallel_review_process_counts_both_providers(self):
        lines = [f'node "{self.root}/.claude/scripts/review.cjs" 1000 --by both --model sonnet']
        with mock.patch.object(ws, "posix_cmds", return_value=lines):
            self.assertEqual(ws.slots_used(), 2)
            self.assertEqual(ws.helper_jobs(self.root), [("review", "1000"), ("review-fleet", "1000")])
            with mock.patch.object(ws, "pool_cap", return_value=3):
                with ws.agent_slot(self.root, "review-both", "1001") as available:
                    self.assertFalse(available)
                with ws.agent_slot(self.root, "plan", "1001") as available:
                    self.assertTrue(available)

    def test_parallel_review_reserves_and_releases_both_slots_atomically(self):
        with mock.patch.object(ws, "_running_jobs", return_value=[]):
            with ws.agent_slot(self.root, "review-both", "012") as available:
                self.assertFalse(available)
            with mock.patch.object(ws, "pool_cap", return_value=2):
                with ws.agent_slot(self.root, "review-both", "012") as available:
                    self.assertTrue(available)
                    with ws.agent_slot(self.root, "mockup", "013") as another:
                        self.assertFalse(another)
                ws.release_slot(self.root, "review-both", "012")
                with ws.agent_slot(self.root, "review-both", "012") as available:
                    self.assertTrue(available)

    def test_only_one_concurrent_launch_can_reserve_the_last_slot(self):
        start = threading.Barrier(2)
        def request(kind):
            start.wait(timeout=10)
            with ws.agent_slot(self.root, kind, "012") as available:
                return available
        with mock.patch.object(ws, "_running_jobs", return_value=[]), ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = dict(zip(("mockup", "review"), pool.map(request, ("mockup", "review"))))
            self.assertEqual(sum(outcomes.values()), 1)
            winner = next(k for k, v in outcomes.items() if v)
            ws.release_slot(self.root, winner, "012")
            with ws.agent_slot(self.root, "plan", "1000") as available:
                self.assertTrue(available)

    def test_unknown_capacity_never_allows_launch(self):
        with mock.patch.object(ws, "worker_procs", return_value=None), mock.patch.object(ws, "_helper_processes", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "process list"):
                with ws.agent_slot(self.root, "plan", "1000"):
                    self.fail("unavailable process count permitted a launch")
