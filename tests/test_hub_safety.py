"""Exercise dashboard process ownership and the installed self-test's vendor metadata filter."""
import ast
from pathlib import Path
import re
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "hub-files/.claude/scripts"


def helper(script, name):
    # Importing the complete dashboard starts background services.
    module = ast.parse((SCRIPTS / script).read_text(encoding="utf-8"))
    module.body = [f for f in module.body if isinstance(f, ast.FunctionDef) and f.name == name]
    ns = {"re": re}
    exec(compile(module, script, "exec"), ns)
    return ns[name]


class HubSafety(unittest.TestCase):
    def test_scopes_router_and_its_descendants(self):
        owned = helper("dashboard-server.py", "_wv_owned_routers")
        processes = [
            (10, 1, "/bin/bash /my hub/.claude/scripts/router-loop.sh"),
            (11, 10, "node wrapper.js"),
            (12, 11, "opencode run --auto --agent router project"),
            (13, 10, "claude -p --agent router"),
            (20, 1, "bash /My Hub/.claude/scripts/router-loop.sh"),
            (21, 20, "opencode run --auto --agent router project"),
            (22, 1, "bash .claude/scripts/router-loop.sh"),
            (23, 1, 'bash -c "cat /my hub/.claude/scripts/router-loop.sh"'),
            (24, 1, "bash /other/my hub/.claude/scripts/router-loop.sh"),
        ]
        self.assertEqual(owned(processes, "/my hub", False), ([10], [12, 13]))
        win = [(30, 1, r'"C:\Program Files\Git\bin\bash.exe" "C:\My Hub\.claude\scripts\router-loop.sh"')]
        self.assertEqual(owned(win, "c:/my hub", True), ([30], []))
        self.assertEqual(owned(win, "c:/other", True), ([], []))

    def test_public_revision_exemption_is_per_match(self):
        known = helper("selftest.py", "_known_vendor_revision")
        path = ".claude/dashboard/workspace/monaco/vs/loader.js"
        revision = "404545bded1df6ff" "a41ea0af4e8ddb219018c6c1"
        line = " * Version: 0.52.2(" + revision + ") " + revision + " * Version: 0.52.2(" + "a" * 40 + ")"
        matches = list(re.finditer("[a-f0-9]{40}", line))
        self.assertEqual([known(path, line, m) for m in matches], [True, False, False])
        self.assertFalse(known("notes.md", line, matches[0]))
