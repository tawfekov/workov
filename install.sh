#!/usr/bin/env bash
# wv-fleet installer: worker-fleet + the Workov layer (GitLab MR / Plane / Workov HR landing, OpenCode Go models,
# permission approvals, mockup tab, Copilot/Kilo/Antigravity implementers) + the /task ejad command.
#
#   bash install.sh <target-repo> [--worker-fleet <path-or-git-url>] [--install-commands|--no-command] [--no-setup]
#   bash install.sh --hub [dir]      the neutral hub (default <data folder>/hub): dashboard + router, no tickets, not a project
#
# --worker-fleet defaults to vendor/worker-fleet next to this script (a local checkout kept for exactly this,
# since worker-fleet has no package registry or public git URL of its own); pass a path or git URL to use another.
#
# --install-commands also installs the global Claude command and OpenCode plugin.
# --no-command skips even the shared runtime. Existing project and personal files are kept. Requires: git, bash, node, a real python 3; opencode for the fleet.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
TARGET=""; WF=""; DO_RUNTIME=1; DO_COMMAND=0; DO_SETUP=1; IN_PLACE=0; HUB_MODE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --worker-fleet) WF="$2"; shift 2 ;;
    --install-commands) DO_COMMAND=1; DO_RUNTIME=1; shift ;;
    --no-command) DO_COMMAND=0; DO_RUNTIME=0; shift ;;
    --no-setup) DO_SETUP=0; shift ;;
    --in-place) IN_PLACE=1; shift ;;
    --hub) HUB_MODE=1; IN_PLACE=1; shift ;;
    -h|--help) sed -n 2,13p "$0"; exit 0 ;;
    *) TARGET="$1"; shift ;;
  esac
done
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
for bin in git node; do command -v "$bin" >/dev/null || { echo "missing $bin" >&2; exit 2; }; done
# Windows ships a python3.exe/python.exe "app execution alias" stub under WindowsApps that sits on PATH ahead of a
# real install and does nothing but redirect to the Store, so `command -v python3` alone proves nothing here; a real
# interpreter must actually run code. Prefer python3, fall back to python, and use this resolved name everywhere below.
PY3=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 && [ "$("$cand" -c 'print(1)' 2>/dev/null)" = "1" ]; then PY3="$cand"; break; fi
done
[ -n "$PY3" ] || { echo "missing a working python 3 (python3/python on PATH resolve to Windows's App Store stub, not a real interpreter — install Python and make sure it comes first on PATH)" >&2; exit 2; }

files() { "$PY3" -I "$HERE/patches/install-files.py" "$@"; }
if [ "$HUB_MODE" = 0 ]; then files check "${TARGET:-.}"; fi
# --hub: the NEUTRAL hub (default <data folder>/hub, ~/Workov/hub unless set): the dashboard, the router loop, the shared config and the auth token live in a folder
# that belongs to no project and has no tickets. It is a git root (dashboard-server.py needs one) but is never listed in fleets.json.
if [ "$HUB_MODE" = 1 ]; then
  [ -n "$TARGET" ] || TARGET="${WV_HUB_DIR:-$(wv_loc hub)}"
  mkdir -p "$TARGET"
  if [ ! -e "$TARGET/.git" ]; then
    [ -z "$(ls -A "$TARGET")" ] || { echo "choose an empty directory for a new hub" >&2; exit 1; }
    git -C "$TARGET" init -q
    mkdir -p "$TARGET/specs/tickets"
    printf '# Ticket Board

The neutral Workov hub: no tickets live here. Every project keeps its own board in its own folder.

| #   | Title | Status | Mode | Prio | Runs |
| --- | --- | --- | --- | --- | --- |
' > "$TARGET/specs/tickets/BOARD.md"
    git -C "$TARGET" add specs/tickets/BOARD.md
    git -C "$TARGET" -c user.name=Workov -c user.email=workov@localhost commit -q -m "chore: neutral hub"
  fi
fi
[ -n "$TARGET" ] && [ -d "$TARGET/.git" -o -f "$TARGET/.git" ] || { echo "usage: bash install.sh <target-repo> [--worker-fleet <path-or-git-url>]" >&2; exit 2; }
if [ -z "$WF" ]; then
  [ -f "$HERE/vendor/worker-fleet/.claude/scripts/install.sh" ] || { echo "missing --worker-fleet <path-or-git-url>, and no vendored copy at $HERE/vendor/worker-fleet" >&2; exit 2; }
  WF="$HERE/vendor/worker-fleet"
fi
TARGET="$(cd "$TARGET" && pwd)"
# A project's fleet lives in its own managed folder (a clone under ~/Workov/fleets/<name>), so your working copy never
# gets fleet files, an edited opencode.json or a job/ folder. Work still reaches your repo the normal way: the fleet pushes
# a branch and opens a draft MR. A folder that already holds a fleet (specs/worker-fleet.config.json) is upgraded in place,
# and --in-place keeps the old behaviour of installing straight into the given repo.
if [ "$IN_PLACE" = 0 ] && { [ ! -f "$TARGET/specs/worker-fleet.config.json" ] || [ "${WV_ALWAYS_CLONE:-0}" = 1 ]; }; then
  FLEETS_DIR="${WV_FLEETS_DIR:-$(wv_loc fleets)}"
  NAME="${WV_PROJECT_NAME:-$(basename "$TARGET")}"
  FOLDER="$(printf %s "$NAME" | sed -e "s/[^A-Za-z0-9._-]\{1,\}/-/g")"  # no spaces in the folder name: agents quote such paths badly
  ORIGIN_URL="$(git -C "$TARGET" remote get-url origin 2>/dev/null || true)"
  # Two projects may share a folder name: a home belongs to this repo only when it was made from it, else the next free name is used.
  same_repo() { [ "$1" = "$2" ] || [ "$(printf %s "$1" | sed -E 's#^[a-z+]+://##; s#^[^@/]*@##; s#:#/#; s#/+$##; s#[.]git$##' | tr 'A-Z' 'a-z')" = "$(printf %s "$2" | sed -E 's#^[a-z+]+://##; s#^[^@/]*@##; s#:#/#; s#/+$##; s#[.]git$##' | tr 'A-Z' 'a-z')" ]; }
  SRC="$(git -C "$TARGET" rev-parse --show-toplevel)"; BASE_NAME="$NAME"; BASE_FOLDER="$FOLDER"; N=1
  while [ -d "$FLEETS_DIR/$FOLDER/.git" ]; do
    HAS="$(git -C "$FLEETS_DIR/$FOLDER" config wv.source 2>/dev/null || true)"; ITS="$(git -C "$FLEETS_DIR/$FOLDER" remote get-url origin 2>/dev/null || true)"
    if [ "$HAS" = "$SRC" ] || same_repo "$ITS" "${ORIGIN_URL:-$SRC}"; then break; fi
    N=$((N + 1)); FOLDER="$BASE_FOLDER-$N"; NAME="$BASE_NAME-$N"
  done
  [ "$N" = 1 ] || { echo "another project is already called $BASE_NAME: this one is added as $NAME"; export WV_PROJECT_NAME="$NAME"; }
  HOME_DIR="$FLEETS_DIR/$FOLDER"
  mkdir -p "$FLEETS_DIR"
  if [ ! -d "$HOME_DIR/.git" ]; then
    echo "creating the fleet home for $NAME at $HOME_DIR (your repo is not touched)"
    git clone --quiet "$TARGET" "$HOME_DIR"
    git -C "$HOME_DIR" config wv.source "$SRC"
    [ -n "$ORIGIN_URL" ] && git -C "$HOME_DIR" remote set-url origin "$ORIGIN_URL"
  fi
  if [ -n "$ORIGIN_URL" ]; then
    # Keep the branch and local history of an existing fleet. Never reset
    # to stale tracking refs after a fetch failure.
    BR="$(git -C "$HOME_DIR" symbolic-ref --quiet --short HEAD || true)"
    if ! git -C "$HOME_DIR" fetch --quiet origin; then
      echo "warning: could not fetch origin; keeping the fleet checkout" >&2
    elif [ -n "$BR" ] && git -C "$HOME_DIR" show-ref --verify --quiet "refs/remotes/origin/$BR"; then
      if git -C "$HOME_DIR" diff --quiet && git -C "$HOME_DIR" diff --cached --quiet; then
        git -C "$HOME_DIR" merge --ff-only --no-overwrite-ignore "refs/remotes/origin/$BR"
      else
        echo "keeping local changes in $HOME_DIR; skipping branch update"
      fi
    fi
  fi
  TARGET="$(cd "$HOME_DIR" && pwd)"
fi
BUILD="$(mktemp -d)"
trap 'rm -rf -- "$BUILD"' EXIT
# 1. worker-fleet source (a local folder or a git URL)
if [ -d "$WF" ]; then
  WF_DIR="$(cd "$WF" && pwd)"
  [ -f "$WF_DIR/.claude/scripts/install.sh" ] || WF_DIR="$WF_DIR/worker-fleet"
else
  WF_DIR="$BUILD/worker-fleet"; git clone --depth 1 "$WF" "$WF_DIR"
fi
[ -f "$WF_DIR/.claude/scripts/install.sh" ] || { echo "not a worker-fleet checkout: $WF_DIR" >&2; exit 2; }

# 2. Assemble the entire install in an empty repository. Setup and the patch
# scripts can rewrite files freely here, without touching user data or Git state.
DEST="$TARGET"
TARGET="$BUILD/fleet"
git init -q "$TARGET"
bash "$WF_DIR/.claude/scripts/install.sh" "$TARGET"

# 3. models and landing (OpenCode Go by default; edit specs/worker-fleet.config.json afterwards to change)
if [ "$DO_SETUP" = 1 ]; then
  # Isolated Python ignores PYTHONUTF8. Setup prints Unicode to a pipe even on Windows.
  ( cd "$TARGET" && node -e '
    const fs = require("fs"); const f = "specs/worker-fleet.config.json";
    const readJSON = file => JSON.parse(fs.readFileSync(file, "utf8").replace(/^\uFEFF/, ""));
    const c = readJSON(f);
    const oc = { router: "opencode-go/glm-5.3", worker: "opencode-go/kimi-k2.7-code", teammate: "opencode-go/kimi-k2.7-code",
      reviewer: "opencode-go/deepseek-v4-pro", reproducer: "opencode-go/deepseek-v4-pro", tester: "opencode-go/glm-5.3-flash",
      merger: "opencode-go/glm-5.3-flash", checker: "opencode-go/glm-5.3-flash", watchdog: "opencode-go/glm-5.3-flash" };
    // the hub already knows which providers work on this machine: a new project inherits its models (the OpenCode Go names above are only a fallback)
    try {
      const hub = readJSON(require("os").homedir() + "/.workov/hub.json").root;
      const hc = readJSON(hub + "/specs/worker-fleet.config.json");
      for (const role of Object.keys(oc)) { const m = hc.models && hc.models[role] && hc.models[role].opencode && hc.models[role].opencode.model; if (m) oc[role] = m; }
    } catch (e) { /* no hub yet: the defaults stay */ }
    for (const [role, m] of Object.entries(oc)) c.models[role].opencode = { model: m };
    c.models.router.claude = { model: "sonnet", effort: "medium" };
    c.models.reviewer.delegateCli = "none"; c.models.worker.delegateCli = "none";
    fs.writeFileSync(f, JSON.stringify(c, null, 2) + "\n");' \
    && HOME="$BUILD" USERPROFILE="$BUILD" "$PY3" -I -X utf8 .claude/scripts/apply-setup.py --preset custom --harness opencode --landing pr --max-workers 4 \
         --main-port 4200 --dashboard on --tunnel local --budget-usd 3 | tail -5 )
fi

# Only a new, opted-in hub starts without a runtime choice. Reinstalls
# keep the existing profile, including the implicit Custom profile.
if [ "$HUB_MODE" = 1 ] && [ "${WORKOV_RUNTIME_PREVIEW:-}" = 1 ] && [ ! -e "$DEST/specs/worker-fleet.config.json" ]; then
  "$PY3" -I - "$TARGET/specs/worker-fleet.config.json" <<'PYPROFILE'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
config = json.loads(path.read_text(encoding="utf-8-sig"))
config["runtimeProfile"] = {"mode": "unconfigured"}
path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
PYPROFILE
fi

# 4. the Workov layer: overlay files, then patches (after setup, which regenerates agent files)
cp -R "$HERE/overlay/." "$TARGET/"
# Patches such as designer.cjs need the finished hub scripts already in place.
cp -R "$HERE/hub-files/." "$TARGET/"
# The agent files are written by the setup above for the chosen models, so these steps edit them in place.
for p in agents worker agent-implementer resource-rules ask-before-skip never-discard router-no-heavy designer worker-worktree router-drafts-wait router-projects router-gate-skips agent-stages worker-no-agents evidence-sheets; do
  ( cd "$TARGET" && node "$HERE/patches/$p.cjs" )
done
mkdir -p "$TARGET/.claude/dashboard/office" "$TARGET/.claude/dashboard/workspace"
cp -R "$HERE/patches/office/." "$TARGET/.claude/dashboard/office/"
cp -R "$HERE/patches/workspace.vendor/." "$TARGET/.claude/dashboard/workspace/"
chmod +x "$TARGET"/.claude/scripts/*.sh

# Publish only new or previously installer-owned, unmodified files.
if [ "$DO_RUNTIME" = 1 ]; then
  files runtime "$DEST" "$DO_COMMAND"
  if [ "$HUB_MODE" = 0 ] && [ ! -e "$DEST/specs/tickets/BOARD.md" ]; then
    "$PY3" -I "$HERE/wv-bin/wv-migrate-stages.py" "$TARGET"
    rm -f "$TARGET"/specs/tickets/BOARD.md.bak-stages-*
  fi
fi
files install "$DEST" "$TARGET"
TARGET="$DEST"

mkdir -p "$HOME/.workov"
if [ "$HUB_MODE" = 1 ]; then
  # The hub has its own pointer and never belongs to the project registry.
  [ -f "$HOME/.workov/hub.json" ] || "$PY3" -I - "$TARGET" <<'PYREG'
import json, sys
from pathlib import Path
with (Path.home() / ".workov/hub.json").open("x", encoding="utf-8") as f:
    json.dump({"root": Path(sys.argv[1]).as_posix(), "port": 3080}, f)
PYREG
else
  files add "$TARGET" "${WV_PROJECT_NAME:-}"
fi

echo
echo "wv-fleet installed into $TARGET"
if [ "$DO_COMMAND" = 1 ]; then
  echo "  -> configure your profile in ~/.claude/ejadtask.json; set HR_EMAIL, HR_PASS and PLANE_API_KEY"
fi
echo "  -> run: $PY3 .claude/scripts/selftest.py   (inside the target repo)"
echo "  -> read README.md in wv-fleet for the daily workflow"
