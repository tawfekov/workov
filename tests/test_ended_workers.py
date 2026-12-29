"""Workers of finished tickets leave the board and the Ports page: python -m unittest tests.test_ended_workers"""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
SCRIPTS = KIT / "hub-files" / ".claude" / "scripts"
sys.path[:0] = [str(SCRIPTS), str(KIT / "vendor" / "worker-fleet" / ".claude" / "scripts")]  # an installation has both in one folder
spec = importlib.util.spec_from_file_location("dashboard_ended_t", SCRIPTS / "dashboard-server.py")
ds = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ds)

BOARD = [{"id": "003", "title": "a", "status": "done"}, {"id": "004", "title": "b", "status": "in-progress"}, {"id": "005", "title": "c", "status": "blocked"}]
OLD = 5 * 86400


def worker(ticket, age=OLD, **more):
    return dict({"ticket": ticket, "phase": "building", "role": "worker", "isActive": True, "heartbeatAgeSec": age}, **more)


class Ended(unittest.TestCase):
    def left(self, *workers, board=BOARD):
        return [w["ticket"] for w in ds.wv_drop_ended(list(workers), board)]

    def test_a_worker_of_a_done_ticket_has_ended(self):
        self.assertEqual(self.left(worker("003-login"), worker("003"), worker("EJA-003-login")), [])

    def test_a_worker_of_a_ticket_that_left_the_board_has_ended(self):
        self.assertEqual(self.left(worker("009-gone")), [])

    def test_a_quiet_worker_of_an_open_ticket_stays_as_stalled(self):
        self.assertEqual(self.left(worker("004-cart"), worker("005-pay")), ["004-cart", "005-pay"])

    def test_a_worker_that_still_reports_stays(self):
        self.assertEqual(self.left(worker("003-login", age=60), worker("009-new", age=60)), ["003-login", "009-new"])

    def test_writers_unreadable_ids_and_a_missing_board_change_nothing(self):
        self.assertEqual(self.left(worker("003", role="writer"), worker("notes")), ["003", "notes"])
        self.assertEqual(self.left(worker("003"), board=[]), ["003"])

    def test_the_ports_page_reads_the_files_of_a_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "specs" / "tickets").mkdir(parents=True)
            (root / "job").mkdir()
            (root / "specs" / "tickets" / "BOARD.md").write_text("| 003 | Login | done |\n| 004 | Cart | in-progress |\n", encoding="utf-8")
            for t in ("003-login", "004-cart"):
                f = root / "job" / ("status-" + t + ".json")
                f.write_text(json.dumps({"ticket": t, "phase": "building"}), encoding="utf-8")
                os.utime(f, (time.time() - OLD,) * 2)
            ds._WV_CTX.root = str(root)
            try:
                rows = ds.build_worker_port_rows(ds.get_worker_statuses())
            finally:
                ds._WV_CTX.root = None
        self.assertEqual([(r["ticket"], r["stalled"]) for r in rows], [("004", True)])


if __name__ == "__main__":
    unittest.main()
