"""Exercise CI version selection and stamping without touching the checkout."""
import json
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from scripts import release


ROOT = Path(__file__).resolve().parents[1]
FILES = ("app/package.json", "app/package-lock.json", "app/src-tauri/Cargo.toml", "app/src-tauri/Cargo.lock")


def manifests(root):
    return {name: (json if name.endswith(".json") else tomllib).loads((root / name).read_text(encoding="utf-8"))
            for name in FILES}


class ReleaseVersion(unittest.TestCase):
    def test_initial_version_and_manual_bump(self):
        self.assertEqual(release.next_version("0.1.2", []), "0.1.2")
        self.assertEqual(release.next_version("0.1.2", ["v0.1.2"]), "0.1.3")
        self.assertEqual(release.next_version("1.0.0", ["v0.9.9"]), "1.0.0")
        with self.assertRaises(ValueError):
            release.next_version("0.1", [])

    def test_only_stable_tags_count_in_numeric_order(self):
        tags = ["v0.1.10", "v0.1.9", "2.0.0", "v3.0.0-rc.1", "v4.0.0+build", "other-v5.0.0"]
        self.assertEqual(release.next_version("0.1.2", tags), "0.1.11")


class ReleaseStamp(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in FILES:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, self.root / name)
        floor = manifests(self.root)["app/package.json"]["version"]
        self.target = release.next_version(floor, ["v" + floor])

    def test_only_workov_changes_in_manifests_and_locks(self):
        expected = manifests(self.root)
        package, lock, cargo, crates = (expected[name] for name in FILES)
        workov, = [crate for crate in crates["package"] if crate["name"] == "workov"]
        for record in (package, lock, lock["packages"][""], cargo["package"], workov):
            record["version"] = self.target
        release.stamp(self.root, self.target)
        self.assertEqual(manifests(self.root), expected)

    def test_rejects_bad_target_and_inconsistent_source_versions(self):
        with self.assertRaises(ValueError):
            release.stamp(self.root, "v1.2.3")
        lock = manifests(self.root)["app/package-lock.json"]
        lock["packages"][""]["version"] = self.target
        (self.root / "app/package-lock.json").write_text(json.dumps(lock, indent=2), encoding="utf-8")
        with self.assertRaises(ValueError):
            release.stamp(self.root, self.target)
