"""A ticket of a registered project that waits for a merge approval can be approved on the hub dashboard. Run: python tests/test_merge_approval.py"""
import json, os, secrets, shutil, socket, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.request
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
BOARD = "# Board\n\n| ID | Title | Status | Mode | Prio | Runs |\n|---|---|---|---|---|---|\n| 001 | Stock | awaiting-merge | solo | P1 | alongside |\n"
PASS = {k: "PASS" for k in ("build", "lint", "test", "typecheck")}


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


class MergeApproval(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wv-merge-")).resolve()
        self.hub, self.proj, home = self.tmp / "hub", self.tmp / "shop", self.tmp / "home"
        for src in (KIT / "vendor" / "worker-fleet" / ".claude" / "scripts", KIT / "hub-files" / ".claude" / "scripts"):
            shutil.copytree(src, self.hub / ".claude" / "scripts", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(KIT / "hub-files" / ".claude" / "dashboard", self.hub / ".claude" / "dashboard")
        shutil.copytree(KIT / "wv-bin", home / ".wv-bin", ignore=shutil.ignore_patterns("__pycache__"))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.token = secrets.token_hex(24)
        for root in (self.hub, self.proj):
            (root / "job").mkdir(parents=True)
            (root / "specs").mkdir()
            (root / "job" / "fleet-off").write_text("test\n", encoding="utf-8")  # no router and no worker is ever started
        (self.hub / "job" / "dashboard-auth.json").write_text(json.dumps({"authToken": self.token}), encoding="utf-8")
        cfg = json.loads((KIT / "vendor" / "worker-fleet" / "specs" / "worker-fleet.config.json").read_text(encoding="utf-8"))
        cfg["landing"] = "approve"
        cfg["dashboard"]["port"] = self.port
        for root in (self.hub, self.proj):
            (root / "specs" / "worker-fleet.config.json").write_text(json.dumps(cfg), encoding="utf-8")
        (home / ".workov").mkdir()
        (home / ".workov" / "fleets.json").write_text(json.dumps([{"name": "Shop", "root": self.proj.as_posix()}]), encoding="utf-8")
        ticket = self.proj / "specs" / "tickets" / "001-stock"
        ticket.mkdir(parents=True)
        (self.proj / "specs" / "tickets" / "BOARD.md").write_text(BOARD, encoding="utf-8")
        (ticket / "rd.md").write_text("# Stock\n", encoding="utf-8")
        (self.proj / ".gitignore").write_text("job/\n", encoding="utf-8")
        git(self.proj, "init", "-q", "-b", "main")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "start")
        git(self.proj, "switch", "-qc", "feat/001-stock")
        (ticket / "results.json").write_text(json.dumps({"ticket": "001", "branch": "feat/001-stock", "reviewer": "APPROVED", "automated": PASS, "checks": [{"status": "PASS"}]}), encoding="utf-8")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-qm", "work")
        self.commit = git(self.proj, "rev-parse", "HEAD")
        git(self.proj, "switch", "-q", "main")
        self.ledger = {"dispatched": [{"ticket": "001-stock", "branch": "feat/001-stock", "attempt": 1, "landing": "approve", "lastPhase": "approved-awaiting-merge", "verifiedCommit": self.commit}]}
        (self.proj / "job" / "router-state.json").write_text(json.dumps(self.ledger), encoding="utf-8")
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), WORKOV_HOME=str(self.tmp / "data"), WV_BIN_DIR=str(home / ".wv-bin"), WV_STAGE_FAKE="1", PYTHONIOENCODING="utf-8")
        self.log = open(self.tmp / "server.log", "w+", encoding="utf-8")
        self.server = subprocess.Popen([sys.executable, str(self.hub / ".claude" / "scripts" / "dashboard-server.py"), "--port", str(self.port)], cwd=self.hub, env=env, stdout=self.log, stderr=subprocess.STDOUT)

    def tearDown(self):
        self.server.kill()
        self.server.wait()
        self.log.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}")

    def ticket(self, want=lambda t: True):
        """The project's ticket as the board gets it (the list is refreshed in the background, so wait for what is expected)."""
        row, end = None, time.time() + 40
        while time.time() < end:
            try:
                projects = self.call("/api/wv/projects")[1]["projects"]
                row = next(t for p in projects if p["name"] == "Shop" for t in p["tickets"] if t["id"] == "001")
                if want(row):
                    return row
            except (OSError, KeyError, StopIteration):
                pass
            time.sleep(0.5)
        self.log.flush()
        self.fail(f"not seen in time: {row}\n" + (self.tmp / "server.log").read_text(encoding="utf-8")[-1500:])

    def test_a_project_ticket_shows_its_verified_commit_and_is_approved(self):
        target = {"branch": "feat/001-stock", "commit": self.commit, "attempt": 1}
        row = self.ticket()
        self.assertEqual((row["merge"]["target"], row["merge"]["checksPassed"], row["mergeState"], row["stage"]), (target, 1, "", "deliver"))
        ask = {"action": "approve_merge", "ticket": "SHO-001"}
        self.assertEqual(self.call("/api/action", dict(ask, target=dict(target, commit="0" * 40)))[0], 409, "another commit")
        self.assertFalse((self.proj / "job" / "control" / "001.json").exists())
        self.assertEqual(self.call("/api/action", dict(ask, target=target))[0], 200)
        intent = json.loads((self.proj / "job" / "control" / "001.json").read_text(encoding="utf-8"))
        self.assertEqual((intent["action"], intent["target"]), ("approve_merge", target))
        self.assertFalse((self.hub / "job" / "control" / "001.json").exists(), "the approval belongs to the project")
        self.ticket(lambda t: t["mergeState"] == "approved")


if __name__ == "__main__":
    unittest.main()
