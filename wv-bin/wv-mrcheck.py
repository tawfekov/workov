#!/usr/bin/env python3
"""Checks a ticket's delivery/mr.md against the same rules land.cjs enforces when it opens the MR.
Usage: wv-mrcheck.py <path to mr.md | ticket folder>   -> prints `MR OK` (exit 0) or the problems (exit 1).
Rules: only the sections Summary / Implementation / Screenshots / Notes; Summary max 3 bullets, Implementation max 5, Notes max 4;
every line max 160 characters; max 30 lines outside Screenshots; Summary and Implementation are required;
every file in delivery/screens/ is embedded in Screenshots as ![caption](screens/NN-name.png)."""
import re
import sys
from pathlib import Path

CAPS = {"Summary": 3, "Implementation": 5, "Notes": 4}


def problems(body):
    out = []
    parts = re.split(r"^## ", str(body or "").replace("\r\n", "\n"), flags=re.M)[1:]
    lines = 0
    for part in parts:
        rows = part.split("\n")
        name = rows[0].strip()
        rest = [l for l in rows[1:] if l.strip()]
        if name not in ("Summary", "Implementation", "Screenshots", "Notes"):
            out.append('section "%s" is not allowed' % name)
        if name == "Screenshots":
            continue
        lines += len(rest) + 1
        bullets = [l for l in rest if re.match(r"^\s*[-*] ", l)]
        if name in CAPS and len(bullets) > CAPS[name]:
            out.append("%s has %d bullets (max %d)" % (name, len(bullets), CAPS[name]))
        for l in rest:
            if len(l) > 160:
                out.append("a line in %s is %d characters (max 160): %s..." % (name, len(l), l[:40]))
                break
    if lines > 30:
        out.append("the description is %d lines without screenshots (max 30)" % lines)
    for need in ("Summary", "Implementation"):
        if not any(p.startswith(need) for p in parts):
            out.append("the %s section is missing" % need)
    return out


def check_file(path):
    p = Path(path)
    if p.is_dir():
        p = p / "delivery" / "mr.md"
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ["%s does not exist" % p]
    out = problems(text)
    # land.cjs only uploads a screenshot the description embeds as ![caption](screens/NN-name.png); prose that names the files uploads nothing
    shots = p.parent / "screens"
    if shots.is_dir():
        missing = [f.name for f in sorted(shots.glob("*.png")) if "screens/" + f.name not in text]
        if missing:
            out.append("%d screenshot(s) are not embedded in the Screenshots section as ![caption](screens/NN-name.png): %s" % (len(missing), ", ".join(missing[:3])))
    return out


if __name__ == "__main__":
    probs = check_file(sys.argv[1] if len(sys.argv) > 1 else ".")
    print("MR OK" if not probs else "MR NOT OK, shorten delivery/mr.md: " + "; ".join(probs))
    sys.exit(1 if probs else 0)
