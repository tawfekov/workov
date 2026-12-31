#!/usr/bin/env python3
"""wv-stop.py [--dry] [<fleet-root> ...]     (no root: every registered project)

Stopping or pausing the fleet must leave nothing of it running. The router loop is stopped by the dashboard; this stops
everything the loop's agents started and that outlives them:
  1. worker, tester, reviewer, merger... OpenCode sessions of the project (deleted, which aborts them);
  2. every process whose command line points into the project's folder or one of its worktrees (<root>-NNN-slug,
     .claude/worktrees): test runners, builds, dev servers (next, ng serve), esbuild, vitest, pnpm/npm, bash wrappers;
  3. orphaned Playwright / agent-browser headless Chrome (a browser check whose agent died keeps its renderer, often
     gigabytes and a whole core), plus the router loop and its wake watcher.
Never touched: the dashboard server, the Workov app, the OpenCode background service, and this process and its parents.
Prints one line per thing stopped."""
import json
import os
import re
import sqlite3
import shutil
import subprocess
import sys
import time
import tempfile
from pathlib import Path


def _wv_loc(key="root", home=None):
    """Where the Workov data lives: env WORKOV_HOME, else "root" in ~/.workov/location.json, else ~/Workov. key: root | hub | fleets | router
    (WV_HUB_DIR / WV_FLEETS_DIR / WV_ROUTER_HOME and the optional hub / fleets keys of location.json override just that folder)."""
    import json as _j
    env = {} if home else os.environ
    h = Path(home) if home else Path.home()
    try:
        c = _j.loads((h / ".workov" / "location.json").read_text(encoding="utf-8-sig"))
        c = c if isinstance(c, dict) else {}
    except Exception:
        c = {}
    root = str(env.get("WORKOV_HOME") or c.get("root") or (h / "Workov")).replace("\\", "/").rstrip("/")
    if key == "root":
        return root
    own = env.get({"hub": "WV_HUB_DIR", "fleets": "WV_FLEETS_DIR", "router": "WV_ROUTER_HOME"}[key]) or (c.get(key) if key != "router" and not env.get("WORKOV_HOME") else "")
    return str(own or (root + "/" + key)).replace("\\", "/").rstrip("/")

AGENTS = ("worker", "teammate", "implementer", "tester", "reviewer", "merger", "checker", "reproducer", "designer", "planner", "watchdog")
KEEP = ("shell-snapshots", "dashboard-server.py", "workov.exe", "opencode.exe\" serve", "wv-stop.py")
BROWSER = re.compile(r"chrome-headless-shell|ms-playwright|agent-browser", re.I)


def norm(p):
    return os.path.normcase(str(p)).replace("\\", "/").rstrip("/")


def plain(p):
    """forward slashes, spelling kept: the form to open a folder with (Linux tells Shop from shop). norm() is only for comparing."""
    return str(p).replace("\\", "/").rstrip("/")


def owns(r, path):
    """path (normalised) is the project r, inside it, or in one of its ticket worktrees next to it (<project>-NNN-slug); never shop-admin for shop"""
    return path == r or path.startswith(r + "/") or re.match(re.escape(r) + r"-[0-9]{3,}-", path) is not None


def named(folder):
    """matches a normalised command line that names this folder, or a file or ticket worktree of it"""
    return re.compile(re.escape(folder) + r"(?:-[0-9]{3,}-[^/\s\"']*)?(?=$|[/\"'\s;,:)\]]|\.(?:\s|$))")


def worktrees(root):
    """[(folder, branch)] of a project's worktrees, without the project itself"""
    try:
        out = subprocess.run(["git", "-C", root, "worktree", "list", "--porcelain"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30).stdout
    except Exception:
        return []
    res = []
    for block in out.replace("\r\n", "\n").split("\n\n"):
        m = re.search(r"^worktree (.+)$", block, re.M)
        b = re.search(r"^branch refs/heads/(.+)$", block, re.M)
        if m and norm(m.group(1).strip()) != norm(root):
            res.append((plain(m.group(1).strip()), b.group(1).strip() if b else ""))
    return res


def roots(args):
    if args:
        return [plain(a) for a in args]
    try:
        data = json.loads((Path.home() / ".workov" / "fleets.json").read_text(encoding="utf-8-sig"))
    except Exception:
        data = []
    return [plain(f.get("root", "")) for f in data if isinstance(f, dict) and f.get("root")]


def procs():
    if os.name != "nt":
        out = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,args="], capture_output=True, text=True, errors="replace").stdout.splitlines()
        res = []
        for ln in out:
            parts = ln.split(None, 2)
            if len(parts) == 3:
                res.append({"ProcessId": int(parts[0]), "ParentProcessId": int(parts[1]), "Name": os.path.basename(parts[2].split()[0]), "CommandLine": parts[2]})
        return res
    cmd = "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Json -Compress"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout or ""
    try:
        data = json.loads(out)
    except Exception:
        return []
    return data if isinstance(data, list) else [data]


def family(pid, plist, spare):
    """pid and everything it started, parents first, without the ones in `spare`"""
    kids, out, todo = {}, [], [pid]
    for p in plist:
        kids.setdefault(p["ParentProcessId"], []).append(p["ProcessId"])
    while todo:
        x = todo.pop(0)
        if x in out or x in spare:
            continue
        out.append(x)
        todo += kids.get(x, [])
    return out


def kill(pid, plist, spare):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
    else:
        for x in family(pid, plist, spare):  # a killed parent does not take its children with it here
            try:
                os.kill(x, 9)
            except OSError:
                pass


def neutral_sessions(rs):
    """the router runs workers from a neutral folder: attribute those sessions to a project by their ticket (wv-sessions.py)"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("wv_sessions", Path(__file__).resolve().parent / "wv-sessions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return [x for x in mod.live() if not x["id"].startswith("proc:") and any(norm(x["root"]) == norm(r) for r in rs)]


def stop_sessions(rs, dry):
    db = os.environ.get("OPENCODE_DB") or str(Path.home() / ".local" / "share" / "opencode" / "opencode.db")
    n = 0
    try:
        con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True, timeout=5)
        now = time.time() * 1000
        marks = ",".join("?" * len(AGENTS))
        for sid, title, d, upd in con.execute(
            "SELECT id, title, directory, time_updated FROM session_v2 WHERE agent IN (" + marks + ") AND time_archived IS NULL", AGENTS
        ):
            if now - (upd or 0) > 30 * 60 * 1000 or not any(owns(norm(r), norm(d or "")) for r in rs):
                continue
            print("session " + (title or sid))
            n += 1
            if not dry:
                subprocess.run([shutil.which("opencode") or "opencode", "session", "delete", sid], capture_output=True, timeout=60)
    except Exception:
        pass
    try:
        for x in neutral_sessions(rs):
            print("session " + x["title"])
            n += 1
            if not dry:
                subprocess.run([shutil.which("opencode") or "opencode", "session", "delete", x["id"]], capture_output=True, timeout=60)
    except Exception:
        pass
    return n


def _snapshot(wt, dry):
    """Diff the complete working tree against HEAD without writing even stat data to the real index."""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")

    def git(*args):
        return subprocess.run(["git", "-C", wt, *args], env=env, capture_output=True, check=True, timeout=120).stdout

    if dry:
        return git("status", "--porcelain", "--untracked-files=normal"), b""
    with tempfile.TemporaryDirectory() as temp:
        # Keep staged additions (including force-added files) visible, then expose untracked files to diff.
        current = Path(wt) / os.fsdecode(git("rev-parse", "--git-path", "index")).strip()
        private = Path(temp) / "index"
        if current.exists():
            shutil.copyfile(current, private)
        env["GIT_INDEX_FILE"] = str(private)
        options = ("--no-ext-diff", "--no-textconv", "--binary", "--full-index", "HEAD", "--")
        staged = git("diff", "--cached", *options)
        git("add", "--intent-to-add", "--", ".")
        return git("diff", *options), staged


def salvage_worktrees(rs, dry, selected=None):
    """Apply .patch to a clean checkout for the files and .patch.index with git apply --cached for the staged state.
    Either may be absent when that state matches HEAD. A pause supplies only its own linked checkouts."""
    from datetime import datetime
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    seen = set()
    for r in rs:
        for wt in selected if selected is not None else [path for path, _ in worktrees(r)]:
            if norm(wt) in seen:
                continue
            seen.add(norm(wt))
            try:
                diff, staged = _snapshot(wt, dry)
                if not diff and not staged:
                    continue
                dest = Path.home() / ".workov" / "history" / Path(r).name / (Path(wt).name + "-" + stamp + ".patch")
                if not dry:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                for path, data in ((dest, diff), (dest.with_suffix(".patch.index"), staged)):
                    if data:
                        if not dry:
                            path.write_bytes(data)
                        print(("would save worktree changes: " if dry else "worktree changes saved: ") + str(path))
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"could not save worktree changes in {wt}: {exc}", file=sys.stderr)


def stop_routers(dry):
    """The one router keeps its sessions in OpenCode's database: a stop must end them too, or the next start resumes an old router
    that still believes yesterday's dispatches (it relaunches workers). Deletes every router session of the neutral folder."""
    db = os.environ.get("OPENCODE_DB") or str(Path.home() / ".local" / "share" / "opencode" / "opencode.db")
    neutral = norm(_wv_loc("router"))
    n = 0
    try:
        con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True, timeout=5)
        for sid, title, d in con.execute("SELECT id, title, directory FROM session_v2 WHERE agent = 'router' AND parent_id IS NULL AND time_archived IS NULL"):
            if norm(d or "") == neutral or norm(d or "").startswith(neutral + "/"):
                print("router session " + (title or sid))
                n += 1
                if not dry:
                    subprocess.run([shutil.which("opencode") or "opencode", "session", "delete", sid], capture_output=True, timeout=60)
    except Exception:
        pass
    return n


def archive_logs(rs, dry):
    """the router log of a stopped run is history: move it to job/logs/ so the next start writes a fresh one"""
    from datetime import datetime
    for r in rs:
        f = Path(r) / "job" / "router-loop.log"
        try:
            if f.is_file() and f.stat().st_size:
                dest = f.parent / "logs" / ("router-loop-" + datetime.now().strftime("%Y%m%dT%H%M%S") + ".log")
                print(("would archive log to " if dry else "log archived to ") + str(dest))
                if not dry:
                    dest.parent.mkdir(exist_ok=True)
                    f.replace(dest)
        except OSError:
            pass


def stop_ticket(root, num, dry):
    """Pausing ONE ticket: stop only what belongs to it (its worker relay and Claude process, anything running in its worktree, its OpenCode
    sessions), nothing of the other tickets or of the router."""
    r = norm(root)
    wts = [wt for wt, b in worktrees(root) if re.search(r"(^|/)" + re.escape(num) + r"-", b)]
    salvage_worktrees([root], dry, wts)
    plist = procs()
    by = {p["ProcessId"]: p for p in plist}
    me, pid = set(), os.getpid()
    while pid in by and pid not in me:
        me.add(pid)
        pid = by[pid]["ParentProcessId"]
    me.add(os.getpid())
    marks = [named(r + "/job/inbox/" + num + ".jsonl")] + [named(norm(w)) for w in wts]
    hit = {}
    for p in plist:
        cl = norm(p.get("CommandLine") or "")
        if p["ProcessId"] in me or not cl or any(k in cl or k in (p.get("Name") or "").lower() for k in KEEP):
            continue
        if any(m.search(cl) for m in marks):
            hit[p["ProcessId"]] = p
    n = 0
    for pid, p in sorted(hit.items()):
        if p["ParentProcessId"] in hit:
            continue
        print(("would stop " if dry else "stopped ") + str(pid) + " " + str(p.get("Name")) + " " + (p.get("CommandLine") or "")[:100])
        n += 1
        if not dry:
            kill(pid, plist, me)
    try:
        for x in neutral_sessions([root]):
            if x["ticket"] == num:
                print("session " + x["title"])
                n += 1
                if not dry:
                    subprocess.run([shutil.which("opencode") or "opencode", "session", "delete", x["id"]], capture_output=True, timeout=60)
    except Exception:
        pass
    if wts:
        n += stop_sessions(wts, dry)
    if not n:
        print("nothing of ticket " + num + " was running")
    return 0


def main():
    if "--ticket" in sys.argv:
        i = sys.argv.index("--ticket")
        if i + 1 >= len(sys.argv) or not re.fullmatch(r"[0-9]{3,}", sys.argv[i + 1]):
            print("expected a full ticket number after --ticket", file=sys.stderr)
            return 2
        rest = [a for a in sys.argv[1:] if a not in ("--dry", "--ticket", sys.argv[i + 1])]
        return stop_ticket(rest[0], sys.argv[i + 1], "--dry" in sys.argv) if rest else 0
    dry = "--dry" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--dry"]
    rs = roots(args)
    if not rs:
        return 0
    plist = procs()
    by = {p["ProcessId"]: p for p in plist}
    me = set()
    pid = os.getpid()
    while pid in by and pid not in me:
        me.add(pid)
        pid = by[pid]["ParentProcessId"]
    me.add(os.getpid())
    try:
        salvage_worktrees(rs, dry)  # saving the work is best effort: it must never keep the agents running
    except Exception as e:
        print("could not save worktree changes: " + str(e))
    n = stop_sessions(rs, dry)
    if not args:
        n += stop_routers(dry)
    marks = [named(norm(x)) for r in rs for x in [r] + [w for w, _ in worktrees(r)]]
    hit = {}
    for p in plist:
        cl = norm(p.get("CommandLine") or "")
        if p["ProcessId"] in me or not cl or any(k in cl or k in (p.get("Name") or "").lower() for k in KEEP):
            continue
        in_project = any(m.search(cl) for m in marks)
        loop = re.search(r"\.claude/scripts/router-(loop|wake)\.sh\s*$|router-wake .* arm ", cl) is not None and " -c " not in cl
        orphan_browser = bool(BROWSER.search(p.get("CommandLine") or "")) and (p["ParentProcessId"] not in by or BROWSER.search(by[p["ParentProcessId"]].get("CommandLine") or "") is None) and not args
        # A caller naming specific roots must not stop another hub's router.
        if in_project or (loop and not args) or orphan_browser:
            hit[p["ProcessId"]] = p
    # a child dies with its parent: only kill the roots of each group
    for pid, p in sorted(hit.items()):
        if p["ParentProcessId"] in hit:
            continue
        print(("would stop " if dry else "stopped ") + str(pid) + " " + str(p.get("Name")) + " " + (p.get("CommandLine") or "")[:100])
        n += 1
        if not dry:
            kill(pid, plist, me)
    if not args:
        archive_logs(rs, dry)
    if not n:
        print("nothing of the fleet was running")
    return 0


if __name__ == "__main__":
    sys.exit(main())
