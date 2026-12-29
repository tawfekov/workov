"""Saved runtime choices must survive a UTF-8 byte order mark in the hub or project config."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_claude_runtime
from tests.test_ended_workers import ds


class RuntimeConfig(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(Path, "home", return_value=self.home))
        self.hub = self.home / "hub"
        self.project = self.home / "shop"
        self.enterContext(mock.patch.object(ds, "_WV_BASE_ROOT", self.hub))
        self.enterContext(mock.patch.object(ds, "WV_FLEETS_FILE", self.home / ".workov/fleets.json"))
        ds.WV_FLEETS_FILE.parent.mkdir()
        ds.WV_FLEETS_FILE.write_text(json.dumps([{"name": "Shop", "root": str(self.project)}]), encoding="utf-8")
        (self.home / ".workov/hub.json").write_text(json.dumps({"root": str(self.hub)}), encoding="utf-8")
        self.config = Path("specs/worker-fleet.config.json")
        for root in (self.hub, self.project):
            (root / "specs").mkdir(parents=True)
            data = {"project": root.name, "models": {"worker": {"runtime": "codex", "codex": {"model": "gpt-x"}}}}
            (root / self.config).write_text(json.dumps(data), encoding="utf-8-sig")

    def test_worker_reads_selected_runtime(self):
        dispatch = test_claude_runtime.DISPATCH
        self.assertEqual(dispatch.worker_runtime(self.project, "012-task", dispatch.hub_cfg()), ("codex", "gpt-x"))

    def test_dashboard_saves_and_mirrors_only_models(self):
        self.assertEqual(ds.get_config()["project"], "hub")
        self.assertEqual(ds.wv_set_codex("router", "default")[0], 200)
        for root in (self.hub, self.project):
            config = json.loads((root / self.config).read_text(encoding="utf-8-sig"))
            self.assertEqual(config["project"], root.name)
            self.assertEqual(config["models"]["worker"]["codex"]["model"], "gpt-x")
            self.assertEqual(config["models"]["router"]["runtime"], "codex")


if __name__ == "__main__":
    unittest.main()
