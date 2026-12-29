#!/usr/bin/env python3
"""selftest.py: zero-dependency self-test suite for the worker-fleet workflow.

Builds a minimal throwaway repo fixture under /tmp/opencode/selftest-* (a
copy of .claude/scripts + the dashboard UI + a fixture BOARD.md and a
fixture ticket), starts the real dashboard server on an ephemeral port in
the 20000-21000 range against that fixture, and asserts the workflow's own
plumbing with real HTTP and filesystem assertions:

  * the auth model (ticket 001): loopback reads open, POST always needs a
    token, non-loopback clients rejected, 5-strike lockout, query-string
    tokens never accepted for POST;
  * the remote gate (ticket 052): a loopback request that carries a proxy
    header is remote (auth_proxied_requires_token), remote visitors get only
    the sign-in page (signin_page_for_remote), and the lockout is keyed per
    client (auth_lockout_keyed_per_client);
  * browser-side threats (ticket 064): a loopback request whose Host is not
    localhost or an IP address is remote, the defence against DNS rebinding
    (auth_local_host_allowlist); the app page carries a strict CSP with a
    per-response nonce (app_page_csp); a local visit sets no token cookie and
    clears an old one (local_bootstrap_sets_no_cookie);
  * action validation + secret hygiene (ticket 002);
  * board parsing, evidence path safety;
  * dashboard hardening (ticket 056): actions need a header token, the
    dashboard's own origin and JSON (action_post_requires_header_token,
    action_post_cross_origin_rejected, action_post_requires_json); evidence is
    served inert (evidence_served_inert); the lockout key follows the
    configured tunnel provider (auth_lockout_provider_keyed) and the failure
    table stays bounded and expiring (auth_failure_table_bounded);
  * lockout counts attempts, not requests (ticket 057): one wrong value
    re-sent counts once (auth_repeat_counted_once) and a blank credential is
    absent (auth_blank_not_counted);
  * lockout follow-ups (ticket 058): the correct token still gets through a
    locked shared entry (auth_shared_lock_token_passes) and a success never
    resets a shared entry's count (auth_shared_success_keeps_count);
  * audit logging (ticket 015) when present;
  * apply-setup idempotency (on temp copies only);
  * no secret-shaped values in the repo's working tree;
  * no dashboard token in /api/state or in any file git would commit
    (ticket 046: state_hides_token, no_live_token_in_files).
  * no Telegram bot token, Slack webhook or URL credentials in any file git
    would commit, and apply-setup moving inline provider secrets out of the
    config (ticket 048: no_provider_secrets_in_files, notify_secrets_migrated).
  * /api/logs, /api/ticket and text evidence mask the dashboard token (ticket 063:
    api_files_hide_token), and the two file scans mask every path they print.

Every check prints exactly one line - "PASS <name> - <detail>",
"FAIL <name> - <detail>" or "SKIP <name> - <reason>" - followed by a final
"SUMMARY: N passed, M skipped, K failed" line. Exit code is 1 when any
check FAILs, 0 otherwise. CI-ready.

Usage:
  python3 .claude/scripts/selftest.py              # full suite
  python3 .claude/scripts/selftest.py --list       # print check names
  python3 .claude/scripts/selftest.py --filter auth    # run a subset
  python3 .claude/scripts/selftest.py --filter no_secrets

SKIP semantics (FR-3): a check whose feature ticket has not merged yet
auto-SKIPs with a note when the feature is absent - never FAILs - so the
suite is useful at every point of the rollout. Feature presence is
DETECTED, never assumed:

  * action_validation looks for 002's validation code in the copied
    dashboard-server.py (unknown-action guard + status enum guard);
  * no_secrets_tracked first checks for the pre-002 condition: a committed
    dashboard authToken in specs/worker-fleet.config.json means 002's
    hygiene has not landed in this branch -> SKIP with a rotation note;
  * audit_logged looks for 015's audit-logging code in the server;
  * board_parsing asserts status parsing and, unconditionally, exact prio
    values (ticket 006), including the P1 fallback for an invalid Prio value
    and for a legacy 5-column row.

Execution order: RUN_ORDER below keeps auth_lockout LAST among the
server checks. The lockout freezes the client IP for 10 minutes, and any
later token-presenting request would see 429 instead of the response it
is asserting on. --list prints the same order.

The real repo is never modified: existing scripts are exercised read-only
(apply-setup runs only on the temp fixture copies), and the fixture tree
is removed when the run ends.

Concurrent runs (ticket 086): each run picks a RANDOM free port in the
20000-21000 range and accepts a server only when GET /api/identity on that
port answers this run's own process id and fixture root. A port held by
anything else (another run's server, or any program) is never used: the run
stops its own process, picks another port, rewrites the fixture config's
ports and starts again, up to 5 attempts in all.
"""

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PASS = "PASS"
FAIL = "FAIL"
SKIP = "SKIP"

EPHEMERAL_PORT_RANGE = (20000, 21000)


# --- repo resolution (mirrors the other .claude/scripts helpers) ------------


def find_repo_root(start_dir: Path) -> Path:
    current = start_dir.resolve()
    for _ in range(5):
        if (current / ".claude").is_dir() or (current / "specs").is_dir() or (current / "README.md").is_file():
            return current
        if current.parent == current:
            break
        current = current.parent
    return start_dir.resolve()


REPO_ROOT = find_repo_root(Path(__file__).resolve().parent)


class SetupError(RuntimeError):
    """Fixture build or server startup failed before checks could run."""


# --- HTTP helper (raw http.client for exact request-line control) -----------


def http_request(port, method, path, *, token=None, headers=None, payload=None,
                 source_ip=None, host=None, timeout=10.0):
    """Issue one HTTP request and return (status, body_bytes).

    source_ip: bind the client socket to this local address before
    connecting, so the server sees a non-loopback client_address. The
    dashboard decides auth purely on the client socket address (ticket
    001), so this is how the LAN path is exercised from one machine.
    """
    host = host or source_ip or "127.0.0.1"
    hdrs = {}
    if payload is not None:
        hdrs["Content-Type"] = "application/json"
    if token:
        hdrs["Authorization"] = "Bearer {}".format(token)
    if headers:
        hdrs.update(headers)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None

    if source_ip is not None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.bind((source_ip, 0))
            sock.connect((host, port))
        except OSError:
            sock.close()
            raise
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.sock = sock  # pre-connected socket: connect() is never called
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def find_non_loopback_local_ip():
    """A local address that is NOT loopback, or None.

    Uses the UDP-connect trick (no packets ever leave the machine) to make
    the OS pick the primary route's source address, falling back to
    getaddrinfo on the hostname.
    """
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return None


def port_listening(port, host="127.0.0.1", timeout=0.2):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            s.connect((host, port))
            return True
        except (socket.timeout, ConnectionRefusedError, OSError):
            return False


def pick_ephemeral_port():
    """A free TCP port chosen at random inside the 20000-21000 range (FR-2).

    Random, not first-free: runs that start together must not all land on
    the same port (ticket 086).
    """
    ports = list(range(EPHEMERAL_PORT_RANGE[0], EPHEMERAL_PORT_RANGE[1] + 1))
    random.shuffle(ports)
    for p in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SetupError("no free port in the 20000-21000 range")


# --- fixture -----------------------------------------------------------------


FIXTURE_BOARD_MD = """# Ticket Board (selftest fixture)

| # | Title | Status | Mode | Prio | Runs |
| --- | --- | --- | --- | --- | --- |
| 001 | auth hardening | done | solo | P0 | alongside |
| 002 | status model and secret hygiene | done | solo | P0 | alongside |
| 010 | regression sweep | Done | solo | P2 | alongside |
| 020 | self tests | ready | solo | P1 | alongside |
| 030 | invalid prio fixture | draft | solo | urgent | alongside |
| 031 | legacy five col | draft | solo | alongside |
| 032 | lowercase prio fixture | draft | solo | p0 | alongside |
| 040 | specifying fixture | specifying | solo | P1 | alongside |
| 999 | fixture ticket | draft | solo | P2 | alongside |
"""

# A PNG-shaped blob (the bytes only need to round-trip unchanged).
FIXTURE_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c63f8cfc0f01f0005000201a5f645400000000049454e44ae426082"
)

FIXTURE_TICKET_RD = """# 999: Fixture ticket (selftest)

**Status:** draft
**Mode:** solo

Throwaway fixture ticket for the selftest suite. Never merges anywhere.
"""


def fixture_config(port):
    """Fixture specs/worker-fleet.config.json - deliberately token-free."""
    return {
        "version": "2.0.0",
        "harness": "both",
        "preset": "hybrid-bridge",
        "concurrency": {
            "maxParallelWorkers": 2,
            "mainPort": 3999,
            "reproducerPort": 3998,
            "workerBasePort": 3961,
            "dashboardPort": port,
        },
        "watchdog": {
            "intervalMinutes": 10,
            "stallThresholdMinutes": 15,
            "autoCompactWindow": 150000,
        },
        "regression": {"everyNMerges": 1},
        "models": {},
        "dashboard": {
            "enabled": True,
            "autoStartWithRouter": False,
            "port": port,
            "allowRemoteActions": True,
            "tunnel": {"provider": "cloudflared", "namedTunnel": ""},
        },
    }


def run_fixture_apply_setup(fixture: Path):
    """Run the fixture's own apply-setup.py copy (never the real repo's)."""
    apply_script = fixture / ".claude" / "scripts" / "apply-setup.py"
    cfg = fixture / "specs" / "worker-fleet.config.json"
    res = subprocess.run(
        [sys.executable, str(apply_script), "--config", str(cfg)],
        cwd=str(fixture), capture_output=True, text=True, timeout=60, check=False,
    )
    if res.returncode != 0:
        tail = (res.stdout + res.stderr).strip().splitlines()[-5:]
        raise SetupError("fixture apply-setup failed: " + " | ".join(tail))
    return res


def build_fixture():
    """Create /tmp/opencode/selftest-* fixture and return (fixture, port, token)."""
    base = Path("/tmp/opencode")
    base.mkdir(parents=True, exist_ok=True)
    fixture = Path(tempfile.mkdtemp(prefix="selftest-", dir=str(base)))
    port = pick_ephemeral_port()

    # copies of the real scripts + dashboard UI (exercised read-only)
    dst_scripts = fixture / ".claude" / "scripts"
    dst_scripts.mkdir(parents=True)
    for f in sorted((REPO_ROOT / ".claude" / "scripts").iterdir()):
        if f.is_file() and f.suffix in (".py", ".sh"):
            shutil.copy2(f, dst_scripts / f.name)
    dst_dash = fixture / ".claude" / "dashboard"
    dst_dash.mkdir(parents=True)
    for f in sorted((REPO_ROOT / ".claude" / "dashboard").iterdir()):
        if f.is_file() and f.suffix in (".html", ".css", ".js"):
            shutil.copy2(f, dst_dash / f.name)

    # fixture config (token-free), board, and ticket 999 with evidence file
    cfg_dir = fixture / "specs"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "worker-fleet.config.json").write_text(
        json.dumps(fixture_config(port), indent=2) + "\n", encoding="utf-8"
    )
    tickets_dir = cfg_dir / "tickets"
    tickets_dir.mkdir()
    (tickets_dir / "BOARD.md").write_text(FIXTURE_BOARD_MD, encoding="utf-8")
    fixture_ticket = tickets_dir / "999-fixture"
    (fixture_ticket / "evidence").mkdir(parents=True)
    (fixture_ticket / "rd.md").write_text(FIXTURE_TICKET_RD, encoding="utf-8")
    (fixture_ticket / "evidence" / "fixture.txt").write_text(
        "selftest-fixture-evidence-marker\n", encoding="utf-8"
    )
    (fixture_ticket / "evidence" / "fixture.html").write_text(
        "<html><body><script>window.selftestRan = 1;</script></body></html>\n",
        encoding="utf-8",
    )
    (fixture_ticket / "evidence" / "fixture.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><script>window.selftestRan = 1;</script></svg>\n',
        encoding="utf-8",
    )
    (fixture_ticket / "evidence" / "fixture.png").write_bytes(FIXTURE_PNG)

    # fixture apply-setup run #1: normalizes the config and generates the
    # dashboard token into the fixture's gitignored-style job/ dir
    run_fixture_apply_setup(fixture)
    auth_file = fixture / "job" / "dashboard-auth.json"
    try:
        token = str(json.loads(auth_file.read_text(encoding="utf-8"))["authToken"]).strip()
    except Exception as e:
        raise SetupError("fixture auth file unreadable ({}): {}".format(auth_file, e))
    if not token:
        raise SetupError("fixture apply-setup produced an empty auth token")

    return fixture, port, token


SERVER_START_ATTEMPTS = 5


def retarget_fixture_port(fixture: Path, port: int):
    """Point the fixture's config (and its auth file copy) at a new port.

    Same byte format as apply-setup.py writes, so the idempotency check still
    sees a normalized tree.
    """
    cfg_path = fixture / "specs" / "worker-fleet.config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg.setdefault("concurrency", {})["dashboardPort"] = port
    cfg.setdefault("dashboard", {})["port"] = port
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    auth_path = fixture / "job" / "dashboard-auth.json"
    try:
        auth = json.loads(auth_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(auth, dict) and "dashboardPort" in auth:
        auth["dashboardPort"] = port
        with open(auth_path, "w", encoding="utf-8") as fh:
            json.dump(auth, fh, indent=2)


def probe_identity(port, timeout=1.0):
    """GET /api/identity on 127.0.0.1:<port> -> (status, parsed JSON or None).

    (None, None) when nothing answered HTTP on the port.
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/api/identity", headers={"Connection": "close"})
        resp = conn.getresponse()
        raw = resp.read(65536)
        try:
            doc = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            doc = None
        return resp.status, doc
    except (OSError, http.client.HTTPException):
        return None, None
    finally:
        conn.close()


def is_own_server(doc, proc, fixture: Path):
    """True only when /api/identity names this process and this fixture."""
    if not isinstance(doc, dict) or doc.get("app") != "worker-fleet":
        return False
    try:
        same_pid = int(doc.get("pid")) == proc.pid
    except (TypeError, ValueError):
        return False
    root = doc.get("root")
    if not same_pid or not isinstance(root, str) or not root:
        return False
    return os.path.realpath(root) == os.path.realpath(str(fixture))


def start_fixture_server(fixture: Path, port: int):
    """Start the fixture's dashboard-server.py; return (proc, ok, log_path).

    ok is True only when GET /api/identity on the port answers HTTP 200 with
    this process's pid and this fixture's root (ticket 086, FR-1). Any other
    listener on the port is never accepted: the process this function started
    is stopped before it returns ok=False.
    """
    log_path = fixture / "server.log"
    # A fixture must never register itself in the user's live hub.
    home = fixture / ".fixture-home"
    home.mkdir(exist_ok=True)
    stage = Path.home() / ".wv-bin" / "wv-stage.py"
    if stage.is_file():
        (home / ".wv-bin").mkdir(exist_ok=True)
        shutil.copyfile(stage, home / ".wv-bin" / stage.name)
    log_fh = open(log_path, "wb")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(fixture / ".claude" / "scripts" / "dashboard-server.py"),
             "--port", str(port)],
            cwd=str(fixture), stdout=log_fh, stderr=subprocess.STDOUT,
            env=dict(os.environ, HOME=str(home), USERPROFILE=str(home)),
        )
    finally:
        log_fh.close()
    deadline = time.time() + 15
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        if port_listening(port):
            status, doc = probe_identity(port)
            if status == 200 and is_own_server(doc, proc, fixture):
                return proc, True, log_path
            if status is not None:
                break  # something else answered on this port: not our server
        time.sleep(0.1)
    stop_fixture_server(proc)
    return proc, False, log_path


def stop_fixture_server(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def log_tail(log_path: Path, limit=400):
    try:
        return log_path.read_text(encoding="utf-8", errors="ignore").strip()[-limit:]
    except OSError:
        return ""


class Ctx:
    """Shared state handed to every check."""

    def __init__(self, fixture, port, token, server_ok, server_log):
        self.fixture = fixture
        self.port = port
        self.token = token
        self.server_ok = server_ok
        self.server_log = server_log
        self.server_src = (fixture / ".claude" / "scripts" / "dashboard-server.py").read_text(
            encoding="utf-8", errors="ignore"
        )


# --- secret-scan helpers (no_secrets_tracked) --------------------------------

# Named patterns for secret-shaped values. The pattern SOURCES below are
# deliberately written so that this file itself never matches them.
SECRET_PATTERNS = [
    ("hex32", re.compile(r"(?i)\b[a-f0-9]{32}\b")),
    ("hex40", re.compile(r"(?i)\b[a-f0-9]{40}\b")),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{10,}\b")),
    ("credential-assignment", re.compile(
        r"(?i)\b(auth[_-]?token|api[_-]?key|apikey|client[_-]?secret|secret|"
        r"passw(?:or)?d|bearer[_-]?token)\b[\"']?\s*[:=]\s*[\"']?"
        r"[A-Za-z0-9+/=_.\-]{20,}"
    )),
]

# Walk exclusions: VCS internals, the gitignored runtime dir (job/ holds the
# real dashboard token by design), bytecode caches, nested worktree
# checkouts, and evidence dirs (rd.md FR-1 #11 excludes job/, .git/ and
# evidence).
EXCLUDED_DIR_NAMES = {".git", "job", "__pycache__", "worktrees", "node_modules", "evidence"}
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".pyc",
                   ".zip", ".gz", ".tgz", ".mp4", ".woff", ".woff2", ".ttf",
                   ".otf", ".db", ".sqlite", ".pdf"}


def committed_config_token():
    """Non-empty dashboard token committed in the tracked config, if any.

    A token here is the pre-002 condition: secret hygiene has not landed in
    this branch, so no_secrets_tracked must SKIP (with a rotation note)
    instead of scanning a tree that is known-compromised.
    """
    cfg_path = REPO_ROOT / "specs" / "worker-fleet.config.json"
    if not cfg_path.is_file():
        return ""
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    if not isinstance(cfg, dict):
        return ""
    tok = str(cfg.get("authToken", "") or "")
    dash = cfg.get("dashboard")
    if isinstance(dash, dict):
        tok = tok or str(dash.get("authToken", "") or "")
        tunnel = dash.get("tunnel")
        if isinstance(tunnel, dict):
            tok = tok or str(tunnel.get("authToken", "") or "")
    return tok.strip()


def _known_vendor_revision(path, text, match):
    """Only exempt the published revision at its exact metadata position."""
    if path.startswith(".claude/dashboard/workspace/monaco/vs/") and path.endswith((".js", ".css")):
        prefix = " * Version: 0.52.2("
        value = "404545bded1df6ff" "a41ea0af4e8ddb219018c6c1"
        suffix = ")"
    elif path == ".claude/dashboard/office/addons/loaders/GLTFLoader.js":
        prefix = "https://github.com/KhronosGroup/glTF/blob/"
        value = "5768b3ce0ef32bc3" "9cdf1bef10b948586635ead3"
        suffix = "/extensions/"
    else:
        return False
    return (match.group() == value and text.endswith(prefix, 0, match.start())
            and text.startswith(suffix, match.end()))


def scan_repo_for_secrets():
    """Walk the real repo's working tree looking for secret-shaped values.

    Returns (scanned_file_count, hits) where each hit is
    (relative_path, line_no, pattern_name, redacted_preview).

    Ticket-spec markdown (specs/tickets/**/*.md) is excluded: those files
    legitimately QUOTE token shapes as documentation - 002's rd.md records
    the burned pre-002 token, and 020's own eval.md carries the planted
    fixture used to prove this check has teeth. They are prose, not a
    runtime surface. Everything else - all code, all config, README, and
    any file at the repo root (including an untracked PLANTED.md) - is
    scanned.
    """
    hits = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIR_NAMES)
        for fn in sorted(filenames):
            fpath = Path(dirpath) / fn
            try:
                rel = fpath.relative_to(REPO_ROOT)
            except ValueError:
                continue
            relposix = rel.as_posix()
            if rel.is_symlink() or fpath.suffix.lower() in BINARY_SUFFIXES:
                continue
            if rel.parts[:2] == ("specs", "tickets") and fpath.suffix.lower() == ".md":
                continue
            try:
                if fpath.stat().st_size > 2_000_000:
                    continue
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            scanned += 1
            for pname, rx in SECRET_PATTERNS:
                for m in rx.finditer(text):
                    if pname == "hex40" and _known_vendor_revision(relposix, text, m):
                        continue
                    line_no = text.count("\n", 0, m.start()) + 1
                    hits.append((relposix, line_no, pname, m.group(0)[:6] + "..."))
    return scanned, hits


def list_git_addable_files():
    """Paths `git add -A` would add or that are tracked, relative to REPO_ROOT.

    Returns (paths, error). error is the first stderr line when git fails.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--cached", "--others",
             "--exclude-standard"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return [], str(e).splitlines()[0] if str(e) else "git unavailable"
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        return [], err[0] if err else "exit {}".format(proc.returncode)
    names = [n for n in proc.stdout.decode("utf-8", errors="surrogateescape").split("\0") if n]
    return names, ""


def read_live_dashboard_token():
    """authToken from job/dashboard-auth.json (read like get_auth_token), or ''."""
    auth_file = REPO_ROOT / "job" / "dashboard-auth.json"
    if auth_file.is_file():
        try:
            with open(auth_file, "r", encoding="utf-8") as f:
                return str(json.load(f).get("authToken", "")).strip()
        except Exception:
            pass
    return ""


TOKEN_PARAM_RE = re.compile(r"token=[0-9a-f]{32}")

# Ticket 048: notification provider secret shapes (kind, regex), in report order.
# The pattern SOURCES are written so that this file itself never matches them
# (no run of digits before a colon, an escaped dot in the Slack host, an
# optional "s" in the URL scheme).
PROVIDER_SECRET_PATTERNS = [
    ("telegram-bot-token", re.compile(r"(?<![A-Za-z0-9_])(?:bot)?[0-9]{6,}:[A-Za-z0-9_-]{30,}")),
    ("slack-webhook", re.compile(
        r"hooks\.slack\.com/services/T[A-Za-z0-9]{6,}/B[A-Za-z0-9]{6,}/[A-Za-z0-9]{16,}")),
    ("url-credentials", re.compile(r"https?://[^/@\s<>*]+:[^/@\s<>*]+@")),
]


# Ticket 063: the file scans report a file NAME that carries a secret and never print one.
TOKEN_PARAM_MASK_RE = re.compile(r"token=[0-9a-f]{32,}")


def mask_token_in_path(path, live):
    """path with each occurrence of the live token and each token=<32+ hex> masked."""
    if live:
        path = path.replace(live, "****")
    return TOKEN_PARAM_MASK_RE.sub("token=****", path)


def mask_provider_secrets_in_path(path):
    """path with each provider-secret match replaced by ****."""
    for _kind, rx in PROVIDER_SECRET_PATTERNS:
        path = rx.sub("****", path)
    return path


# --- checks (each returns (status, detail)) ----------------------------------


def check_auth_loopback_read_open(ctx: Ctx):
    status, body = http_request(ctx.port, "GET", "/api/state")
    if status != 200:
        return FAIL, "loopback GET /api/state without token returned {} (expected 200)".format(status)
    try:
        data = json.loads(body)
    except Exception:
        return FAIL, "loopback GET /api/state returned 200 but a non-JSON body"
    if "tickets" not in data:
        return FAIL, "loopback GET /api/state 200 but the state payload has no tickets key"
    return PASS, ("loopback GET /api/state without token -> 200 with {} tickets "
                  "(frictionless loopback read while a token IS configured)".format(len(data["tickets"])))


def check_state_hides_token(ctx: Ctx):
    """Ticket 046: /api/state never serves the dashboard token in tunnelUrl."""
    url_file = ctx.fixture / "job" / "dashboard-url.txt"
    expected = "http://127.0.0.1:{}/".format(ctx.port)
    try:
        url_file.parent.mkdir(parents=True, exist_ok=True)
        url_file.write_text("http://127.0.0.1:{}/?token={}".format(ctx.port, ctx.token),
                            encoding="utf-8")
        try:
            status, body = http_request(ctx.port, "GET", "/api/state")
        finally:
            try:
                url_file.unlink()
            except OSError:
                pass
    except Exception as e:
        return FAIL, "could not run the /api/state request: {}".format(type(e).__name__)
    if status != 200:
        return FAIL, "loopback GET /api/state returned {} (expected 200)".format(status)
    problems = []
    if ctx.token.encode("utf-8") in body:
        problems.append("the body contains the dashboard token")
    try:
        tunnel = json.loads(body).get("tunnelUrl")
    except Exception:
        return FAIL, "loopback GET /api/state returned 200 but a non-JSON body"
    if tunnel != expected:
        if isinstance(tunnel, str) and ctx.token in tunnel:
            problems.append("tunnelUrl still carries the token")
        else:
            problems.append("tunnelUrl is not the token-free URL {}".format(expected))
    if problems:
        return FAIL, "/api/state leaks the dashboard token: " + "; ".join(problems)
    return PASS, ("/api/state without a credential: 200, the body has no dashboard token, "
                  "tunnelUrl is {}".format(expected))


def check_api_files_hide_token(ctx: Ctx):
    """Ticket 063: /api/logs, /api/ticket and text evidence mask the dashboard token."""
    marker_line = "selftest scrub marker {}\n".format(ctx.token)
    planted = [
        ctx.fixture / "job" / "logs" / "999-selftest-scrub.log",
        ctx.fixture / "specs" / "tickets" / "999-fixture" / "evidence" / "scrub.log",
        ctx.fixture / "specs" / "tickets" / "999-fixture" / "results.md",
    ]
    for f in planted:
        if f.exists():
            return FAIL, "a planted file already exists: {}".format(f.name)
    created = []
    try:
        try:
            for f in planted:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(marker_line, encoding="utf-8")
                created.append(f)
            responses = [(path, http_request(ctx.port, "GET", path)) for path in (
                "/api/logs?ticket=999", "/api/ticket/999", "/api/evidence/999/scrub.log")]
        except Exception as e:
            return FAIL, "could not run the file requests: {}".format(type(e).__name__)
    finally:
        for f in created:
            try:
                f.unlink()
            except OSError:
                pass
    masked = "****" + ctx.token[-2:]
    problems = []
    for path, (status, body) in responses:
        if status != 200:
            problems.append("{} returned {}".format(path.split("?")[0], status))
        elif ctx.token.encode("utf-8") in body or masked.encode("utf-8") not in body:
            problems.append("{} serves the dashboard token".format(path.split("?")[0]))
    if problems:
        return FAIL, "; ".join(problems)
    return PASS, "/api/logs, /api/ticket and /api/evidence (text) mask the dashboard token"


def check_auth_post_requires_token(ctx: Ctx):
    s1, _ = http_request(ctx.port, "POST", "/api/action",
                         payload={"action": "set_ticket_status", "ticket": "999", "status": "ready"})
    if s1 != 401:
        return FAIL, "loopback POST /api/action without token returned {} (expected 401)".format(s1)
    # the same endpoint WITH a valid Bearer token must authorize past auth
    # (400 unknown action), proving the 401 above was the auth gate
    s2, _ = http_request(ctx.port, "POST", "/api/action", token=ctx.token,
                         payload={"action": "selftest_probe_action"})
    if s2 == 401:
        return FAIL, "POST with a valid Bearer token still returned 401 (valid token rejected)"
    if s2 != 400:
        return FAIL, "POST with a valid Bearer token returned {} (expected 400 unknown action)".format(s2)
    return PASS, "POST /api/action without token -> 401; with valid Bearer token -> 400 unknown action (authorized past auth)"


def check_auth_lan_spoof_rejected(ctx: Ctx):
    lan = find_non_loopback_local_ip()
    if not lan:
        return SKIP, ("no non-loopback local address exists in this environment - "
                      "the LAN client path cannot be exercised here")
    try:
        # request whose client socket address is the LAN address: the server
        # must demand a token (auth decides on client_address, not the Host header)
        s1, _ = http_request(ctx.port, "GET", "/api/state", source_ip=lan, host=lan)
        # loopback request wearing a spoofed Host header that claims to be the
        # LAN address: must stay open, the Host header is never consulted
        s2, _ = http_request(ctx.port, "GET", "/api/state",
                             headers={"Host": "{}:{}".format(lan, ctx.port)})
    except OSError as e:
        return SKIP, "could not connect via local non-loopback address {}: {}".format(lan, e)
    if s1 != 401:
        return FAIL, "GET /api/state from non-loopback local address {} without token returned {} (expected 401)".format(lan, s1)
    if s2 != 200:
        return FAIL, "loopback GET with spoofed Host header returned {} (expected 200 - Host header must never be consulted)".format(s2)
    return PASS, ("GET via non-loopback local address {} without token -> 401; "
                  "loopback GET with spoofed Host: {} -> 200 (auth uses the client "
                  "socket address (client_address), never the Host header)".format(lan, lan))


def check_auth_local_host_allowlist(ctx: Ctx):
    # ticket 064: a loopback request is local only when its Host names localhost
    # or an IP address (a DNS-rebinding page arrives under its own domain name)
    port = ctx.port
    rebind = {"Host": "rebind.test:{}".format(port)}
    s1, _ = http_request(ctx.port, "GET", "/api/state", headers=rebind)
    if s1 != 401:
        return FAIL, "GET /api/state with Host rebind.test and no token returned {} (expected 401)".format(s1)
    for host in ("localhost:{}".format(port), "[::1]:{}".format(port), "LOCALHOST."):
        s, _ = http_request(ctx.port, "GET", "/api/state", headers={"Host": host})
        if s != 200:
            return FAIL, "GET /api/state with Host {} and no token returned {} (expected 200)".format(host, s)
    s2, _ = http_request(ctx.port, "GET", "/api/state", headers=rebind, token=ctx.token)
    if s2 != 200:
        return FAIL, "GET /api/state with Host rebind.test and the Bearer token returned {} (expected 200)".format(s2)
    s3, _, body = http_request_full(ctx.port, "/", rebind)
    text = body.decode("utf-8", "replace")
    if s3 != 401 or 'id="signin-form"' not in text or 'id="project-name"' in text:
        return FAIL, ("GET / with Host rebind.test returned {} (expected the 401 sign-in page "
                      "without id=\"project-name\")".format(s3))
    return PASS, ("Host rebind.test: no token -> 401 (also GET / -> 401 sign-in page), with the token -> 200; "
                  "Host localhost, [::1] and LOCALHOST. without a token -> 200")


def check_auth_query_token_post_rejected(ctx: Ctx):
    # even a VALID token in the query string must not authenticate a POST
    s, _ = http_request(ctx.port, "POST", "/api/action?token=" + ctx.token,
                        payload={"action": "set_ticket_status", "ticket": "999", "status": "ready"})
    if s != 401:
        return FAIL, ("POST /api/action?token=<valid> without a header credential returned {} "
                      "(expected 401 - the query string is not an accepted POST channel)").format(s)
    return PASS, "POST /api/action?token=<valid-token> without a header credential -> 401 (query-string token rejected for POST)"


def check_action_post_requires_header_token(ctx: Ctx):
    body = {"action": "selftest_probe_action"}
    s1, _ = http_request(ctx.port, "POST", "/api/action", payload=body,
                         headers={"Cookie": "wf_session=" + ctx.token})
    if s1 != 401:
        return FAIL, "cookie-only POST /api/action returned {} (expected 401)".format(s1)
    s2, _ = http_request(ctx.port, "POST", "/api/action", payload=body, token=ctx.token)
    if s2 != 400:
        return FAIL, "POST with Authorization: Bearer returned {} (expected 400 unknown action)".format(s2)
    s3, _ = http_request(ctx.port, "POST", "/api/action", payload=body,
                         headers={"X-Auth-Token": ctx.token})
    if s3 != 400:
        return FAIL, "POST with X-Auth-Token returned {} (expected 400 unknown action)".format(s3)
    return PASS, ("cookie-only POST -> 401; Authorization: Bearer -> 400 and X-Auth-Token -> 400 "
                  "(unknown action, authorized past auth)")


def check_action_post_cross_origin_rejected(ctx: Ctx):
    body = {"action": "selftest_probe_action"}
    own = "http://127.0.0.1:{}".format(ctx.port)
    for label, hdrs, want in [
        ("Origin of another port", {"Origin": "http://127.0.0.1:{}".format(ctx.port + 1)}, 403),
        ("Origin: null", {"Origin": "null"}, 403),
        ("Sec-Fetch-Site: same-site", {"Sec-Fetch-Site": "same-site"}, 403),
        ("Sec-Fetch-Site: cross-site", {"Sec-Fetch-Site": "cross-site"}, 403),
        ("own Origin + Sec-Fetch-Site: same-origin",
         {"Origin": own, "Sec-Fetch-Site": "same-origin"}, 400),
    ]:
        s, _ = http_request(ctx.port, "POST", "/api/action", payload=body,
                            token=ctx.token, headers=hdrs)
        if s != want:
            return FAIL, "POST with {} returned {} (expected {})".format(label, s, want)
    return PASS, ("foreign Origin, Origin: null, same-site and cross-site -> 403; the dashboard's own "
                  "Origin with same-origin -> 400")


def check_action_post_requires_json(ctx: Ctx):
    raw = json.dumps({"action": "selftest_probe_action"})
    for label, ctype, want in [
        ("text/plain", "text/plain", 415),
        ("no Content-Type", None, 415),
        ("application/json; charset=utf-8", "application/json; charset=utf-8", 400),
    ]:
        conn = http.client.HTTPConnection("127.0.0.1", ctx.port, timeout=10.0)
        try:
            conn.putrequest("POST", "/api/action", skip_accept_encoding=True)
            conn.putheader("Authorization", "Bearer " + ctx.token)
            if ctype is not None:
                conn.putheader("Content-Type", ctype)
            conn.putheader("Content-Length", str(len(raw)))
            conn.endheaders(raw.encode("utf-8"))
            status = conn.getresponse().status
        finally:
            conn.close()
        if status != want:
            return FAIL, "POST with {} returned {} (expected {})".format(label, status, want)
    return PASS, "text/plain -> 415; no Content-Type -> 415; application/json; charset=utf-8 -> 400"


def check_action_validation(ctx: Ctx):
    # feature-absence detection (ticket 002): if the copied server has no
    # validation code, the feature has not merged in this branch -> SKIP.
    has_unknown_action_guard = "Unknown action" in ctx.server_src
    has_status_guard = ("not in TICKET_STATUSES" in ctx.server_src) or ("Invalid status" in ctx.server_src)
    if not (has_unknown_action_guard and has_status_guard):
        return SKIP, ("action validation not present in dashboard-server.py "
                      "(ticket 002 not merged in this branch) - nothing to enforce yet")

    board_path = ctx.fixture / "specs" / "tickets" / "BOARD.md"
    board_before = board_path.read_text(encoding="utf-8")

    s1, b1 = http_request(ctx.port, "POST", "/api/action", token=ctx.token,
                          payload={"action": "selftest_definitely_not_an_action", "ticket": "999"})
    if s1 != 400:
        return FAIL, "unknown action returned {} (expected 400)".format(s1)
    if b"Unknown action" not in b1:
        return FAIL, "unknown action returned 400 but without the Unknown-action error body"

    s2, b2 = http_request(ctx.port, "POST", "/api/action", token=ctx.token,
                          payload={"action": "set_ticket_status", "ticket": "999",
                                   "status": "definitely-bogus-status"})
    if s2 != 400:
        return FAIL, "set_ticket_status with bogus status returned {} (expected 400)".format(s2)
    if b"Invalid status" not in b2:
        return FAIL, "bogus status returned 400 but without the Invalid-status error body"
    if b"specifying" not in b2:
        return FAIL, "bogus status returned 400 but its body does not list specifying among the valid statuses"

    board_after = board_path.read_text(encoding="utf-8")
    if board_after != board_before:
        return FAIL, "a rejected (400) action still modified specs/tickets/BOARD.md"
    return PASS, "unknown action -> 400 'Unknown action'; bogus status -> 400 'Invalid status'; BOARD.md untouched by rejected requests; the 400 lists specifying among the valid statuses"


def check_board_parsing(ctx: Ctx):
    status, body = http_request(ctx.port, "GET", "/api/state")
    if status != 200:
        return FAIL, "GET /api/state returned {} (expected 200)".format(status)
    try:
        tickets = {t.get("id"): t for t in json.loads(body).get("tickets", [])}
    except Exception:
        return FAIL, "GET /api/state returned a non-JSON or ticket-less body"

    expected = {"001": "done", "002": "done", "010": "done", "020": "ready", "040": "specifying",
                "999": "draft"}
    for tid, want in expected.items():
        got = tickets.get(tid, {}).get("status")
        if got != want:
            return FAIL, "ticket {} parsed as status {!r} (expected {!r})".format(tid, got, want)

    # prio (ticket 006): asserted unconditionally with exact, case-sensitive
    # values. The parser must surface `prio` on every ticket; an invalid
    # value (030 'urgent') and a legacy 5-column row (031, no Prio cell) fall
    # back to P1, and a lowercase cell (032 'p0') is normalized to P0.
    expected_prio = {"001": "P0", "002": "P0", "010": "P2", "020": "P1",
                     "030": "P1", "031": "P1", "032": "P0", "999": "P2"}
    for tid, t in tickets.items():
        if "prio" not in t:
            return FAIL, "ticket {} is missing 'prio' in GET /api/state".format(tid)
    for tid, want in expected_prio.items():
        if tid not in tickets:
            return FAIL, "fixture ticket {} missing from GET /api/state".format(tid)
        got_prio = tickets[tid].get("prio")
        if got_prio != want:
            return FAIL, "ticket {} prio parsed as {!r} (expected {!r})".format(tid, got_prio, want)
    return PASS, ("fixture BOARD.md parsed via GET /api/state: statuses "
                  "done/done/done (normalized from 'Done')/ready/specifying/draft; prio asserted exactly "
                  "(001/002 -> P0, 010/999 -> P2, 020 -> P1) incl. fallback to P1 for an invalid "
                  "value and a legacy 5-column row, and p0 -> P0 normalization")


def check_evidence_path_safety(ctx: Ctx):
    # control: the legitimate evidence file IS served
    s0, b0 = http_request(ctx.port, "GET", "/api/evidence/999/fixture.txt")
    if s0 != 200 or b"selftest-fixture-evidence-marker" not in b0:
        return FAIL, "control request for the real evidence file returned {} (expected 200)".format(s0)

    traversals = [
        "/api/evidence/999/..%2F..%2Fspecs",                                    # rd.md example
        "/api/evidence/999/..%2F..%2F..%2Fjob%2Fdashboard-auth.json",           # would exfiltrate the token
        "/api/evidence/999/../../../job/dashboard-auth.json",                  # raw dot-segments
        "/api/evidence/999/%2e%2e%2f%2e%2e%2fjob%2fdashboard-auth.json",        # lowercase-encoded
    ]
    for path in traversals:
        s, _ = http_request(ctx.port, "GET", path)
        if s != 404:
            return FAIL, "traversal request {} returned {} (expected 404)".format(path, s)
    return PASS, ("control file served (200); 4 traversal attempts "
                  "(..%2F-encoded and raw ../, incl. job/dashboard-auth.json) all -> 404")


def check_evidence_served_inert(ctx: Ctx):
    expected = [
        ("fixture.html", "text/plain; charset=utf-8"),
        ("fixture.svg", "text/plain; charset=utf-8"),
        ("fixture.txt", "text/plain; charset=utf-8"),
        ("fixture.png", "image/png"),
    ]
    for name, want_type in expected:
        conn = http.client.HTTPConnection("127.0.0.1", ctx.port, timeout=10.0)
        try:
            conn.request("GET", "/api/evidence/999/" + name)
            resp = conn.getresponse()
            resp.read()
            status = resp.status
            ctype = resp.getheader("Content-Type", "")
            nosniff = resp.getheader("X-Content-Type-Options", "")
            csp = resp.getheader("Content-Security-Policy", "")
        finally:
            conn.close()
        if status != 200:
            return FAIL, "{} returned {} (expected 200)".format(name, status)
        if ctype != want_type:
            return FAIL, "{} Content-Type is {!r} (expected {!r})".format(name, ctype, want_type)
        if nosniff.lower() != "nosniff":
            return FAIL, "{} has X-Content-Type-Options {!r} (expected nosniff)".format(name, nosniff)
        if csp != "default-src 'none'; sandbox":
            return FAIL, "{} has Content-Security-Policy {!r}".format(name, csp)
    return PASS, ("fixture.html, fixture.svg and fixture.txt -> text/plain; charset=utf-8, fixture.png -> "
                  "image/png, each with nosniff and default-src 'none'; sandbox")


def check_audit_logged(ctx: Ctx):
    # feature-absence detection (ticket 015): no audit code in the server
    # means the feature has not merged in this branch -> SKIP, not FAIL.
    if "audit" not in ctx.server_src.lower():
        return SKIP, ("audit logging not present in dashboard-server.py "
                      "(ticket 015 not merged) - no audit code path to exercise")

    def snapshot():
        snap = {}
        job_dir = ctx.fixture / "job"
        if job_dir.is_dir():
            for f in job_dir.rglob("*"):
                if f.is_file():
                    snap[str(f.relative_to(ctx.fixture))] = hashlib.sha256(
                        f.read_bytes()).hexdigest()
        for f in ctx.fixture.rglob("*.log"):
            if f.is_file():
                snap[str(f.relative_to(ctx.fixture))] = hashlib.sha256(
                    f.read_bytes()).hexdigest()
        return snap

    before = snapshot()
    s, _ = http_request(ctx.port, "POST", "/api/action", token=ctx.token,
                        payload={"action": "set_ticket_status", "ticket": "999",
                                 "status": "in-progress"})
    if s != 200:
        return FAIL, "set_ticket_status (valid) returned {} (expected 200)".format(s)
    after = snapshot()
    changed = [k for k in set(before) | set(after)
               if before.get(k) != after.get(k)]
    if not changed:
        return FAIL, "action succeeded but no audit record appeared anywhere in the fixture"
    return PASS, "action appended an audit record ({})".format(", ".join(sorted(changed)[:3]))


def check_auth_proxied_requires_token(ctx: Ctx):
    # a loopback request that carries a proxy header is remote (ticket 052)
    hdr = {"X-Forwarded-For": "203.0.113.7"}
    s1, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr)
    if s1 != 401:
        return FAIL, "GET /api/state with X-Forwarded-For and no token returned {} (expected 401)".format(s1)
    s2, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr, token=ctx.token)
    if s2 != 200:
        return FAIL, "GET /api/state with X-Forwarded-For and the token returned {} (expected 200)".format(s2)
    s3, _ = http_request(ctx.port, "GET", "/api/state")
    if s3 != 200:
        return FAIL, "plain loopback GET /api/state without token returned {} (expected 200)".format(s3)
    return PASS, ("loopback + X-Forwarded-For: no token -> 401, with token -> 200; "
                  "plain loopback without token -> 200")


def http_request_full(port, path, headers):
    """GET path with extra headers; return (status, content_type, body_bytes)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10.0)
    try:
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.getheader("Content-Type", ""), resp.read()
    finally:
        conn.close()


def check_signin_page_for_remote(ctx: Ctx):
    s, ctype, body = http_request_full(ctx.port, "/", {"CF-Connecting-IP": "203.0.113.7"})
    if s != 401:
        return FAIL, "remote GET / without token returned {} (expected 401)".format(s)
    if "text/html" not in ctype:
        return FAIL, "remote GET / Content-Type is {!r} (expected text/html)".format(ctype)
    text = body.decode("utf-8", "replace")
    if 'id="signin-form"' not in text:
        return FAIL, "remote GET / body has no id=\"signin-form\""
    for leak in ("Fleet Control", "<script", "project-name"):
        if leak in text:
            return FAIL, "remote GET / body leaks {!r}".format(leak)
    s2, _, body2 = http_request_full(ctx.port, "/", {})
    if s2 != 200 or b'id="project-name"' not in body2:
        return FAIL, "plain loopback GET / returned {} or lacks id=\"project-name\"".format(s2)
    return PASS, ("remote GET / -> 401 text/html sign-in page (form present, no Fleet Control, "
                  "<script or project-name); plain loopback GET / -> 200 app")


APP_CSP_RE = re.compile(
    r"^default-src 'self'; script-src 'nonce-([0-9a-f]{32})'; style-src 'self' 'unsafe-inline'; "
    r"img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    r"form-action 'self'; frame-ancestors 'none'$"
)


def http_get_headers(port, path, headers=None):
    """GET path with extra headers; return (status, [(name, value), ...], body_bytes).
    Repeated headers (Set-Cookie) all stay in the list."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10.0)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, resp.getheaders(), resp.read()
    finally:
        conn.close()


def _header_values(hdrs, name):
    return [v for k, v in hdrs if k.lower() == name.lower()]


def check_dashboard_status_maps_complete(ctx: Ctx):
    # every board status the dashboard knows must be a key of each per-status map
    # (a missing RING_LOOK key throws in the Ring view)
    html = (REPO_ROOT / ".claude" / "dashboard" / "index.html").read_text(encoding="utf-8", errors="ignore")

    def literal(name, opener):
        m = re.search(r"(?m)^([ \t]*)const " + name + r"\s*=\s*" + re.escape(opener), html)
        if not m:
            return None
        close = {"[": "]", "{": "}"}[opener]
        end = html.find(("\n" + m.group(1) if opener == "{" else "") + close + ";", m.end())
        return html[m.end():end] if end > 0 else None

    order_src = literal("STATUS_ORDER", "[")
    if order_src is None:
        return FAIL, "STATUS_ORDER literal not found in index.html"
    order = re.findall(r"'([a-z-]+)'", order_src)
    problems = []
    for name in ("STATUS_LAMP", "STAGE_OF_STATUS", "RING_LOOK"):
        src = literal(name, "{")
        if src is None:
            problems.append(name + " literal not found")
            continue
        keys = {key for _, key in re.findall(r"""(?:^|,)\s*(['"]?)([a-z-]+)\1\s*:""", src)}
        # done tickets never take a ring slot, so RING_LOOK has no look for them
        missing = [s for s in order if s not in keys and not (name == "RING_LOOK" and s == "done")]
        if missing:
            problems.append(name + " lacks " + ", ".join(missing))
    m = re.search(r"TICKET_STATUSES\s*=\s*\(([^)]*)\)", ctx.server_src)
    server_statuses = re.findall(r'"([a-z-]+)"', m.group(1)) if m else []
    if not server_statuses:
        problems.append("TICKET_STATUSES not found in dashboard-server.py")
    absent = [s for s in server_statuses if s not in order]
    if absent:
        problems.append("STATUS_ORDER lacks server status " + ", ".join(absent))
    if problems:
        return FAIL, "; ".join(problems)
    return PASS, "{} statuses present in STATUS_LAMP, STAGE_OF_STATUS and RING_LOOK; all {} server statuses in STATUS_ORDER".format(len(order), len(server_statuses))


def check_app_page_csp(ctx: Ctx):
    # ticket 064 FR-1: the app page carries a strict CSP with a fresh nonce
    nonces = []
    for _ in range(2):
        s, hdrs, body = http_get_headers(ctx.port, "/")
        if s != 200:
            return FAIL, "local GET / returned {} (expected 200)".format(s)
        csps = _header_values(hdrs, "Content-Security-Policy")
        m = APP_CSP_RE.match(csps[0]) if len(csps) == 1 else None
        if m is None:
            return FAIL, "GET / Content-Security-Policy {!r} is not the app template with a 32-hex nonce".format(csps)
        nonce = m.group(1)
        text = body.decode("utf-8", "replace")
        tags = re.findall(r"<script[^>]*>", text, flags=re.IGNORECASE)
        if not tags:
            return FAIL, "GET / body has no <script tag"
        for tag in tags:
            if not tag.startswith('<script nonce="{}"'.format(nonce)):
                return FAIL, "script tag {!r} does not start <script nonce=\"<the response nonce>\"".format(tag)
        if _header_values(hdrs, "X-Frame-Options") != ["DENY"]:
            return FAIL, "GET / X-Frame-Options is {!r} (expected DENY)".format(_header_values(hdrs, "X-Frame-Options"))
        if _header_values(hdrs, "X-Content-Type-Options") != ["nosniff"]:
            return FAIL, "GET / X-Content-Type-Options is {!r} (expected nosniff)".format(
                _header_values(hdrs, "X-Content-Type-Options"))
        nonces.append(nonce)
    if nonces[0] == nonces[1]:
        return FAIL, "two GET / responses carried the same nonce {}".format(nonces[0])
    return PASS, ("GET / -> 200 with the strict CSP and a 32-hex nonce on every <script tag, "
                  "X-Frame-Options DENY, nosniff; a second GET / has a different nonce")


# Ticket 089: the cookie name the dashboard used before the rename. It is never accepted;
# the server only expires it.
LEGACY_SESSION_COOKIE = "sa_session"


def check_local_bootstrap_sets_no_cookie(ctx: Ctx):
    # ticket 064 FR-2 + ticket 089 FR-7: a local visit sets no wf_session cookie, clears an
    # old one, and always expires the pre-rename cookie
    s1, h1, _ = http_get_headers(ctx.port, "/?token=" + ctx.token)
    if s1 != 200:
        return FAIL, "local GET /?token=<token> returned {} (expected 200)".format(s1)
    if _header_values(h1, "Set-Cookie"):
        return FAIL, "local GET /?token=<token> set a cookie: {!r}".format(_header_values(h1, "Set-Cookie"))
    s2, h2, _ = http_get_headers(ctx.port, "/", {"Cookie": "wf_session=stale-selftest"})
    clear = "wf_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
    legacy_clear = LEGACY_SESSION_COOKIE + "=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
    if s2 != 200 or _header_values(h2, "Set-Cookie") != [clear, legacy_clear]:
        return FAIL, ("local GET / with a stale wf_session cookie returned {} with Set-Cookie {!r} "
                      "(expected 200 and {!r})".format(s2, _header_values(h2, "Set-Cookie"), [clear, legacy_clear]))
    s2b, h2b, _ = http_get_headers(ctx.port, "/", {"Cookie": LEGACY_SESSION_COOKIE + "=stale-selftest"})
    if s2b != 200 or _header_values(h2b, "Set-Cookie") != [legacy_clear]:
        return FAIL, ("local GET / with only the pre-rename cookie returned {} with Set-Cookie {!r} "
                      "(expected 200 and {!r})".format(s2b, _header_values(h2b, "Set-Cookie"), [legacy_clear]))
    s3, h3, _ = http_get_headers(ctx.port, "/?token=" + ctx.token, {"X-Forwarded-For": "203.0.113.7"})
    cookies = _header_values(h3, "Set-Cookie")
    want = "wf_session={}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax".format(ctx.token)
    if s3 != 200 or len(cookies) != 1 or not cookies[0].startswith(want):
        return FAIL, "proxied GET /?token=<token> returned {} with a Set-Cookie that does not start with the bootstrap cookie".format(s3)
    return PASS, ("local GET /?token= -> 200 with no Set-Cookie; local GET / with a stale cookie -> both clearing "
                  "Set-Cookie headers; local GET / with only the pre-rename cookie -> its clearing header; "
                  "proxied GET /?token= -> 200 with the bootstrap cookie")


def check_auth_lockout_keyed_per_client(ctx: Ctx):
    hdr_a = {"CF-Connecting-IP": "203.0.113.99"}
    for i in range(5):
        s, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr_a,
                            token="selftest-invalid-token-key-{}".format(i))
        if s != 401:
            return FAIL, "tunnel visitor wrong-token attempt {} returned {} (expected 401)".format(i + 1, s)
    s6, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr_a, token=ctx.token)
    if s6 != 429:
        return FAIL, "locked tunnel visitor with the right token returned {} (expected 429)".format(s6)
    s_local, _ = http_request(ctx.port, "POST", "/api/action", token=ctx.token,
                              payload={"action": "selftest_probe_action"})
    if s_local != 400:
        return FAIL, ("local POST with the token after a tunnel visitor was locked returned {} "
                      "(expected 400, not 429)").format(s_local)
    s_other, _ = http_request(ctx.port, "GET", "/api/state",
                              headers={"CF-Connecting-IP": "203.0.113.98"}, token=ctx.token)
    if s_other != 200:
        return FAIL, "other tunnel visitor with the token returned {} (expected 200)".format(s_other)
    return PASS, ("5 wrong tokens from tunnel visitor A -> 401 x5, then 429; local POST with the "
                  "token -> 400 (not locked); tunnel visitor B with the token -> 200")


def check_auth_lockout_provider_keyed(ctx: Ctx):
    cfg_path = ctx.fixture / "specs" / "worker-fleet.config.json"
    original = cfg_path.read_bytes()
    try:
        cfg = json.loads(original.decode("utf-8"))
        cfg["dashboard"]["tunnel"]["provider"] = "ngrok"
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        for i in range(5):
            s, _ = http_request(ctx.port, "GET", "/api/state", token="selftest-invalid-token-prov-{}".format(i),
                                headers={"X-Forwarded-For": "198.51.100.7",
                                         "CF-Connecting-IP": "203.0.113.{}".format(150 + i)})
            if s != 401:
                return FAIL, "ngrok visitor wrong-token attempt {} returned {} (expected 401)".format(i + 1, s)
        s6, _ = http_request(ctx.port, "GET", "/api/state", token=ctx.token,
                             headers={"X-Forwarded-For": "198.51.100.7",
                                      "CF-Connecting-IP": "203.0.113.160"})
        if s6 != 429:
            return FAIL, ("right token with a new forged CF-Connecting-IP returned {} "
                          "(expected 429: under ngrok the key is X-Forwarded-For)").format(s6)
        s7, _ = http_request(ctx.port, "GET", "/api/state", token=ctx.token,
                             headers={"X-Forwarded-For": "198.51.100.8"})
        if s7 != 200:
            return FAIL, "other X-Forwarded-For visitor with the token returned {} (expected 200)".format(s7)
    finally:
        cfg_path.write_bytes(original)
    return PASS, ("provider ngrok: 5 wrong tokens with rotating forged CF-Connecting-IP -> 401 x5, then 429 "
                  "with a new forged value; another X-Forwarded-For visitor -> 200")


def check_auth_repeat_counted_once(ctx: Ctx):
    hdr = {"CF-Connecting-IP": "203.0.113.97"}
    for i in range(10):
        s, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr,
                            token="selftest-stale-token-repeat")
        if s != 401:
            return FAIL, "stale token re-sent, request {} returned {} (expected 401)".format(i + 1, s)
    s_ok, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr, token=ctx.token)
    if s_ok != 200:
        return FAIL, ("right token after the same wrong token was sent 10 times returned {} "
                      "(expected 200: a repeat counts once)").format(s_ok)
    return PASS, ("one wrong token sent 10 times from a tunnel visitor -> 401 x10, then the right "
                  "token -> 200 (a repeat counts once)")


def check_auth_blank_not_counted(ctx: Ctx):
    hdr = {"CF-Connecting-IP": "203.0.113.96"}
    probes = (
        ("empty cookie", "/api/state", dict(hdr, Cookie="wf_session=")),
        ("blank Bearer", "/api/state", dict(hdr, Authorization="Bearer     ")),
        ("blank ?token=", "/?token=%20", dict(hdr)),
    )
    for label, path, headers in probes:
        for i in range(6):
            s, _ = http_request(ctx.port, "GET", path, headers=headers)
            if s != 401:
                return FAIL, "{} request {} returned {} (expected 401)".format(label, i + 1, s)
    s_ok, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr, token=ctx.token)
    if s_ok != 200:
        return FAIL, ("right token after 18 blank-credential requests returned {} "
                      "(expected 200: blank is absent, never counted)").format(s_ok)
    return PASS, ("empty cookie, blank Bearer and blank ?token= x6 each from a tunnel visitor -> 401 "
                  "every time, then the right token -> 200 (blank credentials are never counted)")


def check_auth_shared_lock_token_passes(ctx: Ctx):
    cfg_path = ctx.fixture / "specs" / "worker-fleet.config.json"
    original = cfg_path.read_bytes()
    try:
        cfg = json.loads(original.decode("utf-8"))
        cfg["dashboard"]["tunnel"]["provider"] = "local"
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        hdr_a = {"CF-Connecting-IP": "203.0.113.171"}
        hdr_b = {"CF-Connecting-IP": "203.0.113.172"}
        for i in range(5):
            s, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr_a,
                                token="selftest-shared-wrong-token-{}".format(i))
            if s != 401:
                return FAIL, "provider local, visitor A wrong token {} returned {} (expected 401)".format(i + 1, s)
        s_ok, _ = http_request(ctx.port, "GET", "/api/state", headers=hdr_b, token=ctx.token)
        if s_ok != 200:
            return FAIL, ("provider local, other address with the correct token returned {} "
                          "(expected 200: a locked shared entry lets the correct token through)").format(s_ok)
        conn = http.client.HTTPConnection("127.0.0.1", ctx.port, timeout=10.0)
        try:
            conn.request("GET", "/api/state", headers=dict(
                hdr_b, Authorization="Bearer selftest-shared-wrong-token-final"))
            resp = conn.getresponse()
            resp.read()
            s6, retry = resp.status, resp.getheader("Retry-After")
        finally:
            conn.close()
        if s6 != 429 or not retry:
            return FAIL, ("a sixth wrong token on the locked shared entry returned {} "
                          "Retry-After={!r} (expected 429 with Retry-After)").format(s6, retry)
    finally:
        cfg_path.write_bytes(original)
    return PASS, ("provider local: 5 wrong tokens from visitor A -> 401 x5; the correct token from another "
                  "address -> 200; a sixth wrong token -> 429 with Retry-After {}".format(retry))


def check_auth_lockout(ctx: Ctx):
    # threshold is read from the server source so the check tracks the
    # server's own configuration instead of a hardcoded guess
    m = re.search(r"AUTH_FAILURE_THRESHOLD\s*=\s*(\d+)", ctx.server_src)
    threshold = int(m.group(1)) if m else 5

    for i in range(threshold):
        s, _ = http_request(ctx.port, "POST", "/api/action",
                            token="selftest-invalid-token-{}".format(i),
                            payload={"action": "selftest_probe_action"})
        if s != 401:
            return FAIL, "invalid-token attempt {} returned {} (expected 401)".format(i + 1, s)
    s_next, _ = http_request(ctx.port, "POST", "/api/action",
                             token="selftest-invalid-token-final",
                             payload={"action": "selftest_probe_action"})
    if s_next != 429:
        return FAIL, ("attempt {} with another invalid token returned {} "
                      "(expected 429 lockout)").format(threshold + 1, s_next)
    # loopback reads without a token stay frictionless DURING the lockout
    s_read, _ = http_request(ctx.port, "GET", "/api/state")
    if s_read != 200:
        return FAIL, "loopback GET without token during lockout returned {} (expected 200)".format(s_read)
    return PASS, ("AUTH_FAILURE_THRESHOLD={}: {} invalid tokens -> 401 x{}, attempt {} -> 429 "
                  "(IP locked out); loopback read without token stays 200 during lockout"
                  ).format(threshold, threshold, threshold, threshold + 1)


def check_auth_failure_table_bounded(ctx: Ctx):
    import importlib.util
    path = ctx.fixture / ".claude" / "scripts" / "dashboard-server.py"
    spec = importlib.util.spec_from_file_location("selftest_dash_bounded", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for helper in ("auth_register_failure", "auth_is_locked", "auth_register_success",
                   "auth_failure_table_size"):
        if not hasattr(mod, helper):
            return FAIL, "dashboard-server.py has no {}()".format(helper)
    cap = mod.AUTH_FAILURE_MAX_KEYS
    threshold = mod.AUTH_FAILURE_THRESHOLD
    seconds = mod.AUTH_LOCKOUT_SECONDS
    t0 = 1_000_000.0

    # per visitor only: 30 distinct proxied keys, one failure each, share no limit
    for i in range(30):
        mod.auth_register_failure("proxied:203.0.113.{}".format(i), "proxied", now=t0)
    if mod.auth_is_locked("proxied:198.51.100.200", "proxied", now=t0):
        return FAIL, "a never-seen proxied key is locked after 30 other keys failed once"

    # an early lock, then 10,000 distinct LAN keys and 10,000 proxied keys
    for _ in range(threshold):
        mod.auth_register_failure("10.0.0.1", "lan", now=t0)
    if not mod.auth_is_locked("10.0.0.1", "lan", now=t0):
        return FAIL, "the early LAN key is not locked after {} failures".format(threshold)
    for i in range(10000):
        mod.auth_register_failure("10.{}.{}.{}".format(1 + i // 65536, (i // 256) % 256, i % 256),
                                  "lan", now=t0)
        mod.auth_register_failure("proxied:2001:db8::{:x}".format(i), "proxied", now=t0)
    size = mod.auth_failure_table_size()
    if size > cap + 2:
        return FAIL, "table size {} exceeds AUTH_FAILURE_MAX_KEYS + 2 = {}".format(size, cap + 2)
    if not mod.auth_is_locked("10.0.0.1", "lan", now=t0):
        return FAIL, "the early LAN lock was evicted by the flood"
    if mod.auth_is_locked("127.0.0.1", "local", now=t0):
        return FAIL, "127.0.0.1 is locked by LAN/tunnel traffic"

    # 2000 s later one new failure prunes everything expired
    mod.auth_register_failure("10.99.99.99", "lan", now=t0 + 2000)
    size2 = mod.auth_failure_table_size()
    if size2 > 2:
        return FAIL, "table size {} after 2000 s (expected at most 2)".format(size2)
    if mod.auth_is_locked("10.0.0.1", "lan", now=t0 + 2000):
        return FAIL, "the early lock did not expire after 2000 s"
    return PASS, ("30 distinct proxied keys with one failure each lock nothing; after 10,000 LAN and "
                  "10,000 proxied keys the table holds {} entries (cap {} + 2), the early lock survives, "
                  "127.0.0.1 is free; 2000 s later it holds {} and the early lock has expired"
                  ).format(size, cap, size2)


def check_auth_shared_success_keeps_count(ctx: Ctx):
    import importlib.util
    path = ctx.fixture / ".claude" / "scripts" / "dashboard-server.py"
    spec = importlib.util.spec_from_file_location("selftest_dash_shared", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for helper in ("auth_register_failure", "auth_is_locked", "auth_register_success",
                   "auth_lock_is_shared"):
        if not hasattr(mod, helper):
            return FAIL, "dashboard-server.py has no {}()".format(helper)
    t0 = 2_000_000.0

    # a shared key: 4 failures, a success, 1 more failure -> locked
    for _ in range(4):
        mod.auth_register_failure("proxied:unknown", "proxied", now=t0)
    mod.auth_register_success("proxied:unknown")
    mod.auth_register_failure("proxied:unknown", "proxied", now=t0)
    if not mod.auth_is_locked("proxied:unknown", "proxied", now=t0):
        return FAIL, "proxied:unknown is not locked after 4 failures, a success and 1 more failure"

    # a per-visitor key: 4 failures, a success, 4 more failures -> not locked
    key = "proxied:203.0.113.180"
    for _ in range(4):
        mod.auth_register_failure(key, "proxied", now=t0)
    mod.auth_register_success(key)
    for _ in range(4):
        mod.auth_register_failure(key, "proxied", now=t0)
    if mod.auth_is_locked(key, "proxied", now=t0):
        return FAIL, "a per-visitor key is locked after 4 failures, a success and 4 more failures"

    if not mod.auth_lock_is_shared("proxied:unknown", "proxied", now=t0):
        return FAIL, "auth_lock_is_shared is false for the locked proxied:unknown"
    mod.auth_register_failure(key, "proxied", now=t0 + 1)
    if not mod.auth_is_locked(key, "proxied", now=t0 + 1):
        return FAIL, "the per-visitor key did not lock after a fifth failure"
    if mod.auth_lock_is_shared(key, "proxied", now=t0 + 1):
        return FAIL, "auth_lock_is_shared is true for a locked per-visitor key"
    return PASS, ("proxied:unknown: 4 failures, a success, 1 more -> locked; a per-visitor key: 4, a success, "
                  "4 more -> not locked; auth_lock_is_shared true for proxied:unknown, false for a locked "
                  "per-visitor key")


# Gitignored runtime paths that a live dashboard scheduler (or Python itself)
# rewrites while the idempotence check runs; they are not apply-setup output.
RUNTIME_SNAPSHOT_SUFFIXES = (".pyc", ".pyo", ".pyd", ".log", ".tmp")
RUNTIME_SNAPSHOT_EXCLUDES = "job/, __pycache__/, *.pyc, *.log, *.tmp"


def tree_snapshot(root: Path):
    """relpath -> sha256(content) for every regular file under root, skipping
    runtime artifacts (top-level job/, __pycache__/, bytecode, *.log, *.tmp).
    A file that vanishes between listing and reading is skipped."""
    snap = {}
    for dirpath, dirnames, filenames in os.walk(root):
        skip = {"__pycache__", ".git", "worktrees"}
        if Path(dirpath) == root:
            skip.add("job")
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        for fn in sorted(filenames):
            fpath = Path(dirpath) / fn
            if fpath.suffix.lower() in RUNTIME_SNAPSHOT_SUFFIXES:
                continue
            try:
                if fpath.is_symlink():
                    continue
                digest = hashlib.sha256(fpath.read_bytes()).hexdigest()
            except (FileNotFoundError, NotADirectoryError):
                continue
            snap[str(fpath.relative_to(root))] = digest
    return snap


def check_apply_setup_idempotent(ctx: Ctx):
    before = tree_snapshot(ctx.fixture)
    run_fixture_apply_setup(ctx.fixture)   # run A
    after_a = tree_snapshot(ctx.fixture)
    run_fixture_apply_setup(ctx.fixture)   # run B (the "second run")
    after_b = tree_snapshot(ctx.fixture)

    diff_a = [k for k in set(before) | set(after_a) if before.get(k) != after_a.get(k)]
    diff_b = [k for k in set(after_a) | set(after_b) if after_a.get(k) != after_b.get(k)]
    if diff_a or diff_b:
        changed = sorted(set(diff_a) | set(diff_b))[:5]
        return FAIL, ("apply-setup is not idempotent - files changed across consecutive "
                      "runs: {}").format(", ".join(changed))

    auth_file = ctx.fixture / "job" / "dashboard-auth.json"
    try:
        tok_now = str(json.loads(auth_file.read_text(encoding="utf-8"))["authToken"]).strip()
    except Exception:
        return FAIL, "fixture auth file unreadable after apply-setup runs"
    if tok_now != ctx.token:
        return FAIL, "apply-setup rotated the dashboard token on a re-run (token must be stable)"
    return PASS, ("two consecutive apply-setup runs on the temp fixture produced zero diff "
                  "across {} files (runtime paths excluded: {}); dashboard auth token "
                  "unchanged").format(len(after_b), RUNTIME_SNAPSHOT_EXCLUDES)


def check_no_secrets_tracked(ctx: Ctx):
    # feature-absence detection (pre-002 condition): a committed dashboard
    # token in the tracked config means 002's hygiene has not landed here.
    committed = committed_config_token()
    if committed:
        return SKIP, ("specs/worker-fleet.config.json still carries a committed dashboard "
                      "authToken (pre-002 secret hygiene; ticket 002 not merged in this "
                      "branch) - rotate it via apply-setup.py once 002 lands, then re-run")

    scanned, hits = scan_repo_for_secrets()
    if hits:
        shown = ", ".join("{}:{} [{} {}]".format(p, ln, pn, pv)
                          for p, ln, pn, pv in hits[:5])
        more = " (+{} more)".format(len(hits) - 5) if len(hits) > 5 else ""
        return FAIL, "secret-shaped value(s) in the working tree: {}{}".format(shown, more)
    return PASS, ("no secret-shaped values in {} scanned files "
                  "(excluded: job/, .git/, evidence dirs, nested worktrees, "
                  "ticket-spec markdown)").format(scanned)


def check_no_live_token_in_files(ctx: Ctx):
    """Ticket 046: the live token and token=<32 hex> never sit in a committable file."""
    names, err = list_git_addable_files()
    if err:
        return SKIP, "cannot list files: git ls-files failed ({})".format(err)
    paths = []
    seen = set()
    for n in names:
        if n not in seen:
            seen.add(n)
            paths.append(n)
    evidence_dir = REPO_ROOT / "specs" / "regression-evidence"
    if evidence_dir.is_dir():
        for dirpath, _dirnames, filenames in os.walk(evidence_dir):
            for fn in filenames:
                try:
                    rel = (Path(dirpath) / fn).relative_to(REPO_ROOT).as_posix()
                except ValueError:
                    continue
                if rel not in seen:
                    seen.add(rel)
                    paths.append(rel)
    live = read_live_dashboard_token()
    entries = {}
    scanned = 0
    for rel in paths:
        name_kinds = []
        if live and live in rel:
            name_kinds.append("live-token")
        if TOKEN_PARAM_RE.search(rel):
            name_kinds.append("token-param")
        if name_kinds:
            entries[(rel, 0)] = name_kinds
        fpath = REPO_ROOT / rel
        try:
            if fpath.is_symlink() or not fpath.is_file():
                continue
            if fpath.suffix.lower() in BINARY_SUFFIXES or fpath.stat().st_size > 2_000_000:
                continue
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        for line_no, line in enumerate(text.split("\n"), 1):
            kinds = []
            if live and live in line:
                kinds.append("live-token")
            if TOKEN_PARAM_RE.search(line):
                kinds.append("token-param")
            if kinds:
                entries[(rel, line_no)] = kinds
    if entries:
        ordered = sorted(entries)
        shown = ", ".join("{}:{} [{}]".format(mask_token_in_path(p, live), ln,
                                              ", ".join(entries[(p, ln)]))
                          for p, ln in ordered[:10])
        more = " (+{} more)".format(len(ordered) - 10) if len(ordered) > 10 else ""
        return FAIL, "token found in {} place(s): {}{}".format(len(ordered), shown, more)
    return PASS, ("no live dashboard token and no token=<32 hex> in {} files "
                  "(git-addable files plus specs/regression-evidence/); "
                  "live token: {}".format(scanned, "checked" if live else "none configured"))


def check_no_provider_secrets_in_files(ctx: Ctx):
    """Ticket 048: no Telegram bot token, Slack webhook or URL credentials in a committable file."""
    names, err = list_git_addable_files()
    if err:
        return SKIP, "cannot list files: git ls-files failed ({})".format(err)
    paths = []
    seen = set()
    for n in names:
        if n not in seen:
            seen.add(n)
            paths.append(n)
    entries = {}
    scanned = 0
    for rel in paths:
        name_kinds = [kind for kind, rx in PROVIDER_SECRET_PATTERNS if rx.search(rel)]
        if name_kinds:
            entries[(rel, 0)] = name_kinds
        fpath = REPO_ROOT / rel
        try:
            if fpath.is_symlink() or not fpath.is_file():
                continue
            if fpath.suffix.lower() in BINARY_SUFFIXES or fpath.stat().st_size > 2_000_000:
                continue
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        for line_no, line in enumerate(text.split("\n"), 1):
            kinds = [kind for kind, rx in PROVIDER_SECRET_PATTERNS if rx.search(line)]
            if kinds:
                entries[(rel, line_no)] = kinds
    if entries:
        ordered = sorted(entries)
        shown = ", ".join("{}:{} [{}]".format(mask_provider_secrets_in_path(p), ln,
                                              ", ".join(entries[(p, ln)]))
                          for p, ln in ordered[:10])
        more = " (+{} more)".format(len(ordered) - 10) if len(ordered) > 10 else ""
        return FAIL, "provider secret found in {} place(s): {}{}".format(len(ordered), shown, more)
    return PASS, ("no Telegram bot token, Slack webhook or URL credentials in {} git-addable files "
                  "(gitignored paths such as job/ are not scanned)").format(scanned)


def check_notify_secrets_migrated(ctx: Ctx):
    """Ticket 048: apply-setup moves inline provider secrets into job/notify-secrets.json."""
    base = Path("/tmp/opencode")
    base.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="selftest-notify-", dir=str(base)))
    try:
        # Fake values, assembled at runtime so no literal here has a secret shape.
        fake_tg = "".join(["9876", "54321"]) + ":" + "selftest_" * 4 + "tg"
        fake_slack = "".join(["https:", "//", "hooks", ".slack", ".com", "/services/"]) + \
            "TSELFTEST1/BSELFTEST1/" + "selftestwebhook" * 2
        fake_user, fake_pass = "selftestuser", "".join(["Selftest", "Pass", "9"])
        fake_cred = fake_user + ":" + fake_pass
        fake_ntfy = "".join(["https:", "//"]) + fake_cred + "".join(["@", "ntfy.example/selftest-topic"])
        values = [fake_tg, fake_slack, fake_cred, fake_pass]

        scripts = work / ".claude" / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy2(ctx.fixture / ".claude" / "scripts" / "apply-setup.py", scripts / "apply-setup.py")
        cfg_path = work / "specs" / "worker-fleet.config.json"
        cfg_path.parent.mkdir(parents=True)
        config = fixture_config(ctx.port)
        config["notifications"] = {"providers": [
            {"type": "telegram", "botToken": fake_tg, "chatId": "-100123", "events": "all"},
            {"type": "slack", "webhook": fake_slack, "events": ["ticket_done"]},
            {"type": "ntfy", "target": fake_ntfy, "events": "all"},
        ]}
        cfg_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        secrets_path = work / "job" / "notify-secrets.json"

        def run_apply():
            return subprocess.run(
                [sys.executable, str(scripts / "apply-setup.py"), "--config", str(cfg_path)],
                cwd=str(work), capture_output=True, text=True, timeout=60, check=False)

        def leaks(text):
            return any(v in text for v in values)

        run1 = run_apply()
        if run1.returncode != 0:
            return FAIL, "apply-setup run 1 exited {} (expected 0)".format(run1.returncode)
        cfg_text = cfg_path.read_text(encoding="utf-8")
        if leaks(cfg_text):
            return FAIL, "the config still holds an inline provider secret after run 1"
        try:
            providers = json.loads(cfg_text)["notifications"]["providers"]
            tg_ref, slack_ref = providers[0]["botToken"], providers[1]["webhook"]
            ntfy_ref, ntfy_target = providers[2]["auth"], providers[2]["target"]
        except (KeyError, IndexError, TypeError, ValueError):
            return FAIL, "the config providers lost their reference fields after run 1"
        refs = [tg_ref, slack_ref, ntfy_ref]
        if not all(isinstance(r, dict) and list(r) == ["secretRef"] for r in refs) or "@" in str(ntfy_target):
            return FAIL, "the three secret fields are not {\"secretRef\": ...} references (or the ntfy target kept credentials)"
        try:
            mode = secrets_path.stat().st_mode & 0o777
            stored = json.loads(secrets_path.read_text(encoding="utf-8"))["secrets"]
        except (OSError, KeyError, TypeError, ValueError):
            return FAIL, "job/notify-secrets.json is missing or unreadable after run 1"
        if mode != 0o600:
            return FAIL, "job/notify-secrets.json has mode {:o} (expected 600)".format(mode)
        if [stored.get(r["secretRef"]) for r in refs] != [fake_tg, fake_slack, fake_cred]:
            return FAIL, "job/notify-secrets.json does not map each reference to its value"
        if leaks(run1.stdout + run1.stderr):
            return FAIL, "apply-setup run 1 printed a provider secret"
        before_cfg, before_sec = cfg_path.read_bytes(), secrets_path.read_bytes()
        run2 = run_apply()
        if run2.returncode != 0:
            return FAIL, "apply-setup run 2 exited {} (expected 0)".format(run2.returncode)
        if leaks(run2.stdout + run2.stderr):
            return FAIL, "apply-setup run 2 printed a provider secret"
        if cfg_path.read_bytes() != before_cfg or secrets_path.read_bytes() != before_sec:
            return FAIL, "a second apply-setup run changed the config or the secrets file"
        return PASS, ("apply-setup moved 3 inline provider secrets (telegram botToken, slack webhook, "
                      "ntfy URL credentials) into job/notify-secrets.json (mode 0600), left references "
                      "in the config, printed none of them, and a second run changed nothing")
    finally:
        shutil.rmtree(work, ignore_errors=True)


class RuntimeScratch:
    """A scratch repo holding a copy of apply-setup.py, a config without `runtime` and (optionally) settings.json."""

    def __init__(self, ctx: Ctx):
        base = Path("/tmp/opencode")
        base.mkdir(parents=True, exist_ok=True)
        self.work = Path(tempfile.mkdtemp(prefix="selftest-runtime-", dir=str(base)))
        scripts = self.work / ".claude" / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy2(ctx.fixture / ".claude" / "scripts" / "apply-setup.py", scripts / "apply-setup.py")
        self.cfg = self.work / "specs" / "worker-fleet.config.json"
        self.cfg.parent.mkdir(parents=True)
        config = fixture_config(ctx.port)
        config.pop("runtime", None)  # a config written before `runtime` existed
        self.cfg.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        self.settings = self.work / ".claude" / "settings.json"

    def apply(self, *flags):
        return subprocess.run(
            [sys.executable, str(self.work / ".claude" / "scripts" / "apply-setup.py"),
             "--config", str(self.cfg)] + list(flags),
            cwd=str(self.work), capture_output=True, text=True, timeout=60, check=False)

    def config(self):
        return json.loads(self.cfg.read_text(encoding="utf-8"))

    def settings_doc(self):
        return json.loads(self.settings.read_text(encoding="utf-8"))

    def write_settings(self, doc):
        self.settings.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

    def cleanup(self):
        shutil.rmtree(self.work, ignore_errors=True)


RUNTIME_HOOK_EVENTS = ("SessionStart", "PreToolUse", "PostToolUse", "SubagentStop", "Stop", "Notification", "SessionEnd")
RUNTIME_USER_SETTINGS = {
    "permissions": {"allow": ["WebSearch"]},
    "env": {"FOO": "bar", "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "5"},
    "hooks": {"PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi"}]}]},
}


def fleet_hook_commands(doc, event):
    return [h.get("command", "") for g in doc.get("hooks", {}).get(event, []) for h in g.get("hooks", [])
            if "fleet-hook.py" in h.get("command", "")]


def check_config_gains_runtime(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        before = "4.0.0"  # apply-setup migrates the fixture to the current schema
        res = sc.apply()
        if res.returncode != 0:
            return FAIL, "apply-setup exited {}: {}".format(res.returncode, (res.stdout + res.stderr).strip()[-200:])
        cfg = sc.config()
        if cfg.get("version") != before or cfg.get("runtime") != "terminal":
            return FAIL, "expected version {!r} and runtime terminal, got {!r} / {!r}".format(
                before, cfg.get("version"), cfg.get("runtime"))
        return PASS, "a config without runtime got runtime terminal and kept its version"
    finally:
        sc.cleanup()


def check_runtime_app_sets_defaults(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        for flags, want in ((("--runtime", "app"), "approve"),
                            (("--runtime", "app", "--landing", "direct"), "direct"),
                            (("--runtime", "app"), "direct")):
            res = sc.apply(*flags)
            if res.returncode != 0:
                return FAIL, "apply-setup {} exited {}".format(" ".join(flags), res.returncode)
            cfg = sc.config()
            if cfg.get("runtime") != "app" or cfg.get("landing") != want:
                return FAIL, "{}: expected runtime app and landing {}, got {!r} / {!r}".format(
                    " ".join(flags), want, cfg.get("runtime"), cfg.get("landing"))
        return PASS, "--runtime app set landing approve; --landing direct stuck, and a repeat --runtime app kept direct"
    finally:
        sc.cleanup()


def check_runtime_app_keeps_pr_landing(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        if sc.apply("--landing", "pr").returncode != 0 or sc.config().get("landing") != "pr":
            return FAIL, "could not set landing pr in the scratch config"
        res = sc.apply("--runtime", "app")
        cfg = sc.config()
        if res.returncode != 0 or cfg.get("runtime") != "app" or cfg.get("landing") != "pr":
            return FAIL, "--runtime app on a pr config: exit {}, runtime {!r}, landing {!r}".format(
                res.returncode, cfg.get("runtime"), cfg.get("landing"))
        said = [ln for ln in res.stdout.splitlines() if 'Landing stays "pr"' in ln and "--landing approve" in ln]
        if len(said) != 1:
            return FAIL, "expected one line saying landing stays pr and how to switch, got {!r}".format(said)
        res = sc.apply("--runtime", "app", "--landing", "approve")
        if res.returncode != 0 or sc.config().get("landing") != "approve":
            return FAIL, "--landing approve did not switch: {!r}".format(sc.config().get("landing"))
        return PASS, "--runtime app kept landing pr and said how to switch; --landing approve switched it"
    finally:
        sc.cleanup()


def check_settings_merge_keeps_existing(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        sc.write_settings(RUNTIME_USER_SETTINGS)
        res = sc.apply("--runtime", "app")
        if res.returncode != 0:
            return FAIL, "apply-setup exited {}".format(res.returncode)
        doc = sc.settings_doc()
        if doc.get("permissions") != RUNTIME_USER_SETTINGS["permissions"]:
            return FAIL, "permissions changed"
        env = doc.get("env", {})
        if env.get("FOO") != "bar" or env.get("CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH") != "5":
            return FAIL, "env.FOO or the user's spawn depth changed: {!r}".format(env)
        if env.get("CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS") != "1":
            return FAIL, "the missing agent-teams env key was not added"
        post = [h.get("command") for g in doc["hooks"]["PostToolUse"] for h in g["hooks"]]
        if "echo hi" not in post:
            return FAIL, "the user's PostToolUse hook is gone"
        for event in RUNTIME_HOOK_EVENTS:
            cmds = fleet_hook_commands(doc, event)
            if cmds != ['python3 -I "${CLAUDE_PROJECT_DIR}/.claude/hooks/fleet-hook.py" || true']:
                return FAIL, "{} has fleet hook commands {!r}".format(event, cmds)
        return PASS, "existing permissions, env and hooks kept; seven fleet hook entries added"
    finally:
        sc.cleanup()


def check_settings_hook_command_upgraded(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        old = 'python3 -I "${CLAUDE_PROJECT_DIR}/.claude/hooks/fleet-hook.py"'
        sc.write_settings({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": old}]}]}})
        if sc.apply("--runtime", "app").returncode != 0:
            return FAIL, "--runtime app run failed"
        doc = sc.settings_doc()
        want = ['python3 -I "${CLAUDE_PROJECT_DIR}/.claude/hooks/fleet-hook.py" || true']
        if fleet_hook_commands(doc, "Stop") != want:
            return FAIL, "Stop has fleet commands {!r} (expected the upgraded one only)".format(
                fleet_hook_commands(doc, "Stop"))
        first = sc.settings.read_bytes()
        if sc.apply("--runtime", "app").returncode != 0 or sc.settings.read_bytes() != first:
            return FAIL, "a second run changed settings.json"
        return PASS, "an old-form fleet entry was replaced in place (no duplicate) and a repeat run changed nothing"
    finally:
        sc.cleanup()


def check_runtime_app_warns_missing_hook(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    warning = "WARNING: .claude/hooks/fleet-hook.py is missing or not tracked by git"
    try:
        res = sc.apply("--runtime", "app")
        if res.returncode != 0 or warning not in res.stdout:
            return FAIL, "missing hook file: exit {} and output {!r}".format(res.returncode, res.stdout[-200:])
        hook = sc.work / ".claude" / "hooks" / "fleet-hook.py"
        hook.parent.mkdir(parents=True)
        hook.write_text("# hook\n", encoding="utf-8")
        res = sc.apply("--runtime", "app")
        if res.returncode != 0 or warning in res.stdout:
            return FAIL, "hook present, no git: exit {} and a warning {!r}".format(res.returncode, res.stdout[-200:])
        subprocess.run(["git", "init", "-q"], cwd=str(sc.work), check=True, capture_output=True)
        res = sc.apply("--runtime", "app")
        if res.returncode != 0 or warning not in res.stdout:
            return FAIL, "untracked hook in a git repo: exit {} and output {!r}".format(res.returncode, res.stdout[-200:])
        return PASS, "--runtime app warns (exit 0) when the hook file is missing or untracked, and not when present outside git"
    finally:
        sc.cleanup()


def check_settings_merge_idempotent(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        sc.write_settings(RUNTIME_USER_SETTINGS)
        if sc.apply("--runtime", "app").returncode != 0:
            return FAIL, "first --runtime app run failed"
        first = sc.settings.read_bytes()
        if sc.apply("--runtime", "app").returncode != 0:
            return FAIL, "second --runtime app run failed"
        if sc.settings.read_bytes() != first:
            return FAIL, "a second --runtime app run changed settings.json"
        return PASS, "a second --runtime app run left settings.json byte-identical"
    finally:
        sc.cleanup()


def check_runtime_terminal_removes_hooks(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        sc.write_settings(RUNTIME_USER_SETTINGS)
        if sc.apply("--runtime", "app").returncode != 0:
            return FAIL, "--runtime app run failed"
        if sc.apply("--runtime", "terminal").returncode != 0:
            return FAIL, "--runtime terminal run failed"
        doc = sc.settings_doc()
        left = [e for e in RUNTIME_HOOK_EVENTS if fleet_hook_commands(doc, e)]
        if left:
            return FAIL, "fleet hooks remain for: {}".format(", ".join(left))
        if doc.get("hooks") != RUNTIME_USER_SETTINGS["hooks"]:
            return FAIL, "the user's hooks are not exactly as before: {!r}".format(doc.get("hooks"))
        if sc.config().get("runtime") != "terminal":
            return FAIL, "config runtime is not terminal"
        return PASS, "--runtime terminal removed the seven fleet entries and kept the user's echo hi hook"
    finally:
        sc.cleanup()


def check_settings_terminal_noflag_safe(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        # a. a complete user settings file is left byte-identical
        full = {
            "permissions": {"allow": ["WebSearch"]},
            "env": {"CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1",
                    "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "3"},
            "hooks": {"PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi"}]}],
                      "Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}]},
        }
        sc.settings.parent.mkdir(parents=True, exist_ok=True)
        sc.write_settings(full)
        before = sc.settings.read_bytes()
        if sc.apply().returncode != 0:
            return FAIL, "apply-setup without --runtime failed (case a)"
        if sc.config().get("runtime") != "terminal":
            return FAIL, "config runtime is not terminal"
        if sc.settings.read_bytes() != before:
            return FAIL, "a no-flag terminal run changed a complete settings.json"
        # b. a minimal file gains only the two env keys
        sc.write_settings({"permissions": {"allow": ["WebSearch"]}})
        if sc.apply().returncode != 0:
            return FAIL, "apply-setup without --runtime failed (case b)"
        doc = sc.settings_doc()
        if doc.get("permissions") != {"allow": ["WebSearch"]} or "hooks" in doc:
            return FAIL, "case b: permissions changed or a hooks key appeared: {!r}".format(doc)
        if doc.get("env") != {"CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1",
                              "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "3"}:
            return FAIL, "case b: env is not exactly the two default keys: {!r}".format(doc.get("env"))
        # c. the user's own top-level key order is kept
        sc.write_settings({"model": "x", "permissions": {"allow": ["WebSearch"]}})
        if sc.apply().returncode != 0:
            return FAIL, "apply-setup without --runtime failed (case c)"
        if list(sc.settings_doc()) != ["model", "permissions", "env"]:
            return FAIL, "case c: top-level key order is {!r}".format(list(sc.settings_doc()))
        return PASS, "no-flag terminal run: complete file byte-identical; minimal file gains only env; key order kept"
    finally:
        sc.cleanup()


def check_settings_utf8_and_mode_kept(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        arabic = "Bash(echo \u0645\u0631\u062d\u0628\u0627)"
        sc.settings.parent.mkdir(parents=True, exist_ok=True)
        sc.settings.write_text(json.dumps({"permissions": {"allow": [arabic]}}, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        os.chmod(sc.settings, 0o600)
        if sc.apply("--runtime", "app").returncode != 0:
            return FAIL, "--runtime app run failed"
        text = sc.settings.read_text(encoding="utf-8")
        if arabic not in text or "\\u06" in text:
            return FAIL, "the Arabic permission string was escaped or lost in the rewrite"
        mode = sc.settings.stat().st_mode & 0o777
        if mode != 0o600:
            return FAIL, "settings.json mode is {:o} after the rewrite (expected 600)".format(mode)
        return PASS, "rewrite kept the Arabic permission as literal characters and mode 0600"
    finally:
        sc.cleanup()


def check_settings_invalid_json_refused(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        sc.settings.parent.mkdir(parents=True, exist_ok=True)
        sc.settings.write_text("{not json", encoding="utf-8")
        before_cfg = sc.cfg.read_bytes()
        res = sc.apply("--runtime", "app")
        if res.returncode == 0:
            return FAIL, "apply-setup exited 0 on an invalid settings.json"
        if "settings.json" not in res.stderr:
            return FAIL, "the error does not name settings.json: {!r}".format(res.stderr.strip()[-200:])
        if sc.settings.read_text(encoding="utf-8") != "{not json":
            return FAIL, "the invalid settings.json was modified"
        if sc.cfg.read_bytes() != before_cfg:
            return FAIL, "the config was written although settings.json was refused"
        return PASS, "invalid settings.json: non-zero exit naming the file; file and config unchanged"
    finally:
        sc.cleanup()


# Ticket 077 / 086: find every python3 command in a shell script line and
# judge whether it is isolated (python3 -I, run from /, or a script by path).
#
# A command position is the start of the line, or the point after ; & | ( {
# $( or a backtick. Any run of prefixes may follow it: the keywords if, then,
# do, else, elif, while, until and !; NAME=value assignments; the wrappers
# exec, nohup, command; env and sudo (with flag groups); timeout (with flag
# groups and a duration). Text in single quotes, text in double quotes (except
# inside a $( ... ) there) and a trailing comment are masked before the match,
# at the same offsets, so the match positions index the original line.
_PY_KEYWORD = r"(?:if|then|do|else|elif|while|until|!)"
_PY_ASSIGN = (r"[A-Za-z_][A-Za-z0-9_]*="
              r"(?:\"[^\"]*\"|'[^']*'|\$\((?:[^()]|\([^()]*\))*\)|[^\s;&|()`'\"]*)")
_PY_WRAPPER = (r"(?:exec|nohup|command"
               r"|env(?:\s+-[A-Za-z]+)*"
               r"|sudo(?:\s+-[A-Za-z]+)*"
               r"|timeout(?:\s+-[A-Za-z]+)*\s+[0-9]+(?:\.[0-9]+)?[smhd]?)")
PYTHON_CMD_RE = re.compile(
    r"(?:^|[;&|({`]|\$\()\s*"
    r"(?:(?:" + _PY_KEYWORD + "|" + _PY_ASSIGN + "|" + _PY_WRAPPER + r")\s+)*"
    r"(?P<py>python3?)(?=[\s;&|)`]|$)")

_PY_OPTION_RE = re.compile(r"\s+-([A-Za-z]+)(?=[\s;&|)`]|$)")
_PY_SCRIPT_PATH_RE = re.compile(r"\s+\"?[^\s\"-][^\s\"]*\.py\"?(\s|$)")


def mask_shell_line(line):
    """Blank the text that is not a command: same length, same offsets.

    Single-quoted text and double-quoted text become spaces (the quote marks
    stay); a $( ... ) inside double quotes stays visible, it is a real
    command; an unquoted # at the start of a word masks the rest of the line
    ($# and ${#x} are not comments).
    """
    out = list(line)
    n = len(line)
    stack = []  # "dq" inside "...", "sub" inside $( ), "paren" inside ( ) in a $( )
    i = 0
    while i < n:
        c = line[i]
        top = stack[-1] if stack else None
        if top == "dq":
            if c == "\\":
                for k in (i, i + 1):
                    if k < n:
                        out[k] = " "
                i += 2
            elif c == '"':
                stack.pop()
                i += 1
            elif c == "$" and line[i + 1:i + 2] == "(":
                stack.append("sub")
                i += 2
            else:
                out[i] = " "
                i += 1
            continue
        if c == "\\":
            i += 2
        elif c == "'":
            j = line.find("'", i + 1)
            end = n if j < 0 else j
            for k in range(i + 1, end):
                out[k] = " "
            i = end + 1
        elif c == '"':
            stack.append("dq")
            i += 1
        elif c == "$" and line[i + 1:i + 2] == "(":
            stack.append("sub")
            i += 2
        elif c == "(" and top in ("sub", "paren"):
            stack.append("paren")
            i += 1
        elif c == ")" and top in ("sub", "paren"):
            stack.pop()
            i += 1
        elif c == "#" and (i == 0 or line[i - 1].isspace() or line[i - 1] in ";&|(`"):
            for k in range(i, n):
                out[k] = " "
            break
        else:
            i += 1
    return "".join(out)


def python_option_isolates(rest):
    """True when -I is in the leading option groups of a python3 command.

    `rest` is the original text after the interpreter word. An I counts only
    before any c or m letter and before the first word that is not a
    single-dash option: -I -c, -Ic, -sI -c and -E -I count; -c -I, -cI,
    -m json.tool -I and `- -I` do not (there -I is the program's argument).
    """
    pos = 0
    while True:
        m = _PY_OPTION_RE.match(rest, pos)
        if not m:
            return False
        for letter in m.group(1):
            if letter == "I":
                return True
            if letter in "cm":
                return False
        pos = m.end()


def python_invocations(path):
    """Every python3 command in one shell script: [(line_no, line, verdict)].

    verdict is None when the command is not isolated, else the reason it is.
    """
    out = []
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    for n, line in enumerate(lines, 1):
        if line.lstrip().startswith("#"):
            continue
        masked = mask_shell_line(line)
        for m in PYTHON_CMD_RE.finditer(masked):
            start = m.start("py")
            rest = line[m.end("py"):]
            if python_option_isolates(rest):
                verdict = "isolated (-I)"
            elif "cd / &&" in line[:start]:
                verdict = "isolated (runs from /)"
            elif _PY_SCRIPT_PATH_RE.match(rest):
                verdict = "script by path (its own directory, not the working directory, is on sys.path)"
            else:
                verdict = None
            out.append((n, line, verdict))
    return out


def check_scripts_python_isolated(ctx: Ctx):
    """Ticket 077: every python3 command in .claude/scripts/*.sh is isolated."""
    scripts_dir = REPO_ROOT / ".claude" / "scripts"
    total, bad = 0, []
    for sh in sorted(scripts_dir.glob("*.sh")):
        try:
            found = python_invocations(sh)
        except (OSError, UnicodeDecodeError):
            return FAIL, "cannot read {}".format(sh.name)
        for n, _line, verdict in found:
            total += 1
            if verdict is None:
                loc = "{}:{}".format(sh.name, n)
                if loc not in bad:
                    bad.append(loc)
    if bad:
        return FAIL, ("python3 without -I, a script path or a (cd / && ...) subshell: {}"
                      .format(", ".join(bad)))
    return PASS, "{} python3 commands in .claude/scripts/*.sh are isolated".format(total)


def check_router_skill_reachable(ctx: Ctx):
    """The router skill exists and Codex can reach it through .agents/skills."""
    skill = REPO_ROOT / ".claude" / "skills" / "router" / "SKILL.md"
    if not skill.is_file():
        return FAIL, ".claude/skills/router/SKILL.md is missing"
    text = skill.read_text(encoding="utf-8", errors="ignore")
    if not re.search(r"(?m)^name:\s*router\s*$", text):
        return FAIL, "router SKILL.md has no 'name: router' frontmatter"
    if ".claude/agents/router.md" not in text:
        return FAIL, "router SKILL.md does not point to .claude/agents/router.md"
    if "workov router active" not in text:
        return FAIL, "router SKILL.md does not announce the role ('workov router active')"
    if "# Git Permission Check" not in text:
        return FAIL, "router SKILL.md does not point to router.md's Git Permission Check"
    via_link = REPO_ROOT / ".agents" / "skills" / "router" / "SKILL.md"
    if not via_link.is_file():
        return FAIL, ".agents/skills/router/SKILL.md does not resolve (Codex cannot see the skill)"
    router_md = (REPO_ROOT / ".claude" / "agents" / "router.md").read_text(encoding="utf-8", errors="ignore")
    if ".claude/skills/router/SKILL.md" not in router_md:
        return FAIL, "router.md does not point to the router skill's tool map"
    check = re.search(r"(?ms)^# Git Permission Check\n(.*?)^# ", router_md)
    if not check or "Exception: workov projects." not in check.group(1):
        return FAIL, "router.md has no '# Git Permission Check' section with the exception text"
    return PASS, "router skill present, reachable via .agents/skills, announces the role, and runs the git permission check"


def check_unknown_model_priced_high(ctx: Ctx):
    """An unknown model is priced at the most expensive configured rate."""
    import importlib.util
    path = REPO_ROOT / ".claude" / "scripts" / "telemetry.py"
    spec = importlib.util.spec_from_file_location("selftest_telemetry_price", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rates = {"cheap": {"in": 1e-7, "out": 2e-7, "cache": 1e-8},
             "dear": {"in": 1.5e-5, "out": 7.5e-5, "cache": 1.5e-6}}
    key, rate = mod._price("some-future-model", rates)
    if key != "unknown" or rate != rates["dear"]:
        return FAIL, "unknown model priced as {!r} at {!r}, want 'unknown' at the dearest rate".format(key, rate)
    # Like the shipped opus and o3 rates, different models can lead in each column.
    rates["cached"] = {"in": 1e-5, "out": 4e-5, "cache": 2.5e-6}
    key, rate = mod._price("some-future-model", rates)
    if key != "unknown" or rate != dict(rates["dear"], cache=2.5e-6):
        return FAIL, "fallback undercounts a category: {!r}".format(rate)
    key, rate = mod._price("model-cheap-1", rates)
    if key != "cheap" or rate is not rates["cheap"]:
        return FAIL, "a known model was priced as {!r}".format(key)
    return PASS, "unknown model uses the highest input, output and cache prices; known model uses its own rate"


def check_dashboard_reports_blocked_sockets(ctx: Ctx):
    """start-dashboard.sh's holder probe says 'blocked' when sockets are forbidden."""
    src = (REPO_ROOT / ".claude" / "scripts" / "start-dashboard.sh").read_text(encoding="utf-8")
    m = re.search(r"read -r -d '' SD_PY <<'PYEOF' \|\| true\n(.*?)\nPYEOF\n", src, re.S)
    if not m:
        return FAIL, "cannot find the embedded SD_PY block"
    if 'blocked)' not in src:
        return FAIL, "start-dashboard.sh has no 'blocked' holder case"
    driver = (
        "import socket, sys\n"
        "src = sys.stdin.read()\n"
        "class Boom(socket.socket):\n"
        "    def __init__(self, *a, **k):\n"
        "        raise PermissionError(1, 'Operation not permitted')\n"
        "socket.socket = Boom\n"
        "sys.argv = ['sd', 'holder', '3080', '/nonexistent', '/nonexistent/pid']\n"
        "exec(compile(src, 'sd_py', 'exec'), {'__name__': '__main__'})\n"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", driver], input=m.group(1),
                          capture_output=True, text=True, timeout=20)
    first = (proc.stdout.splitlines() or [""])[0]
    if proc.returncode != 0 or first != "blocked":
        return FAIL, "holder with forbidden sockets printed {!r} (exit {}), want 'blocked'".format(
            proc.stdout.strip()[:120], proc.returncode)
    return PASS, "holder probe prints 'blocked' when socket() raises EPERM, and the shell handles that case"


def check_codex_harness_files(ctx: Ctx):
    """Codex delegation must be safe regardless of local sandbox settings."""
    delegate = (REPO_ROOT / ".claude" / "scripts" / "delegate-task.sh").read_text(encoding="utf-8")
    code = "\n".join(l for l in delegate.splitlines() if not l.lstrip().startswith("#"))
    if "--full-auto" in code:
        return FAIL, "delegate-task.sh still passes --full-auto (removed in codex-cli 0.179)"
    review = [l for l in code.splitlines() if "--sandbox read-only" in l]
    if not review or any("||" in l or "2>/dev/null" in l for l in review):
        return FAIL, "codex review must run read-only with no unsandboxed fallback and visible errors"
    return PASS, "Codex delegate review stays read-only"


def check_delegate_skips_inside_codex(ctx: Ctx):
    """delegate-task.sh codex skips (exit 75) inside Codex and never starts a nested codex."""
    import tempfile
    script = REPO_ROOT / ".claude" / "scripts" / "delegate-task.sh"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        marker = tmp / "called"
        fake = tmp / "codex"
        fake.write_text("#!/bin/sh\ntouch '{}'\nexit 0\n".format(marker))
        fake.chmod(0o755)
        env = dict(os.environ, PATH="{}:{}".format(tmp, os.environ.get("PATH", "")),
                   CODEX_THREAD_ID="selftest")
        for action in ("review", "exec"):
            proc = subprocess.run(["bash", str(script), "codex", action, "x"], cwd=str(tmp),
                                  env=env, capture_output=True, text=True, timeout=20)
            if proc.returncode != 75 or "already running inside Codex" not in proc.stderr:
                return FAIL, "{}: exit {} stderr {!r}, want exit 75 and the skip message".format(
                    action, proc.returncode, proc.stderr.strip()[:160])
            if marker.exists():
                return FAIL, "{}: the nested codex was started".format(action)
        env.pop("CODEX_THREAD_ID")
        proc = subprocess.run(["bash", str(script), "codex", "review", "x"], cwd=str(tmp),
                              env=env, capture_output=True, text=True, timeout=20)
        if proc.returncode != 0 or not marker.exists():
            return FAIL, "outside Codex the delegate did not run (exit {})".format(proc.returncode)
    return PASS, "inside Codex: review and exec exit 75 with the skip message and no nested codex; outside: codex runs"


def _fixture_copy(ctx: Ctx, tmp: Path) -> Path:
    """A private copy of the fixture's scripts, specs and agent-free tree."""
    dst = tmp / "repo"
    shutil.copytree(str(ctx.fixture / ".claude"), str(dst / ".claude"))
    shutil.copytree(str(ctx.fixture / "specs"), str(dst / "specs"))
    return dst


def _git(repo: Path, *args):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          cwd=str(repo), capture_output=True, text=True, timeout=30)


def check_router_install(ctx: Ctx):
    """Keep the host license separate and make Codex project permissions opt-in."""
    if (REPO_ROOT / ".claude/worker-fleet.version").exists():
        return SKIP, "installation tests require the Workov source checkout"
    template = REPO_ROOT / ".codex/config.toml"
    for needle in ("network_access = true", 'writable_roots = ["../.git"]'):
        if needle not in template.read_text():
            return FAIL, "Workov's Codex configuration lacks {}".format(needle)
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp)
        _git(target, "init", "-q")
        script = REPO_ROOT / ".claude" / "scripts" / "install.sh"
        cfg = target / ".codex" / "config.toml"

        def install(*flags):
            subprocess.run(["bash", str(script), *flags, str(target)], cwd=target,
                           capture_output=True, timeout=60, check=True)

        install()
        notice = Path(".claude/worker-fleet.LICENSE")
        mit = (REPO_ROOT / "LICENSE").read_bytes()
        if not (target / notice).is_file() or (target / notice).read_bytes() != mit:
            return FAIL, "installed Workov license does not match the source"
        host_license = target / "LICENSE"
        if host_license.exists():
            return FAIL, "installer created a license for the host project"
        host_license.write_text("Host project terms\n")
        if cfg.exists():
            return FAIL, "default install activated project-wide Codex permissions"
        if not (target / ".agents/skills/router/SKILL.md").is_file():
            return FAIL, "installed router skill is not discoverable"
        fleet = target / ".agents/skills/fleet/SKILL.md"
        if not fleet.is_file() or "$fleet" not in fleet.read_text() or "Codex" not in fleet.read_text():
            return FAIL, "installed skill lacks the Codex $fleet entry point"
        install("--codex")
        if cfg.read_bytes() != template.read_bytes():
            return FAIL, "--codex did not install the project settings"
        custom = 'sandbox_mode = "read-only"\n'
        cfg.write_text(custom)
        install("--codex")
        if cfg.read_text() != custom:
            return FAIL, "installer replaced existing Codex policy"
        if host_license.read_text() != "Host project terms\n" or (target / notice).read_bytes() != mit:
            return FAIL, "reinstall changed the host or Workov license"

        # An installed copy can itself be the source for another project.
        _git(target, "add", "-A").check_returncode()
        with tempfile.TemporaryDirectory() as downstream:
            _git(downstream, "init", "-q").check_returncode()
            subprocess.run(["bash", str(target / ".claude/scripts/install.sh"), downstream],
                           capture_output=True, timeout=60, check=True)
            if (Path(downstream) / notice).read_bytes() != mit or (Path(downstream) / "LICENSE").exists():
                return FAIL, "downstream install propagated the host license"
    return PASS, "Workov license kept separate, Codex settings opt-in and existing policy preserved"


def check_run_dry_run(ctx: Ctx):
    """Dry runs start no services, and even locally hidden untracked tickets block launch."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo = _fixture_copy(ctx, tmp)
        board = repo / "specs" / "tickets" / "BOARD.md"
        board.write_text(board.read_text(encoding="utf-8")
                         + "| 123 | Selftest ready ticket | ready | solo | P1 | alongside |\n", encoding="utf-8")
        (repo / ".gitignore").write_text("job/\n__pycache__/\n", encoding="utf-8")
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "add", "-A")
        if _git(repo, "commit", "-q", "-m", "fixture").returncode != 0:
            return FAIL, "could not commit the fixture copy"
        bindir = tmp / "bin"
        bindir.mkdir()
        (bindir / "codex").write_text("#!/bin/sh\nexit 0\n")
        (bindir / "codex").chmod(0o755)
        env = dict(os.environ, PATH="{}:{}".format(bindir, os.environ.get("PATH", "")),
                   HOME=str(tmp / "home"), CODEX_HOME=str(tmp / "home" / ".codex"))
        env.pop("CODEX_THREAD_ID", None)
        script = repo / ".claude" / "scripts" / "workov-run.sh"
        proc = subprocess.run(["bash", str(script), "codex", "--dry-run"], cwd=str(repo),
                              env=env, capture_output=True, text=True, timeout=90)
        out = proc.stdout + proc.stderr
        if proc.returncode != 0:
            return FAIL, "dry run exit {}: {}".format(proc.returncode, out.strip()[-200:])
        line = next((l for l in out.splitlines() if "would run:" in l), "")
        if ("router" not in line or "no-commit" in line or "authorize" in line
                or "would start the dashboard" in out):
            return FAIL, "dry run ignores dashboard or Git permissions: {!r}".format(out[:300])
        _git(repo, "config", "status.showUntrackedFiles", "no")
        (repo / "specs" / "tickets" / "124-untracked").mkdir()
        (repo / "specs" / "tickets" / "124-untracked" / "rd.md").write_text("x\n")
        proc = subprocess.run(["bash", str(script), "codex", "--dry-run"], cwd=str(repo),
                              env=env, capture_output=True, text=True, timeout=90)
        if proc.returncode != 1 or "not committed" not in proc.stderr:
            return FAIL, "an untracked ticket was not refused (exit {})".format(proc.returncode)
    return PASS, "dry run respects project settings and untracked tickets still block launch"


def check_router_launch(ctx: Ctx):
    """Exercise real launcher argument vectors with local CLI and dashboard stand-ins."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo = _fixture_copy(ctx, tmp)
        scripts = repo / ".claude" / "scripts"
        marker = repo / "started"
        (scripts / "start-dashboard.sh").write_text("touch started\n")
        # Neither the host CLIs nor a developer's real telemetry may be used.
        (scripts / "telemetry.py").write_text("print('{}')\n")
        for cli in ("claude", "codex", "opencode"):
            stub = tmp / cli
            stub.write_text(
                '#!/bin/sh\n'
                'if [ "$1" = exec ] && [ "$2" = --help ]; then echo "$FLAGS"; exit 0; fi\n'
                'printf "%s\\n" "$@" > args\n')
            stub.chmod(0o755)
        config = repo / "specs" / "worker-fleet.config.json"
        board = repo / "specs" / "tickets" / "BOARD.md"
        board.write_text("  | 123 | New ticket | Ready | solo | P1 | alongside |\n")
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "add", "-A")
        if _git(repo, "commit", "-q", "-m", "fixture").returncode:
            return FAIL, "could not commit launcher fixture"
        env = dict(os.environ, PATH=str(tmp) + os.pathsep + os.environ["PATH"],
                   HOME=str(tmp), CODEX_HOME=str(tmp), FLAGS="")
        env.pop("CODEX_THREAD_ID", None)
        args = repo / "args"

        def launch(*options):
            if args.exists():
                args.unlink()
            return subprocess.run(["bash", str(scripts / "workov-run.sh"), *options],
                                  cwd=repo, env=env, stdin=subprocess.DEVNULL,
                                  text=True, capture_output=True, timeout=20)

        def argv():
            return args.read_text().splitlines() if args.exists() else []

        task = "Build all ready tickets on the board."
        for cli, expected in [
            ("claude", ["--agent", "router", "--name", "router", "--permission-mode", "auto", task]),
            ("opencode", ["--agent", "router", "--prompt", task]),
        ]:
            run = launch(cli)
            if run.returncode or marker.exists() or argv() != expected:
                return FAIL, "{} launch: dashboard={}, args={!r}".format(cli, marker.exists(), argv())
        if launch("claude", "--allow-commits").returncode != 2 or args.exists():
            return FAIL, "Claude accepted the Codex-only Git flag"
        cfg = json.loads(config.read_text())
        cfg["dashboard"].update(autoStartWithRouter=True, enabled=False)
        config.write_text(json.dumps(cfg))
        if launch("claude").returncode or marker.exists() or not args.exists():
            return FAIL, "disabled dashboard prevented or interfered with Claude launch"
        cfg["dashboard"]["enabled"] = True
        config.write_text(json.dumps(cfg))
        trust = tmp / "config.toml"
        for contents in ("", "[invalid", '[projects."{}"]\ntrust_level="untrusted"'.format(repo)):
            trust.write_text(contents)
            if launch("codex").returncode != 1 or args.exists() or marker.exists():
                return FAIL, "untrusted headless launch started the dashboard or Codex"
        if sys.version_info >= (3, 11):
            trust.write_text('[projects."{}"]\ntrust_level="trusted"'.format(repo))
            for flags in ("", "--subagents --trust"):
                env["FLAGS"] = flags
                run = launch("codex")
                got = argv()
                prefix = ["exec", "--subagents"] if flags else ["exec"]
                if (run.returncode or not marker.exists() or got[:-1] != prefix
                        or not got[-1].startswith("$router ")
                        or "no-commit" in got[-1] or "authorize" in got[-1]):
                    return FAIL, "Codex launch with flags {!r}: {!r} {}".format(flags, got, run.stderr[:160])
                marker.unlink()
            run = launch("codex", "--allow-commits")
            if run.returncode or not argv() or "I authorize Workov agents" not in argv()[-1]:
                return FAIL, "explicit Codex Git authorization was not relayed"
    return PASS, "launchers respect readiness, dashboard opt-out, trust, supported flags and Git permissions"


def check_router_team_state(ctx: Ctx):
    """Check the router handoff against the real dashboard's ledger and heartbeat readers."""
    job = ctx.fixture / "job"
    ledger = job / "router-state.json"
    owners = [job / ("status-{}-024.json".format(role)) for role in ("backend", "frontend")]
    try:
        ledger.write_text(json.dumps({"pendingDecisions": ["022-lock"]}))
        for path in owners:
            path.write_text(json.dumps({"ticket": "024-team", "branch": "feat/024-team",
                                        "phase": "implementing", "turnsUsed": 3}))
        status, body = http_request(ctx.port, "GET", "/api/state")
        if status != 200:
            return FAIL, "GET /api/state returned {}".format(status)
        state = json.loads(body)
        if state["pipeline"].get("022", {}).get("phase") != "awaiting-user":
            return FAIL, "dashboard missed the pending decision for 022"
        found = {w["file"] for w in state["workers"] if w.get("ticket") == "024-team"}
        if found != {"job/" + path.name for path in owners}:
            return FAIL, "expected both team heartbeats, got {!r}".format(found)
    finally:
        for path in owners + [ledger]:
            if path.exists():
                path.unlink()
    return PASS, "dashboard shows both named team heartbeats and the blocked ticket awaiting a decision"


def check_dashboard_refuses_inside_codex(ctx: Ctx):
    """start-dashboard.sh inside Codex exits 75 instead of starting a doomed server."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        repo = _fixture_copy(ctx, Path(tmp))
        port = pick_ephemeral_port()
        env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, CODEX_THREAD_ID="selftest")
        proc = subprocess.run(["bash", str(repo / ".claude" / "scripts" / "start-dashboard.sh"),
                               "--port", str(port), "--tunnel", "local"], cwd=str(repo),
                              env=env, capture_output=True, text=True, timeout=60)
        if proc.returncode != 75 or "inside Codex" not in proc.stderr:
            return FAIL, "exit {} stderr {!r}, want exit 75 and the Codex message".format(
                proc.returncode, proc.stderr.strip()[-160:])
        if port_listening(port):
            return FAIL, "something listens on :{} after the refusal".format(port)
    return PASS, "inside Codex: exit 75 with the message, nothing listening on :{}".format(port)


def check_apply_setup_rate_flag(ctx: Ctx):
    """apply-setup.py --rate writes one telemetry rate; a bad value exits 2 and writes nothing."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        repo = _fixture_copy(ctx, Path(tmp))
        script = repo / ".claude" / "scripts" / "apply-setup.py"
        cfg = repo / "specs" / "worker-fleet.config.json"
        ok = subprocess.run([sys.executable, str(script), "--config", str(cfg), "--rate", "foo-model=2/8"],
                            cwd=str(repo), capture_output=True, text=True, timeout=60)
        if ok.returncode != 0:
            return FAIL, "--rate foo-model=2/8 exited {}".format(ok.returncode)
        rate = json.loads(cfg.read_text(encoding="utf-8"))["telemetry"]["rates"].get("foo-model")
        if rate != {"in": 2.0, "out": 8.0, "cache": 0.2}:
            return FAIL, "foo-model rate is {!r}".format(rate)
        before = cfg.read_bytes()
        bad = subprocess.run([sys.executable, str(script), "--config", str(cfg), "--rate", "bad=x/1"],
                             cwd=str(repo), capture_output=True, text=True, timeout=60)
        if bad.returncode != 2 or cfg.read_bytes() != before:
            return FAIL, "--rate bad=x/1 exited {} (want 2) or changed the config".format(bad.returncode)
    return PASS, "--rate foo-model=2/8 -> in 2, out 8, cache 0.2; --rate bad=x/1 -> exit 2, config unchanged"


# --- runner ------------------------------------------------------------------
# FR-1 inventory. Execution order matters: auth_lockout runs LAST among the
# server checks (it locks the client IP for 10 minutes), and apply-setup /
# secret-scan need no server at all.

# --- app mode: merge gate, hook data, ticket marker (task 3) -----------------


def _post_action(ctx: Ctx, payload, token="default"):
    return http_request(ctx.port, "POST", "/api/action",
                        token=ctx.token if token == "default" else token, payload=payload)


def _get_state(ctx: Ctx):
    status, body = http_request(ctx.port, "GET", "/api/state")
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


class FixtureRestore:
    """Snapshot files and directories of the fixture; put them back on exit."""

    def __init__(self, *paths):
        self.paths = [Path(p) for p in paths]
        self.saved = {p: (p.read_bytes() if p.is_file() else None) for p in self.paths}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for p, data in self.saved.items():
            if data is None:
                if p.is_file():
                    p.unlink()
            else:
                p.write_bytes(data)
        return False


def _merge_gate_guard(ctx: Ctx):
    tdir = ctx.fixture / "specs" / "tickets"
    return FixtureRestore(tdir / "BOARD.md", tdir / "999-fixture" / "rd.md",
                          tdir / "999-fixture" / "results.json",
                          ctx.fixture / "job" / "control" / "999.json")


def _set_awaiting_merge(ctx: Ctx, tid="999"):
    """Put a ticket at the merge gate the way the router does: in the board row
    (the dashboard refuses awaiting-merge as a manual status)."""
    board = ctx.fixture / "specs" / "tickets" / "BOARD.md"
    text, n = re.subn(r"(?m)^(\|\s*{}\s*\|[^|]*\|)[^|]*\|".format(re.escape(tid)),
                      lambda m: m.group(1) + " awaiting-merge |", board.read_text(encoding="utf-8"))
    if n != 1:
        raise RuntimeError("board row for {} not found".format(tid))
    board.write_text(text, encoding="utf-8")


def _status_of(ctx: Ctx, tid):
    st, state = _get_state(ctx)
    got = {t.get("id"): t.get("status") for t in (state or {}).get("tickets", [])}
    return got.get(tid) if st == 200 else "state {}".format(st)


def check_awaiting_merge_status_valid(ctx: Ctx):
    board = ctx.fixture / "specs" / "tickets" / "BOARD.md"
    with _merge_gate_guard(ctx):
        before = board.read_bytes()
        s, b = _post_action(ctx, {"action": "set_ticket_status", "ticket": "999", "status": "awaiting-merge"})
        if s != 400 or b"router" not in b:
            return FAIL, "set_ticket_status awaiting-merge returned {}: {!r} (expected 400)".format(s, b[:200])
        if board.read_bytes() != before:
            return FAIL, "the refused set_ticket_status changed the board"
        _set_awaiting_merge(ctx)
        if _status_of(ctx, "999") != "awaiting-merge":
            return FAIL, "/api/state shows 999 as {!r} for a board row in awaiting-merge".format(_status_of(ctx, "999"))
        s, b = _post_action(ctx, {"action": "set_ticket_status", "ticket": "999", "status": "ready"})
        if s != 200 or _status_of(ctx, "999") != "ready":
            return FAIL, "leaving awaiting-merge by hand returned {}: {!r}".format(s, b[:200])
    return PASS, ("awaiting-merge refused as a manual status (400, board untouched); a board row in "
                  "awaiting-merge is returned by /api/state and can be set to ready by hand")


def check_approve_merge_requires_awaiting(ctx: Ctx):
    intent = ctx.fixture / "job" / "control" / "999.json"
    with _merge_gate_guard(ctx):
        for status in ("in-progress", "done", "ready"):
            s, b = _post_action(ctx, {"action": "set_ticket_status", "ticket": "999", "status": status})
            if s != 200:
                return FAIL, "could not set 999 to {} ({})".format(status, s)
            s, b = _post_action(ctx, {"action": "approve_merge", "ticket": "999"})
            if s != 400:
                return FAIL, "approve_merge on a {} ticket returned {} (expected 400)".format(status, s)
            if status.encode() not in b or b"awaiting-merge" not in b:
                return FAIL, "the 400 for {} does not name the status: {!r}".format(status, b[:200])
            if intent.exists():
                return FAIL, "approve_merge on a {} ticket wrote an intent file".format(status)
    return PASS, "approve_merge on in-progress, done and ready -> 400 naming the status, no intent file"


def check_fleet_custom_hooks(ctx: Ctx):
    sc = RuntimeScratch(ctx)
    try:
        custom = ["python3 /project/tools/pre-fleet-hook.py", "python3 other/fleet-hook.py"]
        sc.write_settings({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": cmd} for cmd in custom]}]}})
        for flags in [(), ("--runtime", "app"), ("--runtime", "terminal")]:
            sc.apply(*flags).check_returncode()
            actual = fleet_hook_commands(sc.settings_doc(), "Stop")
            if actual[:2] != custom or len(actual) != len(custom) + ("app" in flags):
                return FAIL, "setup {} changed custom hooks: {!r}".format(flags, actual)
        return PASS, "only exact Workov hook commands are managed"
    finally:
        sc.cleanup()


def check_fleet_activity(ctx: Ctx):
    """Compare the live API, watchdog report and non-destructive reaper."""
    with _fixture_repo(ctx) as (git, extra):
        wt = ctx.fixture / ".claude/worktrees/050-running"
        git(ctx.fixture, "worktree", "add", "-q", "-b", "feat/050-running", str(wt))
        try:
            job = wt / "job"
            job.mkdir()
            hb = job / "status.json"
            hb.write_text(json.dumps({"ticket": "050-task", "phase": "testing"}))
            before = time.time() - 1200
            os.utime(hb, (before, before))

            def watchdog(arg):
                return json.loads(subprocess.check_output(
                    ["bash", ".claude/scripts/watchdog-check.sh", arg], cwd=ctx.fixture, timeout=30))

            for age, tool, want in [(5, None, False), (1200, "Bash", False), (4200, "Bash", True)]:
                (job / "hook-status.json").write_text(json.dumps(_hook_doc("active", age, tool)))
                w = next(w for w in _get_state(ctx)[1]["workers"] if w["ticket"] == "050-task")
                stalled = any(s["ticket"] == "050-task" for s in watchdog("--json")["stalls"])
                if stalled != want or w["isStalled"] != want:
                    return FAIL, "hook age {}, tool {}: watchdog {}, dashboard {}".format(
                        age, tool, stalled, w["isStalled"])
                if not want:
                    rows = watchdog("--reap")["reap"]
                    if not any(r["worktree"] == str(wt) and r["action"] == "keep" for r in rows):
                        return FAIL, "reaper did not protect active worker"
            # Desktop apps may choose a repository sibling for a session checkout.
            sibling = extra / "desktop-worker"
            git(ctx.fixture, "worktree", "move", str(wt), str(sibling))
            wt = sibling
            job = wt / "job"
            (job / "ticket.json").write_text(json.dumps(dict(ticket="050", main=str(ctx.fixture))))
            for age, want in [(1200, False), (4200, True)]:
                (job / "hook-status.json").write_text(json.dumps(_hook_doc("active", age, "Bash")))
                stalled = any(s["ticket"] == "050-task" for s in watchdog("--json")["stalls"])
                if stalled != want:
                    return FAIL, "watchdog missed hook activity for a registered desktop checkout"
            return PASS, "hook activity and running tools protect live workers across all three readers"
        finally:
            git(ctx.fixture, "worktree", "remove", "--force", str(wt))


@contextlib.contextmanager
def _verified_attempt(ctx, retry=False):
    """The owner sees the exact commit the router verified, even after a retry."""
    ledger = ctx.fixture / "job/router-state.json"
    cfg = ctx.fixture / "specs/worker-fleet.config.json"
    with _merge_gate_guard(ctx), FixtureRestore(ledger, cfg, ctx.fixture / "src-999.txt"), _fixture_repo(ctx) as (git, extra):
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), landing="approve")))
        # The integration helper runs Git in a subprocess, even on CI without a global identity.
        git(ctx.fixture, "config", "user.name", "Workov tests")
        git(ctx.fixture, "config", "user.email", "test@example.invalid")
        _set_awaiting_merge(ctx)
        for attempt in ([1, 2] if retry else [1]):
            failed = retry and attempt == 1
            branch = "feat/999-{}".format(attempt)
            doc = dict(ticket="999-fixture", branch=branch,
                       automated=dict(build="PASS", lint="PASS", test="PASS", typecheck="SKIP"),
                       reviewer="CHANGES_REQUIRED" if failed else "APPROVED",
                       checks=[{"id": "E-1", "status": "FAIL" if failed else "PASS"}])
            wt = _branch_with_results(git, ctx, extra, "999", "999-fixture", branch, doc, str(attempt))
            (wt / "job").mkdir()
            (wt / "job/status.json").write_text(json.dumps(dict(
                ticket="999-fixture", attempt=attempt, branch=branch, phase="failed" if failed else "done")))
        target = dict(branch=branch, attempt=attempt, commit=git(wt, "rev-parse", "HEAD").strip())
        entry = dict(ticket="999-fixture", worktree=str(wt), lastPhase="approved-awaiting-merge",
                     branch=branch, attempt=attempt, verifiedCommit=target["commit"])
        ledger.write_text(json.dumps({"dispatched": [entry]}))
        yield git, wt, dict(action="approve_merge", ticket="999", target=target)


def _integration_cmd(tid, program, *args):
    return [sys.executable, "-I", ".claude/scripts/landing.py", "integrate", tid,
            "--", sys.executable, "-I", "-c", program, *args]


def check_fleet_integration(ctx):
    """The merger must be able to fail without rewriting another pending ticket."""
    with _verified_attempt(ctx) as (git, wt, request):
        board = ctx.fixture / "specs/tickets/BOARD.md"
        board.write_text(board.read_text().replace("| ready |", "| awaiting-merge |"))
        pending = board.read_bytes()
        ledger = ctx.fixture / "job/router-state.json"
        state = json.loads(ledger.read_text())
        state["dispatched"][0].update(lastPhase="merging", approvedTarget=request["target"])
        ledger.write_text(json.dumps(state))
        base = git(ctx.fixture, "rev-parse", "HEAD")

        def integrate(program):
            return subprocess.run(_integration_cmd("999", program), cwd=ctx.fixture,
                                  capture_output=True, text=True, timeout=30)
        result = integrate("from pathlib import Path; assert Path('src-999.txt').exists(); raise SystemExit('lint failed')")
        if not result.returncode or "lint failed" not in result.stderr:
            return FAIL, "failed integrated build did not surface the lint error: " + result.stderr[:180]
        if git(ctx.fixture, "rev-parse", "HEAD") != base or board.read_bytes() != pending:
            return FAIL, "failed integration changed main or pending approvals"
        # Simulate another router cycle cancelling the claim while the build runs.
        intent = ctx.fixture / "job/control/999.json"
        intent.parent.mkdir(exist_ok=True)
        intent.write_text(json.dumps(request))
        unclaimed = json.loads(ledger.read_text())
        unclaimed["dispatched"][0].update(lastPhase="approved-awaiting-merge")
        result = integrate("from pathlib import Path; Path({!r}).write_text({!r})".format(
            str(ledger), json.dumps(unclaimed)))
        if not result.returncode or git(ctx.fixture, "rev-parse", "HEAD") != base:
            return FAIL, "integrated without a current router claim"
        ledger.write_text(json.dumps(state))
        intent.unlink()
        result = integrate("from pathlib import Path; assert Path('src-999.txt').exists()")
        if result.returncode or git(ctx.fixture, "rev-parse", "HEAD^2").strip() != request["target"]["commit"]:
            return FAIL, "merger did not land the verified revision: " + result.stderr[:180]
        if board.read_bytes() != pending or git(ctx.fixture, "worktree", "list").count("\n") != 2:
            return FAIL, "merger rewrote the board or left a scratch worktree"
    return PASS, "isolated integrated build preserves concurrent approvals on failure and success"


def check_fleet_concurrent(ctx):
    """Two independent builds start on the same base. Only one may update the checkout."""
    root = ctx.fixture
    tickets = root / "specs/tickets"
    with tempfile.TemporaryDirectory(prefix="020-", dir=tickets) as folder, FixtureRestore(root / "src-020.txt"):
        (Path(folder) / "rd.md").write_text("**Status:** ready\n")
        with _verified_attempt(ctx) as (git, wt, request):
            extra = wt.parent
            branch = "feat/020-test"
            other = _branch_with_results(git, ctx, extra, "020", Path(folder).name, branch, {}, "other")
            targets = {"999": request["target"], "020": dict(
                branch=branch, attempt=1, commit=git(other, "rev-parse", "HEAD").strip())}
            entries = [dict(ticket=tid, branch=t["branch"], attempt=1, verifiedCommit=t["commit"],
                            lastPhase="merging", approvedTarget=t) for tid, t in targets.items()]
            (root / "job/router-state.json").write_text(json.dumps({"dispatched": entries}))
            _set_awaiting_merge(ctx, "020")
            board = tickets / "BOARD.md"
            pending = board.read_bytes()
            base = git(root, "rev-parse", "HEAD").strip()
            # Neither build can finish until both are in separate candidate worktrees.
            barrier = """
import sys, time
from pathlib import Path
sync = Path(sys.argv[1])
(sync / (sys.argv[2] + '.ready')).touch()
for _ in range(1000):
    if len(list(sync.glob('*.ready'))) == 2:
        break
    time.sleep(.01)
else:
    raise SystemExit('builds did not overlap')
"""
            # Widen the gap between the last base check and the real fast-forward.
            wrapper = extra / "git"
            wrapper.write_text('#!/bin/sh\nif [ "$1 $2" = "merge --ff-only" ]; then sleep 1; fi\n'
                               'exec "$REAL_GIT" "$@"\n')
            wrapper.chmod(0o755)
            env = dict(os.environ, REAL_GIT=shutil.which("git"), PATH=str(extra) + os.pathsep + os.environ["PATH"])
            processes = {}
            try:
                for tid in targets:
                    processes[tid] = subprocess.Popen(_integration_cmd(tid, barrier, str(extra), tid),
                                                      cwd=root, env=env, stdout=subprocess.PIPE,
                                                      stderr=subprocess.PIPE, text=True)
                results = {tid: p.communicate(timeout=30) for tid, p in processes.items()}
            finally:
                for p in processes.values():
                    if p.poll() is None:
                        p.kill()
                        p.wait()
            winners = [tid for tid, p in processes.items() if p.returncode == 0]
            if len(winners) != 1:
                return FAIL, "expected one successful integration: {!r}".format(results)
            winner, = winners
            loser, = targets.keys() - {winner}
            if "main changed" not in results[loser][1]:
                return FAIL, "stale candidate reached Git: " + results[loser][1][:180]
            if git(root, "rev-parse", "HEAD^1", "HEAD^2").splitlines() != [base, targets[winner]["commit"]]:
                return FAIL, "unexpected promoted candidate"
            if (git(root, "diff", "--cached", "--name-only") or board.read_bytes() != pending
                    or git(root, "diff", "--name-only", "--", "src-*.txt")
                    or (root / ("src-" + loser + ".txt")).exists()
                    or git(root, "worktree", "list").count("\n") != 3):
                return FAIL, "concurrent integration changed the index, checkout or worktrees"
            retry = subprocess.run(_integration_cmd(loser, "from pathlib import Path; "
                                                    "assert all(Path(f'src-{t}.txt').exists() for t in ('999', '020'))"),
                                   cwd=root, capture_output=True, timeout=30)
            if (retry.returncode or git(root, "rev-parse", "HEAD^2").strip() != targets[loser]["commit"]
                    or git(root, "diff", "--cached", "--name-only") or board.read_bytes() != pending):
                return FAIL, "could not rebuild the pending ticket on the new base"
    return PASS, "parallel builds serialize promotion and the losing ticket can rebuild on the new base"


def check_fleet_recovery_guard(ctx):
    """Containment alone does not prove that the approved merge ran."""
    with _verified_attempt(ctx) as (git, wt, request):
        ledger = ctx.fixture / "job/router-state.json"
        state = json.loads(ledger.read_text())
        state["dispatched"][0].update(lastPhase="merging", approvedTarget=request["target"])
        ledger.write_text(json.dumps(state))
        target = request["target"]["commit"]
        git(ctx.fixture, "merge", "--ff-only", target)
        replay = subprocess.run(_integration_cmd("999", "pass"), cwd=ctx.fixture,
                                capture_output=True, text=True, timeout=30)
        if (not replay.returncode or "without an exact approved merge" not in replay.stderr
                or git(ctx.fixture, "rev-parse", "HEAD").strip() != target):
            return FAIL, "a fast-forward was accepted as a completed two-parent merge"
    return PASS, "recovery rejects an ancestor without a matching merge"


def check_fleet_resume(ctx):
    """The launcher must not let an approval hide unrelated uncommitted tickets."""
    board = ctx.fixture / "specs/tickets/BOARD.md"
    with FixtureRestore(board):
        board.write_text(board.read_text().replace("| ready |", "| done |"))
        return _check_approval_only(ctx)


def _check_approval_only(ctx):
    with _verified_attempt(ctx) as (git, wt, request), tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (ctx.fixture / "job/control").mkdir(exist_ok=True)
        intent = ctx.fixture / "job/control/999.json"
        intent.write_text(json.dumps(request))
        for cli in ("claude", "codex"):
            stub = tmp / cli
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        env = dict(os.environ, HOME=str(tmp), CODEX_HOME=str(tmp), PATH=str(tmp) + os.pathsep + os.environ["PATH"])
        def launch(cli):
            return subprocess.run(["bash", ".claude/scripts/workov-run.sh", cli, "--dry-run"], cwd=ctx.fixture,
                                  env=env, text=True, capture_output=True, timeout=30)
        ledger = ctx.fixture / "job/router-state.json"
        state = json.loads(ledger.read_text())
        entry = state["dispatched"][0]
        rd = ctx.fixture / "specs/tickets/999-fixture/rd.md"
        for stage in ("queued", "queued-committed", "claimed", "merged", "committed"):
            if stage == "queued-committed":
                git(ctx.fixture, "add", "specs/tickets/BOARD.md")
                if launch("claude").returncode != 1:
                    return FAIL, "approval hid a staged ticket change"
                git(ctx.fixture, "commit", "-qm", "approval pending")
            elif stage == "claimed":
                # The earlier dashboard audit check can leave this ticket in progress.
                rd.write_text(re.sub(r"(?m)^\*\*Status:\*\* [a-z-]+$", "**Status:** awaiting-merge", rd.read_text()))
                if not git(ctx.fixture, "diff", "--name-only", "--", str(rd)):
                    return FAIL, "missing unstaged ticket edit in restart fixture"
                intent.unlink()
                entry.update(lastPhase="merging", approvedTarget=dict(request["target"], attempt=2))
                ledger.write_text(json.dumps(state))
                if launch("codex").returncode != 1:
                    return FAIL, "stale claim bypassed the dirty ticket guard"
                entry.update(approvedTarget=request["target"])
                ledger.write_text(json.dumps(state))
            elif stage == "merged":
                subprocess.run(_integration_cmd("999", "pass"), cwd=ctx.fixture,
                               check=True, capture_output=True, timeout=30)
                merged = git(ctx.fixture, "rev-parse", "HEAD").strip()
            elif stage == "committed":
                git(ctx.fixture, "add", "specs/tickets")
                git(ctx.fixture, "commit", "-qm", "record pending statuses")
            for cli in ("claude", "codex"):
                res = launch(cli)
                if res.returncode or "would run:" not in res.stdout or "approvals" not in res.stdout:
                    return FAIL, "{} missed approval at stage {}".format(cli, stage)
                if cli == "codex" and "fleet" not in res.stdout:
                    return FAIL, "Codex did not select the fleet skill"
            if stage in ("merged", "committed"):
                before = git(ctx.fixture, "rev-parse", "HEAD")
                replay = subprocess.run(_integration_cmd("999", "raise SystemExit('unexpected rebuild')"),
                                        cwd=ctx.fixture, text=True, capture_output=True, timeout=30)
                if replay.returncode or replay.stdout.strip() != merged or git(ctx.fixture, "rev-parse", "HEAD") != before:
                    return FAIL, "recovery did not recognize the original merge: " + replay.stderr[:180]
        rd.write_text(rd.read_text() + "\nUncommitted changes to the specification\n")
        if launch("codex").returncode != 1:
            return FAIL, "approval hid a changed specification"
    return PASS, "Claude and Codex resume queued and claimed approvals without repeating a merge"


def check_fleet_approval_target(ctx):
    with _verified_attempt(ctx, retry=True) as (git, wt, request):
        summary = _merge_of(ctx, "999")
        if summary.get("reviewer") != "APPROVED" or summary.get("checksPassed") != 1:
            return FAIL, "superseded attempt supplied the approval summary: {!r}".format(summary)
        target = request["target"]
        if summary.get("target") != target:
            return FAIL, "summary does not identify the verified commit"
        for stale in (None, dict(target, attempt=1), dict(target, branch="feat/999-1")):
            if _post_action(ctx, dict(request, target=stale))[0] != 409:
                return FAIL, "missing or stale approval accepted"
        if _post_action(ctx, request)[0] != 200:
            return FAIL, "valid approval refused"
        intent = json.loads((ctx.fixture / "job/control/999.json").read_text())
        if intent.get("target") != target:
            return FAIL, "intent does not pin the target"
        def check():
            return subprocess.run([sys.executable, "-I", ".claude/scripts/landing.py", "check", "999"],
                                  cwd=ctx.fixture, capture_output=True, timeout=10)
        if check().returncode:
            return FAIL, "router could not validate the queued approval"
        def displayed_approval():
            status, state = _get_state(ctx)
            assert status == 200
            row = next(t for t in state["tickets"] if t["id"] == "999")
            return (row.get("mergeState"), row.get("pendingIntent"), state["pendingIntents"].get("999"))
        if displayed_approval() != ("approved", "approve_merge", "approve_merge"):
            return FAIL, "current approval missing from dashboard"
        git(wt, "commit", "--allow-empty", "-qm", "move branch after approval")
        if check().returncode == 0 or _post_action(ctx, request)[0] != 409:
            return FAIL, "stale approval valid after branch moved"
        if (_merge_of(ctx, "999") or {}).get("target"):
            return FAIL, "moved branch still approvable"
        if displayed_approval() != ("", None, None):
            return FAIL, "stale intent still shown as approved after the branch moved"
    return PASS, "dashboard, queued approval and consumer agree on the verified retry and reject drift"


def check_fleet_landing_override(ctx):
    with _verified_attempt(ctx) as (git, wt, request):
        rd = ctx.fixture / "specs/tickets/999-fixture/rd.md"
        text = rd.read_text()
        cfg = ctx.fixture / "specs/worker-fleet.config.json"
        rd.write_text(text + "\n```markdown\n## Landing\n- Mode: pr\n```\n")
        if _post_action(ctx, request)[0] != 200:
            return FAIL, "a fenced example changed the landing policy"
        for default, override in [("approve", "pr"), ("approve", "direct"), ("pr", "approve")]:
            cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), landing=default)))
            rd.write_text(text + "\n## Landing\n- Mode: " + override + "\n")
            status = _post_action(ctx, request)[0]
            if status != (200 if override == "approve" else 409):
                return FAIL, "project {}, override {}: approval returned {}".format(default, override, status)
    return PASS, "ticket overrides take precedence and only effective approve accepts local approval"


def check_approve_merge_queues_intent(ctx: Ctx):
    intent = ctx.fixture / "job" / "control" / "999.json"
    audit = ctx.fixture / "job" / "audit.jsonl"

    def audit_lines():
        return len(audit.read_text(encoding="utf-8").splitlines()) if audit.is_file() else 0

    with _verified_attempt(ctx) as (_, _, request):
        before = audit_lines()
        s, b = _post_action(ctx, request)
        if s != 200:
            return FAIL, "approve_merge returned {}: {!r}".format(s, b[:200])
        try:
            body = json.loads(b)
            doc = json.loads(intent.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return FAIL, "response or intent file is not readable JSON"
        if body.get("queued") is not True:
            return FAIL, "response lacks queued: true"
        if doc.get("action") != "approve_merge" or doc.get("by") != "dashboard" or not doc.get("issuedAt"):
            return FAIL, "intent file is {!r}".format(doc)
        if audit_lines() != before + 1:
            return FAIL, "audit grew by {} lines (expected 1)".format(audit_lines() - before)
    return PASS, "approve_merge on an awaiting-merge ticket -> 200 queued, intent file written, one audit line"


def check_approve_merge_requires_token(ctx: Ctx):
    s, _ = _post_action(ctx, {"action": "approve_merge", "ticket": "999"}, token=None)
    if s != 401:
        return FAIL, "approve_merge without a token returned {} (expected 401)".format(s)
    if (ctx.fixture / "job" / "control" / "999.json").exists():
        return FAIL, "an unauthenticated approve_merge wrote an intent file"
    return PASS, "approve_merge without the token -> 401"


def _ts_ago(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))


def _hook_doc(state, age_sec, tool_running=None):
    return {"version": 1, "ticket": "050", "kind": "session", "sessionId": "s1",
            "transcriptPath": "/t/s1.jsonl", "startedAt": _ts_ago(age_sec + 60), "lastTool": "Edit",
            "lastActivityAt": _ts_ago(age_sec), "toolRunning": tool_running,
            "subagents": [{"type": "reviewer", "stoppedAt": _ts_ago(age_sec)},
                          {"type": "Explore", "stoppedAt": _ts_ago(age_sec)},
                          {"type": "tester", "stoppedAt": _ts_ago(age_sec)},
                          {"type": "tester", "stoppedAt": _ts_ago(age_sec)}],
            "state": state, "attention": "", "attentionType": "", "updatedAt": _ts_ago(age_sec)}


HOOK_SERVED_KEYS = {"kind", "lastTool", "state", "attention", "updatedAt", "lastActivityAt", "toolRunning",
                    "subagentsDone"}


def _hook_worker(ctx: Ctx):
    st, state = _get_state(ctx)
    if st != 200 or state is None:
        return None, st
    for w in state.get("workers", []):
        if w.get("ticket") == "050":
            return w, st
    return None, st


def _with_heartbeat(ctx: Ctx):
    job = ctx.fixture / "job"
    return FixtureRestore(job / "status.json", job / "hook-status.json")


def _write_heartbeat(ctx: Ctx):
    (ctx.fixture / "job").mkdir(exist_ok=True)
    (ctx.fixture / "job" / "status.json").write_text(
        json.dumps({"ticket": "050", "phase": "building", "task": "hook fixture"}), encoding="utf-8")


def check_hook_status_merged(ctx: Ctx):
    with _with_heartbeat(ctx):
        _write_heartbeat(ctx)
        (ctx.fixture / "job" / "hook-status.json").write_text(json.dumps(_hook_doc("active", 30)), encoding="utf-8")
        w, st = _hook_worker(ctx)
        if w is None:
            return FAIL, "no worker for ticket 050 in /api/state ({})".format(st)
        hook = w.get("hook")
        if not isinstance(hook, dict) or hook.get("lastTool") != "Edit":
            return FAIL, "worker hook is {!r}".format(hook)
        age = w.get("hookAgeSec")
        if isinstance(age, bool) or not isinstance(age, (int, float)) or not 25 <= age < 120:
            return FAIL, "hookAgeSec is {!r}".format(age)
        if set(hook) != HOOK_SERVED_KEYS:
            return FAIL, "hook carries {!r} (expected only {!r})".format(sorted(hook), sorted(HOOK_SERVED_KEYS))
        if hook.get("subagentsDone") != ["tester", "reviewer"]:
            return FAIL, "subagentsDone is {!r}".format(hook.get("subagentsDone"))
    return PASS, ("worker entry carries hook.lastTool and a numeric hookAgeSec next to the heartbeat phase; only the "
                  "page's hook fields are served (no sessionId or transcriptPath), with subagentsDone tester, reviewer")


def check_hook_stall_rule(ctx: Ctx):
    with _with_heartbeat(ctx):
        _write_heartbeat(ctx)
        hook_path = ctx.fixture / "job" / "hook-status.json"
        hook_path.write_text(json.dumps(_hook_doc("active", 20 * 60)), encoding="utf-8")
        w, _ = _hook_worker(ctx)
        if w is None or w.get("isStalled") is not True:
            return FAIL, "active hook 20 min old (threshold 15) is not stalled: {!r}".format(w and w.get("isStalled"))
        if w.get("heartbeatAgeSec", 999) > 60:
            return FAIL, "fixture heartbeat is not fresh"
        hook_path.write_text(json.dumps(_hook_doc("idle", 20 * 60)), encoding="utf-8")
        w, _ = _hook_worker(ctx)
        if w is None or w.get("isStalled") is not False:
            return FAIL, "idle hook 20 min old is stalled: {!r}".format(w and w.get("isStalled"))
        hook_path.write_text(json.dumps(_hook_doc("active", 30)), encoding="utf-8")
        w, _ = _hook_worker(ctx)
        if w is None or w.get("isStalled") is not False:
            return FAIL, "active hook 30 s old is stalled"
        hook_path.write_text(json.dumps(_hook_doc("active", 20 * 60, "Bash")), encoding="utf-8")
        w, _ = _hook_worker(ctx)
        if w is None or w.get("isStalled") is not False:
            return FAIL, "a tool running for 20 min (threshold 15, limit 60) is stalled"
        hook_path.write_text(json.dumps(_hook_doc("active", 70 * 60, "Bash")), encoding="utf-8")
        w, _ = _hook_worker(ctx)
        if w is None or w.get("isStalled") is not True:
            return FAIL, "a tool running for 70 min (limit 4 x 15) is not stalled"
    return PASS, ("active hook past the threshold -> stalled despite a fresh heartbeat; idle or recent -> not stalled; "
                  "a running tool -> stalled only past 4 x the threshold")


def check_hook_stall_requires_active(ctx: Ctx):
    with _with_heartbeat(ctx):
        (ctx.fixture / "job").mkdir(exist_ok=True)
        (ctx.fixture / "job" / "status.json").write_text(
            json.dumps({"ticket": "050", "phase": "done", "task": "hook fixture"}), encoding="utf-8")
        (ctx.fixture / "job" / "hook-status.json").write_text(json.dumps(_hook_doc("active", 20 * 60)), encoding="utf-8")
        w, _ = _hook_worker(ctx)
        if w is None or w.get("isStalled") is not False:
            return FAIL, "a done worker with an active hook 20 min old is stalled: {!r}".format(w and w.get("isStalled"))
    return PASS, "phase done with a stale active hook -> not stalled"


def check_hook_status_corrupt_ignored(ctx: Ctx):
    with _with_heartbeat(ctx):
        _write_heartbeat(ctx)
        hook_path = ctx.fixture / "job" / "hook-status.json"
        for text in ("{{", "[1, 2]"):
            hook_path.write_text(text, encoding="utf-8")
            w, st = _hook_worker(ctx)
            if st != 200 or w is None:
                return FAIL, "/api/state returned {} with hook-status.json {!r}".format(st, text)
            if w.get("hook") is not None or w.get("hookAgeSec") is not None:
                return FAIL, "hook is {!r} for {!r} (expected null)".format(w.get("hook"), text)
    return PASS, "corrupt or non-object hook-status.json -> hook null, /api/state still 200"


def check_merge_summary(ctx: Ctx):
    results = ctx.fixture / "specs" / "tickets" / "999-fixture" / "results.json"
    doc = {"ticket": "999", "branch": "feat/999-fixture", "finishedAt": "2026-11-12T10:00:00Z",
           "automated": {"build": "PASS", "lint": "PASS", "test": "PASS", "typecheck": "SKIP"},
           "checks": [{"id": "E-1", "status": "PASS"}, {"id": "E-2", "status": "PASS"},
                      {"id": "E-3", "status": "FAIL"}],
           "reviewer": "APPROVED", "budget": {}}

    with _merge_gate_guard(ctx):
        _set_awaiting_merge(ctx)
        results.write_text(json.dumps(doc), encoding="utf-8")
        merge = _merge_of(ctx, "999")
        if not isinstance(merge, dict):
            return FAIL, "merge is {!r} for a valid results.json".format(merge)
        if (merge.get("checksTotal"), merge.get("checksPassed"), merge.get("reviewer")) != (3, 2, "APPROVED"):
            return FAIL, "merge block is {!r}".format(merge)
        if merge.get("automated") != doc["automated"] or merge.get("diffStat") != "":
            return FAIL, "automated or diffStat wrong: {!r}".format(merge)
        results.write_text("{{ not json", encoding="utf-8")
        merge = _merge_of(ctx, "999")
        if merge is not None:
            return FAIL, "merge is {!r} for a corrupt results.json and no branch (expected null, status 200)".format(merge)
        with _with_heartbeat(ctx):
            (ctx.fixture / "job" / "status.json").write_text(
                json.dumps({"ticket": "999", "phase": "done", "branch": "main"}), encoding="utf-8")
            merge = _merge_of(ctx, "999")
            want = {"automated": None, "checksPassed": 0, "checksTotal": 0, "reviewer": "",
                    "diffStat": "", "resultsMissing": True}
            if merge != want:
                return FAIL, "merge is {!r} for a corrupt results.json with a branch (expected {!r})".format(merge, want)
    return PASS, ("valid results.json -> checks 2/3, reviewer APPROVED, empty diffStat; corrupt -> null without a "
                  "branch, resultsMissing with one")


@contextlib.contextmanager
def _fixture_repo(ctx: Ctx):
    """Make the fixture a throwaway git repo (branch main, specs/ committed) and
    remove the repo and its extra worktrees on exit."""
    extra = Path(tempfile.mkdtemp(prefix="selftest-wt-", dir=str(ctx.fixture.parent)))
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")

    def git(cwd, *args):
        res = subprocess.run(["git", *args], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            raise RuntimeError("git {} failed: {}".format(" ".join(args), res.stderr.strip()))
        return res.stdout

    try:
        git(ctx.fixture, "init", "-q", "-b", "main")
        git(ctx.fixture, "add", "specs")
        git(ctx.fixture, "commit", "-q", "-m", "base")
        yield git, extra
    finally:
        shutil.rmtree(str(ctx.fixture / ".git"), ignore_errors=True)
        shutil.rmtree(str(extra), ignore_errors=True)


def _branch_with_results(git, ctx: Ctx, extra, tid, folder, branch, doc, name):
    """A worktree <extra>/<name> on <branch> whose commit adds results.json and one source file."""
    wt = extra / name
    git(ctx.fixture, "worktree", "add", "-q", "-b", branch, str(wt))
    tdir = wt / "specs" / "tickets" / folder
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "results.json").write_text(json.dumps(doc), encoding="utf-8")
    (wt / "src-{}.txt".format(tid)).write_text("work\n", encoding="utf-8")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "work " + tid)
    return wt


def _merge_of(ctx: Ctx, tid):
    st, state = _get_state(ctx)
    if st != 200 or state is None:
        return "state {}".format(st)
    for t in state.get("tickets", []):
        if t.get("id") == tid:
            return t.get("merge", "missing")
    return "missing"


_RESULTS_3 = {"ticket": "999", "automated": {"build": "PASS"}, "reviewer": "APPROVED",
              "checks": [{"id": "E-1", "status": "PASS"}, {"id": "E-2", "status": "PASS"},
                         {"id": "E-3", "status": "FAIL"}]}


def check_merge_summary_from_worktree(ctx: Ctx):
    results = ctx.fixture / "specs" / "tickets" / "999-fixture" / "results.json"
    with _merge_gate_guard(ctx), _fixture_repo(ctx) as (git, extra):
        if results.exists():
            results.unlink()
        wt = _branch_with_results(git, ctx, extra, "999", "999-fixture", "feat/999-fixture", _RESULTS_3, "wt999")
        (wt / "job").mkdir()
        (wt / "job" / "status.json").write_text(
            json.dumps({"ticket": "999-fixture", "phase": "done", "branch": "feat/999-fixture"}), encoding="utf-8")
        _set_awaiting_merge(ctx)
        merge = _merge_of(ctx, "999")
        if not isinstance(merge, dict) or (merge.get("checksTotal"), merge.get("checksPassed")) != (3, 2):
            return FAIL, "merge is {!r} for a results.json that lives only in the worktree".format(merge)
        if not merge.get("diffStat") or merge.get("resultsMissing"):
            return FAIL, "diffStat or resultsMissing wrong: {!r}".format(merge)
    return PASS, "results.json only in the worker's worktree -> checks 2/3 and a non-empty diffStat"


def check_merge_summary_branch_only(ctx: Ctx):
    results = ctx.fixture / "specs" / "tickets" / "999-fixture" / "results.json"
    with _merge_gate_guard(ctx), _fixture_repo(ctx) as (git, extra), _with_heartbeat(ctx):
        if results.exists():
            results.unlink()
        _branch_with_results(git, ctx, extra, "999", "999-fixture", "feat/999-fixture", _RESULTS_3, "wt999")
        git(ctx.fixture, "worktree", "remove", "--force", str(extra / "wt999"))
        (ctx.fixture / "job").mkdir(exist_ok=True)
        (ctx.fixture / "job" / "status.json").write_text(
            json.dumps({"ticket": "999-fixture", "phase": "done", "branch": "feat/999-fixture"}), encoding="utf-8")
        _set_awaiting_merge(ctx)
        merge = _merge_of(ctx, "999")
        if not isinstance(merge, dict) or (merge.get("checksTotal"), merge.get("checksPassed")) != (3, 2):
            return FAIL, "merge is {!r} with results only on the branch (git show)".format(merge)
        if not merge.get("diffStat"):
            return FAIL, "diffStat is empty: {!r}".format(merge)
    return PASS, "no worktree on disk, results only via git show of the heartbeat branch -> summary with diffStat"


def check_merge_branch_boundary(ctx: Ctx):
    board = ctx.fixture / "specs" / "tickets" / "BOARD.md"
    tickets = ctx.fixture / "specs" / "tickets"
    with _merge_gate_guard(ctx), _fixture_repo(ctx) as (git, extra):
        text = board.read_text(encoding="utf-8")
        board.write_text(text + "| 012 | twelve | awaiting-merge | solo | P1 | alongside |\n"
                         "| 0123 | twelve three | awaiting-merge | solo | P1 | alongside |\n", encoding="utf-8")
        made = []
        try:
            for tid, folder in (("012", "012-twelve"), ("0123", "0123-twelve-three")):
                (tickets / folder).mkdir()
                made.append(tickets / folder)
            git(ctx.fixture, "add", "specs")
            git(ctx.fixture, "commit", "-q", "-m", "tickets")
            # 0123 changes two files, 012 changes one: the stat lines differ.
            wts = {}
            for tid, folder, branch in (("012", "012-twelve", "feat/012-twelve"),
                                        ("0123", "0123-twelve-three", "feat/0123-twelve-three")):
                wt = _branch_with_results(git, ctx, extra, tid, folder, branch, _RESULTS_3, "wt" + tid)
                if tid == "0123":
                    (wt / "extra.txt").write_text("more\n", encoding="utf-8")
                    git(wt, "add", "-A")
                    git(wt, "commit", "-q", "-m", "more")
                (wt / "job").mkdir()
                (wt / "job" / "status.json").write_text(
                    json.dumps({"ticket": folder, "phase": "done", "branch": branch}), encoding="utf-8")
                wts[tid] = wt
            m12, m123 = _merge_of(ctx, "012"), _merge_of(ctx, "0123")
            if not isinstance(m12, dict) or not isinstance(m123, dict):
                return FAIL, "merge blocks are {!r} / {!r}".format(m12, m123)
            if not str(m12.get("diffStat", "")).startswith("2 files changed"):
                return FAIL, "012 diffStat is {!r} (expected its own 2 files)".format(m12.get("diffStat"))
            if not str(m123.get("diffStat", "")).startswith("3 files changed"):
                return FAIL, "0123 diffStat is {!r} (expected its own 3 files)".format(m123.get("diffStat"))
        finally:
            for d in made:
                shutil.rmtree(str(d), ignore_errors=True)
    return PASS, "tickets 012 and 0123 each get the diff stat of their own branch"


def check_merge_source_fleet_only(ctx: Ctx):
    results = ctx.fixture / "specs" / "tickets" / "999-fixture" / "results.json"
    with _merge_gate_guard(ctx), _fixture_repo(ctx) as (git, extra):
        if results.exists():
            results.unlink()
        wt = _branch_with_results(git, ctx, extra, "999", "999-fixture", "chore/999-notes", _RESULTS_3, "wt-other")
        _set_awaiting_merge(ctx)
        merge = _merge_of(ctx, "999")
        if merge is not None:
            return FAIL, "merge is {!r} from a git worktree that is not a fleet worker (expected null)".format(merge)
        (wt / "job").mkdir()
        (wt / "job" / "ticket.json").write_text(json.dumps({"ticket": "999"}), encoding="utf-8")
        merge = _merge_of(ctx, "999")
        if not isinstance(merge, dict) or merge.get("checksTotal") != 3 or not merge.get("diffStat"):
            return FAIL, "merge is {!r} from a fleet worktree found by its branch number".format(merge)
    return PASS, "no heartbeat: a plain git worktree named 999 is not a merge source; one with job/ticket.json is"


def check_telemetry_ticket_marker(ctx: Ctx):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "telemetry_under_test", str(ctx.fixture / ".claude" / "scripts" / "telemetry.py"))
    tele = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tele)
    work = Path(tempfile.mkdtemp(prefix="selftest-tele-", dir=str(ctx.fixture)))
    try:
        root, home = work / "main", work / "home"
        wt_ok, wt_bad = work / "wt-ok", work / "wt-bad"
        for d, marker in ((wt_ok, json.dumps({"ticket": "012", "slug": "x", "kind": "session", "main": str(root)})),
                          (wt_bad, "{{")):
            (d / "job").mkdir(parents=True)
            (d / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
            (d / "job" / "ticket.json").write_text(marker, encoding="utf-8")
        root.mkdir()
        pdir = home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root))
        pdir.mkdir(parents=True)
        lines = []
        for n, (cwd, branch) in enumerate(((wt_ok / "sub", "feat/099-other"), (wt_bad, "feat/077-bad"))):
            lines.append(json.dumps({
                "type": "assistant", "timestamp": "2026-11-12T10:00:00Z", "cwd": str(cwd),
                "gitBranch": branch, "sessionId": "s{}".format(n), "requestId": "r{}".format(n),
                "message": {"id": "m{}".format(n), "model": "claude-sonnet-4",
                            "usage": {"input_tokens": 10, "output_tokens": 5}}}))
        (pdir / "s.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        doc = tele.get_telemetry("all", repo_root=str(root), home=str(home), apply_baseline=False)
        by_ticket = doc.get("byTicket", {})
        if "012" not in by_ticket:
            return FAIL, "the marker ticket 012 is missing from byTicket: {!r}".format(sorted(by_ticket))
        if "099" in by_ticket:
            return FAIL, "the branch ticket 099 still won over the marker"
        if "077" not in by_ticket:
            return FAIL, "a corrupt marker did not fall back to branch parsing: {!r}".format(sorted(by_ticket))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return PASS, "cwd under a worktree with job/ticket.json -> marker ticket beats branch; corrupt marker -> old logic"


def check_notify_events_in_sync(ctx: Ctx):
    scripts = ctx.fixture / ".claude" / "scripts"
    setup = (scripts / "apply-setup.py").read_text(encoding="utf-8")
    notify = (scripts / "notify.sh").read_text(encoding="utf-8")
    m1 = re.search(r"^NOTIFY_EVENTS = \((.*?)\)", setup, re.S | re.M)
    m2 = re.search(r"^EVENTS = \[(.*?)\]", notify, re.S | re.M)
    if not m1 or not m2:
        return FAIL, "could not find the event list in apply-setup.py or notify.sh"
    a, b = re.findall(r'"([a-z_]+)"', m1.group(1)), re.findall(r'"([a-z_]+)"', m2.group(1))
    if sorted(a) != sorted(b):
        return FAIL, "apply-setup.py has {!r}, notify.sh has {!r}".format(a, b)
    return PASS, "apply-setup.py and notify.sh list the same {} notify events".format(len(a))


def check_notify_awaiting_merge_event(ctx: Ctx):
    script = ctx.fixture / ".claude" / "scripts" / "notify.sh"
    env = dict(os.environ, NOTIFY_ROOT=str(ctx.fixture), NOTIFY_CONFIG=str(ctx.fixture / "specs" / "worker-fleet.config.json"))

    def run(event):
        return subprocess.run(["bash", str(script), event, "x", "012"], cwd=str(ctx.fixture), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=30)

    ok = run("awaiting_merge")
    if ok.returncode != 0:
        return FAIL, "awaiting_merge exited {}: {}".format(ok.returncode, ok.stderr.strip()[-200:])
    bad = run("definitely_not_an_event")
    if bad.returncode == 0:
        return FAIL, "an unknown event exited 0"
    return PASS, "notify.sh awaiting_merge exits 0 with no providers; an unknown event exits {}".format(bad.returncode)


def check_worker_link_from_ledger(ctx: Ctx):
    ledger = ctx.fixture / "job" / "router-state.json"
    with _with_heartbeat(ctx), FixtureRestore(ledger):
        _write_heartbeat(ctx)
        if ledger.is_file():
            ledger.unlink()
        w, st = _hook_worker(ctx)
        if st != 200 or w is None or "link" in w:
            return FAIL, "missing ledger: status {} link {!r}".format(st, w and w.get("link"))
        good = "https://claude.ai/code/session_x"
        for link, want in ((good, good), ("claude://session/x", "claude://session/x"),
                           ("javascript:alert(1)", None)):
            ledger.write_text(json.dumps({"dispatched": [{"ticket": "050-hook", "kind": "session",
                                                          "sessionId": "x", "link": link}]}), encoding="utf-8")
            w, _ = _hook_worker(ctx)
            if w is None or w.get("link") != want:
                return FAIL, "link {!r} served as {!r}".format(link, w and w.get("link"))
    return PASS, "https:// and claude:// links reach the worker entry; javascript: and a missing ledger give none"


def check_approve_merge_refused_when_merging(ctx: Ctx):
    intent = ctx.fixture / "job" / "control" / "999.json"
    ledger = ctx.fixture / "job" / "router-state.json"
    audit = ctx.fixture / "job" / "audit.jsonl"
    with _merge_gate_guard(ctx), FixtureRestore(ledger, audit):
        _set_awaiting_merge(ctx)
        ledger.parent.mkdir(exist_ok=True)
        ledger.write_text(json.dumps({"dispatched": [{"ticket": "999-fixture", "lastPhase": "merging"}]}), encoding="utf-8")
        s, b = _post_action(ctx, {"action": "approve_merge", "ticket": "999"})
        if s != 409:
            return FAIL, "approve_merge while merging returned {} (expected 409): {!r}".format(s, b[:200])
        try:
            err = json.loads(b).get("error")
        except ValueError:
            err = None
        if err != "Merge already in progress for ticket 999.":
            return FAIL, "409 error text is {!r}".format(err)
        if intent.exists():
            return FAIL, "a refused approve_merge wrote an intent file"
        if "error:409" not in audit.read_text(encoding="utf-8").splitlines()[-1]:
            return FAIL, "the last audit line is not error:409"
    return PASS, "approve_merge while the ledger says merging -> 409 with the exact text, no intent, audit error:409"


def check_approve_merge_idempotent_when_queued(ctx: Ctx):
    intent = ctx.fixture / "job" / "control" / "999.json"
    with _verified_attempt(ctx) as (_, _, request):
        s, _ = _post_action(ctx, request)
        if s != 200:
            return FAIL, "first approve_merge returned {}".format(s)
        first = intent.read_bytes()
        old = time.time() - 120
        os.utime(str(intent), (old, old))
        mtime = intent.stat().st_mtime
        time.sleep(1.1)  # issuedAt has one-second resolution
        s, b = _post_action(ctx, request)
        if s != 200:
            return FAIL, "second approve_merge returned {}: {!r}".format(s, b[:200])
        try:
            body = json.loads(b)
        except ValueError:
            return FAIL, "second response is not JSON"
        if body.get("note") != "already queued" or body.get("queued") is not True or body.get("ok") is not True:
            return FAIL, "second response is {!r}".format(body)
        if intent.read_bytes() != first or intent.stat().st_mtime != mtime:
            return FAIL, "the second approve_merge rewrote the intent file"
    return PASS, "a second approve_merge -> 200 'already queued'; the intent file's bytes and mtime are unchanged"


def check_worktrees_marked_fleet(ctx: Ctx):
    with _fixture_repo(ctx) as (git, extra):
        marked, plain = extra / "wt-marked", extra / "wt-plain"
        git(ctx.fixture, "worktree", "add", "-q", "-b", "feat/777-marked", str(marked))
        git(ctx.fixture, "worktree", "add", "-q", "-b", "feat/888-plain", str(plain))
        (marked / "job").mkdir()
        (marked / "job" / "ticket.json").write_text(json.dumps({"ticket": "777"}), encoding="utf-8")
        st, state = _get_state(ctx)
        if st != 200 or state is None:
            return FAIL, "state {}".format(st)
        by = {Path(w.get("path", "")).name: w for w in state.get("worktrees", [])}
        if by.get("wt-marked", {}).get("isFleet") is not True:
            return FAIL, "worktree with job/ticket.json is {!r}".format(by.get("wt-marked"))
        if by.get("wt-plain", {}).get("isFleet") is not False:
            return FAIL, "worktree without marker is {!r}".format(by.get("wt-plain"))
        primary = [w for w in state.get("worktrees", []) if w.get("isMain")]
        if not primary or any(w.get("isFleet") is not False for w in primary):
            return FAIL, "the primary checkout is not isFleet false: {!r}".format(primary)
    return PASS, "worktree with a marker isFleet true; one without false; the primary checkout false"


RUN_ORDER = [
    ("dashboard_status_maps_complete", check_dashboard_status_maps_complete),
    ("auth_loopback_read_open", check_auth_loopback_read_open),
    ("state_hides_token", check_state_hides_token),
    ("router_team_state", check_router_team_state),
    ("api_files_hide_token", check_api_files_hide_token),
    ("auth_post_requires_token", check_auth_post_requires_token),
    ("auth_lan_spoof_rejected", check_auth_lan_spoof_rejected),
    ("auth_local_host_allowlist", check_auth_local_host_allowlist),
    ("auth_query_token_post_rejected", check_auth_query_token_post_rejected),
    ("action_post_requires_header_token", check_action_post_requires_header_token),
    ("action_post_cross_origin_rejected", check_action_post_cross_origin_rejected),
    ("action_post_requires_json", check_action_post_requires_json),
    ("action_validation", check_action_validation),
    ("board_parsing", check_board_parsing),
    ("evidence_path_safety", check_evidence_path_safety),
    ("evidence_served_inert", check_evidence_served_inert),
    ("audit_logged", check_audit_logged),
    ("awaiting_merge_status_valid", check_awaiting_merge_status_valid),
    ("approve_merge_requires_awaiting", check_approve_merge_requires_awaiting),
    ("fleet_integration", check_fleet_integration),
    ("fleet_concurrent", check_fleet_concurrent),
    ("fleet_recovery_guard", check_fleet_recovery_guard),
    ("fleet_resume", check_fleet_resume),
    ("fleet_approval_target", check_fleet_approval_target),
    ("fleet_landing_override", check_fleet_landing_override),
    ("fleet_custom_hooks", check_fleet_custom_hooks),
    ("fleet_activity", check_fleet_activity),
    ("approve_merge_queues_intent", check_approve_merge_queues_intent),
    ("approve_merge_requires_token", check_approve_merge_requires_token),
    ("approve_merge_refused_when_merging", check_approve_merge_refused_when_merging),
    ("approve_merge_idempotent_when_queued", check_approve_merge_idempotent_when_queued),
    ("worktrees_marked_fleet", check_worktrees_marked_fleet),
    ("hook_status_merged", check_hook_status_merged),
    ("hook_stall_rule", check_hook_stall_rule),
    ("hook_stall_requires_active", check_hook_stall_requires_active),
    ("hook_status_corrupt_ignored", check_hook_status_corrupt_ignored),
    ("worker_link_from_ledger", check_worker_link_from_ledger),
    ("merge_summary", check_merge_summary),
    ("merge_summary_from_worktree", check_merge_summary_from_worktree),
    ("merge_summary_branch_only", check_merge_summary_branch_only),
    ("merge_branch_boundary", check_merge_branch_boundary),
    ("merge_source_fleet_only", check_merge_source_fleet_only),
    ("telemetry_ticket_marker", check_telemetry_ticket_marker),
    ("notify_events_in_sync", check_notify_events_in_sync),
    ("notify_awaiting_merge_event", check_notify_awaiting_merge_event),
    ("auth_proxied_requires_token", check_auth_proxied_requires_token),
    ("signin_page_for_remote", check_signin_page_for_remote),
    ("app_page_csp", check_app_page_csp),
    ("local_bootstrap_sets_no_cookie", check_local_bootstrap_sets_no_cookie),
    ("auth_lockout_keyed_per_client", check_auth_lockout_keyed_per_client),
    ("auth_lockout_provider_keyed", check_auth_lockout_provider_keyed),
    ("auth_repeat_counted_once", check_auth_repeat_counted_once),
    ("auth_blank_not_counted", check_auth_blank_not_counted),
    ("auth_shared_lock_token_passes", check_auth_shared_lock_token_passes),
    ("auth_lockout", check_auth_lockout),
    ("auth_failure_table_bounded", check_auth_failure_table_bounded),
    ("auth_shared_success_keeps_count", check_auth_shared_success_keeps_count),
    ("apply_setup_idempotent", check_apply_setup_idempotent),
    ("notify_secrets_migrated", check_notify_secrets_migrated),
    ("config_gains_runtime", check_config_gains_runtime),
    ("runtime_app_sets_defaults", check_runtime_app_sets_defaults),
    ("runtime_app_keeps_pr_landing", check_runtime_app_keeps_pr_landing),
    ("settings_merge_keeps_existing", check_settings_merge_keeps_existing),
    ("settings_hook_command_upgraded", check_settings_hook_command_upgraded),
    ("runtime_app_warns_missing_hook", check_runtime_app_warns_missing_hook),
    ("settings_merge_idempotent", check_settings_merge_idempotent),
    ("runtime_terminal_removes_hooks", check_runtime_terminal_removes_hooks),
    ("settings_invalid_json_refused", check_settings_invalid_json_refused),
    ("settings_terminal_noflag_safe", check_settings_terminal_noflag_safe),
    ("settings_utf8_and_mode_kept", check_settings_utf8_and_mode_kept),
    ("no_secrets_tracked", check_no_secrets_tracked),
    ("no_live_token_in_files", check_no_live_token_in_files),
    ("no_provider_secrets_in_files", check_no_provider_secrets_in_files),
    ("scripts_python_isolated", check_scripts_python_isolated),
    ("router_skill_reachable", check_router_skill_reachable),
    ("unknown_model_priced_high", check_unknown_model_priced_high),
    ("dashboard_reports_blocked_sockets", check_dashboard_reports_blocked_sockets),
    ("codex_harness_files", check_codex_harness_files),
    ("delegate_skips_inside_codex", check_delegate_skips_inside_codex),
    ("run_dry_run", check_run_dry_run),
    ("router_install", check_router_install),
    ("router_launch", check_router_launch),
    ("dashboard_refuses_inside_codex", check_dashboard_refuses_inside_codex),
    ("apply_setup_rate_flag", check_apply_setup_rate_flag),
]
CHECK_NAMES = [name for name, _ in RUN_ORDER]
SERVER_CHECKS = {
    "fleet_approval_target", "fleet_landing_override", "fleet_activity",
    "awaiting_merge_status_valid", "approve_merge_requires_awaiting", "approve_merge_queues_intent", "approve_merge_requires_token", "approve_merge_refused_when_merging", "approve_merge_idempotent_when_queued", "worktrees_marked_fleet", "hook_status_merged", "hook_stall_rule", "hook_stall_requires_active", "hook_status_corrupt_ignored", "worker_link_from_ledger", "merge_summary",
    "merge_summary_from_worktree", "merge_summary_branch_only", "merge_branch_boundary", "merge_source_fleet_only",
    "auth_loopback_read_open", "state_hides_token", "api_files_hide_token",
    "router_team_state",
    "auth_post_requires_token",
    "auth_lan_spoof_rejected",
    "auth_query_token_post_rejected", "action_validation", "board_parsing",
    "evidence_path_safety", "audit_logged",
    "auth_proxied_requires_token", "signin_page_for_remote",
    "auth_lockout_keyed_per_client", "auth_lockout",
    "action_post_requires_header_token", "action_post_cross_origin_rejected",
    "action_post_requires_json", "evidence_served_inert",
    "auth_lockout_provider_keyed", "auth_repeat_counted_once", "auth_blank_not_counted",
    "auth_shared_lock_token_passes",
    "auth_local_host_allowlist", "app_page_csp", "local_bootstrap_sets_no_cookie",
}


def run_checks(selected):
    fixture = None
    server_proc = None
    counts = {PASS: 0, SKIP: 0, FAIL: 0}
    try:
        try:
            fixture, port, token = build_fixture()
        except SetupError as e:
            print("ERROR: fixture setup failed: {}".format(e), file=sys.stderr)
            return 1

        needs_server = any(name in SERVER_CHECKS for name, _ in selected)
        server_ok, server_log = False, fixture / "server.log"
        if needs_server:
            tried = {port}
            for attempt in range(1, SERVER_START_ATTEMPTS + 1):
                server_proc, server_ok, server_log = start_fixture_server(fixture, port)
                if server_ok:
                    break
                stop_fixture_server(server_proc)
                if attempt < SERVER_START_ATTEMPTS:
                    # another run (or program) holds this port: take a new one
                    try:
                        for _ in range(20):
                            port = pick_ephemeral_port()
                            if port not in tried:
                                break
                        tried.add(port)
                        retarget_fixture_port(fixture, port)
                    except (SetupError, OSError, ValueError) as e:
                        print("ERROR: fixture setup failed: {}".format(e), file=sys.stderr)
                        return 1
            print("# server: http://127.0.0.1:{} (ephemeral port in the {}-{} range)".format(
                port, *EPHEMERAL_PORT_RANGE))
        print("# fixture: {} (removed on exit)".format(fixture))

        ctx = Ctx(fixture, port, token, server_ok, server_log)
        for name, fn in selected:
            if name in SERVER_CHECKS and not server_ok:
                tail = log_tail(server_log)
                detail = "server did not start on port {}".format(port)
                if tail:
                    detail += " - log tail: " + tail.replace("\n", " | ")
                status, detail = FAIL, detail
            else:
                try:
                    status, detail = fn(ctx)
                except Exception as e:  # a crashed check is a failed check
                    status, detail = FAIL, "check raised {!r}".format(e)
            print("{} {} - {}".format(status, name, detail))
            counts[status] += 1
    finally:
        stop_fixture_server(server_proc)
        if fixture is not None:
            shutil.rmtree(fixture, ignore_errors=True)
            print("# cleanup: removed fixture {}".format(fixture))

    print("SUMMARY: {} passed, {} skipped, {} failed".format(
        counts[PASS], counts[SKIP], counts[FAIL]))
    return 1 if counts[FAIL] else 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="worker-fleet workflow self-test suite (zero dependencies)")
    parser.add_argument("--list", action="store_true",
                        help="print the check names and exit")
    parser.add_argument("--filter", metavar="SUBSTRING", default=None,
                        help="run only checks whose name contains SUBSTRING")
    args = parser.parse_args(argv)

    if args.list:
        for name in CHECK_NAMES:
            print(name)
        return 0

    if args.filter is not None:
        needle = args.filter.lower()
        selected = [(n, f) for n, f in RUN_ORDER if needle in n]
        if not selected:
            print("FAIL filter-match - no checks matched filter '{}' "
                  "(use --list to see the available checks)".format(args.filter))
            print("SUMMARY: 0 passed, 0 skipped, 1 failed")
            return 1
    else:
        selected = list(RUN_ORDER)

    return run_checks(selected)


if __name__ == "__main__":
    sys.exit(main())
