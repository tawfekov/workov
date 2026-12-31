"""Shared landing policy. Only the merger runs the write operation, integrate."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True, stderr=subprocess.PIPE, timeout=10)


def read_object(path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"{path.name} must be a JSON object")
    return doc


def ticket_folder(root, tid):
    tickets = root / "specs/tickets"
    if re.fullmatch(r"[0-9]{3,}", tid):
        matches = [p for p in tickets.glob(tid + "-*") if p.is_dir() and not p.is_symlink()]
        if len(matches) == 1:
            return matches[0]
    raise ValueError(f"expected exactly one ticket folder for {tid}")


def outside_fences(text):
    """Examples in a ticket must never enable a push or bypass approval."""
    fence = None
    for line in text.splitlines(keepends=True):
        if fence:
            closing = line.strip()
            if len(closing) >= len(fence) and not closing.strip(fence[0]):
                fence = None
            continue
        opening = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if opening:
            fence = opening[1]
        else:
            yield line


def effective_mode(root, tid):
    config = read_object(root / "specs/worker-fleet.config.json")
    mode = config.get("landing", "direct")
    rd = (ticket_folder(root, tid) / "rd.md").read_text(encoding="utf-8")
    rd = "".join(outside_fences(rd))
    sections = re.findall(r"^##[ \t]+Landing[ \t]*\n(.*?)(?=^#{1,2}[ \t]|\Z)", rd, re.M | re.S)
    if sections:
        modes = re.findall(r"^-[ \t]+Mode:[ \t]*(\S+)[ \t]*$", sections[0], re.M)
        if len(sections) != 1 or len(modes) != 1:
            raise ValueError(f"ambiguous Landing section for {tid}")
        mode = modes[0]
    if mode not in ("approve", "direct", "pr"):
        raise ValueError(f"invalid landing mode for {tid}")
    return mode


def dispatch(root, tid):
    ledger = read_object(root / "job/router-state.json")
    for entry in reversed(ledger.get("dispatched", [])):
        if isinstance(entry, dict) and str(entry.get("ticket", "")).split("-", 1)[0] == tid:
            return entry
    return None


def verified_target(root, tid, entry):
    """Only a live branch at the exact commit verified for this attempt can be approved."""
    if not entry or entry.get("lastPhase") not in ("approved-awaiting-merge", "merging"):
        return None
    if entry.get("landing", "approve") != "approve":
        return None
    branch, attempt = entry.get("branch"), entry.get("attempt")
    if (not isinstance(branch, str) or not branch or branch in ("main", "master")
            or type(attempt) is not int or attempt < 1):
        return None
    try:
        if effective_mode(root, tid) != "approve":
            return None
        commit = git(root, "show-ref", "--verify", "--hash", "refs/heads/" + branch).strip()
    except (ValueError, OSError, subprocess.SubprocessError):
        return None
    if not commit or commit != entry.get("verifiedCommit"):
        return None
    return {"branch": branch, "commit": commit, "attempt": attempt}


def waiting_tickets(root):
    board = (root / "specs/tickets/BOARD.md").read_text(encoding="utf-8")
    return set(re.findall(r"^[ \t]*\|\s*([0-9]{3,})\s*\|[^|\n]*\|\s*awaiting-merge\s*\|", board, re.M | re.I))


def check_approval(root, tid, *, claimed=False):
    entry = dispatch(root, tid)
    target = verified_target(root, tid, entry)
    if not target or tid not in waiting_tickets(root):
        raise ValueError("no matching verified local merge")
    if claimed and entry["lastPhase"] != "merging":
        raise ValueError("router has not claimed this approval")
    if entry["lastPhase"] == "merging":
        approved = entry.get("approvedTarget")
    else:
        intent = read_object(root / f"job/control/{tid}.json")
        approved = intent.get("target") if intent.get("action") == "approve_merge" else None
    if approved != target:
        raise ValueError("approval is missing or stale, verify again")
    return target


def status_edits_only(root, waiting):
    """Only unstaged router status flips can pass the launcher's dirty-ticket guard."""
    changes = git(root, "status", "--porcelain=v1", "--untracked-files=normal", "-z", "--", "specs/tickets")
    for change in changes.split("\0"):
        if not change:
            continue
        if not change.startswith(" M "):
            return False
        path = change[3:]
        before = git(root, "show", "HEAD:" + path)
        after = (root / path).read_text(encoding="utf-8")
        if path == "specs/tickets/BOARD.md":
            def normalize(text):
                return re.sub(r"^([ \t]*\|\s*([0-9]+)\s*\|[^|\n]*\|)[^|\n]*(?=\|)",
                              lambda m: m[1] if m[2] in waiting else m[0], text, flags=re.M)
        else:
            match = re.fullmatch(r"specs/tickets/([0-9]+)-[^/]+/rd\.md", path)
            if not match or match[1] not in waiting or (root / path).parent != ticket_folder(root, match[1]):
                return False
            if re.findall(r"^\*\*Status:\*\* (.+)$", after, re.M) != ["awaiting-merge"]:
                return False

            def normalize(text):
                return re.sub(r"^\*\*Status:\*\* [a-z-]+$", "", text, count=1, flags=re.M)
        if normalize(before) != normalize(after):
            return False
    return True


def launch_mode(root):
    config = read_object(root / "specs/worker-fleet.config.json")
    waiting = waiting_tickets(root)
    for tid in waiting:
        path = root / f"job/control/{tid}.json"
        if not (path.is_file() and read_object(path).get("action") == "approve_merge"):
            # The router persists a claim before consuming the dashboard intent.
            try:
                check_approval(root, tid, claimed=True)
            except (FileNotFoundError, ValueError):
                continue
        if status_edits_only(root, waiting):
            return "resume"
        break
    return "fleet" if config.get("runtime") == "app" or config.get("landing") == "approve" else "router"


def landed_merge(root, base, commit):
    """Recognize the exact two-parent merge, even after a later status commit."""
    try:
        git(root, "merge-base", "--is-ancestor", commit, base)
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            return None
        raise
    merges = git(root, "log", "--first-parent", "--merges", "--format=%H %P", f"{commit}..{base}")
    for line in merges.splitlines():
        parents = line.split()
        if len(parents) == 3 and parents[2] == commit:
            return parents[0]
    raise ValueError("main already contains the target without an exact approved merge")


def lock_checkout(lock):
    """Hold until close. Keep the lock file so all waiters use the same inode."""
    if os.name == "nt":
        import msvcrt
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX)


def integrate(root, tid, command):
    """Merger only. Build a local candidate before advancing main. Never push."""
    if not command:
        raise ValueError("supply the project's integrated build command after --")
    if git(root, "branch", "--show-current").strip() != "main":
        raise ValueError("run integration in the main checkout")
    target = check_approval(root, tid, claimed=True)
    base = git(root, "rev-parse", "HEAD").strip()
    landed = landed_merge(root, base, target["commit"])
    if landed:
        print(landed)
        return
    with tempfile.TemporaryDirectory(prefix=f"workov-merge-{tid}-") as tmp:
        candidate = Path(tmp) / "candidate"
        git(root, "worktree", "add", "--detach", str(candidate), base)
        try:
            git(candidate, "merge", "--no-ff", "--no-edit", target["commit"])
            revision = git(candidate, "rev-parse", "HEAD").strip()
            if git(candidate, "rev-parse", "HEAD^1", "HEAD^2").splitlines() != [base, target["commit"]]:
                raise ValueError("unexpected merge parents")
            subprocess.run(command, cwd=candidate, check=True)
            if (git(candidate, "rev-parse", "HEAD").strip() != revision
                    or git(candidate, "status", "--porcelain", "--untracked-files=no")):
                raise ValueError("integrated build changed tracked files or HEAD")
            # Builds can overlap. Git's own locks do not cover the whole index
            # and ref update, so serialize the final recheck and fast-forward.
            with (root / "job/landing.lock").open("a+b") as lock:
                lock_checkout(lock)
                if (check_approval(root, tid, claimed=True) != target
                        or git(root, "branch", "--show-current").strip() != "main"):
                    raise ValueError("approval or checkout changed during verification")
                if git(root, "rev-parse", "HEAD").strip() != base:
                    raise ValueError("main changed during verification, rebuild the candidate")
                git(root, "merge", "--ff-only", revision)
            print(revision)
        finally:
            # Only this call's disposable candidate can be discarded. The worker's
            # checkout and the primary checkout never need a reset on failure.
            git(root, "worktree", "remove", "--force", str(candidate))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["mode", "check", "launch", "integrate"])
    parser.add_argument("ticket", nargs="?")
    parser.add_argument("build", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    try:
        if args.command == "launch":
            print(launch_mode(root))
        elif not args.ticket or not re.fullmatch(r"[0-9]{3,}", args.ticket):
            parser.error("supply a numeric ticket id of at least three digits")
        elif args.command == "integrate":
            integrate(root, args.ticket, args.build)
        elif args.command == "mode":
            print(effective_mode(root, args.ticket))
        else:
            print(json.dumps(check_approval(root, args.ticket)))
    except (ValueError, OSError, TypeError, subprocess.SubprocessError) as error:
        if isinstance(error, subprocess.CalledProcessError):
            for text in (error.stdout, error.stderr):
                if text:
                    print(text.strip(), file=sys.stderr)
        sys.exit(f"landing: {error}")
