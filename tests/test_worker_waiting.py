"""A Claude worker that ended its turn to wait for a background command is waiting, not finished. Run: python tests/test_worker_waiting.py"""
import json, os, re, tempfile, time, unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parent.parent / "hub-files" / ".claude" / "scripts" / "dashboard-server.py").read_text(encoding="utf-8")


def part(name):
    return re.search(r"^def " + name + r"\(.*?(?=^\S)", SRC, re.S | re.M).group(0)


INIT = {"type": "system", "subtype": "init"}
SAID = {"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}}
RESULT = {"duration_api_ms": 1, "type": "result", "result": "Waiting for the tests."}
ALIVE = {"type": "keep_alive"}


def tasks(*names):
    return {"type": "system", "subtype": "background_tasks_changed", "tasks": [{"description": n} for n in names]}


class WorkerWaiting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.log = self.base / "job" / "logs" / "028-worker-run.log"
        self.log.parent.mkdir(parents=True)
        self.ns = {"json": json, "Path": Path, "time": time, "_wv_keep": lambda s, n: s[:n], "_wv_clip": lambda s, n: s[:n]}
        for name in ("wv_tail_text", "wv_newest_run", "wv_worker_waiting", "wv_claude_worker_agents"):
            exec(part(name), self.ns)

    def tearDown(self):
        self.tmp.cleanup()

    def waiting(self, *events, age=0):
        self.log.write_text("\n".join(json.dumps(e, separators=(",", ":")) for e in events) + "\n", encoding="utf-8")
        os.utime(self.log, (time.time() - age,) * 2)
        return self.ns["wv_worker_waiting"](self.log)

    def test_waiting_only_while_a_command_runs_and_the_log_is_alive(self):
        self.assertEqual(self.waiting(INIT, SAID, tasks("Run the tests"), RESULT, ALIVE), ["Run the tests"])
        self.assertEqual(self.waiting(INIT, SAID, tasks("Run the tests"), RESULT, ALIVE, age=600), [], "gone")
        self.assertEqual(self.waiting(INIT, SAID, tasks("Run the tests"), tasks(), RESULT), [], "finished")
        self.assertEqual(self.waiting(INIT, tasks("Run the tests"), RESULT, SAID), [], "working again")
        self.assertEqual(self.waiting(INIT, tasks("Old"), RESULT, INIT, SAID, RESULT), [], "a task of an earlier run")

    def test_the_timeline_says_what_it_waits_for(self):
        self.waiting(INIT, SAID, tasks("Run the tests"), RESULT, ALIVE)
        (run,) = self.ns["wv_claude_worker_agents"]("028", self.base)
        self.assertEqual(run["steps"][-1]["text"], "waiting for: Run the tests")
        self.waiting(INIT, SAID, RESULT)
        (run,) = self.ns["wv_claude_worker_agents"]("028", self.base)
        self.assertIn("finished", run["steps"][-1]["text"])


if __name__ == "__main__":
    unittest.main()
