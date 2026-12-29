#!/usr/bin/env python3
# wv-neutral-hub
"""dashboard-server.py: Fleet Control Dashboard server (:3080) for the
Claude Code / OpenCode / Codex worker-fleet Workflow v3.

Zero-dependency standard library Python 3 HTTP + JSON API server.
Provides real-time worktree status, ticket board inspection, visual evidence gallery,
multi-harness token telemetry (Claude Code, OpenCode, and Codex CLI), and PIN-protected remote actions.
"""

import argparse
from datetime import datetime, timezone
import glob
import hashlib
import hmac
import html
import http.server
import ipaddress
import concurrent.futures
import json
import os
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
import queue
import re
import secrets
import select
import socket
import socketserver
import sqlite3
import subprocess

if os.name == "nt":  # wv-fleet: never open a console window for child processes
    _wv_popen_init = subprocess.Popen.__init__
    _wv_bash_cache = []

    def _wv_git_bash():
        if not _wv_bash_cache:
            import shutil as _sh
            cands = [os.environ.get("WV_BASH", "")]
            git = _sh.which("git")
            if git:
                root = os.path.dirname(os.path.dirname(git))
                cands += [os.path.join(root, "bin", "bash.exe"), os.path.join(root, "usr", "bin", "bash.exe")]
            cands += ["C:/Program Files/Git/bin/bash.exe"]
            _wv_bash_cache.append(next((c for c in cands if c and os.path.isfile(c)), ""))
        return _wv_bash_cache[0]

    def _wv_popen_hidden(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | 0x08000000  # CREATE_NO_WINDOW
        cmd = args[0] if args else kwargs.get("args")
        if isinstance(cmd, list) and cmd and cmd[0] == "bash" and _wv_git_bash():
            cmd = [_wv_git_bash()] + cmd[1:]
            args = (cmd,) + tuple(args[1:]) if args else args
            if not args:
                kwargs["args"] = cmd
        _wv_popen_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = _wv_popen_hidden

import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse

# telemetry.py sits next to this script (ticket 014).
sys.path.insert(0, str(Path(__file__).resolve().parent))
import telemetry as telemetry_mod  # noqa: E402
import wv_workspace as wsm  # noqa: E402  # wv-workspace: files, git, terminal API of the Workspace page
import landing
from worker_activity import hook_age_seconds, read_hook, stall_window


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def find_repo_root(start_dir: Path) -> Path:
    current = start_dir.resolve()
    for _ in range(5):
        if (current / ".claude").is_dir() or (current / "specs").is_dir() or (current / "README.md").is_file():
            return current
        if current.parent == current:
            break
        current = current.parent
    return start_dir.resolve()


_WV_BASE_ROOT = find_repo_root(Path(__file__).parent)
_WV_CTX = threading.local()


class _CtxPath(os.PathLike):
    """A path under the project folder of the CURRENT request (the hub's own folder outside a project request)."""

    def __init__(self, *parts):
        self._parts = parts

    def _p(self):
        base = getattr(_WV_CTX, "root", None) or _WV_BASE_ROOT
        return Path(base).joinpath(*self._parts)

    def __fspath__(self):
        return str(self._p())

    def __str__(self):
        return str(self._p())

    def __repr__(self):
        return "CtxPath(" + str(self._p()) + ")"

    def __truediv__(self, other):
        return self._p() / other

    def __eq__(self, other):
        return self._p() == (other._p() if isinstance(other, _CtxPath) else other)

    def __hash__(self):
        return hash(self._p())

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(self._p(), name)


REPO_ROOT = _CtxPath()

# Ticket 089: names this project used before the rename. Neither is ever honoured.
# The cookie is never accepted as a credential: it is only EXPIRED (FR-7), so an
# old token does not stay in browsers. The config path is only tested for
# existence, to refuse a start on defaults (FR-17).
LEGACY_SESSION_COOKIE = "sa_session"
LEGACY_CONFIG_REL = "specs/super-agent.config.json"

# --- Auth hardening (ticket 001) -------------------------------------------------
# Deny-by-default: authentication is decided by the CLIENT SOCKET ADDRESS; the
# Host header can only make a request stricter (ticket 064), never more trusted.
# Loopback may read without a token; every other client — and every POST
# /api/action — requires the token.
AUTH_FAILURE_THRESHOLD = 5       # failed credential attempts before lockout
AUTH_LOCKOUT_SECONDS = 600       # lockout duration (10 minutes, in-memory)

# Ticket 052: a request is LOCAL only when it comes from a loopback socket AND
# carries none of these proxy headers. cloudflared and ngrok reach the server
# from loopback but always add forwarding headers; a header can only make a
# request stricter (remote), never more trusted.
PROXY_HEADER_NAMES = (
    "Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto",
    "X-Real-IP", "CF-Connecting-IP", "CF-Ray", "CDN-Loop", "True-Client-IP", "Via",
)

# Sign-in page (ticket 052): the message shown for each state, and its CSP.
SIGNIN_MESSAGES = {
    "signed-out": "",
    "invalid": "That token was not accepted. Check it and try again.",
    "locked": "Too many failed attempts. Sign-in is locked for up to 10 minutes; try again later.",
}
SIGNIN_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)

# Ticket 056: the failure table is capped. Once it holds AUTH_FAILURE_MAX_KEYS
# entries, keys it has not seen share one overflow entry per kind (never a
# local key). An entry expires AUTH_LOCKOUT_SECONDS after its last failure.
AUTH_FAILURE_MAX_KEYS = 1024
AUTH_OVERFLOW_LAN_KEY = "overflow:lan"
AUTH_OVERFLOW_PROXIED_KEY = "proxied:overflow"

# Ticket 058: shared entries. These table keys are shared by many visitors (the
# two overflow entries, and the one key every tunnel visitor shares when the
# provider is local or unknown). While one is locked, the correct token of at
# least AUTH_BYPASS_MIN_TOKEN_LENGTH characters still gets in; wrong credentials
# are refused with 429, not counted.
AUTH_SHARED_KEYS = (AUTH_OVERFLOW_LAN_KEY, AUTH_OVERFLOW_PROXIED_KEY, "proxied:unknown")
AUTH_BYPASS_MIN_TOKEN_LENGTH = 32

# Ticket 058: the [auth] log lines hash the address with a per-process random
# salt, so the same address hashes differently after a restart and a logged
# hash cannot be reversed by enumerating addresses. The path is capped.
AUTH_LOG_SALT = secrets.token_bytes(16)
AUTH_LOG_PATH_MAX = 200

# POST /api/action (ticket 056): the token must arrive in a header.
ACTION_HEADER_TOKEN_ERROR = (
    "Unauthorized. Actions need the token in an Authorization: Bearer or "
    "X-Auth-Token header."
)

# Evidence is served inert (ticket 056): allow-listed raster images as images,
# everything else as plain text, always nosniff + sandbox CSP + no-store.
EVIDENCE_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
EVIDENCE_TEXT_TYPE = "text/plain; charset=utf-8"
EVIDENCE_CSP = "default-src 'none'; sandbox"

# Workov: interactive ticket mockups (scripts run in an opaque-origin sandbox, no network) and
# permission requests from the OpenCode approvals plugin (job/permissions/<id>.json).
MOCKUP_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
              "font-src data:; frame-ancestors 'self'; sandbox allow-scripts")
PERMISSION_ID_RE = re.compile(r"^[a-z0-9-]{8,64}$")


def _wv_under(directory, root):
    d, base = wv_norm_root(directory or ""), wv_norm_root(root)
    return bool(base) and (d == base or d.startswith(base + "/"))


def wv_in_neutral(d):
    """a session in the router's neutral folder (~/Workov/router): where the one router's subagents run"""
    return _wv_under(d, _wv_loc("router"))


def wv_opencode_db():
    """OpenCode's session database (override with OPENCODE_DB)."""
    p = os.environ.get("OPENCODE_DB") or str(Path.home() / ".local" / "share" / "opencode" / "opencode.db")
    return p if os.path.isfile(p) else None


def _wv_clip(text, n):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def wv_opencode_logs(ticket, tail_n):
    """The ticket's OpenCode sessions as log files: [{"name", "lines"}], the combined timeline first."""
    db = wv_opencode_db()
    if not db:
        return []
    ids = set()
    try:
        state = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
        for d in state.get("dispatched", []) or []:
            if str(d.get("ticket", "")).split("-", 1)[0] == ticket and d.get("agentId"):
                ids.add(str(d["agentId"]))
    except Exception:
        pass
    try:
        con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True, timeout=2)
    except Exception:
        return []
    try:
        root = str(REPO_ROOT).replace("\\", "/").rstrip("/")
        pat = re.compile(r"\bticket\s+0*" + str(int(ticket)) + r"\b", re.I)
        for sid, title, agent, directory in con.execute("SELECT id, title, agent, directory FROM session_v2 WHERE parent_id IS NOT NULL OR agent != 'router'"):
            d = (directory or "").replace("\\", "/")
            if agent != "router" and title and pat.search(title) and (_wv_under(d, root) or wv_in_neutral(d)):
                ids.add(sid)
        frontier = list(ids)
        while frontier:
            q = ",".join("?" * len(frontier))
            kids = [r[0] for r in con.execute(f"SELECT id FROM session_v2 WHERE parent_id IN ({q})", frontier)]
            frontier = [k for k in kids if k not in ids]
            ids.update(frontier)
        if not ids:
            return []
        # Only sessions started after the ticket folder was created: an older, removed ticket may have used the number.
        born = 0
        for rd in glob.glob(str(REPO_ROOT / "specs" / "tickets" / f"{ticket}-*" / "rd.md")):
            st = os.stat(rd)
            born = max(born, getattr(st, "st_birthtime", st.st_ctime if os.name == "nt" else 0))
        if born:
            q = ",".join("?" * len(ids))
            ids = {r[0] for r in con.execute(f"SELECT id FROM session_v2 WHERE id IN ({q}) AND time_created >= ?", list(ids) + [int((born - 60) * 1000)])}
            if not ids:
                return []
        q = ",".join("?" * len(ids))
        sessions = {r[0]: r for r in con.execute(f"SELECT id, title, agent, time_created FROM session_v2 WHERE id IN ({q})", list(ids))}
        per, allrows = {}, []
        for sid, typ, data in con.execute(f"SELECT session_id, type, data FROM session_message WHERE session_id IN ({q}) ORDER BY time_created, seq", list(ids)):
            try:
                m = json.loads(data)
            except Exception:
                continue
            ts = (m.get("time") or {}).get("created") or 0
            hhmm = datetime.fromtimestamp(ts / 1000).strftime("%H:%M:%S") if ts else "--:--:--"
            agent = m.get("agent") or (sessions.get(sid) or (0, 0, ""))[2] or "agent"
            out = []
            if typ == "user":
                out.append(f"▶ task: {_wv_clip(m.get('text', ''), 300)}")
            elif typ == "synthetic":
                out += ["  ⎿ " + _wv_clip(ln, 200) for ln in str(m.get("text", "")).splitlines()[:3] if ln.strip()]
            else:
                for it in m.get("content", []) or []:
                    k = it.get("type")
                    if k == "reasoning" and it.get("text", "").strip():
                        out.append("  · " + _wv_clip(it["text"], 300))
                    elif k == "text" and it.get("text", "").strip():
                        out += [ln for ln in it["text"].splitlines() if ln.strip()]
                    elif k == "tool":
                        st = it.get("state") or {}
                        out.append(f"→ {it.get('name', 'tool')} {_wv_clip(json.dumps(st.get('input', {}), ensure_ascii=False), 200)} [{st.get('status', '?')}]")
                        res = st.get("content") or []
                        txt = "\n".join(c.get("text", "") for c in res if isinstance(c, dict)) if isinstance(res, list) else str(res)
                        out += ["  ⎿ " + _wv_clip(ln, 200) for ln in txt.splitlines()[:3] if ln.strip()]
            lines = [f"[{hhmm}] {ln}" for ln in out]
            per.setdefault(sid, []).extend(lines)
            allrows += [f"[{hhmm}] {agent}: {ln[11:]}" for ln in lines]
        files = [{"name": f"all agents ({len(per)} session{'s' if len(per) != 1 else ''}, live)", "lines": allrows[-tail_n:]}] if per else []
        for sid in sorted(per, key=lambda x: (sessions.get(x) or (0, 0, 0, 0))[3] or 0):
            _, title, agent, _t = sessions.get(sid) or (sid, sid, "agent", 0)
            files.append({"name": f"{agent or 'agent'} · {_wv_clip(title or sid, 60)}", "lines": per[sid][-tail_n:]})
        return files
    except Exception as e:
        print(f"[wv] opencode logs failed: {e}", file=sys.stderr)
        return []
    finally:
        con.close()


WV_TOOL_NAMES = {"bash": "Bash", "read": "Read", "edit": "Edit", "write": "Write", "grep": "Grep", "glob": "Glob", "list": "Glob", "webfetch": "WebFetch", "websearch": "WebSearch", "todowrite": "TodoWrite", "task": "Task", "patch": "Edit", "shell": "Bash", "execute": "Script", "subagent": "Task", "find": "Glob"}
WV_TOOL_KEYS = {"filePath": "file_path", "oldString": "old_string", "newString": "new_string", "path": "path"}


def _wv_keep(text, n):
    """truncate to n characters but keep the line breaks (a diff and a command are read line by line)"""
    text = str(text).replace("\r\n", "\n")
    return text if len(text) <= n else text[: n - 1] + "…"


def wv_step_list(m, typ):
    ts = (m.get("time") or {}).get("created") or 0
    out = []
    if typ == "user":
        out.append({"t": ts, "k": "user", "text": _wv_keep(m.get("text", ""), 4000)})
    elif typ == "synthetic":
        out.append({"t": ts, "k": "note", "text": _wv_keep(m.get("text", ""), 1500)})
    else:
        for it in m.get("content", []) or []:
            k = it.get("type")
            if k == "reasoning" and str(it.get("text", "")).strip():
                out.append({"t": ts, "k": "think", "text": _wv_keep(it["text"], 3000)})
            elif k == "text" and str(it.get("text", "")).strip():
                out.append({"t": ts, "k": "text", "text": _wv_keep(it["text"], 6000)})
            elif k == "tool":
                st = it.get("state") or {}
                raw = st.get("input") or {}
                name = WV_TOOL_NAMES.get(str(it.get("name", "")).lower(), str(it.get("name", "tool")))
                inp = {WV_TOOL_KEYS.get(a, a): (_wv_keep(v, 20000) if isinstance(v, str) else v) for a, v in raw.items()} if isinstance(raw, dict) else {}
                if name == "Edit" and isinstance(raw, dict):
                    inp["old_lines"] = len(str(raw.get("oldString", raw.get("old_string", ""))).splitlines())
                    inp["new_lines"] = len(str(raw.get("newString", raw.get("new_string", ""))).splitlines())
                res = st.get("content") or []
                txt = "\n".join(c.get("text", "") for c in res if isinstance(c, dict)) if isinstance(res, list) else str(res)
                if name in ("Read", "Edit", "Write") and "file_path" not in inp and "path" in inp:
                    inp["file_path"] = inp["path"]
                out.append({"t": ts, "k": "tool", "id": it.get("id") or it.get("callId") or "", "name": name, "input": inp, "status": st.get("status", "?"), "out": _wv_keep(txt, 6000)})
    return out


def _wv_db_steps(ticket, router, limit=300, base_root=None):
    """The ticket's (or the router's) OpenCode sessions as structured steps, grouped per agent session."""
    db = wv_opencode_db()
    if not db:
        return {"agents": []}
    try:
        con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True, timeout=2)
    except Exception:
        return {"agents": []}
    try:
        ids = set()
        BASE = Path(base_root) if base_root else REPO_ROOT
        root = str(BASE).replace("\\", "/").rstrip("/")
        other = True  # another project: its sessions are recorded under the hub folder
        if router:
            for sid, d in con.execute("SELECT id, directory FROM session_v2 WHERE agent = 'router' ORDER BY time_created DESC LIMIT 12"):
                if _wv_under(d, root) or wv_in_neutral(d):
                    ids.add(sid)
                    break
        else:
            try:
                state = json.loads((BASE / "job" / "router-state.json").read_text(encoding="utf-8"))
                for d in state.get("dispatched", []) or []:
                    if str(d.get("ticket", "")).split("-", 1)[0] == ticket and d.get("agentId"):
                        ids.add(str(d["agentId"]))
            except Exception:
                pass
            slug_words = ""
            if other:  # a session of another project is recorded under the hub folder; the ticket's own words in its title tell them apart
                sd = next(iter(sorted((BASE / "specs" / "tickets").glob(f"{ticket}-*"))), None)
                slug_words = sd.name[len(ticket) + 1:].replace("-", " ").lower() if sd else ""
            pat = re.compile(r"\bticket\s+0*" + str(int(ticket)) + r"\b|\bdispatch\s+0*" + str(int(ticket)) + r"\b", re.I)
            for sid, title, agent, directory in con.execute("SELECT id, title, agent, directory FROM session_v2 WHERE parent_id IS NOT NULL OR agent != 'router'"):
                d = (directory or "").replace("\\", "/")
                if agent != "router" and title and pat.search(title) and (_wv_under(d, root) or wv_in_neutral(d) or "-" + str(ticket) + "-" in d or (slug_words and slug_words in title.lower())):
                    ids.add(sid)
            frontier = list(ids)
            while frontier:
                q = ",".join("?" * len(frontier))
                kids = [r[0] for r in con.execute(f"SELECT id FROM session_v2 WHERE parent_id IN ({q})", frontier)]
                frontier = [k for k in kids if k not in ids]
                ids.update(frontier)
            born = 0
            for rd in glob.glob(str(BASE / "specs" / "tickets" / f"{ticket}-*" / "rd.md")):
                st = os.stat(rd)
                born = max(born, getattr(st, "st_birthtime", st.st_ctime if os.name == "nt" else 0))
            if ids and born and not other:
                q = ",".join("?" * len(ids))
                ids = {r[0] for r in con.execute(f"SELECT id FROM session_v2 WHERE id IN ({q}) AND time_created >= ?", list(ids) + [int((born - 60) * 1000)])}
        if not ids:
            return {"agents": []}
        q = ",".join("?" * len(ids))
        sessions = {r[0]: r for r in con.execute(f"SELECT id, title, agent, time_created FROM session_v2 WHERE id IN ({q})", list(ids))}
        per = {}
        for sid, typ, data in con.execute(f"SELECT session_id, type, data FROM session_message WHERE session_id IN ({q}) ORDER BY time_created, seq", list(ids)):
            try:
                m = json.loads(data)
            except Exception:
                continue
            per.setdefault(sid, []).extend(wv_step_list(m, typ))
        agents = []
        for sid in sorted(sessions, key=lambda x: sessions[x][3] or 0):
            _id, title, agent, created = sessions[sid]
            steps = per.get(sid, [])
            agents.append({"id": sid, "agent": agent or "agent", "title": _wv_clip(title or sid, 90), "since": created or 0, "total": len(steps), "steps": steps[-limit:]})
        return {"agents": agents}
    except Exception as e:
        print(f"[wv] opencode steps failed: {e}", file=sys.stderr)
        return {"agents": []}
    finally:
        con.close()



_WV_LOG_LINE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\] ?(.*)$")


def wv_worker_waiting(log):
    """What a Claude worker is waiting for, or []. It also prints a `result` line when it only ends its turn until a background command is over, and
    then goes on by itself. Its log gets a keep_alive line about every 30 seconds while it waits, so a quiet log means that it is gone."""
    try:
        if time.time() - Path(log).stat().st_mtime > 150:
            return []
    except OSError:
        return []
    tasks, ended = [], False
    for ln in wv_tail_text(Path(log), 3_000_000).splitlines():
        if '"type":"result"' not in ln and '"type":"assistant"' not in ln and '"background_tasks_changed"' not in ln and '"subtype":"init"' not in ln:
            continue
        try:
            m = json.loads(ln)
        except ValueError:
            continue
        kind = m.get("subtype") if m.get("type") == "system" else m.get("type")
        if kind == "init":
            tasks, ended = [], False
        elif kind == "background_tasks_changed":
            tasks = [str(x.get("description") or "a background command")[:120] for x in m.get("tasks") or [] if isinstance(x, dict)]
        elif kind in ("result", "assistant"):
            ended = kind == "result"
    return tasks if ended else []


def wv_newest_run(body):
    """Where the newest run of a worker log starts, whichever CLI wrote it."""
    return max(body.rfind(x) for x in ('{"event": "init"', '{"event":"init"', '{"type":"system","subtype":"init"', '{"type":"thread.started"'))


def wv_claude_worker_agents(ticket, base, limit=300):
    """The runs of a Claude Code worker (job/logs/<NNN>-worker-run.log, stream-json) as timeline agents named worker."""
    f = Path(base) / "job" / "logs" / (str(ticket) + "-worker-run.log")
    if not f.is_file():
        return []
    st = f.stat()
    runs, cur, tools = [], None, {}
    body = f.read_text(encoding="utf-8", errors="replace")
    pos = 0
    for raw in body.split("\n"):
        at, pos = pos, pos + len(raw) + 1  # where this line starts: runs are ordered by it
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        typ = ev.get("type")
        if typ == "system" and ev.get("subtype") == "init":
            cur = {"id": "worker-" + str(len(runs)), "agent": "worker", "steps": [], "done": False, "model": ev.get("model", ""), "at": at}
            runs.append(cur)
            tools = {}
            continue
        if cur is None:
            continue
        t = int(st.st_mtime * 1000)
        if typ == "assistant":
            for blk in (ev.get("message") or {}).get("content") or []:
                if blk.get("type") == "text" and (blk.get("text") or "").strip():
                    cur["steps"].append({"t": t, "k": "text", "text": _wv_keep(blk["text"], 6000)})
                elif blk.get("type") == "tool_use":
                    step = {"t": t, "k": "tool", "id": blk.get("id") or ("w" + str(len(cur["steps"]))), "name": blk.get("name") or "tool",
                            "input": blk.get("input") if isinstance(blk.get("input"), dict) else {}, "status": "running", "out": ""}
                    tools[step["id"]] = step
                    cur["steps"].append(step)
        elif typ == "user":
            c = (ev.get("message") or {}).get("content")
            for blk in (c if isinstance(c, list) else []):
                if blk.get("type") == "tool_result":
                    step = tools.get(blk.get("tool_use_id"))
                    if step is not None:
                        out = blk.get("content")
                        if isinstance(out, list):
                            out = "\n".join(str(x.get("text", "")) for x in out if isinstance(x, dict))
                        step["out"] = _wv_keep(str(out or ""), 6000)
                        step["status"] = "error" if blk.get("is_error") else "completed"
        elif typ == "result":
            cur["done"] = True
            cur["steps"].append({"t": t, "k": "note", "text": "finished" + (" · $" + format(float(ev.get("total_cost_usd") or 0), ".2f") if ev.get("total_cost_usd") else "")})
    waiting = wv_worker_waiting(f) if runs and runs[-1]["done"] else []
    if waiting:
        runs[-1]["done"] = False
        runs[-1]["steps"][-1]["text"] = "waiting for: " + ", ".join(waiting)
    newest = wv_newest_run(body)
    out = []
    for i, r in enumerate(runs):
        steps = r["steps"]
        # the log has no times: a run's position in the file stands for one, and the newest run of the file (whichever CLI wrote it) is the one
        # writing now, so it takes the last-write time and always sorts last
        mapped = int((st.st_ctime + (st.st_mtime - st.st_ctime) * r["at"] / max(1, len(body))) * 1000)
        since = int(st.st_mtime * 1000) if r["at"] == newest else min(mapped, int(st.st_mtime * 1000) - 1)
        out.append({"id": r["id"], "agent": "worker", "title": _wv_clip("Worker (Claude " + (r["model"] or "") + ") · ticket " + str(ticket), 90),
                    "since": since, "total": len(steps), "steps": steps[-limit:]})
    return out


def wv_codex_step(item):
    """One Codex `item` as (tool name, input, output, failed), or None when it is not a tool."""
    kind = item.get("type")
    if kind == "command_execution":
        code = item.get("exit_code")
        return "Shell", {"command": str(item.get("command") or "")}, str(item.get("aggregated_output") or ""), code not in (None, 0) or item.get("status") in ("failed", "declined")
    if kind == "file_change":
        files = [str(c.get("path") or "") for c in item.get("changes") or [] if isinstance(c, dict)]
        return "Edit", {"file_path": ", ".join(files)}, "", item.get("status") == "failed"
    if kind == "mcp_tool_call":
        return "mcp__" + str(item.get("server") or "") + "__" + str(item.get("tool") or ""), item.get("arguments") if isinstance(item.get("arguments"), dict) else {}, "", bool(item.get("error")) or item.get("status") == "failed"
    if kind == "web_search":
        return "WebSearch", {"query": str(item.get("query") or "")}, "", False
    return None


def wv_codex_error(ev):
    """The message of a Codex `error` or `turn.failed` line (a plan limit, a missing sign-in, a crash)."""
    err = ev.get("error") if isinstance(ev.get("error"), dict) else ev
    return str(err.get("message") or "Codex stopped with an error")


def wv_worker_state(tail):
    """Return the latest runtime and its completion state across restarts in a shared log.
    Codex can resume after turn.completed. Only the relay's end marker closes the run."""
    for line in reversed(tail.splitlines()):
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "wv.codex.end":
            return "codex", True
        if kind in ("thread.started", "turn.started", "item.started", "item.completed", "turn.completed"):
            return "codex", False
        if kind == "result":
            return "claude", True
        if kind == "assistant" or (kind == "system" and event.get("subtype") == "init"):
            return "claude", False
    return "", False


def wv_codex_worker_agents(ticket, base, limit=300):
    """The runs of a Codex worker (job/logs/<NNN>-worker-run.log, `codex exec --json`) as timeline agents named worker. A run starts at its
    `thread.started` line; the same session started again (an owner message) stays one run."""
    f = Path(base) / "job" / "logs" / (str(ticket) + "-worker-run.log")
    if not f.is_file():
        return []
    st = f.stat()
    t = int(st.st_mtime * 1000)
    body = f.read_text(encoding="utf-8", errors="replace")
    runs, cur, by_id, pos = [], None, {}, 0
    for raw in body.split("\n"):
        at, pos = pos, pos + len(raw) + 1
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "thread.started":
            if cur is None or cur["sid"] != ev.get("thread_id"):
                cur = {"sid": ev.get("thread_id"), "steps": [], "at": at}
                runs.append(cur)
            cur["start"], by_id = at, {}
            continue
        if cur is None:
            continue
        steps = cur["steps"]
        if kind in ("item.started", "item.updated", "item.completed"):
            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
            if item.get("type") == "agent_message":
                if kind == "item.completed" and str(item.get("text") or "").strip():
                    steps.append({"t": t, "k": "text", "text": _wv_keep(str(item["text"]), 6000)})
                continue
            tool = wv_codex_step(item)
            if tool is None:
                continue
            step = by_id.get(item.get("id"))
            if step is None:
                step = {"t": t, "k": "tool", "id": "codex-" + str(len(runs)) + "-" + str(len(steps)), "name": tool[0], "input": tool[1], "status": "running", "out": ""}
                by_id[item.get("id")] = step
                steps.append(step)
            if kind == "item.completed":
                step["input"], step["out"], step["status"] = tool[1], _wv_keep(tool[2], 6000), "error" if tool[3] else "completed"
        elif kind == "turn.completed":
            steps.append({"t": t, "k": "note", "text": "finished"})
        elif kind in ("turn.failed", "error"):
            steps.append({"t": t, "k": "note", "text": "stopped: " + _wv_keep(wv_codex_error(ev), 600)})
    newest = wv_newest_run(body)
    out = []
    for i, r in enumerate(runs):
        mapped = int((st.st_ctime + (st.st_mtime - st.st_ctime) * r["at"] / max(1, len(body))) * 1000)  # no times in the log: see wv_claude_worker_agents
        since = t if r["start"] == newest else min(mapped, t - 1)
        out.append({"id": "codex-" + str(i), "agent": "worker", "title": _wv_clip("Worker (Codex) \u00b7 ticket " + str(ticket), 90), "since": since, "total": len(r["steps"]), "steps": r["steps"][-limit:]})
    return out


def wv_agy_worker_agents(ticket, base, limit=300):
    """The runs of an Antigravity CLI worker (job/logs/<NNN>-worker-run.log, `--output-format stream-json`) as timeline agents named worker.
    A run starts at its `init` event; its steps are the model's text, tool calls with their parameters, output or error, and its end."""
    f = Path(base) / "job" / "logs" / (str(ticket) + "-worker-run.log")
    if not f.is_file():
        return []
    st = f.stat()
    t = int(st.st_mtime * 1000)
    runs, cur, by_index, text = [], None, {}, {}
    body = f.read_text(encoding="utf-8", errors="replace")
    pos = 0
    for raw in body.split("\n"):
        at, pos = pos, pos + len(raw) + 1  # where this line starts: runs are ordered by it
        raw = raw.strip()
        if not raw.startswith('{"event"'):
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        kind = ev.get("event")
        if kind == "init":
            init = ev.get("init") or {}
            cur = {"id": "agy-" + str(len(runs)), "steps": [], "model": init.get("model") or "", "at": at}
            runs.append(cur)
            by_index, text = {}, {}
            continue
        if cur is None:
            continue
        if kind == "result":
            res = ev.get("result") or {}
            cur["steps"].append({"t": t, "k": "note", "text": "finished" + (" · " + str(res.get("status")) if res.get("status") else "")})
            continue
        su = ev.get("step_update") or {}
        idx, typ, state = su.get("step_index"), su.get("step_type"), su.get("state")
        if typ == "agent_response":
            text[idx] = text.get(idx, "") + str(su.get("text_delta") or "")
            if state == "DONE" and text.get(idx, "").strip():
                cur["steps"].append({"t": t, "k": "text", "text": _wv_keep(text[idx], 6000)})
        elif typ == "tool":
            info = su.get("tool_info") or {}
            step = by_index.get(idx)
            if step is None:
                step = {"t": t, "k": "tool", "id": "agy-" + str(len(runs)) + "-" + str(idx), "name": su.get("tool_name") or info.get("name") or "tool",
                        "input": info.get("parameters") if isinstance(info.get("parameters"), dict) else {}, "status": "running", "out": ""}
                by_index[idx] = step
                cur["steps"].append(step)
            if state in ("DONE", "ERROR"):
                err = info.get("error")
                step["status"] = "error" if (state == "ERROR" or err) else "completed"
                step["out"] = _wv_keep(str((err or {}).get("message") if isinstance(err, dict) else (info.get("output") or "")), 6000)
    newest = wv_newest_run(body)
    out = []
    for i, r in enumerate(runs):
        steps = r["steps"]
        # the log has no times: a run's position in the file stands for one, and the newest run of the file (whichever CLI wrote it) is the one
        # writing now, so it takes the last-write time and always sorts last
        mapped = int((st.st_ctime + (st.st_mtime - st.st_ctime) * r["at"] / max(1, len(body))) * 1000)
        since = int(st.st_mtime * 1000) if r["at"] == newest else min(mapped, int(st.st_mtime * 1000) - 1)
        out.append({"id": r["id"], "agent": "worker", "title": _wv_clip("Worker (" + ("Claude via Antigravity " if str(r["model"]).startswith("claude") else "Gemini ") + (r["model"] or "") + ") · ticket " + str(ticket), 90),
                    "since": since, "total": len(steps), "steps": steps[-limit:]})
    return out


def wv_claude_log_agents(ticket, base_root=None, limit=300):
    """The designer and planner runs of a ticket (Claude Code) as timeline agents, read from job/logs/<NNN>-<role>.log."""
    import datetime as _dt
    base = Path(base_root) if base_root else REPO_ROOT
    agents = []
    for role in ("planner", "designer", "reviewer"):
        f = base / "job" / "logs" / (str(ticket) + "-" + role + ".log")
        if not f.is_file():
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
            mt = f.stat().st_mtime
        except OSError:
            continue
        day = _dt.datetime.fromtimestamp(mt).replace(hour=0, minute=0, second=0, microsecond=0)

        def stamp(h, m, sec):
            t = (day + _dt.timedelta(hours=int(h), minutes=int(m), seconds=int(sec))).timestamp()
            return int((t - 86400 if t > mt + 120 else t) * 1000)

        runs, cur, last = [], None, None
        for raw in text.split("\n"):
            m = _WV_LOG_LINE.match(raw)
            if not m:
                if raw.strip() and last is not None:  # a continuation line of the previous step
                    key = "out" if last.get("k") == "tool" else "text"
                    last[key] = _wv_keep((last.get(key) or "") + "\n" + raw, 6000)
                continue
            t, body = stamp(m.group(1), m.group(2), m.group(3)), m.group(4)
            if role == "reviewer":  # the review log prefixes its lines with the CLI name ("claude → Bash {...}", "claude ■ success", "claude: text")
                body = re.sub(r"^claude(?::|(?= [→■]))[ ]*", "", body)
            if body.startswith("▶"):  # a run starts: the task
                cur = {"id": role + "-" + m.group(1) + m.group(2) + m.group(3), "agent": role, "since": t, "steps": [], "done": False}
                runs.append(cur)
                last = {"t": t, "k": "user", "text": _wv_keep(body.lstrip("▶ ").strip(), 4000)}
                cur["steps"].append(last)
                continue
            if cur is None:
                cur = {"id": role + "-0", "agent": role, "since": t, "steps": [], "done": False}
                runs.append(cur)
            if body.startswith("session ") or body.startswith("claude-mem"):
                last = None
            elif body.startswith("→ "):  # a tool call: "→ Name {json}"
                name, _, rest = body[2:].partition(" ")
                try:
                    inp = json.loads(rest)
                    inp = inp if isinstance(inp, dict) else {"command": rest}
                except Exception:  # the log keeps only the first part of a long call: pick the value out of the cut JSON
                    bs = chr(92)
                    mm = re.match(r'^\{"(command|file_path|path|pattern)":"(.*)$', rest)
                    if mm:
                        val = mm.group(2).rstrip("…").replace(bs + '"', '"').replace(bs + "n", "\n").replace(bs + bs, bs)
                        inp = {mm.group(1): val}
                    else:
                        inp = {"command": rest} if name == "Bash" else {"file_path": rest}
                last = {"t": t, "k": "tool", "id": role + str(len(cur["steps"])), "name": name or "tool", "input": inp, "status": "completed", "out": ""}
                cur["steps"].append(last)
            elif body.lstrip().startswith("⎿"):  # the result of the last tool
                res = body.lstrip()[1:].strip()
                tool = next((x for x in reversed(cur["steps"]) if x.get("k") == "tool"), None)
                if tool is not None:
                    tool["out"] = _wv_keep((tool["out"] + "\n" + res).strip(), 6000)
                    if re.match(r"(?i)^(error|exit code [1-9])", res):
                        tool["status"] = "error"
                    last = tool
            elif body.startswith("■") or " exited " in body or "hit your" in body:
                last = {"t": t, "k": "note", "text": body}
                cur["steps"].append(last)
                if " exited " in body or body.startswith("■"):
                    cur["done"] = True
            else:
                last = {"t": t, "k": "text", "text": body}
                cur["steps"].append(last)
        live = time.time() - mt < 150
        for i, r in enumerate(runs):
            steps = r["steps"]
            if live and i == len(runs) - 1 and not r["done"]:
                tool = next((x for x in reversed(steps) if x.get("k") == "tool"), None)
                if tool is not None and steps[-1] is tool and not tool["out"]:
                    tool["status"] = "running"
            agents.append({"id": r["id"], "agent": r["agent"], "title": _wv_clip((r["agent"].capitalize() + " · " + (steps[0]["text"] if steps and steps[0].get("k") == "user" else "")), 90),
                           "since": r["since"], "total": len(steps), "steps": steps[-limit:]})
    try:
        agents += wv_claude_worker_agents(ticket, base, limit)  # wv-claude-worker-steps
        agents += wv_agy_worker_agents(ticket, base, limit)  # wv-agy-worker-steps
        agents += wv_codex_worker_agents(ticket, base, limit)
    except Exception as e:
        print("[wv] claude worker steps failed: " + str(e), file=sys.stderr)
    return agents


def wv_opencode_steps(ticket, router, limit=300, base_root=None):
    """The OpenCode sessions of the ticket (or the router), plus its Claude Code designer and planner runs, as timeline agents."""
    d = _wv_db_steps(ticket, router, limit, base_root)
    if router or not ticket:
        return d
    try:
        extra = wv_claude_log_agents(ticket, base_root, limit)
    except Exception as e:
        print("[wv] claude steps failed: " + str(e), file=sys.stderr)
        extra = []
    if extra:
        d = {"agents": sorted(list(d.get("agents") or []) + extra, key=lambda x: x.get("since") or 0)}
    return d


WV_PROVIDERS = {"opencode-go": "OpenCode Go", "opencode": "OpenCode Zen (free tier)", "anthropic": "Anthropic"}


def wv_frontmatter(path):
    """name/model/mode/description from the YAML frontmatter of an agent file (flat keys only)."""
    out = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    if not lines or lines[0].strip() != "---":
        return out
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        m = re.match(r"^(name|model|mode|description|tools):\s*(.*)$", ln)
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return out


def wv_provider_name(pid):
    if pid in WV_PROVIDERS:
        return WV_PROVIDERS[pid]
    try:
        for p in json.loads((_WV_BASE_ROOT / "job" / "provider-catalog-v3.json").read_text(encoding="utf-8")):
            if p.get("id") == pid:
                return p.get("name") or pid
    except Exception:
        pass
    return pid


def wv_agent_roster():
    """One row per agent file: runtime, model, provider, effort, and whether config and file disagree."""
    cfg = get_config()
    models = cfg.get("models", {}) if isinstance(cfg.get("models"), dict) else {}
    rows = []
    for runtime, folder in (("opencode", ".opencode/agents"), ("claude", ".claude/agents")):
        for f in sorted(glob.glob(str(REPO_ROOT / folder / "*.md"))):
            fm = wv_frontmatter(f)
            name = fm.get("name") or Path(f).stem
            conf = (models.get(name) or {}).get(runtime) or {}
            file_model = fm.get("model", "")
            model = conf.get("model") or file_model or "?"
            if runtime == "claude":
                provider = "Anthropic (Claude Code)"
            else:
                provider = wv_provider_name(model.split("/")[0]) if "/" in model else "?"
            row = {
                "agent": name, "runtime": runtime, "model": model, "provider": provider,
                "effort": conf.get("effort") or "", "mode": fm.get("mode", ""),
                "role": (fm.get("description", "").split(". ")[0])[:140],
                "source": "config" if conf.get("model") else "agent file",
            }
            if conf.get("model") and file_model and conf["model"] != file_model:
                row["fileModel"] = file_model
            rows.append(row)
    return {"harness": cfg.get("harness", ""), "agents": rows}


WV_ACTIONS = ("wv_worker_say", "wv_worker_discard", "wv_project_group", "wv_project_fleet", "wv_settings_layer", "wv_set_planners", "chat_call", "wv_set_workers", "wv_failover_apply", "wv_failover_dismiss", "wv_set_failover", "wv_failover_run", "wv_claude_login", "wv_set_designer", "wv_test_claude", "wv_router_restart", "wv_rotate_viewer", "wv_set_planner", "wv_connect_provider", "wv_disconnect_provider", "wv_test_model", "wv_models_preset", "wv_refresh_models", "wv_set_model", "wv_test_gemini", "wv_gemini_login", "wv_gemini_logout", "wv_test_codex", "wv_codex_login", "wv_codex_logout", "wv_claude_fleet", "wv_set_implementer", "wv_pause_all", "wv_fleet_start", "wv_fleet_stop", "wv_deliver", "wv_hours", "wv_review", "wv_end", "wv_retry_ticket", "wv_project_action", "wv_stage")


def wv_retry_ticket(tid):
    """A clean restart of a failed/dead ticket: a fresh retry budget, no leftover death record, a ready board row.
    Unlike moving the board status by hand, this also resets the router's own ledger, so the next dispatch is a
    properly tracked attempt 1 (not an orphaned session the router doesn't know about, and not one that the retry
    counter still thinks is exhausted)."""
    _other = wv_stage_retry_other(tid)
    if _other:
        return _other
    status = get_ticket_status_for_control(tid)
    if status not in ("failed", "budget-exceeded", "blocked"):
        return 400, {"error": f"Ticket {tid} is '{status}', not failed/dead. Nothing to restart."}
    (REPO_ROOT / "job" / "control" / f"{tid}.json").unlink(missing_ok=True)
    state = wv_router_state()
    for v in state.values():
        if isinstance(v, list):
            for e in v:
                if isinstance(e, dict) and str(e.get("ticket", "")).startswith(tid + "-"):
                    e["retriesUsed"] = 0
                    e["attempt"] = 1
                    e.pop("lastDeath", None)
                    e["lastPhase"] = "ready"
                    e["lastPhaseAt"] = utc_now_iso()
                    if isinstance(e.get("budget"), dict):
                        e["budget"]["turnsUsed"] = 0
                        e["budget"]["estCostUsd"] = 0.0
    wv_atomic_write(REPO_ROOT / "job" / "router-state.json", json.dumps(state, indent=2))
    board = REPO_ROOT / "specs" / "tickets" / "BOARD.md"
    text = board.read_text(encoding="utf-8")
    new_text = re.sub(rf"^(\|\s*{tid}\s*\|[^|]*\|\s*)(?:failed|budget-exceeded|blocked)(\s*\|)", lambda m: m.group(1) + "ready      " + m.group(2), text, count=1, flags=re.M)
    if new_text == text:
        return 404, {"error": f"Ticket {tid} not found on the board."}
    wv_atomic_write(board, new_text)
    return 200, {"ok": True, "ticket": tid, "note": "Retry budget reset and the board row set to ready. The router dispatches it fresh on its next cycle."}


WV_FLEET_OFF = _CtxPath("job", "fleet-off")
WV_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# no DETACHED_PROCESS: a process without a console makes every console child (claude, node, bash) open its own visible window; a hidden console is inherited instead
WV_DETACH = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | WV_NOWIN)
WV_HR_API = os.environ.get("WV_HR_API", "https://hr.ejad.net/api/v1")


# wv-fast: remember a slow lookup for a few seconds; callers that arrive together wait for one run instead of starting their own
import threading as _wvf_threading
def _wv_memo(ttl):
    def deco(fn):
        locks, box = {}, {}
        def wrapper(*a):
            with locks.setdefault(a, _wvf_threading.Lock()):  # one per question: a slow answer holds up only those who ask the same
                hit = box.get(a)
                if hit and time.time() - hit[0] < ttl:
                    return hit[1]
                val = fn(*a)
                box[a] = (time.time(), val)
                return val
        wrapper.__wrapped__ = fn
        return wrapper
    return deco


# wv-fast-swr: answer from the last result at once (while it is younger than max_age) and rebuild it in the background
def _wv_swr(ttl, max_age):
    def deco(fn):
        lock, box, busy = _wvf_threading.Lock(), {}, set()
        def refresh(a):
            try:
                val = fn(*a)
                with lock:
                    box[a] = (time.time(), val)
            finally:
                busy.discard(a)
        def wrapper(*a):
            with lock:
                hit = box.get(a)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
            if hit and time.time() - hit[0] < max_age:
                if a not in busy:
                    busy.add(a)
                    _wvf_threading.Thread(target=refresh, args=(a,), daemon=True).start()
                return hit[1]
            busy.add(a)
            try:
                val = fn(*a)
            finally:
                busy.discard(a)
            with lock:
                box[a] = (time.time(), val)
            return val
        return wrapper
    return deco


def _wv_owned_routers(processes, root, windows):
    """Match the hub script as Bash's sole argument and only its router children."""
    def norm(value):
        return value.replace("\\", "/").casefold() if windows else value

    script = norm(str(root)).rstrip("/") + "/.claude/scripts/router-loop.sh"
    loops, parents, turns = [], {}, []
    for pid, parent, command in processes:
        parents[pid] = parent
        match = re.match(r'^(?:"([^"]+)"|(\S+))\s+(.+)$', command.strip())
        if not match:
            continue
        name = norm(match[1] or match[2]).split("/")[-1]
        args = norm(match[3])
        if name in ("bash", "bash.exe") and args in (script, '"' + script + '"'):
            loops.append(pid)
        if re.search(r'(?:^|\s)--agent\s+router(?:\s|$)', args) or (name.split(".")[0] in ("codex", "node") and re.search(r'(?:^|\s)exec --json --skip-git-repo-check(?:\s|$)', args)):
            turns.append(pid)

    def owned(pid):
        seen = set()
        while pid in parents and pid not in seen:
            if pid in loops:
                return True
            seen.add(pid)
            pid = parents[pid]
        return False

    return loops, [pid for pid in turns if owned(pid)]


def _wv_router_processes():
    """Never use cached PIDs for a stop or restart. MSYS pid files are not Windows PIDs."""
    try:
        if os.name == "nt":
            ps = "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress"
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                                 timeout=20, creationflags=WV_NOWIN, check=True).stdout
            data = json.loads(out)
            rows = [(p["ProcessId"], p["ParentProcessId"], p.get("CommandLine") or "")
                    for p in (data if isinstance(data, list) else [data])]
        else:
            out = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,args="], capture_output=True, text=True,
                                 errors="replace", timeout=10, check=True).stdout
            rows = [(int(pid), int(parent), cmd) for pid, parent, cmd in
                    re.findall(r"(?m)^[ \t]*(\d+)[ \t]+(\d+)[ \t]+(.+)$", out)]
        return _wv_owned_routers(rows, _WV_BASE_ROOT, os.name == "nt")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return [], None


@_wv_swr(4, 30)
def _wv_router_display():
    return _wv_router_processes()


def wv_loop_pids():
    return _wv_router_display()[0]


def _wv_stop_routers():
    loops, runs = _wv_router_processes()
    for pid in (runs or []) + loops:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20, creationflags=WV_NOWIN)
        else:
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass


def wv_git_bash():
    for p in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
        if os.path.isfile(p):
            return p
    return "bash"


def wv_fleet_start():
    WV_FLEET_OFF.unlink(missing_ok=True)
    _pj = REPO_ROOT / "job" / "paused.json"
    if _pj.exists():
        try:
            _t = json.loads(_pj.read_text(encoding="utf-8")).get("tickets", [])
        except Exception:
            _t = []
        (REPO_ROOT / "job" / "resuming.json").write_text(json.dumps({"at": utc_now_iso(), "tickets": _t}), encoding="utf-8")
    _pj.unlink(missing_ok=True)
    (REPO_ROOT / "job" / "pausing.json").unlink(missing_ok=True)
    if wv_router_busy():
        return {"ok": True, "running": True, "note": "already running"}
    (REPO_ROOT / "job").mkdir(exist_ok=True)
    log = open(_WV_BASE_ROOT / "job" / "router-loop.log", "ab")
    subprocess.Popen([wv_git_bash(), str(_WV_BASE_ROOT / ".claude/scripts/router-loop.sh")], cwd=str(_WV_BASE_ROOT), stdin=subprocess.DEVNULL,
                     stdout=log, stderr=log, creationflags=WV_DETACH if os.name == "nt" else 0, start_new_session=(os.name != "nt"))
    return {"ok": True, "running": True, "note": "started"}


def wv_stop_everything():
    """Nothing of the fleet stays running: worker sessions, test runners, builds, dev servers, headless browsers (wv-stop.py)."""
    script = Path.home() / ".wv-bin" / "wv-stop.py"
    if script.is_file():
        try:
            subprocess.Popen([sys.executable, "-I", str(script)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=(WV_NOWIN if os.name == "nt" else 0))
        except Exception as e:
            print(f"[wv] could not run wv-stop.py: {e}", file=sys.stderr)


def wv_fleet_stop():
    WV_FLEET_OFF.write_text(utc_now_iso(), encoding="utf-8")
    _wv_stop_routers()
    (_WV_BASE_ROOT / "job" / "router-loop.pid").unlink(missing_ok=True)
    wv_stop_everything()
    return {"ok": True, "running": False}


def wv_router_state():
    try:
        return json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def wv_entry(tid):
    for v in wv_router_state().values():
        if isinstance(v, list):
            for e in v:
                if isinstance(e, dict) and str(e.get("ticket", "")).startswith(tid + "-"):
                    return e
    return None


# Ticket ids are ASCII digits only (>= 3, "013"); [0-9] on purpose, so Unicode
# digits ("\u0661\u0663\u0663") are malformed, not merely unknown.
TICKET_ID_RE = re.compile(r"[0-9]{3,}")


def is_valid_ticket_id(ticket_id) -> bool:
    return isinstance(ticket_id, str) and TICKET_ID_RE.fullmatch(ticket_id) is not None


# --- Dependency graph parsing (ticket 016) ---------------------------------------
# The `Runs` column of the board encodes dependency edges. Normalized syntax:
#   alongside                     -> no dependencies
#   after: 003, 005 — reason      -> depends on 003 and 005
# Legacy syntax parses as equivalent (backward compatible):
#   waits for 003: reason         -> depends on 003
#   waits for 001+005: reason     -> depends on 001 and 005
_RUNS_AFTER_RE = re.compile(r"^after\s*:\s*([0-9]{3,}\b(?:\s*[+,]\s*[0-9]{3,}\b)*)", re.IGNORECASE)
_RUNS_WAITS_RE = re.compile(r"^waits\s+for\s+([0-9]{3,}\b(?:\s*[+,]\s*[0-9]{3,}\b)*)", re.IGNORECASE)


def parse_runs_deps(runs):
    """Extract the direct dependency ticket ids from a Runs cell.

    Returns [] for `alongside` and for anything unparseable: board parsing
    is deliberately tolerant and never raises on odd input (a cyclic or
    dangling reference is a write-time concern, not a parse-time one).
    """
    text = (runs or "").strip()
    m = _RUNS_AFTER_RE.match(text) or _RUNS_WAITS_RE.match(text)
    if not m:
        return []
    # Dedupe while preserving the written order.
    return list(dict.fromkeys(re.findall(r"[0-9]{3,}", m.group(1))))


def _wv_board_cells(line):
    """Share status normalization between the compact board readers and /api/state."""
    line = line.strip()
    if not line.startswith("|"):
        return []
    content = line[1:-1] if line.endswith("|") else line[1:]
    cells = [c.strip() for c in content.split("|")]
    if len(cells) >= 3:
        cells[2] = cells[2].lower()
    return cells


def wv_board():
    rows = []
    try:
        text = (REPO_ROOT / "specs" / "tickets" / "BOARD.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return rows
    for line in text.splitlines():
        cells = _wv_board_cells(line)
        if cells and is_valid_ticket_id(cells[0]):
            # A row still being written is not evidence that its worker has ended.
            rows.append({"id": cells[0], "title": cells[1] if len(cells) > 1 else "", "status": cells[2] if len(cells) > 2 else ""})
    return rows


WV_FLEETS_FILE = Path.home() / ".workov" / "fleets.json"


def wv_norm_root(p):
    return os.path.normcase(str(p)).replace("\\", "/").rstrip("/")


def _wv_registry():
    try:
        rows = json.loads(WV_FLEETS_FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    if not isinstance(rows, list):
        raise ValueError("Expected a list in fleets.json.")
    return rows


def wv_fleets():
    """Every fleet registered on this machine ([{name, root}] in ~/.workov/fleets.json); this one is always listed."""
    try:
        items = _wv_registry()
    except (OSError, ValueError):
        items = []
    out, seen = [], set()
    # wv-neutral-hub: the hub folder is a project only when it is registered in fleets.json or still holds tickets (an old install)
    hub_is_project = any(isinstance(i, dict) and wv_norm_root(i.get("root", "")) == wv_norm_root(_WV_BASE_ROOT) for i in items) or bool(wv_fleet_rows(str(_WV_BASE_ROOT)))
    for it in items + ([{"name": Path(str(_WV_BASE_ROOT)).name, "root": str(_WV_BASE_ROOT)}] if hub_is_project else []):
        if not isinstance(it, dict):
            continue
        root = str(it.get("root", "")).replace("\\", "/").rstrip("/")
        key = wv_norm_root(root)
        if not root or key in seen:
            continue
        seen.add(key)
        out.append({"name": str(it.get("name") or Path(root).name), "root": root, "group": str(it.get("group") or "")})
    return out


@_wv_memo(5)
def wv_port_open(port):
    import socket
    try:
        with socket.create_connection(("127.0.0.1", int(port)), 0.4):
            return True
    except (OSError, ValueError, TypeError):
        return False


def wv_fleet_json(root, rel):
    try:
        return json.loads((Path(root) / rel).read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def wv_fleet_rows(root):
    rows = []
    try:
        text = (Path(root) / "specs" / "tickets" / "BOARD.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return rows
    for line in text.splitlines():
        cells = _wv_board_cells(line)
        if len(cells) < 4 or not is_valid_ticket_id(cells[0]) or not re.fullmatch(r"[a-z-]+", cells[2]):
            continue
        prio = cells[4].upper() if len(cells) >= 6 and re.fullmatch(r"[Pp][012]", cells[4]) else "P1"
        deps = parse_runs_deps(cells[-1]) if len(cells) >= 5 else []
        row = {"id": cells[0], "title": cells[1], "status": cells[2], "mode": cells[3] if re.fullmatch(r"[a-z]+", cells[3]) else "", "prio": prio, "deps": deps}
        if cells[2] == "done":
            try:
                d = next(iter((Path(root) / "specs" / "tickets").glob(cells[0] + "-*")), None)
                fin = json.loads((d / "results.json").read_text(encoding="utf-8")).get("finishedAt") if d else None
                row["doneAt"] = fin if isinstance(fin, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", fin) else None
            except Exception:
                pass
        rows.append(row)
    return rows


def wv_writer_state(root, tid):
    """For a specifying ticket: writing | needs you | waiting for a writer."""
    base = Path(root)
    hb = base / "job" / ("status-writer-" + tid + ".json")
    try:
        data = json.loads(hb.read_text(encoding="utf-8")) if hb.is_file() else {}
        age = time.time() - hb.stat().st_mtime if hb.is_file() else 1e9
    except Exception:
        data, age = {}, 1e9
    phase = str(data.get("phase", "")).lower()
    if phase not in ("", "done", "waiting-user") and age < 300:
        return "writing"
    rd = next(iter((base / "specs" / "tickets").glob(tid + "-*/rd.md")), None)
    big = bool(rd and rd.stat().st_size > 1500)
    if data and phase in ("done", "waiting-user") and big:
        return "needs you"
    return "waiting for a writer"


_wv_live_cache = [0.0, {}]


def wv_live_tickets():
    """{project name: {ticket numbers with a live worker}}, from the list that enforces the worker cap (wv-sessions.py live). Cached 5 s."""
    if time.time() - _wv_live_cache[0] < 5:
        return _wv_live_cache[1]
    out = {}
    try:
        sp = Path(os.environ.get("WV_BIN_DIR") or Path.home() / ".wv-bin") / "wv-sessions.py"
        r = subprocess.run([sys.executable, "-I", str(sp), "live"], capture_output=True, text=True, timeout=15, creationflags=WV_NOWIN)
        for ln in (r.stdout or "").splitlines():
            parts = ln.split("\t")
            if len(parts) >= 2 and is_valid_ticket_id(parts[1].strip()):
                out.setdefault(parts[0].strip(), set()).add(parts[1].strip())
    except Exception:
        pass
    _wv_live_cache[0], _wv_live_cache[1] = time.time(), out
    return out


def wv_ticket_answer(root, num):
    """The owner's latest answer to a ticket (its user-decision.md): {"text","at","state","answered"} or None. delivered once the router passed it on."""
    try:
        d = next(iter(sorted((Path(root) / "specs" / "tickets").glob(num + "-*"))), None)
        txt = (d / "user-decision.md").read_text(encoding="utf-8", errors="replace") if d else ""
    except OSError:
        return None
    if not txt.strip():
        return None
    m = re.search(r"\*\*Submitted:\*\*\s*(\S+)", txt)
    at = m.group(1) if m else ""
    sent = False
    for f in wv_fleet_json(root, "job/router-state.json").get("forwardedDecisions") or []:
        if isinstance(f, dict) and ("/" + d.name + "/") in (str(f.get("path", "")).replace(chr(92), "/") + "/") and str(f.get("submitted", "")) >= at:
            sent = True
    return {"text": txt.split("## Instructions", 1)[-1].strip()[:1500], "at": at, "state": "delivered" if sent else "saved", "answered": True}


def wv_ticket_question(root, num):
    """The question a ticket asks the owner: the last "## Open questions" section of its rd.md whose text is not "None". '' when there is none."""
    try:
        d = next(iter(sorted((Path(root) / "specs" / "tickets").glob(num + "-*"))), None)
        text = (d / "rd.md").read_text(encoding="utf-8", errors="replace") if d else ""
    except OSError:
        return ""
    best = ""
    for m in re.finditer(r"^##\s+Open questions[^\n]*\n(.*?)(?=^##\s|\Z)", text, re.M | re.S):
        body = m.group(1).strip()
        if body and not re.match(r"^(none|n/a|-)\b", body, re.I):
            best = body
    return best[:2500]


@_wv_swr(10, 60)  # wv-fast-state
def _wv_turn_peek(tp, root):
    r = subprocess.run([sys.executable, "-I", tp, root, "--peek"], capture_output=True, text=True, timeout=8, creationflags=WV_NOWIN)
    return (r.stdout or "").strip()


def wv_merge_annotate(rows, root):
    """The merge approval data of a project's tickets that wait for one (`merge` and `mergeState`), as /api/state gives it for the hub's own."""
    waiting = [r for r in rows if r["status"] == "awaiting-merge"]
    if not waiting:
        return
    before = getattr(_WV_CTX, "root", None)
    _WV_CTX.root = root
    try:
        targets = {}
        for r in waiting:
            folder = find_ticket_folder(r["id"])
            r["merge"] = approval_summary({"id": r["id"], "folder": folder.name}) if folder else None
            targets[r["id"]] = (r["merge"] or {}).get("target")
        pipeline, pending = get_pipeline_state(), get_pending_intents(targets)
        for r in waiting:
            r["mergeState"] = merge_gate_state(r["id"], pipeline, pending)
    finally:
        _WV_CTX.root = before


@_wv_swr(6, 60)
def wv_projects():
    """One board for every project on this computer: each fleet's tickets plus which worker is alive (one at a time)."""
    projects = []
    fleets = wv_fleets()
    ports = {(wv_fleet_json(f["root"], "specs/worker-fleet.config.json").get("dashboard") or {}).get("port") or 3080 for f in fleets}
    ports |= {e.get("port") for f in fleets for e in wv_fleet_json(f["root"], "job/router-state.json").get("dispatched", []) or [] if isinstance(e, dict)}
    with concurrent.futures.ThreadPoolExecutor(16) as pool:  # a closed port takes a third of a second to say so on Windows
        list(pool.map(wv_port_open, ports))
    for f in fleets:
        root = f["root"]
        cfg = wv_fleet_json(root, "specs/worker-fleet.config.json")
        port = ((cfg.get("dashboard") or {}).get("port")) or 3080
        pending = {str(x).split("-")[0] for x in (wv_fleet_json(root, "job/router-state.json").get("pendingDecisions") or [])}
        live = {}
        for e in wv_fleet_json(root, "job/router-state.json").get("dispatched", []) or []:
            if isinstance(e, dict) and wv_port_open(e.get("port")):
                live[str(e.get("ticket", "")).split("-")[0]] = e.get("port")
        rows = wv_fleet_rows(root)
        off = (Path(root) / "job" / "fleet-off").exists()
        idle = not (live or pending or {r["status"] for r in rows} & {"in-progress", "specifying", "ready"})
        wv_stage_annotate(rows, root)
        wv_merge_annotate(rows, root)
        for r in rows:
            for tk in wv_live_tickets().get(f["name"], ()):  # a worker process that lives counts as running even without a dev server
                live.setdefault(tk, None)
            r["running"] = r["id"] in live
            r["port"] = live.get(r["id"])  # wv-ring-port
            if r["status"] == "specifying":
                r["writer"] = wv_writer_state(root, r["id"])
                r["title"] = r["title"] + "  ·  " + {"writing": "✍ writing now", "needs you": "❓ needs your answer", "waiting for a writer": "⏳ waiting for planning (queued for a free agent slot)"}[r["writer"]]
            r["awaiting"] = r["status"] != "done" and r["id"] in pending
            if r["status"] != "done":
                r["answer"] = wv_ticket_answer(root, r["id"])  # wv-answer
            if r["awaiting"] or r["status"] == "blocked" or r.get("writer") == "needs you":  # wv-writer-question
                r["question"] = wv_ticket_question(root, r["id"])  # wv-question
        turn = ""
        try:
            tp = Path.home() / ".wv-bin" / "wv-turn.py"
            if off or idle:  # what wv-turn.py answers for them, without starting a Python for every project
                turn = "this project is switched off" if off else "nothing ready or running"
            elif tp.is_file():
                turn = _wv_turn_peek(str(tp), root)
        except Exception:
            turn = ""
        cur = wv_router_project()
        if cur and wv_norm_root(cur.get("root", "")) == wv_norm_root(root):
            turn = "the router is working on this project now"
        projects.append({
            "router": turn,
            "name": f["name"], "group": f.get("group") or "Other", "root": root, "port": port, "online": wv_port_open(port),
            "off": off, "tickets": rows, "runningCount": len(live),
            "self": False,
            "prefix": wv_prefixes().get(wv_norm_root(root), "PRJ"),
        })
    return {"projects": projects, "workerActive": [p["name"] for p in projects if p["runningCount"]]}


def wv_wanted():
    """The one router serves every project: it is wanted when any registered project needs it (wv-turn.py --pick)."""
    try:
        r = subprocess.run([sys.executable, "-I", str(Path.home() / ".wv-bin" / "wv-turn.py"), "--pick", "--peek"],
                           capture_output=True, text=True, timeout=20)
        return r.returncode == 0
    except Exception:
        return False


def wv_router_project():
    """The project the one router is working on right now (the permission plugin's guard file), or None."""
    try:
        d = json.loads((Path.home() / ".workov" / "router-project.json").read_text(encoding="utf-8"))
        return d if d.get("name") else None
    except Exception:
        return None


def wv_project_ticket_dir(root, tid):
    base = Path(root) / "specs" / "tickets"
    try:
        for d in sorted(base.iterdir()):
            if d.is_dir() and d.name.startswith(tid + "-"):
                return d
    except OSError:
        pass
    return None


def wv_project_set_status(root, tid, new_status):
    """Board row and rd.md header of a ticket of another project: the same two edits the dashboard makes for its own."""
    board = Path(root) / "specs" / "tickets" / "BOARD.md"
    text = board.read_text(encoding="utf-8")
    new_text, n = re.subn(rf"^(\|\s*{tid}\s*\|[^|]*\|\s*)[a-z-]+(\s*\|)", lambda m: m.group(1) + new_status + "   " + m.group(2), text, flags=re.M | re.I)
    if n != 1:
        return False
    board.write_text(new_text, encoding="utf-8", newline="")
    d = wv_project_ticket_dir(root, tid)
    if d and (d / "rd.md").is_file():
        rd = (d / "rd.md").read_text(encoding="utf-8")
        rd2 = re.sub(r"^(\*\*Status:\*\*\s*).*$", lambda m: m.group(1) + new_status, rd, count=1, flags=re.M)
        (d / "rd.md").write_text(rd2, encoding="utf-8", newline="")
    return True


def wv_project_action(req):
    """One ticket action on any registered project from the one board: dispatch (draft to ready) or pause. Done here, on
    that project's own files: no second dashboard is involved."""
    name, tid, op = str(req.get("project") or ""), str(req.get("ticket") or ""), str(req.get("op") or "")
    fleet = next((f for f in wv_fleets() if f["name"] == name), None)
    if not fleet or not is_valid_ticket_id(tid) or op not in ("dispatch", "pause"):
        return 400, {"error": "Unknown project, ticket or operation."}
    root = fleet["root"]
    row = next((r for r in wv_fleet_rows(root) if r["id"] == tid), None)
    if not row:
        return 404, {"error": f"Ticket {tid} not found in {name}."}
    if op == "dispatch":
        code, body = wv_stage_mod().act(root, tid, "dispatch", {}, WV_STAGE_HOOKS)
        if code == 200:
            body["note"] = f"Ticket {tid} of {name}: " + body.get("note", "dispatched.")
        return code, body
    if row["status"] in ("done", "failed", "draft"):
        return 409, {"error": f"Ticket {tid} is '{row['status']}', nothing to pause."}
    ctl = Path(root) / "job" / "control"
    ctl.mkdir(parents=True, exist_ok=True)
    (ctl / f"{tid}.json").write_text(json.dumps({"action": "pause_ticket", "issuedAt": utc_now_iso(), "by": "dashboard"}) + "\n", encoding="utf-8")
    try:
        wv_stage_mod().stop_ticket_worker(str(root), tid)
    except Exception as e:
        print(f"[wv] stop worker of {tid} failed: {e}", file=sys.stderr)
    return 200, {"ok": True, "note": f"Pause queued, worker stopped for ticket {tid} of {name}."}


def wv_project_ticket(project, tid):
    """A ticket of another project in exactly the shape /api/ticket/<id> has, so the one dashboard's drawer shows it."""
    fleet = next((f for f in wv_fleets() if f["name"] == project), None)
    if not fleet or not is_valid_ticket_id(str(tid)):
        return 404, {"error": "Unknown project or ticket."}
    row = next((r for r in wv_fleet_rows(fleet["root"]) if r["id"] == tid), None)
    d = wv_project_ticket_dir(fleet["root"], tid)
    if not d:
        return 404, {"error": f"Ticket {tid} not found in {project}."}

    def rd_file(name):
        p = d / name
        return p.read_text(encoding="utf-8", errors="ignore") if p.is_file() else None

    results_json = None
    try:
        if (d / "results.json").is_file():
            parsed = json.loads((d / "results.json").read_text(encoding="utf-8"))
            results_json = parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError):
        results_json = None
    evidence = []
    if (d / "evidence").is_dir():
        for ef in sorted((d / "evidence").iterdir()):
            if ef.is_file():
                evidence.append({"name": ef.name, "isImage": ef.suffix.lower() in EVIDENCE_IMAGE_TYPES, "size": ef.stat().st_size,
                                 "url": "/api/wv/project-evidence?project=" + urllib.parse.quote(project) + "&ticket=" + tid + "&name=" + urllib.parse.quote(ef.name)})
    return 200, {"id": tid, "project": project, "title": (row or {}).get("title", ""), "status": (row or {}).get("status", ""),
                 "folder": d.name, "rd": rd_file("rd.md"), "eval": rd_file("eval.md"), "contract": rd_file("contract.md"),
                 "results": rd_file("results.md"), "resultsJson": results_json, "decision": rd_file("user-decision.md"),
                 "mockup": False, "evidence": evidence, "git": None}


def wv_project_evidence(project, tid, name):
    fleet = next((f for f in wv_fleets() if f["name"] == project), None)
    d = wv_project_ticket_dir(fleet["root"], tid) if fleet and is_valid_ticket_id(str(tid)) else None
    if not d or "/" in name or chr(92) in name or name.startswith("."):
        return None
    f = d / "evidence" / name
    if not f.is_file() or not f.resolve().is_relative_to((d / "evidence").resolve()):
        return None
    mime = EVIDENCE_IMAGE_TYPES.get(f.suffix.lower(), EVIDENCE_TEXT_TYPE)
    data = f.read_bytes()
    if mime == EVIDENCE_TEXT_TYPE:
        data = scrub_secret_bytes(data, live_secret_values())
    return mime, data


def wv_wanted():
    if any(r["status"] in ("ready", "in-progress") for r in wv_board()):
        return True
    for slug in wv_router_state().get("pendingDecisions", []) or []:
        if (REPO_ROOT / "specs" / "tickets" / str(slug) / "user-decision.md").exists():
            return True
    return False


def wv_autostart():
    time.sleep(20)
    while True:
        try:
            if not WV_FLEET_OFF.exists() and wv_wanted() and not wv_router_busy():
                wv_fleet_start()
                print("[wv] router loop started by the dashboard", file=sys.stderr)
            if not WV_FLEET_OFF.exists():
                wv_stage_tick_all()
                _wp = Path.home() / ".wv-bin" / "wv-plan.py"
                if _wp.is_file():
                    subprocess.run([sys.executable, "-I", str(_wp)], capture_output=True, timeout=120, creationflags=WV_NOWIN)
                _wd = Path.home() / ".wv-bin" / "wv-dispatch.py"  # wv-dispatch: workers are started by the fleet, not by the router
                if _wd.is_file():
                    subprocess.run([sys.executable, "-I", str(_wd)], capture_output=True, timeout=120, creationflags=WV_NOWIN)
        except Exception as e:
            print(f"[wv] autostart failed: {e}", file=sys.stderr)
        time.sleep(30)


threading.Thread(target=wv_autostart, daemon=True).start()


def wv_overview():
    tickets = []
    for r in wv_board():
        if r["status"] != "in-review":
            continue
        e = wv_entry(r["id"]) or {}
        pr = str(e.get("prUrl") or "")
        tickets.append({"id": r["id"], "title": r["title"], "branch": e.get("branch") or "", "prUrl": pr if pr.startswith("https://") else "", "review": wv_review_info(r["id"], e.get("branch") or "")})
    return {"issue": wv_provider_issue(), "resuming": wv_resuming(), "working": [r["id"] for r in wv_board() if r["status"] == "in-progress"], "pausing": (REPO_ROOT / "job" / "pausing.json").exists(), "paused": (REPO_ROOT / "job" / "paused.json").exists(), "loopRunning": bool(wv_loop_pids()), "fleetOff": WV_FLEET_OFF.exists(), "hrConfigured": bool(os.environ.get("HR_EMAIL") and os.environ.get("HR_PASS")), "inReview": tickets}


def wv_deliver(tid, dry, approved=None):
    """The older Run panel also requires a fresh dry run of the exact target being confirmed."""
    stage = wv_stage_mod()
    try:
        sf = stage.load_sf(REPO_ROOT, tid, for_edit=True)
    except ValueError as exc:
        return 409, {"error": str(exc)}
    if (stage.row(REPO_ROOT, tid) or {}).get("status") != "in-review":
        return 409, {"error": "Only tickets in review can be delivered."}
    if sf.get("ask") or (sf.get("review") or {}).get("state") in ("running", "queued"):
        return 409, {"error": "Use the review or delivery decision on the ticket card."}
    rv = stage.read_json(wv_review_state_file(tid))
    if rv.get("state") == "running":
        return 409, {"error": "Wait for the current review to finish."}
    target = stage.delivery_target(REPO_ROOT, tid, rv)
    if not target or (not dry and approved != target):
        return 409, {"error": "The delivery target is missing or changed. Review it and run the check again."}
    cmd = ["node", ".claude/scripts/land.cjs", "deliver", tid, target["branch"], "--approved-commit", target["commit"]]
    if dry:
        cmd.append("--dry-run")
    r = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=300, creationflags=WV_NOWIN)
    return 200, {"ok": r.returncode == 0, "dry": dry, "target": target, "output": (r.stdout + r.stderr)[-6000:]}


def wv_hr_call(path, token=None, body=None):
    import urllib.request
    import urllib.error
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(WV_HR_API + path, data=data, method="POST" if body is not None else "GET")
    req.add_header("content-type", "application/json")
    req.add_header("user-agent", "wv-fleet-dashboard/1.0")
    if token:
        req.add_header("authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Ejad HR answered {e.code} for {path}: {e.read().decode('utf-8', 'ignore')[:200]}")


def wv_hours(tid, minutes, description, dry):
    email, pw = os.environ.get("HR_EMAIL"), os.environ.get("HR_PASS")
    if not email or not pw:
        return 400, {"error": "HR_EMAIL / HR_PASS are not set for the dashboard process (Windows user environment variables)."}
    if not isinstance(minutes, int) or minutes < 1 or minutes > 1440 or not str(description).strip():
        return 400, {"error": "Give whole minutes (1-1440) and a description."}
    tdir = resolve_ticket_dir(tid)
    m = re.search(r"\*\*Ejad HR task:\*\*\s*([0-9a-fA-F-]{36})", (tdir / "rd.md").read_text(encoding="utf-8")) if tdir else None
    if not m:
        return 404, {"error": f"Ticket {tid} has no '**Ejad HR task:** <id>' line in rd.md"}
    login = wv_hr_call("/auth/login", body={"email": email, "password": pw})
    token = login.get("accessToken") or (login.get("data") or {}).get("accessToken") or login.get("token")
    today = datetime.now().strftime("%Y-%m-%d")
    res = wv_hr_call(f"/me/attendance?from={today}&to={today}", token)
    sessions = res if isinstance(res, list) else (res.get("data") or res.get("items") or [])
    if not sessions:
        return 409, {"error": f"No attendance session on {today}: check in on Ejad HR first."}
    sess = next((x for x in sessions if not x.get("checkedOutAt")), sessions[-1])
    free = int(((sess.get("allocation") or {}).get("unallocated") or {}).get("seconds") or 0)
    task = wv_hr_call("/tasks/" + m.group(1), token)
    task = task.get("data", task) if isinstance(task, dict) else {}
    secs = minutes * 60
    plan = {"date": today, "task": task.get("code") or m.group(1), "minutes": minutes, "unallocatedMinutes": free // 60, "description": description}
    if secs > free:
        return 409, {"error": f"{minutes} min does not fit: only {free // 60} min of {today} is unallocated.", "plan": plan}
    if dry:
        return 200, {"ok": True, "dry": True, "plan": plan}
    wv_hr_call(f"/me/attendance/{sess['id']}/entries", token, {"type": "PROJECT_TIME", "projectId": task.get("projectId"), "taskId": m.group(1), "description": description, "durationSeconds": secs})
    return 200, {"ok": True, "dry": False, "plan": plan, "note": "Logged as a draft entry; the day is not submitted."}


def wv_review_state_file(tid):
    return REPO_ROOT / "job" / f"review-{tid}.json"


def wv_branch_head(branch):
    try:
        return subprocess.run(["git", "rev-parse", f"refs/heads/{branch}"], cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=15, creationflags=WV_NOWIN).stdout.strip()
    except Exception:
        return ""


def wv_review_info(tid, branch):
    try:
        d = json.loads(wv_review_state_file(tid).read_text(encoding="utf-8"))
    except Exception:
        return {"state": "none"}
    state = d.get("state", "none")
    if state == "running":
        try:
            started = datetime.strptime(d.get("startedAt", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - started).total_seconds() > 45 * 60:
                state = "failed"
        except ValueError:
            state = "failed"
    head = wv_branch_head(branch) if branch else ""
    return {"state": state, "findings": d.get("findings", 0), "current": (not head) or head == d.get("commit"), "cost": d.get("cost")}


def wv_review(tid, by):
    e = wv_entry(tid) or {}
    branch = e.get("branch") or ""
    row = next((r for r in wv_board() if r["id"] == tid), None)
    if not row or row["status"] != "in-review" or not branch:
        return 409, {"error": f"Ticket {tid} is not in-review with a recorded branch."}
    if wv_review_info(tid, branch)["state"] == "running":
        return 409, {"error": f"A Claude review of ticket {tid} is already running."}
    why = wv_stage_mod().incomplete_note(REPO_ROOT, tid, fresh=True)
    if why:
        return 409, {"error": why}
    try:
        kind = "review-both" if by == "both" else "review"
        with wv_stage_mod().agent_slot(REPO_ROOT, kind, tid) as available:
            if not available:
                return 409, {"error": "Not enough agent slots. Choose one reviewer or retry when capacity is available."}
            record = {"ticket": tid, "branch": branch, "commit": wv_branch_head(branch), "by": by,
                      "state": "running", "startedAt": utc_now_iso()}
            with open(REPO_ROOT / "job" / f"review-{tid}.out", "ab") as log:
                wv_review_state_file(tid).write_text(json.dumps(record), encoding="utf-8")
                cmd = ["node", str(REPO_ROOT / ".claude/scripts/review.cjs"), tid, "--by", by]
                try:
                    subprocess.Popen(cmd, cwd=str(REPO_ROOT), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     creationflags=WV_DETACH if os.name == "nt" else 0, start_new_session=(os.name != "nt"))
                except OSError:
                    record["state"] = "failed"
                    wv_review_state_file(tid).write_text(json.dumps(record), encoding="utf-8")
                    raise
    except (OSError, RuntimeError) as exc:
        return 503, {"error": str(exc)}
    return 200, {"ok": True, "started": True, "note": "Claude review started; follow it in the ticket's Logs tab."}


def wv_end(tid):
    stage = wv_stage_mod()
    if (stage.row(REPO_ROOT, tid) or {}).get("status") != "in-review":
        return 409, {"error": f"Ticket {tid} is not in-review."}
    try:
        stage.set_status(REPO_ROOT, tid, "done", note="Owner declined delivery")
    except ValueError as exc:
        return 409, {"error": str(exc)}
    return 200, {"ok": True, "note": "Ticket ended: marked done on the board. Nothing was delivered to Plane or Ejad HR."}


def wv_router_busy():
    """True when a router loop or a router cycle may be running (also when we cannot tell): never start another."""
    loops, runs = _wv_router_processes()
    return bool(loops) or runs is None or bool(runs)


def wv_worktree_of(branch):
    try:
        out = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=15, creationflags=WV_NOWIN).stdout
    except Exception:
        return None
    for block in out.split("\n\n"):
        if f"branch refs/heads/{branch}" in block:
            m = re.search(r"^worktree (.+)$", block, re.M)
            return Path(m.group(1)) if m else None
    return None


def wv_atomic_write(path, text):
    fd, tmp = tempfile.mkstemp(dir=str(Path(path).parent))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)
    try:
        wv_hub_sync(path)
    except Exception as e:
        print(f"[wv] hub sync failed: {e}", file=sys.stderr)


def wv_hub_sync(path):
    """wv-neutral-hub: the hub holds the shared models; a project's workers read the project's OWN copy of the config, opencode.json
    and agent files, so a change of models made on the dashboard is mirrored there (models only, nothing else of the project)."""
    if getattr(_WV_CTX, "root", None):
        return
    base = Path(str(_WV_BASE_ROOT)).resolve()
    try:
        rel = Path(path).resolve().relative_to(base).as_posix()
    except ValueError:
        return
    kind = "cfg" if rel == "specs/worker-fleet.config.json" else "oc" if rel == "opencode.json" else "md" if rel.startswith((".opencode/agents/", ".claude/agents/")) and rel.endswith(".md") else ""
    if not kind:
        return
    src = base / rel
    for f in wv_fleets():
        root = Path(f["root"])
        dst = root / rel
        if wv_norm_root(root) == wv_norm_root(base) or not dst.is_file():
            continue
        try:
            if kind == "cfg":
                hub, pc = json.loads(src.read_text(encoding="utf-8-sig")), json.loads(dst.read_text(encoding="utf-8-sig"))
                if hub.get("models") and pc.get("models") != hub["models"]:
                    pc["models"] = hub["models"]
                    dst.write_text(json.dumps(pc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            elif kind == "oc":
                hub, pc, ch = json.loads(src.read_text(encoding="utf-8")), json.loads(dst.read_text(encoding="utf-8")), False
                for role, v in (hub.get("agent") or {}).items():
                    if isinstance(v, dict) and v.get("model") and isinstance((pc.get("agent") or {}).get(role), dict) and pc["agent"][role].get("model") != v["model"]:
                        pc["agent"][role]["model"], ch = v["model"], True
                if ch:
                    dst.write_text(json.dumps(pc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            else:
                m = re.search(r"^model:.*$", src.read_text(encoding="utf-8"), re.M)
                text = dst.read_text(encoding="utf-8")
                if m and re.search(r"^model:.*$", text, re.M) and m.group(0) not in text:
                    dst.write_text(re.sub(r"^model:.*$", lambda _m: m.group(0), text, count=1, flags=re.M), encoding="utf-8")
        except Exception as e:
            print(f"[wv] hub sync to {f.get('name')} skipped: {e}", file=sys.stderr)


def wv_force_stop(tickets):
    """Stop the router runs (their workers end with them), then record the stop for every ticket still in-progress."""
    _wv_stop_routers()
    now = utc_now_iso()
    still = [t for t in tickets if any(r["id"] == t and r["status"] == "in-progress" for r in wv_board())]
    if not still:
        return []
    state = wv_router_state()
    for tid in still:
        entry = wv_entry(tid)
        if entry and entry.get("branch"):
            wt = wv_worktree_of(entry["branch"])
            hb = (wt / "job" / "status.json") if wt else None
            if hb and hb.exists():
                try:
                    d = json.loads(hb.read_text(encoding="utf-8-sig"))
                    d.update({"phase": "failed", "note": "stopped by the user (stop_worker): not a failed attempt", "updatedAt": now})
                    wv_atomic_write(hb, json.dumps(d, indent=2))
                except Exception as e:
                    print(f"[wv] heartbeat of {tid} not updated: {e}", file=sys.stderr)
            entry["lastPhase"] = "paused"
            entry["lastPhaseAt"] = now
        state["pendingDecisions"] = [x for x in state.get("pendingDecisions", []) if not str(x).startswith(tid + "-")]
        (REPO_ROOT / "job" / "control" / f"{tid}.json").unlink(missing_ok=True)
    wv_atomic_write(REPO_ROOT / "job" / "router-state.json", json.dumps(state, indent=2))
    board = REPO_ROOT / "specs" / "tickets" / "BOARD.md"
    text = board.read_text(encoding="utf-8")
    for tid in still:
        text = re.sub(rf"^(\|\s*{tid}\s*\|[^|]*\|\s*)in-progress(\s*\|)", lambda m: m.group(1) + "ready      " + m.group(2), text, count=1, flags=re.M)
    wv_atomic_write(board, text)
    return still


def wv_finish_pause(queued):
    """Wait for the router to stop the queued workers; whatever it did not stop is stopped here. Then stop the loop."""
    # The router's model needs 12-30 minutes per cycle, so the dashboard does not wait for it. Only a landing in
    # progress (push / MR) is given up to 2 minutes to finish, so it is never cut in the middle.
    deadline = time.time() + 120
    confirmed = True
    while time.time() < deadline and any(str(e.get("lastPhase", "")) in ("merging", "landing") for v in wv_router_state().values() if isinstance(v, list) for e in v if isinstance(e, dict) and str(e.get("ticket", "")).split("-")[0] in queued):
        time.sleep(3)
    forced = wv_force_stop(queued)
    wv_fleet_stop()
    job = REPO_ROOT / "job"
    (job / "pausing.json").unlink(missing_ok=True)
    (job / "paused.json").write_text(json.dumps({"at": utc_now_iso(), "tickets": queued, "confirmed": confirmed, "stoppedByDashboard": forced}), encoding="utf-8")



def wv_pause_all():
    job = REPO_ROOT / "job"
    if (job / "pausing.json").exists():
        return {"ok": True, "pausing": True, "note": "already pausing"}
    working = [r["id"] for r in wv_board() if r["status"] == "in-progress"]
    WV_FLEET_OFF.write_text(utc_now_iso(), encoding="utf-8")
    queued = list(working)
    (job / "pausing.json").write_text(json.dumps({"startedAt": utc_now_iso(), "tickets": queued}), encoding="utf-8")
    threading.Thread(target=wv_finish_pause, args=(queued,), daemon=True).start()
    return {"ok": True, "pausing": True, "tickets": queued}


def wv_resuming():
    """The pause being undone: pending = its tickets still waiting for a worker. Done once none is ready and the loop runs."""
    f = REPO_ROOT / "job" / "resuming.json"
    if not f.exists():
        return None
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        started = datetime.strptime(d.get("at", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - started).total_seconds()
    except Exception:
        f.unlink(missing_ok=True)
        return None
    pending = [r["id"] for r in wv_board() if r["id"] in d.get("tickets", []) and r["status"] == "ready"]
    if age > 5 * 60 or (age > 8 and not pending and wv_loop_pids()):
        f.unlink(missing_ok=True)
        return None
    return {"pending": pending}


def wv_recover_pause():
    """A restart of the dashboard must not lose a pause in progress: finish it again from job/pausing.json."""
    f = REPO_ROOT / "job" / "pausing.json"
    if not f.exists():
        return
    try:
        tickets = json.loads(f.read_text(encoding="utf-8")).get("tickets", [])
    except Exception:
        tickets = []
    threading.Thread(target=wv_finish_pause, args=(tickets,), daemon=True).start()


wv_recover_pause()


import shutil

WV_ISSUE_RE = re.compile(r"(usage limit reached|rate.?limit|quota (?:exceeded|reached)|insufficient (?:credit|balance|funds)|unauthorized|invalid api key|authentication failed|Agent not found|model not found|ProviderModelNotFound)", re.I)
# Informational Claude Code rate_limit_event lines (status allowed*) and plain git output are not provider errors.
WV_ISSUE_SKIP_RE = re.compile(r'"type"\s*:\s*"rate_limit_event".*"status"\s*:\s*"allowed|^\s*(?:\*\s+)?remotes/|^\s*(?:\*\s+)?(?:feat|fix|worker|rebase)/')
WV_ANSI_RE = re.compile(r"(?:\x1b)?\[[0-9;]*m")
WV_CLIS = {"copilot": "copilot", "kilo": "kilo", "antigravity": "agy", "codex": "codex", "claude": "claude"}
WV_TL_FILE = _CtxPath("job", "timeline.jsonl")
_wv_models_cache = [None, []]  # when the list was read (None: not yet, 0: it must be read again now), the list


WV_ISSUE_MARK = _CtxPath("job", "issue-cleared.json")
WV_CLEARS_ISSUE = ("wv_router_restart", "wv_set_model", "wv_claude_fleet", "wv_models_preset", "wv_connect_provider", "wv_disconnect_provider", "wv_refresh_models", "wv_fleet_start", "wv_set_implementer")


def wv_issue_files():
    return [_WV_BASE_ROOT / "job" / "router-loop.log"] + [Path(f) for f in sorted(glob.glob(str(REPO_ROOT / "job" / "logs" / "*.log")), key=os.path.getmtime, reverse=True)[:3]]


def wv_clear_issue():
    """Remember how far every log has been written, so earlier error lines stop counting."""
    marks = {}
    for p in wv_issue_files():
        try:
            marks[p.name] = p.stat().st_size
        except OSError:
            pass
    try:
        wv_atomic_write(WV_ISSUE_MARK, json.dumps(marks))
    except Exception:
        pass


def wv_provider_issue():
    """The newest provider error in the router and worker logs of the last 15 minutes that was written after the last provider change."""
    try:
        marks = json.loads(WV_ISSUE_MARK.read_text(encoding="utf-8"))
    except Exception:
        marks = {}
    now = time.time()
    for p in wv_issue_files():
        try:
            age, size = now - p.stat().st_mtime, p.stat().st_size
            if age > 15 * 60:
                continue
            start = marks.get(p.name, 0)
            if start > size:
                start = 0
            if start >= size:
                continue
            with open(p, "rb") as fh:
                fh.seek(max(start, size - 30000))
                lines = WV_ANSI_RE.sub("", fh.read().decode("utf-8", "ignore")).splitlines()
        except OSError:
            continue
        hits = [i for i, ln in enumerate(lines) if WV_ISSUE_RE.search(ln) and not WV_ISSUE_SKIP_RE.search(ln)]
        if not hits:
            continue
        return {"message": lines[hits[-1]].strip()[:320], "source": p.name, "ageSec": int(age)}
    return None


def wv_config_path():
    return REPO_ROOT / "specs" / "worker-fleet.config.json"


_wv_models_lock = threading.Lock()
_wv_models_generation = 0


def _wv_invalidate_models():
    """A query started before a refresh or provider change may no longer publish its results."""
    global _wv_models_generation
    with _wv_models_lock:
        _wv_models_generation += 1
        _wv_models_cache[0] = 0.0


def wv_model_list():
    """The models OpenCode offers. Asking it takes many seconds, so the last good list answers and a list older than 5 minutes is read again in
    the background. Only after a change of the providers (the time is set to 0), or without any list, does the caller wait."""
    cache_file = REPO_ROOT / "job" / "provider-models.json"
    with _wv_models_lock:
        generation = _wv_models_generation
        at, models = _wv_models_cache
        if at is None:
            try:
                models = _wv_models_cache[1] = json.loads(cache_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        if at != 0 and models:
            if at is None or time.time() - at >= 300:
                _wv_models_cache[0] = time.time()  # a failed read is tried again in 5 minutes
                threading.Thread(target=_wv_model_list_read, args=(generation, cache_file), daemon=True).start()
            return models
    return _wv_model_list_read(generation, cache_file)


def _wv_model_list_read(generation, cache_file):
    # Keep the slow CLI outside the lock so an explicit refresh never waits for a stale query.
    models = []
    for args in (["opencode", "models"], ["opencode", "models", "--standalone"]):
        try:
            out = subprocess.run(args, capture_output=True, text=True, timeout=90, shell=(os.name == "nt"), creationflags=WV_NOWIN).stdout
            models = sorted({ln.strip() for ln in out.splitlines() if "/" in ln and " " not in ln.strip() and not ln.strip().startswith(("at ", "Error"))})
        except Exception as e:
            print(f"[wv] {' '.join(args)} failed: {e}", file=sys.stderr)
            models = []
        if models:
            break
    with _wv_models_lock:
        if generation != _wv_models_generation:
            return _wv_models_cache[1]
        if models:
            _wv_models_cache[0], _wv_models_cache[1] = time.time(), models
            try:
                cache_file.write_text(json.dumps(models), encoding="utf-8")
            except OSError:
                pass
        elif not _wv_models_cache[1]:
            try:
                _wv_models_cache[1] = json.loads(cache_file.read_text(encoding="utf-8"))  # the last good list
            except (OSError, ValueError):
                pass
        return _wv_models_cache[1]


def wv_agent_file_model(role):
    try:
        m = re.search(r"^model:\s*(\S+)", (REPO_ROOT / ".opencode" / "agents" / f"{role}.md").read_text(encoding="utf-8"), re.M)
        return m.group(1) if m else ""
    except Exception:
        return ""


def wv_planner_state(cfg):
    p = (cfg.get("models") or {}).get("planner") or {}
    return {"runtime": p.get("runtime") or "claude", "claude": (p.get("claude") or {}).get("model") or "sonnet", "opencode": (p.get("opencode") or {}).get("model") or ""}


def wv_discovery_scope():
    """Keep automatic queries scoped to the hub, even on a project-specific request."""
    candidates = {*WV_CLIS, "opencode", "antigravity-cli"}
    if os.environ.get("WORKOV_RUNTIME_PREVIEW") != "1":
        return candidates
    try:
        return wv_settings_mod().runtime_discovery(_WV_BASE_ROOT, candidates)
    except (AttributeError, ImportError, OSError, ValueError, RecursionError):
        # A broken profile or an older shared tool cannot authorize discovery.
        return set()


def wv_providers():
    cfg = json.loads(wv_config_path().read_text(encoding="utf-8-sig"))
    models = cfg.get("models", {})
    roles = [{"role": r, "model": ((v.get("opencode") or {}).get("model") or ""), "claude": ((v.get("claude") or {}).get("model") or "")} for r, v in models.items() if isinstance(v, dict)]
    if not any(r["role"] == "planner" for r in roles):
        roles.append({"role": "planner", "model": wv_agent_file_model("planner"), "claude": ""})
    names = {r["role"] for r in roles}
    for f in sorted(glob.glob(str(REPO_ROOT / ".opencode" / "agents" / "*.md"))):
        n = Path(f).stem
        if n not in names and n != "planner" and not n.startswith("wv-"):
            roles.append({"role": n, "model": wv_agent_file_model(n), "claude": ""})
    scope = wv_discovery_scope()
    clis = {name: ("antigravity-cli" if name == "antigravity" else name) in scope and bool(shutil.which(exe))
            for name, exe in WV_CLIS.items()}
    return {"roles": roles, "models": wv_model_list() if "opencode" in scope else [],
            "implementer": (models.get("worker") or {}).get("delegateCli", "none"),
            "clis": clis, "harness": cfg.get("harness", ""),
            "connected": wv_connected_ids() if "opencode" in scope else [],
            "planner": wv_planner_state(cfg), "designer": wv_designer_state(cfg),
            "backup": (_WV_BASE_ROOT / "job" / "models-backup.json").exists(), **wv_claude_extra(cfg, roles, scope)}


# wv-claude-runtime: "claude (your plan)" is a provider for every agent role. A role set to Claude has models.<role>.runtime = "claude"
# and models.<role>.claude.model = <alias or id>; any other provider sets runtime = "opencode". The runtime is read by the dispatcher
# (worker), router-loop.sh (router), review.cjs (reviewer), plan.cjs / mockup.cjs (planner, designer); the sub-agents (tester, merger,
# checker, watchdog, reproducer, teammate) use their .claude/agents/<role>.md `model:` line when their parent runs on Claude.
WV_CLAUDE_MODELS = ["sonnet", "opus", "haiku", "claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2"]
WV_CLAUDE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
WV_CLAUDE_AGENT_FILES = {"planner": ["wv-planner"], "designer": ["wv-designer"], "reviewer": ["reviewer", "wv-reviewer"]}
_wv_claude_hint_cache = [0.0, {}]


def wv_role_runtime(cfg, role):
    """claude or opencode: the runtime a role runs on (planner and designer default to Claude, every other role to OpenCode)."""
    v = (cfg.get("models") or {}).get(role)
    r = (v.get("runtime") if isinstance(v, dict) else "") or ("claude" if role in ("planner", "designer") else "opencode")
    return r if r in ("claude", "gemini", "codex") else "opencode"


def wv_claude_agent_paths(role):
    d = REPO_ROOT / ".claude" / "agents"
    return [d / f"{n}.md" for n in WV_CLAUDE_AGENT_FILES.get(role, [role]) if (d / f"{n}.md").is_file()]


def wv_agent_model_line(md):
    """The value of the model: line in the front matter of an agent file, or None."""
    try:
        m = re.match(r"\A---\r?\n(.*?)\r?\n---", md.read_text(encoding="utf-8"), re.S)
        mm = re.search(r"^model:[ \t]*([^\r\n]*?)[ \t]*$", m.group(1), re.M) if m else None
        return mm.group(1) if mm else None
    except OSError:
        return None


def wv_set_agent_model_line(md, model):
    """Rewrite the model: line of an agent file (front matter only). False when the file has none."""
    text = md.read_text(encoding="utf-8")
    m = re.match(r"\A---\r?\n(.*?)\r?\n---", text, re.S)
    if not m or not re.search(r"^model:", m.group(1), re.M):
        return False
    head = re.sub(r"^model:[^\r\n]*", lambda _m: "model: " + model, m.group(1), count=1, flags=re.M)
    new = text[:m.start(1)] + head + text[m.end(1):]
    if new != text:
        wv_atomic_write(md, new)
    return True


def wv_set_claude(role, model):
    if not re.fullmatch(r"[a-z][a-z0-9-]*", str(role)) or not WV_CLAUDE_ID_RE.fullmatch(str(model)):
        return 400, {"error": "Give a role and a Claude model such as sonnet, opus, haiku or claude-sonnet-5-5."}
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    entry = (cfg.get("models") or {}).get(role)
    files = wv_claude_agent_paths(role)
    if not isinstance(entry, dict):
        if not files:
            return 404, {"error": f"No role {role} in the fleet config and no Claude agent file for it."}
        entry = cfg.setdefault("models", {}).setdefault(role, {})
    entry["runtime"] = "claude"
    entry.setdefault("claude", {})["model"] = model
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    changed = ["specs/worker-fleet.config.json"]
    for md in files:
        if wv_set_agent_model_line(md, model):
            changed.append(f".claude/agents/{md.name}")
    return 200, {"ok": True, "role": role, "model": model, "runtime": "claude", "changed": changed, "note": "Applies from the next agent start."}


def wv_claude_fleet(on, model="sonnet"):
    """Master switch: every role on Claude (a backup of the previous setup is written once) and back."""
    backup = _WV_BASE_ROOT / "job" / "claude-fleet-backup.json"
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    agents_dir = REPO_ROOT / ".claude" / "agents"
    mds = sorted(agents_dir.glob("*.md")) if agents_dir.is_dir() else []
    if on:
        if not WV_CLAUDE_ID_RE.fullmatch(str(model)):
            return 400, {"error": "Choose sonnet, opus, haiku or a Claude model id."}
        if not backup.exists():
            wv_atomic_write(backup, json.dumps({"at": utc_now_iso(), "models": cfg.get("models") or {}, "hadModels": "models" in cfg,
                                                "agents": {md.name: wv_agent_model_line(md) for md in mds if wv_agent_model_line(md) is not None}}, indent=2))
        models = cfg.setdefault("models", {})
        for role in ("planner", "designer"):
            models.setdefault(role, {})
        for v in models.values():
            if isinstance(v, dict):
                v["runtime"] = "claude"
                v.setdefault("claude", {})["model"] = model
        wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
        for md in mds:
            wv_set_agent_model_line(md, model)
        return 200, {"ok": True, "on": True, "model": model, "roles": [r for r, v in models.items() if isinstance(v, dict)], "note": "Every agent runs on your Claude plan from its next start."}
    if not backup.exists():
        return 409, {"error": "There is no saved OpenCode setup to go back to."}
    saved = json.loads(backup.read_text(encoding="utf-8"))
    if saved.get("hadModels", True):
        cfg["models"] = saved.get("models") or {}
    else:
        cfg.pop("models", None)
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    for md in mds:
        if saved.get("agents", {}).get(md.name) is not None:
            wv_set_agent_model_line(md, saved["agents"][md.name])
    backup.unlink(missing_ok=True)
    return 200, {"ok": True, "on": False, "roles": [r for r, v in (saved.get("models") or {}).items() if isinstance(v, dict)], "note": "The previous providers are back from the next agent start."}


def wv_claude_hint():
    """Signed in or not, and the plan (no email), for the Claude provider row. Cached for a minute; never raises."""
    if time.time() - _wv_claude_hint_cache[0] < 60 and _wv_claude_hint_cache[1]:
        return _wv_claude_hint_cache[1]
    try:
        a = wv_claude_account()
        h = {"loggedIn": bool(a.get("loggedIn")), "plan": a.get("plan") or "", "method": a.get("method") or ""}
    except Exception:
        h = {"loggedIn": False, "plan": "", "method": ""}
    _wv_claude_hint_cache[0], _wv_claude_hint_cache[1] = time.time(), h
    return h


def wv_claude_extra(cfg, roles, scope):
    """Adds the runtime to every role row (in place) and returns the Claude fields of /api/wv/providers."""
    models = cfg.get("models") or {}
    for r in roles:
        r["runtime"] = wv_role_runtime(cfg, r["role"])
        if r["runtime"] == "claude" and not r.get("claude"):
            r["claude"] = "sonnet"
    dicts = [k for k, v in models.items() if isinstance(v, dict)]
    gemini = wv_gemini_rows(cfg, roles) if "antigravity-cli" in scope else {"geminiModels": [], "geminiInfo": {"skipped": True}}
    codex = wv_codex_rows(cfg, roles) if "codex" in scope else {"codexModels": [], "codexInfo": {"skipped": True}, "codexRoles": []}
    return {**gemini, **codex, "claudeModels": WV_CLAUDE_MODELS if "claude" in scope else [],
            "claudeInfo": wv_claude_hint() if "claude" in scope else {"skipped": True},
            "claudeAll": bool(dicts) and all(wv_role_runtime(cfg, k) == "claude" for k in dicts),
            "claudeBackup": (_WV_BASE_ROOT / "job" / "claude-fleet-backup.json").exists()}


# wv-gemini-runtime: "gemini (Antigravity, your Google plan)" is a provider for the worker (the implementing agent), next to Claude and OpenCode.
# Gemini CLI no longer serves personal Google accounts (Google AI Pro included); its successor is Antigravity CLI (agy). A worker set to
# Gemini has models.worker.runtime = "gemini" and models.worker.gemini.model; the dispatcher (wv-dispatch.py) starts `agy --print` with
# auto-approval in the ticket's worktree. Any other provider chosen later sets the runtime back (wv_set_model / wv_set_claude).
WV_GEMINI_MODELS = ["gemini-3.8-flash-high", "gemini-3.8-flash-medium", "gemini-3.8-flash-low", "claude-sonnet-4-6", "claude-opus-4-6-thinking"]  # the last two draw on the plan's separate Claude and GPT quota
WV_GEMINI_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_wv_gemini_hint_cache = [0.0, {}]


def wv_gemini_exe():
    """Antigravity CLI (agy): on PATH, else ~/.gemini/bin. Empty when it is not installed."""
    import shutil as _sh
    p = _sh.which("agy")
    if not p:
        c = Path.home() / ".gemini" / "bin" / ("agy.exe" if os.name == "nt" else "agy")
        p = str(c) if c.is_file() else ""
    return p or ""


def wv_gemini_run(args, timeout=60):
    """Runs agy from the home folder; returns (exit code, stdout, stderr). Never raises."""
    exe = wv_gemini_exe()
    if not exe:
        return 127, "", "Antigravity CLI is not installed"
    try:
        r = subprocess.run([exe] + list(args), capture_output=True, text=True, timeout=timeout, cwd=str(Path.home()), creationflags=WV_NOWIN)
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "No answer within %d seconds" % timeout
    except OSError as ex:
        return 126, "", str(ex)[:200]


def wv_gemini_hint():
    """Installed, signed in, and the weekly quota left: `agy --print /usage` answers at once and spends no tokens, and fails when nobody is
    signed in (an API key has no quota to show). Cached for a minute; never raises."""
    if time.time() - _wv_gemini_hint_cache[0] < 60 and _wv_gemini_hint_cache[1]:
        return _wv_gemini_hint_cache[1]
    h = {"installed": bool(wv_gemini_exe()), "loggedIn": False, "method": "", "quota": []}
    if h["installed"]:
        if os.environ.get("GEMINI_API_KEY"):
            h["method"] = "api key"
        code, out, _err = wv_gemini_run(["--print", "/usage", "--output-format", "json"], 40)
        try:
            d = json.loads(out)
            groups = (((d.get("command") or {}).get("data") or {}).get("groups")) or []
            for g in groups:
                for b in g.get("buckets") or []:
                    h["quota"].append({"name": g.get("name"), "left": round(float(b.get("remaining_fraction", 0)) * 100), "resets": b.get("reset_time")})
            h["loggedIn"] = d.get("status") == "SUCCESS"
            h["method"] = h["method"] or ("google" if h["loggedIn"] else "")
        except (ValueError, TypeError, AttributeError):
            pass
        if not h["loggedIn"] and h["method"] == "api key":
            h["loggedIn"] = True
    _wv_gemini_hint_cache[0], _wv_gemini_hint_cache[1] = time.time(), h
    return h


def wv_gemini_console(note):
    """Opens Antigravity CLI in its own console window (it asks to sign in on its first start; /logout signs out)."""
    if not wv_gemini_exe():
        return 400, {"error": "Antigravity CLI (agy) is not installed: see antigravity.google/docs/cli/install"}
    if os.name != "nt":
        return 400, {"error": "Run agy in a terminal."}
    try:
        subprocess.Popen(["cmd.exe", "/k", wv_gemini_exe()], cwd=str(Path.home()), creationflags=0x00000010)  # CREATE_NEW_CONSOLE
    except OSError as ex:
        return 500, {"ok": False, "error": "Could not open Antigravity CLI: " + str(ex)[:200]}
    _wv_gemini_hint_cache[0] = 0.0
    return 200, {"ok": True, "note": note}


def wv_gemini_login(switch=False):
    if switch:
        return wv_gemini_console("In the window that opened, type /logout, then /exit, start agy again and pick the other Google account.")
    return wv_gemini_console("Sign in with Google in the window that opened, then come back: this page updates by itself.")


def wv_gemini_logout():
    return wv_gemini_console("In the window that opened, type /logout (the sign-in is kept in your system keyring, so only the CLI can clear it), then /exit.")


def wv_set_gemini(role, model):
    if role != "worker" or not WV_GEMINI_ID_RE.fullmatch(str(model)):
        return 400, {"error": "Gemini runs the worker only; give a Gemini model such as gemini-3.8-flash-high."}
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    entry = cfg.setdefault("models", {}).setdefault("worker", {})
    entry["runtime"] = "gemini"
    entry.setdefault("gemini", {})["model"] = model
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "role": role, "model": model, "runtime": "gemini", "changed": ["specs/worker-fleet.config.json"], "note": "Applies from the next agent start."}


def wv_test_gemini(model):
    if not WV_GEMINI_ID_RE.fullmatch(str(model)):
        return 400, {"error": "Choose a Gemini model such as gemini-3.8-flash-high."}
    code, out, err = wv_gemini_run(["--model", model, "--print", "reply with the single word ok"], 120)
    out = out.strip()
    return 200, {"ok": code == 0 and bool(out), "model": model, "detail": (out or err.strip() or "No output")[:300]}


def wv_gemini_rows(cfg, roles):
    """Adds the Gemini model to the worker row (in place)."""
    for r in roles:
        if r["role"] == "worker":
            r["gemini"] = (((cfg.get("models") or {}).get("worker") or {}).get("gemini") or {}).get("model") or WV_GEMINI_MODELS[0]
    return {"geminiModels": WV_GEMINI_MODELS, "geminiInfo": wv_gemini_hint()}


# wv-codex-runtime: "codex (your ChatGPT plan)" is a provider for the worker and the router, next to Claude, Gemini and OpenCode. A role
# set to Codex has models.<role>.runtime = "codex" and models.<role>.codex.model; wv-dispatch.py starts `codex exec` in the ticket's worktree and
# router-loop.sh runs a router cycle on it, both inside Codex's own sandbox. The model "default" is whatever Codex picks for the account: the names change often, so no list of them is kept here.
WV_CODEX_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
WV_CODEX_ROLES = ("worker", "router")
_wv_codex_hint_cache = [0.0, {}]


def wv_codex_home():
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def wv_codex_models(extra=()):
    """"default", then the models Codex itself lists for this account (it caches them in its own folder), then the ones already chosen."""
    out = ["default"]
    try:
        rows = json.loads((wv_codex_home() / "models_cache.json").read_text(encoding="utf-8")).get("models") or []
    except (OSError, ValueError, AttributeError):
        rows = []
    names = [r.get("slug") for r in rows if isinstance(r, dict) and r.get("visibility", "list") == "list"]
    for m in names + list(extra):
        if isinstance(m, str) and WV_CODEX_ID_RE.fullmatch(m) and m not in out:
            out.append(m)
    return out


def wv_codex_run(args, timeout=30, text=None):
    """Runs codex from the home folder; returns (exit code, stdout, stderr). Never raises."""
    import shutil as _sh
    exe = _sh.which("codex")
    if not exe:
        return 127, "", "Codex CLI is not installed"
    try:
        r = subprocess.run([exe] + list(args), capture_output=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=str(Path.home()), creationflags=WV_NOWIN,
                           **({"input": text} if text is not None else {"stdin": subprocess.DEVNULL}))
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "No answer within %d seconds" % timeout
    except OSError as ex:
        return 126, "", str(ex)[:200]


def wv_codex_hint():
    """Installed, signed in, and how (`codex login status` spends no tokens). Its text can hold a part of an API key, so only the method leaves
    this function. Cached for a minute; never raises."""
    if time.time() - _wv_codex_hint_cache[0] < 60 and _wv_codex_hint_cache[1]:
        return _wv_codex_hint_cache[1]
    code, out, err = wv_codex_run(["login", "status"])
    said = (out + err).lower()
    h = {"installed": code != 127, "loggedIn": code == 0, "method": "" if code else "api key" if "api key" in said else "chatgpt" if "chatgpt" in said else "other"}
    _wv_codex_hint_cache[0], _wv_codex_hint_cache[1] = time.time(), h
    return h


def wv_codex_login(switch=False):
    """Opens `codex login` in a console window of its own; Codex opens the browser itself."""
    import shutil as _sh
    if not _sh.which("codex"):
        return 400, {"error": "Codex CLI is not installed: run npm install -g @openai/codex, then come back."}
    if os.name != "nt":
        return 400, {"error": "Run codex login in a terminal."}
    if switch:
        wv_codex_run(["logout"])
    try:
        subprocess.Popen(["cmd.exe", "/k", "codex", "login"], cwd=str(Path.home()), creationflags=0x00000010)  # CREATE_NEW_CONSOLE
    except OSError as ex:
        return 500, {"ok": False, "error": "Could not open Codex: " + str(ex)[:200]}
    _wv_codex_hint_cache[0] = 0.0
    return 200, {"ok": True, "note": "Finish signing in with ChatGPT in your browser, then come back: this page updates by itself."}


def wv_codex_logout():
    code, _out, err = wv_codex_run(["logout"])
    _wv_codex_hint_cache[0] = 0.0
    return (200, {"ok": True, "note": "Codex is signed out on this computer."}) if code == 0 else (500, {"error": "Codex could not sign out: " + (err.strip() or "exit code " + str(code))[:200]})


def wv_set_codex(role, model):
    if role not in WV_CODEX_ROLES or not WV_CODEX_ID_RE.fullmatch(str(model)):
        return 400, {"error": "Codex runs only: " + ", ".join(WV_CODEX_ROLES) + ". Give a Codex model, or default."}
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    entry = cfg.setdefault("models", {}).setdefault(role, {})
    entry["runtime"] = "codex"
    entry.setdefault("codex", {})["model"] = model
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "role": role, "model": model, "runtime": "codex", "changed": ["specs/worker-fleet.config.json"], "note": "Applies from the next agent start."}


def wv_test_codex(model):
    """One tiny read-only prompt; the answer or Codex's own error message."""
    if not WV_CODEX_ID_RE.fullmatch(str(model)):
        return 400, {"error": "Choose a Codex model, or default."}
    args = ["exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only"] + (["-m", model] if model != "default" else []) + ["-"]
    code, out, err = wv_codex_run(args, 120, "reply with the single word ok")
    said, bad = "", ""
    for ln in out.splitlines():
        try:
            ev = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
        if item.get("type") == "agent_message":
            said = str(item.get("text") or "").strip() or said
        if ev.get("type") in ("turn.failed", "error"):
            bad = wv_codex_error(ev)
    return 200, {"ok": code == 0 and bool(said), "model": model, "detail": ((said if code == 0 else "") or bad or err.strip() or "No output")[:300]}


def wv_codex_rows(cfg, roles):
    """Adds the Codex model to the rows of the roles that can run on it (in place)."""
    chosen = []
    for r in roles:
        if r["role"] in WV_CODEX_ROLES:
            v = (cfg.get("models") or {}).get(r["role"])
            r["codex"] = ((v if isinstance(v, dict) else {}).get("codex") or {}).get("model") or "default"
            chosen.append(r["codex"])
    return {"codexModels": wv_codex_models(chosen), "codexInfo": wv_codex_hint(), "codexRoles": list(WV_CODEX_ROLES)}


def wv_set_model(role, model, reload=True):
    if not re.fullmatch(r"[a-z][a-z0-9-]*", str(role)) or not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:/-]+", str(model)):
        return 400, {"error": "Give a role and a model like provider/model."}
    known = wv_model_list()
    if known and model not in known:
        return 400, {"error": f"{model} is not in the list from opencode models."}
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    entry = (cfg.get("models") or {}).get(role)
    if role == "planner" and not isinstance(entry, dict):
        entry = cfg.setdefault("models", {}).setdefault("planner", {})
    has_file = (REPO_ROOT / ".opencode" / "agents" / f"{role}.md").exists()
    if not isinstance(entry, dict) and not has_file:
        return 404, {"error": f"No role {role} in the fleet config or the agent files."}
    changed = []
    if isinstance(entry, dict):
        entry.setdefault("opencode", {})["model"] = model
        entry["runtime"] = "opencode"  # wv-claude-runtime
        wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
        changed.append("specs/worker-fleet.config.json")
    oc = REPO_ROOT / "opencode.json"
    if oc.exists():
        data = json.loads(oc.read_text(encoding="utf-8"))
        if isinstance(data.get("agent", {}).get(role), dict):
            data["agent"][role]["model"] = model
            wv_atomic_write(oc, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            changed.append("opencode.json")
    md = REPO_ROOT / ".opencode" / "agents" / f"{role}.md"
    if md.exists():
        text = md.read_text(encoding="utf-8")
        head, sep, rest = text.partition("\n---\n")
        if sep and re.search(r"^model:.*$", head, re.M):
            wv_atomic_write(md, re.sub(r"^model:.*$", lambda m: f"model: {model}", head, count=1, flags=re.M) + sep + rest)
            changed.append(f".opencode/agents/{role}.md")
    if reload:
        wv_opencode_reload()
    return 200, {"ok": True, "role": role, "model": model, "changed": changed, "note": "Applies from the next agent start."}


def wv_set_implementer(cli):
    if cli != "none" and cli not in WV_CLIS:
        return 400, {"error": "Choose none, copilot, kilo, antigravity or codex."}
    if cli != "none" and not shutil.which(WV_CLIS[cli]):
        return 409, {"error": f"{cli} is not installed on this computer (command {WV_CLIS[cli]} not found)."}
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    cfg.setdefault("models", {}).setdefault("worker", {})["delegateCli"] = cli
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "implementer": cli, "note": "Applies from the next worker."}


def wv_stage_of(row, entries, pending, reviewing):
    st = row["status"]
    if st == "specifying":
        return {"writing": "plan (writing)", "needs you": "waiting: your answer", "waiting for a writer": "plan (no writer yet)"}.get(wv_writer_state(str(REPO_ROOT), row["id"]), "plan")
    if st == "draft":
        return "waiting: your approval"
    if st == "ready":
        return "queued"
    if st == "in-progress":
        ph = str((entries.get(row["id"]) or {}).get("lastPhase") or "building")
        return "build" if ph in ("building", "dispatched", "implementing", "dispatching") else ph
    if st == "blocked":
        return "waiting: your answer" if row["id"] in pending else "blocked"
    if st == "in-review":
        return "final review" if row["id"] in reviewing else "waiting: review or delivery"
    return st


def _wv_timeline_sample_one(last):
    state = wv_router_state()
    entries = {}
    for v in state.values():
        if isinstance(v, list):
            for e in v:
                if isinstance(e, dict) and e.get("ticket"):
                    entries[str(e["ticket"]).split("-")[0]] = e
    pending = {str(x).split("-")[0] for x in state.get("pendingDecisions", []) or []}
    reviewing = set()
    for f in glob.glob(str(REPO_ROOT / "job" / "review-*.json")):
        try:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
            if d.get("state") == "running":
                reviewing.add(str(d.get("ticket", "")).split("-")[0])
        except Exception:
            pass
    paused = (REPO_ROOT / "job" / "paused.json").exists()
    lines = []
    for row in wv_board():
        stage = wv_stage_of(row, entries, pending, reviewing)
        if paused and stage in ("queued", "build"):
            stage = "paused"
        if last.get(row["id"]) != stage:
            last[row["id"]] = stage
            lines.append(json.dumps({"ts": utc_now_iso(), "ticket": row["id"], "stage": stage}))
    if lines:
        with open(WV_TL_FILE, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


def wv_timeline_sample(lasts):
    """Record every registered project into its own job/timeline.jsonl (the sample code runs under that project's context)."""
    for f in wv_fleets():
        root = f["root"]
        _WV_CTX.root = None if wv_norm_root(root) == wv_norm_root(_WV_BASE_ROOT) else root
        try:
            last = lasts.setdefault(wv_norm_root(root), {})
            if not last:
                try:
                    for ln in WV_TL_FILE.read_text(encoding="utf-8").splitlines():
                        d = json.loads(ln)
                        last[d["ticket"]] = d["stage"]
                except Exception:
                    pass
            _wv_timeline_sample_one(last)
        except Exception as e:
            print(f"[wv] timeline sample failed for {f['name']}: {e}", file=sys.stderr)
        finally:
            _WV_CTX.root = None


def wv_timeline_loop():
    lasts_all = {}
    last = {}
    try:
        for ln in WV_TL_FILE.read_text(encoding="utf-8").splitlines():
            d = json.loads(ln)
            last[d["ticket"]] = d["stage"]
    except Exception:
        pass
    while True:
        try:
            wv_timeline_sample(lasts_all)
        except Exception as e:
            print(f"[wv] timeline sample failed: {e}", file=sys.stderr)
        time.sleep(10)


threading.Thread(target=wv_timeline_loop, daemon=True).start()


def _wv_timeline_one():
    events = {}
    try:
        for ln in WV_TL_FILE.read_text(encoding="utf-8").splitlines():
            d = json.loads(ln)
            events.setdefault(d["ticket"], []).append((datetime.strptime(d["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc), d["stage"]))
    except Exception:
        pass
    titles = {r["id"]: r["title"] for r in wv_board()}
    now = datetime.now(timezone.utc)
    out = []
    for tid, evs in events.items():
        segs = []
        for i, (ts, stage) in enumerate(evs):
            end = evs[i + 1][0] if i + 1 < len(evs) else now
            sec = max(0, int((end - ts).total_seconds()))
            if segs and segs[-1]["stage"] == stage:
                segs[-1]["sec"] += sec
            else:
                segs.append({"stage": stage, "sec": sec, "at": ts.strftime("%H:%M")})
        if segs and segs[-1]["stage"] == "done":
            segs[-1]["sec"] = 0
        out.append({"id": tid, "title": titles.get(tid, ""), "since": evs[0][0].isoformat(), "segments": segs})
    return {"tickets": sorted(out, key=lambda t: t["since"], reverse=True), "note": "Recorded from the moment this dashboard version started; earlier history is not available."}


WV_FREE = {
    "router": "opencode/glm-5.3-flash-free", "tester": "opencode/glm-5.3-flash-free", "merger": "opencode/glm-5.3-flash-free",
    "checker": "opencode/glm-5.3-flash-free", "watchdog": "opencode/glm-5.3-flash-free",
    "worker": "opencode/deepseek-v4.1-flash-free", "teammate": "opencode/deepseek-v4.1-flash-free", "reproducer": "opencode/deepseek-v4.1-flash-free",
    "reviewer": "opencode/minimax-m3.1-flash-free",
}


def wv_opencode_reload():
    try:
        subprocess.run(["opencode", "reload"], capture_output=True, timeout=30, shell=(os.name == "nt"), creationflags=WV_NOWIN)
    except Exception:
        pass


def wv_connected():
    try:
        out = subprocess.run(["opencode", "auth", "list"], capture_output=True, text=True, timeout=30, shell=(os.name == "nt"), creationflags=WV_NOWIN).stdout
    except Exception:
        return []
    names = []
    for ln in WV_ANSI_RE.sub("", out).splitlines():
        ln = ln.strip()
        if ln:
            names.append(re.split(r"\s{2,}", ln)[0])
    return names


def wv_models_preset(preset):
    backup = _WV_BASE_ROOT / "job" / "models-backup.json"
    cfg = json.loads(wv_config_path().read_text(encoding="utf-8-sig"))
    cur = {r: ((v.get("opencode") or {}).get("model") or "") for r, v in cfg.get("models", {}).items() if isinstance(v, dict)}
    known = wv_model_list()
    if preset == "free":
        mapping = {r: m for r, m in WV_FREE.items() if r in cur and (not known or m in known)}
        if not mapping:
            return 409, {"error": "None of the free models are available from opencode models."}
        if not backup.exists():
            backup.write_text(json.dumps(cur), encoding="utf-8")
    elif preset == "restore":
        if not backup.exists():
            return 409, {"error": "There is no saved set of models to restore."}
        mapping = {r: m for r, m in json.loads(backup.read_text(encoding="utf-8")).items() if r in cur and m}
    else:
        return 400, {"error": "preset must be free or restore"}
    done = []
    for role, model in mapping.items():
        code, _res = wv_set_model(role, model, reload=False)
        if code == 200:
            done.append(role)
    wv_opencode_reload()
    if preset == "restore":
        backup.unlink(missing_ok=True)
    return 200, {"ok": True, "preset": preset, "roles": done, "note": "Applies from the next agent start."}


def wv_auth_path():
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "opencode" / "auth.json"


def wv_global_config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "opencode" / "opencode.jsonc"


def wv_read_global_config():
    """The global OpenCode config as a dict. A file with comments is refused rather than rewritten without them."""
    p = wv_global_config_path()
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def wv_write_global_config(data):
    p = wv_global_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    wv_atomic_write(p, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def wv_set_provider_key(data, provider, key):
    data.setdefault("provider", {}).setdefault(provider, {}).setdefault("options", {})["apiKey"] = key


def wv_connect_provider(provider, key):
    provider, key = str(provider or "").strip(), str(key or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9._-]{1,40}", provider):
        return 400, {"error": "Give a provider id such as openrouter, anthropic, openai, google or kilo."}
    if not re.fullmatch(r"\S{8,600}", key):
        return 400, {"error": "The key looks wrong: 8 to 600 characters, no spaces."}
    try:
        cfg = wv_read_global_config()
    except Exception:
        return 500, {"error": "OpenCode's global config has comments or is unreadable; not touching it. Add the key there by hand."}
    wv_set_provider_key(cfg, provider, key)
    wv_write_global_config(cfg)
    _wv_invalidate_models()
    wv_opencode_reload()
    return 200, {"ok": True, "provider": provider, "models": len([m for m in wv_model_list() if m.startswith(provider + "/")])}


def wv_disconnect_provider(provider):
    provider = str(provider or "").strip()
    try:
        cfg = wv_read_global_config()
    except Exception:
        return 500, {"error": "OpenCode's global config has comments or is unreadable; not touching it."}
    opts = (((cfg.get("provider") or {}).get(provider) or {}).get("options") or {})
    if "apiKey" not in opts:
        return 404, {"error": f"{provider} was not connected from this dashboard. OpenCode's own sign-ins are removed with opencode auth logout."}
    del opts["apiKey"]
    if not opts:
        cfg["provider"][provider].pop("options", None)
    if not cfg["provider"][provider]:
        del cfg["provider"][provider]
    wv_write_global_config(cfg)
    _wv_invalidate_models()
    wv_opencode_reload()
    return 200, {"ok": True, "provider": provider}


def wv_test_model(model):
    if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:/-]+", str(model or "")):
        return 400, {"error": "Give a model like provider/model."}
    try:
        r = subprocess.run(["opencode", "run", "-m", model, "reply with the single word ok"], capture_output=True, text=True, timeout=90, shell=(os.name == "nt"), creationflags=WV_NOWIN, cwd=str(REPO_ROOT))
    except subprocess.TimeoutExpired:
        return 200, {"ok": False, "model": model, "detail": "No answer within 90 seconds."}
    out = WV_ANSI_RE.sub("", (r.stdout or "") + (r.stderr or "")).strip().splitlines()
    err = [ln for ln in out if "Error" in ln]
    return 200, {"ok": not err and bool(out), "model": model, "detail": (err[-1] if err else (out[-1] if out else "No output"))[:300]}


WV_KEY_URLS = {
    "openrouter": "https://openrouter.ai/keys", "anthropic": "https://console.anthropic.com/settings/keys",
    "openai": "https://platform.openai.com/api-keys", "google": "https://aistudio.google.com/apikey",
    "groq": "https://console.groq.com/keys", "deepseek": "https://platform.deepseek.com/api_keys",
    "mistral": "https://console.mistral.ai/api-keys", "xai": "https://console.x.ai",
    "togetherai": "https://api.together.ai/settings/api-keys", "cerebras": "https://cloud.cerebras.ai",
    "fireworks-ai": "https://fireworks.ai/account/api-keys", "perplexity": "https://www.perplexity.ai/settings/api",
    "nvidia": "https://build.nvidia.com/settings/api-keys", "huggingface": "https://huggingface.co/settings/tokens",
    "cohere": "https://dashboard.cohere.com/api-keys", "kilo": "https://app.kilo.ai",
    "opencode": "https://opencode.ai/auth", "opencode-go": "https://opencode.ai/auth",
    "zai": "https://z.ai/manage-apikey/apikey-list", "moonshotai": "https://platform.moonshot.ai/console/api-keys",
}
WV_POPULAR = ("openrouter", "anthropic", "openai", "google", "opencode", "opencode-go", "kilo", "groq", "deepseek", "mistral", "xai",
                "togetherai", "cerebras", "fireworks-ai", "perplexity", "nvidia", "huggingface", "cohere", "zai", "moonshotai")


def wv_connected_ids():
    """Report existing connections without migrating credentials or reloading a provider."""
    ids = set()
    try:
        ids |= {k for k, v in (wv_read_global_config().get("provider") or {}).items() if ((v or {}).get("options") or {}).get("apiKey")}
    except Exception:
        pass
    try:
        ids |= set(json.loads(wv_auth_path().read_text(encoding="utf-8-sig")).keys())
    except Exception:
        pass
    return sorted(ids) or wv_connected()


def wv_catalog(refresh=False):
    """-> (providers, stale). The catalog is public data from models.dev; nothing about this project is sent."""
    cache = _WV_BASE_ROOT / "job" / "provider-catalog-v3.json"
    old = None
    try:
        if cache.exists():
            old = json.loads(cache.read_text(encoding="utf-8"))
            if not refresh and time.time() - cache.stat().st_mtime < 86400:
                return old, False
    except Exception:
        old = None
    try:
        import urllib.request
        req = urllib.request.Request("https://models.dev/api.json", headers={"user-agent": "wv-fleet-dashboard/1.0"})
        raw = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except Exception:
        return (old or []), True
    out = []
    for pid, p in raw.items():
        if not isinstance(p, dict):
            continue
        ms = p.get("models") or {}
        env = [e for e in (p.get("env") or []) if isinstance(e, str)]
        free = sum(1 for m in ms.values() if isinstance(m, dict) and (m.get("cost") or {}).get("input") == 0)
        out.append({"id": pid, "name": p.get("name") or pid, "doc": p.get("doc") or "", "keyUrl": WV_KEY_URLS.get(pid, ""),
                    "models": len(ms), "free": free, "popular": pid in WV_POPULAR, "env": env[:6],
                    **wv_connect_info(pid, env), **wv_provider_facts(p, ms)})
    try:
        wv_atomic_write(cache, json.dumps(out))
    except Exception:
        pass
    return out, False


def wv_set_planner(choice):
    choice = str(choice or "")
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    entry = cfg.setdefault("models", {}).setdefault("planner", {})
    if choice in ("claude:sonnet", "claude:opus", "claude:haiku"):
        entry["runtime"] = "claude"
        entry.setdefault("claude", {})["model"] = choice.split(":")[1]
    elif re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:/-]+", choice):
        known = wv_model_list()
        if known and choice not in known:
            return 400, {"error": f"{choice} is not in the list from opencode models."}
        entry["runtime"] = "opencode"
        entry.setdefault("opencode", {})["model"] = choice
    else:
        return 400, {"error": "Choose claude:sonnet, claude:opus, claude:haiku or a model like provider/model."}
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "planner": choice, "note": "Applies to the next ticket plan."}


WV_LOGIN_ONLY = ("github-copilot",)
WV_LOGIN_ALSO = ("anthropic", "openai")
WV_ENV_ALIAS = ("google", "zenifra")


def wv_connect_info(pid, env):
    if pid in WV_LOGIN_ONLY:
        return {"method": "login", "alsoLogin": False}
    if len(env) > 1 and pid not in WV_ENV_ALIAS:
        return {"method": "env", "alsoLogin": False}
    return {"method": "key", "alsoLogin": pid in WV_LOGIN_ALSO}


def wv_provider_facts(p, ms):
    rows = [m for m in ms.values() if isinstance(m, dict)]
    paid = [m["cost"]["input"] for m in rows if isinstance(m.get("cost"), dict) and isinstance(m["cost"].get("input"), (int, float)) and m["cost"]["input"] > 0]
    ctx = [(m.get("limit") or {}).get("context") or 0 for m in rows]
    sample = sorted(((m.get("id") or k, (m.get("cost") or {}).get("input") == 0) for k, m in ms.items() if isinstance(m, dict)), key=lambda t: (not t[1], t[0]))[:5]
    return {
        "priceMin": min(paid) if paid else None, "priceMax": max(paid) if paid else None, "ctxMax": max(ctx) if ctx else 0,
        "tools": sum(1 for m in rows if m.get("tool_call")), "reasoning": sum(1 for m in rows if m.get("reasoning")),
        "vision": sum(1 for m in rows if "image" in ((m.get("modalities") or {}).get("input") or [])),
        "api": p.get("api") or "", "sdk": p.get("npm") or "", "sample": [{"id": i, "free": f} for i, f in sample],
    }


def wv_logo(pid):
    """SVG bytes of a provider's logo, cached under job/provider-logos/. models.dev answers an unknown id with a generic
    placeholder; that placeholder is recognised and treated as no logo."""
    pid = "anthropic" if pid == "claude" else pid
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,60}", str(pid or "")):
        return None
    d = _WV_BASE_ROOT / "job" / "provider-logos"
    f, miss, dflt = d / (pid + ".svg"), d / (pid + ".none"), d / "_default.svg"
    if f.exists():
        return f.read_bytes()
    if miss.exists() and time.time() - miss.stat().st_mtime < 7 * 86400:
        return None
    import urllib.request

    def get(name):
        req = urllib.request.Request("https://models.dev/logos/" + name + ".svg", headers={"user-agent": "wv-fleet-dashboard/1.0"})
        return urllib.request.urlopen(req, timeout=15).read()
    try:
        d.mkdir(parents=True, exist_ok=True)
        if not dflt.exists():
            dflt.write_bytes(get("zzz-no-such-provider"))
        data = get(pid)
        if data == dflt.read_bytes() or b"<svg" not in data[:2000].lower():
            miss.write_text("")
            return None
        f.write_bytes(data)
        return data
    except Exception:
        return None


WV_ROUTER_STUCK_SEC = 12 * 60
WV_ROUTER_WD = _CtxPath("job", "router-watchdog.json")
WV_JSONISH_RE = re.compile(r'^\s*[\[\]{},]|^\s*"[^"]+"\s*:|^\s*$')


def wv_router_status():
    log = _WV_BASE_ROOT / "job" / "router-loop.log"
    now = time.time()
    loops, runs = _wv_router_display()
    silent, lines = None, []
    try:
        st = log.stat()
        silent = int(now - st.st_mtime)
        with open(log, "rb") as fh:
            fh.seek(max(0, st.st_size - 40000))
            raw = WV_ANSI_RE.sub("", fh.read().decode("utf-8", "ignore")).splitlines()
        lines = [ln.rstrip()[:240] for ln in raw if not WV_JSONISH_RE.search(ln)][-14:]
    except OSError:
        pass
    session = ""
    try:
        m = re.findall(r"router session: (\S+)", WV_ANSI_RE.sub("", log.read_text(encoding="utf-8", errors="ignore")[-200000:]))
        session = m[-1] if m else ""
    except OSError:
        pass
    try:
        cfg = json.loads(wv_config_path().read_text(encoding="utf-8-sig"))
        rt = wv_role_runtime(cfg, "router")
        model = (((cfg.get("models") or {}).get("router") or {}).get(rt) or {}).get("model", "")
        model = model if rt == "opencode" else (rt + " " + (model or "default"))
    except Exception:
        model = ""
    issue = wv_provider_issue()
    wanted = wv_wanted()
    if WV_FLEET_OFF.exists():
        state, text = "off", "The fleet is switched off."
    elif issue:
        state, text = "error", "The provider is failing: " + issue["message"][:140]
    elif runs:
        if silent is not None and silent < 180:
            state, text = "working", "A router cycle is running."
        elif silent is not None and silent < WV_ROUTER_STUCK_SEC:
            state, text = "slow", "The router has been silent for " + str(silent // 60) + " min. It may be waiting on a slow model."
        else:
            state, text = "stuck", "The router has been silent for " + str((silent or 0) // 60) + " min: it looks stuck. Restart it."
    elif loops:
        state, text = "waiting", "Between cycles. The next one starts within about 90 seconds."
    elif wanted:
        state, text = "stopped", "Tickets are waiting but no router is running. The dashboard starts it within 30 seconds, or restart it now."
    else:
        state, text = "idle", "Nothing needs the router right now."
    try:
        wd = json.loads(WV_ROUTER_WD.read_text(encoding="utf-8"))
    except Exception:
        wd = None
    try:
        pend = REPO_ROOT / "job" / "control" / "_dispatch.json"
        if pend.exists() and state in ("working", "waiting", "slow", "stopped"):
            text = "Dispatch requested " + str(int(now - pend.stat().st_mtime)) + " s ago: the router starts a cycle within seconds. " + text
    except OSError:
        pass
    return {"state": state, "text": text, "model": model, "session": session, "silentSec": silent, "loopRunning": bool(loops),
            "runActive": bool(runs), "lines": lines, "lastRestart": wd, "stuckAfterMin": WV_ROUTER_STUCK_SEC // 60}


def wv_router_restart(reason="manual"):
    _wv_stop_routers()
    (_WV_BASE_ROOT / "job" / "router-loop.pid").unlink(missing_ok=True)
    time.sleep(2)
    res = wv_fleet_start()
    try:
        wv_atomic_write(WV_ROUTER_WD, json.dumps({"at": utc_now_iso(), "reason": reason}))
    except Exception:
        pass
    return 200, {"ok": True, "note": "Router restarted with a fresh session. Workers keep running.", "start": res.get("note")}


def wv_router_watchdog():
    time.sleep(90)
    while True:
        try:
            if not WV_FLEET_OFF.exists() and wv_wanted():
                st = wv_router_status()
                last = (st.get("lastRestart") or {}).get("at", "")
                recent = False
                if last:
                    try:
                        recent = time.time() - datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp() < 20 * 60
                    except ValueError:
                        recent = False
                if st["state"] == "stuck" and not recent:
                    wv_router_restart("automatic: the router was silent for " + str((st["silentSec"] or 0) // 60) + " minutes")
                    print("[wv] router watchdog restarted a stuck router", file=sys.stderr)
        except Exception as e:
            print(f"[wv] router watchdog failed: {e}", file=sys.stderr)
        time.sleep(60)


threading.Thread(target=wv_router_watchdog, daemon=True).start()


_wv_claude_cache = [0.0, {"loggedIn": False, "method": ""}]


def wv_claude_status():
    """Whether Claude Code is signed in on this computer. Only the yes/no and the method leave this function."""
    if time.time() - _wv_claude_cache[0] < 60:
        return _wv_claude_cache[1]
    st = {"loggedIn": False, "method": ""}
    try:
        r = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, timeout=20, shell=(os.name == "nt"), creationflags=WV_NOWIN)
        d = json.loads(r.stdout)
        st = {"loggedIn": bool(d.get("loggedIn")), "method": str(d.get("authMethod") or "")}
    except Exception:
        pass
    _wv_claude_cache[0], _wv_claude_cache[1] = time.time(), st
    return st


def wv_claude_entry():
    st = wv_claude_status()
    return {"id": "claude", "name": "Claude (your plan)", "doc": "https://claude.com/claude-code", "keyUrl": "", "models": 3, "free": 0,
            "popular": True, "env": [], "method": "plan", "alsoLogin": False, "priceMin": None, "priceMax": None, "ctxMax": 0,
            "tools": 3, "reasoning": 3, "vision": 3, "api": "", "sdk": "Claude Code (" + (st["method"] or "not signed in") + ")",
            "sample": [{"id": "sonnet", "free": False}, {"id": "opus", "free": False}, {"id": "haiku", "free": False}], "claudeLoggedIn": st["loggedIn"]}


def wv_test_claude(model):
    if not WV_CLAUDE_ID_RE.fullmatch(str(model)):
        return 400, {"error": "Choose sonnet, opus, haiku or a Claude model id."}
    try:
        r = subprocess.run(["claude", "-p", "reply with the single word ok", "--model", model, "--output-format", "text"], capture_output=True, text=True, timeout=120, shell=(os.name == "nt"), creationflags=WV_NOWIN, cwd=str(REPO_ROOT))
    except subprocess.TimeoutExpired:
        return 200, {"ok": False, "model": model, "detail": "No answer within 120 seconds."}
    out = (r.stdout or "").strip()
    return 200, {"ok": r.returncode == 0 and bool(out), "model": model, "detail": (out or (r.stderr or "No output").strip())[:300]}


def wv_designer_state(cfg):
    p = (cfg.get("models") or {}).get("designer") or {}
    return {"runtime": p.get("runtime") or "claude", "claude": (p.get("claude") or {}).get("model") or "sonnet", "opencode": (p.get("opencode") or {}).get("model") or ""}


def wv_set_designer(choice):
    choice = str(choice or "")
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    entry = cfg.setdefault("models", {}).setdefault("designer", {})
    if choice in ("claude:sonnet", "claude:opus", "claude:haiku"):
        entry["runtime"] = "claude"
        entry.setdefault("claude", {})["model"] = choice.split(":")[1]
    elif re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:/-]+", choice):
        known = wv_model_list()
        if known and choice not in known:
            return 400, {"error": f"{choice} is not in the list from opencode models."}
        entry["runtime"] = "opencode"
        entry.setdefault("opencode", {})["model"] = choice
    else:
        return 400, {"error": "Choose claude:sonnet, claude:opus, claude:haiku or a model like provider/model."}
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "designer": choice, "note": "Applies to the next mockup."}


def wv_claude_account():
    try:
        r = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, timeout=20, shell=(os.name == "nt"), creationflags=WV_NOWIN)
        d = json.loads(r.stdout)
        return {"loggedIn": bool(d.get("loggedIn")), "email": d.get("email", ""), "org": d.get("orgName", ""), "plan": d.get("subscriptionType") or d.get("planTier") or "",
                "method": d.get("authMethod", ""), "expiresAt": d.get("loginExpiresAt", "")}
    except Exception:
        return {"loggedIn": False, "email": "", "org": "", "plan": "", "method": "", "expiresAt": ""}


_wv_usage = {"at": 0.0, "data": None, "busy": False}


def wv_usage_compute():
    """Token counts from Claude Code's session logs (never their text). Approximate: a message counts once."""
    root = Path.home() / ".claude" / "projects"
    now = time.time()
    cut7, cut5 = now - 7 * 86400, now - 5 * 3600
    today = datetime.fromtimestamp(now).date()
    win = {"last5h": [0, 0, 0, 0], "today": [0, 0, 0, 0], "last7d": [0, 0, 0, 0]}
    per_model, seen, files = {}, set(), 0
    for f in root.rglob("*.jsonl"):
        try:
            if f.stat().st_mtime < cut7:
                continue
        except OSError:
            continue
        files += 1
        try:
            with open(f, "r", encoding="utf-8", errors="ignore") as fh:
                for ln in fh:
                    if '"output_tokens"' not in ln:
                        continue
                    try:
                        o = json.loads(ln)
                    except ValueError:
                        continue
                    m = o.get("message") if isinstance(o, dict) else None
                    u = m.get("usage") if isinstance(m, dict) else None
                    if not isinstance(u, dict):
                        continue
                    key = (m.get("id"), o.get("requestId"))
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        ts = datetime.strptime(str(o.get("timestamp", ""))[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        continue
                    if ts < cut7:
                        continue
                    v = [int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0), int(u.get("cache_creation_input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0)]
                    names = ["last7d"] + (["last5h"] if ts >= cut5 else []) + (["today"] if datetime.fromtimestamp(ts).date() == today else [])
                    for n in names:
                        for i in range(4):
                            win[n][i] += v[i]
                    mod = str(m.get("model") or "?")
                    if mod.startswith("<"):
                        continue
                    pm = per_model.setdefault(mod, [0, 0, 0, 0])
                    for i in range(4):
                        pm[i] += v[i]
        except OSError:
            continue
    keys = ("input", "output", "cacheWrite", "cacheRead")
    return {"at": utc_now_iso(), "files": files, "windows": {n: dict(zip(keys, v)) for n, v in win.items()},
            "models": sorted(({"model": k, **dict(zip(keys, v))} for k, v in per_model.items()), key=lambda r: -(r["input"] + r["output"] + r["cacheWrite"])), "measured": True}


def wv_usage_refresh():
    if _wv_usage["busy"]:
        return
    _wv_usage["busy"] = True

    def work():
        try:
            _wv_usage["data"] = wv_usage_compute()
            _wv_usage["at"] = time.time()
        except Exception as e:
            print(f"[wv] claude usage failed: {e}", file=sys.stderr)
        finally:
            _wv_usage["busy"] = False
    threading.Thread(target=work, daemon=True).start()


def wv_claude_info():
    if time.time() - _wv_usage["at"] > 180:
        wv_usage_refresh()
    return {"account": wv_claude_account(), "usage": _wv_usage["data"], "computing": _wv_usage["busy"]}


def wv_claude_login(email):
    cmd = ["claude", "auth", "login", "--claudeai"]
    email = str(email or "").strip()
    if email:
        if not re.fullmatch(r"[A-Za-z0-9._+-]{1,64}@[A-Za-z0-9.-]{1,120}", email):
            return 400, {"error": "That does not look like an email address."}
        cmd += ["--email", email]
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=(os.name == "nt"), creationflags=WV_DETACH if os.name == "nt" else 0)
    _wv_claude_cache[0] = 0.0
    return 200, {"ok": True, "note": "A browser window is opening on this computer. Finish the sign-in there; this page updates when you are done."}


def wv_session_model(raw):
    """provider/model from OpenCode's session model field (JSON or plain text)."""
    if not raw:
        return ""
    try:
        d = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return str(raw)
    if isinstance(d, dict):
        mid, prov = str(d.get("id") or ""), str(d.get("providerID") or "")
        return (prov + "/" + mid) if prov and not mid.startswith(prov + "/") else mid
    return str(d)


def wv_claude_role_label(cfg, role):
    p = (cfg.get("models") or {}).get(role) or {}
    if p.get("runtime") == "opencode" and (p.get("opencode") or {}).get("model"):
        return p["opencode"]["model"]
    return "Claude " + ((p.get("claude") or {}).get("model") or "sonnet") + " (your plan)"


def wv_agent_models():
    out = {"tickets": {}, "router": None, "planner": "", "designer": ""}
    try:
        cfg = json.loads(wv_config_path().read_text(encoding="utf-8-sig"))
        out["planner"], out["designer"] = wv_claude_role_label(cfg, "planner"), wv_claude_role_label(cfg, "designer")
    except Exception:
        pass
    db = wv_opencode_db()
    if not db:
        return out
    try:
        con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True, timeout=2)
    except Exception:
        return out
    try:
        now = time.time()
        rows = con.execute("SELECT id, parent_id, title, agent, model, time_updated, directory FROM session_v2 WHERE time_updated >= ? ORDER BY time_updated DESC", (int((now - 6 * 3600) * 1000),)).fetchall()
        by_id = {r[0]: r for r in rows}

        def ticket_of(r, depth=0):
            m = re.search(r"(?:ticket|dispatch)\s+#?0*(\d+)", r[2] or "", re.I)
            if m:
                return m.group(1).zfill(3)
            if r[1] and depth < 4:
                parent = by_id.get(r[1]) or con.execute("SELECT id, parent_id, title, agent, model, time_updated, directory FROM session_v2 WHERE id = ?", (r[1],)).fetchone()
                return ticket_of(parent, depth + 1) if parent else None
            return None
        for r in rows:
            if not (_wv_under(r[6], REPO_ROOT) or wv_in_neutral(r[6])):
                continue
            agent, model, ago = r[3] or "agent", wv_session_model(r[4]), int(now - (r[5] or 0) / 1000)
            if not model:
                row = con.execute("SELECT data FROM session_message WHERE session_id = ? AND type = 'assistant' ORDER BY time_created DESC LIMIT 1", (r[0],)).fetchone()
                try:
                    model = wv_session_model(json.loads(row[0]).get("model")) if row else ""
                except ValueError:
                    model = ""
            if agent == "router" and not r[1]:
                if out["router"] is None:
                    out["router"] = {"model": model, "agoSec": ago}
                continue
            t = ticket_of(r)
            if t:
                out["tickets"].setdefault(t, {}).setdefault(agent, {"agent": agent, "model": model, "agoSec": ago})
        out["tickets"] = {t: sorted(v.values(), key=lambda x: x["agoSec"]) for t, v in out["tickets"].items()}
    except Exception as e:
        print(f"[wv] agent models failed: {e}", file=sys.stderr)
    finally:
        con.close()
    return out


def wv_board_sync_once():
    """Flip ready -> in-progress for tickets that have a live worker. Returns the ids flipped."""
    try:
        ledger = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
    except Exception:
        return []
    listed = {str(d.get("ticket", "")).split("-", 1)[0] for d in (ledger.get("dispatched") or []) if isinstance(d, dict)}
    rows = [r for r in wv_board() if r["status"] == "ready" and r["id"] in listed]
    if not rows:
        return []
    live = {t for t, agents in wv_agent_models().get("tickets", {}).items() if any(a["agent"] == "worker" and a["agoSec"] < 240 for a in agents)}
    todo = [r["id"] for r in rows if r["id"] in live]
    if not todo:
        return []
    board = REPO_ROOT / "specs" / "tickets" / "BOARD.md"
    with _board_lock:
        text = board.read_text(encoding="utf-8")
        for n in todo:
            text = re.sub(r"^(\|\s*" + n + r"\s*\|[^|]*\|\s*)ready(\s*)\|", lambda m: m.group(1) + "in-progress" + (" " * max(0, len(m.group(2)) - 6)) + ("" if len(m.group(2)) > 6 else " ") + "|", text, count=1, flags=re.M)
        write_board_atomic(board, text)
    for n in todo:
        tdir = resolve_ticket_dir(n)
        rdp = tdir / "rd.md" if tdir else None
        if rdp and rdp.is_file():
            try:
                t = rdp.read_text(encoding="utf-8")
                nt = re.sub(r"^(\*\*Status:\*\*\s*)ready\b", r"\1in-progress", t, count=1, flags=re.M)
                if nt != t:
                    rdp.write_text(nt, encoding="utf-8")
            except OSError:
                pass
    print(f"[wv] board sync: {', '.join(todo)} -> in-progress (a live worker exists)", file=sys.stderr)
    return todo


def wv_board_sync():
    time.sleep(45)
    while True:
        try:
            wv_board_sync_once()
        except Exception as e:
            print(f"[wv] board sync failed: {e}", file=sys.stderr)
        time.sleep(15)


threading.Thread(target=wv_board_sync, daemon=True).start()


WV_FAILOVER_STATE = _CtxPath("job", "failover-state.json")
WV_FAILOVER_LOG = _CtxPath("job", "failover-log.jsonl")
WV_FAILOVER_POOL = ["kilo/kilo-auto/free", "kilo/nvidia/nemotron-3-ultra-550b-a55b:free", "kilo/openrouter/free", "kilo/cohere/north-mini-code:free",
                      "google/gemini-3.5-flash", "google/gemini-3.1-flash-lite"]
WV_FAILOVER_ROLES = ("worker", "router", "tester", "merger", "checker", "watchdog", "reviewer", "teammate", "reproducer")
WV_FAILOVER_HINT = {"worker": "long context, writes code, many tool calls", "router": "reliable tool use, many short steps, big prompts",
                      "reviewer": "careful reading of a diff", "teammate": "writes code", "reproducer": "debugging with tools"}
WV_FAILOVER_HEAVY = ("router", "worker", "teammate", "reviewer", "reproducer")  # big prompts: never a google/* free model
WV_LIMIT_RE = re.compile(r"rate.?limit|quota|usage limit|too many requests|insufficient (?:credit|balance)|\b429\b", re.I)
WV_FAILOVER_LOCK = threading.Lock()


def wv_failover_cfg():
    try:
        f = json.loads(wv_config_path().read_text(encoding="utf-8-sig")).get("failover") or {}
    except Exception:
        f = {}
    mode = f.get("mode") if f.get("mode") in ("off", "manual", "script", "haiku", "sonnet") else "haiku"
    return {"mode": mode, "pool": [m for m in (f.get("pool") or WV_FAILOVER_POOL) if isinstance(m, str)], "cooldownMin": int(f.get("cooldownMinutes") or 10)}


def wv_failover_load():
    try:
        st = json.loads(WV_FAILOVER_STATE.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    st.setdefault("models", {}); st.setdefault("roles", {}); st.setdefault("handled", [])
    return st


def wv_failover_save(st):
    st["handled"] = st["handled"][-40:]
    wv_atomic_write(WV_FAILOVER_STATE, json.dumps(st))


def wv_failover_log(entry):
    entry = {"at": utc_now_iso(), **entry}
    try:
        with open(WV_FAILOVER_LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass
    print("[wv] failover: " + json.dumps(entry)[:300], file=sys.stderr)


_wv_probe_cache = {}


def wv_probe_model(model):
    hit = _wv_probe_cache.get(model)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    res = _wv_probe_raw(model)
    _wv_probe_cache[model] = (time.time(), res)
    return res


def _wv_probe_raw(model):
    """One-word prompt through OpenCode: (ok, seconds). Uses free tokens only."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:/-]+", str(model or "")):  # it reaches a command line
        return False, 0.0
    t0 = time.time()
    try:
        r = subprocess.run(["opencode", "run", "-m", model, "reply with: ok"], capture_output=True, text=True, timeout=55, shell=(os.name == "nt"), creationflags=WV_NOWIN, cwd=str(REPO_ROOT))
    except subprocess.TimeoutExpired:
        return False, 55.0
    out = WV_ANSI_RE.sub("", (r.stdout or "") + (r.stderr or "")).lower()
    return (r.returncode == 0 and "ok" in out and "error:" not in out), round(time.time() - t0, 1)


def wv_failover_current(role):
    try:
        m = (((json.loads(wv_config_path().read_text(encoding="utf-8-sig")).get("models") or {}).get(role) or {}).get("opencode") or {}).get("model")
    except Exception:
        m = ""
    return m or wv_agent_file_model(role)


def wv_failover_detect(st):
    """[(role, failing_model, why)] for limits seen recently and not yet handled."""
    found = {}
    issue = wv_provider_issue()
    if issue and issue.get("ageSec", 9999) < 600 and WV_LIMIT_RE.search(issue.get("message", "")):
        role = "router" if issue.get("source") == "router-loop.log" else "worker"
        found[role] = issue["message"][:140]
    try:
        ledger = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
        for d in ledger.get("dispatched") or []:
            death = (d or {}).get("lastDeath") or {}
            key = str(d.get("ticket", "")).split("-", 1)[0] + "@" + str(death.get("at", ""))
            if death.get("class") == "provider-limit" and key not in st["handled"]:
                at = datetime.strptime(str(death.get("at"))[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
                if time.time() - at < 900:
                    found.setdefault("worker", "a worker died on a provider limit (ticket " + key.split("@")[0] + ")")
                    st["handled"].append(key)
    except Exception:
        pass
    msg = (issue or {}).get("message", "")
    mm = re.search(r"(?:model[:=]\s*|models/)([A-Za-z0-9._-]+)", msg)
    if mm and found:
        on = [r for r in WV_FAILOVER_ROLES if (wv_failover_current(r) or "").split("/")[-1] == mm.group(1)]
        if on:
            found = {r: msg[:140] for r in on}
    return [(r, wv_failover_current(r), w) for r, w in found.items()]


def wv_failover_advise(mode, role, failing, why, healthy):
    """Ask Claude to pick among healthy candidates. ~950 tokens. None when it fails or answers outside the list."""
    claude = shutil.which("claude")
    if not claude or len(healthy) < 2:
        return None, None
    cwd = _WV_BASE_ROOT / "job" / "failover-cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    prompt = ("Failover. role=" + role + " (" + WV_FAILOVER_HINT.get(role, "light work") + "). failing_model=" + failing + ". error=" + why[:100] +
              ". Healthy candidates, verified just now (reply seconds): " + ", ".join(m + " " + str(t) + "s" for m, t in healthy) +
              ". Pick the best candidate for this role. JSON only: {\"model\":\"<one candidate>\",\"reason\":\"<max 10 words>\"}")
    cmd = [claude, "-p", prompt, "--model", "haiku" if mode == "haiku" else "sonnet", "--tools", "", "--system-prompt", "You choose a replacement AI model. Reply with JSON only.",
           "--no-session-persistence", "--disable-slash-commands", "--strict-mcp-config", "--setting-sources", "local", "--output-format", "json"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=70, cwd=str(cwd), creationflags=WV_NOWIN)
        d = json.loads(r.stdout)
        m = re.search(r"\{.*\}", str(d.get("result") or ""), re.S)
        pick = json.loads(m.group(0)) if m else {}
        u = d.get("usage") or {}
        used = {"tokens": sum(int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")), "costUsd": round(float(d.get("total_cost_usd") or 0), 4)}
        if pick.get("model") in [h[0] for h in healthy]:
            return pick["model"], {"reason": str(pick.get("reason", ""))[:80], **used}
        return None, used
    except Exception as e:
        print(f"[wv] failover advisor failed: {e}", file=sys.stderr)
        return None, None


def wv_failover_switch(role, failing, why, cfg, st, forced=False, apply=True):
    now = time.time()
    st["models"][failing] = now + 10 * 60
    healthy = []
    for m in cfg["pool"]:
        if m == failing or st["models"].get(m, 0) > now:
            continue
        if role in WV_FAILOVER_HEAVY and m.startswith("google/"):
            continue
        ok, secs = wv_probe_model(m)
        if ok:
            healthy.append((m, secs))
        else:
            st["models"][m] = now + 3 * 60
        if len(healthy) >= 3:
            break
    if not healthy:
        # nothing works right now: look again in two minutes, and say so once, not every tick
        st["roles"][role] = now - (cfg["cooldownMin"] * 60 - 120)
        for m in cfg["pool"]:
            st["models"].pop(m, None) if m != failing else None
        wv_failover_log({"role": role, "from": failing, "result": "no healthy model in the pool; trying again in 2 minutes", "why": why})
        return {"role": role, "result": "no healthy model in the pool"}
    pick, advice = (None, None)
    if cfg["mode"] in ("haiku", "sonnet"):
        pick, advice = wv_failover_advise(cfg["mode"], role, failing, why, healthy)
    chosen = pick or healthy[0][0]
    if not apply:
        pend = wv_failover_pending()
        pend[role] = {"from": failing, "to": chosen, "healthy": [h[0] for h in healthy], "why": why, "at": utc_now_iso()}
        wv_failover_pending_save(pend)
        st["roles"][role] = now
        wv_failover_log({"role": role, "from": failing, "to": chosen, "result": "suggested (manual mode: waiting for you)", "why": why})
        return {"role": role, "result": "suggested", "to": chosen}
    code, res = wv_set_model(role, chosen)
    if code != 200:
        wv_failover_log({"role": role, "from": failing, "to": chosen, "result": "switch failed", "error": res.get("error")})
        return {"role": role, "result": "switch failed: " + str(res.get("error"))}
    st["roles"][role] = now
    wv_clear_issue()
    try:
        CONTROL_DIR.mkdir(parents=True, exist_ok=True)
        wv_atomic_write(CONTROL_DIR / "_dispatch.json", json.dumps({"action": "dispatch", "issuedAt": utc_now_iso(), "by": "failover"}) + "\n")
    except Exception:
        pass
    if role == "router":
        threading.Thread(target=wv_router_restart, args=("failover",), daemon=True).start()
    entry = {"role": role, "from": failing, "to": chosen, "why": why, "healthy": [h[0] for h in healthy], "decidedBy": ("claude-" + cfg["mode"]) if pick else "script", "forced": forced}
    if advice:
        entry["advisor"] = advice
    wv_failover_log(entry)
    return {"role": role, "result": "switched", "from": failing, "to": chosen, "decidedBy": entry["decidedBy"]}


def wv_failover_tick(force_role=None):
    if not WV_FAILOVER_LOCK.acquire(blocking=False):
        return {"result": "busy"}
    try:
        cfg = wv_failover_cfg()
        if cfg["mode"] == "off" and not force_role:
            return {"result": "off"}
        st = wv_failover_load()
        if force_role:
            events = [(force_role, wv_failover_current(force_role), "manual test")]
        else:
            events = wv_failover_detect(st)
        out = []
        for role, failing, why in events:
            if role not in WV_FAILOVER_ROLES or not failing:
                continue
            if not force_role and time.time() - st["roles"].get(role, 0) < cfg["cooldownMin"] * 60:
                continue
            if cfg["mode"] == "manual" and not force_role and role in wv_failover_pending():
                continue
            out.append(wv_failover_switch(role, failing, why, cfg, st, forced=bool(force_role), apply=(cfg["mode"] != "manual" or bool(force_role))))
        wv_failover_save(st)
        return {"result": "ok", "events": out} if out else {"result": "no limit event"}
    finally:
        WV_FAILOVER_LOCK.release()


def wv_failover_loop():
    time.sleep(90)
    while True:
        try:
            if not WV_FLEET_OFF.exists():
                wv_failover_tick()
        except Exception as e:
            print(f"[wv] failover tick failed: {e}", file=sys.stderr)
        time.sleep(30)


threading.Thread(target=wv_failover_loop, daemon=True).start()


WV_FAILOVER_PENDING = _CtxPath("job", "failover-pending.json")


def wv_failover_pending():
    try:
        d = json.loads(WV_FAILOVER_PENDING.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def wv_failover_pending_save(p):
    wv_atomic_write(WV_FAILOVER_PENDING, json.dumps(p))


def wv_failover_apply_pending(role):
    """Manual mode: the owner pressed Apply on a suggestion."""
    pend = wv_failover_pending()
    item = pend.get(role)
    if not item:
        return 404, {"error": "There is no suggestion for " + role + " (it may already be applied or dismissed)."}
    code, res = wv_set_model(role, item["to"])
    if code != 200:
        return code, res
    pend.pop(role, None)
    wv_failover_pending_save(pend)
    wv_clear_issue()
    try:
        CONTROL_DIR.mkdir(parents=True, exist_ok=True)
        wv_atomic_write(CONTROL_DIR / "_dispatch.json", json.dumps({"action": "dispatch", "issuedAt": utc_now_iso(), "by": "failover"}) + "\n")
    except Exception:
        pass
    if role == "router":
        threading.Thread(target=wv_router_restart, args=("failover (you applied it)",), daemon=True).start()
    wv_failover_log({"role": role, "from": item.get("from"), "to": item["to"], "why": item.get("why"), "decidedBy": "you"})
    return 200, {"ok": True, "role": role, "to": item["to"]}


def wv_failover_dismiss(role):
    pend = wv_failover_pending()
    pend.pop(role, None)
    wv_failover_pending_save(pend)
    return 200, {"ok": True}


def wv_failover_status():
    cfg, st = wv_failover_cfg(), wv_failover_load()
    events = []
    try:
        events = [json.loads(l) for l in WV_FAILOVER_LOG.read_text(encoding="utf-8").splitlines()[-6:] if l.strip()]
    except OSError:
        pass
    now = time.time()
    return {"mode": cfg["mode"], "pool": cfg["pool"], "cooldownMin": cfg["cooldownMin"], "events": events[::-1], "pending": wv_failover_pending(),
            "cooling": [{"model": m, "secLeft": int(u - now)} for m, u in st["models"].items() if u > now]}


def wv_set_failover(mode):
    if mode not in ("off", "manual", "script", "haiku", "sonnet"):
        return 400, {"error": "Choose off, manual, script, haiku or sonnet."}
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    cfg.setdefault("failover", {})["mode"] = mode
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "mode": mode}


_WV_POOL = {"at": 0.0, "val": None, "mod": None}


def wv_pool_usage():
    """{"max", "running", "workers", "helpers"} of the one agent pool, across every project (cached 8 s)."""
    now = time.time()
    if _WV_POOL["val"] is not None and now - _WV_POOL["at"] < 8:
        return _WV_POOL["val"]
    try:
        if _WV_POOL["mod"] is None:
            import importlib.util as _iu
            spec = _iu.spec_from_file_location("wv_sessions", Path(os.environ.get("WV_BIN_DIR") or Path.home() / ".wv-bin") / "wv-sessions.py")
            mod = _iu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _WV_POOL["mod"] = mod
        m = _WV_POOL["mod"]
        workers = len({(x["root"], x["ticket"]) for x in m.live()})
        helpers = len(m.helper_jobs())
        val = {"max": m.pool_cap(), "running": workers + helpers, "workers": workers, "helpers": helpers}
    except Exception:
        try:
            n = int(json.loads(wv_config_path().read_text(encoding="utf-8-sig")).get("concurrency", {}).get("maxParallelWorkers") or 4)
        except Exception:
            n = 4
        val = {"max": n, "running": len([r for r in wv_board() if r["status"] == "in-progress"]), "workers": 0, "helpers": 0}
    _WV_POOL["at"], _WV_POOL["val"] = now, val
    return val


def wv_workers_state():
    return wv_pool_usage()


def wv_planner_limit():
    try:
        v = int(json.loads(wv_config_path().read_text(encoding="utf-8-sig")).get("concurrency", {}).get("maxParallelPlanners") or 4)
    except Exception:
        v = 4
    return max(1, min(12, v))


def wv_planners_state():
    """Planner (ticket writer) slots: the limit and the writers working now, across every project."""
    writers = []
    try:
        for w in get_worker_statuses():
            if w.get("role") == "writer" and w.get("isActive") and not w.get("isStalled") and str(w.get("phase", "")).lower() not in ("done", "waiting-user", "failed") and w.get("heartbeatAgeSec", 10**9) < 300:
                writers.append({"ticket": str(w.get("ticket", "")), "project": w.get("project") or "", "phase": str(w.get("phase", ""))})
    except Exception:
        pass
    return {"max": wv_planner_limit(), "running": len(writers), "writers": writers}


def wv_set_planners(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return 400, {"error": "Give a number from 1 to 12."}
    if not 1 <= n <= 12:
        return 400, {"error": "Give a number from 1 to 12."}
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    cfg.setdefault("concurrency", {})["maxParallelPlanners"] = n
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "max": n, "note": "Applies to writers not yet started. Writers already running are not stopped."}


def wv_set_workers(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return 400, {"error": "Give a number from 1 to 8."}
    if not 1 <= n <= 8:
        return 400, {"error": "Give a number from 1 to 8."}
    path = wv_config_path()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    cfg.setdefault("concurrency", {})["maxParallelWorkers"] = n
    wv_atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    try:
        CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return 200, {"ok": True, "max": n, "note": "Applies from the next router cycle. Workers already running are not stopped."}


def wv_worker_root(project):
    if not project:
        return REPO_ROOT
    fleet = next((f for f in wv_fleets() if f["name"] == project), None)
    return Path(fleet["root"]) if fleet else None


def wv_worker_say(tid, req):
    """Owner message to a running Claude or Codex worker: appended to job/inbox/NNN.jsonl. wv-feed.py relays it into a Claude worker's stdin at once;
    wv-codex.py hands it to a Codex worker when its turn ends."""
    root = wv_worker_root(str(req.get("project") or ""))
    text = str(req.get("text") or "").strip()
    if root is None:
        return 404, {"error": "Unknown project."}
    if not text or len(text) > 8000:
        return 400, {"error": "Write a message of up to 8000 characters."}
    inbox = Path(root) / "job" / "inbox"
    if not (inbox / (tid + "-prompt.txt")).exists():
        return 409, {"error": "This worker was started before live messages existed, or it runs on a CLI that takes no messages. Stop and resume it to be able to message it."}
    log = Path(root) / "job" / "logs" / (tid + "-worker-run.log")
    runtime, ended = wv_worker_state(wv_tail_text(log, 3_000_000))
    if ended:
        if runtime == "claude" and wv_worker_waiting(log):
            return 409, {"error": "The worker is waiting for a background command and cannot read messages until it ends. It goes on by itself."}
        return 409, {"error": "The worker already finished. Resume the ticket to continue it."}
    import uuid as _uuid
    mid = _uuid.uuid4().hex[:10]
    with open(inbox / (tid + ".jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"id": mid, "text": text, "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "id": mid, "note": "Queued. Codex reads this after its current turn." if runtime == "codex" else "Queued for the worker’s next step."}


def wv_inbox_rows(path):
    """Read complete records, tolerating concurrent appends to the inbox and receipts."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]:
            yield row


def wv_worker_discard(tid, req):
    """Drop a message the worker has not read yet: its id goes to job/inbox/NNN.jsonl.discarded, which the relay checks before delivering."""
    root = wv_worker_root(str(req.get("project") or ""))
    mid = str(req.get("id") or "")
    if root is None:
        return 404, {"error": "Unknown project."}
    if not re.fullmatch(r"[0-9a-f]{1,16}", mid):
        return 400, {"error": "Invalid message ID."}
    inbox = Path(root) / "job" / "inbox"
    if not any(row["id"] == mid for row in wv_inbox_rows(inbox / (tid + ".jsonl"))):
        return 404, {"error": "Unknown message."}
    if any(row["id"] == mid for row in wv_inbox_rows(inbox / (tid + ".jsonl.delivered"))):
        return 409, {"error": "The worker already read this message."}
    with open(inbox / (tid + ".jsonl.discarded"), "a", encoding="utf-8") as f:
        f.write(mid + "\n")
    return 200, {"ok": True}


def wv_tail_text(path, nbytes):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - nbytes))
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


WV_ROLE_OF_LOG = (("worker", "Worker"), ("teammate", "Teammate"), ("planner", "Planner"), ("plan", "Planner"), ("designer", "Designer"), ("reviewer", "Workov review"),
                  ("review", "Workov review"), ("tester", "Tester"), ("merger", "Merger"), ("checker", "Checker"), ("reproducer", "Reproducer"))


def wv_agent_history(root, tid, live_run=False):
    """Earlier agent runs of a ticket, oldest first, from its log files in job/logs: role, when, how long, cost and how it ended."""
    logs = Path(root) / "job" / "logs"
    best = {}
    for f in logs.glob(f"*{tid}-*.log"):
        name = f.name.lower()
        role = next((r for k, r in WV_ROLE_OF_LOG if k in name), None)
        if not role or f.name.endswith("-dev.log"):
            continue
        if role == "Worker" and live_run and name.endswith("-worker-run.log"):
            continue  # the running worker is shown as the live block
        try:
            st = f.stat()
        except OSError:
            continue
        if role not in best or st.st_size > best[role][1].st_size:
            best[role] = (f, st)
    out = []
    for role, (f, st) in best.items():
        tail = wv_tail_text(f, 200_000)
        cost, outcome, turns = None, "", 0
        for ln in tail.splitlines():
            ln = ln.strip()
            if ln.startswith("{"):
                try:
                    m = json.loads(ln)
                except ValueError:
                    continue
                if m.get("type") == "result":
                    cost = m.get("total_cost_usd", cost)
                    outcome = str(m.get("result") or m.get("subtype") or "")[:200] or outcome
                elif m.get("type") == "assistant":
                    for c in (m.get("message") or {}).get("content") or []:
                        if c.get("type") == "tool_use":
                            turns += 1
                        elif c.get("type") == "text" and c.get("text", "").strip() and not outcome:
                            pass
                elif m.get("type") == "item.completed" and isinstance(m.get("item"), dict):  # Codex
                    if m["item"].get("type") == "agent_message":
                        outcome = str(m["item"].get("text") or "")[:200] or outcome
                    elif wv_codex_step(m["item"]):
                        turns += 1
                elif m.get("type") in ("turn.failed", "error"):
                    outcome = wv_codex_error(m)[:200]
            elif ln and not outcome:
                outcome = ln[:200]
        lines = [l for l in tail.splitlines() if l.strip()][-12:]
        out.append({"role": role, "file": f.name, "start": st.st_ctime, "end": st.st_mtime, "size": st.st_size, "cost": cost, "outcome": outcome, "tools": turns,
                    "log": "\n".join(l[:200] for l in lines)})
    out.sort(key=lambda x: x["start"])
    return out


def wv_worker_activity(tid, project):
    """What a Claude or Codex worker is doing, from its JSON log: tools, MCP servers, subagents, background shells, recent events, messages."""
    root = wv_worker_root(project)
    if root is None:
        return 404, {"error": "Unknown project."}
    log = Path(root) / "job" / "logs" / (tid + "-worker-run.log")
    raw = wv_tail_text(log, 3_000_000)
    tools, mcp, agents, shells, events, mcp_status = {}, {}, [], [], [], []
    runtime, done = wv_worker_state(raw)
    cost, model = None, ""
    try:
        started_at = log.stat().st_ctime
    except OSError:
        started_at = None
    for ln in raw.splitlines():
        if not ln.startswith("{"):
            continue
        try:
            m = json.loads(ln)
        except ValueError:
            continue
        t = m.get("type")
        if t == "system" and m.get("subtype") == "init":
            mcp_status = [{"name": x.get("name"), "status": x.get("status")} for x in (m.get("mcp_servers") or [])]
            model = m.get("model") or model
        elif t == "thread.started":
            model = "codex"
        elif t in ("turn.failed", "error"):
            events.append({"kind": "result", "text": wv_codex_error(m)[:300]})
        elif t == "item.completed" and isinstance(m.get("item"), dict):
            step = wv_codex_step(m["item"])
            if step:
                tools[step[0]] = tools.get(step[0], 0) + 1
                if step[0].startswith("mcp__"):
                    mcp[str(m["item"].get("server"))] = mcp.get(str(m["item"].get("server")), 0) + 1
                events.append({"kind": "tool", "name": step[0], "text": str(next(iter(step[1].values()), ""))[:200]})
            elif m["item"].get("type") == "agent_message" and str(m["item"].get("text") or "").strip():
                events.append({"kind": "text", "text": str(m["item"]["text"]).strip()[:400]})
        elif t == "result":
            cost = m.get("total_cost_usd", cost)
            events.append({"kind": "result", "text": str(m.get("result") or m.get("subtype") or "")[:300]})
        elif t == "assistant":
            for c in (m.get("message") or {}).get("content") or []:
                if c.get("type") == "text" and c.get("text", "").strip():
                    events.append({"kind": "text", "text": c["text"].strip()[:400]})
                elif c.get("type") == "tool_use":
                    name = c.get("name") or "?"
                    inp = c.get("input") or {}
                    tools[name] = tools.get(name, 0) + 1
                    if name.startswith("mcp__"):
                        srv = name.split("__")[1] if name.count("__") >= 2 else name
                        mcp[srv] = mcp.get(srv, 0) + 1
                    if name in ("Agent", "Task"):
                        agents.append({"type": inp.get("subagent_type") or "general-purpose", "desc": str(inp.get("description") or "")[:120]})
                    if name == "Bash" and inp.get("run_in_background"):
                        shells.append(str(inp.get("command") or "")[:160])
                    detail = inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("description") or ""
                    events.append({"kind": "tool", "name": name, "text": str(detail)[:200]})
    waiting = wv_worker_waiting(log) if done and runtime == "claude" else []
    can_message = not done
    done = done and not waiting
    history = wv_agent_history(Path(root), tid, live_run=(Path(root) / "job" / "inbox" / (tid + "-prompt.txt")).exists() and not done)
    inbox = Path(root) / "job" / "inbox"
    sent = []
    try:
        discarded = {l.strip() for l in (inbox / (tid + ".jsonl.discarded")).read_text(encoding="utf-8").splitlines() if l.strip()}
    except OSError:
        discarded = set()
    delivered = {m["id"] for m in wv_inbox_rows(inbox / (tid + ".jsonl.delivered"))}
    for m in list(wv_inbox_rows(inbox / (tid + ".jsonl")))[-20:]:
        if m["id"] not in discarded:
            sent.append({"id": m["id"], "text": m.get("text", "")[:300], "at": m.get("at"), "delivered": m["id"] in delivered})
    return 200, {"live": (inbox / (tid + "-prompt.txt")).exists() and not done, "done": done, "tools": tools, "mcp": mcp, "mcpServers": mcp_status,
                 "agents": agents[-20:], "backgroundShells": shells[-10:], "events": events[-60:], "messages": sent, "history": history,
                 "turns": sum(tools.values()), "cost": cost, "model": model, "startedAt": started_at, "waiting": waiting,
                 "canMessage": (inbox / (tid + "-prompt.txt")).exists() and can_message}



def wv_chat_bridge():
    try:
        d = json.loads((_WV_BASE_ROOT / "job" / "chat-bridge.json").read_text(encoding="utf-8"))
        return int(d["port"]), str(d["secret"])
    except Exception:
        return None


def wv_chat_request(method, path, body=None, timeout=60):
    b = wv_chat_bridge()
    if not b:
        return 503, {"error": "Open the Workov app on your computer to use the chat."}
    import http.client
    try:
        conn = http.client.HTTPConnection("127.0.0.1", b[0], timeout=timeout)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        conn.request(method, path, body=data, headers={"X-Bridge-Secret": b[1], "Content-Type": "application/json"})
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            return resp.status, {"error": "The chat gave an unreadable answer."}
    except Exception:
        return 503, {"error": "The Workov app is not answering. Open it on your computer."}


def wv_chat_call(req):
    import re as _re
    call = str(req.get("call") or "")
    if not _re.fullmatch(r"[A-Za-z]{2,30}", call):
        return 400, {"error": "Bad chat action."}
    return wv_chat_request("POST", "/call", {"call": call, "args": req.get("args"), "desktop": req.get("_desktop") is True}, timeout=180)


def wv_chat_asset(name):
    import re as _re
    import http.client
    b = wv_chat_bridge()
    if not b or not _re.fullmatch(r"[a-z\-]{3,20}\.(html|css|js)", name):
        return 404, "text/plain", b"Not found"
    try:
        conn = http.client.HTTPConnection("127.0.0.1", b[0], timeout=10)
        conn.request("GET", "/asset/" + name, headers={"X-Bridge-Secret": b[1]})
        r = conn.getresponse()
        data = r.read()
        ctype = r.getheader("content-type") or "text/plain"
        conn.close()
        return r.status, ctype, data
    except Exception:
        return 503, "text/plain", b"The Workov app is not answering."


# ---- stages v2 (patches/stages-v2.cjs): Draft - Plan - Design - Todo - Building - Review - Deliver - Done ----
# The decisions live in ~/.wv-bin/wv-stage.py (zero model tokens, also used by wv-settle / wv-dispatch / wv-adopt). This block only
# starts the processes a transition needs (designer, reviewer, pull request) and answers the one dashboard action `wv_stage`.
_WV_STAGE_MOD = [None]
_WV_STAGE_LOAD_LOCK = threading.Lock()


def wv_stage_mod():
    with _WV_STAGE_LOAD_LOCK:
        if _WV_STAGE_MOD[0] is None:
            import importlib.util as _iu
            base = Path(os.environ.get("WV_BIN_DIR") or (Path.home() / ".wv-bin"))
            spec = _iu.spec_from_file_location("wv_stage", base / "wv-stage.py")
            mod = _iu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _WV_STAGE_MOD[0] = mod
    return _WV_STAGE_MOD[0]


def _wv_stage_fake():
    return os.environ.get("WV_STAGE_FAKE") == "1"  # tests: no process is started; the test reports the outcome itself


def _wv_stage_run(root, cmd, log_name, on_exit):
    logdir = Path(root) / "job" / "logs"
    logdir.mkdir(parents=True, exist_ok=True)
    log = open(logdir / log_name, "ab")
    try:
        p = subprocess.Popen(cmd, cwd=str(root), stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=WV_DETACH if os.name == "nt" else 0)
    except Exception as e:
        log.close()
        on_exit(-1, str(e))
        return

    def wait():
        rc = p.wait()
        log.close()
        try:
            tail = (logdir / log_name).read_text(encoding="utf-8", errors="replace")[-6000:]
        except OSError:
            tail = ""
        on_exit(rc, tail)
    threading.Thread(target=wait, daemon=True).start()


class _WvStageHooks:
    """The processes a transition starts. Each reports back through the engine's events; tick() also derives them from files."""

    def design(self, root, tid):
        if _wv_stage_fake():
            return
        M = wv_stage_mod()
        d = M.tdir(root, tid)

        def done(rc, out):
            if rc == 0 and d and (d / "mockup.html").is_file():
                M.event(root, tid, "design_done")
            else:
                M.set_status(root, tid, "designing", stage="design", design={"state": "failed", "at": M.now()})
        cmd = ["node", str(Path(root) / ".claude/scripts/mockup.cjs"), d.name]
        if Path(root, "job", "briefs", tid + "-design-changes.md").is_file():  # wv-design-changes
            cmd.append("job/briefs/" + tid + "-design-changes.md")
        _wv_stage_run(root, cmd, tid + "-designer-run.log", done)

    def review(self, root, tid, by, model):
        if _wv_stage_fake():
            return
        M = wv_stage_mod()
        why = M.incomplete_note(root, tid, fresh=True)
        if why:
            M.event(root, tid, "review_result", {"state": "failed", "text": why}, WV_STAGE_HOOKS)
            return
        sfile = Path(root) / "job" / ("review-" + tid + ".json")
        sfile.write_text(json.dumps({"ticket": tid, "branch": M.ticket_branch(root, tid), "commit": "", "by": by, "state": "running", "startedAt": utc_now_iso()}), encoding="utf-8")
        cmd = ["node", str(Path(root) / ".claude/scripts/review.cjs"), tid, "--by", "claude" if by == "claude" else "fleet"] + (["--fleet-model", model] if by == "model" else [])

        def done(rc, out):
            rv = M.read_json(sfile)
            d = M.tdir(root, tid)
            text = ""
            try:
                text = (d / "review.md").read_text(encoding="utf-8") if d else ""
            except OSError:
                pass
            state = rv.get("state") if rv.get("state") in ("clean", "findings") else "failed"
            M.event(root, tid, "review_result", {"state": state, "findings": rv.get("findings", 0), "text": text or out[-400:]}, WV_STAGE_HOOKS)
        _wv_stage_run(root, cmd, tid + "-review-run.log", done)

    def deliver(self, root, tid):
        if _wv_stage_fake():
            return
        M = wv_stage_mod()
        sf = M.load_sf(root, tid)
        target = sf.get("approvedDelivery")
        if not target or target != M.delivery_target(root, tid, sf.get("review") or {}):
            M.event(root, tid, "deliver_result", {"ok": False, "error": "The approved delivery has changed. Review it again."}, WV_STAGE_HOOKS)
            return

        def done(rc, out):
            m = re.findall(r"MR_URL\s+(https?://\S+)", out)
            if rc != 0:
                M.event(root, tid, "deliver_result", {"ok": False, "error": (out.strip().splitlines() or ["land.cjs failed"])[-1][:200]}, WV_STAGE_HOOKS)
            elif (M.row(root, tid) or {}).get("status") == "done":  # land.cjs already marked it done
                M.set_status(root, tid, "done", stage="done", prUrl=m[-1] if m else None)
                if m:
                    M.set_pr_url(root, tid, m[-1])
            else:
                M.event(root, tid, "deliver_result", {"ok": True, "prUrl": m[-1] if m else ""}, WV_STAGE_HOOKS)
        _wv_stage_run(root, ["node", ".claude/scripts/land.cjs", "deliver", tid, target["branch"], "--approved-commit", target["commit"]], tid + "-deliver-run.log", done)


WV_STAGE_HOOKS = _WvStageHooks()


def wv_stage_action(tid, req):
    """The one owner action path of the stage pipeline: every card button and the drawer button POST {action: wv_stage, op, ...}."""
    try:
        M = wv_stage_mod()
    except Exception as e:
        return 503, {"error": "The stage engine (~/.wv-bin/wv-stage.py) is not installed: " + str(e)[:160]}
    op = str(req.get("op") or "")
    root = str(REPO_ROOT)
    project = str(req.get("project") or "")  # wv-project-stage: a ticket of another project is acted on in that project's folder
    if project:
        fleet = next((f for f in wv_fleets() if f["name"] == project), None)
        if not fleet:
            return 404, {"error": "Unknown project: " + project}
        root = str(fleet["root"])
    args = {k: req.get(k) for k in ("choice", "note", "by", "model") if req.get(k) is not None}
    if op in ("review", "review_again"):
        flag = os.environ.get("WV_STAGE_CLAUDE")
        args["claudeOk"] = (flag == "1") if flag in ("0", "1") else bool(wv_claude_status().get("loggedIn"))
    if op == "event" and _wv_stage_fake():
        return M.event(root, tid, str(req.get("name") or ""), req.get("data") or {}, WV_STAGE_HOOKS)
    if op == "tick":
        return 200, {"ok": True, "moved": [list(m) for m in M.tick(root, live=req.get("live"), hooks=WV_STAGE_HOOKS)]}
    return M.act(root, tid, op, args, WV_STAGE_HOOKS)


def wv_stage_retry_other(tid):
    """Retry of a needs-you ticket that was NOT in Building goes back to the stage it was in, not to the worker queue."""
    try:
        M = wv_stage_mod()
        root = str(REPO_ROOT)
        r = M.row(root, tid)
        if r and r["status"] in M.NEED and M.stage_of(r["status"], M.load_sf(root, tid)) != "building":
            return M.act(root, tid, "retry", {}, WV_STAGE_HOOKS)
    except Exception:
        pass
    return None


def wv_stage_annotate(tickets, root=None):
    """Adds stage, needsYou, ask, waits, prUrl and the card buttons to the tickets of /api/state (root: another project's folder)."""
    try:
        M = wv_stage_mod()
        cfg = wv_fleet_json(root, "specs/worker-fleet.config.json") if root else get_config()
        root = root or str(REPO_ROOT)
        ctx = {}
        if any(str(t.get("status")) == "in-review" for t in tickets):
            scope = wv_discovery_scope()
            override = os.environ.get("WV_STAGE_CLAUDE")
            claude_ok = "claude" in scope and (override == "1" if override in ("0", "1") else bool(wv_claude_status().get("loggedIn")))
            try:
                connected = wv_connected_ids() if "opencode" in scope else []
            except Exception:
                connected = []
            models = list(_wv_models_cache[1] or []) if "opencode" in scope else []
            ctx["reviewOptions"] = M.review_options(cfg, claude_ok, connected, models)
        M.annotate(root, tickets, ctx)
    except Exception as e:
        print(f"[wv] stage annotate failed: {e}", file=sys.stderr)


def wv_ensure_loop(work):
    """The router loop ends by itself when no project has work. A dispatch, a plan or a retry later must bring it back, or the
    ticket waits for nobody: start it when any project has work and the fleet is not switched off. wv_fleet_start() is not used:
    it also clears the pause state, which only the owner's Resume does."""
    if not work or WV_FLEET_OFF.exists() or (REPO_ROOT / "job" / "paused.json").exists():
        return
    try:
        if wv_router_busy():
            return
        log = open(_WV_BASE_ROOT / "job" / "router-loop.log", "ab")
        subprocess.Popen([wv_git_bash(), str(_WV_BASE_ROOT / ".claude/scripts/router-loop.sh")], cwd=str(_WV_BASE_ROOT), stdin=subprocess.DEVNULL,
                         stdout=log, stderr=log, creationflags=WV_DETACH if os.name == "nt" else 0, start_new_session=(os.name != "nt"))
        print("[wv] router loop started: a project has work", file=sys.stderr)
    except Exception as e:
        print(f"[wv] router loop start failed: {e}", file=sys.stderr)


def wv_dispatch_run():
    """Dispatch runs here too, every 30 s, not only between router cycles (a cycle can last minutes: a dead worker would wait for it).
    wv-dispatch.py is zero-token and takes a machine-wide lock, so this and the router loop never launch the same ticket twice."""
    if WV_FLEET_OFF.exists() or (REPO_ROOT / "job" / "paused.json").exists():
        return
    try:
        subprocess.run([sys.executable, "-I", str(Path.home() / ".wv-bin" / "wv-dispatch.py")], capture_output=True, timeout=90, creationflags=WV_NOWIN)
    except Exception as e:
        print(f"[wv] dispatch run failed: {e}", file=sys.stderr)


def wv_stage_tick_all():
    try:
        M = wv_stage_mod()
    except Exception:
        return
    work = False
    for f in wv_fleets():
        try:
            M.tick(f["root"], hooks=WV_STAGE_HOOKS)
            work = work or any(r["status"] in ("specifying", "ready", "in-progress") for r in M.rows(f["root"]))
        except Exception as e:
            print(f"[wv] stage tick failed for {f.get('name')}: {e}", file=sys.stderr)
    wv_ensure_loop(work)
    if work:
        wv_dispatch_run()


def wv_run_action(action, req, tid):
    if action == "chat_call":
        return wv_chat_call(req)
    if action == "wv_settings_layer":
        return wv_settings_layer(req)
    if action == "wv_project_group":
        return wv_project_group(req)
    if action == "wv_project_fleet":
        return wv_project_fleet(req)
    if action == "wv_fleet_start":
        return 200, wv_fleet_start()
    if action == "wv_fleet_stop":
        return 200, wv_fleet_stop()
    if action == "wv_pause_all":
        return 200, wv_pause_all()
    if action == "wv_failover_apply":
        return wv_failover_apply_pending(str(req.get("role") or ""))
    if action == "wv_failover_dismiss":
        return wv_failover_dismiss(str(req.get("role") or ""))
    if action == "wv_set_workers":
        return wv_set_workers(req.get("n"))
    if action == "wv_set_planners":
        return wv_set_planners(req.get("n"))
    if action == "wv_set_failover":
        return wv_set_failover(str(req.get("mode") or ""))
    if action == "wv_failover_run":
        role = str(req.get("role") or "") or None
        return 200, wv_failover_tick(role if role in WV_FAILOVER_ROLES else None)
    if action == "wv_claude_login":
        return wv_claude_login(req.get("email"))
    if action == "wv_set_designer":
        return wv_set_designer(req.get("choice"))
    if action == "wv_test_claude":
        return wv_test_claude(str(req.get("model") or ""))
    if action == "wv_retry_ticket":
        return wv_retry_ticket(tid)
    if action == "wv_project_action":
        return wv_project_action(req)
    if action == "wv_router_restart":
        return wv_router_restart("manual")
    if action == "wv_rotate_viewer":
        return wv_rotate_viewer()
    if action == "wv_set_planner":
        return wv_set_planner(req.get("choice"))
    if action == "wv_connect_provider":
        return wv_connect_provider(req.get("provider"), req.get("key"))
    if action == "wv_disconnect_provider":
        return wv_disconnect_provider(req.get("provider"))
    if action == "wv_test_model":
        return wv_test_model(req.get("model"))
    if action == "wv_models_preset":
        return wv_models_preset(str(req.get("preset", "")))
    if action == "wv_refresh_models":
        _wv_invalidate_models()
        return 200, {"ok": True, "models": len(wv_model_list())}
    if action == "wv_set_model":
        if str(req.get("runtime", "")) == "gemini":
            return wv_set_gemini(req.get("role"), req.get("model"))
        if str(req.get("runtime", "")) == "codex":
            return wv_set_codex(req.get("role"), req.get("model"))
        if str(req.get("runtime", "")) == "claude":
            return wv_set_claude(req.get("role"), req.get("model"))
        return wv_set_model(req.get("role"), req.get("model"))
    if action == "wv_gemini_login":
        return wv_gemini_login(bool(req.get("switch")))
    if action == "wv_gemini_logout":
        return wv_gemini_logout()
    if action == "wv_test_gemini":
        return wv_test_gemini(str(req.get("model") or ""))
    if action == "wv_codex_login":
        return wv_codex_login(bool(req.get("switch")))
    if action == "wv_codex_logout":
        return wv_codex_logout()
    if action == "wv_test_codex":
        return wv_test_codex(str(req.get("model") or ""))
    if action == "wv_claude_fleet":
        return wv_claude_fleet(bool(req.get("on")), str(req.get("model") or "sonnet"))
    if action == "wv_set_implementer":
        return wv_set_implementer(str(req.get("cli", "")))
    if not is_valid_ticket_id(tid):
        return 400, {"error": "Invalid ticket parameter: a numeric ticket id of at least 3 digits (e.g. 013) is required."}
    if action == "wv_stage":
        return wv_stage_action(tid, req)
    if action == "wv_worker_say":
        return wv_worker_say(tid, req)
    if action == "wv_worker_discard":
        return wv_worker_discard(tid, req)
    if action == "wv_review":
        by = str(req.get("by", "claude"))
        return wv_review(tid, by) if by in ("claude", "fleet", "both") else (400, {"error": "by must be claude, fleet or both"})
    if action == "wv_end":
        return wv_end(tid)
    dry = req.get("dry") is not False
    if action == "wv_deliver":
        return wv_deliver(tid, dry, req.get("approved"))
    return wv_hours(tid, req.get("minutes"), str(req.get("description", "")).strip()[:300], dry)


WV_OFFICE_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
                   ".glb": "model/gltf-binary", ".css": "text/css; charset=utf-8", ".png": "image/png", ".json": "application/json"}
WV_OFFICE_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                 "font-src https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self'; worker-src blob:; "
                 "object-src 'none'; base-uri 'none'; frame-ancestors 'self'")


def wv_office_serve(handler, req_path):
    """Static files of the Office page. Only files under .claude/dashboard/office, nothing outside it."""
    root = (REPO_ROOT / ".claude" / "dashboard" / "office").resolve()
    rel = urllib.parse.unquote(req_path[len("/api/office/"):]) or "index.html"
    target = (root / rel).resolve()
    if root != target and root not in target.parents or not target.is_file():
        handler._send_json(404, {"error": "not found"})
        return
    ctype = WV_OFFICE_TYPES.get(target.suffix.lower())
    if not ctype:
        handler._send_json(404, {"error": "not found"})
        return
    data = target.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Content-Security-Policy", WV_OFFICE_CSP)
    handler.end_headers()
    handler.wfile.write(data)


WV_ALL_ROLES = ("router", "worker", "teammate", "reviewer", "reproducer", "tester", "merger", "checker", "watchdog", "planner", "designer")


def wv_runtime_request(query):
    """Translate dashboard query parameters into the shared resolver's JSON request."""
    qs = urllib.parse.parse_qs(query, keep_blank_values=True)
    if set(qs) - {"role", "project", "ticket", "runtime", "required"}:
        raise ValueError("Use role, project, ticket, runtime and required for a preview.")
    if any(len(values) != 1 for key, values in qs.items() if key != "required"):
        raise ValueError("Only required may be repeated.")
    request = {key: qs[key][0] for key in ("role", "project", "ticket") if key in qs}
    if "runtime" in qs:
        request["profile"] = {"mode": "single", "runtime": qs["runtime"][0]}
    if "required" in qs:
        request["required"] = qs["required"]
    ticket = _WV_ID_RE.fullmatch(request.get("ticket", ""))
    if ticket:
        project = wv_project_by_prefix(ticket[1])
        if not project or ("project" in request and request["project"] not in (project["name"], project["root"])):
            raise ValueError("The ticket prefix must match a registered project.")
        request.update(project=project["root"], ticket=ticket[2])
    return request


def wv_runtime_preview(request=None, *, query=None):
    """Preview a role without provider discovery, sign-in or settings changes."""
    if os.environ.get("WORKOV_RUNTIME_PREVIEW") != "1":
        return 404, {"error": "Runtime preview is disabled."}
    if query is not None:
        try:
            request = wv_runtime_request(query)
        except ValueError as exc:
            return 400, {"preview": True, "blockers": [{"code": "invalid_request", "message": str(exc)}]}
    script = Path.home() / ".wv-bin" / "wv-runtime.py"
    try:
        result = subprocess.run([sys.executable, "-I", str(script), "resolve"], input=json.dumps(request),
                                capture_output=True, encoding="utf-8", timeout=10, creationflags=WV_NOWIN)
        if result.returncode in (0, 1):
            return (200 if result.returncode == 0 else 400), json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return 503, {"error": "Cannot read the runtime preview. Check the shared tools installation."}


def wv_settings_mod():
    import importlib.util
    spec = importlib.util.spec_from_file_location("wv_settings", Path.home() / ".wv-bin" / "wv-settings.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def wv_settings_projects():
    try:
        rows = _wv_registry()
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("name") and r.get("root")]


def wv_settings_target(w, scope, project, ticket):
    """(project row, ticket id) a request is about; ValueError with a sentence for the UI when it names something that is not there."""
    if scope not in ("global", "project", "ticket"):
        raise ValueError("The scope is global, project or ticket.")
    proj = None
    if scope != "global":
        proj = next((p for p in wv_settings_projects() if p["name"] == project), None)
        if not proj:
            raise ValueError("Unknown project.")
    if scope == "ticket":
        if not re.fullmatch(r"[0-9]{3,}(-[a-z0-9-]+)?", ticket or "") or not list((Path(proj["root"]) / "specs" / "tickets").glob(ticket.split("-")[0] + "-*")):
            raise ValueError("Unknown ticket.")
        ticket = ticket.split("-")[0]
    return proj, ticket


def wv_settings_view(scope="project", project="", ticket=""):
    """The roles with their effective value and source in one scope, the stored layer, and the projects and tickets to pick from."""
    w = wv_settings_mod()
    hub = str(REPO_ROOT)
    proj, ticket = wv_settings_target(w, scope, project, ticket)
    cfg = w.read_json(Path(hub) / "specs" / "worker-fleet.config.json")
    if scope == "global":
        res, layer = w.resolve(cfg), {"enabled": True, "models": cfg.get("models") or {}}
    elif scope == "project":
        res = w.load(hub, proj["name"], proj["root"])
        layer = (w._project_entry(hub, proj["name"]).get("fleet") or {}).get("settings") or {}
    else:
        res = w.load(hub, proj["name"], proj["root"], ticket)
        layer = w.read_json(Path(proj["root"]) / "job" / "stage" / (ticket + ".json")).get("settings") or {}
    models = res["effective"].get("models") or {}
    names = list(WV_ALL_ROLES) + sorted(k for k in set(models) | set((layer.get("models") or {})) if k not in WV_ALL_ROLES)
    tickets = []
    if proj:
        tickets = sorted(d.name for d in (Path(proj["root"]) / "specs" / "tickets").glob("[0-9]*-*") if d.is_dir() and is_valid_ticket_id(d.name.split("-", 1)[0]))
    discovery = wv_discovery_scope()
    return {
        "scope": scope, "project": proj["name"] if proj else "", "ticket": ticket or "",
        "projects": [p["name"] for p in wv_settings_projects()], "tickets": tickets,
        "roles": [{"name": r, "globalOnly": r in w.GLOBAL_ONLY_ROLES} for r in names],
        "efforts": list(w.EFFORTS),
        "modelOptions": {"opencode": wv_model_list() if "opencode" in discovery else [],
                         "claude": WV_CLAUDE_MODELS if "claude" in discovery else [],
                         "gemini": WV_GEMINI_MODELS if "antigravity-cli" in discovery else [],
                         "codex": wv_codex_models([((models.get("worker") or {}).get("codex") or {}).get("model")])
                         if "codex" in discovery else []},
        "layer": {"enabled": scope == "global" or (bool(layer) and layer.get("enabled", True) is not False), "exists": bool(layer), "models": layer.get("models") or {}},
        "effective": models, "sources": {k: v for k, v in res["sources"].items() if k.startswith("models.")},
        "note": "A change applies from the next agent start, never mid-run.",
    }


def wv_settings_layer(req):
    """Edit one layer: validated by the resolver, written through it. Global writes the hub config, project and ticket write their layer."""
    w = wv_settings_mod()
    scope, project, ticket = str(req.get("scope") or "project"), str(req.get("project") or ""), str(req.get("ticket") or "")
    try:
        proj, ticket = wv_settings_target(w, scope, project, ticket)
        models = w.clean_models(req.get("models") or {}, scope)
        if os.environ.get("WORKOV_RUNTIME_PREVIEW") == "1":
            # A prefixed ticket scopes REPO_ROOT to a project. Only the hub owns the profile.
            if scope == "ticket" and wv_ctx_prefix() and wv_norm_root(proj["root"]) != wv_norm_root(REPO_ROOT):
                raise ValueError("The ticket prefix must match the selected project.")
            w.validate_profile_edit(str(_WV_BASE_ROOT), models)
    except ValueError as e:
        return 400, {"error": str(e)}
    enabled = req.get("enabled")
    enabled = None if enabled is None else bool(enabled)
    try:
        if scope == "global":
            w.set_global(str(REPO_ROOT), models)
        elif scope == "project":
            w.set_project_layer(str(REPO_ROOT), proj["name"], proj["root"], {"models": models} if models else {}, enabled)
        else:
            w.set_ticket_layer(proj["root"], ticket, {"models": models} if models else {}, enabled)
    except ValueError as e:  # an unreadable settings file is left as it is
        return 409, {"error": str(e)}
    return 200, {"ok": True, **wv_settings_view(scope, project, ticket)}


def wv_project_fleet(req):
    """Switch one project's fleet on (remove its job/fleet-off) or off (write it). Only projects the app knows."""
    try:
        rows = _wv_registry()
    except (OSError, ValueError):
        return 503, {"error": "Cannot read fleets.json. Check the project registry."}
    name = str(req.get("project") or "")
    proj = next((r for r in rows if isinstance(r, dict) and r.get("name") == name and r.get("root")), None)
    if not proj or not (Path(proj["root"]) / "specs").is_dir():
        return 404, {"error": "Unknown project."}
    marker = Path(proj["root"]) / "job" / "fleet-off"
    if req.get("on"):
        marker.unlink(missing_ok=True)
    else:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("switched off from the dashboard\n", encoding="utf-8")
    return 200, {"ok": True, "project": name, "off": marker.exists()}


def wv_agent_used():
    """The model in use per running worker (from the ledger, else resolved) and the global model of every role."""
    w = wv_settings_mod()
    hub = str(REPO_ROOT)
    cfg = w.read_json(Path(hub) / "specs" / "worker-fleet.config.json")
    res = w.resolve(cfg)
    harness = str(cfg.get("harness") or "opencode")
    roles = {}
    for role, spec in (res["effective"].get("models") or {}).items():
        if not isinstance(spec, dict):
            continue
        runtime = (spec.get("runtime") or harness) if role in ("worker", "router", "planner", "designer") else harness
        node = spec.get(runtime if runtime in ("claude", "gemini", "codex") else "opencode")
        model = (node or {}).get("model") or ((spec.get("opencode") or {}).get("model")) or ((spec.get("claude") or {}).get("model")) or ""
        key = "models.%s.%s.model" % (role, runtime if runtime in ("claude", "gemini", "codex") else "opencode")
        roles[role] = {"model": (runtime.capitalize() + " " + model) if runtime in ("claude", "codex") and model else model, "runtime": runtime, "source": res["sources"].get(key, "")}
    workers = {}
    for p in wv_settings_projects():
        st = w.read_json(Path(p["root"]) / "job" / "router-state.json")
        for e in st.get("dispatched") or []:
            if not isinstance(e, dict) or not is_valid_ticket_id(str(e.get("ticket", "")).split("-", 1)[0]):
                continue
            num = str(e["ticket"]).split("-", 1)[0]
            sett = e.get("settings") if isinstance(e.get("settings"), dict) else {}
            model, runtime = e.get("model") or sett.get("model") or "", sett.get("runtime") or ""
            if not model:
                r2 = w.load(hub, p["name"], p["root"], num)
                runtime = str(w.get(r2, "models.worker.runtime") or "opencode")
                model = w.get(r2, "models.worker.opencode.model") or "" if runtime not in ("claude", "gemini", "codex") else runtime + "/" + str(w.get(r2, "models.worker." + runtime + ".model") or {"claude": "sonnet", "codex": "default"}.get(runtime, ""))
            workers[p["name"] + "/" + num] = {"model": model, "runtime": runtime or next((x for x in ("claude", "gemini", "codex") if str(model).startswith(x + "/")), "opencode"), "phase": e.get("lastPhase") or ""}
    return {"workers": workers, "roles": roles}


def wv_project_group(req):
    """Put one project in a group, or back in "Other" (no group). Only projects the app knows; nothing else in fleets.json changes."""
    name = str(req.get("project") or "")
    group = re.sub(r"\s+", " ", str(req.get("group") or "")).strip()[:40]
    if group.lower() == "other":
        group = ""
    try:
        rows = _wv_registry()
    except (OSError, ValueError):
        return 503, {"error": "Cannot read fleets.json. Check the project registry."}
    hit = False
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("name") == name and r.get("root"):
            hit = True
            if group:
                r["group"] = group
            else:
                r.pop("group", None)
    if not hit:
        return 404, {"error": "Unknown project."}
    tmp = WV_FLEETS_FILE.with_name(WV_FLEETS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    os.replace(tmp, WV_FLEETS_FILE)
    return 200, {"ok": True, "project": name, "group": group or "Other"}


def wv_mockup_path(tdir):
    """The ticket's mockup.html: the main checkout's copy, else the newest one in a worker worktree."""
    cands = [Path(tdir) / "mockup.html"]
    cands += [Path(p) for p in glob.glob(str(REPO_ROOT / ".claude" / "worktrees" / "*" / "specs" / "tickets" / Path(tdir).name / "mockup.html"))]
    found = [c for c in cands if c.is_file()]
    return max(found, key=lambda c: c.stat().st_mtime) if found else None


def wv_permission_roots():
    return [Path(str(_WV_BASE_ROOT))] + [Path(f["root"]) for f in wv_fleets() if wv_norm_root(f["root"]) != wv_norm_root(_WV_BASE_ROOT)]


def wv_permission_file(pid):
    """wv-neutral-hub: a request is written under the main checkout of the project its worker runs in, not under the hub"""
    for base in wv_permission_roots():
        p = base / "job" / "permissions" / f"{pid}.json"
        if PERMISSION_ID_RE.match(str(pid)) and p.is_file():
            return p
    return Path(str(REPO_ROOT)) / "job" / "permissions" / f"{pid}.json"


def wv_permissions():
    rows = []
    files = []
    for base in wv_permission_roots():
        pdir = base / "job" / "permissions"
        files += sorted(pdir.glob("*.json")) if pdir.is_dir() else []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if d.get("status") == "pending":
            rows.append({k: d.get(k) for k in ("id", "agent", "action", "resources", "cwd", "createdAt")})
    return rows

# Ticket 064: the app page's Content-Security-Policy. {nonce} is a fresh
# secrets.token_hex(16) per response; the page's own <script> tags carry it, so
# no other script (injected or inline handler) runs, and the page connects to and
# loads images from the dashboard origin only. It cannot be framed.
APP_CSP_TEMPLATE = (
    "default-src 'self'; script-src 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)

_HOST_HEADER_RE = re.compile(
    r"(?P<host>\[[^\[\]]*\]|[^:\[\]]+)(?::[0-9]{1,5})?"
)


def host_is_local_name(host) -> bool:
    """Ticket 064 (DNS rebinding): True when a Host header names this computer
    in a way a web page cannot fake. That is no Host at all (or a blank one),
    `localhost` (one trailing dot allowed), an IPv4 address, or a bracketed IPv6
    address, each with an optional :port. Any other name (rebind.test,
    127.0.0.1.nip.io, app.localhost, ...) is False. A DNS rebinding page needs a
    DNS name, so an IP literal cannot be rebound."""
    if host is None:
        return True
    text = str(host).strip().lower()
    if not text:
        return True
    m = _HOST_HEADER_RE.fullmatch(text)
    if m is None:
        return False
    name = m.group("host")
    if name in ("localhost", "localhost."):
        return True
    try:
        if name.startswith("["):
            if not name.endswith("]"):
                return False
            ipaddress.IPv6Address(name[1:-1])
        else:
            ipaddress.IPv4Address(name)
    except ValueError:
        return False
    return True

# client key -> {"count": <failed attempts>, "lockedUntil": <unix ts>,
# "last": <unix ts of the latest failure>, "seen": <fingerprints counted>}
# Plain in-memory dict: intentional reset on server restart.
_auth_failures = {}
_auth_state_lock = threading.Lock()


def _auth_overflow_key(kind: str) -> str:
    return AUTH_OVERFLOW_LAN_KEY if kind == "lan" else AUTH_OVERFLOW_PROXIED_KEY


def auth_register_failure(key, kind, now=None, fingerprint=None):
    """Count one failed credential under `key` (ticket 056, FR-2). Prunes
    expired entries first; when the table is full, a non-local key without an
    entry is counted under its kind's overflow entry instead.

    Ticket 057, FR-1: a wrong value counts once. `fingerprint` is the first 16
    hex chars of sha256(value); when the picked entry has already counted it,
    nothing changes and 0 is returned. Otherwise the failure counts and the
    count after it is returned. With fingerprint=None it always counts."""
    now = time.time() if now is None else now
    with _auth_state_lock:
        for k in [
            k for k, e in _auth_failures.items()
            if e["lockedUntil"] <= now and now - e["last"] >= AUTH_LOCKOUT_SECONDS
        ]:
            del _auth_failures[k]
        table_key = key
        if (
            key not in _auth_failures
            and kind != "local"
            and len(_auth_failures) >= AUTH_FAILURE_MAX_KEYS
        ):
            table_key = _auth_overflow_key(kind)
        entry = _auth_failures.setdefault(
            table_key, {"count": 0, "lockedUntil": 0.0, "last": now, "seen": []}
        )
        seen = entry.setdefault("seen", [])
        if fingerprint is not None and fingerprint in seen:
            return 0
        entry["count"] += 1
        entry["last"] = now
        if entry["count"] >= AUTH_FAILURE_THRESHOLD:
            entry["lockedUntil"] = now + AUTH_LOCKOUT_SECONDS
        if fingerprint is not None and len(seen) < AUTH_FAILURE_THRESHOLD:
            seen.append(fingerprint)
        return entry["count"]


def auth_is_locked(key, kind, now=None):
    """True while the key's entry is locked. A non-local key with no entry
    while the table is full is judged by its kind's overflow entry."""
    now = time.time() if now is None else now
    with _auth_state_lock:
        entry = _auth_failures.get(key)
        if (
            entry is None
            and kind != "local"
            and len(_auth_failures) >= AUTH_FAILURE_MAX_KEYS
        ):
            entry = _auth_failures.get(_auth_overflow_key(kind))
        return bool(entry and entry["lockedUntil"] > now)


def auth_lock_seconds_left(key, kind, now=None):
    """Whole seconds until the lock that refuses this key ends (ticket 057,
    FR-5), rounded up and clamped to 1..AUTH_LOCKOUT_SECONDS; 0 when
    auth_is_locked(key, kind, now) is false. Judges the key exactly as
    auth_is_locked does: its own entry, or its kind's overflow entry."""
    now = time.time() if now is None else now
    with _auth_state_lock:
        entry = _auth_failures.get(key)
        if (
            entry is None
            and kind != "local"
            and len(_auth_failures) >= AUTH_FAILURE_MAX_KEYS
        ):
            entry = _auth_failures.get(_auth_overflow_key(kind))
        if not entry or entry["lockedUntil"] <= now:
            return 0
        left = entry["lockedUntil"] - now
        whole = int(left)
        if left > whole:
            whole += 1
        return max(1, min(whole, AUTH_LOCKOUT_SECONDS))


def auth_lock_is_shared(key, kind, now=None):
    """True exactly when auth_is_locked(key, kind, now) is true and the entry
    that judges the key has its table key in AUTH_SHARED_KEYS (ticket 058,
    FR-1). That entry is the key's own entry or, for a non-local key with no
    entry while the table is full, its kind's overflow entry."""
    now = time.time() if now is None else now
    with _auth_state_lock:
        table_key = key
        entry = _auth_failures.get(key)
        if (
            entry is None
            and kind != "local"
            and len(_auth_failures) >= AUTH_FAILURE_MAX_KEYS
        ):
            table_key = _auth_overflow_key(kind)
            entry = _auth_failures.get(table_key)
        return bool(
            entry and entry["lockedUntil"] > now and table_key in AUTH_SHARED_KEYS
        )


def auth_register_success(key):
    """Forget this key's failures, except a shared entry (ticket 058, FR-4):
    the overflow entries and proxied:unknown are never reset by a success, so
    one visitor's valid requests never hand fresh guesses to the others who
    share the entry."""
    if key in AUTH_SHARED_KEYS:
        return
    with _auth_state_lock:
        _auth_failures.pop(key, None)


def auth_failure_table_size():
    with _auth_state_lock:
        return len(_auth_failures)


# --- Audit trail (ticket 015) -----------------------------------------------------
# Every POST /api/action call — success or failure — appends exactly one JSON
# line to job/audit.jsonl: {"ts","action","ticket","params","clientIpHash",
# "outcome","userAgent"}. The client IP is stored ONLY as sha256(ip)[:12];
# plaintext IPs never touch the file (FR-5). The file is created on demand,
# bounded to the last AUDIT_MAX_ENTRIES entries (FR-4), and audit-write
# failures are logged to stderr and never block the action (FR-1).

AUDIT_LOG_PATH = _CtxPath("job", "audit.jsonl")
AUDIT_MAX_ENTRIES = 5000
_audit_lock = threading.Lock()


def hash_client_ip(ip: str) -> str:
    """sha256 of the client IP, first 12 hex chars (FR-5). IPv4-mapped IPv6
    socket addresses are normalized so one client always hashes identically."""
    ip = (ip or "").strip()
    if ip.lower().startswith("::ffff:"):
        ip = ip[7:]
    if not ip:
        return ""
    return hashlib.sha256(ip.encode("utf-8")).hexdigest()[:12]


def hash_auth_log_addr(ip: str) -> str:
    """Salted address hash for [auth] log lines (ticket 058, FR-5): normalized
    like hash_client_ip(), sha256(AUTH_LOG_SALT + address)[:12]. The audit
    log keeps the unsalted hash_client_ip()."""
    ip = (ip or "").strip()
    if ip.lower().startswith("::ffff:"):
        ip = ip[7:]
    if not ip:
        return ""
    return hashlib.sha256(AUTH_LOG_SALT + ip.encode("utf-8")).hexdigest()[:12]


def safe_auth_log_path(path: str) -> str:
    """A request path made safe to log (ticket 058, FR-6): U+0000-U+001F and
    U+007F-U+009F removed, then cut to AUTH_LOG_PATH_MAX characters plus
    '...' when longer."""
    path = "".join(
        ch for ch in (path or "")
        if not (ord(ch) <= 0x1F or 0x7F <= ord(ch) <= 0x9F)
    )
    if len(path) > AUTH_LOG_PATH_MAX:
        path = path[:AUTH_LOG_PATH_MAX] + "..."
    return path


def append_audit_entry(action, ticket, params, client_ip, outcome, user_agent):
    """Append one audit line; bound the file to the last AUDIT_MAX_ENTRIES
    entries via the atomic temp-file + rename pattern (FR-4). Never raises:
    write failures are logged to stderr and never block the action (FR-1)."""
    entry = {
        "ts": utc_now_iso(),
        "action": str(action or ""),
        "ticket": str(ticket or ""),
        "params": params if isinstance(params, dict) else {},
        "clientIpHash": hash_client_ip(client_ip),
        "outcome": str(outcome or ""),
        "userAgent": str(user_agent or ""),
    }
    line = json.dumps(entry) + "\n"
    try:
        with _audit_lock:
            AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            # Tolerate a pre-existing file without a trailing newline (e.g.
            # hand-seeded): never concatenate two JSON objects onto one line.
            if AUDIT_LOG_PATH.is_file() and AUDIT_LOG_PATH.stat().st_size > 0:
                with open(AUDIT_LOG_PATH, "rb") as f:
                    f.seek(-1, os.SEEK_END)
                    if f.read(1) != b"\n":
                        line = "\n" + line
            with open(AUDIT_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line)
            # Bounding (FR-4): when the file exceeds the cap, rewrite it with
            # only the newest entries; os.replace makes the swap atomic.
            with open(AUDIT_LOG_PATH, "r", encoding="utf-8") as f:
                lines = f.readlines()
            if len(lines) > AUDIT_MAX_ENTRIES:
                tmp_path = AUDIT_LOG_PATH.parent / (AUDIT_LOG_PATH.name + ".tmp")
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.writelines(lines[-AUDIT_MAX_ENTRIES:])
                os.replace(tmp_path, AUDIT_LOG_PATH)
    except Exception as e:
        print(f"[audit] failed to append audit entry: {e}", file=sys.stderr)


def read_audit_tail(tail: int):
    """Last `tail` audit entries in file order — oldest first, newest last
    (FR-2). A missing file yields []; malformed lines are skipped."""
    if tail < 1:
        return []
    try:
        with _audit_lock:
            if not AUDIT_LOG_PATH.is_file():
                return []
            with open(AUDIT_LOG_PATH, "r", encoding="utf-8") as f:
                lines = f.readlines()
    except Exception as e:
        print(f"[audit] failed to read audit log: {e}", file=sys.stderr)
        return []
    entries = []
    for raw in lines[-tail:]:
        raw = raw.strip()
        if not raw:
            continue
        try:
            entries.append(json.loads(raw))
        except Exception:
            continue
    return entries


# --- Remote control intents (ticket 013) -------------------------------------------
# The dashboard server stays non-privileged: remote control actions only
# validate the request and write ONE intent file per ticket under
# job/control/. The router's observe->reconcile->dispatch cycle (003) is the
# sole consumer: it executes each intent, then deletes the file. One intent
# per ticket at a time — a new intent overwrites the file and refreshes
# issuedAt.

CONTROL_DIR = _CtxPath("job", "control")
CONTROL_ACTIONS = ("pause_ticket", "resume_ticket", "stop_worker", "rerun_checker", "approve_merge")


def resolve_ticket_dir(ticket_id):
    """Resolve a ticket id to its specs/tickets/NNN-* DIRECTORY, or None.

    The single resolver for every handler that reads or writes a ticket
    folder. Exact resolution only: the id must be 3+ ASCII digits, only
    directories named `{id}-*` match (sorted, first wins), and the result must
    live inside specs/tickets. Files (BOARD.md), bare prefixes ("01" vs
    013-*), full slugs, and traversal ("../../x") never resolve, so callers
    can answer 400 (malformed, see is_valid_ticket_id) or 404 (no folder)."""
    if not is_valid_ticket_id(ticket_id):
        return None
    try:
        root = (REPO_ROOT / "specs" / "tickets").resolve()
        for m in sorted(root.glob(f"{ticket_id}-*")):
            if m.is_dir() and m.resolve().is_relative_to(root):
                # Hand back the path under REPO_ROOT as configured (not the
                # symlink-resolved one) so relative_to(REPO_ROOT) keeps working.
                return REPO_ROOT / "specs" / "tickets" / m.name
    except Exception:
        return None
    return None


def find_ticket_folder(ticket_id: str):
    """Back-compat name for resolve_ticket_dir (control-action handlers)."""
    return resolve_ticket_dir(ticket_id)


def _ticket_num(entry) -> str:
    """Leading digit id of a ledger/intent entry ("013-remote-control" -> "013")."""
    m = re.match(r"\d+", str(entry).strip())
    return m.group(0) if m else ""


def get_paused_tickets() -> list:
    """Ticket ids in the router ledger's `paused` set (job/router-state.json).
    The key may be absent or the file missing/corrupt -> []. Entries may be
    "NNN" or "NNN-slug"; both normalize to NNN."""
    try:
        ledger = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
    except Exception:
        return []
    paused = ledger.get("paused") if isinstance(ledger, dict) else None
    if not isinstance(paused, list):
        return []
    out = []
    for e in paused:
        n = _ticket_num(e)
        if n and n not in out:
            out.append(n)
    return out


# Ticket 047: router pipeline stage of in-progress tickets, read-only.
PIPELINE_LEGACY_PHASES = {
    "reading-spec": "building", "implementing": "building", "delegating": "building",
    "testing": "building", "fixing": "building",
    "done": "worker-done", "blocked": "awaiting-user",
}
PIPELINE_LABELS = {
    "building": "building",
    "worker-done": "awaiting review",
    "reviewing": "in review",
    "changes-requested": "changes requested",
    "approved-awaiting-merge": "approved · awaiting merge",
    "merging": "merging",
    "held": "held",
    "paused": "paused",
    "awaiting-user": "needs your decision",
}


def get_answers() -> dict:
    """{"NNN": {"text","at","state","answered"}} from specs/tickets/*/user-decision.md.
    state: "delivered" when the router has passed that answer to the worker, else "saved". An answer stops counting as the
    current one 15 minutes after it was delivered (the worker may be asking something new) or 6 hours after it was saved."""
    out = {}
    try:
        ledger = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
    except Exception:
        ledger = {}
    fwd = {}
    for f in (ledger.get("forwardedDecisions") or []) if isinstance(ledger, dict) else []:
        if isinstance(f, dict):
            parts = str(f.get("path", "")).replace("\\", "/").split("/")
            if len(parts) >= 2 and str(f.get("submitted", "")):
                num = parts[-2].split("-", 1)[0]
                fwd[num] = max(fwd.get(num, ""), str(f["submitted"]))
    now = time.time()
    for p in glob.glob(str(REPO_ROOT / "specs" / "tickets" / "*" / "user-decision.md")):
        try:
            txt = Path(p).read_text(encoding="utf-8")
            num = Path(p).parent.name.split("-", 1)[0]
            m = re.search(r"\*\*Submitted:\*\*\s*(\S+)", txt)
            at = m.group(1) if m else ""
            body = txt.split("## Instructions", 1)[-1].strip()
            age = now - datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
            delivered = bool(fwd.get(num)) and fwd[num] >= at
            out[num] = {"text": body[:300], "at": at, "state": "delivered" if delivered else "saved", "answered": age < (900 if delivered else 21600)}
        except Exception:
            continue
    return out


def get_pipeline_state() -> dict:
    """Read-only pipeline map from job/router-state.json (ticket 047):
    {"NNN": {"phase", "label", "heldReason", "updatedAt"}}. Only these four
    fields leave the ledger. Never raises; a missing/unreadable/invalid ledger
    gives {}. Legacy heartbeat-style lastPhase values are mapped; tickets in
    `pendingDecisions` are always `awaiting-user`; unknown phases get no entry."""
    try:
        ledger = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
        if not isinstance(ledger, dict):
            return {}
        top_at = ledger.get("updatedAt")
        top_at = top_at.strip() if isinstance(top_at, str) else ""
        entries = {}
        dispatched = ledger.get("dispatched")
        if isinstance(dispatched, list):
            for e in dispatched:
                if not isinstance(e, dict):
                    continue
                n = _ticket_num(e.get("ticket"))
                if n:
                    entries[n] = e  # last entry wins
        phases = {}
        for n, e in entries.items():
            raw = e.get("lastPhase")
            phase = raw.strip().lower() if isinstance(raw, str) else ""
            phases[n] = PIPELINE_LEGACY_PHASES.get(phase, phase)
        pending = ledger.get("pendingDecisions")
        if isinstance(pending, list):
            for p in pending:
                if isinstance(p, str):
                    n = _ticket_num(p)
                    if n:
                        phases[n] = "awaiting-user"
        out = {}
        for n, phase in phases.items():
            if phase not in PIPELINE_LABELS:
                continue
            e = entries.get(n, {})
            held = ""
            if phase == "held":
                hr = e.get("heldReason")
                if isinstance(hr, str):
                    held = " ".join(hr.split())[:120].strip()
            label = PIPELINE_LABELS[phase]
            if phase == "held" and held:
                label = "held: " + held
            at = e.get("lastPhaseAt")
            at = at.strip() if isinstance(at, str) else ""
            at = (at or top_at)[:40].strip()
            out[n] = {"phase": phase, "label": label, "heldReason": held, "updatedAt": at}
        return out
    except Exception:
        return {}


def get_pending_intents(approval_targets=None) -> dict:
    """Not-yet-consumed intents: {ticketId: action} from job/control/*.json."""
    out = {}
    try:
        files = sorted(CONTROL_DIR.glob("*.json")) if CONTROL_DIR.is_dir() else []
    except Exception:
        return out
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            action = data.get("action") if isinstance(data, dict) else None
        except Exception:
            continue
        if action == "approve_merge" and approval_targets is not None:
            current = approval_targets.get(f.stem)
            if not current or current != data.get("target"):
                continue
        if action in CONTROL_ACTIONS:
            out[f.stem] = action
    return out


DISPATCH_INTENT_MAX_AGE_SECONDS = 3600
_DISPATCH_ISSUED_AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def get_dispatch_intent() -> "dict | None":
    """Ticket 080 (FR-4): the queued Dispatch now intent, for /api/state.

    None unless job/control/_dispatch.json exists and parses as a JSON object
    whose action is "dispatch". Otherwise {"issuedAt", "stale"}; stale mirrors
    the router's rule: issuedAt missing, not YYYY-MM-DDTHH:MM:SSZ, or more than
    3600 s old."""
    try:
        data = json.loads((CONTROL_DIR / "_dispatch.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("action") != "dispatch":
        return None
    issued = data.get("issuedAt")
    issued = issued if isinstance(issued, str) else ""
    stale = True
    if _DISPATCH_ISSUED_AT_RE.match(issued):
        try:
            when = datetime.strptime(issued, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            stale = (datetime.now(timezone.utc) - when).total_seconds() > DISPATCH_INTENT_MAX_AGE_SECONDS
        except Exception:
            stale = True
    return {"issuedAt": issued, "stale": stale}


def get_ticket_status_for_control(ticket_id: str) -> str:
    """Current canonical status of a ticket, for control-action rules.

    BOARD.md is the single source of truth; the ticket rd.md Status line is
    the fallback when the ticket has no board row yet."""
    for t in parse_board_md():
        if t.get("id") == ticket_id:
            return str(t.get("status", "")).lower()
    folder = find_ticket_folder(ticket_id)
    if folder:
        rd_path = folder / "rd.md"
        if rd_path.is_file():
            try:
                content = rd_path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                return ""
            m = re.search(r"\*\*Status:\*\*\s*([A-Za-z0-9_-]+)", content)
            if m:
                return m.group(1).lower()
    return ""


def write_control_intent(ticket_id: str, action: str, target=None) -> Path:
    """Write (or overwrite) the single intent file for a ticket (FR-2):
    the latest intent wins and refreshes issuedAt."""
    intent = {"action": action, "issuedAt": utc_now_iso(), "by": "dashboard"}
    if target is not None:
        intent["target"] = target
    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    path = CONTROL_DIR / f"{ticket_id}.json"
    # Atomic: temp file in the same dir, then os.replace — the router can
    # never read a half-written intent.
    fd, tmp = tempfile.mkstemp(dir=str(CONTROL_DIR), prefix=f".{ticket_id}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(intent) + "\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


# --- Watchdog scheduler (ticket 017) ------------------------------------------------
# Script-mode watchdog: a daemon thread runs watchdog-check.sh --json on
# startup and every watchdog.intervalSeconds (default 60, from
# specs/worker-fleet.config.json), parses the output and atomically rewrites
# job/watchdog-report.json:
#   {"ts": "<ISO-8601>", "stalls": [{"file","ageSec","ticket"}],
#    "ports": [{"port","listening"}], "decisions": ["<paths>"],
#    "anomalies": ["<strings>"]}
# That file is the contract between the scheduler and the router (router.md
# Step 0, script mode) and is served read-only by GET /api/watchdog.
# Any tick failure is logged to stderr and retried on the next tick — the
# scheduler can never crash the server (FR-1).
# Ticket 062: in script mode each tick also pushes new stall episodes through
# notify.sh (watchdog_stall), once per episode, remembered in
# job/watchdog-stall-pushes.json; in agent mode the analyst pushes instead.

WATCHDOG_REPORT_PATH = _CtxPath("job", "watchdog-report.json")
WATCHDOG_SCRIPT_PATH = _CtxPath(".claude", "scripts", "watchdog-check.sh")
WATCHDOG_STALL_PUSHES_PATH = _CtxPath("job", "watchdog-stall-pushes.json")
NOTIFY_SCRIPT_PATH = _CtxPath(".claude", "scripts", "notify.sh")
_watchdog_report_lock = threading.Lock()


def _empty_watchdog_report() -> dict:
    return {
        "ts": utc_now_iso(),
        "stalls": [],
        "ports": [],
        "decisions": [],
        "anomalies": [],
    }


def run_watchdog_check() -> dict:
    """Run watchdog-check.sh --json and return the parsed report.
    The script is committed executable (apply-setup.py re-asserts the +x
    bit), so it is invoked directly; a lost exec bit surfaces as a tick
    failure that is retried next tick (FR-1) rather than being silently
    papered over. Raises on any failure — callers handle the retry."""
    if not WATCHDOG_SCRIPT_PATH.is_file():
        raise FileNotFoundError(f"watchdog script missing: {WATCHDOG_SCRIPT_PATH}")
    res = subprocess.run(
        (["bash"] if os.name == "nt" else []) + [str(WATCHDOG_SCRIPT_PATH), "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"watchdog-check.sh --json exited {res.returncode}: {(res.stderr or '').strip()[:300]}"
        )
    report = json.loads(res.stdout)
    if not isinstance(report, dict):
        raise ValueError("watchdog-check.sh --json did not emit a JSON object")
    # Normalize the five-key contract defensively: the schema is the
    # interface to the router and the UI, so a missing key is filled in
    # rather than propagated.
    normalized = _empty_watchdog_report()
    normalized["ts"] = str(report.get("ts") or normalized["ts"])
    for key in ("stalls", "ports", "decisions", "anomalies"):
        value = report.get(key)
        normalized[key] = value if isinstance(value, list) else []
    return normalized


def write_watchdog_report(report: dict):
    """Atomically rewrite job/watchdog-report.json (temp file + rename) so
    a crash mid-write can never leave a half-written report behind."""
    with _watchdog_report_lock:
        WATCHDOG_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = WATCHDOG_REPORT_PATH.parent / (WATCHDOG_REPORT_PATH.name + ".tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        os.replace(tmp_path, WATCHDOG_REPORT_PATH)


def read_watchdog_report():
    """The last parsed report, or None when no tick has completed yet."""
    try:
        with _watchdog_report_lock:
            if not WATCHDOG_REPORT_PATH.is_file():
                return None
            with open(WATCHDOG_REPORT_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception as e:
        print(f"[watchdog] failed to read report: {e}", file=sys.stderr)
        return None


def get_watchdog_interval_seconds() -> int:
    """watchdog.intervalSeconds from config, re-read every cycle so live
    config edits (e.g. a short test interval) take effect on the next tick."""
    try:
        interval = int(get_config().get("watchdog", {}).get("intervalSeconds", 60))
    except Exception:
        interval = 60
    return max(1, interval)


def get_watchdog_mode() -> str:
    """watchdog.mode from config, re-read every tick: "agent" when the value,
    stripped and lower-cased, is "agent"; anything else (including a missing
    key) is "script" (ticket 062 FR-5)."""
    try:
        wd = get_config().get("watchdog", {})
        mode = str(wd.get("mode", "")) if isinstance(wd, dict) else ""
    except Exception:
        mode = ""
    return "agent" if mode.strip().lower() == "agent" else "script"


def _get_stall_threshold_seconds() -> float:
    try:
        wd = get_config().get("watchdog", {})
        minutes = float(wd.get("stallThresholdMinutes", 15)) if isinstance(wd, dict) else 15.0
    except Exception:
        minutes = 15.0
    return minutes * 60


def stall_push_candidates(report: dict, now: float, threshold_sec: float) -> dict:
    """The report's stalls that still deserve a push (ticket 062 FR-2), keyed
    by the report's `file`: {file: {"mtime": int, "idleMin": int, "ticket": "NNN"|""}}.
    The heartbeat is re-read from disk: it must still be older than the
    threshold, and its phase must be active and not blocked."""
    out = {}
    stalls = report.get("stalls") if isinstance(report, dict) else None
    for entry in stalls if isinstance(stalls, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str):
            continue
        rel = entry["file"]
        if not rel or os.path.isabs(rel) or ".." in Path(rel).parts:
            continue
        path = REPO_ROOT / rel
        try:
            st = path.stat()
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not path.is_file() or not isinstance(data, dict):
            continue
        idle, limit = stall_window(read_hook(path, data.get("ticket")), now, now - st.st_mtime, threshold_sec)
        if idle <= limit:
            continue
        phase = data.get("phase")
        if not is_active_phase(phase) or str(phase).strip().lower() == "blocked":
            continue
        m = re.match(r"^(\d{1,3})(?:-|$)", str(entry.get("ticket") or ""))
        out[rel] = {
            "mtime": int(st.st_mtime),
            "idleMin": int(idle // 60),
            "ticket": m.group(1).zfill(3) if m else "",
        }
    return out


def _read_stall_pushes():
    """(episodes, unreadable_reason). A missing file is an empty state."""
    try:
        raw = WATCHDOG_STALL_PUSHES_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, None
    except Exception as e:
        return {}, str(e)
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("episodes"), dict):
            raise ValueError('expected an object with an "episodes" object')
    except Exception as e:
        return {}, str(e)
    return {k: v for k, v in data["episodes"].items() if isinstance(v, dict)}, None


def _write_stall_pushes(episodes: dict):
    """Atomically rewrite job/watchdog-stall-pushes.json (temp file + rename)."""
    WATCHDOG_STALL_PUSHES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = WATCHDOG_STALL_PUSHES_PATH.parent / (WATCHDOG_STALL_PUSHES_PATH.name + ".tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({"episodes": episodes}, f, indent=2)
        os.replace(tmp_path, WATCHDOG_STALL_PUSHES_PATH)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _send_stall_push(rel: str, message: str, ticket: str):
    """Run notify.sh watchdog_stall (no shell, stdin closed, 60 s timeout).
    Runs in a daemon thread; every failure is logged, never raised."""
    cmd = ["bash", str(NOTIFY_SCRIPT_PATH), "watchdog_stall", message]
    if ticket:
        cmd.append(ticket)
    try:
        res = subprocess.run(
            cmd,
            cwd=REPO_ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if res.returncode != 0:
            reason = f"notify.sh exited {res.returncode}: {(res.stderr or '').strip()[:300]}"
            print(f"[watchdog] stall push failed: {rel}: {reason}", file=sys.stderr)
    except subprocess.TimeoutExpired:
        print(f"[watchdog] stall push failed: {rel}: notify.sh timed out after 60s", file=sys.stderr)
    except Exception as e:
        print(f"[watchdog] stall push failed: {rel}: {str(e)[:300]}", file=sys.stderr)


def push_watchdog_stalls(report: dict):
    """Push each new stall episode once (ticket 062). Script mode only: in
    agent mode the watchdog analyst pushes, so this neither pushes nor
    touches the state file. An episode is one heartbeat file plus its
    whole-second mtime; it is recorded before its push starts and forgotten
    on the first tick where the file is no longer a pushable stall."""
    if get_watchdog_mode() == "agent":
        return
    now = time.time()
    current = stall_push_candidates(report, now, _get_stall_threshold_seconds())
    episodes, unreadable = _read_stall_pushes()
    if unreadable is not None:
        print(f"[watchdog] stall push state unreadable, starting empty: {unreadable}", file=sys.stderr)
    before = json.dumps(episodes, sort_keys=True)
    for rel in [k for k in episodes if k not in current]:
        del episodes[rel]
    fresh = []
    for rel, cand in current.items():
        prev = episodes.get(rel)
        if prev is not None and prev.get("mtime") == cand["mtime"]:
            continue
        episodes[rel] = {"mtime": cand["mtime"], "ticket": cand["ticket"], "pushedAt": utc_now_iso()}
        fresh.append((rel, cand))
    if unreadable is not None or json.dumps(episodes, sort_keys=True) != before:
        _write_stall_pushes(episodes)
    for rel, cand in fresh:
        idle = cand["idleMin"]
        if cand["ticket"]:
            message = f"Ticket {cand['ticket']} stalled: heartbeat idle {idle} min"
            label = f"(ticket {cand['ticket']})"
        else:
            message = f"Worker stalled: {rel} heartbeat idle {idle} min"
            label = "(no ticket)"
        print(f"[watchdog] stall push: {rel} {label}, heartbeat idle {idle} min", file=sys.stderr)
        threading.Thread(
            target=_send_stall_push,
            args=(rel, message, cand["ticket"]),
            name="watchdog-stall-push",
            daemon=True,
        ).start()


def watchdog_scheduler_loop():
    while True:
        interval = get_watchdog_interval_seconds()
        try:
            report = run_watchdog_check()
            write_watchdog_report(report)
        except Exception as e:
            # Never crash the server: log and retry on the next tick (FR-1).
            print(f"[watchdog] scheduler tick failed (retrying next tick): {e}", file=sys.stderr)
        else:
            try:
                push_watchdog_stalls(report)
            except Exception as e:
                print(f"[watchdog] stall push failed: {e}", file=sys.stderr)
        time.sleep(interval)


def start_watchdog_scheduler():
    thread = threading.Thread(
        target=watchdog_scheduler_loop, name="watchdog-scheduler", daemon=True
    )
    thread.start()
    return thread


def get_config():
    cfg_path = REPO_ROOT / "specs" / "worker-fleet.config.json"
    if cfg_path.is_file():
        try:
            with open(cfg_path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def clean_project_name(raw):
    """Ticket 051 FR-1: plain ASCII, at most 40 characters, safe in HTML and
    in an HTTP header. Identical to notify.sh's helper of the same name."""
    if not isinstance(raw, str):
        return ""
    s = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"[^A-Za-z0-9._ -]+", "-", s)
    s = re.sub(r"-{2,}", "-", s)
    s = s.strip(" -.")
    return s[:40].strip(" -.")


def get_project_identity():
    """Ticket 051 FR-1: (name, source) for this project. The config's
    project.name wins when it cleans to something; otherwise the directory
    name of REPO_ROOT; otherwise 'project'. Read on every call."""
    cfg = get_config()
    project = cfg.get("project") if isinstance(cfg, dict) else None
    if isinstance(project, dict):
        name = clean_project_name(project.get("name"))
        if name:
            return name, "config"
    return clean_project_name(REPO_ROOT.name) or "project", "directory"


def _mask_secret(value) -> str:
    """Mask a secret as '****' plus its last 2 characters ('****' if too short)."""
    s = str(value) if value is not None else ""
    return "****" + s[-2:] if len(s) >= 4 else "****"


_SECRET_NAME_PARTS = ("secret", "password", "passwd", "webhook", "apikey")
# Ticket 063: the password in <scheme>://<user>:<password>@ (the user is kept).
# Ticket 075: a match starts only at the beginning of a run of scheme characters
# and the whole run is the scheme, so a long run is scanned once (linear time).
_USERINFO_PASSWORD_RE = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z0-9+.-]+://[^/@:\s]+:)([^/@\s]+)(@)")


def is_secret_key(name) -> bool:
    """Ticket 046: True when a config key name looks like it holds a secret."""
    n = str(name).lower().replace("_", "").replace("-", "")
    return n.endswith("token") or any(p in n for p in _SECRET_NAME_PARTS)


def _mask_all_values(obj):
    """Mask every string and number inside obj (bools, None and "" are kept)."""
    if isinstance(obj, dict):
        return {k: _mask_all_values(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_mask_all_values(v) for v in obj]
    if isinstance(obj, str):
        return _mask_secret(obj) if obj else obj
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        return _mask_secret(str(obj))
    return obj


def _mask_secret_params(s: str) -> str:
    """Ticket 082: mask the value of every secret-named `<delim><name>=<value>`.

    Gives exactly what re.sub with ([?&;#])([^&;#=\\s]+)=([^&;#\\s]+) gave: a
    parameter starts at ? & ; or #, its name runs to the first & ; # = or
    whitespace (so it may contain "?"), the value runs to the next & ; # or
    whitespace, and parameters are taken left to right without overlap. A plain
    forward scan, linear time: the end of the current name run is cached, so
    the starts inside one run of name characters reuse it.
    """
    n = len(s)
    out = []
    last = 0
    i = 0
    name_end = -1
    while i < n:
        if s[i] not in "?&;#":
            i += 1
            continue
        p = i + 1
        if p > name_end:
            e = p
            while e < n and s[e] not in "&;#=" and not s[e].isspace():
                e += 1
            name_end = e
        else:
            e = name_end
        if e > p and e < n and s[e] == "=":
            v = e + 1
            while v < n and s[v] not in "&;#" and not s[v].isspace():
                v += 1
            if v > e + 1:
                if is_secret_key(urllib.parse.unquote(s[p:e])):
                    out.append(s[last : e + 1])
                    out.append(_mask_secret(s[e + 1 : v]))
                    last = v
                i = v
                continue
        i += 1
    if not out:
        return s
    out.append(s[last:])
    return "".join(out)


def _mask_secret_queries(s: str) -> str:
    s = _USERINFO_PASSWORD_RE.sub(
        lambda m: m.group(1) + _mask_secret(m.group(2)) + m.group(3), s
    )
    return _mask_secret_params(s)


def redact_secrets(obj):
    """Ticket 046: copy of obj with secret-looking values masked (never mutates)."""
    if isinstance(obj, dict):
        return {
            k: (_mask_all_values(v) if is_secret_key(k) else redact_secrets(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_secrets(v) for v in obj]
    if isinstance(obj, str):
        return _mask_secret_queries(obj)
    return obj


def scrub_live_token(obj, token):
    """Ticket 046: copy of obj with every occurrence of the live token masked."""
    if not token:
        return obj
    masked = _mask_secret(token)
    if isinstance(obj, dict):
        return {k: scrub_live_token(v, token) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub_live_token(v, token) for v in obj]
    if isinstance(obj, str):
        return obj.replace(token, masked)
    return obj


def strip_token_param(url) -> str:
    """Ticket 046: drop every query parameter named exactly `token` from url."""
    s = str(url).strip() if url else ""
    if not s:
        return ""
    try:
        u = urllib.parse.urlsplit(s)
        kept = [p for p in u.query.split("&") if p and p.split("=", 1)[0] != "token"]
        return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, "&".join(kept), u.fragment))
    except Exception:
        return ""


# Ticket 063 FR-12: a hand-set token that does not look generated gets one warning.
GENERATED_TOKEN_RE = re.compile(r"[0-9a-f]{32,}")
WEAK_TOKEN_WARNING = (
    "the dashboard token in job/dashboard-auth.json does not look randomly generated "
    "(apply-setup.py generates 32 lowercase hex characters). A guessable token can be "
    "guessed through the tunnel, so regenerate it: "
    "python3 .claude/scripts/apply-setup.py --regenerate-token"
)
_weak_token_lock = threading.Lock()
_weak_token_last_digest = None


def token_looks_generated(token) -> bool:
    """True when the stripped token is 32 or more lowercase hex characters."""
    return GENERATED_TOKEN_RE.fullmatch(str(token).strip() if token is not None else "") is not None


def warn_if_weak_token(token) -> None:
    """Print WEAK_TOKEN_WARNING to stderr once per distinct weak token value. Never raises.

    Only the sha256 digest of the last non-empty token checked is kept, in memory.
    The token, any part of it and its length are never printed.
    """
    global _weak_token_last_digest
    try:
        t = str(token).strip() if token is not None else ""
        if not t:
            return
        digest = hashlib.sha256(t.encode("utf-8")).hexdigest()
        with _weak_token_lock:
            if digest == _weak_token_last_digest:
                return
            _weak_token_last_digest = digest
        if not token_looks_generated(t):
            print(f"[auth] warning: {WEAK_TOKEN_WARNING}", file=sys.stderr, flush=True)
    except Exception:
        pass


# Ticket 063 FR-1: one masking pass for every JSON response and every text evidence file.
SCRUB_MIN_SECRET_LENGTH = 8
_TOKEN_HEX_RE = re.compile(r"(token=)([0-9a-fA-F]{32,})", re.IGNORECASE)
_TOKEN_HEX_BYTES_RE = re.compile(rb"(token=)([0-9a-fA-F]{32,})", re.IGNORECASE)


def live_secret_values() -> list:
    """Live secrets to mask: the dashboard token and the resolved notification secrets.

    Returns a new list on every call, never raises. Values shorter than
    SCRUB_MIN_SECRET_LENGTH are dropped; each value is listed once, longest first
    (equal lengths in ascending order).
    """
    found = []
    try:
        token = get_auth_token()
        warn_if_weak_token(token)
        found.append(token)
        found.append(get_viewer_token(False))
        cfg = get_config()
        raw = cfg.get("notifications", {}).get("providers", []) if isinstance(cfg, dict) else []
        if isinstance(raw, list):
            for p in raw:
                if isinstance(p, dict):
                    found.append(resolve_notify_secret(p.get("botToken")))
                    found.append(resolve_notify_secret(p.get("webhook")))
    except Exception:
        pass
    values = {v for v in found if isinstance(v, str) and len(v) >= SCRUB_MIN_SECRET_LENGTH}
    return sorted(values, key=lambda v: (-len(v), v))


# Ticket 082 FR-4/FR-5: the shared pass also masks the password of every
# <scheme>://<user>:<password>@ (same span as _USERINFO_PASSWORD_RE). A password
# that already looks like a mask is kept, so masking twice equals masking once.
_USERINFO_PASSWORD_BYTES_RE = re.compile(
    rb"(?<![A-Za-z0-9+.-])([A-Za-z0-9+.-]+://[^/@:\s]+:)([^/@\s]+)(@)"
)
_ALREADY_MASKED_RE = re.compile(r"\*{4}.{0,2}")


def _mask_userinfo_password(m):
    password = m.group(2)
    if _ALREADY_MASKED_RE.fullmatch(password):
        return m.group(0)
    return m.group(1) + _mask_secret(password) + m.group(3)


def _mask_userinfo_password_bytes(m):
    password = m.group(2).decode("utf-8", "surrogateescape")
    if _ALREADY_MASKED_RE.fullmatch(password):
        return m.group(0)
    return m.group(1) + _mask_secret(password).encode("utf-8", "surrogateescape") + m.group(3)


def _scrub_string(s: str, secrets_list) -> str:
    for value in secrets_list:
        if value:
            s = s.replace(value, _mask_secret(value))
    s = _TOKEN_HEX_RE.sub(lambda m: m.group(1) + _mask_secret(m.group(2)), s)
    return _USERINFO_PASSWORD_RE.sub(_mask_userinfo_password, s)


def scrub_secrets(obj, secrets):
    """Copy of obj with every live secret, `token=<32+ hex>` value and credential-URL
    password masked, keys included."""
    if isinstance(obj, str):
        return _scrub_string(obj, secrets)
    if isinstance(obj, dict):
        return {
            (_scrub_string(k, secrets) if isinstance(k, str) else k): scrub_secrets(v, secrets)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [scrub_secrets(v, secrets) for v in obj]
    return obj


def scrub_secret_bytes(data: bytes, secrets) -> bytes:
    """Bytes version of scrub_secrets: every other byte (invalid UTF-8 too) is kept."""
    for value in secrets:
        if value:
            data = data.replace(value.encode("utf-8"), _mask_secret(value).encode("utf-8"))
    data = _TOKEN_HEX_BYTES_RE.sub(
        lambda m: m.group(1) + _mask_secret(m.group(2).decode("ascii")).encode("ascii"), data
    )
    return _USERINFO_PASSWORD_BYTES_RE.sub(_mask_userinfo_password_bytes, data)


def _ntfy_display_target(target) -> str:
    """ntfy topic or URL as configured; URL userinfo and query string are dropped."""
    s = str(target) if target is not None else ""
    if s.startswith(("http://", "https://")):
        try:
            u = urllib.parse.urlsplit(s)
            host = u.hostname or ""
            if ":" in host:
                host = f"[{host}]"
            if u.port:
                host += f":{u.port}"
            return urllib.parse.urlunsplit((u.scheme, host, u.path, "", ""))
        except Exception:
            return "****"
    return s


_NOTIFY_SECRET_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_NOTIFY_SECRET_ENV_RE = re.compile(r"WORKER_FLEET_[A-Z0-9_]{1,64}")


def resolve_notify_secret(value) -> str:
    """Ticket 048: resolve a notification secret field to its value, or "" when it cannot be.

    value is an inline non-empty string/int, {"secretRef": "<id>"} (looked up in
    REPO_ROOT/job/notify-secrets.json on each call) or {"env": "WORKER_FLEET_<NAME>"} (this
    process's environment). Anything unresolvable or invalid gives "". Never raises.
    """
    try:
        if isinstance(value, dict):
            if len(value) != 1:
                return ""
            ref = value.get("secretRef")
            if isinstance(ref, str) and _NOTIFY_SECRET_ID_RE.fullmatch(ref):
                with open(_WV_BASE_ROOT / "job" / "notify-secrets.json", "r", encoding="utf-8") as fh:
                    found = json.load(fh).get("secrets", {}).get(ref)
                return found.strip() if isinstance(found, str) else ""
            name = value.get("env")
            if isinstance(name, str) and _NOTIFY_SECRET_ENV_RE.fullmatch(name):
                return os.environ.get(name, "").strip()
            return ""
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            return ""
        return str(value).strip()
    except Exception:
        return ""


def get_notifications_summary(cfg) -> dict:
    """Ticket 012 FR-6: masked view of notifications.providers[] for /api/state.

    botToken, webhook and chatId are never returned. Malformed entries never raise.
    Ticket 048: a secretRef/env secret is resolved first, so the mask shows the real last 2 characters.
    """
    providers = []
    try:
        raw = cfg.get("notifications", {}).get("providers", []) if isinstance(cfg, dict) else []
        if not isinstance(raw, list):
            raw = []
        for p in raw:
            try:
                if not isinstance(p, dict):
                    providers.append({"type": "unknown", "target": "****", "events": "all"})
                    continue
                ptype = p.get("type")
                events = p.get("events", "all")
                if events != "all" and not (isinstance(events, list) and all(isinstance(e, str) for e in events)):
                    events = "all"
                if ptype == "ntfy":
                    target = _ntfy_display_target(p.get("target"))
                elif ptype == "telegram":
                    target = _mask_secret(resolve_notify_secret(p.get("botToken")))
                elif ptype == "slack":
                    target = _mask_secret(resolve_notify_secret(p.get("webhook")))
                else:
                    providers.append({"type": "unknown", "target": "****", "events": events})
                    continue
                providers.append({"type": ptype, "target": target, "events": events})
            except Exception:
                providers.append({"type": "unknown", "target": "****", "events": "all"})
    except Exception:
        providers = []
    return {"providers": providers}


def get_auth_token():
    """Read the dashboard auth token.

    The token's single source is the gitignored `job/dashboard-auth.json`
    (written by `apply-setup.py`). The tracked `specs/worker-fleet.config.json`
    never carries the token; any value previously committed there is burned
    and rotated by `apply-setup.py`.
    """
    auth_file = _WV_BASE_ROOT / "job" / "dashboard-auth.json"
    if auth_file.is_file():
        try:
            with open(auth_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("authToken", "").strip()
        except Exception:
            pass
    return ""


def get_viewer_token(create=True):
    """The read-only token in job/dashboard-auth.json (viewerToken), created on first use."""
    auth_file = _WV_BASE_ROOT / "job" / "dashboard-auth.json"
    try:
        data = json.loads(auth_file.read_text(encoding="utf-8"))
    except Exception:
        return ""
    tok = str(data.get("viewerToken", "")).strip()
    if tok or not create or not data.get("authToken"):
        return tok
    tok = secrets.token_hex(16)
    data["viewerToken"] = tok
    wv_atomic_write(auth_file, json.dumps(data, indent=2) + "\n")
    return tok


def wv_rotate_viewer():
    auth_file = _WV_BASE_ROOT / "job" / "dashboard-auth.json"
    data = json.loads(auth_file.read_text(encoding="utf-8"))
    data["viewerToken"] = secrets.token_hex(16)
    wv_atomic_write(auth_file, json.dumps(data, indent=2) + "\n")
    return 200, {"ok": True, "note": "Old read-only links no longer work."}


def get_tunnel_url():
    url_file = _WV_BASE_ROOT / "job" / "dashboard-url.txt"
    if url_file.is_file():
        try:
            return strip_token_param(url_file.read_text(encoding="utf-8").strip())
        except Exception:
            pass
    return ""


def get_tunnel_provider() -> str:
    """The configured tunnel provider (ticket 056): "cloudflared" or "ngrok",
    else "local". Read on every call; never raises."""
    try:
        provider = get_config().get("dashboard", {}).get("tunnel", {}).get("provider")
        if isinstance(provider, str):
            name = provider.strip().lower()
            if name in ("cloudflared", "ngrok"):
                return name
    except Exception:
        pass
    return "local"


def check_port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.15) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            s.connect((host, port))
            return True
        except (socket.timeout, ConnectionRefusedError, OSError):
            return False


# --- Dev Ports worker rows (ticket 045) ----------------------------------------
def _ticket_number(ticket) -> str:
    """Leading digits of a heartbeat ticket; else the stripped string; else '?'."""
    s = str(ticket if ticket is not None else "").strip()
    m = re.match(r"^(\d+)", s)
    return m.group(1) if m else (s or "?")


def _valid_port(value):
    """An int, or a string of digits, in 1-65535 (a bool does not count); else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        port = value
    elif isinstance(value, str) and value.isascii() and value.isdigit():
        port = int(value)
    else:
        return None
    return port if 1 <= port <= 65535 else None


def _ledger_ports() -> dict:
    """Ticket number -> port of the first `dispatched` ledger entry that has one.

    The ledger is only a port fallback: a missing or unreadable file gives {}.
    """
    ports = {}
    try:
        raw = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
        entries = raw.get("dispatched") if isinstance(raw, dict) else None
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            num = _ticket_number(entry.get("ticket"))
            if num in ports:
                continue
            ports[num] = _valid_port(entry.get("port"))
    except Exception:
        return {}
    return ports


def build_worker_port_rows(workers) -> list:
    """One Dev Ports row per active heartbeat. Whether the port listens only
    sets `online` (dev server up); it never decides whether the row exists."""
    ledger = _ledger_ports()
    rows = []
    for w in workers:
        if not isinstance(w, dict) or not w.get("isActive"):
            continue
        if w.get("role") == "writer":
            continue  # a ticket writer has no dev port (ticket 070)
        num = _ticket_number(w.get("ticket"))
        port = _valid_port(w.get("port"))
        if port is None:
            port = ledger.get(num)
        label = f"Worker {num} ({port})" if port is not None else f"Worker {num} (no port)"
        rows.append((num, str(w.get("file") or ""), {
            "kind": "worker",
            "ticket": num,
            "phase": str(w.get("phase") if w.get("phase") is not None else ""),
            "port": port,
            "label": label,
            "online": check_port_listening(port) if port is not None else False,
            "running": True,
            "stalled": bool(w.get("isStalled")),
            "heartbeatAgeSec": w.get("heartbeatAgeSec"),
        }))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in rows]


# Canonical ticket status enum — the single source of truth is the
# `Status` column of specs/tickets/BOARD.md. Every surface (board, agents,
# dashboard server, UI) must use exactly these values. Derived display state
# (e.g. a stalled-worker badge) may be computed for rendering but is never
# persisted to the board. `/write-tickets` writes `specifying` while a ticket
# writer is writing the ticket, and flips it to `draft` when the writer finishes.
TICKET_STATUSES = (
    "specifying",
    "draft",
    "ready",
    "in-progress",
    "blocked",
    "done",
    "failed",
    "budget-exceeded",
    "in-review",
    "designing",
    "todo",
    "delivering",
    "awaiting-merge",
)

# Ticket priority enum (ticket 006). P1 is the default: a missing or
# malformed Prio value on a board row degrades to P1 so legacy 5-column
# boards keep working.
TICKET_PRIORITIES = ("P0", "P1", "P2")
DEFAULT_TICKET_PRIORITY = "P1"


def normalize_ticket_priority(raw: str) -> str:
    """Return a canonical priority for a raw Prio cell: `P0|P1|P2`, or the
    default `P1` when the value is missing or not in the enum."""
    value = str(raw or "").strip().upper()
    return value if value in TICKET_PRIORITIES else DEFAULT_TICKET_PRIORITY


# A markdown table separator row such as `| --- | :---: | --- |`. Matching the
# whole row (not just a `---` substring) keeps a ticket title containing `---`
# from being mistaken for the separator and skipped.
BOARD_SEPARATOR_RE = re.compile(r"^\|[\s:-]+(\|[\s:-]+)+\|?$")

# Serializes every read-modify-write of specs/tickets/BOARD.md performed by the
# dashboard's action handlers (set_ticket_status, set_ticket_priority).
_board_lock = threading.Lock()


def write_board_atomic(board_path, text: str) -> None:
    """Replace the board file atomically: write a temp file in the same
    directory, fsync, then `os.replace` so readers never see a partial board."""
    board_path = Path(board_path)
    tmp = board_path.with_name(f".{board_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, board_path.stat().st_mode & 0o7777)
        except OSError:
            pass
        os.replace(tmp, board_path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


_RD_HEADER_STATUS_RE = re.compile(r"\*\*Status:\*\* [A-Za-z0-9_-]+")


def set_rd_header_status(rd_path, new_status: str) -> bool:
    """Set the status word on the header status line of a ticket's rd.md.

    The header line is the first line starting with `**Status:** ` at column 1
    that comes before the first `## ` heading. Only the status word on that
    line changes; every other byte stays the same. When there is no such line
    (or the text is already right) the file is not written. Returns True when
    the file was rewritten (atomically, via write_board_atomic)."""
    rd_path = Path(rd_path)
    # Bytes in, str out: no newline translation, so line endings survive.
    text = rd_path.read_bytes().decode("utf-8")
    pos = 0
    for line in text.split("\n"):
        if line.startswith("## "):
            return False
        if line.startswith("**Status:** "):
            m = _RD_HEADER_STATUS_RE.match(line)
            if not m:
                return False
            new_text = text[:pos] + f"**Status:** {new_status}" + text[pos + m.end():]
            if new_text == text:
                return False
            write_board_atomic(rd_path, new_text)
            return True
        pos += len(line) + 1
    return False


def parse_board_md():
    """Parse specs/tickets/BOARD.md rows.

    The board file is the single source of truth for ticket status: the
    status recorded here is one of the canonical `TICKET_STATUSES` values
    and is passed through verbatim (lowercased) so every consumer sees the
    same vocabulary. The optional `Prio` column (`P0|P1|P2`, between `Mode`
    and `Runs`) defaults to `P1` when missing or invalid.

    Each ticket also carries the dependency edges parsed from its Runs
    cell: `deps` lists the ticket ids this row runs after (direct edges,
    exactly as written — dangling references are kept verbatim), and
    `dependents` lists the ids of the rows that run after this one.
    Both are direct edges only; no transitive closure is computed.
    """
    board_path = REPO_ROOT / "specs" / "tickets" / "BOARD.md"
    if not board_path.is_file():
        return []

    tickets = []
    with open(board_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    in_table = False
    for line in lines:
        line_clean = line.strip()
        if BOARD_SEPARATOR_RE.match(line_clean):
            in_table = True
            continue
        if in_table and line_clean.startswith("|"):
            parts = _wv_board_cells(line_clean)
            if len(parts) >= 5:
                tid, title, status, mode = parts[0], parts[1], parts[2], parts[3]
                # Prio sits between Mode and Runs; legacy 5-column rows
                # simply have no such cell and degrade to the default P1.
                prio = normalize_ticket_priority(parts[4]) if len(parts) >= 6 else DEFAULT_TICKET_PRIORITY
                # Runs is the LAST column of the row, so extra middle
                # columns (e.g. a priority column) are tolerated and the
                # dependency text is still found.
                runs = parts[-1]
                if tid and tid != "#":
                    tdir_found = resolve_ticket_dir(tid)
                    folders = [tdir_found] if tdir_found else []
                    folder_name = folders[0].name if folders else f"{tid}-{title.lower().replace(' ', '-')}"
                    tickets.append({
                        "id": tid,
                        "title": title,
                        "status": status,
                        "mode": mode.lower(),
                        "prio": prio,
                        "runs": runs,
                        "folder": folder_name,
                        "hasFolder": bool(folders),
                    })

    # Dependency edges (ticket 016): direct edges only, as written.
    by_id = {t["id"]: t for t in tickets}
    for t in tickets:
        t["deps"] = parse_runs_deps(t["runs"])
        t["dependents"] = []
    for t in tickets:
        for dep in t["deps"]:
            parent = by_id.get(dep)
            if parent is not None and t["id"] not in parent["dependents"]:
                parent["dependents"].append(t["id"])
    return tickets


# Ticket 092: the done time of a finished ticket is the `finishedAt` of its results.json (read only).
DONE_AT_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", re.ASCII)
_DONE_AT_CACHE: dict = {}
_DONE_AT_CACHE_MAX = 1024


def read_done_at(ticket):
    """`finishedAt` of the ticket's results.json when it is a strict UTC time, else None.

    Valid only for a done ticket whose folder holds a results.json that is a JSON
    object with a `finishedAt` of exactly the form YYYY-MM-DDTHH:MM:SSZ that is a
    real date and time. Never raises; writes nothing. A parsed file is cached by
    its path, size and modification time."""
    try:
        if str(ticket.get("status", "")).lower() != "done" or not ticket.get("hasFolder"):
            return None
        path = REPO_ROOT / "specs" / "tickets" / str(ticket.get("folder", "")) / "results.json"
        st = path.stat()
        if not path.is_file():
            return None
        key = str(path)
        sig = (st.st_size, st.st_mtime_ns)
        hit = _DONE_AT_CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
        value = None
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            raw = doc.get("finishedAt") if isinstance(doc, dict) else None
            if isinstance(raw, str) and DONE_AT_RE.fullmatch(raw):
                datetime(int(raw[0:4]), int(raw[5:7]), int(raw[8:10]), int(raw[11:13]), int(raw[14:16]), int(raw[17:19]))
                value = raw
        except Exception:
            value = None
        if len(_DONE_AT_CACHE) >= _DONE_AT_CACHE_MAX:
            _DONE_AT_CACHE.clear()
        _DONE_AT_CACHE[key] = (sig, value)
        return value
    except Exception:
        return None


def wv_evidence_dirs(tdir):
    """Evidence folders of a ticket: the main checkout's, then the same ticket's folder in each of its
    git worktrees (a worker keeps its evidence there until delivery). The main checkout wins a name clash."""
    dirs = [Path(tdir) / "evidence"]
    try:
        out = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=str(REPO_ROOT), capture_output=True,
                             text=True, timeout=15, creationflags=WV_NOWIN).stdout
        root = Path(str(REPO_ROOT)).resolve()
        for line in out.splitlines():
            if line.startswith("worktree "):
                wt = Path(line[len("worktree "):].strip())
                try:
                    if wt.resolve() == root:
                        continue
                except Exception:
                    continue
                cand = wt / "specs" / "tickets" / Path(tdir).name / "evidence"
                if cand.is_dir() and cand not in dirs:
                    dirs.append(cand)
    except Exception:
        pass
    return dirs


def wv_evidence_file(tdir, filename):
    """The evidence file `filename` of a ticket from the first folder that has it, or None."""
    for d in wv_evidence_dirs(tdir):
        f = d / filename
        try:
            if f.is_file() and f.resolve().is_relative_to(d.resolve()):
                return f
        except Exception:
            continue
    return None


def get_worktrees():
    worktrees = []
    try:
        res = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            current_wt = {}
            for line in res.stdout.splitlines():
                line = line.strip()
                if line.startswith("worktree "):
                    if current_wt:
                        worktrees.append(current_wt)
                    current_wt = {"path": line.split(" ", 1)[1]}
                elif line.startswith("HEAD "):
                    current_wt["commit"] = line.split(" ", 1)[1][:8]
                elif line.startswith("branch "):
                    current_wt["branch"] = line.split(" ", 1)[1].replace("refs/heads/", "")
                elif line == "bare":
                    current_wt["bare"] = True
            if current_wt:
                worktrees.append(current_wt)
    except Exception:
        pass
    return worktrees


def wv_worktree_folders():
    """The path and branch of every worktree of REPO_ROOT, read from its .git folder: starting git once per project took seconds with many
    projects. Anything unusual (no .git folder here, a file that cannot be read) is left to git."""
    root = Path(str(REPO_ROOT))
    git = root / ".git"

    def branch(head):
        text = head.read_text(encoding="utf-8").strip()
        return {"branch": text[len("ref: refs/heads/"):]} if text.startswith("ref: refs/heads/") else {}
    try:
        if not git.is_dir():
            return get_worktrees()
        out = [dict({"path": str(root).replace("\\", "/")}, **branch(git / "HEAD"))]
        admin = git / "worktrees"
        for d in sorted(admin.iterdir()) if admin.is_dir() else ():
            if not (d / "gitdir").is_file():
                continue
            link = (d / "gitdir").read_text(encoding="utf-8").strip()
            link = link if os.path.isabs(link) else os.path.normpath(str(d / link))
            out.append(dict({"path": os.path.dirname(link).replace("\\", "/")}, **branch(d / "HEAD")))
        return out
    except (OSError, ValueError):
        return get_worktrees()


def parse_worktree_ticket_id(branch: str, wt_path: str) -> str:
    """Parse the full ticket id from a worktree's branch or directory name."""
    for source in (branch or "", Path(wt_path).name if wt_path else ""):
        m = TICKET_ID_RE.search(source or "")
        if m:
            return m.group(0)
    return ""


def is_active_phase(phase) -> bool:
    """A heartbeat is active unless its phase is terminal (done/failed) or empty."""
    return str(phase or "").strip().lower() not in ("done", "failed", "")


def get_swarm_state() -> dict:
    """Swarm-wide status from job/swarm-state.json; defaults to running."""
    default = {"status": "running", "cause": "", "since": ""}
    try:
        raw = json.loads((REPO_ROOT / "job" / "swarm-state.json").read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default
        raw_status = str(raw.get("status", "")).lower()
        status = raw_status if raw_status in ("degraded", "paused") else "running"
        return {
            "status": status,
            "cause": str(raw.get("cause") or ""),
            "since": str(raw.get("since") or ""),
        }
    except Exception:
        return default


def _json_object(text):
    """The parsed JSON object, or None when the text is not a JSON object. Never raises."""
    try:
        doc = json.loads(text)
    except Exception:
        return None
    return doc if isinstance(doc, dict) else None


def _read_text_or_empty(path) -> str:
    """The file's text, or "" when it cannot be read. Never raises."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except Exception:
        return ""


# Only these hook-status.json fields leave the server (never transcriptPath or sessionId).
HOOK_PUBLIC_FIELDS = ("kind", "lastTool", "state", "attention", "updatedAt", "lastActivityAt", "toolRunning")
HOOK_DONE_SUBAGENTS = ("tester", "reviewer")


def hook_public_view(doc):
    """The part of a hook-status.json object that /api/state serves, or None.
    String fields only, plus `subagentsDone`: which of tester and reviewer have
    a SubagentStop entry, in that order."""
    if not isinstance(doc, dict):
        return None
    out = {k: (doc.get(k) if isinstance(doc.get(k), str) else None) for k in HOOK_PUBLIC_FIELDS}
    subagents = doc.get("subagents")
    seen = {
        str(s.get("type", "")).strip().lower()
        for s in (subagents if isinstance(subagents, list) else [])
        if isinstance(s, dict)
    }
    out["subagentsDone"] = [t for t in HOOK_DONE_SUBAGENTS if t in seen]
    return out


def is_ticket_ref(value, tid: str) -> bool:
    """True when a `ticket` value names ticket `tid`: the id itself or
    `<id>-slug` (never a bare prefix: 012 vs 0123)."""
    value = str(value)
    return value == tid or value.startswith(tid + "-")


def worker_belongs_to_ticket(w, tid: str) -> bool:
    """A heartbeat belongs to a ticket when it is not a writer's and its `ticket` names the id."""
    return w.get("role") != "writer" and is_ticket_ref(w.get("ticket", ""), tid)


def merge_gate_state(ticket_id: str, pipeline=None, pending=None) -> str:
    """The merge-gate state of a ticket: 'merging' (ledger phase), 'approved'
    (an approve_merge intent is queued in job/control/<id>.json) or ''.
    `merging` wins when both hold."""
    pipeline = get_pipeline_state() if pipeline is None else pipeline
    if (pipeline.get(ticket_id) or {}).get("phase") == "merging":
        return "merging"
    pending = get_pending_intents() if pending is None else pending
    return "approved" if pending.get(ticket_id) == "approve_merge" else ""


# The git results of the merge summary, cached per branch while neither the
# branch HEAD nor the main HEAD moves: {(kind, branch): ((branch HEAD, main HEAD), value)}.
_MERGE_GIT_CACHE: dict = {}
_MERGE_GIT_CACHE_MAX = 1024


def merge_cache_sig(branch: str, worktrees):
    """(branch HEAD, main HEAD) from the worktree list, or None when either
    commit is not in it (the caller then skips the cache). No git call."""
    heads = {wt["branch"]: wt["commit"] for wt in worktrees if wt.get("branch") and wt.get("commit")}
    head, main = heads.get(str(branch or "").strip()), heads.get("main")
    return (head, main) if head and main else None


def _merge_git_cached(kind: str, branch: str, sig, args):
    """stdout of `git <args>` when it exits 0, else None. A finished run is
    cached under (kind, branch) for as long as `sig` stays the same; a run that
    could not finish (timeout, no git) is not cached. Never raises."""
    key = (kind, branch)
    if sig is not None:
        hit = _MERGE_GIT_CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    try:
        res = subprocess.run(
            ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, timeout=5,
        )
    except Exception:
        return None
    value = res.stdout if res.returncode == 0 else None
    if sig is not None:
        if len(_MERGE_GIT_CACHE) >= _MERGE_GIT_CACHE_MAX:
            _MERGE_GIT_CACHE.clear()
        _MERGE_GIT_CACHE[key] = (sig, value)
    return value


def read_results_doc(ticket, branch: str, wt_path: str, sig=None, *, pinned=False):
    """results.json of a ticket as a dict, or None. Sources, in order: the
    worker's worktree, `git show <branch>:...` (the worker commits results.json
    on its branch, so it is not in the main checkout until after the merge),
    then the main checkout. Never raises."""
    rel = "specs/tickets/{}/results.json".format(str(ticket.get("folder", "")))
    branch = str(branch or "").strip()
    sources = []
    if wt_path and not pinned:
        sources.append(lambda: _read_text_or_empty(Path(wt_path) / rel))
    if branch and not branch.startswith("-"):
        sources.append(lambda: _merge_git_cached("show:" + rel, branch, sig, ["show", "{}:{}".format(branch, rel)]))
    if not pinned:
        sources.append(lambda: _read_text_or_empty(REPO_ROOT / rel))
    for read in sources:
        doc = _json_object(read())
        if doc is not None:
            return doc
    return None


def find_merge_sources(tid: str, workers, worktrees):
    """(branch, worktree path) for an awaiting-merge ticket. The worker's
    heartbeat wins over the worktree list. Without a heartbeat branch, only a
    fleet worktree (`isFleet`) whose branch carries the ticket number is taken:
    any other git worktree is never a merge source."""
    branch, wt_path = "", ""
    for w in workers:
        if worker_belongs_to_ticket(w, tid) and not w.get("superseded") and w.get("branch"):
            branch = str(w["branch"])
            wt_path = str(w.get("worktree") or "")
            break
    boundary = re.compile(r"(?<!\d)" + re.escape(tid) + r"(?!\d)")
    for wt in worktrees:
        if wt.get("isMain") or not wt.get("branch"):
            continue
        if branch:
            if wt["branch"] == branch:
                wt_path = wt_path or str(wt.get("path") or "")
                break
        elif wt.get("isFleet") is True and boundary.search(wt["branch"]):
            branch, wt_path = wt["branch"], str(wt.get("path") or "")
            break
    return branch, wt_path


def read_merge_summary(ticket, branch: str, wt_path: str = "", sig=None, *, target=None):
    """The /api/state `merge` block of an awaiting-merge ticket. When results.json
    is missing or corrupt the block still carries the real diffStat, with
    `automated: null`, zero checks and `resultsMissing: true`; it is None only
    when neither results nor a branch can be found. `sig` is the cache
    signature of the branch (merge_cache_sig), None for no cache. Never raises."""
    try:
        doc = read_results_doc(ticket, branch, wt_path, sig, pinned=target is not None)
        if doc is None and not str(branch or "").strip():
            return None
        found = doc or {}
        checks = found.get("checks")
        checks = checks if isinstance(checks, list) else []
        reviewer = found.get("reviewer")
        automated = found.get("automated")
        summary = {
            "automated": found.get("automated"),
            "checksPassed": sum(
                1 for c in checks
                if isinstance(c, dict) and str(c.get("status", "")).upper() == "PASS"
            ),
            "checksTotal": len(checks),
            "reviewer": reviewer if isinstance(reviewer, str) else "",
            "diffStat": git_diff_stat_summary(branch, sig),
        }
        if doc is None:
            summary["resultsMissing"] = True
        elif (target and reviewer == "APPROVED" and doc.get("branch") == target["branch"]
              and is_ticket_ref(doc.get("ticket"), ticket["id"])
              and isinstance(automated, dict)
              and all(automated.get(key) in ("PASS", "SKIP") for key in ("build", "lint", "test", "typecheck"))
              and checks and summary["checksPassed"] == len(checks)):
            summary["target"] = target
        return summary
    except Exception:
        return None


def approval_summary(ticket, workers=(), worktrees=()):
    """A ledger entry is authoritative. Never substitute another attempt's evidence."""
    tid = ticket["id"]
    try:
        entry = landing.dispatch(REPO_ROOT, tid)
    except FileNotFoundError:
        entry = None
    except (OSError, ValueError, TypeError):
        return None
    if entry:
        target = landing.verified_target(REPO_ROOT, tid, entry)
        if not target:
            return None
        # The immutable SHA identifies both the results and the diff. Ignore dirty worktrees.
        sig = merge_cache_sig(target["branch"], worktrees)
        return read_merge_summary(ticket, target["commit"], sig=sig, target=target)
    # Legacy summaries remain readable, but carry no approvable target.
    branch, wt_path = find_merge_sources(tid, workers, worktrees)
    return read_merge_summary(ticket, branch, wt_path, merge_cache_sig(branch, worktrees))


def git_diff_stat_summary(branch: str, sig=None) -> str:
    """The summary line of `git diff --shortstat main...<branch>`; "" when the branch is unknown or git fails."""
    branch = str(branch or "").strip()
    if not branch or branch.startswith("-"):
        return ""
    out = _merge_git_cached("stat", branch, sig, ["diff", "--shortstat", f"main...{branch}"])
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def get_ledger_links() -> dict:
    """{"NNN": link} from the router ledger's `dispatched` entries: only a
    string `link` starting with claude:// or https:// is passed on. Never
    raises; a missing or malformed ledger gives {}."""
    try:
        ledger = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
        out = {}
        for e in ledger.get("dispatched") or []:
            if not isinstance(e, dict):
                continue
            n = _ticket_num(e.get("ticket"))
            link = e.get("link")
            if n and isinstance(link, str) and link.startswith(("claude://", "https://")):
                out[n] = link
            elif n:
                out.pop(n, None)  # last entry wins
        return out
    except Exception:
        return {}


def get_worker_statuses():
    statuses = []
    now = datetime.now(timezone.utc).timestamp()

    # resolved status file -> owning worktree path (or None for legacy globs)
    candidate_files = {}

    patterns = [
        str(REPO_ROOT / ".claude" / "worktrees" / "*" / "job" / "status.json"),
        str(REPO_ROOT / "job" / "status-*.json"),
        str(REPO_ROOT / "job" / "status.json"),
    ]
    for p in patterns:
        for fpath_str in glob.glob(p):
            try:
                candidate_files[Path(fpath_str).resolve()] = None
            except Exception:
                pass

    # Also discover heartbeats in ALL registered git worktrees, including
    # sibling dirs outside this checkout (e.g. <repo>-wt-001) that the
    # REPO_ROOT-relative globs above can never see.
    wt_by_path = {}
    for wt in wv_worktree_folders():
        wt_path = wt.get("path") or ""
        if not wt_path:
            continue
        wt_by_path[wt_path] = wt
        status_file = Path(wt_path) / "job" / "status.json"
        if status_file.is_file():
            try:
                candidate_files[status_file.resolve()] = wt_path
            except Exception:
                pass

    ledger_links = get_ledger_links()
    for fpath in sorted(candidate_files.keys(), key=str):
        wt_path = candidate_files[fpath]
        if not fpath.is_file():
            continue
        try:
            mtime = fpath.stat().st_mtime
            age = max(0, int(now - mtime))
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            try:
                data["file"] = str(fpath.relative_to(REPO_ROOT))
            except ValueError:
                # Worktree outside this checkout: render a worktree-relative
                # label based on the worktree's directory basename.
                data["file"] = (
                    f"{Path(wt_path).name}/job/status.json" if wt_path else fpath.name
                )
            if wt_path:
                data["worktree"] = wt_path
                if not str(data.get("ticket", "")).strip():
                    wt = wt_by_path.get(wt_path, {})
                    data["ticket"] = parse_worktree_ticket_id(
                        wt.get("branch", ""), wt_path
                    )
            data["heartbeatAgeSec"] = age
            data["isActive"] = is_active_phase(data.get("phase"))
            data["hook"] = hook_public_view(read_hook(fpath, data.get("ticket")))
            data["hookAgeSec"] = hook_age_seconds(data["hook"], now)
            link = ledger_links.get(_ticket_num(data.get("ticket")))
            if link:
                data["link"] = link
            # Ticket 070: the file name decides the role (a `role` field inside
            # the file is ignored). A writer goes quiet after 2 x the watchdog
            # stall threshold, and never while it waits for the user.
            is_writer = (
                fpath.name.startswith("status-writer-")
                and fpath.parent == (REPO_ROOT / "job").resolve()
            )
            data["role"] = "writer" if is_writer else "worker"
            if is_writer:
                phase_l = str(data.get("phase") or "").strip().lower()
                data["isStalled"] = (
                    phase_l not in ("done", "waiting-user", "")
                    and age > 2 * _get_stall_threshold_seconds()
                )
            else:
                idle, limit = stall_window(data["hook"], now, age, _get_stall_threshold_seconds())
                data["isStalled"] = idle > limit and data["isActive"] and data.get("phase") != "blocked"
            statuses.append(data)
        except Exception:
            pass

    # One row per ticket, latest wins (FR-4): a `failed` heartbeat is
    # superseded once the same ticket has any non-failed heartbeat (the
    # re-dispatched worker).
    def _tid(w):
        t = str(w.get("ticket", "")).strip()
        m = re.match(r"^(\d+)(?:-|$)", t)
        return m.group(1) if m else t

    # Writer rows (ticket 070) neither supersede nor are superseded by worker rows.
    live_tickets = {
        _tid(w) for w in statuses
        if w.get("role") not in ("writer", "designer")
        and str(w.get("phase", "")).strip().lower() != "failed" and _tid(w)
    }
    for w in statuses:
        w["superseded"] = (
            w.get("role") != "writer"
            and str(w.get("phase", "")).strip().lower() == "failed"
            and _tid(w) in live_tickets
        )
    return statuses


WV_ENDED_AFTER = 1800  # seconds without a heartbeat before the board decides whether a worker still exists


def wv_drop_ended(workers, board):
    """Without the workers whose ticket is finished: many stop without writing `done`, and their status file then stays in the ticket's folder
    for ever. A quiet worker of a ticket that is done, or that is not on the project's board, has ended; one of an open ticket is stalled."""
    status = {row["id"]: row["status"] for row in board}
    # A truncated board may be missing more rows after the incomplete one.
    missing = "done" if all(s in TICKET_STATUSES for s in status.values()) else ""

    def ended(w):
        ages = [a for a in (w.get("heartbeatAgeSec", 0), w.get("hookAgeSec")) if a is not None]  # a long command only shows in the hook
        if w.get("role") == "writer" or min(ages) <= WV_ENDED_AFTER or not status:
            return False
        m = re.match(r"(?:[A-Za-z]+-)?([0-9]{3,})(?:-|$)", str(w.get("ticket", "")).strip())
        return bool(m) and status.get(m.group(1), missing) == "done"
    return [w for w in workers if not ended(w)]


_wv_worker_statuses_all = get_worker_statuses


def _wv_worker_statuses_one():
    return wv_drop_ended(_wv_worker_statuses_all(), wv_board())


def _wv_shared_worker_scope():
    return not getattr(_WV_CTX, "root", None) and WV_FLEETS_FILE.exists()


def get_worker_statuses():
    """The hub's own heartbeats plus those of every other registered project (ticket ids as PREFIX-NNN-slug)."""
    # Standalone projects use the same local ticket IDs as the board, merge
    # ledger and hooks. Only a registered hub aggregates projects.
    if not _wv_shared_worker_scope():
        return _wv_worker_statuses_one()
    rows = []  # wv-neutral-hub: the hub folder has no workers of its own; every project is read the same way
    prefixes = wv_prefixes()
    for f in wv_fleets():
        pre = prefixes.get(wv_norm_root(f["root"]), "")
        _WV_CTX.root = f["root"]
        try:
            extra = _wv_worker_statuses_one()
        except Exception:
            extra = []
        finally:
            _WV_CTX.root = None
        for w in extra:
            t = str(w.get("ticket", "")).strip()
            if not t and not w.get("phase"):
                continue  # a file that is not a worker heartbeat (the router once wrote its notes to job/status.json)
            if t and pre and not t.startswith(pre + "-"):
                w["ticket"] = pre + "-" + t
            w["project"] = f["name"]
            rows.append(w)
    # wv-agents-live: live worker sessions that have no heartbeat row yet, and no stale finished rows
    try:
        import importlib.util as _iu
        _spec = _iu.spec_from_file_location("wv_sessions", Path(os.environ.get("WV_BIN_DIR") or Path.home() / ".wv-bin") / "wv-sessions.py")
        _m = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_m)
        hub_name = next((x["name"] for x in wv_fleets() if wv_norm_root(x["root"]) == wv_norm_root(_WV_BASE_ROOT)), "")
        have = set()
        for w in rows:
            if w.get("role") != "writer":
                mm = re.search(r"([0-9]{3,})", str(w.get("ticket", "")))
                have.add(((w.get("project") or hub_name), mm.group(1) if mm else ""))
        nowms = time.time() * 1000
        for sx in _m.live():
            if (sx["fleet"], sx["ticket"]) in have:
                continue
            have.add((sx["fleet"], sx["ticket"]))
            pre = prefixes.get(wv_norm_root(sx["root"]), "")
            slug = next((d.name for d in sorted((Path(sx["root"]) / "specs" / "tickets").glob(sx["ticket"] + "-*"))), sx["ticket"])
            own = False
            rows.append({"ticket": slug if own else (pre + "-" + slug), "role": "worker", "phase": "building", "note": sx["title"], "isActive": True, "isStalled": False,
                         "heartbeatAgeSec": int((nowms - sx["updated"]) / 1000), "project": None if own else sx["fleet"], "file": "OpenCode session", "superseded": False})
    except Exception:
        pass
    # wv-agents-reviewers: a final review (review.cjs -> claude -p --agent wv-reviewer) writes no heartbeat and is no worker session,
    # so it never had a row: show every review that is running now (its process is alive and job/review-NNN.json says running)
    try:
        import importlib.util as _iu2
        _sp2 = _iu2.spec_from_file_location("wv_sessions", Path(os.environ.get("WV_BIN_DIR") or Path.home() / ".wv-bin") / "wv-sessions.py")
        _m2 = _iu2.module_from_spec(_sp2)
        _sp2.loader.exec_module(_m2)
        running = {n for (k, n) in _m2.helper_jobs() if k == "review"}
        if running:
            nowms2 = time.time() * 1000
            for f in wv_fleets():
                froot = Path(f["root"])
                for num in sorted(running):
                    rj = froot / "job" / ("review-" + num + ".json")
                    try:
                        rv = json.loads(rj.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if rv.get("state") != "running":
                        continue
                    started = 0
                    try:
                        started = datetime.strptime(str(rv.get("startedAt")), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp() * 1000
                    except ValueError:
                        pass
                    pre2 = prefixes.get(wv_norm_root(str(froot)), "")
                    slug2 = next((d.name for d in sorted((froot / "specs" / "tickets").glob(num + "-*"))), num)
                    rows.append({"ticket": (pre2 + "-" + slug2) if pre2 else slug2, "role": "reviewer", "phase": "reviewing",
                                 "note": "Final review (" + str(rv.get("by") or "claude") + ") of " + str(rv.get("branch") or "the ticket branch"),
                                 "isActive": True, "isStalled": False,
                                 "heartbeatAgeSec": int((nowms2 - started) / 1000) if started else 0,
                                 "project": f["name"], "file": "review-" + num + ".json", "superseded": False})
    except Exception:
        pass
    rows = [w for w in rows if not (str(w.get("phase", "")).lower() == "done" and w.get("heartbeatAgeSec", 0) > 1800)]
    return rows


@_wv_swr(1, 10)
def _wv_workers_shared():
    return get_worker_statuses()


def wv_workers_for_page():
    """Cache only the expensive cross-project scan. Standalone reads must see the latest heartbeat."""
    if not _wv_shared_worker_scope():
        return get_worker_statuses()
    return json.loads(json.dumps(_wv_workers_shared()))  # the caller adds to the rows


# --- Telemetry (ticket 014) ---------------------------------------------------
# All scanning / pricing / windowing logic lives in telemetry.py; the server is
# a thin caller. `get_telemetry_data()["byTicket"]` keeps the shape the router
# reads for budget enforcement: {"NNN": {"tokens": N, "cost": USD}}.
TELEMETRY_HISTORY_INTERVAL_SECONDS = 3600


def get_telemetry_data(window: str = "all") -> dict:
    return telemetry_mod.get_telemetry(window=window, repo_root=REPO_ROOT)


@_wv_swr(15, 120)
def _wv_telemetry_shared(window, _baseline):
    return get_telemetry_data(window)


def wv_telemetry_for_page(window="all"):
    """The telemetry of the pages, rebuilt in the background. A baseline that was just reset is a new key, so it shows at once."""
    if getattr(_WV_CTX, "root", None) or not WV_FLEETS_FILE.exists():
        return get_telemetry_data(window)
    return _wv_telemetry_shared(window, str(telemetry_mod.read_baseline(REPO_ROOT)))


def _num(*values):
    """First value that is a finite non-negative number, else None."""
    for v in values:
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and v >= 0:
            return v
    return None


def merge_worker_budget(worker: dict, dispatched: list, defaults: dict, by_ticket: dict,
                        by_ticket_budget: dict = None) -> dict:
    """Live burn for one worker heartbeat (ticket 014, FR-6): merge the router
    ledger entry's budget block, the heartbeat's best-effort turnsUsed /
    estCostUsd, and telemetry's counted per-ticket cost. The used counters are
    monotonic, so the largest value wins.

    Ticket 050: `estCostUsd` is the figure the router enforces, the spend
    counted since the ticket's first dispatch (`byTicketBudget`), so
    `byTicket` (the ticket's total recorded spend) no longer feeds it; it is
    reported separately as `totalCostUsd`, with `countedSince`."""
    tid = _ticket_num(worker.get("ticket", ""))
    entry = next(
        (e for e in dispatched if isinstance(e, dict) and tid and _ticket_num(e.get("ticket", "")) == tid),
        {},
    )
    lb = entry.get("budget") if isinstance(entry.get("budget"), dict) else {}
    counted = by_ticket_budget if isinstance(by_ticket_budget, dict) else {}
    cb = counted.get(tid) if isinstance(counted.get(tid), dict) else {}
    tele = by_ticket.get(tid) if isinstance(by_ticket.get(tid), dict) else {}
    return {
        "turnsUsed": max(_num(worker.get("turnsUsed")) or 0, _num(lb.get("turnsUsed")) or 0),
        "turnsBudget": _num(lb.get("turns"), defaults.get("turns")),
        "estCostUsd": round(
            max(_num(worker.get("estCostUsd")) or 0, _num(lb.get("estCostUsd")) or 0,
                _num(cb.get("cost")) or 0), 4),
        "totalCostUsd": round(_num(tele.get("cost")) or 0, 4),
        "countedSince": cb.get("since") if isinstance(cb.get("since"), str) else None,
        "usdBudget": _num(lb.get("usd"), defaults.get("usd")),
    }


# Ticket 093: `run` on each ticket of /api/state (read only, writes nothing).
RUN_STATUSES = ("in-progress", "blocked", "in-review", "failed", "budget-exceeded", "awaiting-merge")
RD_BUDGET_USD_RE = re.compile(r"^- USD:\s*([0-9]+(\.[0-9]+)?)\s*$")
_RD_BUDGET_CACHE: dict = {}
_RD_BUDGET_CACHE_MAX = 1024


def _pos(value):
    """The value when it is a finite number above 0 (a boolean is not a number), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if value == value and value != float("inf") and value > 0 else None
    except Exception:
        return None


def read_rd_budget_usd(tid: str):
    """The `- USD:` value of the `## Budget` section of the ticket's rd.md, or None.
    The section starts at a line that is exactly `## Budget` and ends at the next
    line that starts with `## `. Never raises. A parsed file is cached by its
    path, size and modification time."""
    try:
        tdir = resolve_ticket_dir(tid)
        if not tdir:
            return None
        path = tdir / "rd.md"
        st = path.stat()
        key = str(path)
        sig = (st.st_size, st.st_mtime_ns)
        hit = _RD_BUDGET_CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
        value = None
        try:
            in_section = False
            for line in path.read_text(encoding="utf-8").splitlines():
                if in_section:
                    if line.startswith("## "):
                        break
                    m = RD_BUDGET_USD_RE.match(line)
                    if m:
                        value = float(m.group(1))
                        break
                elif line == "## Budget":
                    in_section = True
        except Exception:
            value = None
        if len(_RD_BUDGET_CACHE) >= _RD_BUDGET_CACHE_MAX:
            _RD_BUDGET_CACHE.clear()
        _RD_BUDGET_CACHE[key] = (sig, value)
        return value
    except Exception:
        return None


def build_ticket_run(ticket: dict, dispatched, workers, by_ticket_budget, defaults) -> object:
    """The `run` object of one ticket (ticket 093, FR-1): null unless the ticket's
    status is one of RUN_STATUSES. Never raises."""
    try:
        if str(ticket.get("status", "")).lower() not in RUN_STATUSES:
            return None
        tid = _ticket_num(ticket.get("id", ""))
        entry = None
        if isinstance(dispatched, list):
            for e in dispatched:
                if isinstance(e, dict) and tid and _ticket_num(e.get("ticket", "")) == tid:
                    entry = e  # last entry wins, as get_pipeline_state() finds it
        e = entry if entry is not None else {}
        lb = e.get("budget") if isinstance(e.get("budget"), dict) else {}
        attempt = e.get("attempt")
        attempt = attempt if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt >= 1 else None
        retries = e.get("maxRetries")
        retries = retries if isinstance(retries, int) and not isinstance(retries, bool) and retries >= 0 else None

        figures = []
        counted = by_ticket_budget if isinstance(by_ticket_budget, dict) else {}
        cb = counted.get(tid) if isinstance(counted.get(tid), dict) else None
        if cb is not None:
            c = _num(cb.get("cost"))
            if c is not None:
                figures.append(c)  # telemetry counted: 0 is a figure
        for v in (lb.get("estCostUsd"),):
            if _pos(v) is not None:
                figures.append(v)
        for w in workers or []:
            if (w.get("role") != "writer" and not w.get("superseded")
                    and tid and _ticket_num(w.get("ticket", "")) == tid and _pos(w.get("estCostUsd")) is not None):
                figures.append(w.get("estCostUsd"))
        spend = round(float(max(figures)), 4) if figures else None

        cap = _pos(lb.get("usd"))
        if cap is None:
            cap = _pos(read_rd_budget_usd(tid))
        if cap is None:
            cap = _pos((defaults or {}).get("usd")) if isinstance(defaults, dict) else None
        return {
            "dispatched": entry is not None,
            "attempt": attempt,
            "maxRetries": retries,
            "spendUsd": spend,
            "capUsd": float(cap) if cap is not None else None,
        }
    except Exception:
        return {"dispatched": False, "attempt": None, "maxRetries": None, "spendUsd": None, "capUsd": None}


def telemetry_history_loop():
    while True:
        try:
            telemetry_mod.snapshot_history(REPO_ROOT)
        except Exception as e:
            print(f"telemetry history snapshot failed: {e}", file=sys.stderr)
        time.sleep(TELEMETRY_HISTORY_INTERVAL_SECONDS)


def start_telemetry_history():
    """Snapshot on startup, then hourly (daemon thread; never blocks serving)."""
    thread = threading.Thread(target=telemetry_history_loop, name="telemetry-history", daemon=True)
    thread.start()
    return thread


# --- SSE event stream (ticket 027) ------------------------------------------------
# GET /api/events streams typed `state` events ({"kind","ts"} deltas only) so
# the UI refetches instantly instead of waiting for its 3s poll. A daemon
# watcher thread polls file mtimes once per second; the 3s poll in the UI
# stays as the fallback path. Stdlib only.

SSE_MAX_CONNECTIONS = 10
SSE_PING_SECONDS = 15
SSE_WATCH_INTERVAL = 1.0
SSE_WORKTREE_REFRESH_TICKS = 10   # re-run `git worktree list` every N ticks

_sse_lock = threading.Lock()
_sse_clients = set()   # set of queue.Queue, one per connected stream


def sse_register_client():
    """Reserve a stream slot. Returns the client's queue, or None when the
    SSE_MAX_CONNECTIONS cap is reached."""
    with _sse_lock:
        if len(_sse_clients) >= SSE_MAX_CONNECTIONS:
            return None
        q = queue.Queue()
        _sse_clients.add(q)
        return q


def sse_unregister_client(q):
    with _sse_lock:
        _sse_clients.discard(q)


def sse_broadcast(kind: str):
    msg = "event: state\ndata: " + json.dumps({"kind": kind, "ts": utc_now_iso()}) + "\n\n"
    with _sse_lock:
        clients = list(_sse_clients)
    for q in clients:
        q.put(msg)


def sse_peer_closed(sock):
    """True when the client closed its end (FIN/RST), detected without
    writing: a readable socket whose MSG_PEEK returns b"" (or raises) is
    gone. An SSE client sends nothing after the request, so readable
    normally means closed. A transient BlockingIOError (EAGAIN) or
    InterruptedError (EINTR) means alive, and MSG_DONTWAIT keeps the
    peek from blocking the handler thread."""
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        if not readable:
            return False
        flags = socket.MSG_PEEK | getattr(socket, "MSG_DONTWAIT", 0)
        return sock.recv(1, flags) == b""
    except (BlockingIOError, InterruptedError):
        return False
    except (OSError, ValueError):
        return True


def _file_sig(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _watched_status_files(worktree_paths):
    """Heartbeat files the watcher follows: the same locations
    get_worker_statuses() reads (REPO_ROOT globs + every registered worktree)."""
    files = set()
    for p in (
        str(REPO_ROOT / ".claude" / "worktrees" / "*" / "job" / "status.json"),
        str(REPO_ROOT / "job" / "status-*.json"),
        str(REPO_ROOT / "job" / "status.json"),
    ):
        files.update(glob.glob(p))
    for wt_path in worktree_paths:
        files.add(str(Path(wt_path) / "job" / "status.json"))
    return sorted(files)


def compute_watch_signatures(worktree_paths):
    """One signature per event kind; a changed signature means that kind
    changed since the previous tick."""
    return {
        "board": _file_sig(REPO_ROOT / "specs" / "tickets" / "BOARD.md"),
        "config": _file_sig(REPO_ROOT / "specs" / "worker-fleet.config.json"),
        "worker": tuple((f, _file_sig(f)) for f in _watched_status_files(worktree_paths)),
        "audit": _file_sig(AUDIT_LOG_PATH),
        "swarm": _file_sig(REPO_ROOT / "job" / "swarm-state.json"),
        "ledger": _file_sig(REPO_ROOT / "job" / "router-state.json"),
        "control": tuple((f, _file_sig(f)) for f in sorted(glob.glob(str(CONTROL_DIR / "*.json")))),
    }


def sse_watcher_loop():
    prev = None
    wt_paths = []
    tick = 0
    while True:
        try:
            if tick % SSE_WORKTREE_REFRESH_TICKS == 0:
                wt_paths = [w.get("path") for w in get_worktrees() if w.get("path")]
            tick += 1
            cur = compute_watch_signatures(wt_paths)
            if prev is not None:
                for kind in ("board", "worker", "audit", "config", "swarm", "ledger", "control"):
                    if cur[kind] != prev[kind]:
                        sse_broadcast(kind)
            prev = cur
        except Exception as e:
            # Never crash the server: the UI's poll fallback keeps working.
            print(f"[sse-watcher] error: {e}", file=sys.stderr)
        time.sleep(SSE_WATCH_INTERVAL)


def start_sse_watcher():
    t = threading.Thread(target=sse_watcher_loop, name="sse-watcher", daemon=True)
    t.start()
    return t


class FleetControlHandler(http.server.BaseHTTPRequestHandler):

    def do_OPTIONS(self):
        # Same-origin UI only: no CORS headers are ever emitted (FR-4).
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        self.do_GET()

    # --- Auth helpers (ticket 001) ---

    def _client_ip(self) -> str:
        try:
            return str(self.client_address[0])
        except Exception:
            return ""

    def _is_loopback(self) -> bool:
        """True when the CLIENT SOCKET ADDRESS is loopback: 127.0.0.0/8,
        ::1, or an IPv4-mapped ::ffff:127.0.0.1. The Host header is
        deliberately never consulted (FR-1)."""
        ip = self._client_ip().strip()
        if ip.lower().startswith("::ffff:"):
            ip = ip[7:]
        try:
            return ipaddress.ip_address(ip).is_loopback
        except ValueError:
            return False

    def _is_proxied(self) -> bool:
        """True when the request carries any proxy header (ticket 052). Names
        match case-insensitively; the value does not matter."""
        return any(self.headers.get(name) is not None for name in PROXY_HEADER_NAMES)

    def _is_local(self) -> bool:
        """Local = loopback socket AND no proxy header AND a Host that names
        localhost, an IP address or nothing (ticket 064: a DNS-rebinding page
        reaches loopback under its own domain name). Everything else (LAN,
        tunnel visitors, header-carrying loopback, a foreign Host) is remote.
        Ticket 075: a request with more than one Host header is invalid
        (RFC 9112 3.2) and is never local. Ticket 081: a request whose header
        block Python could not parse cleanly (a parser defect, or lines left
        in the payload such as after ``Host : evil``) is never local either;
        the malformed line would also hide later proxy headers."""
        headers = self.headers
        defects = getattr(headers, "defects", None)
        if defects is None or defects:
            return False
        get_payload = getattr(headers, "get_payload", None)
        if get_payload is None or get_payload():
            return False
        return (
            self._is_loopback()
            and not self._is_proxied()
            and len(self.headers.get_all("Host") or []) <= 1
            and host_is_local_name(self.headers.get("Host"))
        )

    def _forwarded_client_ip(self) -> str:
        """The visitor address the configured tunnel reports (ticket 056):
        CF-Connecting-IP for cloudflared, the right-most X-Forwarded-For entry
        for ngrok, nothing for local or an unknown provider. Only a value that
        parses as an IP counts, else "unknown"."""
        provider = get_tunnel_provider()
        if provider == "cloudflared":
            raw = self.headers.get("CF-Connecting-IP")
        elif provider == "ngrok":
            xff = self.headers.get("X-Forwarded-For")
            raw = xff.split(",")[-1] if xff is not None else None
        else:
            raw = None
        if raw is None:
            return "unknown"
        cand = raw.strip()
        try:
            ipaddress.ip_address(cand)
        except ValueError:
            return "unknown"
        return cand

    def _auth_kind(self) -> str:
        """Failure-table kind (ticket 056): proxied tunnel visitor, local
        host, or LAN."""
        if self._is_loopback():
            return "proxied" if self._is_proxied() else "local"
        return "lan"

    def _cookie_secure_suffix(self) -> str:
        """"; Secure" for a proxied loopback request that came in over https
        (X-Forwarded-Proto), else "" (ticket 056)."""
        if self._is_loopback() and self._is_proxied():
            proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            if proto == "https":
                return "; Secure"
        return ""

    def _client_key(self) -> str:
        """Lockout key. Tunnel visitors (proxy headers from a loopback socket)
        are keyed by their forwarded address; everyone else by the socket
        address. Proxy headers from non-loopback sockets are never trusted."""
        if self._is_loopback() and self._is_proxied():
            return "proxied:" + self._forwarded_client_ip()
        return self._client_ip()

    def _audit_client_ip(self) -> str:
        if self._is_loopback() and self._is_proxied():
            return self._forwarded_client_ip()
        return self._client_ip()

    def _send_signin(self, status: int, state: str, clear_cookie: bool = False):
        """Answer with the minimal sign-in page (ticket 052). Never serves the
        app, the project name or any data."""
        signin_path = REPO_ROOT / ".claude" / "dashboard" / "signin.html"
        try:
            content = signin_path.read_bytes()
        except OSError:
            self._send_signin_fallback(status, state, clear_cookie)
            return
        if state not in SIGNIN_MESSAGES:
            state = "signed-out"
        content = content.replace(
            b'data-signin-state="signed-out"',
            b'data-signin-state="' + state.encode("ascii") + b'"',
            1,
        )
        message = html.escape(SIGNIN_MESSAGES[state]).encode("utf-8")
        content = content.replace(
            b'<p id="signin-error" role="alert"></p>',
            b'<p id="signin-error" role="alert">' + message + b"</p>",
            1,
        )
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", SIGNIN_CSP)
        if clear_cookie:
            self.send_header("Set-Cookie", self._clear_cookie_value())
        if status == 429:
            self.send_header("Retry-After", str(self._retry_after_seconds()))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _send_signin_fallback(self, status: int, state: str, clear_cookie: bool):
        """Ticket 063: signin.html is missing. Answer the status the gate counted, as
        plain text, with the page's headers (never the app)."""
        if state not in SIGNIN_MESSAGES:
            state = "signed-out"
        text = "Sign-in page unavailable."
        if SIGNIN_MESSAGES[state]:
            text += " " + SIGNIN_MESSAGES[state]
        content = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", SIGNIN_CSP)
        if clear_cookie:
            self.send_header("Set-Cookie", self._clear_cookie_value())
        if status == 429:
            self.send_header("Retry-After", str(self._retry_after_seconds()))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _clear_cookie_value(self) -> str:
        """The Set-Cookie value that clears a rejected wf_session cookie."""
        return (
            "wf_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
            + self._cookie_secure_suffix()
        )

    def _has_wf_session_cookie(self) -> bool:
        """True when the Cookie header holds a wf_session entry, whatever its
        value (a blank one included). Ticket 064: a local visit clears it."""
        cookie_header = self.headers.get("Cookie", "")
        for part in (cookie_header or "").split(";"):
            name, sep, _value = part.strip().partition("=")
            if sep and name == "wf_session":
                return True
        return False

    def _legacy_clear_cookie_value(self) -> str:
        """The Set-Cookie value that expires the pre-rename session cookie (ticket
        089, FR-7). Same attributes and the same Secure rule as the wf_session
        clearing value."""
        return (
            f"{LEGACY_SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
            + self._cookie_secure_suffix()
        )

    def _has_legacy_session_cookie(self) -> bool:
        """True when the Cookie header holds a pre-rename session entry, whatever
        its value (a blank one included). It is never a credential."""
        headers = getattr(self, "headers", None)
        if headers is None:
            return False
        for cookie_header in headers.get_all("Cookie") or []:
            for part in (cookie_header or "").split(";"):
                name, sep, _value = part.strip().partition("=")
                if sep and name == LEGACY_SESSION_COOKIE:
                    return True
        return False

    def send_response(self, code, message=None):
        # Ticket 089: start a fresh record of the Set-Cookie headers of THIS response.
        self._set_cookie_values = []
        super().send_response(code, message)

    def send_header(self, keyword, value):
        if keyword.lower() == "set-cookie":
            if not hasattr(self, "_set_cookie_values"):
                self._set_cookie_values = []
            self._set_cookie_values.append(value)
        super().send_header(keyword, value)

    def end_headers(self):
        """Ticket 089, FR-7: every response to a request that carries the old
        session cookie, and every response that clears wf_session, also expires the
        old cookie, once, as the last Set-Cookie header."""
        try:
            sent = getattr(self, "_set_cookie_values", [])
            if getattr(self, "headers", None) is not None:
                legacy_clear = self._legacy_clear_cookie_value()
                if legacy_clear not in sent and (
                    self._has_legacy_session_cookie() or self._clear_cookie_value() in sent
                ):
                    self.send_header("Set-Cookie", legacy_clear)
        except Exception:
            pass
        super().end_headers()

    def _retry_after_seconds(self) -> int:
        """Retry-After for a 429 (ticket 057, FR-5): seconds until the lock
        that refused this request ends, 1..AUTH_LOCKOUT_SECONDS."""
        left = auth_lock_seconds_left(self._client_key(), self._auth_kind())
        return left if left > 0 else 1

    def _query_token(self):
        """Token carried in the query string (?token=...). Only ever honored
        by the one-time GET bootstrap on / — never for POST, and never as an
        API credential channel (FR-3). Surrounding whitespace is stripped and
        a blank value is absent (ticket 057, FR-2)."""
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        if "token" in qs and qs["token"]:
            return qs["token"][0].strip() or None
        return None

    def _header_credential(self):
        """(value, channel) of a non-blank Authorization: Bearer or
        X-Auth-Token, else None (tickets 056, 057 FR-2)."""
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header.split(" ", 1)[1].strip()
            if token:
                return token, "bearer"
        custom_token = self.headers.get("X-Auth-Token", "").strip()
        if custom_token:
            return custom_token, "x-auth-token"
        return None

    def _presented_credential(self):
        """(value, channel) presented through an accepted credential channel:
        Authorization: Bearer, X-Auth-Token, or the wf_session cookie; else
        None. The query string is intentionally NOT an accepted channel here.
        A blank value is absent, and a local request never uses the cookie
        (ticket 057, FR-2, FR-4)."""
        cred = self._header_credential()
        if cred is not None:
            return cred
        if self._is_local():
            return None
        cookie_header = self.headers.get("Cookie", "")
        if cookie_header:
            for part in cookie_header.split(";"):
                name, sep, value = part.strip().partition("=")
                if sep and name == "wf_session":
                    value = urllib.parse.unquote(value.strip()).strip()
                    if value:
                        return value, "cookie"
        return None

    def _presented_token(self):
        cred = self._presented_credential()
        return cred[0] if cred else None

    def _header_token(self):
        """Token presented in a header only (ticket 056): a non-blank
        Authorization: Bearer or X-Auth-Token. The cookie is ignored."""
        cred = self._header_credential()
        return cred[0] if cred else None

    def _is_locked_out(self) -> bool:
        return auth_is_locked(self._client_key(), self._auth_kind())

    def _register_auth_failure(self, value=None, via=""):
        """Count a presented-but-invalid credential. The 5th failure locks
        the key out; the lockout takes effect on subsequent requests (FR-5).
        Absent credentials are not counted — there is nothing to brute-force.
        A wrong value counts once per client (ticket 057, FR-1); a counted
        failure writes one log line (FR-6). Returns the count, 0 for a repeat."""
        fingerprint = None
        if value is not None:
            fingerprint = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
        count = auth_register_failure(
            self._client_key(), self._auth_kind(), fingerprint=fingerprint
        )
        if count:
            addr = hash_auth_log_addr(self._audit_client_ip())
            path = safe_auth_log_path(urllib.parse.urlparse(self.path).path)
            print(
                f"[auth] failure addr={addr} count={count}/{AUTH_FAILURE_THRESHOLD} "
                f"{self.command} {path} via={via}",
                file=sys.stderr,
                flush=True,
            )
            if count >= AUTH_FAILURE_THRESHOLD:
                print(
                    f"[auth] locked addr={addr} for {AUTH_LOCKOUT_SECONDS}s",
                    file=sys.stderr,
                    flush=True,
                )
        return count

    def _register_auth_success(self):
        auth_register_success(self._client_key())

    def _shared_lock_accepts(self, presented) -> bool:
        """Ticket 058, FR-2/FR-3: True when this client is refused only by a
        locked shared entry, the configured token has at least
        AUTH_BYPASS_MIN_TOKEN_LENGTH characters and `presented` equals it.
        Nothing is counted and no lock changes. A per-visitor or local lock
        never accepts."""
        if not presented or len(get_auth_token() or "") < AUTH_BYPASS_MIN_TOKEN_LENGTH:
            return False
        if not auth_lock_is_shared(self._client_key(), self._auth_kind()):
            return False
        return self._token_matches(presented)

    def _token_matches(self, presented: str) -> bool:
        expected = get_auth_token()
        if not expected:
            return True
        if hmac.compare_digest(presented, expected):
            return True
        viewer = get_viewer_token()
        return bool(viewer) and hmac.compare_digest(presented, viewer)

    def _is_viewer(self) -> bool:
        """True when the request presented the read-only token (and not the full one)."""
        presented = self._presented_token()
        expected = get_auth_token()
        if not presented or not expected or hmac.compare_digest(presented, expected):
            return False
        viewer = get_viewer_token()
        return bool(viewer) and hmac.compare_digest(presented, viewer)

    def _check_auth(
        self,
        require_token: bool,
        header_only: bool = False,
        audit_rejection: bool = False,
    ) -> bool:
        """Deny-by-default auth gate (FR-1/FR-2/FR-5).

        Decides purely on the client socket address. Loopback GETs without
        any credential stay frictionless; every other request needs a valid
        token via Bearer / X-Auth-Token / wf_session cookie. Returns True
        when the request may proceed; otherwise the 401/429 response has
        already been sent.

        Ticket 081: with ``audit_rejection`` set (only the POST /api/action
        path), the ``error:429`` / ``error:401`` audit line is written right
        before the refusal is sent, so the line is in job/audit.jsonl by the
        time the client sees the reply.
        """
        if not get_auth_token():
            # No token configured (setup never run): nothing to enforce.
            return True

        if self._presented_token() is None and not require_token and self._is_local():
            # Frictionless loopback reads stay open even while the IP is
            # locked out — the lockout targets credential guessing (FR-5).
            return True

        cred = self._header_credential() if header_only else self._presented_credential()

        if self._is_locked_out():
            if self._shared_lock_accepts(cred[0] if cred else None):
                return True
            if audit_rejection:
                self._audit_action(None, "error:429")
            self._send_json(
                429,
                {"error": "locked out"},
                [("Retry-After", str(self._retry_after_seconds()))],
            )
            return False

        if cred is None:
            # No credential on a request that needs one (POST from anywhere,
            # or any non-loopback access): reject, but not a counted failure.
            message = (
                ACTION_HEADER_TOKEN_ERROR if header_only
                else "Unauthorized. Invalid or missing authentication token."
            )
            if audit_rejection:
                self._audit_action(None, "error:401")
            self._send_json(401, {"error": message})
            return False

        presented, via = cred
        if self._token_matches(presented):
            self._register_auth_success()
            return True

        self._register_auth_failure(presented, via)
        # A rejected cookie is cleared on every 401 it decides (FR-3); a 401
        # decided by a header token never clears the cookie.
        extra = [("Set-Cookie", self._clear_cookie_value())] if via == "cookie" else None
        if audit_rejection:
            self._audit_action(None, "error:401")
        self._send_json(
            401,
            {"error": "Unauthorized. Invalid or missing authentication token."},
            extra,
        )
        return False

    @staticmethod
    def _normalize_netloc(netloc: str) -> str:
        n = (netloc or "").strip().lower()
        for suffix in (":80", ":443"):
            if n.endswith(suffix):
                n = n[: -len(suffix)]
                break
        return n

    def _post_origin_allowed(self) -> bool:
        """Origin gate for POST /api/action (ticket 056, FR-4). Refuses a
        Sec-Fetch-Site of same-site / cross-site and an Origin that is not
        this dashboard's own (Host, X-Forwarded-Host for a proxied request,
        or the tunnel URL). A missing Origin passes (curl, scripts)."""
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site in ("cross-site", "same-site"):
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        try:
            parts = urllib.parse.urlsplit(origin.strip())
            scheme, netloc = parts.scheme.lower(), parts.netloc
        except ValueError:
            return False
        if scheme not in ("http", "https") or not netloc:
            return False
        origin_host = self._normalize_netloc(netloc)
        allowed = {self._normalize_netloc(self.headers.get("Host") or "")}
        if self._is_loopback() and self._is_proxied():
            xfh = (self.headers.get("X-Forwarded-Host") or "").split(",")[0]
            allowed.add(self._normalize_netloc(xfh))
        tunnel_url = get_tunnel_url()
        if tunnel_url:
            try:
                allowed.add(self._normalize_netloc(urllib.parse.urlsplit(tunnel_url).netloc))
            except ValueError:
                pass
        allowed.discard("")
        return origin_host in allowed

    def _is_authenticated(self) -> bool:
        """Whether this request presented a VALID token through an accepted
        credential channel (Bearer / X-Auth-Token / wf_session cookie). Used
        for the UI auth badge; a valid token is what unlocks POST actions."""
        if not get_auth_token():
            return True
        presented = self._presented_token()
        return bool(presented) and self._token_matches(presented)

    # --- Audit trail hook (ticket 015) ---

    def _audit_action(self, req, outcome: str):
        """Record one POST /api/action call in job/audit.jsonl (FR-1/FR-5).
        `req` is the parsed JSON body when it was readable, else None (the
        body of a request rejected before parsing is never read). The client
        IP is stored only as a sha256[:12] hash — plaintext IPs never appear
        in the file. Never raises and never blocks the action:
        append_audit_entry swallows its own failures."""
        if isinstance(req, dict):
            action = str(req.get("action") or "")
            ticket = str(req.get("ticket") or "").strip()
            params = {k: v for k, v in req.items() if k not in ("action", "ticket", "key")}
            if action == "chat_call":
                params = {"call": str(req.get("call") or "")[:30]}
            elif action == "wv_worker_say":
                params.pop("text", None)
        else:
            action, ticket, params = "", "", {}
        append_audit_entry(
            action=action,
            ticket=ticket,
            params=params,
            client_ip=self._audit_client_ip(),
            outcome=outcome,
            user_agent=self.headers.get("User-Agent", ""),
        )

    def _send_json(self, status: int, data: dict, headers=None):
        data = scrub_secrets(data, live_secret_values())
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers or ():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _handle_events(self):
        """GET /api/events: Server-Sent-Events stream (ticket 027, FR-1).
        Auth already passed in do_GET (loopback open, else wf_session cookie
        or Bearer). Holds the connection until the client disconnects."""
        if self.command == "HEAD":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        q = sse_register_client()
        if q is None:
            self._send_json(503, {"error": "Too many event streams."})
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True
            self.wfile.write(
                ("event: hello\ndata: " + json.dumps({"ts": utc_now_iso()}) + "\n\n").encode("utf-8")
            )
            self.wfile.flush()
            last_write = time.time()
            while True:
                try:
                    msg = q.get(timeout=1.0)
                except queue.Empty:
                    msg = None
                if sse_peer_closed(self.connection):
                    break  # dead client: free the slot now, not after a failed write
                if msg is None:
                    if time.time() - last_write < SSE_PING_SECONDS:
                        continue
                    msg = ": ping\n\n"
                self.wfile.write(msg.encode("utf-8"))
                self.wfile.flush()
                last_write = time.time()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass  # client went away: release the slot quietly
        finally:
            sse_unregister_client(q)

    def _chat_events(self):
        b = wv_chat_bridge()
        if not b:
            self._send_json(503, {"error": "Open the Workov app on your computer to use the chat."})
            return
        import http.client
        try:
            conn = http.client.HTTPConnection("127.0.0.1", b[0], timeout=40)
            conn.request("GET", "/events", headers={"X-Bridge-Secret": b[1]})
            resp = conn.getresponse()
        except Exception:
            self._send_json(503, {"error": "The Workov app is not answering."})
            return
        if resp.status != 200:
            self._send_json(resp.status, {"error": "The chat is switched off in the app."})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                chunk = resp.read1(8192)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            html_path = REPO_ROOT / ".claude" / "dashboard" / "index.html"
            if not html_path.is_file():
                self.send_error(404, "Dashboard index.html not found.")
                return

            # Remote gate (ticket 052). Local clients (loopback socket, no
            # proxy header) get the app without a token. Every remote client
            # (LAN, tunnel, or any request carrying a proxy header) gets only
            # the sign-in page unless it presents a valid token.
            #
            # One-time token bootstrap (FR-3): a GET carrying ?token=<valid>
            # sets an HttpOnly wf_session cookie and serves the page; the
            # client then strips the query parameter. A query-string token is
            # never accepted anywhere else (especially not for POST).
            set_cookie = None
            if get_auth_token():
                q_token = self._query_token()
                if q_token:
                    locked = self._is_locked_out()
                    if locked and not self._shared_lock_accepts(q_token):
                        self._send_signin(429, "locked")
                        return
                    if not locked and not self._token_matches(q_token):
                        self._register_auth_failure(q_token, "query")
                        self._send_signin(401, "invalid")
                        return
                    if not locked:
                        self._register_auth_success()
                    # Ticket 064: a local visit sets no cookie (cookies are not
                    # separated by port, so every server on 127.0.0.1 would get
                    # it); a local visit clears one an earlier version set.
                    if not self._is_local():
                        set_cookie = (
                            f"wf_session={q_token}; Path=/; Max-Age=2592000; "
                            f"HttpOnly; SameSite=Lax" + self._cookie_secure_suffix()
                        )
                    elif self._has_wf_session_cookie():
                        set_cookie = self._clear_cookie_value()
                elif self._is_local():
                    if self._has_wf_session_cookie():
                        set_cookie = self._clear_cookie_value()
                else:
                    cred = self._presented_credential()
                    if self._is_locked_out():
                        # A locked shared entry still admits the correct
                        # token (ticket 058); anything else gets the 429.
                        if not self._shared_lock_accepts(cred[0] if cred else None):
                            self._send_signin(429, "locked")
                            return
                    elif cred is None:
                        self._send_signin(401, "signed-out")
                        return
                    else:
                        presented, via = cred
                        if not self._token_matches(presented):
                            self._register_auth_failure(presented, via)
                            # Clear the cookie only when the cookie decided
                            # (ticket 058, FR-7), as the JSON 401 does.
                            self._send_signin(401, "invalid", clear_cookie=(via == "cookie"))
                            return
                        self._register_auth_success()

            with open(html_path, "rb") as f:
                content = f.read()
            # Show the project name and the port this server is actually
            # bound to in the page title (the static file keeps its (:3080)
            # default), and fill the header's empty #project-name span
            # (ticket 051 FR-2). The name is cleaned ASCII, escaped anyway.
            project_name = html.escape(get_project_identity()[0]).encode("ascii")
            content = re.sub(
                rb"(<title>)([^<]*?)\(:\d+\)",
                lambda m: m.group(1) + project_name + b" - " + m.group(2)
                + b"(:%d)" % self.server.server_address[1],
                content,
                count=1,
            )
            content = content.replace(
                b'<span id="project-name" class="project-name"></span>',
                b'<span id="project-name" class="project-name">' + project_name + b"</span>",
                1,
            )
            # Ticket 064 (FR-1): mark the page's own <script> tags with a fresh
            # nonce and send the strict policy. The file on disk is not edited.
            nonce = secrets.token_hex(16)
            content = re.sub(
                rb"<script(?=[\s/>])",
                b'<script nonce="' + nonce.encode("ascii") + b'"',
                content,
                flags=re.IGNORECASE,
            )
            self.send_response(200)
            if set_cookie:
                self.send_header("Set-Cookie", set_cookie)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", APP_CSP_TEMPLATE.format(nonce=nonce))
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(content)
            return

        if path == "/api/audit":
            # Audit trail admin view (ticket 015, FR-2): the token is
            # required ALWAYS — even from loopback. This is an explicit
            # exception to the loopback-read-open rule below, mirroring
            # how POST actions are treated.
            if not self._check_auth(require_token=True):
                return
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                tail = int(qs.get("tail", ["100"])[0])
            except (ValueError, IndexError):
                tail = 100
            tail = max(1, min(tail, AUDIT_MAX_ENTRIES))
            self._send_json(200, {"entries": read_audit_tail(tail)})
            return

        # Every API/data endpoint is deny-by-default: loopback may read
        # without a token; anything else needs a valid token (FR-1).
        if not self._check_auth(require_token=False):
            return

        if path in ("/api/chat/status", "/api/chat/events") or path.startswith("/chat/"):
            if self._is_viewer() or self._is_local():
                self._send_json(403, {"error": "The chat is only for the full-access link, from another device."})
                return
            if path == "/api/chat/status":
                code, payload = wv_chat_request("GET", "/status", timeout=5)
                self._send_json(code, payload)
                return
            if path == "/api/chat/events":
                self._chat_events()
                return
            code, ctype, data = wv_chat_asset(path[len("/chat/"):] or "chat.html")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/events":
            self._handle_events()
            return

        if path == "/api/identity":
            # Ticket 051 FR-3: who this dashboard serves. It carries no
            # token, config or other data.
            name, source = get_project_identity()
            self._send_json(200, {
                "app": "worker-fleet",
                "project": name,
                "projectSource": source,
                "root": str(REPO_ROOT),
                "port": self.server.server_address[1],
                "pid": os.getpid(),
            })
            return

        if path == "/api/state":
            cfg = get_config()
            c_concur = cfg.get("concurrency", {})
            main_port = c_concur.get("mainPort", 3000)
            rep_port = c_concur.get("reproducerPort", 3090)
            dash_port = cfg.get("dashboard", {}).get("port", 3080)

            # Fixed rows only; one row per running worker is added below
            # from the heartbeats (ticket 045).
            ports_to_check = [
                {"port": main_port, "label": f"Main ({main_port})", "online": check_port_listening(main_port)},
                {"port": dash_port, "label": f"Dashboard ({dash_port})", "online": True},
                {"port": rep_port, "label": f"Reproducer ({rep_port})", "online": check_port_listening(rep_port)},
            ]

            tickets = parse_board_md()
            workers = wv_workers_for_page()
            ports_to_check.extend(build_worker_port_rows(workers))
            worktrees = get_worktrees()

            # Annotate each registered worktree with its ticket id and display
            # phase (heartbeat phase when a status file exists, else "building").
            main_first_parent = None
            for wt in worktrees:
                wt_path = wt.get("path") or ""
                try:
                    is_main = bool(wt_path) and Path(wt_path).resolve() == REPO_ROOT
                except Exception:
                    is_main = False
                if wt.get("branch") in ("main", "master"):
                    is_main = True
                wt["isMain"] = is_main
                wt["isFleet"] = bool(wt_path) and not is_main and any(
                    (Path(wt_path) / "job" / m).is_file() for m in ("status.json", "ticket.json")
                )
                wt["ticket"] = parse_worktree_ticket_id(wt.get("branch", ""), wt_path)
                phase = ""
                if wt_path:
                    matching = [w for w in workers if w.get("worktree") == wt_path]
                    if matching:
                        phase = str(matching[0].get("phase") or "")
                wt["displayPhase"] = phase or ("" if is_main else "building")
                # Ticket 026: for a worktree with no live heartbeat, say whether
                # its HEAD is landed work (an ancestor of main that is NOT on
                # main's first-parent chain). The UI falls back to the board
                # status only for such worktrees; a fresh fix/NNN-* rework
                # branch cut from main is not landed and stays Active.
                wt["merged"] = False
                if not is_main and not phase and wt.get("commit"):
                    try:
                        if main_first_parent is None:
                            fp = subprocess.run(
                                ["git", "rev-list", "--first-parent", "main"],
                                cwd=REPO_ROOT, capture_output=True, text=True, check=False,
                            )
                            main_first_parent = {x[:8] for x in fp.stdout.split()} if fp.returncode == 0 else set()
                        anc = subprocess.run(
                            ["git", "merge-base", "--is-ancestor", wt["commit"], "main"],
                            cwd=REPO_ROOT, capture_output=True, text=True, check=False,
                        )
                        wt["merged"] = anc.returncode == 0 and wt["commit"][:8] not in main_first_parent
                    except Exception:
                        wt["merged"] = False

            for t in tickets:
                tid = t["id"]
                matching_workers = [w for w in workers if worker_belongs_to_ticket(w, tid)]
                if matching_workers and t["status"] not in ("done", "draft", "specifying", "designing", "todo", "in-review", "awaiting-merge", "delivering"):
                    phases = [str(w.get("phase", "")).lower() for w in matching_workers]
                    if "blocked" in phases:
                        t["status"] = "blocked"
                    elif any(p not in ("done", "failed", "") for p in phases):
                        t["status"] = "in-progress"

            # Ticket 092: the done time (null unless the ticket is done and its results.json says when).
            for t in tickets:
                t["doneAt"] = read_done_at(t)
            wv_stage_annotate(tickets)

            # Only show an approval that matches the exact evidence in this response.
            approval_targets = {}
            for t in tickets:
                if t["status"] != "awaiting-merge":
                    continue
                t["merge"] = approval_summary(t, workers, worktrees)
                approval_targets[t["id"]] = (t["merge"] or {}).get("target")

            # Remote-control pause state (ticket 013): the router ledger's
            # `paused` set is the server-side truth; pending (unconsumed)
            # intents are shown separately.
            paused_ids = get_paused_tickets()
            pending_ids = get_pending_intents(approval_targets)
            pipeline_state = get_pipeline_state()
            for t in tickets:
                t["paused"] = t["id"] in paused_ids
                if t["id"] in pending_ids:
                    t["pendingIntent"] = pending_ids[t["id"]]
                if t["status"] == "awaiting-merge":
                    t["mergeState"] = merge_gate_state(t["id"], pipeline_state, pending_ids)

            # Live burn (ticket 014, FR-6): every worker gains a `budget`
            # block merged from the ledger, its heartbeat and telemetry.
            try:
                ledger = json.loads((REPO_ROOT / "job" / "router-state.json").read_text(encoding="utf-8"))
                dispatched = ledger.get("dispatched", []) if isinstance(ledger, dict) else []
            except Exception:
                dispatched = []
            try:
                tele_doc = wv_telemetry_for_page("all") if workers or tickets else {}  # nothing to put a budget on
                by_ticket = tele_doc.get("byTicket", {})
                by_ticket_budget = tele_doc.get("byTicketBudget", {})
            except Exception:
                by_ticket, by_ticket_budget = {}, {}
            budget_defaults = cfg.get("budget", {}).get("defaults", {})
            for w in workers:
                if w.get("role") == "writer":
                    w["budget"] = None  # a writer has no budget meter (ticket 070)
                    continue
                w["budget"] = merge_worker_budget(w, dispatched, budget_defaults, by_ticket, by_ticket_budget)

            # Ticket 093: the live-run figures of each Building ticket (null for every other status).
            for t in tickets:
                t["run"] = build_ticket_run(t, dispatched, workers, by_ticket_budget, budget_defaults)

            # Ticket 012: never serve raw provider secrets, not even via `config`.
            notif_summary = get_notifications_summary(cfg)
            cfg_public = dict(cfg)
            if "notifications" in cfg_public:
                cfg_public["notifications"] = notif_summary

            state = {
                "paused": paused_ids,
                "pendingIntents": pending_ids,
                "dispatchIntent": get_dispatch_intent(),
                "timestamp": utc_now_iso(),
                "config": redact_secrets(cfg_public),
                "notifications": notif_summary,
                "authenticated": self._is_authenticated(),
                "role": "viewer" if self._is_viewer() else "owner",
                "tunnelUrl": get_tunnel_url(),
                "tickets": tickets,
                "workers": workers,
                "worktrees": worktrees,
                "ports": ports_to_check,
                "swarm": get_swarm_state(),
                "pipeline": pipeline_state,
                "answers": get_answers(),
            }
            state = scrub_live_token(state, get_auth_token())
            self._send_json(200, state)
            return

        if path == "/api/permissions":
            self._send_json(200, {"requests": wv_permissions()})
            return

        if path.startswith("/api/mockup/"):
            tid = path.split("/api/mockup/")[1].split("/")[0].strip()
            tdir = resolve_ticket_dir(tid) if is_valid_ticket_id(tid) else None
            mp = wv_mockup_path(tdir) if tdir else None
            if not mp:
                self._send_json(404, {"error": "No mockup.html for this ticket"})
                return
            body = mp.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", MOCKUP_CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path.startswith("/api/ticket/"):
            tid = path.split("/api/ticket/")[1].split("/")[0].strip()
            if not is_valid_ticket_id(tid):
                self._send_json(400, {"error": "Invalid ticket parameter: a numeric ticket id (e.g. 013) is required."})
                return
            tdir = resolve_ticket_dir(tid)
            if not tdir:
                self._send_json(404, {"error": f"Ticket {tid} not found"})
                return

            def read_file_safe(p: Path):
                return p.read_text(encoding="utf-8", errors="ignore") if p.is_file() else None

            evidence_files = []
            seen_ev = set()
            for ev_dir in wv_evidence_dirs(tdir):
                if not ev_dir.is_dir():
                    continue
                for ef in sorted(ev_dir.iterdir()):
                    if ef.is_file() and ef.name not in seen_ev:
                        seen_ev.add(ef.name)
                        is_img = ef.suffix.lower() in EVIDENCE_IMAGE_TYPES
                        evidence_files.append({
                            "name": ef.name,
                            "url": f"/api/evidence/{wv_ctx_prefix()}{tid}/{ef.name}",
                            "isImage": is_img,
                            "size": ef.stat().st_size,
                        })

            git_info = None
            try:
                res = subprocess.run(
                    ["git", "log", "--all", "-n", "5", "--oneline", f"--grep={tid}"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if res.returncode == 0 and res.stdout.strip():
                    git_info = res.stdout.strip()
            except Exception:
                pass

            # results.json (ticket 007): parsed object, or None when absent / corrupt / not an object.
            results_json = None
            try:
                rj_path = tdir / "results.json"
                if rj_path.is_file():
                    parsed = json.loads(rj_path.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict):
                        results_json = parsed
            except (OSError, ValueError):
                results_json = None

            res_data = {
                "id": tid,
                "folder": tdir.name,
                "rd": read_file_safe(tdir / "rd.md"),
                "eval": read_file_safe(tdir / "eval.md"),
                "contract": read_file_safe(tdir / "contract.md"),
                "results": read_file_safe(tdir / "results.md"),
                "resultsJson": results_json,
                "decision": read_file_safe(tdir / "user-decision.md"),
                "mockup": wv_mockup_path(tdir) is not None,
                "evidence": evidence_files,
                "git": git_info,
            }
            self._send_json(200, res_data)
            return

        if path.startswith("/vendor/"):
            vf = wv_vendor_file(path[len("/vendor/"):])
            if vf is None:
                self.send_error(404, "Not found")
                return
            body = vf.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", _WV_VENDOR_TYPES[vf.suffix.lower()])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(body)
            return

        if path.startswith("/api/ws/"):  # wv-workspace
            wsm.route(self, parsed, "GET")
            return


        if path.startswith("/api/evidence/"):
            parts = path.split("/api/evidence/")[1].split("/")
            if len(parts) >= 2:
                tid, filename = parts[0], parts[1]
                tdir_ev = resolve_ticket_dir(tid)
                if tdir_ev:
                    efile = wv_evidence_file(tdir_ev, filename)
                    if efile is not None:
                        mime_type = EVIDENCE_IMAGE_TYPES.get(
                            efile.suffix.lower(), EVIDENCE_TEXT_TYPE
                        )
                        with open(efile, "rb") as f:
                            content = f.read()
                        if mime_type == EVIDENCE_TEXT_TYPE:
                            content = scrub_secret_bytes(content, live_secret_values())
                        self.send_response(200)
                        self.send_header("Content-Type", mime_type)
                        self.send_header("Content-Length", str(len(content)))
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("Content-Security-Policy", EVIDENCE_CSP)
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(content)
                        return
            self.send_error(404, "Evidence file not found")
            return

        if path == "/api/telemetry/history":
            # Hourly trend snapshots (ticket 014, FR-4).
            self._send_json(200, {"entries": telemetry_mod.read_history(REPO_ROOT)})
            return

        if path == "/api/telemetry":
            qs = urllib.parse.parse_qs(parsed.query)
            window = (qs.get("window", ["all"])[0] or "all").lower()
            if window not in telemetry_mod.WINDOWS:
                self._send_json(400, {"error": "Invalid window: use run, today or all."})
                return
            self._send_json(200, get_telemetry_data(window))
            return

        if path == "/api/watchdog":
            # Parsed script-mode watchdog report (ticket 017, FR-5).
            # GET semantics per 001: loopback reads open (the deny-by-default
            # gate above already ran), token required from elsewhere.
            report = read_watchdog_report()
            if report is None:
                # No completed tick yet (e.g. first request racing the
                # startup tick): run one synchronous check so the caller
                # never gets an empty-handed 200. Failure still answers 200
                # with the empty five-key schema — the report is a health
                # view, not an action.
                try:
                    report = run_watchdog_check()
                    write_watchdog_report(report)
                except Exception as e:
                    print(f"[watchdog] synchronous check failed: {e}", file=sys.stderr)
                    report = _empty_watchdog_report()
                    report["anomalies"] = [f"watchdog check unavailable: {e}"]
            self._send_json(200, report)
            return

        if path == "/api/agent-roster":
            self._send_json(200, wv_agent_roster())
            return

        if path.startswith("/api/wv/review/"):
            tid_rv = path.rsplit("/", 1)[1]
            tdir_rv = resolve_ticket_dir(tid_rv) if is_valid_ticket_id(tid_rv) else None
            rv_file = (tdir_rv / "review.md") if tdir_rv else None
            if not rv_file or not rv_file.exists():
                self._send_json(404, {"error": "No review.md for this ticket yet."})
                return
            self._send_json(200, {"text": rv_file.read_text(encoding="utf-8")[:12000]})
            return

        if path == "/api/wv/workers":
            self._send_json(200, wv_workers_state())
            return

        if path == "/api/wv/planners":
            self._send_json(200, wv_planners_state())
            return

        if path == "/api/wv/failover":
            self._send_json(200, wv_failover_status())
            return

        if path == "/api/wv/claude":
            if self._is_viewer():
                self._send_json(403, {"error": "This is a read-only link."})
                return
            self._send_json(200, wv_claude_info())
            return

        if path == "/api/wv/agent-models":
            self._send_json(200, wv_agent_models())
            return

        if path == "/api/wv/router":
            self._send_json(200, _wv_router_status_view())
            return

        if path == "/api/share":
            if self._is_viewer():
                self._send_json(403, {"error": "This is a read-only link."})
                return
            body = json.dumps({"viewerToken": get_viewer_token()}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/wv/logo":
            data = wv_logo((urllib.parse.parse_qs(parsed.query).get("id") or [""])[0])
            if not data:
                self.send_error(404, "No logo")
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
            self.send_header("Cache-Control", "private, max-age=604800")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/wv/catalog":
            scope = wv_discovery_scope()
            cat, stale = wv_catalog("refresh=1" in (parsed.query or "")) if "opencode" in scope else ([], False)
            providers = [p for p in cat if p.get("id") != "claude"]
            ids = wv_connected_ids() if "opencode" in scope else []
            if "claude" in scope:
                ce = wv_claude_entry()
                providers.insert(0, ce)
                if ce["claudeLoggedIn"]:
                    ids = ids + ["claude"]
            self._send_json(200, {"providers": providers, "connected": ids, "stale": stale})
            return

        if path == "/api/wv/providers":
            self._send_json(200, wv_providers())
            return

        if path == "/api/wv/timeline":
            self._send_json(200, wv_timeline())
            return

        if path == "/api/wv/projects":
            self._send_json(200, wv_projects())
            return

        if path == "/api/wv/project-evidence":
            qs = urllib.parse.parse_qs(parsed.query)
            got = wv_project_evidence(qs.get("project", [""])[0], qs.get("ticket", [""])[0], qs.get("name", [""])[0])
            if not got:
                self.send_error(404, "Evidence file not found")
                return
            self.send_response(200)
            self.send_header("Content-Type", got[0])
            self.send_header("Content-Length", str(len(got[1])))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", EVIDENCE_CSP)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(got[1])
            return

        if path == "/api/wv/project-ticket":
            qs = urllib.parse.parse_qs(parsed.query)
            code, payload = wv_project_ticket(qs.get("project", [""])[0], qs.get("ticket", [""])[0])
            self._send_json(code, payload)
            return

        if path == "/api/wv/overview":
            self._send_json(200, wv_overview())
            return

        if path == "/api/wv/worker-activity":
            qs = urllib.parse.parse_qs(parsed.query)
            t = (qs.get("ticket", [""])[0] or "").strip()
            if not is_valid_ticket_id(t):
                self._send_json(400, {"error": "A numeric ticket id is required."})
                return
            code, payload = wv_worker_activity(t, (qs.get("project", [""])[0] or ""))
            self._send_json(code, payload)
            return

        if path == "/api/wv/steps":
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("router", [""])[0] == "1":
                self._send_json(200, wv_opencode_steps(None, True))
                return
            t = (qs.get("ticket", [""])[0] or "").strip()
            base_root = None
            pm = re.fullmatch(r"([A-Z]{2,3})-([0-9]{3,})", t)
            if pm:  # another project's ticket as the board names it (ADM-001): that project's folder, not the hub's
                pre = wv_prefixes()
                base_root = next((f["root"] for f in wv_fleets() if pre.get(wv_norm_root(f["root"])) == pm.group(1)), None)
                t = pm.group(2)
                if not base_root:
                    self._send_json(404, {"error": "Unknown project prefix."})
                    return
            if not is_valid_ticket_id(t):
                self._send_json(400, {"error": "A numeric ticket id is required."})
                return
            self._send_json(200, wv_opencode_steps(t, False, base_root=base_root))
            return

        if path.startswith("/api/office/"):
            wv_office_serve(self, path)
            return

        if path == "/api/wv/runtime":
            code, result = wv_runtime_preview(query=parsed.query)
            self._send_json(code, result)
            return

        if path == "/api/wv/settings":
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                self._send_json(200, wv_settings_view((qs.get("scope") or ["project"])[0], (qs.get("project") or [""])[0], (qs.get("ticket") or [""])[0]))
            except ValueError as e:
                self._send_json(400, {"error": str(e)})
            return

        if path == "/api/wv/agent-used":
            try:
                self._send_json(200, wv_agent_used())
            except Exception as e:
                self._send_json(500, {"error": str(e)})
            return

        if path == "/api/logs":
            # Ticket 011: bounded worker log streaming (FR-3).
            # The ticket parameter is sanitized to a strict charset
            # (alphanumeric + dash) so the job/logs glob can never be
            # turned into a path traversal; anything else is a 400.
            qs = urllib.parse.parse_qs(parsed.query)
            ticket_params = qs.get("ticket", [])
            ticket = ticket_params[0].strip() if ticket_params else ""
            if not is_valid_ticket_id(ticket):
                self._send_json(400, {"error": "Invalid ticket parameter: a numeric ticket id (e.g. 013) is required."})
                return

            tail_n = 200
            tail_params = qs.get("tail", [])
            if tail_params:
                try:
                    tail_n = int(tail_params[0])
                except ValueError:
                    self._send_json(400, {"error": "Invalid tail parameter: a positive integer is required."})
                    return
                if tail_n < 1 or tail_n > 10000:
                    self._send_json(400, {"error": "Invalid tail parameter: must be between 1 and 10000."})
                    return

            logs_dir = REPO_ROOT / "job" / "logs"
            matches = sorted(logs_dir.glob(f"{ticket}-*.log")) if logs_dir.is_dir() else []
            wv_oc = wv_opencode_logs(ticket, tail_n)
            if not matches and not wv_oc:
                self._send_json(404, {"error": f"No log files found for ticket {ticket}"})
                return

            # Chronological order (oldest first, name as tie-break): for a
            # live ticket this surfaces the phase logs in the order they
            # were created — dev, then tester, then reviewer.
            def _log_sort_key(p: Path):
                try:
                    return (p.stat().st_mtime, p.name)
                except OSError:
                    return (0.0, p.name)

            files = []
            for lf in sorted(matches, key=_log_sort_key):
                entry = {"name": lf.name, "lines": []}
                try:
                    with open(lf, "r", encoding="utf-8", errors="ignore") as f:
                        all_lines = f.readlines()
                    entry["lines"] = [ln.rstrip("\r\n") for ln in all_lines[-tail_n:]]
                except OSError:
                    pass  # unreadable file: still listed, with empty lines
                files.append(entry)
            files = wv_oc + files
            self._send_json(200, {"ticket": ticket, "files": files})
            return

        self.send_error(404, "Endpoint not found")

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if self._is_viewer():
            self._send_json(403, {"error": "This is a read-only link: it can look but not change anything."})
            return

        if path.startswith("/api/ws/"):  # wv-workspace
            wsm.route(self, parsed, "POST")
            return

        if path == "/api/action":
            # POST actions ALWAYS require a valid token — including from
            # loopback (FR-2). A query-string token is never accepted here:
            # _presented_token() only reads Bearer / X-Auth-Token / cookie.
            #
            # Audit trail (ticket 015): every /api/action call — success or
            # failure — leaves exactly one line in job/audit.jsonl. Calls
            # rejected at the auth gate are recorded without action/params:
            # the body of a request rejected before parsing is never read.
            #
            # Ticket 056: the origin gate runs first (a cross-origin POST is
            # 403 with or without a credential, never an auth failure); the
            # token must be in a header (the wf_session cookie alone is not
            # accepted); and the body must be application/json.
            if not self._post_origin_allowed():
                self._audit_action(None, "error:403")
                self._send_json(403, {"error": "Cross-origin request rejected."})
                return

            # Ticket 081: _check_auth writes the error:401 / error:429 audit
            # line itself, before it sends the refusal.
            if not self._check_auth(require_token=True, header_only=True, audit_rejection=True):
                return

            cfg = get_config()
            if not cfg.get("dashboard", {}).get("allowRemoteActions", True):
                self._audit_action(None, "error:403")
                self._send_json(403, {"error": "Remote actions are disabled in specs/worker-fleet.config.json"})
                return

            media_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if media_type != "application/json":
                self._audit_action(None, "error:415")
                self._send_json(415, {"error": "Content-Type must be application/json."})
                return

            try:
                content_len = int(self.headers.get("Content-Length", 0))
                post_data = self.rfile.read(content_len)
                req = json.loads(post_data.decode("utf-8"))
            except Exception as e:
                self._audit_action(None, "error:400")
                self._send_json(400, {"error": f"Invalid JSON payload: {e}"})
                return

            action = req.get("action")
            ticket_id = str(req.get("ticket", "")).strip()

            if action == "set_ticket_status":
                new_status = str(req.get("status", "ready")).lower()
                if new_status not in TICKET_STATUSES:
                    self._audit_action(req, "error:400")
                    self._send_json(
                        400,
                        {
                            "error": (
                                f"Invalid status '{new_status}'. "
                                f"Valid statuses: {', '.join(TICKET_STATUSES)}."
                            )
                        },
                    )
                    return
                if new_status == "awaiting-merge":
                    # The merge gate: only the router puts a ticket there, after it verified the work.
                    self._audit_action(req, "error:400")
                    self._send_json(400, {"error": "Cannot set awaiting-merge by hand: only the router sets it, when a ticket passed verification in landing mode approve."})
                    return
                # Malformed id (BOARD, "01", traversal, Unicode digits) -> 400.
                if not is_valid_ticket_id(ticket_id):
                    self._audit_action(req, "error:400")
                    self._send_json(400, {"error": "Invalid ticket parameter: a numeric ticket id of at least 3 digits (e.g. 013) is required."})
                    return
                try:
                    wv_stage_mod().load_sf(str(REPO_ROOT), ticket_id, for_edit=True)
                except (ValueError, OSError) as exc:
                    self._audit_action(req, "error:409")
                    self._send_json(409, {"error": str(exc)})
                    return
                board_path = REPO_ROOT / "specs" / "tickets" / "BOARD.md"
                tdir = resolve_ticket_dir(ticket_id)
                if board_path.is_file():
                    rd_unreadable = False
                    with _board_lock:
                        # Check rd.md first (ticket 083): a file that cannot be read as
                        # UTF-8 text refuses the change before the board is written.
                        if tdir and (tdir / "rd.md").is_file():
                            try:
                                (tdir / "rd.md").read_bytes().decode("utf-8")
                            except (OSError, UnicodeDecodeError):
                                rd_unreadable = True
                        lines = [] if rd_unreadable else board_path.read_text(encoding="utf-8").splitlines()
                        new_lines = []
                        updated = False
                        for line in lines:
                            stripped = line.strip()
                            # Only data rows: skip the header (`#`) and separator rows.
                            if stripped.startswith("|") and not BOARD_SEPARATOR_RE.match(stripped):
                                parts = [p.strip() for p in stripped.split("|")[1:-1]]
                                if len(parts) >= 3 and parts[0] != "#" and parts[0] == ticket_id:
                                    parts[2] = new_status
                                    new_lines.append("| " + " | ".join(parts) + " |")
                                    updated = True
                                    continue
                            new_lines.append(line)
                        # Never touch the board when nothing matched.
                        if updated:
                            write_board_atomic(board_path, "\n".join(new_lines) + "\n")

                    if rd_unreadable:
                        self._audit_action(req, "error:409")
                        self._send_json(
                            409,
                            {
                                "error": (
                                    f"Ticket {ticket_id}: specs/tickets/{tdir.name}/rd.md "
                                    "is not readable UTF-8 text, so the status was not changed. "
                                    "Fix the file, then try again."
                                )
                            },
                        )
                        return

                    # rd.md is touched only inside the exactly-resolved folder.
                    if not updated and not tdir:
                        self._audit_action(req, "error:404")
                        self._send_json(404, {"error": f"Ticket {ticket_id} not found"})
                        return
                    if tdir:
                        rd_path = tdir / "rd.md"
                        if rd_path.is_file():
                            set_rd_header_status(rd_path, new_status)

                    try:
                        wv_stage_mod().set_status(str(REPO_ROOT), ticket_id, new_status)
                    except Exception:
                        pass
                    self._audit_action(req, "ok")
                    self._send_json(200, {"ok": True, "ticket": ticket_id, "newStatus": new_status, "updated": updated})
                    return

            elif action == "set_ticket_priority":
                new_prio = str(req.get("prio", "")).strip().upper()
                if new_prio not in TICKET_PRIORITIES:
                    self._audit_action(req, "error:400")
                    self._send_json(
                        400,
                        {
                            "error": (
                                f"Invalid priority '{new_prio}'. "
                                f"Valid priorities: {', '.join(TICKET_PRIORITIES)}."
                            )
                        },
                    )
                    return
                # Ticket ids are numeric; reject anything else (notably the
                # `#` header cell) before the board is even opened.
                if not re.fullmatch(r"\d+", ticket_id):
                    self._audit_action(req, "error:400")
                    self._send_json(400, {"error": "Invalid ticket id: expected digits only."})
                    return
                board_path = REPO_ROOT / "specs" / "tickets" / "BOARD.md"
                updated = False
                with _board_lock:
                    if board_path.is_file():
                        lines = board_path.read_text(encoding="utf-8").splitlines()
                        new_lines = []
                        for line in lines:
                            stripped = line.strip()
                            # Only data rows: skip the header (`#`) and separator rows.
                            if stripped.startswith("|") and not BOARD_SEPARATOR_RE.match(stripped):
                                parts = [p.strip() for p in stripped.split("|")[1:-1]]
                                if len(parts) >= 5 and parts[0] != "#" and parts[0] == ticket_id:
                                    if len(parts) >= 6:
                                        # 6-column row: Prio is the 5th cell.
                                        parts[4] = new_prio
                                    else:
                                        # Legacy 5-column row: insert Prio
                                        # between Mode and Runs.
                                        parts.insert(4, new_prio)
                                    new_lines.append("| " + " | ".join(parts) + " |")
                                    updated = True
                                    continue
                            new_lines.append(line)
                        # Never touch the board when nothing matched.
                        if updated:
                            write_board_atomic(board_path, "\n".join(new_lines) + "\n")
                if not updated:
                    self._audit_action(req, "error:404")
                    self._send_json(404, {"error": f"Ticket '{ticket_id}' not found on the board."})
                    return
                self._audit_action(req, "ok")
                self._send_json(200, {"ok": True, "ticket": ticket_id, "prio": new_prio, "updated": True})
                return

            elif action == "submit_decision":
                decision_text = str(req.get("decision", "")).strip()
                if decision_text and not is_valid_ticket_id(ticket_id):
                    # BOARD, "01", "../../x", Unicode digits: never reaches the filesystem.
                    self._audit_action(req, "error:400")
                    self._send_json(400, {"error": "Invalid ticket parameter: a numeric ticket id of at least 3 digits (e.g. 013) is required."})
                    return
                if ticket_id and decision_text:
                    tdir_dec = resolve_ticket_dir(ticket_id)
                    if not tdir_dec:
                        self._audit_action(req, "error:404")
                        self._send_json(404, {"error": f"Ticket {ticket_id} not found"})
                        return
                    if tdir_dec:
                        dec_path = tdir_dec / "user-decision.md"
                        content = (
                            f"# User Decision for Ticket {ticket_id}\n\n"
                            f"**Submitted:** {utc_now_iso()}\n\n"
                            f"## Instructions\n{decision_text}\n"
                        )
                        dec_path.write_text(content, encoding="utf-8")

                        patterns = [
                            str(REPO_ROOT / ".claude" / "worktrees" / "*" / "job" / "status.json"),
                            str(REPO_ROOT / "job" / "status-*.json"),
                            str(REPO_ROOT / "job" / "status.json"),
                        ]
                        found_files = []
                        for p in patterns:
                            found_files.extend(glob.glob(p))
                        for fpath_str in set(found_files):
                            fpath = Path(fpath_str)
                            try:
                                wdata = json.loads(fpath.read_text(encoding="utf-8"))
                                if is_ticket_ref(wdata.get("ticket", ""), ticket_id):
                                    if wdata.get("phase") == "blocked":
                                        wdata["phase"] = "implementing"
                                        wdata["updatedAt"] = utc_now_iso()
                                        wdata["note"] = f"Unblocked via Fleet Control: {decision_text[:80]}"
                                        fpath.write_text(json.dumps(wdata, indent=2) + "\n", encoding="utf-8")
                            except Exception:
                                pass

                        self._audit_action(req, "ok")
                        self._send_json(200, {"ok": True, "ticket": ticket_id, "file": str(dec_path.relative_to(REPO_ROOT))})
                        return

            elif action == "decide_permission":
                pid = str(req.get("id", "")).strip()
                verdict = str(req.get("decision", "")).strip().lower()
                pfile = wv_permission_file(pid)
                if not PERMISSION_ID_RE.match(pid) or verdict not in ("allow", "deny") or not pfile.is_file():
                    self._audit_action(req, "error:400")
                    self._send_json(400, {"error": "Invalid permission id or decision (allow|deny)."})
                    return
                d = json.loads(pfile.read_text(encoding="utf-8"))
                d.update({"status": verdict, "decidedAt": utc_now_iso()})
                pfile.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
                self._audit_action(req, "ok")
                self._send_json(200, {"ok": True, "id": pid, "decision": verdict})
                return

            elif action == "reset_telemetry":
                # Ticket 014 (FR-3): record a baseline instead of deleting
                # any data; telemetry views then count from this instant.
                try:
                    stamp = telemetry_mod.write_baseline(REPO_ROOT)
                except Exception as e:
                    self._audit_action(req, "error:500")
                    self._send_json(500, {"error": str(e)})
                    return
                self._audit_action(req, "ok")
                self._send_json(200, {"ok": True, "baseline": stamp})
                return

            elif action == "trigger_watchdog":
                script = REPO_ROOT / ".claude" / "scripts" / "watchdog-check.sh"
                if script.is_file():
                    try:
                        res = subprocess.run(["bash", str(script)], cwd=REPO_ROOT, capture_output=True, text=True, timeout=15)
                        self._audit_action(req, "ok")
                        self._send_json(200, {"ok": True, "output": res.stdout, "errors": res.stderr})
                        return
                    except Exception as e:
                        self._audit_action(req, "error:500")
                        self._send_json(500, {"error": str(e)})
                        return

            elif action == "reap_completed":
                # Ticket 026 (FR-4): run the completed-worktree reaper with
                # --apply and return its JSON report (same pattern as
                # trigger_watchdog above; the 015 audit hook wraps this like
                # every other action). The optional "path" parameter scopes
                # the reap to exactly one worktree directory for safe
                # testing — without it the full-registry reap runs, which is
                # the router's post-merge job. The script itself enforces
                # the four-gate safety check (done + merged + evidence +
                # clean) and never removes anything that fails a gate.
                script = REPO_ROOT / ".claude" / "scripts" / "watchdog-check.sh"
                if script.is_file():
                    scope_path = str(req.get("path", "") or "").strip()
                    cmd = ["bash", str(script), "--reap-completed", "--apply"]
                    if scope_path:
                        cmd += ["--path", scope_path]
                    try:
                        res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
                        if res.returncode != 0:
                            self._audit_action(req, "error:500")
                            self._send_json(500, {"error": (res.stderr or res.stdout or "watchdog-check.sh failed").strip()})
                            return
                        try:
                            report = json.loads(res.stdout)
                        except Exception:
                            report = res.stdout
                        self._audit_action(req, "ok")
                        self._send_json(200, {"ok": True, "report": report, "errors": res.stderr})
                        return
                    except Exception as e:
                        self._audit_action(req, "error:500")
                        self._send_json(500, {"error": str(e)})
                        return
            elif action == "resume_swarm":
                # Ticket 028 (FR-1): queue a swarm-wide resume intent at
                # job/control/_swarm.json (the leading underscore can never
                # collide with a ticket id file, and it is NOT the stray
                # `.continue` opencode CLI artifact). The server stays
                # non-privileged: the router consumes + deletes it.
                try:
                    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
                    intent = {"action": "resume", "issuedAt": utc_now_iso(), "by": "dashboard"}
                    fd, tmp = tempfile.mkstemp(dir=str(CONTROL_DIR), prefix="._swarm.", suffix=".tmp")
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as fh:
                            fh.write(json.dumps(intent) + "\n")
                        os.replace(tmp, CONTROL_DIR / "_swarm.json")
                    except Exception:
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
                        raise
                except Exception as e:
                    self._audit_action(req, "error:500")
                    self._send_json(500, {"error": str(e)})
                    return
                self._audit_action(req, "ok")
                self._send_json(200, {"ok": True, "action": action, "queued": True, "intentFile": "job/control/_swarm.json"})
                return
            elif action in WV_ACTIONS:
                try:
                    if action in ("wv_codex_login", "wv_codex_logout") and not self._is_local():
                        code, payload = 403, {"error": "Signing in to or out of Codex happens on the computer itself. Do it from that computer."}
                    elif action == "wv_claude_login" and not self._is_local():
                        code, payload = 403, {"error": "Switching the Claude account opens a browser on the computer itself. Do it from that computer."}
                    else:
                        if action == "chat_call":
                            req = dict(req)
                            req["_desktop"] = bool(self._is_local())  # chat-desktop: set here, never taken from the browser
                        code, payload = wv_run_action(action, req, ticket_id)
                    if code == 200 and action in WV_CLEARS_ISSUE:
                        wv_clear_issue()
                except Exception as e:
                    code, payload = 500, {"error": str(e)}
                self._audit_action(req, "ok" if code == 200 else f"error:{code}")
                self._send_json(code, payload)
                return
            elif action == "dispatch_now":
                # Ticket 080 (FR-1..FR-3): queue a Dispatch now intent at
                # job/control/_dispatch.json, same atomic pattern as
                # resume_swarm. Any other body field is ignored; the router
                # consumes + deletes the file.
                try:
                    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
                    intent = {"action": "dispatch", "issuedAt": utc_now_iso(), "by": "dashboard"}
                    fd, tmp = tempfile.mkstemp(dir=str(CONTROL_DIR), prefix="._dispatch.", suffix=".tmp")
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as fh:
                            fh.write(json.dumps(intent) + "\n")
                        os.replace(tmp, CONTROL_DIR / "_dispatch.json")
                    except Exception:
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
                        raise
                except Exception as e:
                    self._audit_action(req, "error:500")
                    self._send_json(500, {"error": str(e)})
                    return
                self._audit_action(req, "ok")
                self._send_json(200, {"ok": True, "action": action, "queued": True, "intentFile": "job/control/_dispatch.json"})
                return
            elif action in CONTROL_ACTIONS:
                # Remote control intents (ticket 013, FR-1/FR-2/FR-5): the
                # server never touches agents — it validates the request and
                # queues a job/control/<ticket>.json intent file for the
                # router's next cycle. POST auth was already enforced above
                # (001: POSTs ALWAYS require the token, even loopback).
                if not is_valid_ticket_id(ticket_id):
                    # FR-1: malformed ids (BOARD, "01", "013-remote-control")
                    # are a 400; only a well-formed NNN can then 404.
                    self._audit_action(req, "error:400")
                    self._send_json(400, {"error": "Invalid ticket parameter: a numeric ticket id of at least 3 digits (e.g. 013) is required."})
                    return
                if not find_ticket_folder(ticket_id):
                    # Well-formed id with no specs/tickets/NNN-* directory.
                    self._audit_action(req, "error:404")
                    self._send_json(404, {"error": f"Ticket {ticket_id} not found"})
                    return
                ticket_status = get_ticket_status_for_control(ticket_id)
                if action == "pause_ticket" and ticket_status == "done":
                    # FR-2: pausing a finished ticket is meaningless — reject.
                    self._audit_action(req, "error:400")
                    self._send_json(400, {"error": f"Cannot pause ticket {ticket_id}: it is already done."})
                    return
                if action == "stop_worker" and ticket_status == "done":
                    # Finished work must never be stopped/reset to ready.
                    self._audit_action(req, "error:400")
                    self._send_json(400, {"error": f"Cannot stop ticket {ticket_id}: it is already done."})
                    return
                if action == "stop_worker" and ticket_status == "budget-exceeded":
                    # FR-5: budget enforcement already stopped this worker —
                    # friendly no-op, no intent file written.
                    self._audit_action(req, "ok")
                    self._send_json(200, {"ok": True, "ticket": ticket_id, "action": action, "note": "already stopped"})
                    return
                target = None
                if action == "approve_merge":
                    if ticket_status != "awaiting-merge":
                        # The merge gate: only a ticket waiting at it can be approved.
                        self._audit_action(req, "error:400")
                        self._send_json(400, {"error": f"Cannot approve merge for ticket {ticket_id}: status is {ticket_status or 'unknown'}, not awaiting-merge."})
                        return
                    gate = merge_gate_state(ticket_id)
                    if gate == "merging":
                        self._audit_action(req, "error:409")
                        self._send_json(409, {"error": f"Merge already in progress for ticket {ticket_id}."})
                        return
                    folder = find_ticket_folder(ticket_id)
                    summary = approval_summary({"id": ticket_id, "folder": folder.name}) if folder else None
                    target = (summary or {}).get("target")
                    if not target or target != req.get("target"):
                        self._audit_action(req, "error:409")
                        self._send_json(409, {"error": "Approval target changed or is unverified. Refresh and verify again."})
                        return
                    queued = _json_object(_read_text_or_empty(CONTROL_DIR / f"{ticket_id}.json"))
                    if gate == "approved" and queued and queued.get("target") == target:
                        # Idempotent: keep the queued intent (issuedAt, mtime) as is.
                        self._audit_action(req, "ok")
                        self._send_json(200, {"ok": True, "ticket": ticket_id, "action": action, "queued": True, "note": "already queued"})
                        return
                intent_path = write_control_intent(ticket_id, action, target)
                if action in ("pause_ticket", "stop_worker"):
                    try:
                        wv_stage_mod().stop_ticket_worker(str(REPO_ROOT), ticket_id)
                    except Exception as e:
                        print(f"[wv] stop worker of {ticket_id} failed: {e}", file=sys.stderr)
                self._audit_action(req, "ok")
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "ticket": ticket_id,
                        "action": action,
                        "queued": True,
                        "intentFile": str(intent_path.relative_to(REPO_ROOT)),
                    },
                )
                return

            self._audit_action(req, "error:400")
            self._send_json(400, {"error": f"Unknown action '{action}' or missing parameters."})
            return

        self.send_error(404, "Endpoint not found")

    def log_message(self, format, *args):
        pass


# ---- one server for every project: a request about a ticket of another project runs in that project's folder ----
# A ticket of another project has an id like "MEL-001" (the first three letters of the project's name, then its number).
# Any request that names such a ticket (in the path, the query or a "ticket" field of the body) is run by the SAME handler
# code as a local ticket, with REPO_ROOT and the files derived from it pointing at that project's folder for the duration
# of that one request, in that request's thread only. So the drawer, its tabs, evidence, logs, mockups, dispatch, pause,
# stop, review, deliver and every other ticket action work for every project in exactly the same way.
_WV_ID_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,3})-([0-9]{3,})(?!\d)")
_WV_BODY_ID_RE = re.compile(r'("ticket"\s*:\s*")([A-Z]{2,3})-([0-9]{3,})(")')


def wv_ctx_prefix():
    return getattr(_WV_CTX, "prefix", "")


def wv_prefixes():
    """One unique letters-only prefix (2-3 capitals) per registered project: the first three letters of its name, and on a
    clash the first two plus the next free letter of the name, then any letter. {normalised root: prefix}"""
    out, used = {}, set()
    for f in wv_fleets():
        letters = (re.sub(r"[^A-Za-z]", "", f["name"]).upper() + "XXX")
        cands = [letters[:3]] + [letters[:2] + c for c in letters[2:]] + [letters[:2] + chr(c) for c in range(65, 91)]
        pick = next((c for c in cands if c not in used), letters[:3])
        used.add(pick)
        out[wv_norm_root(f["root"])] = pick
    return out


def wv_project_by_prefix(prefix):
    for f in wv_fleets():
        if wv_prefixes().get(wv_norm_root(f["root"])) == prefix:
            return f
    return None


_WV_VENDOR_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".txt": "text/plain; charset=utf-8"}


def wv_vendor_file(name):
    """The few vendored browser packages (diff2html, highlight.js), served from the dashboard folder only."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name or "") or Path(name).suffix.lower() not in _WV_VENDOR_TYPES:
        return None
    f = (Path(str(_WV_BASE_ROOT)) / ".claude" / "dashboard" / "vendor" / name)
    return f if f.is_file() else None


WV_MAX_BODY = 64 * 1024 * 1024  # a file saved in the Workspace or a picture for a ticket fits easily


def _wv_scoped(orig):
    import io as _io

    def run(self):
        found = []

        def swap(prefix, num, whole):
            f = wv_project_by_prefix(prefix)
            if not f or (found and found[0][0] != prefix):
                return whole
            if not found:
                found.append((prefix, f))
            return num

        # Runtime previews parse only the decoded ticket parameter and check its prefix against project.
        if self.path.partition("?")[0] != "/api/wv/runtime":
            self.path = _WV_ID_RE.sub(lambda m: swap(m.group(1), m.group(2), m.group(0)), self.path)
        saved_rfile = self.rfile
        try:
            if self.command == "POST":
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if n < 0 or n > WV_MAX_BODY:
                    self.close_connection = True
                    self._send_json(413 if n > 0 else 400, {"error": "The request is too large." if n > 0 else "Bad Content-Length."})
                    return None
                # nothing of a request is read before it is known to be allowed: the handler below refuses it from its headers alone
                refused = self._is_viewer() or not self._post_origin_allowed()
                if not refused and not self._check_auth(require_token=True, header_only=True, audit_rejection=self.path.startswith("/api/action")):
                    self.close_connection = True
                    return None
                if refused:
                    self.close_connection = True
                    return orig(self)
                body = self.rfile.read(n) if n else b""
                text = _WV_BODY_ID_RE.sub(lambda m: m.group(1) + swap(m.group(2), m.group(3), m.group(2) + "-" + m.group(3)) + m.group(4), body.decode("utf-8", "replace"))
                new_body = text.encode("utf-8")
                del self.headers["Content-Length"]
                self.headers["Content-Length"] = str(len(new_body))
                self.rfile = _io.BytesIO(new_body)
            if found:
                _WV_CTX.root = found[0][1]["root"]
                _WV_CTX.prefix = found[0][0] + "-"
            return orig(self)
        finally:
            _WV_CTX.root = None
            _WV_CTX.prefix = ""
            self.rfile = saved_rfile

    return run


for _wv_m in ("do_GET", "do_POST"):
    setattr(FleetControlHandler, _wv_m, _wv_scoped(getattr(FleetControlHandler, _wv_m)))


_wv_router_status_view = _wv_swr(4, 30)(wv_router_status)


def _wv_bind(server):
    """HTTPServer.server_bind without its look-up of this computer's full name: on macOS that can hang for half a minute, and nothing uses it"""
    socketserver.TCPServer.server_bind(server)
    server.server_name, server.server_port = "localhost", server.server_address[1]


class FleetControlServerV4(http.server.ThreadingHTTPServer):
    server_bind = _wv_bind


class FleetControlServer(http.server.ThreadingHTTPServer):
    """Dual-stack server: binds IPv6 `::` with V6ONLY disabled so both IPv6
    clients (`::1`) and IPv4 clients (arriving as ::ffff:127.0.0.1 etc.)
    reach the same listener — required for address-based loopback auth to
    treat both families correctly (FR-1)."""

    address_family = socket.AF_INET6
    daemon_threads = True

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except OSError:
            pass
        _wv_bind(self)


def _wv_same_folder(a, b):
    """one folder can be spelled in several ways (C:/Users/LONGNA~1, /var and /private/var on macOS, upper and lower case on Windows)"""
    if not a or not b:
        return False
    try:
        return os.path.samefile(a, b)
    except OSError:
        return wv_norm_root(a) == wv_norm_root(b)


def run_server(port: int = 3080):
    try:
        httpd = FleetControlServer(("::", port), FleetControlHandler)
    except OSError:
        # No IPv6 in this environment — fall back to IPv4-only.
        httpd = FleetControlServerV4(("0.0.0.0", port), FleetControlHandler)
    print(f"🚀 Workov server listening on http://127.0.0.1:{port}", flush=True)
    warn_if_weak_token(get_auth_token())
    # Script-mode watchdog scheduler (ticket 017, FR-1): runs the first
    # watchdog-check.sh --json immediately on startup, then every
    # watchdog.intervalSeconds. Daemon thread — it can never block or crash
    # the HTTP server, and tick failures retry on the next tick.
    start_watchdog_scheduler()
    # Telemetry history ring (ticket 014, FR-4): snapshot now, then hourly.
    start_telemetry_history()
    # SSE file-watcher (ticket 027): daemon thread, failures never crash the server.
    start_sse_watcher()
    try:
        # wv-one-dashboard: remember which dashboard serves this computer, so other projects do not start their own
        # wv-hub-guard: a live hub of another project means this server must not run
        try:
            _hub = Path.home() / ".workov" / "hub.json"
            _hub.parent.mkdir(parents=True, exist_ok=True)
            _mine = str(_WV_BASE_ROOT if "_WV_BASE_ROOT" in globals() else REPO_ROOT)
            _other = None
            try:
                _d = json.loads(_hub.read_text(encoding="utf-8"))
                if not _wv_same_folder(_d.get("root", ""), _mine) and int(_d.get("port", 0)) != port:
                    import socket as _sk
                    with _sk.create_connection(("127.0.0.1", int(_d["port"])), 0.5):
                        _other = _d
            except Exception:
                _other = None
            if _other:
                print(f"[wv] the one dashboard for every project is already running at http://127.0.0.1:{_other['port']}/ ; this one exits.", file=sys.stderr)
                httpd.server_close()
                sys.exit(0)
            _hub.write_text(json.dumps({"root": str(_WV_BASE_ROOT if "_WV_BASE_ROOT" in globals() else REPO_ROOT).replace(chr(92), "/"), "port": port}), encoding="utf-8")
        except SystemExit:
            raise
        except Exception:
            pass
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Workov server...")
        httpd.server_close()



_wv_timeline_one_fn = _wv_timeline_one


def wv_timeline():
    """Every project's timeline, one list; other projects' ids as PREFIX-NNN."""
    tickets = []
    note = ""
    prefixes = wv_prefixes()
    for f in wv_fleets():
        root = f["root"]
        own = False
        _WV_CTX.root = root
        try:
            part = _wv_timeline_one_fn()
        except Exception:
            part = {"tickets": []}
        finally:
            _WV_CTX.root = None
        note = note or part.get("note", "")
        pre = prefixes.get(wv_norm_root(root), "")
        for t in part.get("tickets", []):
            if not own and pre:
                t["id"] = pre + "-" + t["id"]
            t["project"] = f["name"]
            tickets.append(t)
    return {"tickets": sorted(tickets, key=lambda t: t["since"], reverse=True), "note": note}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="worker-fleet Fleet Control Server")
    parser.add_argument("--port", type=int, default=3080, help="Server port (default: 3080)")
    args = parser.parse_args()
    # Ticket 089, FR-17: a legacy-only config would make get_config() fall back to
    # defaults (allowRemoteActions on, the default tunnel). Refuse before any
    # socket is bound or any scheduler is started.
    if (
        not os.path.lexists(REPO_ROOT / "specs" / "worker-fleet.config.json")
        and os.path.lexists(REPO_ROOT / LEGACY_CONFIG_REL)
    ):
        print(
            "dashboard-server.py: error: specs/worker-fleet.config.json is missing but "
            f"{LEGACY_CONFIG_REL} exists, and that file is no longer read. Run "
            "python3 .claude/scripts/apply-setup.py to migrate it. Nothing was started.",
            file=sys.stderr,
        )
        sys.exit(1)
    run_server(args.port)
