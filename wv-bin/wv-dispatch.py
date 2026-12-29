#!/usr/bin/env python3
"""wv-dispatch.py [--dry]

Starts the workers of ready tickets WITHOUT the router.

Until now the router started a worker as its own subagent: its `opencode run` cycle then blocked for as long as the worker built the
ticket (minutes to hours), looking "stuck running the agents", unable to serve any other project meanwhile, and a worker died the
moment its router session ended or was cancelled ("Subagent cancelled"). Now a worker is a session of its own: this starts
`opencode run --agent worker` as a detached process in the project's folder, independent of the router loop, the dashboard and this
script. The router is left with its short jobs: reconcile, verify, land, answer.

Rules (same as the router's Step 2, decided in code): a ticket is dispatched when it is `ready`, not paused, every `waits for NNN`
dependency is `done`, it has no live worker, the fleet is not switched off / degraded, and a worker slot is free (the hub's
concurrency.maxParallelWorkers minus the workers live on the computer). Recording: ledger entry (attempt 1, phase building,
budget stamp, port and test account of the slot) and the board row `in-progress`."""
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
_s = importlib.util.spec_from_file_location("wv_settle", HERE / "wv-settle.py")
st = importlib.util.module_from_spec(_s)
_s.loader.exec_module(st)
ws = st.ws
_w = importlib.util.spec_from_file_location("wv_settings", HERE / "wv-settings.py")
wset = importlib.util.module_from_spec(_w)
_w.loader.exec_module(wset)


def hub_cfg():
    hub = ws.read_json(Path.home() / ".workov" / "hub.json").get("root", "")
    return ws.read_json(Path(hub) / "specs" / "worker-fleet.config.json") if hub else {}


def died_of_rate_limit(base, num):
    """the worker's last run ended on a provider rate limit (HTTP 429): a short throttle, so it is retried after a short wait"""
    log = Path(base) / "job" / "logs" / (num + "-worker-run.log")
    try:
        if time.time() - log.stat().st_mtime < 20:
            return False  # still writing: not dead
        tail = log.read_bytes()[-6000:].decode("utf-8", errors="replace")
    except OSError:
        return False
    return "HTTP 429" in tail[-1500:]  # the error is the last thing the dead run wrote


def claude_limit_until(base, num):
    """epoch seconds when the Claude plan limit ends, if the last run of this ticket's Claude worker was refused for it (else 0).
    Claude Code prints `rate_limit_event` lines in its stream: status `rejected` with `resetsAt`. Relaunching before that only wastes a call."""
    log = Path(base) / "job" / "logs" / (num + "-worker-run.log")
    try:
        # a refusal belongs to the account that was signed in when it was logged: a login after it (the credentials file rewritten) makes it stale
        cred = Path.home() / ".claude" / ".credentials.json"
        if cred.is_file() and log.is_file() and cred.stat().st_mtime > log.stat().st_mtime:
            return 0
    except OSError:
        pass
    try:
        with open(log, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400000))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return 0
    last = None
    for line in tail.splitlines():
        if '"rate_limit_event"' in line:
            try:
                last = json.loads(line.strip()).get("rate_limit_info") or last
            except ValueError:
                pass
    if last and str(last.get("status", "")).lower().startswith("rejected"):
        try:
            return int(last.get("resetsAt") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


_STAGE = []


def mockup_missing(root, num):
    """True when the ticket needs a mockup that the owner has not approved. Fails closed: if the check cannot run, the ticket waits."""
    try:
        if not _STAGE:
            sp = importlib.util.spec_from_file_location("wv_stage_mock", HERE / "wv-stage.py")
            mod = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(mod)
            _STAGE.append(mod)
        if not _STAGE[0].mockup_required(root, num) or _STAGE[0].mockup_approved(root, num):
            return False
        # the dashboard's Approve button records the design as done on the ticket, even where the header line was never rewritten
        sf = _STAGE[0].load_sf(root, num)
        return (sf.get("design") or {}).get("state") != "done"
    except Exception as ex:
        print("mockup check failed for " + str(num) + ": " + str(ex))
        return True


def due(root, free):
    """tickets of this project to start now: [(num, slug)], at most `free` of them"""
    base = Path(root)
    try:
        board = (base / "specs" / "tickets" / "BOARD.md").read_text(encoding="utf-8")
    except OSError:
        return []
    status = ws.board_status(root)
    state = ws.read_json(base / "job" / "router-state.json")
    paused = ws.paused_nums(base)
    busy = {s["ticket"] for s in ws.live() if ws.norm(s["root"]) == ws.norm(root)}
    ledger = {str(e.get("ticket", ""))[:3]: e for e in state.get("dispatched", []) or [] if isinstance(e, dict)}
    out = []
    for m in re.finditer(r"^\|\s*(\d{3})\s*\|[^|]*\|\s*([a-z-]+)\s*\|\s*([a-z]+)?\s*\|\s*([^|]*)\|", board, re.M):
        num, stt, mode, runs = m.group(1), m.group(2), (m.group(3) or "solo"), m.group(4)
        if num in paused or num in busy or mode != "solo":
            continue
        if time.time() < claude_limit_until(base, num) and worker_runtime(base, num, hub_cfg())[0] == "claude":
            continue  # its Claude worker was refused by the plan limit: wait for the reset, unless the owner moved the worker to another runtime
        if stt == "in-progress":
            ent = ledger.get(num)  # an orphan: its worker is gone (cancelled, crashed) and nothing is dispatching it
            try:
                age = time.time() - datetime.strptime(str(ent.get("lastPhaseAt", ""))[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp() if ent else 1e9
            except Exception:
                age = 1e9
            if age < -60:
                age = 1e9  # a made-up future time in the ledger must not hold an orphaned ticket
            if age < 300 and not (age >= 45 and died_of_rate_limit(base, num)):
                continue
        elif stt != "ready":
            continue
        deps = re.findall(r"\b(\d{3})\b", runs) if runs.strip().lower().startswith(("waits for", "after")) else []
        if mockup_missing(root, num):  # a screen that needs a mockup is built to the owner's approved one, never before it
            continue
        if any(status.get(d) != "done" for d in deps):
            continue
        if len(out) >= free:
            break
        slug = next((d.name for d in sorted((base / "specs" / "tickets").glob(num + "-*"))), None)
        if slug:
            out.append((num, slug))
    return out


def find_opencode():
    """the real opencode.exe: the pnpm shim (opencode.CMD) cannot take a long multi-word prompt from a detached process"""
    import glob
    home = str(Path.home()).replace("\\", "/")
    pats = [home + "/AppData/Local/pnpm/global/v*/*/node_modules/@opencode/cli/bin/opencode.exe",
            home + "/AppData/Local/pnpm/global/v*/*/node_modules/.pnpm/@opencode*/node_modules/@opencode/cli/bin/opencode.exe",
            home + "/AppData/Local/pnpm/global/v*/node_modules/@opencode/cli/bin/opencode.exe"]
    found = [f for p in pats for f in glob.glob(p)]
    if found:
        return max(found, key=os.path.getmtime)
    return shutil.which("opencode") or "opencode"


def service_args(opencode):
    """`opencode run` starts the background service itself. When the service is reported stopped but a leftover server (often one with
    a password that is not ours) still holds the service port, that start fails and the worker dies at once ("Managed service port ...
    already in use"). Then the worker runs on its own private server (`--standalone`) and leaves that process alone."""
    import socket
    try:
        st = subprocess.run([opencode, "service", "status"], capture_output=True, text=True, timeout=20).stdout.lower()
        if "stopped" not in st:
            return []
        port = int(os.environ.get("WV_OPENCODE_PORT") or 28894)
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return ["--standalone"]
    except Exception:
        return []


COOLDOWN_SECONDS = 180  # a model that answered HTTP 429 is left alone this long


def _cooldown_file():
    return Path.home() / ".workov" / "model-cooldown.json"


def model_cooling():
    now = time.time()
    d = ws.read_json(_cooldown_file())
    return {m: u for m, u in d.items() if isinstance(u, (int, float)) and u > now}


def mark_cooling(model):
    if not model:
        return
    d = model_cooling()
    d[model] = time.time() + COOLDOWN_SECONDS
    f = _cooldown_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d), encoding="utf-8")


def model_load(default=None):
    """{model: workers running now}, from the `-m <model>` of the `opencode run` worker processes (a worker started without -m runs on `default`, the primary model)"""
    cmd = "Get-CimInstance Win32_Process -Filter \"Name='opencode.exe'\" | Select-Object CommandLine | ConvertTo-Json -Compress"
    try:
        if os.name != "nt":
            d = [{"CommandLine": x} for x in ws.posix_cmds() or [] if "opencode" in x]
        else:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=60).stdout
            d = json.loads(out) if out.strip() else []
    except Exception:
        return {}
    load = {}
    for p in (d if isinstance(d, list) else [d]):
        cl = p.get("CommandLine") or ""
        if "Build ticket" not in cl:
            continue
        m = re.search(r" -m (\S+) ", cl)
        key = m.group(1) if m else default
        if key:
            load[key] = load.get(key, 0) + 1
    return load


def choose_model(cfg):
    """The worker model for a new run. models.worker.opencode.model is the primary; models.worker.opencode.fallbacks are the others.
    One worker per model at a time (maxPerModel, default 1) when there is more than one model, so parallel workers do not share one
    provider's rate limit; a model in cooldown after a 429 is skipped. None = no pool configured: the agent's own model is used."""
    oc = (((cfg.get("models") or {}).get("worker") or {}).get("opencode")) or {}
    models = [m for m in [oc.get("model")] + list(oc.get("fallbacks") or []) if m]
    models = list(dict.fromkeys(models))
    if len(models) == 1:
        return models[0]  # a single configured model is still passed with -m, else the agent file's own pinned model runs
    if len(models) < 2:
        return None
    cap = int(oc.get("maxPerModel") or 1)
    cooling, load = model_cooling(), model_load(models[0])
    ok = [m for m in models if m not in cooling] or sorted(models, key=lambda m: cooling.get(m, 0))[:1]
    for m in ok:
        if load.get(m, 0) < cap:
            return m
    return min(ok, key=lambda m: load.get(m, 0))


def settings_for(base, slug, cfg):
    """The effective settings of a ticket: kit defaults < `cfg` (the hub config) < the project's layer in the hub's specs/projects.json
    < the ticket's own layer (`settings` in job/stage/<NNN>.json). See wv-settings.py. A `**Worker harness:**` header in rd.md no longer counts."""
    hub = ws.read_json(Path.home() / ".workov" / "hub.json").get("root", "")
    project = (wset._project_entry(hub, str(base)).get("fleet") or {}).get("settings") if hub else None
    ticket = ws.read_json(Path(base) / "job" / "stage" / (slug.split("-")[0] + ".json")).get("settings")
    return wset.resolve(cfg or {}, project, ticket)


def runtime_of(res):
    """(runtime, claude model) of a worker from resolved settings: models.worker.runtime (set on the dashboard: Providers > Agents, or in a
    project or ticket layer), and for Claude models.worker.claude.model, else sonnet."""
    rt = str(wset.get(res, "models.worker.runtime") or "").lower()
    if rt == "gemini":
        gm = str(wset.get(res, "models.worker.gemini.model") or "gemini-3.8-flash-high")
        return "gemini", (gm if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", gm) else "gemini-3.8-flash-high")
    if rt == "codex":
        xm = str(wset.get(res, "models.worker.codex.model") or "default")  # "default" = the model Codex itself picks for the account
        return "codex", (xm if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", xm) else "default")
    if rt != "claude":
        return "opencode", None
    cm = str(wset.get(res, "models.worker.claude.model") or "sonnet")
    return "claude", (cm if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", cm) else "sonnet")


def worker_runtime(base, slug, cfg):
    return runtime_of(settings_for(base, slug, cfg))


# roles the dispatcher does not hand to the worker's session: the worker has its own -m, the reviewer and planner are launched by their own scripts
SUBAGENT_SKIP = ("worker", "reviewer", "planner", "router", "watchdog", "designer")


def agent_model_overrides(res):
    """The OpenCode subagents (tester, teammate, reproducer, merger, checker, ...) whose model a project or ticket layer sets, as the `agent`
    block of an inline OpenCode config. Models that only the global config or the kit set stay where they are, in the agent files."""
    out = {}
    for role, spec in (res["effective"].get("models") or {}).items():
        if role in SUBAGENT_SKIP or not isinstance(spec, dict):
            continue
        m = (spec.get("opencode") or {}).get("model")
        if m and res["sources"].get("models.%s.opencode.model" % role) in ("project", "ticket"):
            out[role] = {"model": m}
    return out


def ledger_settings(res, runtime, model):
    """what the worker was started with and which layer set each worker setting, for the ledger entry (what ran is on record)"""
    return {"runtime": runtime, "model": model, "sources": {k: v for k, v in res["sources"].items() if k == "harness" or k.startswith("models.worker.")}}


def pinned_model(res):
    """an OpenCode model a ticket's own layer pins for its worker (a big or delicate ticket on a stronger model); None = use the pool"""
    return wset.get(res, "models.worker.opencode.model") if res["sources"].get("models.worker.opencode.model") == "ticket" else None


def branch_of(base, slug):
    """the ticket's branch: the one its ledger entry records (a router-made PR can be on worker/<slug>), else feat/<slug>.
    A worker on another branch rebuilds the ticket from scratch beside the real one."""
    try:
        for e in ws.read_json(Path(base) / "job" / "router-state.json").get("dispatched", []) or []:
            b = str(e.get("branch") or "")
            if isinstance(e, dict) and str(e.get("ticket", "")) == slug and re.fullmatch(r"[A-Za-z0-9._/-]+", b):
                return b
    except Exception:
        pass
    return "feat/" + slug


def worktree_of(base, slug):
    """the existing git worktree of the ticket's branch (feat/<slug>), so a worker continues there instead of starting over"""
    try:
        out = subprocess.run(["git", "-C", str(base), "worktree", "list", "--porcelain"], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return None
    for block in out.replace("\r\n", "\n").split("\n\n"):
        if ("branch refs/heads/" + branch_of(base, slug)) in block.splitlines():  # a whole line: not a longer branch that starts with it (feat/NNN-x-worker)
            m = re.search(r"^worktree (.+)$", block, re.M)
            if m:
                return m.group(1).strip()
    return None


def tickets_dir(base):
    """every ticket worktree of a project lives in one folder, <project>-tickets, next to the project (not loose among the projects)"""
    base = Path(base)
    return base.parent / (base.name + "-tickets")


def ticket_wt(base, slug):
    return tickets_dir(base) / slug


def _registered_worktrees(base):
    try:
        out = subprocess.run(["git", "-C", str(base), "worktree", "list", "--porcelain"], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return []
    return [m.group(1).strip() for m in re.finditer(r"^worktree (.+)$", out.replace("\r\n", "\n"), re.M)]


def _find_node_modules(wt):
    """every node_modules folder of a worktree (the root one and those of workspace packages), never looking inside one"""
    found = []
    for dp, dns, _fs in os.walk(wt):
        if ".git" in dns:
            dns.remove(".git")
        for d in list(dns):
            if d == "node_modules":
                found.append(os.path.join(dp, d))
                dns.remove(d)
    return found


def _rm_tree(p):
    if os.name == "nt":  # rmdir removes junctions (pnpm) without following them, and copes with long paths
        subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", "\\\\?\\" + os.path.abspath(p)], capture_output=True, timeout=900)
    else:
        shutil.rmtree(p, ignore_errors=True)


def clean_done_worktrees(root):
    """A ticket that is `done` has landed: its worktree only keeps files for reference, and its node_modules is hundreds of MB. Delete the
    node_modules folders (nothing else) of the worktree of every done ticket. At most every 10 minutes per project; never a worktree with a live worker."""
    base = Path(root)
    stamp = base / "job" / "node-modules-cleaned.json"
    try:
        if time.time() - stamp.stat().st_mtime < 600:
            return
    except OSError:
        pass
    try:
        done = {r["id"] for r in stage_mod().rows(root) if r["status"] == "done"}
        cleaned = json.loads(stamp.read_text(encoding="utf-8")) if stamp.is_file() else {}
    except Exception:
        done, cleaned = set(), {}
    cleaned = {k: v for k, v in cleaned.items() if k in done}  # a ticket that left `done` may install again and is cleaned again when it is done
    prefix = base.name + "-"
    for wt in _registered_worktrees(base):
        p = Path(wt)
        if p.resolve() == base.resolve():
            continue
        name = p.name[len(prefix):] if p.name.startswith(prefix) else p.name
        m = re.match(r"(\d{3})-", name)
        if not m or m.group(1) not in done or m.group(1) in cleaned or not p.is_dir():
            continue
        try:
            if time.time() - (p / "job" / "status.json").stat().st_mtime < 900:
                continue  # a heartbeat in the last 15 minutes: someone may still be working in it
        except OSError:
            pass
        freed = 0
        for nm in _find_node_modules(wt):
            _rm_tree(nm)
            freed += 1
        cleaned[m.group(1)] = {"worktree": str(p), "folders": freed, "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(json.dumps(cleaned, indent=1), encoding="utf-8")
    except OSError:
        pass


def make_worktree(base, slug):
    """the ticket has no worktree yet: create one on branch feat/<slug> next to the project folder (a Claude worker is told its worktree exists).
    The start point is the ticket's `Base branch:` (an origin branch) when it names one that exists, else the project's main."""
    base = Path(base)
    wt = ticket_wt(base, slug)
    git = lambda *a: subprocess.run(["git", "-C", str(base)] + list(a), capture_output=True, text=True, timeout=180)
    try:
        if wt.is_dir():
            return str(wt)
        wt.parent.mkdir(parents=True, exist_ok=True)
        git("fetch", "origin")
        # the project's local main is the owner's working copy and can be many commits behind what was merged since: start from the remote one
        start = "origin/main" if git("rev-parse", "--verify", "--quiet", "origin/main").returncode == 0 else "main"
        try:
            head = (base / "specs" / "tickets" / slug / "rd.md").read_text(encoding="utf-8", errors="replace")
            m = re.search(r"Base branch:\s*\*\*`?([A-Za-z0-9._/-]+)`?\*\*", head)
            bn = m.group(1).replace("origin/", "", 1) if m else ""
            if bn and git("rev-parse", "--verify", "--quiet", "origin/" + bn).returncode == 0:
                start = "origin/" + bn
        except OSError:
            pass
        if git("rev-parse", "--verify", "--quiet", "refs/heads/" + branch_of(base, slug)).returncode == 0:
            r = git("worktree", "add", str(wt), branch_of(base, slug))
        else:
            r = git("worktree", "add", "-b", branch_of(base, slug), str(wt), start)
        if r.returncode == 0:
            return str(wt)
    except Exception:
        pass
    return str(base)


def launch_claude(base, num, slug, prompt, env, log, flags, model):
    """a worker on Claude Code, headless, started in the ticket's own worktree (the project folder is added for the ticket files)"""
    import shutil
    claude = shutil.which("claude") or "claude"
    wt = worktree_of(base, slug) or make_worktree(base, slug)
    if not wt or not Path(wt).is_dir():  # preflight: a missing worktree folder crashed Popen (WinError 267) and wasted the whole launch; say it and let the ended-early check block the ticket
        print(base.name + ": ticket " + slug + ": its worktree folder is missing (" + str(wt) + "); no worker started", file=sys.stderr)
        return
    apply_permissions(base, num, wt)
    extra = (" You are Claude Code running this ticket headless. First read `.claude/agents/worker.md` in the project folder and follow its rules, EXCEPT: do not create a worktree. "
             "Your worktree already exists: " + wt.replace("\\", "/") + " on branch " + branch_of(base, slug) + " (it is your current folder): work only there, continue the existing work, never start over and never create another worktree or branch. "
             "The ticket files (rd.md, eval.md, mockup) and `job/` are in the project folder above; write results.md and results.json into the ticket folder there. "
             "Run the checks (format, lint, tests, build) yourself, fix what fails, commit on the branch, then stop. Never print or store credentials. "
             "Never start or summon any agent or subagent (no Agent/Task tool, no tester, no reviewer, no nested claude/opencode/agy run): run the eval.md checks yourself with Bash and only re-read your own git diff as a cheap self-review.")
    # a worker never starts a reviewer (Workov has its own review step) and, since wv-no-agents, no agent of any kind;
    # the agent tools and the review skills are denied
    # wv-no-agents: a worker starts NO agent at all (not even the tester): it runs eval.md itself and only does a cheap manual self-review
    deny = ",".join(["Agent", "Task", "Skill(simplify)", "Agent(reviewer)", "Agent(wv-reviewer)", "Agent(general-purpose)", "Agent(claude)", "Agent(worker)", "Agent(teammate)",
                     "Agent(router)", "Agent(merger)", "Agent(reproducer)", "Agent(watchdog)", "Agent(wv-planner)", "Agent(wv-designer)",
                     "Agent(impeccable-*)", "Skill(code-review)", "Skill(security-review)"])
    feed = Path(base) / "job" / "inbox"
    feed.mkdir(parents=True, exist_ok=True)
    pf = feed / (num + "-prompt.txt")
    pf.write_text(prompt + extra, encoding="utf-8")
    # the fleet recognises a live worker by "Build ticket NNN solo. Project folder ... Ticket folder path" on a process command line (wv-sessions.worker_procs):
    # the prompt now travels in a file, so the relay carries that marker
    _m = re.search(r"Build ticket \d{3} solo\. Project folder \(work only inside it\): .+?\. Ticket folder path", prompt)
    tag = _m.group(0) if _m else prompt[:300]
    cmd = [sys.executable, str(Path(__file__).with_name("wv-feed.py")), str(feed / (num + ".jsonl")), str(pf), "--tag", tag, "--",
           claude, "-p", "--model", model, "--permission-mode", "auto", "--output-format", "stream-json", "--verbose",
           "--input-format", "stream-json", "--add-dir", str(base), "--disallowedTools", deny, "--strict-mcp-config"]
    if os.name == "nt":  # a hidden console the children inherit; DETACHED_PROCESS would give claude and every command its own visible window
        flags = 0x08000000 | 0x00000200
    # cost: a worker session re-reads its whole context every turn, so its cost grows with the context (measured: 58% of worker spend was above 100k).
    # Claude Code only compacts near its own window (up to 1M), so the window is set here: 100k is the smallest it accepts. WV_WORKER_COMPACT overrides it.
    env = dict(env)
    env.setdefault("CLAUDE_CODE_AUTO_COMPACT_WINDOW", os.environ.get("WV_WORKER_COMPACT", "100000"))
    subprocess.Popen(cmd, cwd=wt, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags)


def agy_exe():
    """Antigravity CLI (agy), which replaced Gemini CLI for personal Google accounts: on PATH, else its own folder under ~/.gemini/bin"""
    import shutil
    return shutil.which("agy") or next((str(c) for c in [Path.home() / ".gemini" / "bin" / ("agy.exe" if os.name == "nt" else "agy")] if c.is_file()), "agy")


def launch_gemini(base, num, slug, prompt, env, log, flags, model):
    """a worker on Gemini through Antigravity CLI (your Google plan), headless and auto-approving, started in the ticket's own worktree"""
    wt = worktree_of(base, slug) or make_worktree(base, slug)
    extra = (" You are Antigravity CLI running this ticket headless. First read `.claude/agents/worker.md` in the project folder and follow its rules, EXCEPT: do not create a worktree. "
             "Your worktree already exists: " + wt.replace("\\", "/") + " on branch " + branch_of(base, slug) + " (it is your current folder): work only there, continue the existing work, never start over and never create another worktree or branch. "
             "The ticket files (rd.md, eval.md, mockup) and `job/` are in the project folder above; write results.md and results.json into the ticket folder there. "
             "Run the checks (format, lint, tests, build) yourself, fix what fails, commit on the branch, then stop. Never print or store credentials. "
             "Never start or summon any agent or subagent (no Agent/Task tool, no tester, no reviewer, no nested claude/opencode/agy run): run the eval.md checks yourself with Bash and only re-read your own git diff as a cheap self-review.")
    cmd = [agy_exe(), "--model", model, "--dangerously-skip-permissions", "--output-format", "stream-json", "--add-dir", str(base), "--print", prompt + extra]
    # agy runs its shell commands in child consoles: with DETACHED_PROCESS it has no console, so every command opens a visible window.
    # A hidden console (CREATE_NO_WINDOW) that the children inherit keeps them all out of sight.
    if os.name == "nt":
        flags = 0x08000000 | 0x00000200
    subprocess.Popen(cmd, cwd=wt, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags)


def codex_roots(base):
    """The folders outside its worktree a Codex worker may write: the project (ticket files, job/), its .git (Codex keeps .git read-only unless it
    is named itself, and commits of a worktree are stored there) and the package caches that exist, or an install inside the sandbox fails."""
    h = Path.home()
    caches = [h / "AppData/Local/pnpm/store", h / "AppData/Local/pnpm-cache", h / "AppData/Local/npm-cache", h / ".local/share/pnpm/store", h / "Library/pnpm/store",
              h / ".cache", h / ".npm", Path(Path(base).anchor or "/") / ".pnpm-store"]
    return [str(p) for p in [Path(base), Path(base) / ".git"] + caches if p.is_dir()]


def codex_command(base, wt, model):
    """`codex exec` for a worker: Codex's own sandbox stays on (it writes only its worktree and codex_roots), network on for installs and pushes."""
    cmd = [shutil.which("codex") or "codex", "exec", "--json", "--skip-git-repo-check", "-C", str(wt), "--sandbox", "workspace-write",
           "-c", "approval_policy=never", "-c", "sandbox_workspace_write.network_access=true", "-c", "agents.enabled=false"]
    for p in codex_roots(base):
        cmd += ["--add-dir", p]
    return cmd + (["-m", model] if model != "default" else [])


def codex_worktree(base, slug):
    """Only use a registered checkout of the ticket branch in this repository."""
    wt = worktree_of(base, slug)
    if not wt:
        # make_worktree can return the project itself or an unrelated existing directory.
        make_worktree(base, slug)
        wt = worktree_of(base, slug)
    if not wt:
        return None

    def rev_parse(folder, *args):
        return subprocess.run(["git", "-C", str(folder), "rev-parse", *args], capture_output=True,
                              text=True, check=True, timeout=30).stdout.splitlines()

    # A registered folder can be stale, replaced by another repository or on a different branch.
    path = Path(wt)
    try:
        if path.samefile(base):
            return None
        common, top, ref = rev_parse(path, "--git-common-dir", "--show-toplevel", "--symbolic-full-name", "HEAD")
        base_common, = rev_parse(base, "--git-common-dir")
        if path.samefile(top) and (path / common).samefile(Path(base) / base_common) and ref == "refs/heads/" + branch_of(base, slug):
            return wt
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def launch_codex(base, num, slug, prompt, env, log, flags, model):
    """a worker on Codex CLI (your ChatGPT plan), headless, started in the ticket's own worktree through the wv-codex.py relay"""
    wt = codex_worktree(base, slug)
    if not wt:
        print(f"{Path(base).name}: ticket {slug}: no separate Git worktree on {branch_of(base, slug)}. No worker started.", file=sys.stderr)
        return False
    reset_heartbeat(base, slug, wt)
    env["PWD"] = wt
    extra = (" You are Codex CLI running this ticket headless. First read `.claude/agents/worker.md` in the project folder and follow its rules, EXCEPT: do not create a worktree. "
             "Your worktree already exists: " + str(wt).replace("\\", "/") + " on branch " + branch_of(base, slug) + " (it is your current folder): work only there, continue the existing work, never start over and never create another worktree or branch. "
             "The ticket files (rd.md, eval.md, mockup) and `job/` are in the project folder above; write results.md and results.json into the ticket folder there. "
             "Run the checks (format, lint, tests, build) yourself, fix what fails, commit on the branch, then stop. Never print or store credentials. "
             "If the sandbox refuses a step, do not work around it: stop and report the exact refusal. "
             "Never start or summon any agent or subagent (no tester, no reviewer, no nested codex/claude/opencode/agy run): run the eval.md checks yourself in the shell and only re-read your own git diff as a cheap self-review.")
    feed = Path(base) / "job" / "inbox"
    feed.mkdir(parents=True, exist_ok=True)
    pf = feed / (num + "-prompt.txt")
    pf.write_text(prompt + extra, encoding="utf-8")
    m = re.search(r"Build ticket \d{3} solo\. Project folder \(work only inside it\): .+?\. Ticket folder path", prompt)
    cmd = [sys.executable, str(Path(__file__).with_name("wv-codex.py")), str(feed / (num + ".jsonl")), str(pf), "--tag", m.group(0) if m else prompt[:300], "--"] + codex_command(base, wt, model)
    if os.name == "nt":  # a hidden console the children inherit, as for the other CLIs
        flags = 0x08000000 | 0x00000200
    subprocess.Popen(cmd, cwd=wt, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags)
    return True


def needs_open(base, slug):
    """Open items of the ticket's `## Needs before building` section in rd.md (lines `- [ ] ...`): an account, an env variable, a browser flag, seeded data or a tool
    a check needs. The owner is told before the worker starts; `- [x]` lines are provided/approved. No section, no gate."""
    try:
        rd = (Path(base) / "specs" / "tickets" / slug / "rd.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    m = re.search(r"^## Needs before building[^\n]*\n([\s\S]*?)(?=^## |\Z)", rd, re.M)
    if not m:
        return []
    return [re.sub(r"^\s*-\s*\[ \]\s*", "", ln).strip() for ln in m.group(1).splitlines() if re.match(r"^\s*-\s*\[ \]", ln)]


def apply_permissions(base, num, wt):
    """Owner-approved permissions of one ticket: job/approved-permissions/<NNN>.json {"allow": ["Bash(...)", ...]} is written by the owner (or on the owner's
    word), never by a worker. They go into the ticket worktree's git-ignored .claude/settings.local.json so the classifier lets exactly those commands through.
    Only Bash(...) / Read(...) / Edit(...) patterns; anything else, or a bare tool name like Bash, is ignored."""
    try:
        src = Path(base) / "job" / "approved-permissions" / (num + ".json")
        if not src.is_file() or not wt:
            return
        want = [a for a in (json.loads(src.read_text(encoding="utf-8")).get("allow") or []) if isinstance(a, str) and re.fullmatch(r"(Bash|Read|Edit)\(.+\)", a) and "*" not in a and not re.search(r"\b(rm|sudo|curl|wget|chmod|mkfs|dd)\b", a)]  # exact commands only: no wildcards, no destructive or network verbs
        if not want:
            return
        p = Path(wt) / ".claude" / "settings.local.json"
        cur = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        allow = cur.setdefault("permissions", {}).setdefault("allow", [])
        new = [a for a in want if a not in allow]
        if new:
            allow.extend(new)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(cur, indent=2), encoding="utf-8")
            print("ticket " + num + ": applied " + str(len(new)) + " owner-approved permission(s) in its worktree")
    except Exception:
        pass


def reset_heartbeat(base, slug, wt=None):
    """A new run starts: the previous run's heartbeat in the ticket's worktree (job/status.json) may still say `blocked` or `done`. The router reads it, finds the
    ticket 'blocked awaiting the owner' and flips the board row while the new worker is working, and the reap then stops that worker. Stamp it as building, now."""
    try:
        wt = wt or worktree_of(base, slug)
        if not wt:
            return
        p = Path(wt) / "job" / "status.json"
        d = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        if isinstance(d, dict) and str(d.get("phase", "")).lower() in ("blocked", "done", "waiting-user", "failed", "awaiting-user"):
            d.update({"phase": "building", "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "note": "a new run started: the previous heartbeat was cleared"})
            p.write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    except Exception:
        pass


def needs_hold(root, num, slug):
    """True while the ticket must not start: open needs the owner has not answered. Raises the question once, as a card action."""
    items = needs_open(root, slug)
    mod = stage_mod()
    sf = mod.load_sf(root, num)
    if not items or sf.get("needsOk"):
        return False
    if (sf.get("ask") or {}).get("kind") != "needs":
        mod._ask(root, num, "needs", "Before this ticket starts building, its checks need: " + "; ".join(items) + ". Provide or approve them, then press Start.",
                 [{"op": "needs_ok", "label": "Provided / approved: start", "primary": True}])
        print(Path(root).name + ": ticket " + slug + " held: " + str(len(items)) + " need(s) wait for the owner")
    return True


def launch(root, name, num, slug, dry):
    base = Path(root)
    res = settings_for(base, slug, hub_cfg())  # resolved once, when the worker starts
    cfg = res["effective"]
    conc = cfg.get("concurrency", {}) or {}
    sp = base / "job" / "router-state.json"
    state = ws.read_json(sp)
    ledger = [e for e in state.get("dispatched", []) or [] if isinstance(e, dict)]
    used = {int(e["port"]) for e in ledger if isinstance(e.get("port"), int) and not str(e.get("ticket", "")).startswith(num)}
    b = int(conc.get("workerBasePort") or 3101)
    slot = next(n for n in range(1, 50) if b + n - 1 not in used)
    port, account = b + slot - 1, "t%03d" % slot
    turns = int(((cfg.get("budget") or {}).get("maxTurns")) or 300)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    root_fwd = str(base).replace("\\", "/")
    prompt = ("Build ticket " + num + " solo. Project folder (work only inside it): " + root_fwd + ". Ticket folder path: specs/tickets/" + slug +
              ". Assigned dev server port: " + str(port) + ". Assigned test account: " + account + ". maxTurns: " + str(turns) +
              ". Follow your worker instructions end to end in your own git worktree, write results.md and results.json, then stop. "
              "Never remove a worktree or delete files outside your own worktree. "
              "Before you finish, run `python ~/.wv-bin/wv-mrcheck.py specs/tickets/" + slug + "` from the project folder: delivery/mr.md must print `MR OK` "
              "(Summary max 3 bullets, Implementation max 5, Notes max 4, every line max 160 characters, max 30 lines outside Screenshots; every screenshot in delivery/screens/ embedded as ![caption](screens/NN-name.png)); "
              "otherwise the PR cannot be opened. Shorten it until it does.")
    # a worker once waited most of an hour on a browser check that never returned: its server had hit the default background time limit and Playwright hung on close
    prompt += (" LONG COMMANDS, not optional: start the dev or production server in the background with a timeout of at least 7200000 ms and check it still answers "
               "before each browser run. Run every browser, screenshot or scan script as `timeout 900 node <script>` so it can never wait forever. A script you write "
               "prints one line per page as it goes, gives waitUntil networkidle a timeout fallback, closes the browser with a 15 s Promise.race and ends with "
               "process.exit(). Never end your turn to wait on a command that has no time limit.")
    # an instruction the owner (or the owner's assistant) wrote for this run goes into the prompt itself: a worker that sees a clean tree and a
    # finished-looking commit stops without opening any ticket file, so a note left in the ticket folder is never read
    brief = base / "job" / "briefs" / (num + "-worker.md")
    if brief.is_file():
        try:
            note = " ".join(brief.read_text(encoding="utf-8", errors="replace").split())[:3500]
            prompt += (" OWNER INSTRUCTION FOR THIS RUN, which comes first: the ticket is NOT finished, so do not stop at 'already built' or 'nothing new'. "
                       "Do exactly this, then commit on the ticket's branch: " + note)
        except OSError:
            pass
    elif any(str(e.get("ticket", "")).startswith(num) for e in ledger):
        # a re-run after an earlier stop: the old results.md says "blocked", and a worker that trusts it exits in seconds without trying (017 did)
        prompt += (" THIS IS A RE-RUN after an earlier stop. Read user-decision.md in the ticket folder for the owner's latest answer, then actually attempt "
                   "the steps that were blocked or skipped before: do not conclude from the old results.md or an earlier denial that nothing can be done. "
                   "If something is denied again, stop and report the exact denial text.")
    # review findings the owner sent back with Fix live in rd.md as an addendum; an owner brief or a re-run note must not push them aside (025 shipped a re-run that ignored all 5)
    try:
        if "## Addendum: review findings" in (base / "specs" / "tickets" / slug / "rd.md").read_text(encoding="utf-8", errors="replace"):
            prompt += (" ALSO, and not optional: the end of rd.md has an 'Addendum: review findings' section. Fix EVERY numbered finding in it that is not already fixed on the branch (check git log), "
                       "each with a test that would have caught it, one commit per fix, and log each under ## Deviations in rd.md. Any instruction above does not replace this.")
    except OSError:
        pass
    runtime, cmodel = runtime_of(res)
    print(name + ": starting the worker of " + slug + " (port " + str(port) + ", " + account + (", on " + runtime.capitalize() + " " + cmodel if runtime != "opencode" else "") + ")")
    if dry:
        return True
    if runtime != "codex":  # Codex clears only the heartbeat of its verified worktree.
        reset_heartbeat(base, slug)
    opencode = find_opencode()
    prev = next((e for e in ledger if str(e.get("ticket", "")).startswith(num)), None)
    if prev and prev.get("model") and died_of_rate_limit(base, num):
        mark_cooling(prev["model"])
    model = pinned_model(res) or choose_model(res["effective"])
    env = dict(os.environ)
    # the test account for signed-in browser checks (E2E_EMAIL / E2E_PASSWORD): read from the Windows user environment at every launch, so a
    # changed account reaches the next worker without restarting the dashboard that started this process
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                for n in ("E2E_EMAIL", "E2E_PASSWORD"):
                    try:
                        env[n] = str(winreg.QueryValueEx(k, n)[0])
                    except OSError:
                        pass
        except Exception:
            pass
    wvbin = str(Path.home() / ".wv-bin")
    env["PATH"] = wvbin + os.pathsep + env.get("PATH", "")
    env["BASH_ENV"] = wvbin.replace("\\", "/") + "/wv-bashenv.sh"
    env["WV_APPROVALS"] = "auto"
    over = agent_model_overrides(res)  # a project's or ticket's own models for the subagents, applied to this worker's OpenCode only
    if over and runtime == "opencode":
        try:
            inline = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
        except ValueError:
            inline = {}
        inline.setdefault("agent", {}).update(over)
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(inline)
    if runtime == "opencode":  # wv-no-agents: the worker agent may not use the task tool (no subagents), whatever its agent file says
        try:
            inline = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
        except ValueError:
            inline = {}
        inline.setdefault("agent", {}).setdefault("worker", {}).setdefault("permission", {})["task"] = "deny"
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(inline)
    # a private opencode server (`--standalone`) takes the session directory from PWD, and this process inherits the hub loop shell's
    # PWD: the worker would be recorded under the hub folder, not seen as running by the next cycle, and launched again every few minutes
    env["PWD"] = str(base).replace("\\", "/")
    logdir = base / "job" / "logs"
    logdir.mkdir(parents=True, exist_ok=True)
    flags = (0x08000000 | 0x00000200) if os.name == "nt" else 0
    with open(logdir / (num + "-worker-run.log"), "ab") as log:
        if runtime == "claude":
            launch_claude(base, num, slug, prompt, env, log, flags, cmodel)
            model = "claude/" + cmodel
        elif runtime == "gemini":
            launch_gemini(base, num, slug, prompt, env, log, flags, cmodel)
            model = "gemini/" + cmodel
        elif runtime == "codex":
            if not launch_codex(base, num, slug, prompt, env, log, flags, cmodel):
                return False
            model = "codex/" + cmodel
        else:
            subprocess.Popen([opencode, "run", *service_args(opencode), *(["-m", model] if model else []), "--auto", "--agent", "worker", "--title", "Worker for ticket " + num + " " + slug.split("-", 1)[-1].replace("-", " "), prompt],
                             cwd=str(base), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags)
    if brief.is_file():  # used once: a later run is not told to redo it
        try:
            brief.replace(brief.with_name(num + "-worker." + datetime.now().strftime("%H%M%S") + ".used.md"))
        except OSError:
            pass
    ent = next((e for e in ledger if str(e.get("ticket", "")).startswith(num)), None)
    if ent is None:
        ent = {"ticket": slug, "agentId": "", "port": port, "account": account, "attempt": 1, "retriesUsed": 0, "maxRetries": 2,
               "budget": {"usd": 3.0, "turns": turns, "turnsUsed": 0, "estCostUsd": 0.0}, "branch": "feat/" + slug, "lastDeath": None}
        ledger.append(ent)
    ent["lastPhase"], ent["lastPhaseAt"] = "building", now
    ent["settings"] = ledger_settings(res, runtime, model)
    if model:
        ent["model"] = model
    state["dispatched"] = ledger
    state.setdefault("budgetSince", {}).setdefault(num, now)
    state["updatedAt"] = now
    st.write_atomic(sp, json.dumps(state, indent=2) + chr(10))
    st.set_board(root, num, "in-progress")
    return True


def _lock():
    """one dispatch run at a time on the machine: the router loop and the dashboard tick both run this; a stale lock (>120 s) is taken over"""
    lk = Path.home() / ".workov" / "dispatch.lock"
    lk.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(lk), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return lk
        except FileExistsError:
            try:
                if time.time() - lk.stat().st_mtime > 120:
                    lk.unlink()
                    continue
            except OSError:
                pass
            return None
    return None


def main():
    if "--dry" not in sys.argv:
        lk = _lock()
        if lk is None:
            return 0
        try:
            return _main()
        finally:
            try:
                lk.unlink()
            except OSError:
                pass
    return _main()


def committed_since(base, slug, started):
    """True when the ticket's branch got a commit after this run started: a fix round that commits its work but does not rewrite results.json
    is still progress, not a worker that ended with nothing"""
    if not started:
        return False
    try:
        out = subprocess.run(["git", "-C", str(base), "log", "-1", "--format=%ct", branch_of(base, slug)], capture_output=True, text=True, timeout=30).stdout.strip()
        return bool(out) and int(out) > started
    except Exception:
        return False


def run_started_at(sf):
    """epoch seconds when the ticket last entered building (the start of the run now ending); 0 when unknown"""
    started = 0.0
    for h in reversed(sf.get("history") or []):
        if h.get("status") in ("in-progress", "ready"):
            try:
                started = datetime.strptime(str(h.get("at"))[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                pass
        else:
            break
    return started


def sync_worker_files(base, slug):
    """A worker writes results.md, results.json and evidence/ in its own worktree (and commits them on its branch); the dashboard drawer and the
    delivery gate read the project's ticket folder. Copy what is new or newer, never anything else (rd.md, eval.md, user-decision.md stay as the owner left them)."""
    src = ticket_wt(base, slug) / "specs" / "tickets" / slug
    dst = base / "specs" / "tickets" / slug
    if not src.is_dir() or not dst.parent.is_dir():
        return
    pairs = [(src / n, dst / n) for n in ("results.md", "results.json")]
    for sub in ("evidence", "delivery"):
        if (src / sub).is_dir():
            pairs += [(f, dst / sub / f.relative_to(src / sub)) for f in (src / sub).rglob("*") if f.is_file()]
    for a, b in pairs:
        try:
            if a.is_file() and (not b.is_file() or a.stat().st_mtime > b.stat().st_mtime):
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(a, b)
        except OSError:
            pass


def worker_finished(root):
    """A worker that ended after writing its results.json leaves its ticket `in-progress`: only the router moved it to review, and the router
    is slow or hangs, so a finished ticket sat there (and was relaunched with 'already built'). The dispatcher now does it: the ticket has no live
    worker for 3 minutes and a results.json written after the ticket last entered building (project or worktree) -> in-review, as the stage engine's
    worker_done event does."""
    base = Path(root)
    live = ws.worker_procs()
    if live is None:
        return
    state = ws.read_json(base / "job" / "router-state.json")
    board = ws.board_status(root)
    mod = stage_mod()
    for e in state.get("dispatched", []) or []:
        if not isinstance(e, dict):
            continue
        slug = str(e.get("ticket", "")); num = slug[:3]
        if board.get(num) != "in-progress" or (ws.norm(root), num) in live:
            continue
        sf = mod.load_sf(root, num)
        if sf.get("ask"):
            continue  # waiting for an answer: not finished
        started = run_started_at(sf)
        try:
            at = datetime.strptime(str(e.get("lastPhaseAt")), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
        if at > time.time() + 60:
            at = started  # the router model wrote a made-up future time into the ledger: it would hold the ticket in building for hours
        if time.time() - at < 180 or not started:
            continue
        found = [Path(x) for x in glob.glob(str(ticket_wt(base, slug) / "specs" / "tickets" / slug / "results.json")) + [str(base / "specs" / "tickets" / slug / "results.json")] if Path(x).is_file()]
        if not any(x.stat().st_mtime > started for x in found) and not committed_since(base, slug, started):
            continue
        sync_worker_files(base, slug)  # the drawer reads the project's ticket folder: bring the worker's results and evidence there first
        code, body = mod.event(root, num, "worker_done")
        if code == 200:
            e["lastPhase"] = "in-review"
            mod.write_atomic(base / "job" / "router-state.json", json.dumps(state, indent=2) + "\n")
            print(base.name + ": ticket " + slug + " finished: moved to review")


def stage_mod():
    if not _STAGE:
        sp = importlib.util.spec_from_file_location("wv_stage_mock", HERE / "wv-stage.py")
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        _STAGE.append(mod)
    return _STAGE[0]


def claude_worker_ended_early(root):
    """A Claude worker that ended without building (it stops on a missing worktree, a missing tool or a refusal) leaves its ticket
    `in-progress` with nobody working on it, and nothing says so. Such a ticket becomes `blocked` with the worker's last words as the question.
    Only for a ledger entry that started on Claude, has no live process for 3 minutes, and left no results.json (project or worktree)."""
    base = Path(root)
    live = ws.worker_procs()
    if live is None:
        return
    state = ws.read_json(base / "job" / "router-state.json")
    board = ws.board_status(root)
    for e in state.get("dispatched", []) or []:
        if not isinstance(e, dict) or not str(e.get("model", "")).startswith(("claude/", "gemini/", "codex/")):
            continue
        who = {"gemini": "Gemini", "codex": "Codex"}.get(str(e["model"]).split("/")[0], "Claude")
        slug = str(e.get("ticket", "")); num = slug[:3]
        if board.get(num) != "in-progress" or (ws.norm(root), num) in live:
            continue
        try:
            at = datetime.strptime(str(e.get("lastPhaseAt")), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
        if at > time.time() + 60:
            at = run_started_at(stage_mod().load_sf(root, num)) or 0  # a made-up future time in the ledger must not hide a dead worker
        if time.time() - at < 180:
            continue
        # a results.json from BEFORE this run does not count: a worker that exits saying "already built" leaves the old one, and its ticket would sit
        # in-progress forever (worker_finished moves it to review only for a results.json written by this run)
        mod = stage_mod()
        sf = mod.load_sf(root, num)
        if sf.get("ask"):
            continue
        started = run_started_at(sf)
        found = [Path(x) for x in glob.glob(str(ticket_wt(base, slug) / "specs" / "tickets" / slug / "results.json")) + [str(base / "specs" / "tickets" / slug / "results.json")] if Path(x).is_file()]
        if any(x.stat().st_mtime > started for x in found) or committed_since(base, slug, started):
            continue  # it wrote results or committed: that is progress, worker_finished moves the ticket on
        last = ""
        try:
            for ln in (base / "job" / "logs" / (num + "-worker-run.log")).read_text(encoding="utf-8", errors="replace").splitlines():
                if ln.startswith("{"):
                    ev = json.loads(ln)
                    if ev.get("event") == "result" and str((ev.get("result") or {}).get("response") or "").strip():
                        last = str(ev["result"]["response"]).strip()
                    item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
                    if ev.get("type") == "item.completed" and item.get("type") == "agent_message" and str(item.get("text") or "").strip():
                        last = str(item["text"]).strip()
                    if ev.get("type") in ("turn.failed", "error"):  # Codex: a plan limit, a missing sign-in or a crash
                        err = ev.get("error") if isinstance(ev.get("error"), dict) else ev
                        last = str(err.get("message") or "").strip() or last
                    if ev.get("type") == "assistant":
                        for b in (ev.get("message") or {}).get("content") or []:
                            if b.get("type") == "text" and b.get("text", "").strip():
                                last = b["text"].strip()
        except Exception:
            pass
        try:
            sp = importlib.util.spec_from_file_location("wv_stage_d", HERE / "wv-stage.py")
            st = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(st)
            st.set_status(root, num, "blocked", stage="building", ask={"kind": "worker-ended", "text": "The " + who + " worker ended without a result: " + (last[:400] or "no message in its log") + " Answer to retry it, or fix what it needs.", "choices": [], "at": st.now()})
            print(Path(root).name + ": ticket " + slug + " blocked: its " + who + " worker ended without a result")
        except Exception as ex:
            print("could not block " + slug + ": " + str(ex))


def _main():
    dry = "--dry" in sys.argv
    conc = hub_cfg().get("concurrency", {}) or {}
    cap = ws.pool_cap()
    free = cap - ws.slots_used()
    for name, root in ws.fleets():
        try:
            worker_finished(root)
        except Exception as ex:
            print("finished check failed: " + str(ex))
        try:
            clean_done_worktrees(root)
        except Exception as ex:
            print("node_modules cleanup failed: " + str(ex))
        try:
            claude_worker_ended_early(root)
        except Exception as ex:
            print("early-exit check failed: " + str(ex))
    if free <= 0:
        return 0
    for name, root in ws.fleets():
        base = Path(root)
        if (base / "job" / "fleet-off").exists() or free <= 0:
            continue
        if str(ws.read_json(base / "job" / "swarm-state.json").get("status", "")).lower() in ("degraded", "paused"):
            continue
        for num, slug in due(root, free):
            if not dry and needs_hold(root, num, slug):
                continue  # the owner is asked first; the worker starts after the answer
            if not dry:
                _drop_proc_caches()
                if ws.pool_cap() - ws.slots_used() <= 0:
                    return 0  # a worker started since `free` was computed: the limit is full, start nothing
            if not launch(root, name, num, slug, dry):
                continue
            free -= 1
            if not dry:
                _wait_visible(root, num)
    return 0


def _drop_proc_caches():
    # the worker and helper process lists are shared through 5 s temp-file caches: drop them so a slot check sees a worker started a moment ago
    t = Path(os.environ.get("TEMP") or os.environ.get("TMP") or str(Path.home()))
    for n in ("wv-worker-procs.json", "wv-helper-jobs.json"):
        try:
            (t / n).unlink()
        except OSError:
            pass
    try:
        ws._PROCS["val"] = None
    except Exception:
        pass


def _wait_visible(root, num, seconds=40):
    # hold the dispatch lock until the new worker shows in the process list, so the next pass counts it (a race let 3 workers run under a limit of 2)
    end = time.time() + seconds
    while time.time() < end:
        _drop_proc_caches()
        try:
            if (ws.norm(root), num) in (ws.worker_procs() or set()):
                return
        except Exception:
            return
        time.sleep(2)


if __name__ == "__main__":
    sys.exit(main())
