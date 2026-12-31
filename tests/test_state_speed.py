"""What keeps /api/state fast with many projects, and still right: python -m unittest tests.test_state_speed"""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.test_ended_workers import ds


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True)


class Worktrees(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name)) / "shop"
        self.root.mkdir()
        git(self.root, "init", "-b", "main")
        git(self.root, "commit", "--allow-empty", "-m", "first")
        ds._WV_CTX.root = str(self.root)
        self.addCleanup(setattr, ds._WV_CTX, "root", None)

    def same(self):
        key = lambda rows: sorted((os.path.normcase(os.path.realpath(w["path"])), w.get("branch", "")) for w in rows)  # noqa: E731
        self.assertEqual(key(ds.wv_worktree_folders()), key(ds.get_worktrees()))

    def test_the_files_say_what_git_says(self):
        self.same()
        git(self.root, "worktree", "add", "-b", "feat/003-cart", str(self.root.parent / "003-cart"))
        git(self.root, "worktree", "add", "--detach", str(self.root.parent / "look"))
        self.same()
        self.assertEqual(len(ds.wv_worktree_folders()), 3)

    def test_a_project_that_is_a_worktree_itself_is_left_to_git(self):
        other = self.root.parent / "004-pay"
        git(self.root, "worktree", "add", "-b", "feat/004-pay", str(other))
        ds._WV_CTX.root = str(other)
        self.same()

    def test_no_git_is_started_for_a_normal_project(self):
        with mock.patch.object(ds.subprocess, "run", side_effect=AssertionError("git was started")):
            self.assertEqual(ds.wv_worktree_folders()[0]["branch"], "main")


class Shared(unittest.TestCase):
    def test_standalone_state_reflects_a_heartbeat_immediately(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ds, "WV_FLEETS_FILE", Path(tmp) / "missing.json"), \
                mock.patch.object(ds, "get_worker_statuses", side_effect=[[], [{"ticket": "050"}]]):
            self.assertEqual(ds.wv_workers_for_page(), [])
            self.assertEqual(ds.wv_workers_for_page(), [{"ticket": "050"}])

    def test_a_page_cannot_change_the_shared_workers(self):
        with mock.patch.object(ds, "WV_FLEETS_FILE", Path(__file__)), \
                mock.patch.object(ds, "get_worker_statuses", return_value=[{"ticket": "001"}]) as scan:
            ds.wv_workers_for_page()[0]["budget"] = 5
            self.assertEqual(ds.wv_workers_for_page(), [{"ticket": "001"}])
            scan.assert_called_once()

    def test_a_reset_baseline_shows_at_once(self):
        with mock.patch.object(ds.telemetry_mod, "read_baseline", side_effect=["a", "a", "b"]), \
                mock.patch.object(ds, "get_telemetry_data", side_effect=[{"n": 1}, {"n": 2}]):
            self.assertEqual([ds.wv_telemetry_for_page()["n"] for _ in range(3)], [1, 1, 2])


class Models(unittest.TestCase):
    def ask(self, cache, disk=None):
        """(the answer, whether the caller waited for OpenCode, whether OpenCode was asked)"""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "job").mkdir()
            if disk:
                (Path(tmp) / "job" / "provider-models.json").write_text(json.dumps(disk), encoding="utf-8")
            asked, me = [], threading.current_thread()
            done = threading.Event()

            def run(*_a, **_k):
                asked.append(threading.current_thread())
                done.set()
                return mock.Mock(stdout="new/model\n")
            with mock.patch.object(ds, "REPO_ROOT", Path(tmp)), mock.patch.object(ds, "_wv_models_cache", cache), mock.patch.object(ds.subprocess, "run", run):
                got = ds.wv_model_list()
                done.wait(2 if cache[1] != ["fresh/model"] else 0.2)
                for thread in asked:
                    if thread is not me:
                        thread.join(2)
                        self.assertFalse(thread.is_alive())
            return got, me in asked, bool(asked)

    def test_after_a_start_the_saved_list_answers_at_once(self):
        self.assertEqual(self.ask([None, []], ["old/model"]), (["old/model"], False, True))

    def test_a_first_installation_waits_for_the_list(self):
        self.assertEqual(self.ask([None, []]), (["new/model"], True, True))

    def test_an_old_list_answers_while_it_is_read_again(self):
        self.assertEqual(self.ask([time.time() - 900, ["old/model"]]), (["old/model"], False, True))

    def test_after_a_change_of_the_providers_the_new_list_is_read_first(self):
        self.assertEqual(self.ask([0, ["old/model"]]), (["new/model"], True, True))

    def test_a_fresh_list_is_not_read_again(self):
        self.assertEqual(self.ask([time.time(), ["fresh/model"]]), (["fresh/model"], False, False))

    def test_late_background_query_cannot_undo_a_manual_refresh(self):
        started, release = threading.Event(), threading.Event()
        background = []

        def query(*args, **kwargs):
            if not started.is_set():
                background.append(threading.current_thread())
                started.set()
                release.wait(5)
                return mock.Mock(stdout="old/model\n")
            return mock.Mock(stdout="new/model\n")

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ds, "REPO_ROOT", Path(tmp)), \
                mock.patch.object(ds, "_wv_models_cache", [time.time() - 900, ["cached/model"]]), \
                mock.patch.object(ds.subprocess, "run", query):
            (Path(tmp) / "job").mkdir()
            self.assertEqual(ds.wv_model_list(), ["cached/model"])
            self.assertTrue(started.wait(2))
            try:
                status, result = ds.wv_run_action("wv_refresh_models", {}, "")
                self.assertEqual((status, result["models"]), (200, 1))
            finally:
                release.set()
                background[0].join(2)
            self.assertFalse(background[0].is_alive())
            self.assertEqual(ds.wv_model_list(), ["new/model"])
            saved = (Path(tmp) / "job" / "provider-models.json").read_text(encoding="utf-8")
            self.assertEqual(json.loads(saved), ["new/model"])


if __name__ == "__main__":
    unittest.main()
