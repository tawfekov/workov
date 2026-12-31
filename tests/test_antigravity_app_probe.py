"""Offline checks for the disposable App probe. No desktop app or account."""
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from tests.antigravity_app_probe import Probe


class AppProbe(unittest.TestCase):
    def test_expiry_revocation_and_new_connection(self):
        for stop in ("expiry", "revoke"):
            with self.subTest(stop=stop):
                now = 10
                probe = Probe(clock=lambda: now)
                claim = json.loads(probe.call("claim", {})["content"][0]["text"])
                answer = {"nonce": claim["nonce"], "artifact": "ready"}
                if stop == "expiry":
                    now += claim["expiresInSeconds"]
                else:
                    probe.revoke()
                self.assertTrue(probe.call("submit", answer)["isError"])
                self.assertTrue(probe.call("claim", {})["isError"])
                fresh = Probe()
                self.assertNotIn("isError", fresh.call("claim", {}))
                self.assertTrue(fresh.call("submit", answer)["isError"])

    def test_stdio_read_only_round_trip(self):
        # Fail even a caught attempt to spawn agy or connect to a provider.
        guard = """
import os, runpy, sys
def audit(event, args):
    if event.startswith(('subprocess.', 'os.exec', 'os.spawn', 'os.posix_spawn',
                         'os.system', 'socket.')):
        os._exit(86)
sys.addaudithook(audit)
runpy.run_path(sys.argv[1], run_name='__main__')
"""
        script = Path(__file__).resolve().with_name("antigravity_app_probe.py")
        with tempfile.TemporaryDirectory() as home:
            env = dict(HOME=home, USERPROFILE=home, PATH=home)
            if "SystemRoot" in os.environ:
                env["SystemRoot"] = os.environ["SystemRoot"]
            with subprocess.Popen([sys.executable, "-I", "-B", "-c", guard, str(script)],
                                  cwd=home, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as server:
                timer = threading.Timer(10, server.kill)
                timer.start()
                try:
                    self.exercise_client(server)
                    server.stdin.close()
                    self.assertEqual(server.wait(timeout=5), 0)
                    self.assertEqual(server.stderr.read(), "")
                    self.assertEqual(server.stdout.read(), "")
                finally:
                    timer.cancel()
            self.assertEqual(list(Path(home).iterdir()), [])

    def exercise_client(self, server):
        ids = itertools.count(1)

        def send(**fields):
            print(json.dumps({"jsonrpc": "2.0", **fields}), file=server.stdin, flush=True)

        def request(method, **params):
            request_id = next(ids)
            send(id=request_id, method=method, params=params)
            reply = json.loads(server.stdout.readline())
            self.assertEqual(reply["id"], request_id)
            return reply["result"]

        def call(name, **args):
            return request("tools/call", name=name, arguments=args)

        hello = request("initialize", protocolVersion="2025-06-18", capabilities={},
                        clientInfo={"name": "offline", "version": "1"})
        self.assertIn("tools", hello["capabilities"])
        send(id=next(ids), method="tools/call", params={"name": "claim"})
        self.assertIn("error", json.loads(server.stdout.readline()))
        send(method="notifications/initialized")
        tools = request("tools/list")["tools"]
        self.assertEqual({tool["name"] for tool in tools}, {"claim", "submit"})
        send(method="tools/call", params={"name": "claim"})
        self.assertTrue(call("claim", path="/")["isError"])
        self.assertTrue(call("submit", nonce="", artifact="ready")["isError"])
        claim = json.loads(call("claim")["content"][0]["text"])
        self.assertTrue(call("claim")["isError"])
        self.assertTrue(call("shell", command="agy")["isError"])
        nonce = claim["nonce"]
        self.assertTrue(nonce)
        answer = {"nonce": nonce, "artifact": claim["sample"]["status"]}
        for change in ({"nonce": "invalid"}, {"artifact": "x" * 2048}, {"path": "out"}):
            self.assertTrue(call("submit", **{**answer, **change})["isError"])
        self.assertEqual(call("submit", **answer)["content"][0]["text"], "Accepted")
        self.assertTrue(call("submit", **answer)["isError"])
        # Send exactly one byte over the limit, including on CRLF platforms.
        server.stdin.buffer.write(b" " * 16384 + b"\n")
        server.stdin.flush()
        self.assertEqual(server.stdout.readline(), "")
