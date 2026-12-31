"""Saved runtime choices must survive a UTF-8 byte order mark in the hub or project config."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

from tests import test_claude_runtime
from tests.test_ended_workers import ds


class RuntimeConfig(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(Path, "home", return_value=self.home))
        self.hub = self.home / "hub"
        self.project = self.home / "shop"
        self.enterContext(mock.patch.object(ds, "_WV_BASE_ROOT", self.hub))
        self.enterContext(mock.patch.object(ds, "WV_FLEETS_FILE", self.home / ".workov/fleets.json"))
        ds.WV_FLEETS_FILE.parent.mkdir()
        ds.WV_FLEETS_FILE.write_text(json.dumps([{"name": "Shop", "root": str(self.project)}]), encoding="utf-8")
        (self.home / ".workov/hub.json").write_text(json.dumps({"root": str(self.hub)}), encoding="utf-8")
        self.config = Path("specs/worker-fleet.config.json")
        for root in (self.hub, self.project):
            (root / "specs").mkdir(parents=True)
            data = {"project": root.name, "models": {"worker": {"runtime": "codex", "codex": {"model": "gpt-x"}}}}
            (root / self.config).write_text(json.dumps(data), encoding="utf-8-sig")

    def pick(self):
        turn = Path(__file__).resolve().parents[1] / "wv-bin/wv-turn.py"
        return subprocess.run([sys.executable, str(turn), "--pick", "--peek"], timeout=10,
                              env={**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home)},
                              capture_output=True, text=True)

    def test_registry_and_ticket_ids_agree_across_dashboard_and_router(self):
        tickets = self.project / "specs/tickets"
        for slug in ("100-other", "1000-large"):
            (tickets / slug).mkdir(parents=True)
        board = "| 100 | Old | DONE | solo | alongside |\n| 1000 | New | READY | solo | after: 100 |\n"
        (tickets / "BOARD.md").write_text(board, encoding="utf-8")
        rows = [{"name": "Shop", "root": str(self.project)}]
        for encoding in ("utf-8-sig", "utf-8"):
            with self.subTest(encoding=encoding):
                ds.WV_FLEETS_FILE.write_text(json.dumps(rows), encoding=encoding)
                self.assertIn("Shop", [f["name"] for f in ds.wv_fleets()])
                self.assertEqual(ds.wv_settings_projects(), rows)
                self.assertEqual(ds.wv_settings_target(None, "ticket", "Shop", "1000-large")[1], "1000")
                row = ds.wv_fleet_rows(str(self.project))[-1]
                self.assertEqual((row["id"], row["status"], row["deps"]), ("1000", "ready", ["100"]))
                self.assertEqual(ds.parse_runs_deps("after: 1000 + 100"), ["1000", "100"])
                self.assertEqual(ds.wv_project_fleet({"project": "Shop", "on": False})[0], 200)
                self.assertEqual(self.pick().returncode, 1)
                self.assertEqual(ds.wv_project_fleet({"project": "Shop", "on": True})[0], 200)
                result = self.pick()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stdout.strip().split("\t"), ["run", "Shop", self.project.as_posix()])

    def test_invalid_registry_is_reported_separately_from_empty(self):
        ds.WV_FLEETS_FILE.write_text("[]", encoding="utf-8")
        empty = self.pick()
        ds.WV_FLEETS_FILE.write_text("[", encoding="utf-8")
        invalid = self.pick()
        self.assertNotEqual(invalid.stdout, empty.stdout)
        self.assertIn("fleets.json", invalid.stdout)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertEqual(ds.wv_project_fleet({"project": "Shop", "on": False})[0], 503)

    def test_antigravity_path_matches_worker(self):
        name = "agy.exe" if os.name == "nt" else "agy"
        home = self.home / ".gemini/bin" / name
        system = self.home / "bin" / name
        for exe in (home, system):
            exe.parent.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"PATH": str(system.parent)}):
            for installed, expected in (((system, home), system), ((home,), home), ((system,), system)):
                with self.subTest(installed=installed):
                    for exe in (home, system):
                        exe.unlink(missing_ok=True)
                        if exe in installed:
                            exe.touch(mode=0o755)
                    self.assertEqual(Path(ds.wv_gemini_exe()), expected)
                    self.assertEqual(Path(test_claude_runtime.DISPATCH.agy_exe()), expected)

    def test_session_directories_are_scoped_to_the_project(self):
        self.assertTrue(ds._wv_under(self.project / "src", self.project))
        self.assertFalse(ds._wv_under(self.home / "shop-admin", self.project))
        if os.name != "nt":
            self.assertFalse(ds._wv_under(self.home / "Shop", self.project))

    def test_legacy_review_reserves_capacity_before_writing_running_state(self):
        stage = mock.Mock()
        stage.incomplete_note.return_value = ""
        stage.agent_slot.return_value = nullcontext(False)
        with mock.patch.object(ds, "wv_stage_mod", return_value=stage), \
                mock.patch.object(ds, "wv_entry", return_value={"branch": "feat/1000-x"}), \
                mock.patch.object(ds, "wv_board", return_value=[{"id": "1000", "status": "in-review"}]), \
                mock.patch.object(ds, "wv_review_info", return_value={"state": "none"}), \
                mock.patch.object(ds, "wv_branch_head", return_value="abc"), \
                mock.patch.object(subprocess, "Popen") as start:
            (self.hub / "job").mkdir()
            self.assertEqual(ds.wv_review("1000", "both")[0], 409)
            stage.agent_slot.assert_called_once_with(ds.REPO_ROOT, "review-both", "1000")
            self.assertFalse(ds.wv_review_state_file("1000").exists())
            start.assert_not_called()
            stage.agent_slot.return_value = nullcontext(True)
            self.assertEqual(ds.wv_review("1000", "fleet")[0], 200)
            self.assertEqual(start.call_args.args[0], ["node", str(self.hub / ".claude/scripts/review.cjs"),
                                                      "1000", "--by", "fleet"])

    def test_worker_reads_selected_runtime(self):
        dispatch = test_claude_runtime.DISPATCH
        self.assertEqual(dispatch.worker_runtime(self.project, "012-task", dispatch.hub_cfg()), ("codex", "gpt-x"))

    def test_dashboard_saves_and_mirrors_only_models(self):
        self.assertEqual(ds.get_config()["project"], "hub")
        self.assertEqual(ds.wv_set_codex("router", "default")[0], 200)
        for root in (self.hub, self.project):
            config = json.loads((root / self.config).read_text(encoding="utf-8-sig"))
            self.assertEqual(config["project"], root.name)
            self.assertEqual(config["models"]["worker"]["codex"]["model"], "gpt-x")
            self.assertEqual(config["models"]["router"]["runtime"], "codex")


if __name__ == "__main__":
    unittest.main()
