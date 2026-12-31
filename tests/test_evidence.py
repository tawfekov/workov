"""One evidence file per check: wv-evidence.py merges the parts, and land.cjs takes the merged parts off the branch. Run: python tests/test_evidence.py"""
import json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from PIL import Image
KIT = Path(__file__).resolve().parent.parent


class Evidence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        (self.home / ".wv-bin").mkdir(parents=True)
        shutil.copy2(KIT / "wv-bin" / "wv-evidence.py", self.home / ".wv-bin")
        self.env = {**os.environ, "USERPROFILE": str(self.home), "HOME": str(self.home)}
        self.root = self.tmp / "Group" / "app"
        self.t = self.root / "specs" / "tickets" / "003-x"
        self.ev = self.t / "evidence"
        self.ev.mkdir(parents=True)

    def shot(self, name, color, size=(1440, 900)):
        Image.new("RGB", size, color).save(self.ev / name)

    def merge(self, folder=None):
        r = subprocess.run([sys.executable, str(self.home / ".wv-bin" / "wv-evidence.py"), str(folder or self.t)], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def names(self):
        return sorted(f.name for f in self.ev.iterdir())

    def colors(self, name):
        with Image.open(self.ev / name) as im:
            return {c for _, c in im.convert("RGB").getcolors(1 << 24)}

    def test_merges_images_logs_and_links(self):
        self.shot("E-5.png", (200, 0, 0)); self.shot("E-5-about.png", (0, 200, 0)); self.shot("E-5-390.png", (0, 0, 200), (390, 9000)); self.shot("E-7.png", (9, 9, 9))
        (self.ev / "E-9-build.log").write_text("built"); (self.ev / "E-9-lint.log").write_text("clean"); (self.ev / "E-5-6-browser.log").write_text("both")
        (self.t / "results.json").write_text(json.dumps({"checks": [{"evidence": "evidence/E-9-build.log"}, {"evidence": "evidence/E-5-6-browser.log"}, {"evidence": "evidence/E-5-about.png"}]}))
        self.merge()
        self.assertEqual(self.names(), ["E-5-6-browser.log", "E-5.png", "E-7.png", "E-9.log"])
        self.assertLessEqual({(200, 0, 0), (0, 200, 0), (0, 0, 200)}, self.colors("E-5.png"))
        self.assertIn("built", (self.ev / "E-9.log").read_text()); self.assertIn("clean", (self.ev / "E-9.log").read_text())
        self.assertEqual([c["evidence"] for c in json.loads((self.t / "results.json").read_text())["checks"]], ["evidence/E-9.log", "evidence/E-5-6-browser.log", "evidence/E-5.png"])
        before = (self.ev / "E-5.png").read_bytes()
        self.assertEqual(self.merge(), "")
        self.assertEqual((self.ev / "E-5.png").read_bytes(), before)

    def test_retaken_screenshot_replaces_only_its_part(self):
        self.shot("E-5.png", (200, 0, 0)); self.shot("E-5-about.png", (0, 200, 0)); self.merge()
        self.shot("E-5-about.png", (0, 0, 200)); self.merge()
        c = self.colors("E-5.png")
        self.assertIn((200, 0, 0), c); self.assertIn((0, 0, 200), c); self.assertNotIn((0, 200, 0), c)

    def test_noisy_images_stay_under_the_push_limit(self):
        for i in range(4):
            Image.frombytes("RGB", (1440, 2400), os.urandom(1440 * 2400 * 3)).save(self.ev / f"E-1-p{i}x.png")
        self.merge()
        self.assertLess((self.ev / "E-1.png").stat().st_size, 2 * 1024 * 1024)

    def test_landing_takes_the_parts_off_the_branch(self):
        scripts = self.root / ".claude" / "scripts"; scripts.mkdir(parents=True)
        shutil.copy2(KIT / "hub-files" / ".claude" / "scripts" / "land.cjs", scripts)
        for _ in range(2):
            subprocess.run(["node", str(KIT / "patches" / "evidence-sheets.cjs")], cwd=self.root, check=True, capture_output=True)
        src = (scripts / "land.cjs").read_text(encoding="utf-8").replace("\r\n", "\n")
        fns = "\n".join(re.search(r"^function " + n + r"\(.*?^}\n", src, re.S | re.M).group(0) for n in ("shEnv", "mergeEvidence", "mergedAway", "addTicketFiles"))
        git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q"); git("config", "user.name", "t"); git("config", "user.email", "t@example.com")
        self.shot("E-5.png", (200, 0, 0)); self.shot("E-5-about.png", (0, 200, 0)); (self.ev / "E-1.log").write_text("x")
        git("add", "specs"); git("commit", "-qm", "work")
        js = ("const fs=require('fs'),path=require('path'),{execFileSync}=require('child_process');const log=()=>{};"
              "const sh=(c,a)=>execFileSync(c,a,{encoding:'utf8'}).trim();\n" + fns +
              "\nprocess.stdout.write(addTicketFiles(sh('git',['rev-parse','HEAD']),{ticketDir:'specs/tickets/003-x',root:'specs/tickets/003-x'}));")
        sha = subprocess.run(["node", "-e", js], cwd=self.root, check=True, capture_output=True, text=True, env=self.env).stdout
        self.assertEqual(git("ls-tree", "-r", "--name-only", sha).split(), ["specs/tickets/003-x/evidence/E-1.log", "specs/tickets/003-x/evidence/E-5.png"])


if __name__ == "__main__":
    unittest.main()
