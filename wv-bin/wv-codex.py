#!/usr/bin/env python3
"""Runs a headless Codex CLI worker (`codex exec`) and hands it the owner's messages.

usage: wv-codex.py <inbox.jsonl> <prompt-file> [--tag <text>] -- <codex> exec <options...>
The prompt goes in through stdin, so its length and quotes never reach a command line; --tag only makes the worker recognisable in the process
list (wv-sessions.py). Codex reads nothing while it works, so a message the dashboard appended to the inbox ({"id","text"}) is delivered when
its turn ends, by resuming the same session. Only a completed resume acknowledges the batch in <inbox>.delivered. A failed batch stays
visible in the inbox for the owner to review and resend. The last line printed is {"type":"wv.codex.end"}.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def say(event):
    sys.stdout.buffer.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def turn(cmd, text):
    """One Codex run: its JSON lines are passed on unchanged. Returns (exit code, session id)."""
    try:
        p = subprocess.Popen(cmd + ["-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=0x08000000 if os.name == "nt" else 0)
    except OSError as ex:
        say({"type": "error", "message": "Codex CLI did not start: " + str(ex)[:200]})
        return 127, ""
    written = False
    try:
        p.stdin.write(text.encode("utf-8"))
        p.stdin.close()
        written = True
    except OSError:
        pass  # it ended before it read the prompt: its own lines say why
    sid, completed = "", False
    for raw in p.stdout:
        sys.stdout.buffer.write(raw)
        sys.stdout.buffer.flush()
        if b'"thread.started"' in raw or b'"turn.completed"' in raw or b'"turn.failed"' in raw:
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "thread.started":
                sid = str(event.get("thread_id") or "") or sid
            elif event.get("type") in ("turn.completed", "turn.failed"):
                completed = event["type"] == "turn.completed"
    code = p.wait()
    if not code and not (written and completed):
        say({"type": "error", "message": "Codex did not confirm a completed turn."})
        code = 1
    return code, sid


def lines_of(path):
    try:
        return Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def waiting(inbox, seen):
    """The messages after line `seen` that were not dropped: ([(id, text)], new seen)."""
    rows, out = lines_of(inbox), []
    dropped = " ".join(lines_of(str(inbox) + ".discarded")).split()
    for ln in rows[seen:]:
        try:
            m = json.loads(ln)
        except ValueError:
            continue
        if m.get("text") and m.get("id") not in dropped:
            out.append((m.get("id"), str(m["text"])))
    return out, len(rows)


def main():
    inbox, prompt_file = Path(sys.argv[1]), Path(sys.argv[2])
    cmd = sys.argv[sys.argv.index("--") + 1:]
    seen = len(lines_of(inbox))  # never replay old instructions into a new run automatically
    code, sid = turn(cmd, prompt_file.read_text(encoding="utf-8"))
    while True:
        msgs, seen = waiting(inbox, seen)
        if not msgs:
            break
        if code == 0 and sid:
            code, again = turn(cmd + ["resume", sid], "Message from the owner (Workov), read it now and follow it:\n" + "\n\n".join(t for _i, t in msgs))
            sid = again or sid
        if code or not sid:
            say({"type": "error", "message": "Owner message delivery unconfirmed. Review pending messages and resend if needed."})
            code = code or 1
            break
        with open(str(inbox) + ".delivered", "a", encoding="utf-8") as f:
            for mid, _text in msgs:
                f.write(json.dumps({"id": mid, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
    say({"type": "wv.codex.end", "code": code})
    sys.exit(code)


if __name__ == "__main__":
    main()
