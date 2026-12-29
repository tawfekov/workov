#!/usr/bin/env bash
# wv-fleet uninstaller: removes a fleet that was installed INSIDE a working copy (the old behaviour) and leaves the repo as it
# was. Usage: bash uninstall.sh <repo>   (stop the fleet first: nothing here stops processes)
#   - the tickets and briefs are copied to <data folder>/archive/<name>-<time>/ first, nothing is thrown away;
#   - remove only unchanged files recorded by this installer;
#   - the exclude lines are dropped and the project leaves ~/.workov/fleets.json.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
TARGET="${1:?usage: bash uninstall.sh <repo>}"
TARGET="$(cd "$TARGET" && pwd)"
git -C "$TARGET" rev-parse --git-dir >/dev/null 2>&1 || { echo "not a git repository: $TARGET" >&2; exit 2; }
# Windows ships a python3.exe/python.exe "app execution alias" stub under WindowsApps that sits on PATH ahead of a
# real install and does nothing but redirect to the Store, so `command -v python3` alone proves nothing here; a real
# interpreter must actually run code. Prefer python3, fall back to python, and use this resolved name everywhere below.
PY3=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 && [ "$("$cand" -c 'print(1)' 2>/dev/null)" = "1" ]; then PY3="$cand"; break; fi
done
[ -n "$PY3" ] || { echo "missing a working python 3 (python3/python on PATH resolve to Windows's App Store stub, not a real interpreter — install Python and make sure it comes first on PATH)" >&2; exit 2; }

files() { "$PY3" -I "$HERE/patches/install-files.py" "$@" ; }
files check "$TARGET"
NAME="$(basename "$TARGET")"
STAMP="$(date +%Y%m%d-%H%M%S)"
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
mkdir -p "$(wv_loc root)/archive"
ARCH="$(mktemp -d "$(wv_loc root)/archive/$NAME-$STAMP-XXXXXX")"
if [ -d "$TARGET/specs/tickets" ]; then
  cp -r "$TARGET/specs/tickets" "$ARCH/tickets"
  echo "archived the tickets to $ARCH/tickets"
fi
[ -d "$TARGET/job/briefs" ] && cp -r "$TARGET/job/briefs" "$ARCH/briefs"
[ -f "$TARGET/specs/worker-fleet.config.json" ] && cp "$TARGET/specs/worker-fleet.config.json" "$ARCH/"
files uninstall "$TARGET"
files remove "$TARGET"
echo "fleet removed from $TARGET (git status below)"
git -C "$TARGET" status --short | sed -n '1,10p'
