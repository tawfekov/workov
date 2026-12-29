"""Publish a prepared fleet without claiming or replacing pre-existing project files."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        if not path.is_symlink():
            return default
        raise


def write_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def save(path, data):
    write_bytes(path, (json.dumps(data, indent=2) + "\n").encode())


def registry(action, root, name=""):
    path = Path.home() / ".workov/fleets.json"
    items = read_json(path, [])
    if not isinstance(items, list) or not all(
        isinstance(i, dict) and isinstance(i.get("root"), str) and i["root"].strip()
        and isinstance(i.get("name", ""), str) for i in items
    ):
        raise ValueError(f"invalid project list in {path}")
    if action == "check":
        return
    others = [i for i in items if Path(i["root"]) != root]
    if action == "add" and others == items:
        save(path, items + [{"name": name or root.name, "root": root.as_posix()}])
    if action == "remove" and others != items:
        save(path, others)


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root)


def git_path(root, name):
    return root / os.fsdecode(git(root, "rev-parse", "--git-path", name).rstrip(b"\n"))


def entries(root):
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if rel.parts[0] == ".git" or "__pycache__" in rel.parts:
            continue
        if path.is_symlink() or path.is_file():
            yield rel, path


def destination(root, rel):
    if rel.anchor or ".." in rel.parts or ".git" in rel.parts:
        raise ValueError(f"invalid install path {rel}")
    path = root / rel
    for parent in rel.parents:
        directory = root / parent
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError(f"refusing to write through {directory}")
    return path


def fingerprint(path):
    if path.is_symlink():
        return "link:" + os.readlink(path)
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    if path.exists():
        return "other"
    return None


def update(root, files, owned, tracked):
    # Preflight every parent before changing files. A manifest records only paths
    # originally created by this installer, never all files in an ignored folder.
    plan = [(rel, src, destination(root, rel)) for rel, src in files]
    for rel, src, dst in plan:
        key = rel.as_posix()
        if rel in tracked:
            owned.pop(key, None)
            continue
        old = fingerprint(dst)
        if old is not None and old != owned.get(key):
            if old != fingerprint(src):
                print(f"keeping existing {dst}")
            continue
        if old is not None and (rel.parts[0] in ("specs", "job") or old == fingerprint(src)):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_symlink():
            if old is not None:
                dst.unlink()
            dst.symlink_to(os.readlink(src), target_is_directory=src.is_dir())
        else:
            # Replace the leaf, never write through a link or hard link.
            write_bytes(dst, src.read_bytes())
            shutil.copymode(src, dst)
        owned[key] = fingerprint(dst)


def project(root, stage=None):
    state = git_path(root, "workov-install.json")
    record = read_json(state, {"files": {}})
    owned = record["files"]
    tracked = {Path(os.fsdecode(f)) for f in git(root, "ls-files", "-z").split(b"\0") if f}
    # A staged deletion also belongs to the project.
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=root,
                      stdout=subprocess.DEVNULL).returncode == 0:
        tracked.update(Path(os.fsdecode(f)) for f in
                       git(root, "ls-tree", "-r", "--name-only", "-z", "HEAD").split(b"\0") if f)
    exclude = git_path(root, "info/exclude")
    original = exclude.read_bytes() if exclude.exists() else b""
    if stage is not None:
        update(root, entries(stage), owned, tracked)
        if not record.get("exclude"):
            # Mark our exact block so removing it cannot strip earlier user rules.
            block = "\n" + (KIT / "exclude.txt").read_text(encoding="utf-8") + "\n# end wv-fleet\n"
            write_bytes(exclude, original + block.encode())
            record["exclude"] = block
        save(state, record)
        return
    if not state.exists():
        raise ValueError("no Workov installation manifest; refusing to guess which files belong to Workov")
    plan = [(Path(k), destination(root, Path(k)), v) for k, v in owned.items()]
    for rel, path, digest in plan:
        if rel not in tracked and (path.is_file() or path.is_symlink()):
            if fingerprint(path) == digest:
                path.unlink()
    block = record.get("exclude", "").encode()
    if block and original.count(block) == 1:
        write_bytes(exclude, original.replace(block, b"", 1))
    state.unlink()


def runtime(commands):
    home = Path.home()
    state = home / ".workov/runtime-files.json"
    owned = read_json(state, {})
    files = [(Path(".wv-bin") / rel, src) for rel, src in entries(KIT / "wv-bin")]
    if commands:
        files += [
            (Path(".claude/commands/task.md"), KIT / "commands/task.md"),
            (Path(".claude/task-modes/ejad.md"), KIT / "commands/task-modes/ejad.md"),
            (Path(".claude/ejadtask.json"), KIT / "profile.example.json"),
            (Path(".config/opencode/plugins/approvals.js"), KIT / "overlay/.opencode/plugins/approvals.js"),
            (Path(".claude/wv-fleet/land.cjs"), KIT / "hub-files/.claude/scripts/land.cjs"),
            (Path(".claude/wv-fleet/completion-check.cjs"), KIT / "hub-files/.claude/scripts/completion-check.cjs"),
        ]
    update(home, files, owned, set())
    for rel, _ in files:
        path = home / rel
        if rel.parts[0] == ".wv-bin" and owned.get(rel.as_posix()) == fingerprint(path) and not path.is_symlink():
            path.chmod(path.stat().st_mode | 0o100)
    save(state, owned)


KIT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    action, target, *args = sys.argv[1:]
    root = Path(target).resolve()
    try:
        if action in ("install", "uninstall"):
            project(root, Path(args[0]) if args else None)
        elif action == "runtime":
            runtime(args[0] == "1")
        else:
            registry(action, root, *args)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit(f"Workov {action} failed for {root}: {exc}")
