"""Workspace API for the dashboard (installed as .claude/scripts/wv_workspace.py by patches/tmzm-workspace.cjs).

Routes (all under /api/ws/, hooked into dashboard-server.py by two anchored lines):
  GET  projects | wtinfo | tree | file | status | diff | blob | blame | log | show | search | delinfo | branches | settings | app/<asset> | pty/stream | pty/read | pty/list
  POST file | stage | hunk | commit | stash | rename | delete | discard | switch | editor | settings | pty/open | pty/write | pty/resize | pty/keepalive | pty/detach | pty/killall | pty/close

Security model
  * A client never sends an absolute path. It names a registered project (the NAME in ~/.workov/fleets.json) and optionally
    one of its ticket worktrees (a bare folder name under <project>-tickets/), plus a path RELATIVE to that folder.
  * Every path is checked twice: textually (no "..", no drive letters or ":" streams, no backslash tricks, no reserved device
    names, no ".git" component) and after realpath() (symlinks and junctions are resolved, the result must stay inside the
    folder, a worktree must itself be a direct child of <project>-tickets). Nothing outside is readable or writable.
  * Reads and writes of secret-looking files (.env, *.pem, *.key, id_rsa, credentials...) are refused.
  * Size limits on reads, writes, request bodies, listings, diffs, search results and terminal buffers.
  * Every subprocess is an argv list (never shell=True). User text reaches git only after "--", after "-e", via stdin, or
    after a strict regex (refs, stash numbers).
  * Reads follow the dashboard's normal rule (loopback open, remote needs the token). Everything that changes something
    (write, stage, commit, stash, launch an editor, terminal) needs the token in a header, even from loopback, a same-origin
    request, a JSON body, and is refused for the read-only link.
  * "Extra roots" (any folder the owner picks with "Open folder...") widen the confinement ONLY through an explicit allowlist:
    the folder is added by an authenticated POST (token in a header, same origin) to ~/.workov/workspace.json under
    "extraRoots" (as a realpath). It is refused when it is a drive root, a system folder (Windows, Program Files, ProgramData,
    /etc, /usr, ...), the user profile folder itself or one of its ancestors, or inside a credentials folder (.ssh, .aws,
    .gnupg, .config, .kube, .docker). Every request re-checks that the stored folder still resolves to the same real path and is
    still allowed (a symlink swapped in later is dropped). After that an extra root behaves exactly like a registered project:
    the same per-request confinement, secret-file refusal, size limits and token rules apply. The folder browser
    (GET browse) lists directory NAMES only, needs the token header, and hides the same refused locations.
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

try:
    import wv_pty  # ConPTY terminal (installed next to this file by tmzm-workspace)
except ImportError:  # pragma: no cover
    wv_pty = None

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_READ = 2_000_000
MAX_WRITE = 2_000_000
MAX_BODY = 4_000_000
MAX_ENTRIES = 5000
MAX_DIFF = 2_000_000
MAX_SEARCH = 400
MAX_LOG = 1000
GIT_TIMEOUT = 25
PTY_MAX_SESSIONS = 4
PTY_BEAT_SECONDS = 25      # kill a terminal when nothing has attached to it or sent a heartbeat for this long (app/window closed, crash, sleep)
PTY_DETACH_GRACE = 20      # after an explicit detach (page unload) kill after this many seconds unless a page reattaches (reload)
PTY_STREAM_BEAT = 5.0      # the output stream writes a keepalive this often, which also notices a closed browser quickly
ASSET_DIR = Path(__file__).resolve().parent.parent / "dashboard" / "workspace"
SETTINGS_FILE = Path.home() / ".workov" / "workspace.json"

_DENY_NAMES = re.compile(r"(^\.env($|\.(?!example$|sample$|template$))|\.pem$|\.key$|\.pfx$|\.p12$|^id_(rsa|dsa|ecdsa|ed25519)|^credentials|\.keystore$)", re.I)
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CLOCK$", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@{}~^-]{0,200}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{4,40}$")
_WT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,120}$")
_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8",
          ".json": "application/json; charset=utf-8", ".ttf": "font/ttf", ".woff2": "font/woff2", ".svg": "image/svg+xml", ".map": "application/json"}
_APP_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
            "connect-src 'self'; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


class WsError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------- registry and path confinement

_fleet_cache = {"t": 0.0, "rows": []}


def fleets():
    """[{name, group, root(real path str)}] from ~/.workov/fleets.json, cached for 3 seconds."""
    now = time.time()
    if now - _fleet_cache["t"] < 3 and _fleet_cache["rows"]:
        return _fleet_cache["rows"]
    rows = []
    try:
        data = json.loads((Path.home() / ".workov" / "fleets.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = []
    for r in data if isinstance(data, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("root"), str) or not isinstance(r.get("name"), str):
            continue
        try:
            real = os.path.realpath(r["root"])
        except (OSError, ValueError):
            continue
        if os.path.isdir(real):
            rows.append({"name": r["name"], "group": str(r.get("group") or ""), "root": real})
    for real in extra_roots():
        label = (os.path.basename(real) or real) + " (folder)"
        n, k = label, 2
        while any(r["name"] == n for r in rows):
            n = "%s %d" % (label, k)
            k += 1
        rows.append({"name": n, "group": "Folders", "root": real, "extra": True})
    _fleet_cache.update(t=now, rows=rows)
    return rows


_SENSITIVE_DIRS = {".ssh", ".aws", ".gnupg", ".config", ".kube", ".docker", ".azure", ".gcloud"}
_SYSTEM_DIRS = ("windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "system volume information", "recovery",
                "etc", "usr", "bin", "sbin", "lib", "lib64", "var", "boot", "proc", "sys", "dev", "root", "system", "library", "private", "applications")


def root_denied(real):
    """Why `real` (a realpath) may not be an extra root, or '' when it may."""
    n = os.path.normcase(os.path.realpath(real)).rstrip("\\/")
    drive, rest = os.path.splitdrive(n)
    if not rest.strip("\\/"):
        return "A drive or filesystem root cannot be opened here."
    parts = [p for p in re.split(r"[\\/]+", rest) if p]
    if parts and parts[0] in _SYSTEM_DIRS:
        return "System folders cannot be opened here."
    if any(p in _SENSITIVE_DIRS for p in parts):
        return "Credential and configuration folders cannot be opened here."
    try:
        home = os.path.normcase(os.path.realpath(str(Path.home()))).rstrip("\\/")
        if n == home or home.startswith(n + os.sep):
            return "Your user profile folder (or a folder that contains it) cannot be opened here. Pick a project folder inside it."
    except OSError:
        pass
    return ""


def _settings_raw():
    try:
        j = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return j if isinstance(j, dict) else {}
    except (OSError, ValueError):
        return {}


def extra_roots():
    """Allow-listed extra folders from ~/.workov/workspace.json, re-validated now (realpath unchanged, exists, still allowed)."""
    out = []
    lst = _settings_raw().get("extraRoots")
    for r in lst if isinstance(lst, list) else []:
        if not isinstance(r, str) or not os.path.isabs(r):
            continue
        try:
            real = os.path.realpath(r)
        except (OSError, ValueError):
            continue
        if os.path.normcase(real) != os.path.normcase(os.path.normpath(r)) or not os.path.isdir(real) or root_denied(real):
            continue
        if real not in out:
            out.append(real)
    return out


def _save_extra(lst):
    j = _settings_raw()
    j["extraRoots"] = lst[:50]
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(j), encoding="utf-8")
    _fleet_cache["t"] = 0.0


def roots_add(body):
    raw = str(body.get("path") or "")
    if not raw or len(raw) > 1000 or "\x00" in raw or not os.path.isabs(raw):
        raise WsError(400, "Pick a folder (a full path).")
    real = os.path.realpath(raw)
    if not os.path.isdir(real):
        raise WsError(404, "That folder does not exist.")
    why = root_denied(real)
    if why:
        raise WsError(403, why)
    if any(os.path.normcase(f["root"]) == os.path.normcase(real) for f in fleets()):
        raise WsError(409, "That folder is already available.")
    lst = [r for r in extra_roots()] + [real]
    _save_extra(lst)
    return {"ok": True, "projects": op_projects()["projects"], "name": next((f["name"] for f in fleets() if os.path.normcase(f["root"]) == os.path.normcase(real)), "")}


def roots_remove(body):
    real = os.path.normcase(os.path.realpath(str(body.get("path") or "")))
    lst = [r for r in extra_roots() if os.path.normcase(r) != real]
    _save_extra(lst)
    return {"ok": True, "projects": op_projects()["projects"]}


def op_browse(path):
    """Directory names only. Empty path = the drives (Windows) or the user's home (elsewhere)."""
    path = str(path or "")
    if not path:
        if os.name == "nt":
            import string
            return {"path": "", "parent": None, "dirs": [{"name": d + ":\\", "path": d + ":\\"} for d in string.ascii_uppercase if os.path.isdir(d + ":\\")], "canAdd": False, "why": "Pick a drive, then a folder."}
        path = str(Path.home())
    if "\x00" in path or len(path) > 1000 or not os.path.isabs(path):
        raise WsError(400, "Bad folder.")
    real = os.path.realpath(path)
    if not os.path.isdir(real):
        raise WsError(404, "Not a folder.")
    dirs = []
    try:
        with os.scandir(real) as it:
            for e in it:
                try:
                    if not e.is_dir(follow_symlinks=False) or e.name.startswith("$"):
                        continue
                except OSError:
                    continue
                full = os.path.join(real, e.name)
                if e.name.lower() in _SENSITIVE_DIRS:
                    continue
                dirs.append({"name": e.name, "path": full})
                if len(dirs) >= 2000:
                    break
    except OSError:
        raise WsError(403, "Cannot list this folder.")
    dirs.sort(key=lambda d: d["name"].lower())
    par = os.path.dirname(real.rstrip("\\/"))
    parent = par if par and os.path.normcase(par) != os.path.normcase(real.rstrip("\\/")) else ("" if os.name == "nt" else None)
    why = root_denied(real)
    return {"path": real, "parent": parent, "dirs": dirs, "canAdd": not why, "why": why}


def _within(child, parent):
    c, p = os.path.normcase(os.path.realpath(child)), os.path.normcase(os.path.realpath(parent))
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:  # different drives
        return False


def tickets_dir(root):
    return os.path.join(os.path.dirname(root), os.path.basename(root) + "-tickets")


def worktrees_of(root):
    td = tickets_dir(root)
    out = []
    try:
        with os.scandir(td) as it:
            for e in it:
                if e.is_dir(follow_symlinks=False) and _WT_RE.match(e.name):
                    out.append(e.name)
    except OSError:
        pass
    return sorted(out)


def base_for(project, wt=""):
    """The folder a request works in: a registered project root, or one worktree directly under <project>-tickets."""
    project = str(project or "")
    row = next((f for f in fleets() if f["name"] == project), None)
    if not row:
        raise WsError(404, "Unknown project.")
    if not wt:
        return row["root"]
    wt = str(wt)
    if not _WT_RE.match(wt) or wt in (".", "..") or wt.endswith((" ", ".")):
        raise WsError(400, "Bad worktree name.")
    td = tickets_dir(row["root"])
    cand = os.path.join(td, wt)
    if not os.path.isdir(cand):
        raise WsError(404, "Unknown worktree.")
    real = os.path.realpath(cand)
    # the worktree must really live directly inside <project>-tickets (a junction pointing elsewhere is refused)
    if os.path.normcase(os.path.dirname(real)) != os.path.normcase(os.path.realpath(td)):
        raise WsError(403, "That worktree is not inside the project's tickets folder.")
    return real


def clean_rel(rel, allow_git=False):
    rel = str(rel or "").replace("\\", "/")
    if "\x00" in rel or len(rel) > 1000:
        raise WsError(400, "Bad path.")
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or rel.startswith("~"):
        raise WsError(400, "Paths are relative to the project folder.")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    for p in parts:
        if p == ".." or ":" in p or p.endswith((" ", ".")) or any(c in p for c in '<>"|?*') or any(ord(c) < 32 for c in p):
            raise WsError(400, "That path is not allowed.")
        if p.split(".")[0].upper() in _RESERVED:
            raise WsError(400, "That path is not allowed.")
        if not allow_git and p.lower() == ".git":
            raise WsError(403, "The .git folder is not reachable from here.")
    return parts


def safe_path(base, rel, secrets_ok=True):
    """Absolute path of `rel` inside `base`, symlinks resolved, or WsError. The target may not exist yet (new file)."""
    parts = clean_rel(rel)
    full = os.path.realpath(os.path.join(base, *parts)) if parts else os.path.realpath(base)
    if not _within(full, base):
        raise WsError(403, "That path leaves the project folder.")
    # the checks count for the file that is really opened, not only for the name as typed: a link, or a Windows short name (ENV~1, GIT~1)
    real = os.path.relpath(full, os.path.realpath(base)).replace("\\", "/").split("/")
    if any(p.lower() == ".git" for p in real):
        raise WsError(403, "The .git folder is not reachable from here.")
    if not secrets_ok and parts and (_DENY_NAMES.search(parts[-1]) or _DENY_NAMES.search(real[-1])):
        raise WsError(403, "Files that hold secrets are not opened here. Use your own editor for " + parts[-1] + ".")
    return full, "/".join(parts)


def _ref(v, allow_index=False):
    v = str(v or "HEAD")
    if allow_index and v == ":":
        return ":"
    if not (_REF_RE.match(v) or _SHA_RE.match(v)) or v.startswith("-") or ".." in v:
        raise WsError(400, "Bad ref.")
    return v


# ---------------------------------------------------------------- git

def git(cwd, *args, inp=None, timeout=GIT_TIMEOUT, limit=None, check=True, read_only=True):
    cmd = ["git"] + (["--no-optional-locks"] if read_only else []) + ["-c", "core.quotepath=false", *args]
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_EDITOR="true", GIT_PAGER="cat", LC_ALL="C.UTF-8")
    try:
        r = subprocess.run(cmd, cwd=cwd, input=inp, capture_output=True, timeout=timeout, creationflags=NOWIN, env=env)
    except subprocess.TimeoutExpired:
        raise WsError(504, "git took too long.")
    except OSError:
        raise WsError(500, "git is not available.")
    if check and r.returncode != 0:
        msg = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
        raise WsError(400, msg[:600] or "git failed.")
    out = r.stdout
    return (out[:limit] if limit else out), r.returncode


def _txt(b):
    return b.decode("utf-8", "replace")


def is_repo(base):
    try:
        out, rc = git(base, "rev-parse", "--is-inside-work-tree", check=False)
        return rc == 0 and out.strip() == b"true"
    except WsError:
        return False


def need_repo(base):
    if not is_repo(base):
        raise WsError(404, "This folder has no git repository.")
    out, rc = git(base, "rev-parse", "--show-prefix", check=False)
    if rc == 0 and out.strip():
        raise WsError(404, "This folder is inside a git repository but is not its top folder. Open the repository's top folder to use source control.")


def parse_status(base):
    out, _ = git(base, "status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all", limit=4_000_000)
    recs = out.split(b"\x00")
    info = {"branch": "", "oid": "", "upstream": "", "ahead": 0, "behind": 0}
    entries = []
    i = 0
    while i < len(recs):
        r = _txt(recs[i])
        i += 1
        if not r:
            continue
        if r.startswith("# branch.head "):
            info["branch"] = r[14:]
        elif r.startswith("# branch.oid "):
            info["oid"] = r[13:]
        elif r.startswith("# branch.upstream "):
            info["upstream"] = r[18:]
        elif r.startswith("# branch.ab "):
            m = re.match(r"# branch\.ab \+(\d+) -(\d+)", r)
            if m:
                info["ahead"], info["behind"] = int(m.group(1)), int(m.group(2))
        elif r[0] == "1":
            p = r.split(" ", 8)
            entries.append({"x": p[1][0], "y": p[1][1], "path": p[8]})
        elif r[0] == "2":
            p = r.split(" ", 9)
            orig = _txt(recs[i]) if i < len(recs) else ""
            i += 1
            entries.append({"x": p[1][0], "y": p[1][1], "path": p[9], "orig": orig})
        elif r[0] == "u":
            p = r.split(" ", 10)
            entries.append({"x": "U", "y": "U", "path": p[10], "conflict": True})
        elif r[0] == "?":
            entries.append({"x": "?", "y": "?", "path": r[2:]})
        if len(entries) >= MAX_ENTRIES:
            break
    return info, entries


def parse_blame(raw):
    commits, lines, cur = {}, [], None
    for ln in raw.split("\n"):
        if ln.startswith("\t"):
            lines.append(cur)
            continue
        m = re.match(r"^([0-9a-f]{40}) \d+ \d+(?: \d+)?$", ln)
        if m:
            cur = m.group(1)
            commits.setdefault(cur, {"sha": cur, "author": "", "time": 0, "summary": ""})
            continue
        if cur is None:
            continue
        c = commits[cur]
        if ln.startswith("author "):
            c["author"] = ln[7:]
        elif ln.startswith("author-time "):
            c["time"] = int(ln[12:] or 0)
        elif ln.startswith("summary "):
            c["summary"] = ln[8:]
    return commits, lines


LOG_FMT = "--format=%x1e%H%x1f%P%x1f%an%x1f%at%x1f%s%x1f%D"


def parse_log(raw):
    rows = []
    for rec in raw.split("\x1e"):
        f = rec.strip("\n").split("\x1f")
        if len(f) < 6 or not f[0].strip():
            continue
        refs = [x.strip() for x in f[5].strip().split(",") if x.strip()]
        rows.append({"sha": f[0].strip(), "parents": f[1].split(), "author": f[2], "time": int(f[3] or 0), "subject": f[4], "refs": refs})
    return rows


# ---------------------------------------------------------------- settings

def get_settings():
    d = {"editor": "auto"}
    try:
        j = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(j, dict) and j.get("editor") in ("auto", "code", "codium"):
            d["editor"] = j["editor"]
    except (OSError, ValueError):
        pass
    d["available"] = {n: bool(_find_editor(n)) for n in ("code", "codium")}
    d["extraRoots"] = extra_roots()
    return d


def set_settings(body):
    ed = str(body.get("editor") or "")
    if ed not in ("auto", "code", "codium"):
        raise WsError(400, "editor must be auto, code or codium.")
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    j = _settings_raw()
    j["editor"] = ed
    SETTINGS_FILE.write_text(json.dumps(j), encoding="utf-8")
    return get_settings()


def _find_editor(which):
    names = {"code": ["code", "code-insiders"], "codium": ["codium", "vscodium"]}[which]
    for n in names:
        p = shutil.which(n)
        if p:
            # on Windows `code` is a .cmd shim: start the real executable next to it instead of going through cmd.exe
            if p.lower().endswith((".cmd", ".bat")):
                for exe in ("Code.exe", "Code - Insiders.exe", "VSCodium.exe"):
                    cand = os.path.join(os.path.dirname(os.path.dirname(p)), exe)
                    if os.path.isfile(cand):
                        return cand
                return None
            return p
    return None


def open_editor(base):
    pref = get_settings()["editor"]
    order = ["code", "codium"] if pref in ("auto", "code") else ["codium", "code"]
    if pref != "auto":
        order = [pref]
    exe = next((e for e in (_find_editor(n) for n in order) if e), None)
    if not exe:
        raise WsError(404, "VS Code or VSCodium was not found on this computer (the `code` / `codium` command).")
    subprocess.Popen([exe, base], cwd=base, creationflags=NOWIN | getattr(subprocess, "DETACHED_PROCESS", 0), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return {"ok": True, "editor": os.path.basename(exe)}


# ---------------------------------------------------------------- terminal sessions
# Design: a REAL pseudo console (Windows ConPTY, see wv_pty.py) hosting Git Bash (else PowerShell/cmd). The child sees a TTY, so
# Ctrl+C, Tab completion, history, colours and full-screen programs (vim, less, claude, opencode) work. Output is streamed to the
# page (fetch + text/event-stream frames, base64 of the raw bytes, resumable by absolute offset) and kept in a 2 MB ring buffer
# so a reloaded page reattaches to the living terminal with its scrollback. Input and resize are small POSTs.
# Safety: token always required (even on loopback; header only, never in a URL), same-origin POSTs, at most PTY_MAX_SESSIONS,
# a terminal with no page attached is killed after PTY_BEAT_SECONDS (20 s after an explicit detach); an attached output stream or a
# heartbeat from the page keeps it alive; the app asks for /pty/killall when it quits; and the job object kills the tree if this process dies, the dashboard token is removed from the child's
# environment, the shell STARTS inside a registered project/worktree/extra-root folder (confined by safe_path), then it is a real
# shell: it can `cd` anywhere the owner's account can reach, exactly like the Claude chat's Bash tool.

_pty = {}
_pty_lock = threading.Lock()
_reaper = [None]
_pty_seq = [0]


class _Session:
    def __init__(self, pty, cwd, kind, project, wt, title):
        self.pty, self.cwd, self.kind, self.project, self.wt, self.title = pty, cwd, kind, project, wt, title
        self.attached = 0
        self.last = time.time()   # last sign of a page: input, heartbeat, an attached stream
        self.kill_at = None       # set by an explicit detach
        self.created = time.time()

    @property
    def alive(self):
        return self.pty.alive and not self.pty.closed

    def kill(self):
        self.pty.close()


def _reap_loop():
    while True:
        time.sleep(3)
        now = time.time()
        with _pty_lock:
            for sid, s in list(_pty.items()):
                gone = (not s.alive and s.attached == 0 and now - s.last > 120) or (s.attached == 0 and now - s.last > PTY_BEAT_SECONDS) \
                    or (s.kill_at is not None and now > s.kill_at and s.attached == 0)
                if gone:
                    s.kill()
                    _pty.pop(sid, None)


def _ensure_reaper():
    if _reaper[0] is None:
        t = threading.Thread(target=_reap_loop, name="wv-pty-reaper", daemon=True)
        t.start()
        _reaper[0] = t
        import atexit
        atexit.register(lambda: [s.kill() for s in list(_pty.values())])


def pty_open(base, sub="", project="", wt="", cols=120, rows=30, title=""):
    if wv_pty is None or not wv_pty.available():
        raise WsError(501, "This computer has no Windows pseudo console (needs Windows 10 build 17763 or newer).")
    if sub:
        full, _ = safe_path(base, sub)
        if not os.path.isdir(full):
            raise WsError(404, "Not a folder.")
        base = full
    try:
        cols, rows = max(20, min(int(cols), 400)), max(5, min(int(rows), 150))
    except (TypeError, ValueError):
        cols, rows = 120, 30
    now = time.time()
    with _pty_lock:
        for sid, s in list(_pty.items()):
            if not s.alive and s.attached == 0:
                s.kill()
                _pty.pop(sid, None)
        if len(_pty) >= PTY_MAX_SESSIONS:
            raise WsError(429, "Too many terminals are open (max %d). Close one first." % PTY_MAX_SESSIONS)
        argv, kind, extra = wv_pty.find_shell()
        try:
            pty = wv_pty.ConPty(argv, base, wv_pty.build_env(extra), cols, rows)
        except wv_pty.PtyError as e:
            raise WsError(500, "Could not start a shell: %s" % e)
        sid = secrets.token_hex(8)
        _ensure_reaper()
        _pty_seq[0] += 1
        n = _pty_seq[0]
        _pty[sid] = _Session(pty, base, kind, str(project or "")[:80], str(wt or "")[:120], (str(title)[:40] if title else "%s %d" % (kind, n)))
    return {"id": sid, "shell": kind, "mode": "conpty", "cwd": base, "title": _pty[sid].title, "cols": cols, "rows": rows}


def _sess(sid):
    s = _pty.get(str(sid))
    if not s:
        raise WsError(404, "That terminal is closed.")
    return s


def pty_list(project="", wt=""):
    with _pty_lock:
        return {"terminals": [{"id": sid, "title": s.title, "shell": s.kind, "cwd": s.cwd, "alive": s.alive, "cols": s.pty.cols, "rows": s.pty.rows}
                              for sid, s in _pty.items() if s.project == str(project) and s.wt == str(wt)]}


def pty_write(sid, data):
    s = _sess(sid)
    if not s.alive:
        raise WsError(410, "That terminal has ended.")
    data = str(data)
    if len(data) > 20000:
        raise WsError(413, "Too much input at once.")
    s.last = time.time()
    s.kill_at = None
    try:
        s.pty.write(data.encode("utf-8"))
    except wv_pty.PtyError:
        raise WsError(410, "That terminal has ended.")
    return {"ok": True}


def pty_resize(sid, cols, rows):
    s = _sess(sid)
    try:
        s.pty.resize(int(cols), int(rows))
    except (TypeError, ValueError):
        raise WsError(400, "Bad size.")
    return {"ok": True}


def pty_read(sid, since, wait=0):
    """Long-poll fallback and test helper: raw output after offset `since` as base64."""
    import base64
    s = _sess(sid)
    data, end, alive, reset = s.pty.read(max(0, since), min(25.0, max(0.0, wait)))
    return {"data": base64.b64encode(data).decode("ascii"), "next": end, "alive": alive, "reset": reset, "code": s.pty.exit_code}


def pty_stream(handler, sid, since):
    """Server-sent-events style stream over a normal response (the page reads it with fetch + headers, so the token never
    appears in a URL). Frames: `id: <next offset>`, `event: o` + base64 data; `event: reset` (the offset fell out of the ring);
    `event: exit` when the shell ended. Comment lines every ~15 s keep proxies and the browser from timing out."""
    import base64
    s = _sess(sid)
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache, no-transform")
    handler.send_header("X-Accel-Buffering", "no")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.close_connection = True
    out = handler.wfile
    with _pty_lock:
        s.attached += 1
    s.kill_at = None
    s.last = time.time()
    try:
        out.write(b"retry: 1000\n\n")
        out.flush()
        pos = max(0, since)
        while True:
            data, end, alive, reset = s.pty.read(pos, PTY_STREAM_BEAT)
            s.last = time.time()
            if reset:
                out.write(b"event: reset\ndata: 1\n\n")
            if data:
                start = end - len(data)
                for i in range(0, len(data), 49152):
                    part = data[i:i + 49152]
                    out.write(b"id: %d\nevent: o\ndata: %s\n\n" % (start + i + len(part), base64.b64encode(part)))
                pos = end
            elif alive:
                out.write(b": ka\n\n")
            out.flush()
            if not alive and not data:
                out.write(b"event: exit\ndata: %d\n\n" % (s.pty.exit_code if s.pty.exit_code is not None else -1))
                out.flush()
                break
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError):
        pass
    finally:
        with _pty_lock:
            s.attached = max(0, s.attached - 1)
            s.last = time.time()


def pty_keepalive(ids):
    now = time.time()
    n = 0
    for sid in (ids or [])[:16]:
        s = _pty.get(str(sid))
        if s:
            s.last, s.kill_at = now, None
            n += 1
    return {"ok": True, "alive": n}


def pty_detach(ids):
    """The page is going away (pagehide): start the short grace now. A reload reattaches within it; nothing else keeps the shell."""
    now = time.time()
    for sid in (ids or [])[:16]:
        s = _pty.get(str(sid))
        if s:
            s.kill_at = now + PTY_DETACH_GRACE
            s.last = min(s.last, now - PTY_BEAT_SECONDS + PTY_DETACH_GRACE)
    return {"ok": True}


def pty_killall():
    with _pty_lock:
        items = list(_pty.values())
        _pty.clear()
    for s in items:
        s.kill()
    return {"ok": True, "killed": len(items)}


def pty_close(sid):
    with _pty_lock:
        s = _pty.pop(str(sid), None)
    if s:
        s.kill()
    return {"ok": True}


# ---------------------------------------------------------------- handlers

def _q(qs, k, d=""):
    return (qs.get(k, [d])[0] or d)


def op_projects():
    rows = []
    for f in fleets():
        rows.append({"name": f["name"], "group": f["group"], "root": f["root"], "ticketsDir": tickets_dir(f["root"]), "worktrees": worktrees_of(f["root"]), "extra": bool(f.get("extra"))})
    return {"projects": rows}


def op_wtinfo(project):
    base = base_for(project)
    out = {}
    if is_repo(base):
        raw, _ = git(base, "worktree", "list", "--porcelain")
        cur = {}
        for ln in _txt(raw).split("\n") + [""]:
            if not ln:
                if cur.get("path"):
                    out[os.path.normcase(os.path.realpath(cur["path"]))] = cur.get("branch", "").replace("refs/heads/", "") or ("(detached)" if cur.get("detached") else "")
                cur = {}
            elif ln.startswith("worktree "):
                cur["path"] = ln[9:]
            elif ln.startswith("branch "):
                cur["branch"] = ln[7:]
            elif ln == "detached":
                cur["detached"] = True
    res = [{"name": n, "branch": out.get(os.path.normcase(os.path.realpath(os.path.join(tickets_dir(base), n))), "")} for n in worktrees_of(base)]
    return {"main": out.get(os.path.normcase(base), ""), "worktrees": res}


def op_tree(base, path):
    full, rel = safe_path(base, path)
    if not os.path.isdir(full):
        raise WsError(404, "Not a folder.")
    items = []
    try:
        with os.scandir(full) as it:
            for e in it:
                if e.name.lower() == ".git":
                    continue
                try:
                    d = e.is_dir(follow_symlinks=False)
                    size = 0 if d else e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                items.append({"name": e.name, "dir": d, "size": size, "link": e.is_symlink()})
                if len(items) >= MAX_ENTRIES:
                    break
    except OSError as e:
        raise WsError(403, "Cannot list this folder.")
    items.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    ign = set()
    if items and is_repo(base):
        names = [("%s/%s" % (rel, i["name"]) if rel else i["name"]) for i in items]
        try:
            out, _ = git(base, "check-ignore", "-z", "--stdin", inp="\x00".join(names).encode("utf-8") + b"\x00", check=False)
            ign = {_txt(x) for x in out.split(b"\x00") if x}
        except WsError:
            pass
        for i, n in zip(items, names):
            i["ign"] = n in ign
    return {"path": rel, "entries": items, "truncated": len(items) >= MAX_ENTRIES}


def op_file_read(base, path):
    full, rel = safe_path(base, path, secrets_ok=False)
    if not os.path.isfile(full):
        raise WsError(404, "No such file.")
    st = os.stat(full)
    with open(full, "rb") as f:
        raw = f.read(MAX_READ + 1)
    if len(raw) > MAX_READ:
        return {"path": rel, "size": st.st_size, "tooBig": True, "mtime": str(st.st_mtime_ns)}
    if b"\x00" in raw[:8000]:
        return {"path": rel, "size": st.st_size, "binary": True, "mtime": str(st.st_mtime_ns)}
    enc = "utf-8"
    if raw.startswith(b"\xef\xbb\xbf"):
        enc, raw = "utf-8-sig", raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        enc, text = "latin-1", raw.decode("latin-1")
    return {"path": rel, "size": st.st_size, "content": text, "encoding": enc, "eol": "crlf" if "\r\n" in text else "lf", "mtime": str(st.st_mtime_ns)}


_RES_EXTS = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", ".json", ".css", ".scss", ".sass", ".less", ".py", ".html", ".md")
_RES_LANG = {".ts": "TypeScript", ".tsx": "TypeScript React", ".js": "JavaScript", ".jsx": "JavaScript React", ".mjs": "JavaScript", ".cjs": "JavaScript", ".vue": "Vue", ".svelte": "Svelte",
             ".json": "JSON", ".css": "CSS", ".scss": "SCSS", ".sass": "Sass", ".less": "Less", ".py": "Python", ".html": "HTML", ".md": "Markdown"}
_EXPORT_RE = re.compile(r"^\s*export\s+(default\s+)?(?:declare\s+)?(?:async\s+)?(function\*?|class|abstract\s+class|const|let|var|type|interface|enum)\s+([A-Za-z_$][\w$]*)?", re.M)
_EXPORT_LIST_RE = re.compile(r"^\s*export\s*\{([^}]*)\}", re.M)


def _alias_roots(base):
    """Folders an alias import such as @/x or ~/x can start from: tsconfig/jsconfig paths when readable, else src and the project root."""
    roots = []
    for name in ("tsconfig.json", "jsconfig.json", "tsconfig.app.json"):
        p = os.path.join(base, name)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                txt = f.read(200_000)
            txt = re.sub(r"^\s*//.*$", "", txt, flags=re.M)
            txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
            txt = re.sub(r",(\s*[}\]])", r"\1", txt)
            co = (json.loads(txt).get("compilerOptions") or {})
        except (OSError, ValueError):
            continue
        bu = str(co.get("baseUrl") or ".")
        for pat, targets in (co.get("paths") or {}).items():
            if isinstance(targets, list):
                for t in targets:
                    roots.append((pat, os.path.normpath(os.path.join(bu, str(t)))))
        roots.append(("", os.path.normpath(bu)))
    return roots


def _res_candidates(base, from_rel, spec):
    spec = spec.strip()
    out = []
    if spec.startswith("./") or spec.startswith("../") or spec in (".", ".."):
        d = os.path.dirname(from_rel.replace("/", os.sep))
        out.append(os.path.normpath(os.path.join(d, spec)))
    elif spec.startswith(("@/", "~/", "#/", "src/")) or spec.startswith("@") is False and "/" in spec and not spec.startswith(("http:", "https:")):
        matched = False
        for pat, tgt in _alias_roots(base):
            if not pat:
                continue
            star = pat.find("*")
            if star >= 0 and spec.startswith(pat[:star]) and spec.endswith(pat[star + 1:] if star + 1 < len(pat) else ""):
                mid = spec[star:len(spec) - (len(pat) - star - 1)]
                out.append(tgt.replace("*", mid))
                matched = True
            elif pat == spec:
                out.append(tgt)
                matched = True
        for pat, tgt in _alias_roots(base):
            if not pat and not spec.startswith(("@/", "~/", "#/")):
                out.append(os.path.normpath(os.path.join(tgt, spec)))
        if spec[:2] in ("@/", "~/", "#/"):
            rest = spec[2:]
            out += [os.path.join("src", rest), rest, os.path.join("app", rest)]
        elif not matched:
            out += [spec, os.path.join("src", spec)]
    return out


def _res_probe(base, rel):
    rel = rel.replace("\\", "/")
    if rel.startswith("../") or rel == "..":
        return None
    stems = [rel]
    m = re.match(r"^(.*)\.(m|c)?jsx?$", rel)
    if m:
        stems += [m.group(1) + e for e in (".ts", ".tsx")]
    for s in stems:
        tries = [s] + [s + e for e in _RES_EXTS] + [s + "/index" + e for e in _RES_EXTS]
        for t in tries:
            try:
                full, r = safe_path(base, t, secrets_ok=False)
            except WsError:
                continue
            if os.path.isfile(full):
                return full, r
    return None


def op_resolve(base, qs):
    """Where does the import path `spec`, written in file `from`, point? Used by the editor for click-to-open and hover details."""
    spec, frm = _q(qs, "spec"), _q(qs, "from")
    if not spec or len(spec) > 300:
        return {"found": False}
    hit = None
    for c in _res_candidates(base, frm, spec):
        hit = _res_probe(base, c)
        if hit:
            break
    if not hit:
        return {"found": False}
    full, rel = hit
    st = os.stat(full)
    ext = os.path.splitext(full)[1].lower()
    info = {"found": True, "path": rel, "size": st.st_size, "mtime": st.st_mtime, "lang": _RES_LANG.get(ext, ext.lstrip(".").upper() or "File")}
    if st.st_size <= 400_000 and ext in _RES_LANG:
        try:
            with open(full, "rb") as f:
                raw = f.read(400_001)
            text = raw.decode("utf-8", "replace")
            info["lines"] = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
            names, default = [], None
            for m in _EXPORT_RE.finditer(text):
                if m.group(1):
                    default = m.group(3) or "default"
                elif m.group(3):
                    names.append(m.group(2).split()[-1] + " " + m.group(3))
            for m in _EXPORT_LIST_RE.finditer(text):
                for part in m.group(1).split(","):
                    n = part.strip().split(" as ")[-1].strip()
                    if n:
                        names.append(n)
            if default is None and re.search(r"^\s*export\s+default\b", text, re.M):
                default = "default"
            info["default"] = default
            info["exports"] = names[:14]
            info["moreExports"] = max(0, len(names) - 14)
            info["head"] = "\n".join(text.splitlines()[:14])[:900]
        except OSError:
            pass
    return info


def op_files(base):
    """Every file of the project (for Quick open): tracked and untracked-not-ignored when it is a git repo, else a walk without the usual heavy folders."""
    names = []
    if is_repo(base):
        try:
            out, _ = git(base, "ls-files", "-z", "--cached", "--others", "--exclude-standard", check=False)
            names = [_txt(x) for x in out.split(b"\x00") if x]
        except WsError:
            names = []
    if not names:
        skip = {".git", "node_modules", ".next", "dist", "build", "__pycache__", ".venv", "venv", ".cache"}
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d not in skip]
            for f in fn:
                names.append(os.path.relpath(os.path.join(dp, f), base).replace(os.sep, "/"))
            if len(names) > 20000:
                break
    names = [n for n in names if not _DENY_NAMES.search(n.rsplit("/", 1)[-1])]
    return {"files": names[:20000], "truncated": len(names) > 20000}


def op_file_write(base, body):
    full, rel = safe_path(base, body.get("path"), secrets_ok=False)
    if not rel:
        raise WsError(400, "Name a file.")
    content = body.get("content")
    if not isinstance(content, str):
        raise WsError(400, "content must be text.")
    enc = body.get("encoding") if body.get("encoding") in ("utf-8", "utf-8-sig", "latin-1") else "utf-8"
    data = content.encode("latin-1", "replace") if enc == "latin-1" else content.encode("utf-8")
    if enc == "utf-8-sig":
        data = b"\xef\xbb\xbf" + data
    if len(data) > MAX_WRITE:
        raise WsError(413, "File is too big to save here (limit %d bytes)." % MAX_WRITE)
    exists = os.path.exists(full)
    if exists and not os.path.isfile(full):
        raise WsError(400, "That is a folder.")
    if exists and body.get("mtime"):
        if str(os.stat(full).st_mtime_ns) != str(body["mtime"]):
            raise WsError(409, "The file changed on disk since you opened it. Reload it, or save with overwrite.")
    if exists and body.get("create_new"):
        raise WsError(409, "\"%s\" already exists." % rel)
    if not exists and not body.get("create"):
        raise WsError(404, "No such file (pass create to make a new one).")
    parent = os.path.dirname(full)
    if not _within(parent, base):
        raise WsError(403, "That path leaves the project folder.")
    os.makedirs(parent, exist_ok=True)
    tmp = os.path.join(parent, ".wv-save-%s.tmp" % secrets.token_hex(4))
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, full)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return {"ok": True, "path": rel, "size": len(data), "mtime": str(os.stat(full).st_mtime_ns)}


def op_status(base):
    need_repo(base)
    info, entries = parse_status(base)
    stashes = []
    out, _ = git(base, "stash", "list", "--format=%gd%x1f%gs", check=False)
    for ln in _txt(out).splitlines():
        a, _, b = ln.partition("\x1f")
        stashes.append({"ref": a, "message": b})
    return {"info": info, "entries": entries, "stashes": stashes}


def is_secret(path):
    return bool(_DENY_NAMES.search(str(path).strip().strip('"').rsplit("/", 1)[-1]))


def without_secrets(diff):
    """a diff without the files that hold secrets: they are not opened here, so their changes are not shown either"""
    keep = []
    for part in re.split(r"(?m)^(?=diff --(?:git|cc|combined) )", diff):
        names = []
        for ln in part.split("\n@@", 1)[0].splitlines():
            m = re.match(r"(?:diff --(?:git|cc|combined)|---|\+\+\+|rename (?:from|to)|copy (?:from|to)) (.+)$", ln)
            if m:
                names += [m.group(1).split("\t")[0]] + (re.split(r"\s+(?=\"?[a-z]/)", m.group(1)) if ln.startswith("diff ") else [])
        if not (part.startswith("diff ") and any(is_secret(n) for n in names)):
            keep.append(part)
    return "".join(keep)


def op_diff(base, qs):
    need_repo(base)
    sha = _q(qs, "sha")
    _, rel = safe_path(base, _q(qs, "path"), secrets_ok=False) if _q(qs, "path") else (None, "")
    if sha:
        args = ["show", "--no-color", "--format=", "-U3", _ref(sha)]
    else:
        args = ["diff", "--no-color", "-U3"] + (["--cached"] if _q(qs, "staged") == "1" else [])
        if _q(qs, "vs") == "head":
            args = ["diff", "--no-color", "-U0", "HEAD"]
        base_ref = _q(qs, "base")
        if base_ref:
            args = ["diff", "--no-color", "-U3", _ref(base_ref) + "...HEAD"]
    out, _ = git(base, *args, *(["--", rel] if rel else []), limit=MAX_DIFF)
    return {"diff": without_secrets(_txt(out)), "truncated": len(out) >= MAX_DIFF}


def op_blob(base, qs):
    need_repo(base)
    ref = _ref(_q(qs, "ref", "HEAD"), allow_index=True)
    _, rel = safe_path(base, _q(qs, "path"), secrets_ok=False)
    spec = (":" if ref == ":" else ref + ":") + rel
    out, rc = git(base, "show", spec, limit=MAX_READ + 1, check=False)
    if rc != 0:
        return {"exists": False, "content": ""}
    if len(out) > MAX_READ or b"\x00" in out[:8000]:
        return {"exists": True, "binary": True, "content": ""}
    return {"exists": True, "content": out.decode("utf-8", "replace")}


def op_blame(base, qs):
    need_repo(base)
    _, rel = safe_path(base, _q(qs, "path"), secrets_ok=False)
    out, rc = git(base, "blame", "--porcelain", "--", rel, limit=8_000_000, check=False)
    if rc != 0:
        return {"tracked": False, "commits": {}, "lines": []}
    commits, lines = parse_blame(_txt(out))
    return {"tracked": True, "commits": commits, "lines": lines}


def op_log(base, qs):
    need_repo(base)
    n = max(1, min(int(_q(qs, "n", "300") or 300), MAX_LOG))
    path, line = _q(qs, "path"), _q(qs, "line")
    args = ["log", LOG_FMT, "--date-order", "-n", str(n)]
    if line:
        m = re.fullmatch(r"(\d{1,7}),(\d{1,7})", line)
        _, rel = safe_path(base, path, secrets_ok=False)
        if not m or not rel:
            raise WsError(400, "Bad line range.")
        out, _ = git(base, *args, "-s", "-L", "%s,%s:%s" % (m.group(1), m.group(2), rel), limit=3_000_000, check=False)
    elif path:
        _, rel = safe_path(base, path, secrets_ok=False)
        out, _ = git(base, *args, "--follow", "--", rel, limit=3_000_000)
    else:
        out, _ = git(base, *args, "--all", limit=3_000_000)
    return {"commits": parse_log(_txt(out))}


def op_show(base, qs):
    need_repo(base)
    sha = _ref(_q(qs, "sha"))
    out, _ = git(base, "log", "-1", "--format=%H%x1f%an%x1f%ae%x1f%at%x1f%B", sha)
    f = _txt(out).split("\x1f", 4)
    files, _ = git(base, "diff-tree", "--no-commit-id", "--name-status", "-r", "--root", "-m", "--first-parent", sha)
    fl = []
    for ln in _txt(files).splitlines():
        p = ln.split("\t")
        if len(p) >= 2:
            fl.append({"status": p[0][:1], "path": p[-1]})
    return {"sha": f[0].strip(), "author": f[1] if len(f) > 1 else "", "email": f[2] if len(f) > 2 else "", "time": int(f[3] or 0) if len(f) > 3 else 0,
            "message": f[4].strip() if len(f) > 4 else "", "files": fl}


def op_search(base, qs):
    q = _q(qs, "q")
    if not q or len(q) > 200:
        raise WsError(400, "Type something to search for (up to 200 characters).")
    need_repo(base)
    scope = "/".join(clean_rel(_q(qs, "scope"))) if _q(qs, "scope") else ""
    if scope:
        safe_path(base, scope)
    args = ["grep", "-n", "-I", "--no-color", "--untracked", "-m", "20", "-F"] + ([] if _q(qs, "case") == "1" else ["-i"]) + ["-e", q, "--"] + ([scope] if scope else [])
    out, rc = git(base, *args, limit=2_000_000, check=False)
    res = []
    for ln in _txt(out).splitlines():
        m = re.match(r"^(.*?):(\d+):(.*)$", ln)
        if m and not is_secret(m.group(1)):
            res.append({"path": m.group(1), "line": int(m.group(2)), "text": m.group(3)[:300]})
        if len(res) >= MAX_SEARCH:
            break
    return {"results": res, "truncated": len(res) >= MAX_SEARCH}


def _paths(body):
    paths = body.get("paths")
    if not isinstance(paths, list) or not paths or len(paths) > 2000:
        raise WsError(400, "Pick one or more files.")
    return [safe_path_rel_only(p) for p in paths]


def safe_path_rel_only(p):
    return "/".join(clean_rel(p))


def op_stage(base, body):
    need_repo(base)
    op = body.get("op")
    if body.get("all") is True and op in ("stage", "unstage"):
        git(base, *(["add", "-A"] if op == "stage" else ["reset", "-q"]), read_only=False)
        return {"ok": True}
    paths = _paths(body)
    for p in paths:
        safe_path(base, p, secrets_ok=True)  # confinement (a symlink path is staged as the link itself; git handles that)
    if op == "stage":
        git(base, "add", "--", *paths, read_only=False)
    elif op == "unstage":
        git(base, "restore", "--staged", "--", *paths, read_only=False)
    elif op == "revert":
        if body.get("confirm") is not True:
            raise WsError(400, "Reverting discards your changes: confirm it.")
        git(base, "restore", "--", *paths, read_only=False)
    else:
        raise WsError(400, "op must be stage, unstage or revert.")
    return {"ok": True}


def op_hunk(base, body):
    need_repo(base)
    op, patch = body.get("op"), body.get("patch")
    rel = safe_path_rel_only(body.get("path"))
    if not isinstance(patch, str) or not patch or len(patch) > 1_000_000:
        raise WsError(400, "Bad patch.")
    for ln in patch.split("\n"):
        if ln.startswith(("--- ", "+++ ", "diff --git ")):
            names = re.findall(r"(?:^| )(?:a|b)/(\S.*?)(?= b/|$)", ln) if ln.startswith("diff --git") else [re.sub(r"^[ab]/", "", ln[4:].split("\t")[0])]
            for n in names:
                if n != "/dev/null" and n != rel:
                    raise WsError(400, "The patch touches another file.")
        elif ln.startswith(("rename ", "copy ")) or re.match(r"^(old|new) mode ", ln):
            raise WsError(400, "That kind of patch is not accepted.")
    if op == "stage":
        args = ["apply", "--cached", "--recount", "-"]
    elif op == "unstage":
        args = ["apply", "--cached", "--recount", "-R", "-"]
    elif op == "revert":
        if body.get("confirm") is not True:
            raise WsError(400, "Reverting discards your changes: confirm it.")
        args = ["apply", "--recount", "-R", "-"]
    else:
        raise WsError(400, "op must be stage, unstage or revert.")
    git(base, *args, inp=patch.encode("utf-8"), read_only=False)
    return {"ok": True}


def op_commit(base, body):
    need_repo(base)
    msg = str(body.get("message") or "").strip()
    if not msg or len(msg) > 20000:
        raise WsError(400, "Write a commit message.")
    staged, _ = git(base, "diff", "--cached", "--name-only", "-z")
    if not staged and not body.get("amend"):
        raise WsError(400, "Nothing is staged.")
    args = ["commit", "-F", "-"] + (["--amend"] if body.get("amend") is True else [])
    out, _ = git(base, *args, inp=msg.encode("utf-8"), timeout=120, read_only=False)
    head, _ = git(base, "rev-parse", "--short", "HEAD")
    return {"ok": True, "head": _txt(head).strip(), "output": _txt(out)[:2000]}


def op_stash(base, body):
    need_repo(base)
    op = body.get("op")
    idx = body.get("index", 0)
    if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < 1000:
        raise WsError(400, "Bad stash number.")
    ref = "stash@{%d}" % idx
    if op == "push":
        msg = str(body.get("message") or "").strip()[:200]
        git(base, "stash", "push", *(["-m", msg] if msg else []), *(["-u"] if body.get("untracked") else []), read_only=False)
    elif op in ("pop", "apply", "drop"):
        git(base, "stash", op, ref, read_only=False)
    else:
        raise WsError(400, "op must be push, pop, apply or drop.")
    return {"ok": True}


# ---------------------------------------------------------------- rename, delete, discard, branches

MAX_DELETE_SCAN = 20000
_BRANCH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/-]{0,200}$")


def _is_link(path):
    """True for a symlink, a junction or any other reparse point (never followed by the calls below)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    import stat as _stat
    return _stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _lex(base, rel):
    """Absolute path of rel inside base WITHOUT following the last component (so a link can be seen as a link), after checking
    that no folder on the way is a link that leaves the project. Returns (full, rel, parts). The root itself and .git are refused."""
    parts = clean_rel(rel)
    if not parts:
        raise WsError(400, "Pick a file or folder inside the project, not the project folder itself.")
    b = os.path.realpath(base)
    full = os.path.join(b, *parts)
    parent = os.path.dirname(full)
    if os.path.normcase(os.path.realpath(parent)) != os.path.normcase(os.path.normpath(parent)) or not _within(parent, b):
        raise WsError(403, "That path goes through a link and is not changed from here.")
    return full, "/".join(parts), parts


def _scan(full, cap=MAX_DELETE_SCAN):
    """Count what is inside a folder (not following links). Refuses links and nested git repositories."""
    files = dirs = 0
    stack = [full]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if _is_link(e.path):
                        raise WsError(403, "\"%s\" contains a link (symlink or junction). Remove the link yourself first; it is not followed here." % e.name)
                    if e.is_dir(follow_symlinks=False):
                        if e.name.lower() == ".git":
                            raise WsError(403, "This folder contains a git repository. Delete it with your own tools.")
                        dirs += 1
                        stack.append(e.path)
                    else:
                        files += 1
                    if files + dirs > cap:
                        raise WsError(413, "More than %d items inside: too many to delete from here. Use your own tools." % cap)
        except OSError:
            raise WsError(403, "Cannot read inside this folder.")
    return files, dirs


def op_delinfo(base, path):
    full, rel, _ = _lex(base, path)
    if _is_link(full):
        raise WsError(403, "Links are not changed from here.")
    if not os.path.lexists(full):
        raise WsError(404, "No such file or folder.")
    if os.path.isdir(full):
        files, dirs = _scan(full)
        return {"path": rel, "dir": True, "files": files, "dirs": dirs}
    return {"path": rel, "dir": False, "files": 1, "dirs": 0}


def _rm_readonly(func, p, exc):
    try:
        os.chmod(p, 0o700)
        func(p)
    except OSError:
        raise exc[1] if isinstance(exc, tuple) else exc


def _delete_path(full):
    """Delete a file or a whole folder (after _scan has vetted it). Returns how many files went."""
    if os.path.isdir(full) and not _is_link(full):
        files, _ = _scan(full)
        shutil.rmtree(full, onerror=_rm_readonly)
        return files
    try:
        os.remove(full)
    except PermissionError:
        os.chmod(full, 0o700)
        os.remove(full)
    return 1


def op_delete(base, body):
    full, rel, parts = _lex(base, body.get("path"))
    if body.get("confirm") is not True:
        raise WsError(400, "Deleting is permanent: confirm it.")
    if _is_link(full):
        raise WsError(403, "Links are not changed from here.")
    if not os.path.lexists(full):
        raise WsError(404, "No such file or folder.")
    if os.path.isdir(full):
        files, dirs = _scan(full)
        if (files or dirs) and body.get("confirmFiles") is not True:
            raise WsError(409, "This folder holds %d file(s): confirm that all of it is deleted." % files)
    n = _delete_path(full)
    return {"ok": True, "path": rel, "files": n}


def op_rename(base, body):
    src, rel, parts = _lex(base, body.get("path"))
    to = str(body.get("to") or "").replace("\\", "/").strip()
    if not to:
        raise WsError(400, "Type the new name.")
    to_parts = clean_rel(to if "/" in to else "/".join(parts[:-1] + [to]))
    if not to_parts:
        raise WsError(400, "Type the new name.")
    dst, to_rel, _ = _lex(base, "/".join(to_parts))
    if _is_link(src):
        raise WsError(403, "Links are not changed from here.")
    if not os.path.lexists(src):
        raise WsError(404, "No such file or folder.")
    if os.path.normcase(src) == os.path.normcase(dst) and src == dst:
        raise WsError(400, "That is the same name.")
    if os.path.isdir(src):
        if os.path.normcase(dst).startswith(os.path.normcase(src) + os.sep):
            raise WsError(400, "A folder cannot be moved into itself.")
    parent = os.path.dirname(dst)
    if not os.path.isdir(parent):
        raise WsError(404, "The destination folder does not exist.")
    same_file = False
    if os.path.lexists(dst):
        try:
            same_file = os.path.samefile(src, dst) and os.path.normcase(src) == os.path.normcase(dst)   # case-only rename
        except OSError:
            same_file = False
        if not same_file:
            raise WsError(409, "\"%s\" already exists." % to_rel)
    try:
        os.rename(src, dst)
    except OSError as e:
        raise WsError(409, "Could not rename: %s" % (e.strerror or "the file is in use"))
    return {"ok": True, "path": to_rel, "from": rel}


def op_discard(base, body):
    """Throw away working-tree changes. The server decides what each path is from git's own status (a client cannot name a
    tracked file as untracked): tracked files go back to the index/HEAD version, untracked ones are deleted for good (only
    when the client says it has confirmed that), staged changes are left alone, conflicts are refused."""
    need_repo(base)
    if body.get("confirm") is not True:
        raise WsError(400, "Discarding throws your changes away: confirm it.")
    _, entries = parse_status(base)
    pool = [e for e in entries if e["y"] != "." or e["x"] == "?" or e.get("conflict")]
    if body.get("all") is True:
        want = [e for e in pool if not e.get("conflict")]
    else:
        names = set(_paths(body))
        want = [e for e in pool if e["path"] in names]
        missing = names - {e["path"] for e in want}
        if missing:
            raise WsError(404, "Nothing to discard in: %s" % ", ".join(sorted(missing))[:200])
        if any(e.get("conflict") for e in want):
            raise WsError(409, "Resolve the merge conflict first; it cannot be discarded here.")
    tracked = [e["path"] for e in want if e["x"] != "?"]
    untracked = [e["path"] for e in want if e["x"] == "?"]
    if untracked and body.get("deleteUntracked") is not True:
        raise WsError(409, "%d untracked file(s) would be deleted for good: confirm that." % len(untracked))
    for p in tracked + untracked:
        safe_path(base, p, secrets_ok=True)
    if tracked:
        git(base, "--literal-pathspecs", "restore", "--", *tracked, read_only=False)
    gone = 0
    for p in untracked:
        full, _, _ = _lex(base, p)
        if os.path.lexists(full) and not _is_link(full):
            gone += _delete_path(full)
    return {"ok": True, "restored": len(tracked), "deleted": gone}


def _main_only(project, wt):
    row = next((f for f in fleets() if f["name"] == str(project or "")), None)
    if not row:
        raise WsError(404, "Unknown project.")
    if wt or row.get("extra"):
        raise WsError(403, "Branches are changed only in a project's main folder.")


def _branch_name(v):
    v = str(v or "").strip()
    if not _BRANCH_RE.match(v) or ".." in v or "@{" in v or v.endswith(("/", ".", ".lock")) or "//" in v or "/." in v or v.startswith("-"):
        raise WsError(400, "That is not a valid branch name.")
    return v


def op_branches(project, wt, base, qs=None):
    _main_only(project, wt)
    need_repo(base)
    fmt = "%(refname)%1f%(refname:short)%1f%(objectname:short)%1f%(upstream:short)%1f%(upstream:track,nobracket)%1f%(committerdate:relative)%1f%(HEAD)%1f%(worktreepath)"
    out, rc = git(base, "for-each-ref", "--format=" + fmt, "refs/heads", "refs/remotes", check=False)
    if rc != 0:
        out, _ = git(base, "for-each-ref", "--format=" + fmt.replace("%1f%(worktreepath)", ""), "refs/heads", "refs/remotes")
    local, remote = [], []
    for ln in _txt(out).splitlines():
        f = ln.split("\x1f")
        if len(f) < 7:
            continue
        ref, short, sha, up, track, when, head = f[:7]
        wtp = f[7] if len(f) > 7 else ""
        if ref.startswith("refs/heads/"):
            m1, m2 = re.search(r"ahead (\d+)", track), re.search(r"behind (\d+)", track)
            local.append({"name": short, "sha": sha, "upstream": up, "ahead": int(m1.group(1)) if m1 else 0, "behind": int(m2.group(1)) if m2 else 0,
                          "gone": "gone" in track, "when": when, "current": head == "*", "elsewhere": bool(wtp) and head != "*"})
        elif ref.startswith("refs/remotes/") and not ref.endswith("/HEAD"):
            remote.append({"name": short, "sha": sha, "when": when})
    local_names = {b["name"] for b in local}
    remote = [r for r in remote if r["name"].split("/", 1)[-1] not in local_names]
    cur, _ = git(base, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    dirty, _ = git(base, "status", "--porcelain", "-uno", limit=50)
    return {"current": _txt(cur).strip(), "detached": not _txt(cur).strip(), "dirty": bool(dirty.strip()), "local": local[:500], "remote": remote[:500]}


def op_switch(project, wt, base, body):
    """git switch with an argv list: an existing local branch, a remote branch (new local tracking branch) or a new branch.
    Never forces, never merges, never discards: git's own refusal (local changes would be overwritten) goes back to the page."""
    _main_only(project, wt)
    need_repo(base)
    name = _branch_name(body.get("name"))
    if body.get("create") is True:
        start = body.get("from")
        args = ["switch", "-c", name] + ([_ref(start)] if start else [])
        ok, _ = git(base, "check-ref-format", "--branch", name, check=False)
        if not ok.strip():
            raise WsError(400, "That is not a valid branch name.")
        if git(base, "show-ref", "--verify", "--quiet", "refs/heads/" + name, check=False)[1] == 0:
            raise WsError(409, "A branch called \"%s\" already exists." % name)
    elif body.get("remote") is True:
        if git(base, "show-ref", "--verify", "--quiet", "refs/remotes/" + name, check=False)[1] != 0:
            raise WsError(404, "No such remote branch.")
        args = ["switch", "--track", "refs/remotes/" + name]
    else:
        if git(base, "show-ref", "--verify", "--quiet", "refs/heads/" + name, check=False)[1] != 0:
            raise WsError(404, "No such local branch.")
        args = ["switch", name]
    git(base, *args, timeout=60, read_only=False)   # a refusal (local changes would be overwritten...) raises with git's own message
    cur, _ = git(base, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    return {"ok": True, "current": _txt(cur).strip()}


# ---------------------------------------------------------------- HTTP glue

def _send_asset(handler, rel):
    parts = [p for p in urllib.parse.unquote(rel).replace("\\", "/").split("/") if p]
    if not parts or any(p in (".", "..") or ":" in p for p in parts):
        handler.send_error(404, "Not found")
        return
    f = os.path.realpath(os.path.join(ASSET_DIR, *parts))
    if not _within(f, ASSET_DIR) or not os.path.isfile(f) or Path(f).suffix.lower() not in _TYPES:
        handler.send_error(404, "Not found")
        return
    body = Path(f).read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", _TYPES[Path(f).suffix.lower()])
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Cache-Control", "no-cache" if "/monaco/" not in "/" + "/".join(parts) and "/xterm/" not in "/" + "/".join(parts) else "public, max-age=86400")
    if parts[-1].endswith(".html"):
        handler.send_header("Content-Security-Policy", _APP_CSP)
        handler.send_header("X-Frame-Options", "SAMEORIGIN")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler):
    if (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
        raise WsError(415, "Content-Type must be application/json.")
    try:
        n = int(handler.headers.get("Content-Length", 0))
    except ValueError:
        n = -1
    if n < 0 or n > MAX_BODY:
        raise WsError(413, "Request too big.")
    try:
        body = json.loads(handler.rfile.read(n).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise WsError(400, "Invalid JSON.")
    if not isinstance(body, dict):
        raise WsError(400, "Invalid JSON.")
    return body


def route(handler, parsed, method):
    """Entry point from dashboard-server.py. Sends the whole response."""
    sub = parsed.path[len("/api/ws/"):].strip("/")
    try:
        if method == "GET":
            if sub.startswith("app/") or sub == "app":
                _send_asset(handler, sub[4:] or "index.html")
                return
            qs = urllib.parse.parse_qs(parsed.query)
            if sub in ("pty/read", "pty/stream", "pty/list", "browse", "roots") and handler._is_viewer():
                raise WsError(403, "The read-only link does not show terminals or the folders of this computer.")
            if sub in ("pty/read", "pty/stream", "pty/list"):
                if not handler._check_auth(require_token=True, header_only=True):
                    return
                if sub == "pty/stream":
                    pty_stream(handler, _q(qs, "id"), int(_q(qs, "since", "0") or 0))
                elif sub == "pty/list":
                    handler._send_json(200, pty_list(_q(qs, "project"), _q(qs, "wt")))
                else:
                    handler._send_json(200, pty_read(_q(qs, "id"), int(_q(qs, "since", "0") or 0), float(_q(qs, "wait", "0") or 0)))
                return
            if sub == "projects":
                handler._send_json(200, op_projects())
                return
            if sub == "settings":
                handler._send_json(200, get_settings())
                return
            if sub == "roots":
                if not handler._check_auth(require_token=True, header_only=True):
                    return
                handler._send_json(200, {"extraRoots": extra_roots()})
                return
            if sub == "browse":
                if not handler._check_auth(require_token=True, header_only=True):
                    return
                handler._send_json(200, op_browse(_q(qs, "path")))
                return
            if sub == "wtinfo":
                handler._send_json(200, op_wtinfo(_q(qs, "project")))
                return
            base = base_for(_q(qs, "project"), _q(qs, "wt"))
            ops = {"tree": lambda: op_tree(base, _q(qs, "path")), "file": lambda: op_file_read(base, _q(qs, "path")), "status": lambda: op_status(base),
                   "diff": lambda: op_diff(base, qs), "blob": lambda: op_blob(base, qs), "blame": lambda: op_blame(base, qs), "log": lambda: op_log(base, qs),
                   "show": lambda: op_show(base, qs), "search": lambda: op_search(base, qs), "resolve": lambda: op_resolve(base, qs), "files": lambda: op_files(base),
                   "delinfo": lambda: op_delinfo(base, _q(qs, "path")), "branches": lambda: op_branches(_q(qs, "project"), _q(qs, "wt"), base, qs)}
            if sub not in ops:
                raise WsError(404, "Unknown workspace call.")
            handler._send_json(200, ops[sub]())
            return
        # ---- POST: token in a header (even on loopback), same origin, JSON, never the read-only link
        if not handler._post_origin_allowed():
            raise WsError(403, "Cross-origin request rejected.")
        if not handler._check_auth(require_token=True, header_only=True):
            return
        body = _read_json(handler)
        audit = {"action": "ws_" + sub.replace("/", "_"), "project": str(body.get("project") or "")[:80], "path": str(body.get("path") or "")[:200]}
        if sub == "settings":
            res = set_settings(body)
        elif sub == "roots/add":
            res = roots_add(body)
        elif sub == "roots/remove":
            res = roots_remove(body)
        elif sub == "pty/write":
            res = pty_write(body.get("id"), body.get("data"))
        elif sub == "pty/resize":
            res = pty_resize(body.get("id"), body.get("cols"), body.get("rows"))
        elif sub == "pty/keepalive":
            res = pty_keepalive(body.get("ids"))
        elif sub == "pty/detach":
            res = pty_detach(body.get("ids"))
        elif sub == "pty/killall":
            if getattr(handler, "_is_local", None) and not handler._is_local():
                raise WsError(403, "killall is for this computer only.")
            res = pty_killall()
        elif sub == "pty/close":
            res = pty_close(body.get("id"))
        else:
            base = base_for(body.get("project"), body.get("wt"))
            if sub == "file":
                res = op_file_write(base, body)
            elif sub == "stage":
                res = op_stage(base, body)
            elif sub == "hunk":
                res = op_hunk(base, body)
            elif sub == "commit":
                res = op_commit(base, body)
            elif sub == "stash":
                res = op_stash(base, body)
            elif sub == "rename":
                res = op_rename(base, body)
            elif sub == "delete":
                res = op_delete(base, body)
            elif sub == "discard":
                res = op_discard(base, body)
            elif sub == "switch":
                res = op_switch(body.get("project"), body.get("wt"), base, body)
            elif sub == "editor":
                res = open_editor(base)
            elif sub == "pty/open":
                res = pty_open(base, body.get("sub"), body.get("project"), body.get("wt"), body.get("cols", 120), body.get("rows", 30), body.get("title"))
            else:
                raise WsError(404, "Unknown workspace call.")
        try:
            handler._audit_action(audit, "ok")
        except Exception:
            pass
        handler._send_json(200, res)
    except WsError as e:
        handler._send_json(e.status, {"error": e.message})
    except (BrokenPipeError, ConnectionResetError):
        pass
    except Exception as e:  # never take the dashboard down
        handler._send_json(500, {"error": "Workspace call failed: %s" % type(e).__name__})
