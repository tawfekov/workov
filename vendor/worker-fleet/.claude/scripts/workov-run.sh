#!/usr/bin/env bash
# workov-run.sh: one command to build every ready ticket.
#
#   bash .claude/scripts/workov-run.sh <codex|claude|opencode> [--dry-run] [--allow-commits]
#
# Check the board, command and project trust before starting any services.
# Start the dashboard from this shell so it can outlive the agent session.
# Use --allow-commits only to explicitly authorize Git writes for a Codex run.
#
# --dry-run runs the checks and prints the command, but starts nothing.
# Exit codes: 0 done (or nothing to do), 1 preflight refused, 2 usage error.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$REPO_ROOT"

usage() {
  cat <<'USAGE'
usage: bash .claude/scripts/workov-run.sh <codex|claude|opencode> [--dry-run] [--allow-commits]

  codex      run the router with the Codex CLI ($router or $fleet skill)
  claude     run the router with Claude Code (claude --agent router)
  opencode   run the router with OpenCode (opencode --agent router)
  --allow-commits  explicitly permit branches, worktrees, commits and merges for this Codex run
  --dry-run  run the checks and print the command, but start nothing
USAGE
}

HARNESS=""
DRY_RUN=0
ALLOW_COMMITS=0
for arg in "$@"; do
  case "$arg" in
    codex|claude|opencode) HARNESS="$arg" ;;
    --allow-commits) ALLOW_COMMITS=1 ;;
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

if [ "$ALLOW_COMMITS" -eq 1 ] && [ "$HARNESS" != codex ]; then
  echo "workov-run.sh: --allow-commits applies only to Codex" >&2
  exit 2
fi

BOARD="specs/tickets/BOARD.md"
CONFIG="specs/worker-fleet.config.json"
GIT_PERMISSION='Where project rules allow an explicit exception, I authorize Workov agents to create branches and worktrees, commit and merge locally for this run.'
TASK='Build all ready tickets on the board.'

say() { echo "workov-run: $*"; }

launch_router() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf 'workov-run: would run:'
    printf ' %q' "$@"
    printf '\n'
    exit 0
  fi
  say "starting the router ($HARNESS)..."
  exec "$@"
}

# --- preflight -------------------------------------------------------------
if ! git rev-parse --git-dir >/dev/null 2>&1; then
  echo "workov-run.sh: $REPO_ROOT is not a git repository" >&2
  exit 1
fi
if [ ! -f "$BOARD" ]; then
  echo "workov-run.sh: $BOARD not found. Write tickets first: /write-tickets (Codex: \$write-tickets)" >&2
  exit 1
fi

MODE="$(python3 -I "$SCRIPT_DIR/landing.py" launch)"
DIRTY="$(git status --porcelain --untracked-files=normal -- specs/tickets)"
if [ -n "$DIRTY" ] && [ "$MODE" != resume ]; then
  echo "workov-run.sh: specs/tickets/ has changes that are not committed:" >&2
  echo "$DIRTY" | sed 's/^/  /' >&2
  echo "Workers build in git worktrees, which contain only committed files. Commit the tickets first:" >&2
  echo "  git add specs && git commit -m \"Add tickets\"" >&2
  exit 1
fi

READY="$(grep -icE '^[[:space:]]*\|[^|]*\|[^|]*\|[[:space:]]*ready[[:space:]]*\|' "$BOARD" || true)"
if [ "$MODE" = resume ]; then
  TASK='Resume queued and claimed merge approvals only. Reconcile interrupted merges in Step 1.5, validate each pinned target and finish outstanding status and checker work. Do not dispatch new tickets in this run.'
  say "resuming queued and claimed merge approvals."
elif [ "${READY:-0}" -eq 0 ]; then
  say "no ready tickets on the board. Approve a draft first (dashboard: Approve & mark ready)."
  exit 0
else
  say "$READY ready ticket(s) on the board."
fi

# Resolve the command first. An unavailable CLI or refused trust must not
# leave a running server or public tunnel behind.
if ! command -v "$HARNESS" >/dev/null 2>&1; then
  echo "workov-run.sh: $HARNESS is not installed or not on PATH" >&2
  exit 1
fi

case "$HARNESS" in
  codex)
    SKILL='$router'
    if [ "$MODE" = fleet ] || [ "$MODE" = resume ]; then SKILL='$fleet'; fi
    PROMPT="$SKILL $TASK Use sub-agents for ticket work."
    if [ "$ALLOW_COMMITS" -eq 1 ]; then
      PROMPT="$PROMPT $GIT_PERMISSION"
    fi
    # Older releases support subagents but lack the exec --subagents and
    # --trust switches. Ask the installed CLI which flags it accepts.
    if ! CODEX_HELP="$(codex exec --help 2>&1)"; then
      echo "workov-run.sh: cannot read codex exec --help: $CODEX_HELP" >&2
      exit 1
    fi
    CMD=(codex exec)
    if [[ "$CODEX_HELP" =~ (^|[[:space:]])--subagents([[:space:]]|$) ]]; then
      CMD+=(--subagents)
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
except FileNotFoundError:
    cfg = {}
except (OSError, ValueError) as e:
    sys.exit("workov-run.sh: cannot read Codex trust settings: %s" % e)
proj = (cfg.get("projects") or {}).get(sys.argv[1]) or {}
print(proj.get("trust_level", "unknown"))' "$REPO_ROOT")"
    if [ "$TRUSTED" = "untrusted" ]; then
      echo "workov-run.sh: this project is explicitly untrusted. Review project trust in Codex." >&2
      exit 1
    elif [ "$TRUSTED" != "trusted" ]; then
      if [ "$DRY_RUN" -eq 0 ] && [ ! -t 0 ]; then
        echo "workov-run.sh: cannot verify Codex trust. Open codex in this project in a terminal first (trust detection requires Python 3.11+)." >&2
        exit 1
      fi
      if ! [[ "$CODEX_HELP" =~ (^|[[:space:]])--trust([[:space:]]|$) ]]; then
        # Leave services alone until the user sees the CLI's trust prompt.
        say "using interactive Codex for project trust. Start the dashboard separately if needed."
        launch_router codex "$PROMPT"
      elif [ "$DRY_RUN" -eq 1 ]; then
        say "would ask before saving Codex project trust with --trust."
        CMD+=(--trust)
      else
        printf 'Trust %s in Codex for this and future sessions, including its project settings? [y/N] ' "$REPO_ROOT"
        read -r answer
        case "$answer" in
          y|Y|yes|YES) CMD+=(--trust) ;;
          *) echo "workov-run.sh: project trust declined." >&2; exit 1 ;;
        esac
      fi
    fi
    CMD+=("$PROMPT")
    ;;
  claude)
    CMD=(claude --agent router --name router --permission-mode auto "$TASK")
    ;;
  opencode)
    CMD=(opencode --agent router --prompt "$TASK")
    ;;
esac

# --- dashboard -------------------------------------------------------------
DASH_ENABLED="$(python3 -I -c '
import json, sys
try:
    with open(sys.argv[1]) as f:
        dashboard = json.load(f).get("dashboard", {})
    print("yes" if dashboard.get("enabled", True) and dashboard.get("autoStartWithRouter", True) else "no")
except (OSError, ValueError, AttributeError) as e:
    sys.exit("workov-run.sh: cannot read dashboard settings: %s" % e)' "$CONFIG")"
if [ "$DASH_ENABLED" = "yes" ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    say "would start the dashboard: bash .claude/scripts/start-dashboard.sh"
  elif ! bash "$SCRIPT_DIR/start-dashboard.sh"; then
    say "warning: the dashboard did not start; the USD budget cap is off for this run (turn caps still apply)."
  fi
else
  say "automatic dashboard startup disabled in $CONFIG."
fi

# --- unpriced models -------------------------------------------------------
UNKNOWN="$(python3 -I -c 'import json, subprocess, sys
try:
    output = subprocess.check_output([sys.executable, "-I", sys.argv[1], "all"],
                                     stderr=subprocess.DEVNULL, timeout=60)
    for model in json.loads(output).get("unknownModels") or []:
        print(model)
except (OSError, subprocess.SubprocessError, ValueError):
    print("workov-run: warning: could not check model prices", file=sys.stderr)' "$SCRIPT_DIR/telemetry.py")"
if [ -n "$UNKNOWN" ]; then
  while IFS= read -r m; do
    say "warning: model '$m' has no price, so it is counted at the highest price per token category. Set it with: python3 .claude/scripts/apply-setup.py --rate $m=<in>/<out>   (USD per 1M tokens)"
  done <<< "$UNKNOWN"
fi

launch_router "${CMD[@]}"
