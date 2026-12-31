"""Exercise the actual landing CLI using only a local bare remote and a simulated GitHub client."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "hub-files/.claude/scripts"
BRANCH = "feat/001-example"
TICKET = "specs/tickets/001-example"
CHECKS = ("build", "lint", "test", "typecheck")
NODE = subprocess.check_output(["node", "-p", "process.execPath"], text=True).strip()


class Ticket(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.repo = home / "working"
        self.ticket = self.repo / TICKET
        (self.ticket / "evidence").mkdir(parents=True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "WV_", "NODE_"))}
        self.env.update(HOME=str(home), USERPROFILE=str(home), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_ALLOW_PROTOCOL="file", EJADTASK_PROFILE=str(home / "test.json"))
        (home / "test.json").write_text("{}")
        (self.ticket / "rd.md").write_text("# Example\n**Plane:** none\n")
        (self.ticket / "eval.md").write_text("## Automated checks\n- build\n- lint\n- test\n- typecheck\n### E-1: Check\n")
        self.proof = self.ticket / "evidence/E-1.log"
        self.proof.write_text("ok")
        self.results = {"automated": dict.fromkeys(CHECKS, "PASS"),
                        "checks": [{"id": "E-1", "status": "PASS", "evidence": "evidence/E-1.log"}]}
        self.save_results()

    def save_results(self):
        (self.ticket / "results.json").write_text(json.dumps(self.results))

    def cmd(self, *args, check=True, **extra):
        return subprocess.run(args, cwd=self.repo, text=True, capture_output=True, timeout=30,
                              check=check, env={**self.env, **extra})

    def gate(self, expected):
        self.save_results()
        res = self.cmd(NODE, SCRIPTS / "completion-check.cjs", self.ticket, check=False)
        self.assertEqual(res.returncode, expected, res.stdout + res.stderr)


class Completion(Ticket):
    def test_requires_all_automated_results_and_specific_skip_authorization(self):
        self.gate(0)
        auto = self.results.pop("automated")
        self.gate(1)
        self.results["automated"] = auto
        del auto["typecheck"]
        self.gate(1)
        auto["typecheck"] = "SKIP"
        self.gate(1)
        spec = self.ticket / "eval.md"
        spec.write_text(spec.read_text().replace("- typecheck", "- **Typecheck**: SKIP (repo has no typecheck script)"))
        self.gate(0)
        auto["lint"] = "SKIP"
        self.gate(1)

    def test_each_check_requires_one_nonempty_evidence_file(self):
        entry = self.results["checks"][0]
        entry.pop("evidence")
        self.gate(1)
        for value in ["rd.md", "evidence/../rd.md", "evidence/", "evidence/missing.log", "evidence/E-1.log"]:
            self.proof.write_text("")
            entry["evidence"] = value
            self.gate(1)
        self.proof.write_text("pass")
        self.results["checks"].append(entry)
        self.gate(1)

    def test_requires_every_check_in_spec(self):
        with (self.ticket / "eval.md").open("a") as spec:
            spec.write("### E-2: Follow-up\n")
        self.gate(1)
        self.results["checks"].append({"id": "E-2", "status": "SKIP", "evidence": "evidence/E-2.log"})
        (self.ticket / "evidence/E-2.log").write_text("ok")
        self.gate(1)
        self.results["checks"][-1]["status"] = "PASS"
        self.gate(0)

    @unittest.skipIf(os.name == "nt", "symlinks require special privileges")
    def test_symlink_to_private_file_is_not_proof(self):
        private = self.ticket / "user-decision.md"
        private.write_text("owner only")
        self.proof.unlink()
        self.proof.symlink_to(private)
        self.gate(1)


class Publication(Ticket):
    def git(self, *args):
        return self.cmd("git", *args).stdout.strip()

    def setUp(self):
        super().setUp()
        # Node's subprocess shim works on Windows too. All real fetches and pushes go to a file remote.
        shim = self.repo.parent / "stub.cjs"
        shim.write_text("""
const cp = require('node:child_process'), fs = require('node:fs'), real = cp.execFileSync;
globalThis.fetch = () => { fs.writeFileSync('tracker', 'unexpected request'); throw new Error('HTTP disabled'); };
cp.execFileSync = function (cmd, args, opts) {
  if (cmd === 'git' && args.join(' ') === 'remote get-url origin') return 'https://github.com/example/test.git';
  if (cmd !== 'gh') return real(cmd, args, opts);
  fs.appendFileSync('calls', args.slice(0, 2).join(' ') + '\\n');
  if (args[1] === 'list') return fs.existsSync('draft') ? '[{"number":1,"isDraft":true,"url":"mock"}]' : '[]';
  if (args[1] === 'create') fs.writeFileSync('draft', '1');
  return 'mock';
};
""")
        self.shim = shim
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Local Test")
        self.board = self.ticket.parent / "BOARD.md"
        self.board.write_text("original")
        self.git("add", "specs/tickets/BOARD.md")
        self.git("commit", "-qm", "base")
        self.origin = self.repo.parent / "origin.git"
        self.git("init", "--bare", "-q", str(self.origin))
        self.git("remote", "add", "origin", self.origin.as_posix())
        self.git("push", "-q", "origin", "main")
        self.git("switch", "-qc", BRANCH)
        (self.repo / "feature.txt").write_text("work")
        self.git("add", "feature.txt")
        self.git("commit", "-qm", "feature")

    def land(self, verb="land", *args, check=True):
        return self.cmd(NODE, "-r", self.shim, SCRIPTS / "land.cjs", verb, "001", BRANCH, *args,
                        GIT_COMMITTER_DATE=("2026-01-02T00:00:00Z" if verb == "land" else "2026-01-03T00:00:00Z"),
                        check=check)

    def test_delivery_marks_only_the_requested_long_ticket_done(self):
        self.ticket = self.ticket.rename(self.ticket.with_name("1000-large"))
        board = self.ticket.parent / "BOARD.md"
        other = "| 100 | Other | IN-REVIEW | solo |"
        board.write_text(other + "\n| 1000 | Large | DELIVERING | solo |\n", encoding="utf-8")
        for verb in ("land", "deliver"):
            result = self.cmd(NODE, "-r", self.shim, SCRIPTS / "land.cjs", verb, "1000", BRANCH, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = board.read_text(encoding="utf-8").splitlines()
        self.assertEqual(rows[0], other)
        self.assertEqual(rows[1].split("|")[3].strip(), "done")

    def test_github_without_profile_or_tracker_metadata(self):
        self.env.pop("EJADTASK_PROFILE")
        self.env.update(PLANE_API_KEY="test", HR_EMAIL="test", HR_PASS="test")
        (self.ticket / "rd.md").write_text("# Ordinary GitHub ticket\n")
        status = self.cmd(NODE, "-r", self.shim, SCRIPTS / "land.cjs", "status", BRANCH)
        self.assertEqual(status.stdout.strip(), "none")
        self.land()
        self.land("deliver")
        self.assertIn("pr ready", (self.repo / "calls").read_text())
        self.assertFalse((self.repo / "tracker").exists())

    def test_explicit_trackers_require_profile_before_push(self):
        self.env.pop("EJADTASK_PROFILE")
        self.env.update(PLANE_API_KEY="test", HR_EMAIL="test", HR_PASS="test")
        for marker in ["**Plane:** ABC-1", "**Ejad HR task:** 00000000-0000-0000-0000-000000000001"]:
            with self.subTest(marker=marker):
                (self.ticket / "rd.md").write_text("# Ticket\n" + marker + "\n")
                result = self.land("deliver", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ejadtask.json", result.stderr)
                self.assertFalse(self.git("ls-remote", "--heads", "origin", BRANCH))
                self.assertFalse((self.repo / "tracker").exists())

    @unittest.skipIf(os.name == "nt", "symlinks require special privileges")
    def test_delivery_text_never_follows_private_links(self):
        private = self.ticket / "user-decision.md"
        private.write_text("owner only")
        pack = self.ticket / "delivery"
        pack.mkdir()
        (pack / "mr-title.txt").symlink_to(private)
        for link_dir in (False, True):
            if link_dir:
                (pack / "mr-title.txt").unlink()
                target = self.repo / "private"
                target.mkdir()
                (target / "mr-title.txt").write_text("owner only")
                pack.rmdir()
                pack.symlink_to(target, target_is_directory=True)
            result = self.land("deliver", check=False)
            headless = self.cmd(NODE, "-r", self.shim, SCRIPTS / "land.cjs", "deliver", BRANCH,
                                "--pack", pack, "--plane", "ABC-1", check=False)
            for run in (result, headless):
                self.assertNotEqual(run.returncode, 0)
                self.assertIn("symbolic link", run.stderr)
            self.assertFalse(self.git("ls-remote", "--heads", "origin", BRANCH))
            self.assertFalse((self.repo / "calls").exists())

    def test_private_material_never_enters_history(self):
        private = self.ticket / "user-decision.md"
        private.write_text("private")
        self.board.write_text("local edits")
        (self.ticket / "evidence/secret.txt").write_text("private")
        (self.ticket / "evidence/unreferenced.log").write_text("private")
        (self.ticket / "evidence/user-decision.md").write_text("private")
        (self.ticket / "notes.md").write_text("also private")
        (self.ticket / "delivery").mkdir()
        (self.ticket / "delivery/private.txt").write_text("pack")
        self.git("add", "specs")
        self.git("commit", "-qm", "record")
        private.unlink()
        self.git("commit", "-qam", "remove answer")
        self.land()
        pushed = self.git("log", "--format=", "--name-only", "main..origin/" + BRANCH).splitlines()
        for filename in ["user-decision.md", "notes.md", "delivery/private.txt", "evidence/secret.txt", "evidence/unreferenced.log", "evidence/user-decision.md"]:
            self.assertNotIn(TICKET + "/" + filename, pushed)
        self.assertIn(TICKET + "/evidence/E-1.log", pushed)
        self.assertIn("feature.txt", pushed)
        self.assertNotIn("specs/tickets/BOARD.md", pushed)
        self.assertEqual(self.git("show", "origin/" + BRANCH + ":specs/tickets/BOARD.md"), "original")
        self.assertEqual(self.board.read_text(), "local edits")

    @unittest.skipIf(os.name == "nt", "symlinks require special privileges")
    def test_private_answer_cannot_be_uploaded_as_screenshot_link(self):
        private = self.ticket / "user-decision.md"
        private.write_text("owner only")
        screens = self.ticket / "delivery/screens"
        screens.mkdir(parents=True)
        (screens / "answer.png").symlink_to(private)
        self.land()
        self.assertFalse(self.git("ls-remote", "--heads", "origin", "wv-screens/*"))

    def test_delayed_retry_and_updated_proof_are_fast_forwards(self):
        self.land()
        first = self.git("rev-parse", "origin/" + BRANCH)
        self.land("deliver")
        self.assertIn("pr ready", (self.repo / "calls").read_text())
        self.assertEqual(first, self.git("rev-parse", "origin/" + BRANCH))
        self.proof.write_text("updated")
        self.land("deliver")
        self.git("merge-base", "--is-ancestor", first, "origin/" + BRANCH)
        self.assertEqual("updated", self.git("show", "origin/" + BRANCH + ":" + TICKET + "/evidence/E-1.log"))

    def test_unrelated_remote_update_is_never_overwritten(self):
        self.land()
        previous = self.git("rev-parse", "origin/" + BRANCH)
        foreign = self.git("commit-tree", previous + "^{tree}", "-p", previous, "-m", "someone else")
        self.git("push", "origin", foreign + ":refs/heads/" + BRANCH)
        self.proof.write_text("changed after foreign commit")
        result = self.land("deliver", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(foreign, self.git("ls-remote", "--heads", "origin", BRANCH).split()[0])
        self.assertNotIn("pr ready", (self.repo / "calls").read_text())

    def test_changed_branch_after_approval_cannot_publish(self):
        approved = self.git("rev-parse", "HEAD")
        (self.repo / "feature.txt").write_text("later")
        self.git("commit", "-qam", "later change")
        result = self.land("deliver", "--approved-commit", approved, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.git("ls-remote", "--heads", "origin", BRANCH))

    def test_oversize_proof_cannot_be_silently_omitted(self):
        self.proof.write_bytes(b"x" * (2 * 1024 * 1024 + 1))
        self.assertNotEqual(self.land(check=False).returncode, 0)
        self.assertFalse(self.git("ls-remote", "--heads", "origin", BRANCH))

    def test_missing_automation_cannot_publish(self):
        self.results.pop("automated")
        self.env["WV_ALLOW_INCOMPLETE"] = "1"
        self.save_results()
        self.assertNotEqual(self.land(check=False).returncode, 0)
        self.assertFalse(self.git("ls-remote", "--heads", "origin", BRANCH))
