"""The Timeline of a worker on Antigravity CLI (patches/agy-worker-steps.*): python -m unittest tests.test_agy_worker_steps"""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
EV = lambda **k: json.dumps(k)  # noqa: E731


def log_lines():
    c = "c1"
    return [
        EV(event="init", conversation_id=c, init={"model": "gemini-3.8-flash-high", "tools": []}),
        EV(event="step_update", step_update={"step_index": 0, "state": "DONE", "step_type": "user_input"}),
        EV(event="step_update", step_update={"step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "Reading "}),
        EV(event="step_update", step_update={"step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "the rules."}),
        EV(event="step_update", step_update={"step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "read_file", "tool_info": {"name": "read_file", "parameters": {"Path": "a.md"}}}),
        EV(event="step_update", step_update={"step_index": 2, "state": "DONE", "step_type": "tool", "tool_name": "read_file", "tool_info": {"name": "read_file", "parameters": {"Path": "a.md"}, "output": "149 lines"}}),
        EV(event="step_update", step_update={"step_index": 3, "state": "ERROR", "step_type": "tool", "tool_name": "read_file", "tool_info": {"name": "read_file", "parameters": {"Path": "b"}, "error": {"type": "TOOL_ERROR", "message": "binary file"}}}),
        EV(event="result", result={"status": "SUCCESS", "response": "done"}),
        "not json at all",
    ]


class AgyWorkerSteps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "job" / "logs").mkdir(parents=True)
        (self.base / "job" / "logs" / "012-worker-run.log").write_text("\n".join(log_lines()) + "\n", encoding="utf-8")
        ns = {"json": json, "Path": Path, "_wv_keep": lambda s, n: s[:n], "_wv_clip": lambda s, n: s[:n]}
        exec((KIT / "patches" / "agy-worker-steps.server.py.txt").read_text(encoding="utf-8"), ns)
        self.fn = ns["wv_agy_worker_agents"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_run_becomes_a_worker_with_text_tools_and_an_end(self):
        (run,) = self.fn("012", self.base)
        self.assertEqual(run["agent"], "worker")
        self.assertIn("Gemini gemini-3.8-flash-high", run["title"])
        steps = run["steps"]
        self.assertEqual([s["k"] for s in steps], ["text", "tool", "tool", "note"])
        self.assertEqual(steps[0]["text"], "Reading the rules.")
        self.assertEqual((steps[1]["name"], steps[1]["input"], steps[1]["status"], steps[1]["out"]), ("read_file", {"Path": "a.md"}, "completed", "149 lines"))
        self.assertEqual((steps[2]["status"], steps[2]["out"]), ("error", "binary file"))
        self.assertIn("SUCCESS", steps[3]["text"])

    def test_two_runs_in_one_log_are_two_agents_and_a_missing_log_is_empty(self):
        p = self.base / "job" / "logs" / "012-worker-run.log"
        p.write_text("\n".join(log_lines() + log_lines()) + "\n", encoding="utf-8")
        self.assertEqual(len(self.fn("012", self.base)), 2)
        self.assertEqual(self.fn("999", self.base), [])

    def test_patch_is_idempotent_and_skips_a_missing_anchor(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".claude" / "scripts").mkdir(parents=True)
            server = Path(d) / ".claude" / "scripts" / "dashboard-server.py"
            server.write_text("print('nothing')\n", encoding="utf-8")
            r = subprocess.run(["node", str(KIT / "patches" / "agy-worker-steps.cjs")], cwd=d, capture_output=True, text=True)
            self.assertIn("anchors not found", r.stdout)
            self.assertEqual(server.read_text(encoding="utf-8"), "print('nothing')\n")


if __name__ == "__main__":
    unittest.main()
