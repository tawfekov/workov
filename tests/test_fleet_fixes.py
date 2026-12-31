"""The process, path and settings rules of the fleet scripts that broke on Linux and macOS or lost work: python -m unittest tests.test_fleet_fixes"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BIN = Path(__file__).resolve().parent.parent / "wv-bin"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_t", BIN / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Sessions(unittest.TestCase):
    def test_worker_and_helper_command_lines(self):
        s = load("wv-sessions")
        self.assertEqual(s.worker_of("claude -p Build ticket 012 solo. Project folder (work only inside it): /home/a/Shop. Ticket folder path x"), ("/home/a/shop" if os.name == "nt" else "/home/a/Shop", "012"))
        self.assertEqual(s.worker_of("python3 -I /h/.wv-bin/wv-feed.py /home/a/My Shop/job/inbox/007.jsonl"), ("/home/a/my shop" if os.name == "nt" else "/home/a/My Shop", "007"))
        self.assertIsNone(s.worker_of("vim notes.txt"))
        self.assertEqual(s.HELPER.search('node "C:/a b/plan.cjs" 003-x').groups(), ("plan", "003"))

    @unittest.skipIf(os.name == "nt", "reads ps")
    def test_real_process_is_seen(self):
        s = load("wv-sessions")
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "review.cjs", "041-x"])
        try:
            self.assertIn(("review", "041"), s.helper_jobs())
            self.assertIsNotNone(s.worker_procs())
        finally:
            p.kill()
            p.wait()


class Stop(unittest.TestCase):
    def test_one_project_never_matches_another(self):
        s = load("wv-stop")
        self.assertTrue(s.owns("/a/shop", "/a/shop/src"))
        self.assertTrue(s.owns("/a/shop", "/a/shop-012-cart"))
        self.assertFalse(s.owns("/a/shop", "/a/shop-admin"))
        m = s.named("/a/shop")
        for hit in ("node /a/shop/x.js", "claude (work only inside it): /a/shop. ticket", 'cd "/a/shop"', "vite /a/shop-012-cart/src", "git -c /a/shop"):
            self.assertTrue(m.search(hit), hit)
        for miss in ("node /a/shop-admin/x.js", "node /a/shop2/x.js", "node /a/shop.old/x.js"):
            self.assertFalse(m.search(miss), miss)

    def test_paths_keep_their_spelling(self):
        self.assertEqual(load("wv-stop").roots(["/Home/A/Shop/"]), ["/Home/A/Shop"])

    def test_family_spares_the_caller(self):
        ps = [{"ProcessId": a, "ParentProcessId": b} for a, b in ((2, 1), (3, 2), (4, 3), (5, 2), (9, 8))]
        self.assertEqual(sorted(load("wv-stop").family(2, ps, {5})), [2, 3, 4])

    @unittest.skipIf(os.name == "nt", "taskkill does this on Windows")
    def test_children_die_too(self):
        s = load("wv-stop")
        code = "import subprocess,sys;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);print(p.pid,flush=True);p.wait()"
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        child = int(p.stdout.readline())
        s.kill(p.pid, s.procs(), {os.getpid()})
        p.wait()
        p.stdout.close()
        for _ in range(50):
            # a killed child may stay as a zombie until init collects it
            st = subprocess.run(["ps", "-o", "stat=", "-p", str(child)], capture_output=True, text=True).stdout.strip()
            if not st or st.startswith("Z"):
                return
            time.sleep(0.1)
        self.fail("the child is still running")


class Plan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "job" / "logs").mkdir(parents=True)
        self.brief = self.root / "b.md"
        self.brief.write_text("x")
        os.utime(self.brief, (time.time() - 100,) * 2)
        self.p = load("wv-plan")

    def tearDown(self):
        self.tmp.cleanup()

    def t(self, **k):
        return dict({"num": "001", "root": str(self.root), "brief": self.brief, "phase": "", "size": 0, "hb": True, "note": ""}, **k)

    def test_a_question_waits_for_the_owner(self):
        self.assertEqual(self.p.state_of(self.t(phase="waiting-user", note="Which colour?"), set()), "needs you")

    def test_a_broken_writer_is_not_restarted_for_ever(self):
        t = self.t(phase="waiting-user", note="planner stopped (exit 1)")
        self.assertEqual(self.p.state_of(t, set()), "waiting for a slot")
        self.p.tries_file(t).write_text("3")
        self.assertEqual(self.p.state_of(t, set()), "needs you")
        os.utime(self.brief, (time.time() + 100,) * 2)  # a new brief counts from zero
        self.assertEqual(self.p.state_of(t, set()), "waiting for a slot")

    def test_unknown_processes_start_nothing(self):
        root = str(self.root)
        tickets = self.root / "specs" / "tickets"
        (tickets / "001-topic").mkdir(parents=True)
        (tickets / "BOARD.md").write_text("| 001 | Topic | specifying | solo | alongside |\n")
        (self.root / "job/briefs").mkdir()
        (self.root / "job/briefs/001.md").write_text("A waiting request")
        ticket, = self.p.tickets(root)
        self.assertEqual(self.p.state_of(ticket, set()), "waiting for a slot")
        with mock.patch.object(self.p.ws, "fleets", return_value=[("demo", root)]), \
                mock.patch.object(self.p.ws, "slots_used", side_effect=RuntimeError("capacity unknown")) as slots, \
                mock.patch.object(self.p, "procs", return_value=None) as processes, \
                mock.patch.object(self.p, "start_writer") as start, mock.patch.object(sys, "argv", ["wv-plan.py"]):
            self.p._main()
            processes.assert_called_once_with(root)
            start.assert_not_called()
            processes.return_value = set()
            self.p._main()
            slots.assert_called_once()
            start.assert_not_called()


class Gate(unittest.TestCase):
    def test_evidence_paths(self):
        g = load("wv-gate")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "E-1.png"
            f.write_text("x")
            self.assertTrue(g.has_evidence(str(f), [Path(d)]))
            self.assertTrue(g.has_evidence("E-*.png", [Path(d)]))
            for bad in (str(Path(d) / "none.png"), "/none.png", "E-2.png", "**x/[", "a\0b"):
                self.assertFalse(g.has_evidence(bad, [Path(d)]), bad)


class Settings(unittest.TestCase):
    def test_a_broken_file_is_never_overwritten(self):
        s = load("wv-settings")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "specs" / "worker-fleet.config.json"
            f.parent.mkdir()
            f.write_text('{"models": {')
            with self.assertRaises(ValueError):
                s.set_global(d, {"worker": {"runtime": "claude"}})
            self.assertEqual(f.read_text(), '{"models": {')
            f.write_text('\ufeff{"keep": 1}', encoding="utf-8")
            s.set_global(d, {"worker": {"runtime": "claude"}})
            self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["keep"], 1)


class Stage(unittest.TestCase):
    def test_a_vanished_job_is_noticed_only_when_sure(self):
        s = load("wv-stage")
        old, fresh = "2020-01-01T00:00:00Z", s.now()
        self.assertFalse(s.job_gone("r", "001", "review", fresh))
        self.assertFalse(s.job_gone("r", "001", "review", old))  # first sight only starts the clock
        for k in s._GONE:
            s._GONE[k] -= s.GONE_AFTER + 1
        self.assertTrue(s.job_gone("r", "001", "review", old))


if __name__ == "__main__":
    unittest.main()
