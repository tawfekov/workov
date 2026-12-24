#!/usr/bin/env python3
"""wv-plan.py [--dry] [--status]

Writes the specs of tickets that are `specifying` but have no writer. A ticket created from a brief (job/briefs/NNN.md) is only a
stub until its writer (.claude/scripts/plan.cjs) runs; nothing used to start that writer, so the ticket looked "being written" for
ever. This starts the writers, zero tokens until a writer actually runs, in ticket order. Writers share the one agent limit
(concurrency.maxParallelWorkers) with workers, designers and reviewers: a writer starts only into a free slot.
--status prints, per ticket, what the dashboard shows: writing | waiting for a slot | needs you."""
import json
import os
import re
import subprocess
import sys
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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import importlib.util
_s = importlib.util.spec_from_file_location("wv_sessions", HERE / "wv-sessions.py")
ws = importlib.util.module_from_spec(_s)
_s.loader.exec_module(ws)


def procs():
    """the running plan.cjs processes; None when they cannot be listed (then nothing may be started: it could be a second writer)"""
    if os.name != "nt":
        lines = ws.posix_cmds()
        return None if lines is None else [{"CommandLine": x} for x in lines if "plan.cjs" in x]
    cmd = "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'plan.cjs' } | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"
    try:
        d = json.loads(subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=60).stdout)
    except Exception:
        return None  # this very query names plan.cjs, so an empty answer is a failure too
    return d if isinstance(d, list) else [d]


def cap():
    hub = ws.read_json(Path.home() / ".workov" / "hub.json").get("root", "")
    c = ws.read_json(Path(hub) / "specs" / "worker-fleet.config.json").get("concurrency", {}) if hub else {}
    try:
        return max(1, int(c.get("maxParallelWorkers", 1)))
    except (TypeError, ValueError):
        return 1


def tickets(root):
    base = Path(root)
    board = ws.board_status(root)
    out = []
    for d in sorted((base / "specs" / "tickets").glob("[0-9][0-9][0-9]-*")):
        num = d.name[:3]
        if board.get(num) != "specifying":
            continue
        brief = base / "job" / "briefs" / (num + ".md")
        hb = ws.read_json(base / "job" / ("status-writer-" + num + ".json"))
        rd = d / "rd.md"
        size = rd.stat().st_size if rd.is_file() else 0
        out.append({"num": num, "slug": d.name, "brief": brief if brief.is_file() else None, "phase": str(hb.get("phase", "")), "size": size,
                    "hb": bool(hb), "note": str(hb.get("note", "")), "root": root})
    return out


MAX_TRIES = 3


def tries_file(t):
    return Path(t["root"]) / "job" / ("plan-" + t["num"] + ".tries")


def tries(t):
    """how often this brief was started; a brief written later starts the count again"""
    f = tries_file(t)
    try:
        if t["brief"] and t["brief"].stat().st_mtime > f.stat().st_mtime:
            return 0
        return int(f.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return 0


def state_of(t, running):
    if (t["root"], t["num"]) in running:
        return "writing"
    if t["hb"] and t["phase"] in ("done", "waiting-user"):
        # a question is the owner's whatever is written so far; a writer that broke off early is started again, but not for ever
        broke = t["phase"] == "done" or t["note"].startswith(("planner stopped", "planner ended without"))
        if t["size"] > 1500 or not broke or (tries(t) >= MAX_TRIES and not limit_text(t["root"], t["num"])):
            return "needs you"
    return "waiting for a slot" if t["brief"] else "no brief"


def limit_text(root, num):
    """the writer's last run ended on the Claude plan's usage limit"""
    log = Path(root) / 'job' / 'logs' / (num + '-planner.log')
    try:
        tail = log.read_text(encoding='utf-8', errors='replace')[-3000:]
    except OSError:
        return False
    return 'hit your' in tail and 'limit' in tail


def limit_hit(root, num):
    """... and that is recent: do not start it again before the reset (it would die at once)"""
    import time
    log = Path(root) / 'job' / 'logs' / (num + '-planner.log')
    return limit_text(root, num) and time.time() - log.stat().st_mtime < 5 * 3600


def resume_with_answer(root, t, dry):
    """A planner that ended `waiting-user` asked the owner something. The owner answers in the dashboard (it writes the ticket's
    user-decision.md); an answer newer than the writer's heartbeat is written to job/briefs/NNN-answers.md and the planner is resumed with it
    (plan.cjs --resume <session> --answer <file>). Returns True when it started the planner."""
    base = Path(root)
    dec = base / "specs" / "tickets" / t["slug"] / "user-decision.md"
    hbf = base / "job" / ("status-writer-" + t["num"] + ".json")
    if not dec.is_file() or not hbf.is_file() or dec.stat().st_mtime <= hbf.stat().st_mtime:
        return False
    log = base / "job" / "logs" / (t["num"] + "-planner.log")
    try:
        ids = re.findall(r"--resume ([0-9a-f-]{36})", log.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return False
    if not ids:
        return False
    text = dec.read_text(encoding="utf-8", errors="replace").split("## Instructions", 1)[-1].strip()
    print(base.name + ": resuming the writer of " + t["slug"] + " with the owner's answer")
    if dry:
        return True
    ans = base / "job" / "briefs" / (t["num"] + "-answers.md")
    ans.write_text("The owner's answer to your open questions (from the dashboard):" + chr(10) * 2 + text + chr(10), encoding="utf-8")
    out = open(base / "job" / ("plan-" + t["num"] + ".out"), "a", encoding="utf-8")
    flags = (0x08000000 | 0x00000200) if os.name == "nt" else 0
    subprocess.Popen(["node", ".claude/scripts/plan.cjs", t["slug"], "--resume", ids[-1], "--answer", str(ans.relative_to(base)).replace(chr(92), "/")], cwd=root,
                     stdout=out, stderr=out, stdin=subprocess.DEVNULL, creationflags=flags)
    _wait_visible(t["num"])
    return True


def _main():
    dry = "--dry" in sys.argv
    items = ws.fleets()
    plist = procs()
    if plist is None:
        print("the running programs cannot be listed: no writer is started")
        return 0
    live_writers = []
    for p in plist:
        m = re.search(r"plan\.cjs\s+(\d{3})-", (p.get("CommandLine") or "").replace("\\", "/"))
        if m:
            live_writers.append(m.group(1))
    # a running writer counts however quiet it is (a slow model writes nothing for minutes). The command line does not name the project, so
    # the same ticket number in two projects waits for the other one: late, but never two writers in one session
    running = set()
    for name, root in items:
        for t in tickets(root):
            if t["num"] in live_writers:
                running.add((root, t["num"]))
    status = "--status" in sys.argv
    # planning shares the one agent limit with building, designing and review (concurrency.maxParallelWorkers, default 4)
    free = ws.pool_cap() - ws.slots_used()
    for name, root in items:
        if (Path(root) / "job" / "fleet-off").exists() and not status:
            continue  # a switched-off project starts nothing
        paused = ws.paused_nums(root)
        for t in tickets(root):
            if t["num"] in paused and not status:
                continue
            st = state_of(t, running)
            if st == 'waiting for a slot' and limit_hit(root, t['num']):
                continue
            if status:
                print(name, t["num"], st)
                continue
            if st == "needs you" and t["phase"] == "waiting-user" and free > 0 and resume_with_answer(root, t, dry):
                free -= 1  # the owner answered on the dashboard: the planner continues with the answer
                continue
            if st != "waiting for a slot" or free <= 0:
                continue
            print(name + ": starting the writer of " + t["slug"])
            free -= 1
            if dry:
                continue
            tries_file(t).write_text(str(tries(t) + 1), encoding="utf-8")
            log = open(Path(root) / "job" / ("plan-" + t["num"] + ".out"), "a", encoding="utf-8")
            flags = (0x08000000 | 0x00000200) if os.name == "nt" else 0
            subprocess.Popen(["node", ".claude/scripts/plan.cjs", t["slug"], str(t["brief"].relative_to(root)).replace("\\", "/")], cwd=root, stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, creationflags=flags)
            _wait_visible(t["num"])
    return 0


def _drop_caches():
    # the helper-job list is cached 5 s; drop it so a slot check sees a writer started a moment ago
    import tempfile
    t = Path(os.environ.get("TEMP") or os.environ.get("TMP") or tempfile.gettempdir())
    for n in ("wv-helper-jobs.json", "wv-worker-procs.json"):
        try:
            (t / n).unlink()
        except OSError:
            pass


def _wait_visible(num, seconds=40):
    # hold the plan lock until the new writer shows in the process list, so the next pass (the router loop and the dashboard both run
    # this script) counts it: without this two passes each saw 2 free slots and started 4 writers under a limit of 2
    import time
    end = time.time() + seconds
    while time.time() < end:
        _drop_caches()
        try:
            if any(n == num for _, n in ws.helper_jobs()):
                return
        except Exception:
            return
        time.sleep(2)


def main():
    """one pass at a time across every caller (router loop, dashboard autostart): a lock file, stale after 3 minutes"""
    import time
    lock = Path(_wv_loc("root")) / "wv-plan.lock"
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime > 180:
            lock.unlink()
    except OSError:
        pass
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return 0  # another pass is running now: it will do the work
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return _main()
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
