#!/usr/bin/env python3
"""wv-plan.py [--dry] [--status]

Writes the specs of tickets that are `specifying` but have no writer. A ticket created from a brief (job/briefs/NNN.md) is only a
stub until its writer (.claude/scripts/plan.cjs) runs; nothing used to start that writer, so the ticket looked "being written" for
ever. This starts the writers, zero tokens until a writer actually runs, in ticket order. Writers share the one agent limit
(concurrency.maxParallelWorkers) with workers, designers and reviewers: a writer starts only into a free slot.
--status prints, per ticket, what the dashboard shows: writing | waiting for a slot | needs you | no brief."""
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


def procs(root):
    """Use the same project-aware process inventory as slot reservation. Unknown means do not start."""
    jobs = ws.helper_jobs(root)
    return {num for role, num in jobs if role == "plan"} if ws.HELPERS_KNOWN else None


def pico_request(rd, num):
    """Only recover the original Pico stub, never arbitrary content from another ticket or section."""
    try:
        if rd.is_symlink() or rd.stat().st_size > 32768:
            return ""
        text = rd.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return ""
    match = re.match(r"# " + re.escape(num) + r": [^\n]+\n\n\*\*Status:\*\* (?:draft|specifying)\n"
                     r"\*\*Mode:\*\* solo\n\n## What the owner asked for\n(.*?)(?=^#{1,2} |\Z)", text, re.S | re.M)
    return match[1].strip() if match else ""


def tickets(root):
    base = Path(root)
    board = ws.board_status(root)
    out = []
    folders = {}
    for d in (base / "specs" / "tickets").glob("[0-9]*-*"):
        num = d.name.partition("-")[0]
        if board.get(num) == "specifying" and d.is_dir():
            folders.setdefault(num, []).append(d)
    for num in sorted(folders, key=int):
        if len(folders[num]) != 1:  # an ambiguous ID must never launch two writers into the same files
            continue
        d = folders[num][0]
        if d.is_symlink() or not re.fullmatch(r"[0-9]{3,}-[a-z0-9-]+", d.name):
            continue
        brief = base / "job" / "briefs" / (num + ".md")
        hb = ws.read_json(base / "job" / ("status-writer-" + num + ".json"))
        rd = d / "rd.md"
        size = rd.stat().st_size if rd.is_file() else 0
        request = pico_request(rd, num) if size and not brief.exists() else ""
        out.append({"num": num, "slug": d.name, "brief": brief if brief.is_file() or request else None, "request": request,
                    "phase": str(hb.get("phase", "")), "size": size, "hb": bool(hb), "note": str(hb.get("note", "")), "root": root})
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


def owner_answer(root, t):
    """Only resume a completed invocation when an answer is newer than its waiting heartbeat."""
    base = Path(root)
    dec = base / "specs" / "tickets" / t["slug"] / "user-decision.md"
    hbf = base / "job" / ("status-writer-" + t["num"] + ".json")
    log = base / "job" / "logs" / (t["num"] + "-planner.log")
    try:
        if dec.stat().st_mtime <= hbf.stat().st_mtime:
            return None
        tail = log.read_text(encoding="utf-8", errors="replace")
        session = re.search(r"--resume ([0-9A-Fa-f-]{36}|ses_[A-Za-z0-9_-]+)\s*\Z", tail)
        if session:
            text = dec.read_text(encoding="utf-8-sig", errors="replace").split("## Instructions", 1)[-1].strip()
            if text:
                return session[1], text
    except OSError:
        pass
    return None


def start_writer(root, t, answer):
    base = Path(root)
    num = t["num"]
    with ws.agent_slot(root, "plan", num) as available:
        if not available:
            return False
        command = ["node", str(base.resolve() / ".claude/scripts/plan.cjs"), t["slug"]]
        if answer:
            session, text = answer
            ans = base / "job" / "briefs" / (num + "-answers.md")
            ans.parent.mkdir(parents=True, exist_ok=True)
            ans.write_text("The owner's answer to your open questions (from the dashboard):\n\n" + text + "\n", encoding="utf-8")
            command.extend(["--resume", session, "--answer", ans.relative_to(base).as_posix()])
        else:
            brief = t["brief"]
            if t["request"]:
                brief.parent.mkdir(parents=True, exist_ok=True)
                # If an owner supplied a brief since the scan, leave it intact and rescan next pass.
                with brief.open("x", encoding="utf-8") as f:
                    f.write(t["request"] + "\n")
            tries_file(t).write_text(str(tries(t) + 1), encoding="utf-8")
            command.append(brief.relative_to(base).as_posix())
        flags = (0x08000000 | 0x00000200) if os.name == "nt" else 0
        with (base / "job" / ("plan-" + num + ".out")).open("a", encoding="utf-8") as log:
            subprocess.Popen(command, cwd=root, stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=flags)
        return True


def _main():
    dry = "--dry" in sys.argv
    status = "--status" in sys.argv
    free = None
    for name, root in ws.fleets():
        if (Path(root) / "job" / "fleet-off").exists() and not status:
            continue
        live = procs(root)
        if live is None:
            print("the running programs cannot be listed: no writer is started")
            return 0
        if free is None and not status:
            try:
                free = ws.pool_cap() - ws.slots_used()
            except RuntimeError as err:
                print(err)
                return 0
        running = {(root, num) for num in live}
        paused = ws.paused_nums(root)
        for t in tickets(root):
            if t["num"] in paused and not status:
                continue
            st = state_of(t, running)
            if status:
                print(name, t["num"], st)
                continue
            if free <= 0:
                break
            answer = owner_answer(root, t) if st == "needs you" and t["phase"] == "waiting-user" else None
            if not answer and (st != "waiting for a slot" or limit_hit(root, t["num"])):
                continue
            try:
                if not dry and not start_writer(root, t, answer):
                    continue
            except (OSError, RuntimeError) as err:
                print(name + ": could not start the writer of " + t["slug"] + ": " + str(err))
                continue
            print(name + (": resuming" if answer else ": starting") + " the writer of " + t["slug"])
            free -= 1
    return 0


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
