#!/usr/bin/env python3
"""wv-plan-queue.py   plan the tickets of <data folder>/plan-queue.json (default ~/Workov) one at a time, each when an agent slot is free.

The queue is a JSON list of {"root": <fleet folder>, "ticket": "NNN-slug", "brief": "job/briefs/NNN.md"}. A writer (plan.cjs) takes an
agent slot like a worker, so this waits until the hub's slots (wv-sessions.py: agent_slot) leave room, runs plan.cjs for the
next ticket, waits for it to end, and goes on. A ticket whose planner ends `waiting-user` stays for the owner's answer (the dashboard
shows its questions) and the queue moves on. Finished entries are written to plan-queue.done.json. Safe to start twice: a lock file
keeps one queue."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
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

HOME = Path.home()
HERE = Path(__file__).resolve().parent
QUEUE = Path(_wv_loc("root")) / "plan-queue.json"
DONE = Path(_wv_loc("root")) / "plan-queue.done.json"
LOCK = Path(_wv_loc("root")) / "plan-queue.lock"

_spec = importlib.util.spec_from_file_location("wv_sessions", HERE / "wv-sessions.py")
ss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ss)


def load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default


def alive(pid):
    try:
        if os.name != "nt":
            if pid <= 0:
                return False
            os.kill(pid, 0)
            return True
        out = subprocess.run(["tasklist", "/FI", "PID eq " + str(pid)], capture_output=True, text=True, timeout=20).stdout
        return str(pid) in out
    except Exception:
        return False


def main():
    if LOCK.is_file():
        try:
            if alive(int(LOCK.read_text(encoding="utf-8-sig").strip())):
                print("a plan queue already runs")
                return 0
        except ValueError:
            pass
        LOCK.unlink(missing_ok=True)
    try:
        with LOCK.open("x", encoding="utf-8") as lock:
            lock.write(str(os.getpid()))
    except FileExistsError:
        return 0
    try:
        while True:
            queue = load(QUEUE, [])
            done = load(DONE, [])
            seen = {(d["root"], d["ticket"]) for d in done}
            todo = [q for q in queue if (q["root"], q["ticket"]) not in seen]
            if not todo:
                print("plan queue empty")
                return 0
            q = todo[0]
            if not re.fullmatch(r"[0-9]{3,}-[a-z0-9-]+", q["ticket"]):
                print("invalid planner ticket", q["ticket"], file=sys.stderr)
                return 1
            num = q["ticket"].partition("-")[0]
            base = Path(q["root"]).resolve()
            beat = base / "job" / ("status-writer-" + num + ".json")
            try:
                with ss.agent_slot(q["root"], "plan", num) as available:
                    if available:
                        print("planning", q["ticket"], flush=True)
                        r = subprocess.run(["node", str(base / ".claude/scripts/plan.cjs"), q["ticket"], q["brief"]],
                                           cwd=base, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except RuntimeError as err:
                print(err, file=sys.stderr)
                available = False
            if not available:
                time.sleep(60)
                continue
            state = ss.read_json(beat).get("phase", "")
            done.append({"root": q["root"], "ticket": q["ticket"], "exit": r.returncode, "phase": state, "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
            DONE.write_text(json.dumps(done, indent=1), encoding="utf-8")
            time.sleep(5)
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
