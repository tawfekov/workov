"""Choose a release from stable Git tags and stamp the CI checkout before packaging."""
import argparse
import json
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}", re.ASCII)


def parse(version):
    if not VERSION.fullmatch(version):
        raise ValueError(f"Expected a stable version, got {version!r}")
    return tuple(map(int, version.split(".")))


def next_version(floor, tags):
    minimum = parse(floor)
    latest = max((parse(tag[1:]) for tag in tags if tag.startswith("v")
                  and VERSION.fullmatch(tag[1:])), default=None)
    if latest is None or latest < minimum:
        return floor
    major, minor, patch = latest
    return f"{major}.{minor}.{patch + 1}"


def stamp(root, version):
    """Keep the bundled About page, native binary and both lockfiles in sync."""
    app = root / "app"
    package = app / "package.json"
    lock = app / "package-lock.json"
    manifest = json.loads(package.read_text(encoding="utf-8"))
    npm = json.loads(lock.read_text(encoding="utf-8"))
    old = manifest["version"]
    if parse(version) < parse(old):
        raise ValueError("Release version is below the source version")
    for record in (manifest, npm, npm["packages"][""]):
        if record["name"] != "workov" or record["version"] != old:
            raise ValueError("Inconsistent Workov npm versions")
        record["version"] = version

    # Match the Workov package only, leaving dependency versions and checksums intact.
    updates = {}
    for filename in ("Cargo.toml", "Cargo.lock"):
        path = app / "src-tauri" / filename
        text = path.read_text(encoding="utf-8")
        entry = f'name = "workov"\nversion = "{old}"'
        if text.count(entry) != 1:
            raise ValueError(f"Inconsistent Workov version in {filename}")
        updates[path] = text.replace(entry, f'name = "workov"\nversion = "{version}"')
    for path, data in ((package, manifest), (lock, npm)):
        updates[path] = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    for path, text in updates.items():
        path.write_text(text, encoding="utf-8", newline="\n")


def tags(*args):
    return subprocess.check_output(["git", "tag", "--list", "v*", *args], cwd=ROOT, text=True).splitlines()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stamp", metavar="VERSION", help="Update the build checkout only")
    args = parser.parse_args()
    if args.stamp is not None:
        stamp(ROOT, args.stamp)
    elif not any(VERSION.fullmatch(tag[1:]) for tag in tags("--contains", "HEAD")):
        # A retry of an already released commit (or its ancestor) must not advance the tag.
        floor = json.loads((ROOT / "app/package.json").read_text(encoding="utf-8"))["version"]
        print(next_version(floor, tags()))
