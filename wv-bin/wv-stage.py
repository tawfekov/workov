#!/usr/bin/env python3
"""wv-stage.py: the ticket stage pipeline of a project, decided in code (zero model tokens).

Stages (display):  Draft - Plan - Design - Todo - Building - Review - Deliver - Done
Real board status: draft | specifying | designing | todo (+ ready = in the worker queue) | in-progress | in-review | delivering | done
blocked / failed / budget-exceeded are not stages: they are a "Needs you" flag on the card, and `job/stage/<NNN>.json` remembers
which stage the ticket was in, so the card stays in its own column.

This file is the ONE place that writes a ticket's status (board row + rd.md header + stage file): `set_status`. Every other script
(wv-settle, wv-dispatch, wv-adopt, wv-migrate-stages), the dashboard server and the CLI go through it.

  python wv-stage.py act  <root> <NNN> <op> [json-args]   an owner action (what the dashboard buttons send)
  python wv-stage.py tick <root>                          move tickets whose work finished (planner, worker, review, deliver)
  python wv-stage.py show <root>                          per ticket: status, stage, flag, buttons

Ops: dispatch design skip_design review skip_review fix skip_findings approve_delivery(choice) decline_delivery(choice) missing(choice) note retry
Events (what finished work reports; tick() derives them from files): plan_done design_done worker_done review_result deliver_result
Side effects that start a process (designer, reviewer, PR) are hooks the caller passes in; without one the transition is still made."""
import hashlib
import importlib.util
import json
import secrets
import stat
import subprocess
import shutil
import os
import re
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

STATUSES = ("specifying", "draft", "designing", "todo", "ready", "in-progress", "in-review", "awaiting-merge", "delivering", "blocked", "done", "failed", "budget-exceeded")
NEED = ("blocked", "failed", "budget-exceeded")
STAGES = ("draft", "plan", "design", "todo", "building", "review", "deliver", "done")
STAGE_NAME = {"draft": "Draft", "plan": "Plan", "design": "Design", "todo": "Todo", "building": "Building", "review": "Review", "deliver": "Deliver", "done": "Done"}
OF_STATUS = {"draft": "draft", "specifying": "plan", "designing": "design", "todo": "todo", "ready": "todo", "in-progress": "building",
             "in-review": "review", "awaiting-merge": "deliver", "delivering": "deliver", "done": "done"}
ENTRY_STATUS = {"plan": "specifying", "design": "designing", "todo": "todo", "building": "ready", "review": "in-review", "deliver": "delivering", "draft": "draft"}
_LOCK = threading.RLock()


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(p):
    try:
        d = json.loads(Path(p).read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".wv-")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


# ---------------------------------------------------------------- board + files
def board_path(root):
    return Path(root) / "specs" / "tickets" / "BOARD.md"


_ROW_ID = re.compile(r"^\ufeff?[ \t]*\|[ \t]*([0-9]{3,})[ \t]*\|", re.M)
_ROW_FIELDS = re.compile(
    r"(?P<title>[^|\r\n]*)\|[ \t]*(?P<status>[A-Za-z-]+)(?P<pad>[ \t]*)\|"
    r"(?P<mode>[^|\r\n]*)\|(?P<tail>[^\r\n]*)\|[ \t]*\r?$", re.M)


def _board_matches(text):
    """Only complete, unambiguous rows can drive transitions. Use the same spans for reads and edits."""
    matches = {}
    for prefix in _ROW_ID.finditer(text):
        tid = prefix.group(1)
        matches[tid] = None if tid in matches else _ROW_FIELDS.match(text, prefix.end())
    return {tid: m for tid, m in matches.items() if m and m["title"].strip()}


def rows(root):
    try:
        text = board_path(root).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    return [{"id": tid, "title": m["title"].strip(), "status": m["status"].lower(),
             "mode": m["mode"].strip().lower(), "runs": m["tail"].rsplit("|", 1)[-1].strip()}
            for tid, m in _board_matches(text).items()]


def row(root, tid):
    return next((r for r in rows(root) if r["id"] == tid), None)


_INCOMPLETE_CACHE = {}


def incomplete_note(root, tid, fresh=False):
    """Review is refused below 100% (completion-check): the text of why, or '' only when the checker succeeds.
    The board asks on every refresh, so the answer is kept until the ticket's results.json or eval.md changes (a node process per ticket per poll froze the dashboard)."""
    try:
        td = tdir(root, tid); cc = Path(root) / ".claude" / "scripts" / "completion-check.cjs"
        if not td or not cc.is_file():
            return "Missing ticket or completion checker. Restore it and retry."
        sig = tuple((p.stat().st_mtime_ns if p.is_file() else 0) for p in (td / "results.json", td / "eval.md", cc))
        hit = _INCOMPLETE_CACHE.get((str(root), tid))
        if not fresh and hit and hit[0] == sig:
            return hit[1]
        r = subprocess.run(["node", str(cc), str(td)], capture_output=True, text=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
        out = "" if r.returncode == 0 else (r.stdout.strip()[:300] or "Completion check failed.")
        _INCOMPLETE_CACHE[(str(root), tid)] = (sig, out)
        return out
    except (OSError, ValueError, subprocess.SubprocessError):
        return "Cannot run the completion checker. Restore it and retry."


def tdir(root, tid):
    base = Path(root) / "specs" / "tickets"
    try:
        return next((d for d in sorted(base.iterdir()) if d.is_dir() and d.name.startswith(tid + "-")), None)
    except OSError:
        return None


def sf_path(root, tid):
    return Path(root) / "job" / "stage" / (tid + ".json")


def load_sf(root, tid, *, for_edit=False):
    path = sf_path(root, tid)
    if not for_edit:
        return read_json(path)
    try:
        sf = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(sf, dict) or not isinstance(sf.get("history", []), list):
            raise ValueError("expected a stage object with an optional history list")
        return sf
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ValueError(f"Cannot edit job/stage/{tid}.json. Fix the file and retry ({e}).") from e


def save_sf(root, tid, sf):
    write_atomic(sf_path(root, tid), json.dumps(sf, indent=2, ensure_ascii=False) + "\n")


def stage_of(status, sf=None):
    """The column a card stands in. A needs-you status keeps the stage the ticket was in; a queued ticket that came back from
    Review or Done (a fix, a reopen) stays in Building."""
    sf = sf or {}
    status = (status or "").lower()
    if status in NEED:
        return sf.get("stage") if sf.get("stage") in STAGES else "building"
    if status == "ready":
        return "building" if sf.get("stage") == "building" and sf.get("status") == "ready" else "todo"
    return OF_STATUS.get(status, "draft")


def set_status(root, tid, status, stage=None, **extra):
    """The one write path of a ticket's status. Updates the board row, the rd.md header and job/stage/<NNN>.json."""
    with _LOCK:
        bp = board_path(root)
        text = bp.read_bytes().decode("utf-8")
        match = _board_matches(text).get(tid)
        if not match:
            raise ValueError(f"Expected one complete board row for ticket {tid}.")
        sf = load_sf(root, tid, for_edit=True)
        status = status.lower()
        start, end = match.start("status"), match.end("pad")
        new = text[:start] + status.ljust(max(len(status) + 1, end - start)) + text[end:]
        if new != text:
            write_atomic(bp, new)
        d = tdir(root, tid)
        if d and (d / "rd.md").is_file():
            rd = (d / "rd.md").read_bytes().decode("utf-8", "replace")
            head, sep, rest = rd.partition("\n## ")
            h2 = re.sub(r"^(\ufeff?[ \t]*\*\*Status:\*\*[ \t]*)[a-z-]+", lambda m: m.group(1) + status, head, count=1, flags=re.M | re.I)
            if h2 != head:
                write_atomic(d / "rd.md", h2 + sep + rest)
        old_stage = sf.get("stage")
        if stage is None:
            if status in NEED:
                stage = old_stage if old_stage in STAGES else "building"
            elif status == "ready":
                stage = "building" if old_stage == "building" and sf.get("status") in ("in-progress", "ready", "in-review", "done") else "todo"
            else:
                stage = OF_STATUS.get(status, "draft")
        keep_ask = extra.pop("keep_ask", False)
        finished = [key for key in ("design", "review") if key in extra
                    and (sf.get(key) or {}).get("state") == "running"
                    and (extra[key] or {}).get("state") != "running"]
        sf.update({"status": status, "stage": stage, "at": now()})
        if status != "delivering":
            sf.pop("approvedDelivery", None)
        if not keep_ask:
            sf.pop("ask", None)
        for k, v in extra.items():
            if v is None:
                sf.pop(k, None)
            else:
                sf[k] = v
        if status in ("done", "failed") and isinstance(sf.get("deliver"), dict) and sf["deliver"].get("state") == "running":
            sf["deliver"] = {"state": "done" if status == "done" else "failed", "at": sf["at"]}  # a finished ticket is not still opening a pull request
        hist = sf.setdefault("history", [])
        hist.append({"at": sf["at"], "status": status, "stage": stage})
        del hist[:-30]
        save_sf(root, tid, sf)
        for key in finished:
            release_slot(root, "mockup" if key == "design" else key, tid)
        return True


def deps_of(runs):
    m = re.match(r"^\s*(?:after\s*:|waits\s+for)\s*([0-9]{3,}\b(?:\s*[+,]\s*[0-9]{3,}\b)*)", runs or "", re.I)
    return list(dict.fromkeys(re.findall(r"[0-9]{3,}", m.group(1)))) if m else []


def unmet(root, tid):
    r = row(root, tid)
    if not r:
        return []
    st = {x["id"]: x["status"] for x in rows(root)}
    return [d for d in deps_of(r["runs"]) if st.get(d) != "done"]


def read_rd(root, tid):
    d = tdir(root, tid)
    try:
        return (d / "rd.md").read_text(encoding="utf-8") if d else ""
    except OSError:
        return ""


def _mockup_revision(rd):
    """Changing the mockup request invalidates a skip. Status edits and unrelated addenda do not."""
    header = re.findall(r"\*\*Mockup:\*\*([^\n]*)", rd.split("\n## ", 1)[0], re.I)
    sections = re.findall(r"^## Mockup\b.*?(?=^## |\Z)", rd, re.M | re.S | re.I)
    return hashlib.sha256(json.dumps([s.strip() for s in header + sections]).encode()).hexdigest()


def mockup_required(root, tid):
    rd = read_rd(root, tid)
    design = load_sf(root, tid).get("design") or {}
    if design.get("state") == "skipped" and design.get("revision") == _mockup_revision(rd):
        return False
    head = rd.split("\n## ", 1)[0]
    m = re.search(r"\*\*Mockup:\*\*\s*([A-Za-z-]+)", head)
    if m:
        # "required ...", and "not yet designed ..." (the planner's wording for a screen nobody has designed): the ticket needs a mockup first
        text = re.search(r"\*\*Mockup:\*\*\s*([^\n]*)", head).group(1).strip().lower()
        return m.group(1).lower() == "required" or text.startswith(("not yet designed", "pending", "to be designed"))
    return bool(re.search(r"^## Mockup\b", rd, re.M))


def spec_complete(root, tid):
    """the ticket's spec is finished: a real rd.md and a writer heartbeat that ended (the same test wv-plan uses for 'needs you')"""
    d = tdir(root, tid)
    rd = (d / "rd.md") if d else None
    if not rd or not rd.is_file() or rd.stat().st_size <= 1500:
        return False
    hb = read_json(Path(root) / "job" / ("status-writer-" + tid + ".json"))
    if str(hb.get("phase", "")) in ("done", "waiting-user"):
        return True
    # no writer ever ran and none can (no brief to write from), but the ticket carries a full spec and its checks: that spec is the plan
    brief = Path(root) / "job" / "briefs" / (tid + ".md")
    return not hb and not brief.is_file() and (d / "eval.md").is_file()


def _mark_mockup_approved(root, tid):
    """`**Approval:** approved by the owner on <date>` in the ticket header (what mockup_approved() and the worker read)."""
    d = tdir(root, tid)
    p = (d / "rd.md") if d else None
    if not p or not p.is_file():
        return
    t = p.read_text(encoding="utf-8")
    line = "**Approval:** approved by the owner on " + now()[:10]
    nl = chr(10)
    head, sep, rest = t.partition(nl + "## ")
    if re.search(r"^\*\*Approval:\*\*.*$", head, re.M):
        head = re.sub(r"^\*\*Approval:\*\*.*$", lambda m: line, head, count=1, flags=re.M)
    elif re.search(r"^\*\*Mockup:\*\*.*$", head, re.M):
        head = re.sub(r"^(\*\*Mockup:\*\*.*)$", lambda m: m.group(1) + nl + line, head, count=1, flags=re.M)
    else:
        head = head.rstrip() + nl + line + nl
    write_atomic(p, head + sep + rest)


def _sessions():
    try:
        sp = importlib.util.spec_from_file_location("wv_sessions", Path(__file__).resolve().with_name("wv-sessions.py"))
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        return m
    except Exception as exc:
        raise RuntimeError(f"Cannot load the agent capacity checker ({exc}).") from exc


def slot_free():
    """Snapshot only. Starting a helper requires an atomic reservation."""
    try:
        ws = _sessions()
        return ws.slots_used() < ws.pool_cap()
    except Exception as exc:
        print(f"Cannot check agent capacity: {exc}", file=sys.stderr)
        return False


def agent_slot(root, kind, tid):
    return _sessions().agent_slot(root, kind, tid)


def release_slot(root, kind, tid):
    try:
        _sessions().release_slot(root, kind, tid)
    except Exception as exc:
        print(f"Cannot release {kind} slot for ticket {tid}: {exc}", file=sys.stderr)


def _start_helper(root, tid, stage, hooks, note, *, queued=False, by="claude", model=""):
    """Called under _LOCK by both buttons and tick. Reserve before marking a helper running."""
    designer = stage == "design"
    status = "designing" if designer else "in-review"
    kind = "mockup" if designer else "review"
    fn = getattr(hooks, stage, None)
    with ExitStack() as stack:
        try:
            available = not fn or stack.enter_context(agent_slot(root, kind, tid))
        except Exception as exc:
            available = False
            note = f"Cannot check agent capacity. The {stage} is queued ({exc})."
            print(note, file=sys.stderr)
        else:
            if not available:
                note = f"All agent slots are busy. The {stage} starts as soon as one is free."
        if available or not queued:
            info = {"state": "running" if available else "queued", "at": now()}
            if not designer:
                info.update(by=by, model=model)
            set_status(root, tid, status, stage=stage, **{stage: info})
        if available and fn:
            if designer:
                fn(root, tid)
            else:
                fn(root, tid, by, model)
        return 200, {"ok": True, "status": status, "note": note, "queued": not available}


def mockup_approved(root, tid):
    """the owner approved the mockup that is already in the ticket folder: `**Mockup:** approved ...` or `**Approval:** approved ...` in the header"""
    d = tdir(root, tid)
    head = read_rd(root, tid).split("\n## ", 1)[0]
    return bool(d and (d / "mockup.html").is_file() and re.search(r"\*\*(Mockup|Approval):\*\*\s*approved", head, re.I))


def screenshots_needed(root, tid):
    m = re.search(r"^## Screenshots[^\n]*\n([\s\S]*?)(?=^## |\Z)", read_rd(root, tid), re.M)
    if not m:
        return False
    items = [re.sub(r"^[-*\d.)\s|]+", "", ln).strip().lower() for ln in m.group(1).splitlines() if ln.strip()]
    items = [i for i in items if i and i not in ("none", "none.", "n/a", "no", "no screenshots", "not needed", "not applicable", "-")]
    return bool(items)


IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")


def _plain_path(root, path):
    """Reject links and Windows junctions, including directories above the delivery pack."""
    base = Path(root).absolute().parent  # sibling worktrees live directly below this directory
    current = path.absolute()
    if base not in current.parents:
        return False
    while current != base:
        try:
            info = current.lstat()
        except FileNotFoundError:
            pass  # the output directory may not exist yet
        except OSError:
            return False
        else:
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
        current = current.parent
    return True


def _plain_image(path):
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        return False
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    except OSError:
        return False


def _ticket_dirs(root, tid):
    """The ticket's folder in the project plus the same folder in each of its worktrees (a worker's files stay there until delivery)."""
    d = tdir(root, tid)
    if not d:
        return []
    base = Path(root)
    out = [d]
    out += list((base / ".claude" / "worktrees").glob("*/specs/tickets/" + d.name))
    out += [p / "specs" / "tickets" / d.name for p in base.parent.glob(base.name + "-*")]
    return [x for x in out if _plain_path(root, x) and x.is_dir()]


def screens_present(root, tid):
    for folder in _ticket_dirs(root, tid):
        screens = folder / "delivery" / "screens"
        if _plain_path(root, screens) and screens.is_dir() and any(_plain_image(f) for f in screens.iterdir()):
            return True
    return False


def ensure_delivery_screens(root, tid, limit=12):
    """A worker keeps its screenshots in `evidence/` (project or worktree), but delivery wants them in `delivery/screens/`. When the ticket
    needs screenshots and none are there, copy the evidence images over so delivery is not held for something that already exists."""
    d = tdir(root, tid)
    if not d or not _plain_path(root, d) or not screenshots_needed(root, tid) or screens_present(root, tid):
        return []
    images = []
    for c in _ticket_dirs(root, tid):
        ev = c / "evidence"
        if _plain_path(root, ev) and ev.is_dir():
            images += sorted(f for f in ev.iterdir() if _plain_image(f))
    seen, picked = set(), []
    for f in images:
        if f.name not in seen:
            seen.add(f.name)
            picked.append(f)
    out = d / "delivery" / "screens"
    if not picked or not _plain_path(root, out):
        return []
    copied = []
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    for i, f in enumerate(picked[:limit], 1):
        dest = out / ("%02d-%s" % (i, f.name))
        try:
            # Never follow a replaced input or overwrite a pre-existing destination.
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            with os.fdopen(os.open(f, flags), "rb") as src:
                if not os.path.samestat(os.fstat(src.fileno()), f.lstat()):
                    continue
                with dest.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
            copied.append(dest.name)
        except OSError:
            continue
    return copied


def missing_items(root, tid, sf):
    waived = set(sf.get("waived") or [])
    out = []
    if screenshots_needed(root, tid) and not screens_present(root, tid) and "screenshots" not in waived:
        out.append("screenshots (rd.md lists them under ## Screenshots, delivery/screens/ has none)")
    d = tdir(root, tid)
    res = read_json(d / "results.json") if d else {}
    optional = optional_checks(root, tid)
    for c in res.get("checks", []) if isinstance(res.get("checks"), list) else []:
        if isinstance(c, dict) and str(c.get("result", c.get("status", ""))).upper() == "SKIP" and "skipped-checks" not in waived:
            if str(c.get("id", "")) in optional:
                continue  # eval.md calls it optional: a skip is allowed and never holds delivery
            out.append("a check was skipped: " + str(c.get("name", c.get("id", "?")))[:80])
    # the MR description has hard caps (land.cjs refuses to open the PR otherwise): catch it here, before delivery, not as a failed PR
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("wv_mrcheck", os.path.join(os.path.dirname(os.path.abspath(__file__)), "wv-mrcheck.py"))
        mc = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mc)
        if d and (d / "delivery" / "mr.md").is_file():
            probs = mc.check_file(d / "delivery" / "mr.md")
            if probs:
                out.append("delivery/mr.md is off-format: " + "; ".join(probs)[:300])
    except Exception:
        pass
    return out


def optional_checks(root, tid):
    """ids of the checks eval.md marks optional: a heading like `### E-13 (optional, real backend): ...`"""
    d = tdir(root, tid)
    try:
        text = (d / "eval.md").read_text(encoding="utf-8", errors="replace") if d else ""
    except OSError:
        return set()
    return {m.group(1) for m in re.finditer(r"^#{2,4}\s*(E-[A-Za-z0-9-]+)\s*\(([^)\n]*)\)", text, re.M) if re.search(r"\boptional\b", m.group(2), re.I)}


def append_rd(root, tid, title, body):
    d = tdir(root, tid)
    if not d or not (d / "rd.md").is_file():
        return False
    p = d / "rd.md"
    t = p.read_text(encoding="utf-8")
    write_atomic(p, t.rstrip() + "\n\n## " + title + "\n\n" + body.strip() + "\n")
    return True


def reset_ledger(root, tid):
    """A fix or a reopen is a new run on the same ticket and branch: a fresh retry budget, the same ledger entry."""
    p = Path(root) / "job" / "router-state.json"
    st = read_json(p)
    hit = False
    for v in st.values():
        if isinstance(v, list):
            for e in v:
                if isinstance(e, dict) and str(e.get("ticket", "")).startswith(tid + "-") and "branch" in e:
                    e["retriesUsed"], e["attempt"] = 0, 1
                    e.pop("lastDeath", None)
                    e["lastPhase"], e["lastPhaseAt"] = "ready", now()
                    hit = True
    if hit:
        write_atomic(p, json.dumps(st, indent=2) + "\n")


def set_pr_url(root, tid, url):
    p = Path(root) / "job" / "router-state.json"
    st = read_json(p)
    for v in st.values():
        if isinstance(v, list):
            for e in v:
                if isinstance(e, dict) and str(e.get("ticket", "")).startswith(tid + "-"):
                    e["prUrl"] = url
    if st:
        write_atomic(p, json.dumps(st, indent=2) + "\n")


# ---------------------------------------------------------------- reviewer choice
_LOW = re.compile(r"flash|mini|nano|haiku|lite|small|tiny|free|fast|air")
_TOP = re.compile(r"opus|gpt-?5|\bo[34]\b|gemini[^/]*pro|ultra|max|405b|235b")
_HIGH = re.compile(r"sonnet|pro|large|k2|glm-?[5-9]|deepseek|v[3-9]|r1|qwen|coder|turbo|plus")


def model_strength(model_id):
    m = str(model_id).lower().split("/")[-1]
    tier = 0 if _LOW.search(m) else 4 if _TOP.search(m) else 3 if _HIGH.search(m) else 1
    v = re.search(r"(\d+(?:\.\d+)?)", m)
    return tier, float(v.group(1)) if v else 0.0


def suggest_reviewer(models, providers=None):
    """The best reviewer among the configured models: the strongest one that is not a worker model and whose provider is
    connected. models: [{"id": "provider/model", "role": "reviewer"|"worker"|..., "worker": bool}]; providers: connected provider
    ids (None = every provider counts). Returns an id, or None. Pure."""
    usable = []
    for m in models or []:
        mid = str((m or {}).get("id", ""))
        if "/" not in mid:
            continue
        if providers is not None and mid.split("/")[0] not in set(providers):
            continue
        usable.append(m)
    non_worker = [m for m in usable if not m.get("worker") and m.get("role") != "worker"]
    pool = non_worker or usable
    if not pool:
        return None

    def key(m):
        tier, ver = model_strength(m["id"])
        return (-tier, -(1 if m.get("role") == "reviewer" else 0), -ver, m["id"])
    return sorted(pool, key=key)[0]["id"]


def review_options(cfg, claude_ok, connected=None, model_list=None):
    """What the Review menu offers: Claude (when it is available), every configured model, the suggested one, Skip."""
    connected = connected or None  # nothing known as connected: every configured provider counts
    models = (cfg or {}).get("models") or {}
    worker = ((models.get("worker") or {}).get("opencode") or {}).get("model", "")
    seen, cands = set(), []
    for role, v in models.items():
        mid = ((v or {}).get("opencode") or {}).get("model") if isinstance(v, dict) else None
        if mid and mid not in seen:
            seen.add(mid)
            cands.append({"id": mid, "role": role, "worker": mid == worker})
    for mid in model_list or []:
        if mid not in seen and (connected is None or mid.split("/")[0] in set(connected)):
            seen.add(mid)
            cands.append({"id": mid, "role": "", "worker": mid == worker})
    sug = suggest_reviewer(cands, None)  # configured models are the owner's own choice; extra ones were already limited to connected providers
    for c in cands:
        c["suggested"] = c["id"] == sug
    cands.sort(key=lambda c: (not c["suggested"], c["id"]))
    # a reviewer set to Claude on the dashboard (models.reviewer.runtime = "claude") makes Claude the suggested reviewer
    rv = models.get("reviewer") if isinstance(models.get("reviewer"), dict) else {}
    cl_sug = bool(claude_ok) and rv.get("runtime") == "claude"
    cl_model = str((rv.get("claude") or {}).get("model") or "sonnet")
    if cl_sug:
        for c in cands:
            c["suggested"] = False
        sug = None
    return {"claude": {"enabled": bool(claude_ok), "why": "" if claude_ok else "Claude is not signed in or not working right now", "suggested": cl_sug, "model": cl_model}, "models": cands, "suggested": sug, "suggestedBy": "claude" if cl_sug else ("model" if sug else "")}


# ---------------------------------------------------------------- the actions
def _ask(root, tid, kind, text, choices, **extra):
    r = row(root, tid)
    set_status(root, tid, r["status"], ask={"kind": kind, "text": text, "choices": choices, "at": now()}, keep_ask=False, **extra)


def _to_building(root, tid, why):
    set_status(root, tid, "ready", stage="building", review=None, deliver=None, ask=None)
    reset_ledger(root, tid)


def ticket_branch(root, tid):
    """Match review.cjs, including a retry whose branch has left the ledger."""
    branch = ""
    for entries in read_json(Path(root) / "job" / "router-state.json").values():
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, dict) and str(entry.get("ticket", "")).startswith(tid + "-") and entry.get("branch"):
                    branch = str(entry["branch"])
    td = tdir(root, tid)
    if not branch and td:
        branch = "feat/" + td.name
    return branch if re.fullmatch(r"[A-Za-z0-9._/-]+", branch) else ""


def delivery_target(root, tid, review):
    """Pin the exact branch, revision and persisted review behind the owner's choice."""
    branch = ticket_branch(root, tid)
    if not branch:
        return None
    try:
        rev = subprocess.run(["git", "-C", str(root), "show-ref", "--verify", "--hash", "refs/heads/" + branch],
                             capture_output=True, text=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if rev.returncode or not rev.stdout.strip():
            return None
        commit = rev.stdout.strip()
        path = Path(root) / "job" / ("review-" + tid + ".json")
        raw = path.read_bytes() if path.is_file() else b""
        if review.get("state") in ("clean", "findings", "skipped-findings"):
            result = json.loads(raw.decode("utf-8-sig")) if raw else {}
            state = "clean" if review["state"] == "clean" else "findings"
            if (not isinstance(result, dict) or result.get("state") != state or result.get("branch") != branch
                    or result.get("commit") != commit or _ts(result.get("finishedAt")) < _ts(review.get("startedAt"))):
                return None
        report = tdir(root, tid)
        report = report / "review.md" if report else None
        return {"branch": branch, "commit": commit, "reviewHash": hashlib.sha256(raw).hexdigest(),
                "reportHash": hashlib.sha256(report.read_bytes()).hexdigest() if report and report.is_file() else None}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _review_again(root, tid):
    msg = "The branch, revision or review is missing or changed. Review the current work before delivery."
    set_status(root, tid, "in-review", review=None, deliver=None, waived=None)
    return 409, {"error": msg}


def _request_delivery(root, tid, review):
    target = delivery_target(root, tid, review)
    if not target:
        return _review_again(root, tid)
    token = secrets.token_hex(16)  # a stale card must never approve a newer request
    prefix = {"clean": "Review passed.", "skipped": "Review skipped.", "skipped-findings": "Findings skipped."}
    text = f"{prefix[review['state']]} Deliver {target['branch']} at {target['commit'][:12]}?"
    _ask(root, tid, "delivery", text, [
        {"op": "approve_delivery", "choice": token, "label": "Approve delivery", "primary": True},
        {"op": "decline_delivery", "choice": token, "label": "Finish without delivery"}],
        review=dict(review, target=target, decision=token), deliver=None, waived=None)
    return 200, {"ok": True, "status": "in-review", "asked": True}


def _start_deliver(root, tid, hooks):
    sf = load_sf(root, tid, for_edit=True)
    target = sf.get("approvedDelivery")
    review = sf.get("review") or {}
    if not target or target != review.get("target") or target != delivery_target(root, tid, review):
        return _review_again(root, tid)
    ensure_delivery_screens(root, tid)
    miss = missing_items(root, tid, sf)
    if miss:
        if all(i.startswith("a check was skipped") for i in miss):
            # a skipped check waits for the owner (a live account, a decision): sending it back to the worker only makes it exit with nothing done
            _ask(root, tid, "missing", "Delivery needs " + "; ".join(miss) + ". A worker cannot run it: it waits for you.", [
                {"op": "missing", "choice": "self", "label": "Accept the skipped check", "hint": "Open the PR with the check still skipped"},
                {"op": "missing", "choice": "done", "label": "Skip to Done", "hint": "No PR is opened"}], missingItems=miss)
            return 200, {"ok": True, "status": "delivering", "asked": True}
        _ask(root, tid, "missing", "Delivery needs " + "; ".join(miss) + ".", [
            {"op": "missing", "choice": "self", "label": "I do it myself", "hint": "Open the PR without it; you add it by hand"},
            {"op": "missing", "choice": "ticket", "label": "Ticket does it", "hint": "Back to Building with this as a task"},
            {"op": "missing", "choice": "done", "label": "Skip to Done", "hint": "No PR is opened"}], missingItems=miss)
        return 200, {"ok": True, "status": "delivering", "asked": True}
    fn = getattr(hooks, "deliver", None) if hooks else None
    if fn:
        set_status(root, tid, "delivering", stage="deliver", deliver={"state": "running", "at": now()})
        fn(root, tid)
    return 200, {"ok": True, "status": "delivering", "started": bool(fn)}


def event(root, tid, name, data=None, hooks=None):
    """What finished work reports. Returns (http code, body)."""
    data = data or {}
    with _LOCK:
        r = row(root, tid)
        if not r:
            return 404, {"error": "Ticket " + tid + " is not on the board."}
        try:
            sf = load_sf(root, tid, for_edit=True)
        except ValueError as e:
            return 409, {"error": str(e)}
        st = r["status"]
        if name == "plan_done" and (st == "specifying" or (st == "draft" and sf.get("status") == "specifying")):
            if mockup_required(root, tid) and not mockup_approved(root, tid):
                set_status(root, tid, "designing", stage="design", design=None)
                return 200, {"ok": True, "status": "designing"}
            if mockup_approved(root, tid) and not re.search(r"^## Design" + chr(92) + "b", read_rd(root, tid), re.M):
                append_rd(root, tid, "Design", "Design not run: an approved mockup (`mockup.html`, `mockup-notes.md`) is already in the ticket folder. Build to it.")
            set_status(root, tid, "todo", stage="todo")
            return 200, {"ok": True, "status": "todo"}
        if name == "design_done" and st == "designing":
            if mockup_approved(root, tid):
                set_status(root, tid, "todo", stage="todo", design={"state": "done", "at": now()})
                return 200, {"ok": True, "status": "todo"}
            # the mockup is ready: it waits for the owner (Approve, or Request changes with a note) before the ticket goes to Todo
            set_status(root, tid, "designing", stage="design", design={"state": "review", "at": now()})
            return 200, {"ok": True, "status": "designing", "design": "review"}
        if name == "worker_done" and st in ("in-progress", "ready", "blocked"):
            set_status(root, tid, "in-review", stage="review", review=None)
            return 200, {"ok": True, "status": "in-review"}
        if name == "review_result" and st == "in-review" and (sf.get("review") or {}).get("state") == "running":
            res = str(data.get("state", "")).lower()
            by = sf["review"].get("by", "")
            started = sf["review"].get("at", "")
            if res == "clean":
                return _request_delivery(root, tid, {"state": "clean", "by": by, "startedAt": started, "at": now()})
            if res == "findings":
                text = str(data.get("text") or "").strip() or "The review found problems."
                n = int(data.get("findings") or 0)
                _ask(root, tid, "findings", ("The review found " + (str(n) + " problem(s)" if n else "problems") + ". Fix them or skip."), [
                    {"op": "fix", "label": "Fix", "primary": True, "hint": "Back to Building with the findings"},
                    {"op": "skip_findings", "label": "Skip", "hint": "Choose whether to deliver with the findings"}], review={"state": "findings", "by": by, "findings": n, "startedAt": started, "at": now()}, findingsText=text)
                return 200, {"ok": True, "status": "in-review", "asked": True}
            _ask(root, tid, "review-failed", "The review did not finish" + (": " + str(data.get("text"))[:160] if data.get("text") else "") + ".", [
                {"op": "review_again", "label": "Review again", "primary": True}, {"op": "skip_review", "label": "Skip review"}],
                review=dict(sf["review"], state="failed", at=now()))
            return 200, {"ok": True, "status": "in-review", "asked": True}
        if name == "deliver_result" and st == "delivering" and (sf.get("deliver") or {}).get("state") == "running":
            if data.get("ok", True) and not data.get("error"):
                url = str(data.get("prUrl") or "")
                extra = {"prUrl": url, "deliver": {"state": "done", "at": now()}} if url else {"deliver": {"state": "done", "at": now()}}
                set_status(root, tid, "done", stage="done", **extra)
                if url:
                    set_pr_url(root, tid, url)
                return 200, {"ok": True, "status": "done", "prUrl": url}
            _ask(root, tid, "deliver-failed", "Opening the pull request failed: " + str(data.get("error") or "unknown error")[:200], [
                {"op": "deliver_again", "label": "Try again", "primary": True},
                {"op": "missing", "choice": "self", "label": "I do it myself", "hint": "Mark it done; you open the PR by hand"},
                {"op": "missing", "choice": "done", "label": "Skip to Done"}], deliver={"state": "failed", "at": now()})
            return 200, {"ok": True, "status": "delivering", "asked": True}
    return 409, {"error": "Event " + name + " does not apply to ticket " + tid + " in '" + st + "'."}


def stop_ticket_worker(root, tid):
    """stop the processes of one ticket (worker relay, Claude, dev servers in its worktree, its OpenCode sessions) in the background"""
    tid = str(tid)
    if not re.fullmatch(r"[0-9]{3,}", tid):
        return
    script = Path(__file__).with_name("wv-stop.py")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        subprocess.Popen([sys.executable, str(script), "--ticket", tid, str(root)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    except OSError:
        pass


def paused_set(root):
    """The ledger can hold either a numeric ID or a ticket slug."""
    mirror = read_json(Path(root) / "job" / "paused.json").get("paused") or []
    ledger = read_json(Path(root) / "job" / "router-state.json").get("paused") or []
    return {str(x).partition("-")[0] for entries in (ledger, mirror) for x in entries}


def set_paused(root, tid, on):
    """pause or resume one ticket: only the project's ledger list changes (zero tokens). A worker already running is not stopped."""
    if not re.fullmatch(r"[0-9]{3,}", tid):
        raise ValueError("Invalid ticket number.")

    def update(paused):
        keep = [str(x) for x in paused or [] if str(x).partition("-")[0] != tid]
        if on:
            keep.append(tid)
        return keep

    sp = Path(root) / "job" / "router-state.json"
    d = read_json(sp)
    d["paused"] = update(d.get("paused"))
    write_atomic(sp, json.dumps(d, indent=2) + "\n")
    # a copy the router never edits: it rewrites the ledger by hand and has dropped this list before
    mp = Path(root) / "job" / "paused.json"
    mine = update(read_json(mp).get("paused"))
    write_atomic(mp, json.dumps({"paused": mine}, indent=2) + "\n")
    return d["paused"]


def act(root, tid, op, args=None, hooks=None):
    """An owner action. Returns (http code, body)."""
    args = args or {}
    with _LOCK:
        r = row(root, tid)
        if not r:
            return 404, {"error": "Ticket " + tid + " is not on the board."}
        try:
            sf = load_sf(root, tid, for_edit=True)
        except ValueError as e:
            return 409, {"error": str(e)}
        st = r["status"]
        ask = sf.get("ask") or {}

        def bad(msg):
            return 409, {"error": msg}

        if op in ("pause", "resume"):
            on = op == "pause"
            already = on == (tid in paused_set(root))
            if not already:
                set_paused(root, tid, on)
            if on:
                stop_ticket_worker(root, tid)  # a pause stops the ticket's running worker right away, never only the next start
            if already:
                return 200, {"ok": True, "paused": on, "note": "Ticket " + tid + (" is already paused; its worker was stopped if it was still running." if on else " is not paused.")}
            return 200, {"ok": True, "paused": on, "note": ("Ticket " + tid + " paused: its running worker was stopped and no new one starts. Uncommitted work is saved in its worktree and under ~/.workov/history.") if on else ("Ticket " + tid + " resumed: the dispatcher can start its worker again.")}
        if op == "dispatch":
            if st == "draft":
                set_status(root, tid, "specifying", stage="plan")
                if spec_complete(root, tid):
                    # a ticket that was planned before (migrated or re-dispatched) passes Plan at once: no planner run, no tokens
                    code, body = event(root, tid, "plan_done", {"already": True}, hooks)
                    body["note"] = "Ticket " + tid + " was already planned: Plan passed, now " + body.get("status", "") + "."
                    return code, body
                return 200, {"ok": True, "status": "specifying", "note": "Ticket " + tid + " goes to the planner."}
            if st == "todo":
                w = unmet(root, tid)
                if w:
                    return bad("Ticket " + tid + " waits for " + ", ".join(w) + ": it can be dispatched once they are done.")
                if mockup_required(root, tid) and not mockup_approved(root, tid):
                    set_status(root, tid, "designing", stage="design", design=None)
                    return 200, {"ok": True, "status": "designing", "note": "Ticket " + tid + " needs an approved mockup first: it goes to the designer, and to the worker queue once you approve it."}
                set_status(root, tid, "ready", stage="todo")
                return 200, {"ok": True, "status": "ready", "note": "Ticket " + tid + " is in the worker queue."}
            return bad("Ticket " + tid + " is '" + st + "': only a draft or a todo ticket is dispatched.")
        if op == "design":
            if st != "designing":
                return bad("Ticket " + tid + " is '" + st + "', not in Design.")
            if (sf.get("design") or {}).get("state") == "running":
                return bad("The designer is already working on ticket " + tid + ".")
            if (sf.get("design") or {}).get("state") == "queued":
                return bad("The designer of ticket " + tid + " is already queued for a free agent slot.")
            return _start_helper(root, tid, "design", hooks, "The designer started.")
        if op == "approve_design":
            if st != "designing" or (sf.get("design") or {}).get("state") != "review":
                return bad("Ticket " + tid + " has no mockup waiting for approval.")
            _mark_mockup_approved(root, tid)
            set_status(root, tid, "todo", stage="todo", design={"state": "done", "at": now()})
            return 200, {"ok": True, "status": "todo", "note": "Mockup approved."}
        if op == "design_changes":
            note = str(args.get("note") or "").strip()
            if st != "designing" or (sf.get("design") or {}).get("state") not in ("review", "failed"):
                return bad("Ticket " + tid + " has no mockup to change.")
            if not note:
                return bad("Write what to change first.")
            d = tdir(root, tid)
            if d and (d / "mockup.html").is_file():
                shutil.copyfile(d / "mockup.html", d / "mockup.prev.html")  # the designer revises mockup.html; the last one stays for comparison
            append_rd(root, tid, "Mockup changes requested (" + now() + ")", note[:4000])
            brief = Path(root) / "job" / "briefs" / (tid + "-design-changes.md")
            brief.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(brief, "# Mockup changes for ticket " + tid + chr(10) * 2 + "The owner reviewed the mockup and asks for these changes. REVISE the existing `mockup.html` and `mockup-notes.md` in the ticket folder (keep everything that is not mentioned; the previous version is `mockup.prev.html`), run your screenshot check again, and update the notes (list the changes made)." + chr(10) * 2 + "## Owner's changes" + chr(10) * 2 + note[:4000] + chr(10))
            return _start_helper(root, tid, "design", hooks, "The designer is revising the mockup.")
        if op == "skip_design":
            if st != "designing":
                return bad("Ticket " + tid + " is '" + st + "', not in Design.")
            if (sf.get("design") or {}).get("state") in ("running", "queued"):
                return bad("The designer is already working on ticket " + tid + " or queued.")
            append_rd(root, tid, "Design skipped", "The owner skipped the design on " + now() + ": no mockup was made; the worker builds from this ticket alone.")
            set_status(root, tid, "todo", stage="todo", design={"state": "skipped", "at": now(), "revision": _mockup_revision(read_rd(root, tid))})
            return 200, {"ok": True, "status": "todo"}
        if op in ("review", "review_again"):
            if st != "in-review":
                return bad("Ticket " + tid + " is '" + st + "', not in Review.")
            previous = sf.get("review") or {}
            if previous.get("state") in ("running", "queued"):
                return bad("A review of ticket " + tid + " is already running or queued.")
            if op == "review_again" and previous.get("state") != "failed":
                return bad("No failed review to retry.")
            choice = previous if op == "review_again" else args
            by = str(choice.get("by") or "claude")
            model = str(choice.get("model") or "")
            if by not in ("claude", "model"):
                return bad("Choose Claude or a named model.")
            if by == "claude" and not args.get("claudeOk", True):
                return bad("Claude is not available right now. Review with another model or skip the review.")
            if by == "model" and not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:/-]+", model):
                return bad("Choose a model like provider/model.")
            note = "Review started (" + (model if by == "model" else "Claude") + ")."
            return _start_helper(root, tid, "review", hooks, note, by=by, model=model)
        if op == "skip_review":
            if st != "in-review" or (sf.get("review") or {}).get("state") not in (None, "failed"):
                return bad("This ticket is not awaiting a review choice.")
            return _request_delivery(root, tid, {"state": "skipped", "at": now()})
        if op in ("approve_delivery", "decline_delivery"):
            review = sf.get("review") or {}
            if (st != "in-review" or ask.get("kind") != "delivery" or not args.get("choice")
                    or args["choice"] != review.get("decision")):
                return bad("This delivery choice is no longer available. Refresh the board.")
            if op == "decline_delivery":
                set_status(root, tid, "done", note="Owner declined delivery")
                return 200, {"ok": True, "status": "done"}
            target = review.get("target")
            if not target or target != delivery_target(root, tid, review):
                return _review_again(root, tid)
            set_status(root, tid, "delivering", approvedDelivery=target)
            return _start_deliver(root, tid, hooks)
        if op == "fix":
            if st != "in-review" or ask.get("kind") != "findings":
                return bad("Ticket " + tid + " has no review findings to fix.")
            append_rd(root, tid, "Addendum: review findings", "The final review found problems; fix every one, with a test that would have caught it, on the same branch.\n\n" + str(sf.get("findingsText") or ""))
            _to_building(root, tid, "fix")
            return 200, {"ok": True, "status": "ready", "stage": "building"}
        if op == "skip_findings":
            if st != "in-review" or ask.get("kind") != "findings":
                return bad("Ticket " + tid + " has no review findings to skip.")
            return _request_delivery(root, tid, dict(sf["review"], state="skipped-findings"))
        if op == "deliver_again":
            if st != "delivering" or ask.get("kind") != "deliver-failed":
                return bad("No failed delivery to retry.")
            return _start_deliver(root, tid, hooks)
        if op == "missing":
            if st != "delivering" or ask.get("kind") not in ("missing", "deliver-failed"):
                return bad("No delivery decision is pending.")
            ch = str(args.get("choice") or "")
            if ch == "self":
                items = sf.get("missingItems") or []
                waived = set(sf.get("waived") or [])
                if any("screenshots" in i for i in items):
                    waived.add("screenshots")
                if any("skipped" in i for i in items):
                    waived.add("skipped-checks")
                if ask.get("kind") == "deliver-failed":
                    set_status(root, tid, "done", stage="done", ask=None, note="PR opened by the owner")
                    return 200, {"ok": True, "status": "done"}
                set_status(root, tid, "delivering", stage="deliver", waived=sorted(waived), ask=None)
                return _start_deliver(root, tid, hooks)
            if ch == "ticket":
                append_rd(root, tid, "Addendum: missing before delivery", "Delivery was held: " + "; ".join(sf.get("missingItems") or ["something required"]) + ".\nDo it on the same branch, then the ticket is reviewed and delivered again.")
                _to_building(root, tid, "missing")
                return 200, {"ok": True, "status": "ready", "stage": "building"}
            if ch == "done":
                set_status(root, tid, "done", stage="done", ask=None, note="skipped delivery")
                return 200, {"ok": True, "status": "done"}
            return bad("Choose self, ticket or done.")
        if op == "needs_ok":
            if (sf.get("ask") or {}).get("kind") != "needs":
                return bad("Ticket " + tid + " is not waiting for its needs to be answered.")
            set_status(root, tid, st, stage=sf.get("stage"), ask=None, needsOk=True)
            return 200, {"ok": True, "status": st}
        if op == "note":
            note = str(args.get("note") or "").strip()
            if st != "done":
                return bad("Ticket " + tid + " is '" + st + "': a note re-opens a Done ticket only.")
            if not note:
                return bad("Write what is wrong first.")
            append_rd(root, tid, "Addendum (re-opened " + now() + ")", note[:4000])
            _to_building(root, tid, "reopen")
            return 200, {"ok": True, "status": "ready", "stage": "building"}
        if op == "retry":
            if st not in NEED:
                return bad("Ticket " + tid + " is '" + st + "', not needs-you.")
            stg = stage_of(st, sf)
            target = ENTRY_STATUS.get(stg, "ready")
            set_status(root, tid, target, stage=stg, review=None if stg == "review" else sf.get("review"))
            if stg == "building":
                reset_ledger(root, tid)
            return 200, {"ok": True, "status": target, "stage": stg}
    return 400, {"error": "Unknown operation '" + op + "'."}


# ---------------------------------------------------------------- tick + annotate
def live_tickets(root):
    try:
        ws = _sessions()
        return {s["ticket"] for s in ws.live() if ws.canonical(s["root"]) == ws.canonical(root)}
    except Exception:
        return set()


GONE_AFTER = 90  # seconds a design or review may show as running with no process before it counts as failed
DELIVER_MAX = 30 * 60  # opening a pull request never takes this long
_GONE = {}


def job_gone(root, tid, kind, at):
    """True when the designer or reviewer of this ticket is no longer running (the app was closed or restarted under it), seen twice
    GONE_AFTER seconds apart: its result may arrive a moment after the process ends. An unreadable process list proves nothing."""
    key = (str(root), tid, kind, at)
    try:
        ws = _sessions()
        jobs = ws.helper_jobs(root)
        if not ws.HELPERS_KNOWN or (kind, tid) in jobs or time.time() - _ts(at) < GONE_AFTER:
            _GONE.pop(key, None)
            return False
    except Exception:
        return False
    return time.time() - _GONE.setdefault(key, time.time()) >= GONE_AFTER


def _mtime(p):
    try:
        return Path(p).stat().st_mtime
    except OSError:
        return 0.0


def _ts(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return 0.0


GUARDED = ("in-review", "delivering", "done")  # statuses only the engine may enter (review, deliver, done are its stages)
GUARD_GRACE = 10  # seconds: a writer that went through set_status is mid-write (board first, stage file last)


def guard(root, now_ts=None):
    """Cheap engine guard: a board row in a stage-owned status (in-review / delivering / done) that the engine did not put there
    (its own record says otherwise) was set by something else, e.g. an agent ignoring its rules. Logged to job/stage/violations.log
    and put back to the engine's last known status. Never touches a ticket whose engine history is empty (a legacy ticket), and
    waits GUARD_GRACE seconds after the last board write so a writer going through set_status is never fought. Returns the fixed ids."""
    fixed = []
    try:
        if (now_ts or time.time()) - _mtime(board_path(root)) < GUARD_GRACE:
            return fixed
    except Exception:
        return fixed
    for r in rows(root):
        tid, st = r["id"], r["status"]
        if st not in GUARDED:
            continue
        sf = load_sf(root, tid)
        eng = (sf.get("status") or "").lower()
        if not sf.get("history") or eng not in STATUSES or eng == st:
            continue
        try:
            with open(Path(root) / "job" / "stage" / "violations.log", "a", encoding="utf-8") as f:
                f.write("%s %s board=%s engine=%s: not set by the engine, restored\n" % (now(), tid, st, eng))
            set_status(root, tid, eng, stage=sf.get("stage") if sf.get("stage") in STAGES else None, keep_ask=True)
            fixed.append(tid)
        except Exception:
            pass
    return fixed


def tick(root, live=None, hooks=None):
    """Zero-token advance of every ticket whose work is finished. Returns the list of what moved."""
    moved = []
    live = live_tickets(root) if live is None else set(live)
    guard(root)
    for r in rows(root):
        tid, st = r["id"], r["status"]
        try:
            sf = load_sf(root, tid, for_edit=True)
        except ValueError:
            continue  # preserve this ticket and continue advancing the rest of the board
        d = tdir(root, tid)
        ev = None
        helper = {"designing": "design", "in-review": "review"}.get(st)
        if helper and (sf.get(helper) or {}).get("state") == "queued" and getattr(hooks, helper, None):
            with _LOCK:
                if load_sf(root, tid) != sf or (row(root, tid) or {}).get("status") != st:
                    continue  # another tick or action already handled this request
                task = sf[helper]
                _, result = _start_helper(root, tid, helper, hooks, "", queued=True,
                                          by=task.get("by") or "claude", model=task.get("model") or "")
                if not result["queued"]:
                    moved.append((tid, "queued designer started" if helper == "design" else "queued review started"))
            continue
        if st == "draft" and sf.get("status") == "specifying":
            ev = ("plan_done", {})  # the planner writes `draft` when its spec is finished
        elif st == "designing" and (sf.get("design") or {}).get("state") == "running" and d:
            # the dashboard fires design_done from a thread tied to the designer process it started; if the dashboard restarted meanwhile
            # that thread is gone and the stage stays "running" for ever. The designer's own heartbeat is the file proof it finished.
            beat = read_json(Path(root) / "job" / ("status-designer-" + tid + ".json"))
            at = _ts((sf.get("design") or {}).get("at", ""))
            if str(beat.get("phase", "")).lower() == "done" and _mtime(Path(root) / "job" / ("status-designer-" + tid + ".json")) > at and (d / "mockup.html").is_file() and _mtime(d / "mockup.html") > at:
                ev = ("design_done", {})
            elif job_gone(root, tid, "mockup", (sf.get("design") or {}).get("at", "")):
                set_status(root, tid, "designing", stage="design", design={"state": "failed", "at": now()})
                moved.append((tid, "the designer is gone: design it again or skip it"))
                continue
        elif st == "in-progress" and tid not in live and d:
            res = d / "results.json"
            if res.is_file() and _mtime(res) > _ts(sf.get("at", "")) and read_json(res).get("finishedAt"):
                ev = ("worker_done", {})
        elif st == "in-review" and (sf.get("review") or {}).get("state") == "running":
            rv = read_json(Path(root) / "job" / ("review-" + tid + ".json"))
            if rv.get("state") in ("clean", "findings", "failed") and _ts(rv.get("finishedAt", "")) >= _ts((sf.get("review") or {}).get("at", "")):
                text = ""
                try:
                    text = (d / "review.md").read_text(encoding="utf-8") if d else ""
                except OSError:
                    pass
                ev = ("review_result", {"state": rv["state"], "findings": rv.get("findings", 0), "text": text})
            elif job_gone(root, tid, "review", (sf.get("review") or {}).get("at", "")):
                ev = ("review_result", {"state": "failed", "findings": 0, "text": "The review stopped before it was finished (Workov was closed or restarted)."})
        elif st == "delivering" and (sf.get("deliver") or {}).get("state") == "running" and time.time() - _ts((sf.get("deliver") or {}).get("at", "")) > DELIVER_MAX:
            ev = ("deliver_result", {"ok": False, "error": "Opening the pull request stopped before it was finished (Workov was closed or restarted)."})
        elif st == "delivering" and not sf.get("ask") and (sf.get("deliver") or {}).get("state") != "running":
            with _LOCK:
                current = load_sf(root, tid)
                if (current != sf or (row(root, tid) or {}).get("status") != "delivering"):
                    continue
                code, body = _start_deliver(root, tid, hooks)
                if body.get("started") or body.get("asked") or code != 200:
                    moved.append((tid, body.get("error", "delivery advanced")))
            continue
        if ev:
            code, body = event(root, tid, ev[0], ev[1], hooks)
            if code == 200:
                moved.append((tid, ev[0] + " -> " + str(body.get("status"))))
    return moved


def annotate(root, tickets, ctx=None):
    """Adds stage fields to the server's ticket dicts (id, status): stage, needsYou, ask, waits, prUrl, actions."""
    ctx = ctx or {}
    board = {r["id"]: r for r in rows(root)}
    status_by_id = {tid: r["status"] for tid, r in board.items()}
    status_by_id.update({t["id"]: str(t["status"]).lower() for t in tickets if t.get("status")})
    paused = paused_set(root)
    for t in tickets:
        tid, st = t["id"], str(t.get("status", "")).lower()
        sf = load_sf(root, tid)
        stg = stage_of(st, sf)
        ask = sf.get("ask") or None
        runs = t.get("runs") or board.get(tid, {}).get("runs", "")
        waits = [d for d in deps_of(runs) if status_by_id.get(d) != "done"]
        acts = []
        review = sf.get("review") or {}
        # Older failed attempts did not persist the named model. Let the owner select it again.
        missing_model = (ask and ask.get("kind") == "review-failed" and review.get("by") == "model" and not review.get("model"))
        if st in NEED:
            acts = [{"op": "retry", "label": "Retry", "primary": True}]
        elif ask and not missing_model:
            acts = list(ask.get("choices") or [])
        elif st == "draft":
            acts = [{"op": "dispatch", "label": "Dispatch", "primary": True}]
        elif st == "designing":
            if (sf.get("design") or {}).get("state") == "review":
                acts = [{"op": "approve_design", "label": "Approve mockup", "primary": True}, {"op": "design_changes", "type": "changes", "label": "Request changes", "title": "Request changes to the mockup", "hint": "What should the designer change? It revises the mockup and asks you again."}]
            elif (sf.get("design") or {}).get("state") not in ("running", "queued"):
                acts = [{"op": "design", "label": "Design", "primary": True}, {"op": "skip_design", "label": "Skip design"}]
        elif st == "todo":
            acts = [{"op": "dispatch", "label": "Dispatch", "primary": True, "disabled": bool(waits), "why": ("Waits for " + ", ".join(waits)) if waits else ""}]
        elif st == "in-review" and (sf.get("review") or {}).get("state") not in ("running", "queued"):
            acts = [{"op": "review", "type": "review-menu", "label": "Review", "options": dict(ctx.get("reviewOptions") or {}, incomplete=incomplete_note(root, tid))}]
        elif st == "done":
            acts = [{"op": "note", "type": "note", "label": "Re-open with a note"}]
        is_paused = tid in paused
        if is_paused:
            acts = [{"op": "resume", "label": "Resume", "primary": True}] + [a for a in acts if a.get("op") not in ("dispatch",)]
        elif st in ("ready", "in-progress", "specifying"):
            acts = list(acts) + [{"op": "pause", "label": "Pause"}]
        t.update({"paused": is_paused, "stage": stg, "needsYou": st in NEED or bool(ask), "ask": ({"kind": ask.get("kind"), "text": ask.get("text")} if ask else None),
                  "waits": waits, "prUrl": sf.get("prUrl") or "", "actions": acts,
                  "stageState": {k: (sf.get(k) or {}).get("state") for k in ("design", "review", "deliver") if sf.get(k)}})
    return tickets


class Hooks:
    """Base for the side effects that start a process: designer, reviewer, PR. Subclass and pass to act/event/tick."""
    design = review = deliver = None


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd, root = argv[1], argv[2]
    if cmd == "act" and len(argv) >= 5:
        args = json.loads(argv[5]) if len(argv) > 5 else {}
        code, body = act(root, argv[3], argv[4], args)
        print(json.dumps(body))
        return 0 if code == 200 else 1
    if cmd == "tick":
        for m in tick(root):
            print(m[0] + ": " + m[1])
        return 0
    if cmd == "show":
        ts = [{"id": r["id"], "status": r["status"], "runs": r["runs"]} for r in rows(root)]
        for t in annotate(root, ts):
            print(t["id"], t["status"], "->", t["stage"], "NEEDS YOU" if t["needsYou"] else "", [a["label"] for a in t["actions"]])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
