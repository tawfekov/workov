#!/usr/bin/env bash
# delegate-task.sh: Bridge script for Claude Code agents to delegate tasks to Codex or OpenCode CLI.
# Usage:
#   .claude/scripts/delegate-task.sh <codex|opencode> <review|exec|run> "<instruction>" [file-or-diff]
set -euo pipefail

TARGET="${1:-codex}"
ACTION="${2:-review}"
INSTRUCTION="${3:-}"
EXTRA_INPUT="${4:-}"

if [ -z "$INSTRUCTION" ]; then
  echo "Usage: $0 <codex|opencode> <review|exec|run> "<instruction>" [file-or-diff]" >&2
  exit 1
fi

echo "=== Delegating Task to $TARGET ($ACTION) ===" >&2

CONTEXT=""
if [ -n "$EXTRA_INPUT" ] && [ -f "$EXTRA_INPUT" ]; then
  CONTEXT=$(cat "$EXTRA_INPUT")
elif [ -n "$EXTRA_INPUT" ]; then
  CONTEXT="$EXTRA_INPUT"
elif [ "$ACTION" = "review" ]; then
  GIT_STAT=$(git status --short 2>/dev/null || true)
  GIT_DIFF=$(git diff HEAD 2>/dev/null | head -c 60000 || true)
  if [ -n "$GIT_STAT" ] || [ -n "$GIT_DIFF" ]; then
    CONTEXT="Git Status:
$GIT_STAT

Git Diff:
$GIT_DIFF"
  fi
fi

FULL_PROMPT="$INSTRUCTION"
if [ -n "$CONTEXT" ]; then
  FULL_PROMPT="$INSTRUCTION

--- CONTEXT / CODE DIFF ---
$CONTEXT"
fi

case "$TARGET" in
  codex)
    # Codex sets CODEX_THREAD_ID in its tool calls. A nested codex cannot start
    # inside Codex's sandbox (it fails writing ~/.codex), so skip cleanly; the
    # worker and reviewer already fall back to doing the task themselves.
    if [ -n "${CODEX_THREAD_ID:-}" ]; then
      echo "delegate-task.sh: skipped: already running inside Codex (a nested codex cannot start in its sandbox); do the task yourself." >&2
      exit 75
    fi
    if ! command -v codex >/dev/null 2>&1; then
      echo "ERROR: OpenAI Codex CLI ('codex') is not installed or not in PATH." >&2
      echo "Please install codex or set delegateCli: "none" in specs/worker-fleet.config.json." >&2
      exit 127
    fi

    if [ "$ACTION" = "exec" ]; then
      # --full-auto was removed in codex-cli 0.179; -s workspace-write is the same sandbox
      # (writes limited to the working tree) without the old flag.
      codex exec -s workspace-write "$FULL_PROMPT"
    else
      # A review must stay read-only: no fallback to an unsandboxed run, and
      # Codex's own errors stay visible on stderr.
      codex exec --sandbox read-only "$FULL_PROMPT"
    fi
    ;;

  opencode)
    if ! command -v opencode >/dev/null 2>&1; then
      echo "ERROR: OpenCode CLI ('opencode') is not installed or not in PATH." >&2
      echo "Please install opencode or set delegateCli: "none" in specs/worker-fleet.config.json." >&2
      exit 127
    fi

    MODEL_ARG=()
    if [ -n "${OPENCODE_MODEL:-}" ]; then
      MODEL_ARG=(-m "$OPENCODE_MODEL")
    fi

    opencode run "${MODEL_ARG[@]}" "$FULL_PROMPT"
    ;;

  copilot|kilo|antigravity|claude)
    # Workov: command lines come from .claude/scripts/implementers.json ({prompt} is replaced).
    SPEC="$(dirname "$0")/implementers.json"
    PROMPT="$FULL_PROMPT" node -e '
      const spec = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"))[process.argv[2]];
      if (!Array.isArray(spec)) { console.error("no command for " + process.argv[2] + " in implementers.json"); process.exit(1); }
      const args = spec.map((a) => a.split("{prompt}").join(process.env.PROMPT));
      const r = require("child_process").spawnSync(args[0], args.slice(1), { stdio: "inherit" });
      if (r.error) { console.error("ERROR: " + args[0] + " is not installed or not in PATH"); process.exit(127); }
      process.exit(r.status ?? 1);
    ' "$SPEC" "$TARGET"
    ;;

  *)
    echo "ERROR: Unsupported delegation target '$TARGET'. Allowed: codex, opencode, copilot, kilo, antigravity, claude" >&2
    exit 1
    ;;
esac
