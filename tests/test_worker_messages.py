"""Worker controls through the dashboard HTTP API, using a local project and simulated CLI logs."""
import http.client
import http.server
import json
import os
import subprocess
import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.test_ended_workers import ds


class WorkerMessages(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(ds, "_WV_BASE_ROOT", root))
        self.enterContext(mock.patch.object(ds, "WV_FLEETS_FILE", root / "fleets.json"))
        self.token = secrets.token_hex(24)
        self.viewer = secrets.token_hex(24)
        (root / "job").mkdir()
        (root / "job/dashboard-auth.json").write_text(json.dumps({
            "authToken": self.token, "viewerToken": self.viewer,
        }), encoding="utf-8")
        self.audit = root / "job/audit.jsonl"
        self.cfg = root / "specs/worker-fleet.config.json"
        self.cfg.parent.mkdir()
        project = root / "shop"
        ds.WV_FLEETS_FILE.write_text(json.dumps([{"name": "Shop", "root": str(project)}]), encoding="utf-8")
        self.inbox = project / "job/inbox"
        self.inbox.mkdir(parents=True)
        (self.inbox / "012-prompt.txt").write_text("Build ticket 012", encoding="utf-8")
        self.log = project / "job/logs/012-worker-run.log"
        self.log.parent.mkdir()
        self.log.write_text('{"type":"result"}\n{"type":"thread.started","thread_id":"new"}\n', encoding="utf-8")
        server = self.enterContext(http.server.HTTPServer(("127.0.0.1", 0), ds.FleetControlHandler))
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def call(self, action=None, token=None, **data):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {"Authorization": "Bearer " + (self.token if token is None else token), "Content-Type": "application/json"}
            if action:
                body = {"action": action, "ticket": "012", "project": "Shop", **data}
                conn.request("POST", "/api/action", json.dumps(body), headers)
            else:
                conn.request("GET", "/api/wv/worker-activity?project=Shop&ticket=012", headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_control_uses_the_entire_ticket_number_for_the_stop_process(self):
        bins = Path(__file__).resolve().parents[1] / "wv-bin"
        self.enterContext(mock.patch.dict(os.environ, {"WV_BIN_DIR": str(bins)}))
        self.enterContext(mock.patch.object(ds, "_WV_STAGE_MOD", [None]))
        root = self.inbox.parents[1]
        tickets = root / "specs" / "tickets"
        for slug in ("100-small", "1000-large"):
            (tickets / slug).mkdir(parents=True)
        board = "| 100 | Small | IN-PROGRESS | solo | alongside |\n| 1000 | Large | IN-PROGRESS | solo | alongside |\n"
        (tickets / "BOARD.md").write_text(board, encoding="utf-8")
        with mock.patch.object(subprocess, "Popen") as start:
            for action, tid in (("pause_ticket", "1000"), ("stop_worker", "100")):
                code, response = self.call(action, ticket="SHO-" + tid)
                self.assertEqual(code, 200, response)
                start.assert_called_once()
                argv = start.call_args.args[0]
                self.assertEqual(argv[1:], [str(bins / "wv-stop.py"), "--ticket", tid, str(root)])
                start.reset_mock()
                intent = root / "job/control" / (tid + ".json")
                self.assertEqual(json.loads(intent.read_text(encoding="utf-8"))["action"], action)

    def test_send_and_discard_on_new_codex_run_after_claude(self):
        self.assertTrue(self.call()[1]["canMessage"])
        code, result = self.call("wv_worker_say", text="Review the new tests")
        self.assertEqual(code, 200, result)
        self.assertIn("Codex", result["note"])
        self.assertNotIn("Review the new tests", self.audit.read_text(encoding="utf-8"))
        self.assertEqual(self.call()[1]["messages"][0]["id"], result["id"])
        self.assertEqual(self.call("wv_worker_discard", id=result["id"])[0], 200)
        self.assertEqual(self.call()[1]["messages"], [])

    def test_receipts_match_exact_ids_even_during_an_append(self):
        mid = self.call("wv_worker_say", text="Review the diff")[1]["id"]
        receipts = self.inbox / "012.jsonl.delivered"
        receipts.write_text(json.dumps({"id": mid}) + '\n{"id":', encoding="utf-8")
        self.assertTrue(self.call()[1]["messages"][0]["delivered"])
        self.assertEqual(self.call("wv_worker_discard", id=mid)[0], 409)
        self.assertEqual(self.call("wv_worker_discard", id=mid[:-1])[0], 404)
        self.assertEqual(self.call("wv_worker_discard", id=mid + "!")[0], 400)
        self.assertFalse((self.inbox / "012.jsonl.discarded").exists())

    def test_worker_end_and_restart_use_only_the_latest_run(self):
        with self.log.open("a", encoding="utf-8") as log:
            log.write('{"type": "wv.codex.end", "code": 0}\n')
        self.assertFalse(self.call()[1]["canMessage"])
        self.assertEqual(self.call("wv_worker_say", text="Late")[0], 409)
        with self.log.open("a", encoding="utf-8") as log:
            log.write('{"type": "system", "subtype": "init", "model": "sonnet"}\n')
        self.assertTrue(self.call()[1]["canMessage"])
        self.assertEqual(self.call("wv_worker_say", text="Continue")[0], 200)
        with self.log.open("a", encoding="utf-8") as log:
            log.write('{"type":"system","subtype":"background_tasks_changed","tasks":[{}]}\n{"type":"result"}\n')
        self.assertFalse(self.call()[1]["canMessage"])
        self.assertIn("waiting", self.call("wv_worker_say", text="Late")[1]["error"])

    def test_controls_respect_authorization_and_ticket_scope(self):
        for action in ("wv_worker_say", "wv_worker_discard"):
            self.assertEqual(self.call(action, token=self.viewer)[0], 403)
            self.assertEqual(self.call(action, token="")[0], 401)
            self.assertEqual(self.call(action, ticket="invalid", id="abc", text="Stop")[0], 400)
        self.assertEqual(self.call("wv_worker_say", project="unknown", text="Stop")[0], 404)
        self.assertEqual(self.call("wv_worker_discard", id="deadbeef00")[0], 404)
        self.cfg.write_text('{"dashboard":{"allowRemoteActions":false}}', encoding="utf-8-sig")
        self.assertEqual(self.call("wv_worker_say", text="Stop")[0], 403)
        self.assertEqual(list(self.inbox.glob("*.jsonl*")), [])


if __name__ == "__main__":
    unittest.main()
