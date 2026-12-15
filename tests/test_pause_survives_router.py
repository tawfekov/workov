"""A paused ticket stays paused when the router rewrites router-state.json without the list (python -m unittest tests.test_pause_survives_router)."""
import json
import tempfile
import unittest
from pathlib import Path

from tests.test_claude_runtime import load

STAGE = load("wv_stage_pz", "wv-stage.py")
SESS = load("wv_sessions_pz", "wv-sessions.py")


class PauseSurvivesRouter(unittest.TestCase):
    def test_router_dropping_the_ledger_list_does_not_unpause(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "job").mkdir()
            STAGE.set_paused(d, "014", True)
            STAGE.set_paused(d, "015", True)
            # the router rewrites its ledger by hand and leaves the list out
            (Path(d) / "job" / "router-state.json").write_text(json.dumps({"dispatched": [], "updatedAt": "x"}), encoding="utf-8")
            self.assertEqual(SESS.paused_nums(d), {"014", "015"})
            self.assertEqual(STAGE.paused_set(d), {"014", "015"})

    def test_resume_clears_both_copies(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "job").mkdir()
            STAGE.set_paused(d, "014", True)
            STAGE.set_paused(d, "014", False)
            self.assertEqual(SESS.paused_nums(d), set())


if __name__ == "__main__":
    unittest.main()
