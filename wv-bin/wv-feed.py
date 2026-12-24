#!/usr/bin/env python3
"""Runs a headless Claude worker whose stdin stays open, so the owner can message it while it works.

usage: wv-feed.py <inbox.jsonl> <prompt-file> -- <claude args...>
The first prompt is sent from the file. Every line the dashboard appends to the inbox ({"id","text"}) is sent to the
worker as a new user message; delivered ids are appended to <inbox>.delivered. Stdin is closed after the worker's
`result` line (the worker is done), so the process exits by itself.
"""
import json, subprocess, sys, threading, time, os
from pathlib import Path


def is_result(raw):
    """The CLI's final line is {"type":"result",...}, but newer versions do not put `type` first (it can start with "duration_api_ms"), so a prefix match
    never fired, stdin stayed open and the finished worker never exited (035 sat in-progress). Parse the line instead."""
    if b'"type":"result"' not in raw:
        return False
    try:
        d = json.loads(raw)
    except ValueError:
        return False
    return isinstance(d, dict) and d.get("type") == "result"


def main():
    inbox, prompt_file = Path(sys.argv[1]), Path(sys.argv[2])
    cmd = sys.argv[sys.argv.index("--") + 1:]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=0x08000000 if os.name == "nt" else 0)
    lock = threading.Lock()
    done = threading.Event()

    def send(text):
        with lock:
            if done.is_set():
                return False
            try:
                p.stdin.write((json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n").encode("utf-8"))
                p.stdin.flush()
                return True
            except Exception:
                return False

    send(prompt_file.read_text(encoding="utf-8"))

    def tail():
        try:
            seen = len(inbox.read_text(encoding="utf-8").splitlines()) if inbox.exists() else 0  # messages of an earlier run were read by that run
        except OSError:
            seen = 0
        delivered = Path(str(inbox) + ".delivered")
        while not done.is_set() and p.poll() is None:
            try:
                lines = inbox.read_text(encoding="utf-8").splitlines() if inbox.exists() else []
            except OSError:
                lines = []
            for ln in lines[seen:]:
                seen += 1
                try:
                    m = json.loads(ln)
                except ValueError:
                    continue
                try:
                    dropped = Path(str(inbox) + ".discarded").read_text(encoding="utf-8").split()
                except OSError:
                    dropped = []
                if m.get("id") in dropped:
                    continue
                if m.get("text") and send("Message from the owner (Workov), read it now and follow it:\n" + str(m["text"])):
                    with open(delivered, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"id": m.get("id"), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
            time.sleep(1)

    threading.Thread(target=tail, daemon=True).start()
    out = sys.stdout.buffer
    for raw in p.stdout:
        out.write(raw)
        out.flush()
        if is_result(raw):
            with lock:
                done.set()
                try:
                    p.stdin.close()
                except Exception:
                    pass
    sys.exit(p.wait())


if __name__ == "__main__":
    main()
