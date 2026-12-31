"""Install, upgrade and remove in disposable homes with only local Git remotes."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.test_claude_runtime import git_bash


KIT = Path(__file__).resolve().parents[1]


class InstallSafety(unittest.TestCase):
    def setUp(self):
        # Windows can resolve bare "bash" to the WSL launcher, even in GitHub's Bash shell.
        self.bash = git_bash()
        self.assertIsNotNone(self.bash, "Installer tests require Bash (Git Bash on Windows)")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.repo = self.home / "sample"
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("WV_", "WORKOV_", "GIT_"))}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                        WORKOV_HOME=(self.home / "Workov").as_posix(),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_ALLOW_PROTOCOL="file")
        # Do not reload a running OpenCode service on the developer's machine.
        stub = self.home / "opencode"
        stub.write_bytes(b"#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        # Resolve Node with the real HOME before a version manager sees the empty one.
        node = subprocess.check_output(["node", "-p", "process.execPath"], text=True).strip()
        self.env["PATH"] = os.pathsep.join((str(self.home), str(Path(node).parent), self.env["PATH"]))
        self.git("init", "-q", "-b", "main")
        self.app = self.repo / "app.txt"
        self.app.write_text("base")
        self.git("add", "app.txt")
        self.git("commit", "-qm", "base")
        self.registry = self.home / ".workov/fleets.json"

    def git(self, *args, cwd=None):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
            cwd=cwd or self.repo, env=self.env, text=True).strip()

    def script(self, name="install", *args, success=True):
        result = subprocess.run([self.bash, name + ".sh", *args, self.repo.as_posix()],
                                cwd=KIT, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result

    def test_round_trip(self):
        self.app.write_text("staged")
        self.git("add", "app.txt")
        self.app.write_text("working")
        exclude = self.repo / ".git/info/exclude"
        exclude.write_bytes(b".claude/skills/\njob/\n")
        original = exclude.read_bytes()
        skill = self.repo / ".claude/skills/local-keeper/SKILL.md"
        command = self.home / ".claude/commands/task.md"
        plugin = self.home / ".config/opencode/plugins/approvals.js"
        board = self.repo / "specs/tickets/BOARD.md"
        for path in (skill, command, plugin, board):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("keep")
        self.script("install", "--in-place")
        for name in ("fleet", "setup", "router", "write-tickets"):
            self.assertTrue((self.repo / ".agents/skills" / name / "SKILL.md").is_file(), name)
        self.assertTrue((self.home / ".wv-bin/wv-stage.py").is_file())
        self.assertFalse((self.home / ".claude/ejadtask.json").exists())
        self.assertEqual(command.read_text(), "keep")
        self.assertEqual(plugin.read_text(), "keep")
        self.assertEqual(self.git("show", ":app.txt"), "staged")
        self.assertEqual(self.app.read_text(), "working")
        managed = self.repo / ".opencode/plugins/approvals.js"
        self.assertTrue(managed.is_file())
        managed.write_text("my edits")
        version = self.repo / ".claude/worker-fleet.version"
        self.assertTrue(version.is_file())
        self.assertEqual((self.repo / ".claude/worker-fleet.LICENSE").read_bytes(), (KIT / "LICENSE").read_bytes())
        self.script("install", "--in-place", "--install-commands")
        self.assertTrue((self.home / ".claude/wv-fleet/completion-check.cjs").is_file())
        self.assertTrue((self.home / ".claude/ejadtask.json").is_file())
        self.assertEqual(len(json.loads(self.registry.read_text())), 1)
        self.script("uninstall")
        self.assertFalse(version.exists())
        self.assertEqual(managed.read_text(), "my edits")
        self.assertEqual(exclude.read_bytes(), original)
        self.assertEqual(self.git("show", ":app.txt"), "staged")
        self.assertEqual(self.app.read_text(), "working")
        self.assertEqual(json.loads(self.registry.read_text()), [])
        for path in (skill, command, plugin, board):
            self.assertEqual(path.read_text(), "keep")

    def test_invalid_registry(self):
        self.registry.parent.mkdir()
        for data in (b"[", b"{}", b"[{}]"):
            self.registry.write_bytes(data)
            for result in (self.script("install", "--in-place", success=False),
                           self.script("uninstall", success=False)):
                self.assertIn("Workov check failed", result.stderr)
            self.assertEqual(self.registry.read_bytes(), data)
            self.assertFalse((self.repo / ".claude").exists())

    def test_managed_branch(self):
        remote = self.home / "origin.git"
        self.git("init", "--bare", "-q", "-b", "main", str(remote))
        self.git("remote", "add", "origin", remote.as_posix())
        self.git("push", "-q", "origin", "main")
        self.script("install", "--no-command")
        fleet = self.home / "Workov/fleets/sample"
        self.git("commit", "-qm", "upstream", "--allow-empty")
        self.git("push", "-q", "origin", "main")
        self.script("install", "--no-command")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=fleet), self.git("rev-parse", "HEAD"))
        self.git("commit", "-qm", "local", "--allow-empty", cwd=fleet)
        local = self.git("rev-parse", "HEAD", cwd=fleet)
        self.script("install", "--no-command")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=fleet), local)
        self.git("commit", "-qm", "diverged", "--allow-empty")
        self.git("push", "-q", "origin", "main")
        self.script("install", "--no-command", success=False)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=fleet), local)
