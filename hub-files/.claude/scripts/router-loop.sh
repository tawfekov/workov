#!/usr/bin/env bash
# Workov: THE router. One loop and one OpenCode router session serve every project registered in ~/.workov/fleets.json,
# one project per cycle. `opencode run --agent router` ends when the router finishes one cycle and cannot be woken on Windows,
# so this loop starts the next cycle every WV_ROUTER_INTERVAL seconds (default 90) for as long as any project needs the
# router, then exits. wv-turn.py --pick chooses the project (fair turns, one worker at a time on the computer) and the cycle
# message names it. The permission plugin (.opencode/wv/router-scope.mjs) keeps the router inside that project's folder.
# It runs from the hub only (the folder whose dashboard serves the board); another project's folder does nothing.
# Usage: bash .claude/scripts/router-loop.sh
set -u
cd "$(git rev-parse --show-toplevel)" || exit 2
HOME_DIR="$HOME/.workov"
HERE="$(cygpath -m "$(pwd)" 2>/dev/null || pwd)"
# Give manual starts the same unambiguous process identity as dashboard starts.
case "$0" in
  /*|[A-Za-z]:[\\/]*) ;;
  *) exec bash "$HERE/.claude/scripts/router-loop.sh" "$@" ;;
esac
HUB="$(python3 -I - "$HOME_DIR/hub.json" <<'PYHUB'
import json, sys
try:
    print(str(json.load(open(sys.argv[1], encoding="utf-8-sig")).get("root", "")).replace(chr(92), "/").rstrip("/"))
except Exception:
    pass
PYHUB
)"
HUB="$(printf '%s' "$HUB" | tr -d '\r')"
lower() { printf '%s' "$1" | tr 'A-Z' 'a-z'; }
SAME="$(python3 -I -c "import os,sys;print(int(os.path.exists(sys.argv[1]) and os.path.samefile(sys.argv[1], sys.argv[2])))" "$HUB" "$HERE" 2>/dev/null | tr -d '\r\n')"
if [ -n "$HUB" ] && [ "$SAME" = "0" ] && [ -d "$HUB/job" ]; then
  echo "the one router runs from $HUB; nothing to do here"
  exit 0
fi
mkdir -p job
PIDFILE=job/router-loop.pid
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then echo "router loop already running (pid $(cat "$PIDFILE"))"; exit 0; fi
echo $$ > "$PIDFILE"
# when the loop ends (nothing left to do, or the fleet was stopped) nothing it started may keep running
# zero-token guard while the loop runs: one worker per ticket and one worker on the computer, enforced every 20 s, not once per
# (slow) router cycle, so a duplicate dispatch lives seconds, never minutes
( while sleep 20; do python3 -I "$HOME/.wv-bin/wv-sessions.py" reap >/dev/null 2>&1; python3 -I "$HOME/.wv-bin/wv-gate.py" >/dev/null 2>&1; python3 -I "$HOME/.wv-bin/wv-dispatch.py" >/dev/null 2>&1; python3 -I "$HOME/.wv-bin/wv-adopt.py" >/dev/null 2>&1; python3 -I "$HOME/.wv-bin/wv-plan.py" >/dev/null 2>&1; done ) &
GUARD_PID=$!
trap 'kill "$GUARD_PID" 2>/dev/null; rm -f "$PIDFILE" "$HOME_DIR/router-project.json"; python3 -I "$HOME/.wv-bin/wv-stop.py" >/dev/null 2>&1' EXIT
INTERVAL="${WV_ROUTER_INTERVAL:-90}"
export WV_APPROVALS="${WV_APPROVALS:-auto}"
# heavy pnpm/npm commands (test, lint, build, install) wait their turn machine-wide
export PATH="$HOME/.wv-bin:$PATH"
# bash agents call the real pnpm/ng directly; this makes them go through the same lock
export BASH_ENV="$HOME/.wv-bin/wv-bashenv.sh"

# one worker at a time across every project: tell the router when another project's worker is running
busy_note() {
  local b
  b="$(python3 -I "$HOME/.wv-bin/wv-busy.py" "$1" 2>/dev/null | tr -d '\r')"
  [ -n "$b" ] && printf ' DISPATCH PAUSED: this computer runs one worker at a time and %s has a worker running. Do not start any worker this cycle (no new dispatch, no new worktree); keep reconciling and answering decisions, and say in your one summary line that dispatch is waiting for %s.' "$b" "$b"
  return 0
}
# a worker session that is already running for a ticket of this project must be adopted, never dispatched a second time
live_note() {
  local t
  t="$(python3 -I "$HOME/.wv-bin/wv-sessions.py" live "$1" 2>/dev/null | cut -f2 | sort -u | tr -s '[:space:]' ' ')"
  [ -n "$t" ] && printf ' A WORKER IS ALREADY RUNNING for ticket(s) %s of this project. Do NOT dispatch or spawn another worker for them and do NOT mark them failed: set the board row to in-progress if it is still ready, record it in the ledger (dispatched, attempt 1 unless it is a retry you started), and only watch it.' "$t"
  return 0
}
# workers are sessions of their own, started by the fleet (wv-dispatch.py), not subagents of the router: the router must never spawn one
workers_note() {
  printf ' WORKERS ARE NOT YOURS: the fleet starts every worker itself (a separate session per ticket) and records it in the ledger and on the board. NEVER spawn a worker, teammate or any long-running subagent and never wait for a worker to finish: your cycle is short. Do only the reconcile, verify, land, decision and intent work, then end your turn.'
  return 0
}
latest_router_session() {
  python3 -I - "$(cygpath -m "$NEUTRAL" 2>/dev/null || echo "$NEUTRAL")" <<'PY'
import os, sqlite3, sys
db = os.environ.get("OPENCODE_DB") or os.path.join(os.path.expanduser("~"), ".local", "share", "opencode", "opencode.db")
root = sys.argv[1].replace("\\", "/").rstrip("/").lower()
try:
    con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True, timeout=5)
    for sid, d in con.execute("SELECT id, directory FROM session_v2 WHERE agent = 'router' AND parent_id IS NULL ORDER BY time_created DESC LIMIT 20"):
        if (d or "").replace("\\", "/").rstrip("/").lower().endswith(root.split(":", 1)[-1]):
            print(sid); break
except Exception:
    pass
PY
}
# The router runs from a neutral folder that belongs to no project, so a relative path it writes by mistake can never touch a
# project's files (it lands here, harmlessly). Its agent files and model settings are copied from this hub every cycle.
# Where the Workov DATA lives (hub, projects, router, archive): env WORKOV_HOME, else "root" in ~/.workov/location.json, else ~/Workov.
# location.json may also hold "hub" and/or "fleets" for just those two folders.  Usage: wv_loc root|hub|fleets|router
wv_loc() {
  local k="$1" f="$HOME/.workov/location.json" r v=""
  _wv_j() { sed -n "s/.*\"$1\"[[:space:]]*:[[:space:]]*\"\\([^\"]*\\)\".*/\\1/p" "$f" 2>/dev/null | head -n1 | sed 's#\\#/#g;s#//*#/#g;s#/$##'; }
  r="${WORKOV_HOME:-}"; [ -n "$r" ] || r="$(_wv_j root)"; [ -n "$r" ] || r="$HOME/Workov"
  case "$k" in hub|fleets) [ -n "${WORKOV_HOME:-}" ] || v="$(_wv_j "$k")" ;; esac
  [ "$k" = root ] && { printf '%s' "$r"; return; }
  printf '%s' "${v:-${r%/}/$k}"
}
NEUTRAL="${WV_ROUTER_HOME:-$(wv_loc router)}"
mkdir -p "$NEUTRAL/.opencode" "$NEUTRAL/job"
[ -d "$NEUTRAL/.git" ] || git -C "$NEUTRAL" init -q 2>/dev/null
sync_router() {
  rm -rf "$NEUTRAL/.opencode/agents" && cp -r "$HERE/.opencode/agents" "$NEUTRAL/.opencode/agents" 2>/dev/null
  cp "$HERE/opencode.json" "$NEUTRAL/opencode.json" 2>/dev/null
  # the permission policy for the router and every worker it runs from here (denies, one worker at a time), whatever env the OpenCode service has
  mkdir -p "$NEUTRAL/.opencode/plugins" && cp "$HERE/.opencode/plugins/approvals.js" "$NEUTRAL/.opencode/plugins/approvals.js" 2>/dev/null
  : > "$NEUTRAL/.wv-router"
  return 0
}
oc() { ( cd "$NEUTRAL" && opencode "$@" ); }
# wv-claude-runtime: the router runs on Claude (your plan) when models.router.runtime is "claude" in the hub config (set on the
# dashboard, Providers > Agents), and on Codex (your ChatGPT plan) when it is "codex". It is read every cycle, so a switch applies from the
# next cycle. router_runtime prints "claude <model>", "codex <model>" or "opencode". The OpenCode path below is unchanged.
router_runtime() {
  python3 -I - "$HERE/specs/worker-fleet.config.json" <<'PYRT'
import json, re, sys
try:
    r = (json.load(open(sys.argv[1], encoding="utf-8-sig")).get("models") or {}).get("router") or {}
    rt, first = r.get("runtime"), {"claude": "sonnet", "codex": "default"}
    m = str((r.get(rt) or {}).get("model") or first[rt]) if rt in first else ""
    print(rt + " " + (m if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", m) else first[rt]) if rt in first else "opencode")
except Exception:
    print("opencode")
PYRT
}
CSID_FILE="$NEUTRAL/job/router-claude-session"
CFILTER="$NEUTRAL/job/router-claude-filter.py"
# turns Claude's stream-json into short log lines, remembers the session id for --resume, exits 1 when the cycle did not finish cleanly
cat > "$CFILTER" <<'PYFILTER'
import json, os, sys
sidfile, ok, seen = sys.argv[1], False, False
def say(t):
    print(t[:400].replace("\r", ""), flush=True)
for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    try:
        e = json.loads(raw)
    except ValueError:
        say("router (claude): " + raw)
        continue
    if not isinstance(e, dict):
        continue
    t = e.get("type")
    if e.get("session_id") and not seen:
        seen = True
        try:
            open(sidfile, "w", encoding="utf-8").write(str(e["session_id"]))
        except OSError:
            pass
        say("[router-loop] router session: " + str(e["session_id"]) + " (claude)")
    if t == "assistant":
        for b in ((e.get("message") or {}).get("content") or []):
            if b.get("type") == "text" and b.get("text", "").strip():
                for ln in b["text"].strip().splitlines()[:6]:
                    if ln.strip():
                        say("router: " + ln.strip())
            elif b.get("type") == "tool_use":
                inp = b.get("input") or {}
                say("router: > " + str(b.get("name")) + " " + str(inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("description") or "")[:160])
    elif t == "result":
        bad = bool(e.get("is_error")) or str(e.get("subtype", "")).startswith("error")
        ok = not bad
        say("[router-loop] claude cycle " + ("done" if ok else "FAILED") + ": " + str(e.get("result") or e.get("subtype") or "")[:300] + " (turns " + str(e.get("num_turns", "?")) + ")")
sys.exit(0 if ok else 1)
PYFILTER
# one Claude router cycle: $1 prompt, $2 model, $3 project folder. Returns non-zero when it failed.
claude_cycle() {
  local sid rc1 rc2
  sid=""; [ -f "$CSID_FILE" ] && sid="$(tr -d '\r\n' < "$CSID_FILE")"
  ( cd "$NEUTRAL" && claude -p --agent router --model "$2" --permission-mode auto --output-format stream-json --verbose ${sid:+--resume "$sid"} --add-dir "$3" "$HERE" --strict-mcp-config "$1" ) 2>&1 | python3 -I "$CFILTER" "$CSID_FILE"
  local ps=("${PIPESTATUS[@]}"); rc1=${ps[0]:-1}; rc2=${ps[1]:-1}
  if [ "$rc1" != 0 ] || [ "$rc2" != 0 ]; then
    [ -n "$sid" ] && rm -f "$CSID_FILE"   # the next cycle starts a fresh session instead of resuming one that may be gone
    return 1
  fi
  return 0
}
sync_router_claude() {
  rm -rf "$NEUTRAL/.claude/agents" && mkdir -p "$NEUTRAL/.claude" && cp -r "$HERE/.claude/agents" "$NEUTRAL/.claude/agents" 2>/dev/null
  : > "$NEUTRAL/.wv-router"
  return 0
}
# wv-codex-runtime: one Codex router cycle, inside Codex's own sandbox: it may write its neutral folder, the project of this cycle (its .git is
# named because Codex keeps .git read-only otherwise), the hub and ~/.workov. Same arguments and result as claude_cycle.
XSID_FILE="$NEUTRAL/job/router-codex-session"
XFILTER="$NEUTRAL/job/router-codex-filter.py"
cat > "$XFILTER" <<'PYXFILTER'
import json, sys
sidfile, ok, last = sys.argv[1], False, ""
def say(t):
    print(t[:400].replace("\r", ""), flush=True)
for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    try:
        e = json.loads(raw)
    except ValueError:
        say("router (codex): " + raw)
        continue
    if not isinstance(e, dict):
        continue
    t, item = e.get("type"), e.get("item") if isinstance(e.get("item"), dict) else {}
    if t == "thread.started" and e.get("thread_id"):
        try:
            open(sidfile, "w", encoding="utf-8").write(str(e["thread_id"]))
        except OSError:
            pass
        say("[router-loop] router session: " + str(e["thread_id"]) + " (codex)")
    elif t == "item.started" and item.get("type") == "command_execution":
        say("router: > " + str(item.get("command") or "")[:160])
    elif t == "item.completed" and item.get("type") == "agent_message":
        last = str(item.get("text") or "").strip()
        for ln in last.splitlines()[:6]:
            if ln.strip():
                say("router: " + ln.strip())
    elif t == "turn.completed":
        ok = True
    elif t in ("turn.failed", "error"):
        ok = False
        err = e.get("error") if isinstance(e.get("error"), dict) else e
        last = str(err.get("message") or "unknown error")
say("[router-loop] codex cycle " + ("done" if ok else "FAILED") + ": " + (last or "no answer")[:300])
sys.exit(0 if ok else 1)
PYXFILTER
codex_cycle() {
  local sid rc1 rc2 d
  local args=(exec --json --skip-git-repo-check --sandbox workspace-write -c approval_policy=never -c sandbox_workspace_write.network_access=true -c agents.enabled=false)
  for d in "$3" "$3/.git" "$HERE" "$HERE/.git" "$(cygpath -m "$HOME_DIR" 2>/dev/null || echo "$HOME_DIR")"; do [ -d "$d" ] && args+=(--add-dir "$d"); done
  [ "$2" = default ] || args+=(-m "$2")
  sid=""; [ -f "$XSID_FILE" ] && sid="$(tr -d '\r\n' < "$XSID_FILE")"
  [ -n "$sid" ] && args+=(resume "$sid")
  # the prompt goes in through stdin; "You are the fleet router" is also how the telemetry knows whose tokens these are
  printf 'You are the fleet router. Read %s/.claude/agents/router.md in full first and follow it; where it names a tool you do not have, use your shell. %s' "$HERE" "$1" \
    | ( cd "$NEUTRAL" && codex "${args[@]}" - ) 2>&1 | python3 -I "$XFILTER" "$XSID_FILE"
  local ps=("${PIPESTATUS[@]}"); rc1=${ps[1]:-1}; rc2=${ps[2]:-1}
  if [ "$rc1" != 0 ] || [ "$rc2" != 0 ]; then
    rm -f "$XSID_FILE"   # the next cycle starts a fresh session instead of resuming one that may be gone
    return 1
  fi
  return 0
}
CFAILS=0
SID="${WV_ROUTER_SESSION:-}"
FIRST="Run the fleet for this project. Reconcile job/router-state.json first: a worker listed there may still be alive inside OpenCode (check its job/status.json heartbeat and its session) before you re-dispatch it. Dispatch every ready ticket, verify finished ones against eval.md, and land them per their Landing mode. Do one full cycle, then end your turn; you will be called again."
NEXT="Next router cycle for this project: reconcile, read worker heartbeats and results, dispatch ready tickets, verify and land finished ones, answer or record pending decisions. Then end your turn."
while true; do
  # one fleet, one worker: stop worker sessions that must not run (failed/done tickets, duplicates, a second worker), then
  # hand answers nobody is waiting for back to the pipeline, before the router looks at anything
  python3 -I "$HOME/.wv-bin/wv-sessions.py" reap 2>&1 | tr -d '\r' | sed 's/^/[router-loop] /'
  python3 -I "$HOME/.wv-bin/wv-gate.py" 2>&1 | sed 's/^/[router-loop] /'
  python3 -I "$HOME/.wv-bin/wv-plan.py" 2>&1 | sed 's/^/[router-loop] /'
  python3 -I "$HOME/.wv-bin/wv-settle.py" 2>&1 | tr -d '\r' | sed 's/^/[router-loop] /'
  PICK="$(python3 -I "$HOME/.wv-bin/wv-turn.py" --pick | tr -d '\r')"
  case "$PICK" in
    run*) ;;
    *) echo "[router-loop] ${PICK:-no project needs the router}: stopping"; break ;;
  esac
  NAME="$(printf '%s' "$PICK" | cut -f2)"
  ROOT="$(printf '%s' "$PICK" | cut -f3)"
  printf '{"name": "%s", "root": "%s", "at": "%s"}\n' "$NAME" "$ROOT" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$HOME_DIR/router-project.json"
  CTX="PROJECT $NAME, HOME $ROOT. This cycle is only about this project. Every path in your instructions that starts with job/, specs/, .claude/ or .opencode/ means that path under HOME (use the absolute path), and every git or script command must name the project explicitly: git -C \"$ROOT\" ..., or a script by its absolute path with the project as an argument. Your shell is Windows PowerShell 5.1: NEVER chain commands with && or ||, never use bash-only syntax (export, heredocs, $(...), VAR=x cmd); run one simple command per call. For file work use your Read, Glob, Grep, Write and Edit tools instead of shell commands. Do not touch any other project."
  case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) ;; *) CTX="${CTX/ Your shell is Windows PowerShell*instead of shell commands./}" ;; esac
  echo "[router-loop] cycle for $NAME"
  RT="$(router_runtime | tr -d '\r')"
  case "$RT" in
  claude\ *)
    CM="${RT#claude }"
    echo "[router-loop] router on Claude ($CM)"
    CTXC="${CTX/ Your shell is Windows PowerShell*instead of shell commands./}"
    sync_router_claude
    if [ -s "$CSID_FILE" ]; then CMSG="$CTXC $NEXT"; else CMSG="$CTXC $FIRST"; fi
    if claude_cycle "$CMSG$(busy_note "$ROOT")$(live_note "$ROOT")$(workers_note)" "$CM" "$ROOT"; then
      CFAILS=0
    else
      CFAILS=$((CFAILS + 1))
      [ "$CFAILS" -gt 5 ] && CFAILS=5
      echo "[router-loop] the Claude router cycle failed ($CFAILS in a row); trying again in $((INTERVAL * (CFAILS + 1))) s"
      sleep $((INTERVAL * CFAILS))
    fi
    ;;
  codex\ *)
    CM="${RT#codex }"
    echo "[router-loop] router on Codex ($CM)"
    if [ -s "$XSID_FILE" ]; then CMSG="$CTX $NEXT"; else CMSG="$CTX $FIRST"; fi
    if codex_cycle "$CMSG$(busy_note "$ROOT")$(live_note "$ROOT")$(workers_note)" "$CM" "$ROOT"; then
      CFAILS=0
    else
      CFAILS=$((CFAILS + 1))
      [ "$CFAILS" -gt 5 ] && CFAILS=5
      echo "[router-loop] the Codex router cycle failed ($CFAILS in a row); trying again in $((INTERVAL * (CFAILS + 1))) s"
      sleep $((INTERVAL * CFAILS))
    fi
    ;;
  *)
    if [ -z "$SID" ]; then
      sync_router
      oc run --auto --agent router "$CTX $FIRST$(busy_note "$ROOT")$(live_note "$ROOT")$(workers_note)"
      SID="$(latest_router_session | tr -d '\r')"
      echo "[router-loop] router session: ${SID:-unknown}"
    else
      sync_router
      oc run --auto --agent router --session "$SID" "$CTX $NEXT$(busy_note "$ROOT")$(live_note "$ROOT")$(workers_note)"
    fi
    ;;
  esac
  # wake early when the dashboard queues a dispatch (job/control/_dispatch.json), instead of sleeping the whole interval
  waited=0
  while [ "$waited" -lt "$INTERVAL" ] && [ ! -f job/control/_dispatch.json ]; do sleep 3; waited=$((waited + 3)); done
done
echo "[router-loop] no project is specifying, ready, in progress or waiting for its answer to be forwarded: stopping"
