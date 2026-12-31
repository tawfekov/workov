"""What the Workspace page must never show: secret files by any road, and anything of the computer through the read-only link.
python -m unittest tests.test_workspace_secrets"""
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hub-files" / ".claude" / "scripts"))
import wv_workspace as W  # noqa: E402


def qs(**k):
    return {a: [b] for a, b in k.items()}


class Secrets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.realpath(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.put("app.js", "one\n")
        self.put("conf/.env", "API_KEY=old\n")
        self.git("add", "-Af")
        self.git("commit", "-qm", "x")
        self.put("app.js", "API_KEY from env\n")
        self.put("conf/.env", "API_KEY=topsecret\n")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.base, check=True, capture_output=True)

    def put(self, rel, text):
        f = Path(self.base) / rel
        f.parent.mkdir(exist_ok=True)
        f.write_text(text)

    def test_search_and_diff(self):
        self.assertEqual([x["path"] for x in W.op_search(self.base, qs(q="API_KEY"))["results"]], ["app.js"])
        d = W.op_diff(self.base, {})["diff"]
        self.assertIn("app.js", d)
        self.assertNotIn("topsecret", d)
        self.assertNotIn("API_KEY=old", W.op_diff(self.base, qs(sha="HEAD"))["diff"])
        with self.assertRaises(W.WsError):
            W.op_diff(self.base, qs(path="conf/.env"))
        self.git("mv", "conf/.env", "conf/plain.txt")
        self.git("add", "-A")
        self.assertNotIn("topsecret", W.op_diff(self.base, qs(staged="1"))["diff"].split("plain.txt")[0])

    def test_other_names_of_the_same_file(self):
        try:
            os.symlink(os.path.join(self.base, "conf", ".env"), os.path.join(self.base, "notes.txt"))
            os.symlink(os.path.join(self.base, ".git"), os.path.join(self.base, "stuff"), target_is_directory=True)
        except OSError:
            self.skipTest("links need a permission here")
        for rel in ("notes.txt", "stuff/config"):
            with self.assertRaises(W.WsError):
                W.safe_path(self.base, rel, secrets_ok=False)

    @unittest.skipUnless(os.name == "nt", "short names are a Windows thing")
    def test_short_names(self):
        import ctypes
        for rel in ("conf\\.env", ".git\\config"):
            buf = ctypes.create_unicode_buffer(600)
            ctypes.windll.kernel32.GetShortPathNameW(os.path.join(self.base, rel), buf, 600)
            typed = "/".join(buf.value.replace("\\", "/").split("/")[-2:])
            with self.assertRaises(W.WsError, msg=typed):
                W.safe_path(self.base, typed, secrets_ok=False)

    def test_read_only_link(self):
        class H:
            sent = None

            def _is_viewer(self):
                return True

            def _check_auth(self, **_):
                return True

            def _send_json(self, code, body, *_):
                self.sent = code
        for sub in ("pty/list", "pty/read?id=x", "pty/stream?id=x", "browse?path=/", "roots"):
            h = H()
            W.route(h, urllib.parse.urlparse("/api/ws/" + sub), "GET")
            self.assertEqual(h.sent, 403, sub)


if __name__ == "__main__":
    unittest.main()
