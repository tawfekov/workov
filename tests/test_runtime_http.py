"""Exercise the dashboard HTTP parser and installed resolver without opening a socket."""
import http.client
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests.test_ended_workers import ds
from tests.test_runtime_cli import KIT, SINGLE, save


class RuntimeHTTP(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        hub, shop = home / "hub", home / "shop"
        registry = home / ".workov/fleets.json"
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR") if k in os.environ}
        env.update(HOME=str(home), USERPROFILE=str(home), WORKOV_RUNTIME_PREVIEW="1")
        self.enterContext(mock.patch.dict(os.environ, env, clear=True))
        self.enterContext(mock.patch.object(Path, "home", return_value=home))
        self.enterContext(mock.patch.object(ds, "_WV_BASE_ROOT", hub))
        self.enterContext(mock.patch.object(ds, "WV_FLEETS_FILE", registry))
        self.enterContext(mock.patch.object(ds, "wv_model_list", side_effect=AssertionError("unexpected discovery")))
        save(home / ".workov/hub.json", {"root": str(hub)})
        save(registry, [{"name": "Shop", "root": str(shop)}, {"name": "Other", "root": str(home / "other")}])
        save(hub / "specs/worker-fleet.config.json", {"runtimeProfile": SINGLE})
        save(shop / "specs/worker-fleet.config.json", {})
        (shop / "specs/tickets/1000-large").mkdir(parents=True)
        self.stage = shop / "job/stage/1000.json"
        save(self.stage, {"settings": {"models": {"worker": {"codex": {"model": "ticket-model"}}}}})
        (hub / "job").mkdir()
        self.token = secrets.token_hex(16)
        (hub / "job/dashboard-auth.json").write_text(json.dumps({"authToken": self.token}), encoding="utf-8")
        subprocess.run([sys.executable, "-I", KIT / "patches/install-files.py", "runtime", hub, "0"],
                       check=True, capture_output=True, timeout=15)

    def call(self, query="", action=None, endpoint="runtime"):
        method, path, body = "GET", "/api/wv/" + endpoint + "?" + query, b""
        if action is not None:
            method, path, body = "POST", "/api/action", json.dumps(action).encode()
        headers = (f"{method} {path} HTTP/1.0\r\nHost: localhost\r\nAuthorization: Bearer {self.token}\r\n"
                   f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n")
        sock = mock.Mock()
        sock.makefile.return_value = io.BytesIO(headers.encode() + body)
        output = io.BytesIO()
        sock.sendall.side_effect = output.write
        ds.FleetControlHandler(sock, ("127.0.0.1", 1), None)
        output.seek(0)
        sock.makefile.return_value = output
        with http.client.HTTPResponse(sock) as response:
            response.begin()
            return response.status, json.loads(response.read())

    def test_codex_preview_catalog_skips_unselected_providers(self):
        with mock.patch.object(ds, "wv_catalog", side_effect=AssertionError("unexpected catalog download")), \
                mock.patch.object(ds, "wv_claude_entry", side_effect=AssertionError("unexpected Claude status")), \
                mock.patch.object(ds, "wv_connected_ids", side_effect=AssertionError("unexpected OpenCode auth")):
            status, result = self.call("refresh=1", endpoint="catalog")
            self.assertEqual(status, 200)
            self.assertEqual(result["connected"], [])
            self.assertEqual(result["providers"], [])

    def test_prefixed_ticket_and_explicit_project_agree(self):
        expected = self.call("role=worker&project=Shop&ticket=1000&required=preview")
        self.assertEqual(expected[0], 200, expected)
        self.assertEqual(expected[1]["model"], "ticket-model")
        self.assertEqual(self.call("role=worker&ticket=SHO-1000"), expected)
        self.assertEqual(self.call("role=worker&ticket=SHO%2D1000&project=Shop"), expected)
        self.assertEqual(self.call("role=worker&ticket=SHO-1000&project=Other")[0], 400)

    def test_capabilities_and_invalid_queries_fail_closed(self):
        status, result = self.call("role=worker&runtime=claude&required=preview&required=unattended")
        self.assertEqual(status, 400, result)
        self.assertEqual(result["runtime"], "claude")
        self.assertEqual(result["blockers"][0]["code"], "missing_capability")
        for query in ("role=worker&base=/tmp", "role=worker&role=router", "role=worker&runtime=claude&runtime=codex"):
            with self.subTest(query=query):
                status, result = self.call(query)
                self.assertEqual(status, 400, result)
                self.assertEqual(result["blockers"][0]["code"], "invalid_request")
        del os.environ["WORKOV_RUNTIME_PREVIEW"]
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("preview disabled")):
            self.assertEqual(self.call("role=worker&base=/tmp")[0], 404)

    def test_prefixed_ticket_edit_checks_hub_profile(self):
        before = self.stage.read_bytes()
        action = {"action": "wv_settings_layer", "scope": "ticket", "ticket": "SHO-1000", "project": "Shop",
                  "models": {"worker": {"runtime": "claude"}}}
        status, result = self.call(action=action)
        self.assertEqual(status, 400, result)
        self.assertIn("codex", result["error"])
        status, result = self.call(action={**action, "ticket": "OTH-1000", "models": {"worker": {"runtime": "codex"}}})
        self.assertEqual(status, 400, result)
        self.assertIn("prefix", result["error"])
        self.assertEqual(self.stage.read_bytes(), before)

    def test_preview_off_remains_compatible_with_older_settings_tools(self):
        del os.environ["WORKOV_RUNTIME_PREVIEW"]
        legacy = ds.wv_settings_mod()
        del legacy.validate_profile_edit
        with mock.patch.object(ds, "wv_settings_mod", return_value=legacy), mock.patch.object(ds, "wv_model_list", return_value=[]):
            status, result = self.call(action={"action": "wv_settings_layer", "scope": "ticket", "ticket": "SHO-1000",
                                               "project": "Shop", "models": {"worker": {"runtime": "claude"}}})
        self.assertEqual(status, 200, result)
        self.assertEqual(result["effective"]["worker"]["runtime"], "claude")
