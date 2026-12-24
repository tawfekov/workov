#!/usr/bin/env bash
# workov-run.sh: one command to build every ready ticket.
#
#   bash .claude/scripts/workov-run.sh <codex|claude|opencode> [--dry-run]
#
# Steps, in order:
#   1. Preflight: refuse when specs/tickets/ has uncommitted or untracked files
#      (workers build in git worktrees, which only contain committed files),
#      and stop early when the board has no `ready` ticket.
#   2. Start this project's Fleet Control dashboard from THIS shell, so it
#      outlives the agent session (inside Codex a server would be killed).
#   3. Warn about models that have no price in telemetry.rates.
#   4. Launch the router in the chosen harness. For Codex it checks that the
#      project is trusted (so .codex/config.toml applies) and puts the commit
#      permission into the prompt, so a no-commit rule in a global AGENTS.md
#      does not stop the workers.
#
# --dry-run runs the checks and prints the command, but starts nothing.
# Exit codes: 0 done (or nothing to do), 1 preflight refused, 2 usage error.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$REPO_ROOT"

usage() {
  cat <<'USAGE'
usage: bash .claude/scripts/workov-run.sh <codex|claude|opencode> [--dry-run]

  codex      run the router with the Codex CLI ($router skill)
  claude     run the router with Claude Code (claude --agent router)
  opencode   run the router with OpenCode (opencode --agent router)
  --dry-run  run the checks and print the command, but start nothing
USAGE
}

HARNESS=""
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    codex|claude|opencode) HARNESS="$arg" ;;
    --dry-run) DRY_RUN=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "workov-run.sh: unknown argument: $arg" >&2; usage >&2; exit 2 ;;
  esac
done
if [ -z "$HARNESS" ]; then
  echo "workov-run.sh: name the harness: codex, claude or opencode" >&2
  usage >&2
  exit 2
fi

BOARD="specs/tickets/BOARD.md"
CONFIG="specs/workov.config.json"
OVERRIDE='In this repository you may create branches and worktrees, commit and merge: this explicitly overrides any no-commit rule for this request.'
TASK='Build all ready tickets on the board.'

say() { echo "workov-run: $*"; }

# --- 1. preflight -------------------------------------------------------------
if ! git rev-parse --git-dir >/dev/null 2>&1; then
  echo "workov-run.sh: $REPO_ROOT is not a git repository" >&2
  exit 1
fi
if [ ! -f "$BOARD" ]; then
  echo "workov-run.sh: $BOARD not found. Write tickets first: /write-tickets (Codex: \$write-tickets)" >&2
  exit 1
fi

DIRTY="$(git status --porcelain -- specs/tickets)"
if [ -n "$DIRTY" ]; then
  echo "workov-run.sh: specs/tickets/ has changes that are not committed:" >&2
  echo "$DIRTY" | sed 's/^/  /' >&2
  echo "Workers build in git worktrees, which contain only committed files. Commit the tickets first:" >&2
  echo "  git add specs && git commit -m \"Add tickets\"" >&2
  exit 1
fi

READY="$(grep -cE '^\|[^|]*\|[^|]*\|[[:space:]]*ready[[:space:]]*\|' "$BOARD" || true)"
if [ "${READY:-0}" -eq 0 ]; then
  say "no ready tickets on the board. Approve a draft first (dashboard: Approve & mark ready)."
  exit 0
fi
say "$READY ready ticket(s) on the board."

# --- 2. dashboard -------------------------------------------------------------
DASH_ENABLED="$(python3 -I -c 'import json,sys
try:
    d = json.load(open(sys.argv[1]))
    print("no" if (d.get("dashboard") or {}).get("enabled") is False else "yes")
except Exception:
    print("yes")' "$CONFIG")"
if [ "$DASH_ENABLED" = "yes" ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    say "would start the dashboard: bash .claude/scripts/start-dashboard.sh"
  elif ! bash "$SCRIPT_DIR/start-dashboard.sh"; then
    say "warning: the dashboard did not start; the USD budget cap is off for this run (turn caps still apply)."
  fi
else
  say "dashboard disabled in $CONFIG (dashboard.enabled is false)."
fi

# --- 3. unpriced models -------------------------------------------------------
UNKNOWN="$(timeout 60 python3 -I "$SCRIPT_DIR/telemetry.py" all 2>/dev/null | python3 -I -c 'import json,sys
try:
    print(" ".join(json.load(sys.stdin).get("unknownModels") or []))
except Exception:
    pass' || true)"
if [ -n "$UNKNOWN" ]; then
  for m in $UNKNOWN; do
    say "warning: model '$m' has no price, so it is counted at the most expensive rate. Set it with: python3 .claude/scripts/apply-setup.py --rate $m=<in>/<out>   (USD per 1M tokens)"
  done
fi

# --- 4. launch ----------------------------------------------------------------
CMD=()
case "$HARNESS" in
  codex)
    if ! command -v codex >/dev/null 2>&1; then
      echo "workov-run.sh: the Codex CLI ('codex') is not installed or not on PATH" >&2
      exit 1
    fi
    TRUSTED="$(python3 -I -c 'import os,sys
try:
    import tomllib
except ImportError:
    print("unknown"); sys.exit()
home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
try:
    with open(os.path.join(home, "config.toml"), "rb") as f:
        cfg = tomllib.load(f)
except Exception:
    print("no"); sys.exit()
proj = (cfg.get("projects") or {}).get(sys.argv[1]) or {}
print("yes" if proj.get("trust_level") == "trusted" else "no")' "$REPO_ROOT")"
    TRUST_FLAG=()
    if [ "$TRUSTED" = "yes" ]; then
      say "Codex trusts this project, so .codex/config.toml applies (git writes and local ports)."
    elif [ "$DRY_RUN" -eq 1 ]; then
      say "Codex does not trust this project yet: a real run asks you, then adds --trust."
      TRUST_FLAG=(--trust)
    elif [ -t 0 ]; then
      printf 'workov-run: Codex does not trust this project, so its sandbox blocks .git and local ports.\nTrust %s in Codex? [y/N] ' "$REPO_ROOT"
      read -r answer
      case "$answer" in
        y|Y|yes|YES) TRUST_FLAG=(--trust) ;;
        *) echo "workov-run.sh: not trusted; see 'Codex: worktree, commit or dashboard fails' in TROUBLESHOOTING.md" >&2; exit 1 ;;
      esac
    else
      echo "workov-run.sh: Codex does not trust this project and there is no terminal to ask. Run once in a terminal, or: codex exec --trust \"say ok\"" >&2
      exit 1
    fi
    CMD=(codex exec --subagents "${TRUST_FLAG[@]}" "\$router $TASK $OVERRIDE")
    ;;
  claude)
    CMD=(claude --agent router --name router --permission-mode auto "$TASK")
    ;;
  opencode)
    say "in OpenCode, type: $TASK"
    CMD=(opencode --agent router)
    ;;
esac

if [ "$DRY_RUN" -eq 1 ]; then
  printf 'workov-run: would run:'
  printf ' %q' "${CMD[@]}"
  printf '\n'
  exit 0
fi

say "starting the router ($HARNESS)..."
exec "${CMD[@]}"
