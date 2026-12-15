// Workov: the ticket's Timeline shows the Claude worker's steps, not only the planner and designer logs.
// A worker on Claude Code writes its stream-json to job/logs/<NNN>-worker-run.log; only <NNN>-planner.log and <NNN>-designer.log were read,
// so the Timeline of a ticket built by a Claude worker showed the old planner run and nothing of the worker. Now each run of
// the worker log (a run starts at its `system init` event) is a "worker" agent in the Timeline: its text, tool calls with their results,
// and its end. Apply after claude-steps. Idempotent.
const fs = require('fs');
const S = '.claude/scripts/dashboard-server.py';
let s = fs.readFileSync(S, 'utf8').replace(/\r\n/g, '\n');
if (!s.includes('wv-claude-worker-steps')) {
  const a = '    return agents\n\n\ndef wv_opencode_steps(';
  if (!s.includes(a)) throw new Error('anchor missing');
  s = s.replace(a, () => '    try:\n        agents += wv_claude_worker_agents(ticket, base, limit)  # wv-claude-worker-steps\n    except Exception as e:\n        print("[wv] claude worker steps failed: " + str(e), file=sys.stderr)\n    return agents\n\n\ndef wv_opencode_steps(');
  const b = 'def wv_claude_log_agents(';
  s = s.replace(b, () => String.raw`def wv_claude_worker_agents(ticket, base, limit=300):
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
    newest = max(body.rfind('{"event": "init"'), body.rfind('{"event":"init"'), body.rfind('{"type":"system","subtype":"init"'))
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


` + b);
  fs.writeFileSync(S, s);
}
console.log('claude-worker-steps: applied');
