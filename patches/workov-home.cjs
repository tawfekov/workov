// Workov: where the data lives is a setting, not a hardcoded <home>/Workov. Order everywhere: env WORKOV_HOME, else "root" in
// ~/.workov/location.json, else <home>/Workov (the default; nothing changes without the setting). location.json may also hold "hub"
// and/or "fleets" for just those two folders. This patch gives the hub's router-neutral-folder lookups (dashboard-server.py,
// telemetry.py) and the router loop (router-loop.sh) that resolver. The old lines below are the anchors of the earlier patches
// (neutral-sessions, telemetry-all-projects) and of the original router-loop.sh. Idempotent; run in the hub folder.
const fs = require('fs');
const path = require('path');
const read = (f) => { const raw = fs.readFileSync(f, 'utf8'); return { crlf: raw.includes('\r\n'), s: raw.replace(/\r\n/g, '\n') }; };
const write = (f, o, s) => fs.writeFileSync(f, o.crlf ? s.replace(/\n/g, '\r\n') : s);
const PY = fs.readFileSync(path.join(__dirname, 'workov-home.py.txt'), 'utf8');
const SH = fs.readFileSync(path.join(__dirname, 'workov-home.sh.txt'), 'utf8');
let done = 0;

function patch(f, marker, edits, helper, after) {
  if (!fs.existsSync(f)) return;
  const o = read(f); let s = o.s;
  if (s.includes(marker)) return;
  for (const [a] of edits) if (!s.includes(a)) { console.log('workov-home: anchor missing in ' + f + ', skipped'); return; }
  for (const [a, b] of edits) s = s.split(a).join(b);
  if (helper) {
    if (!s.includes(after)) { console.log('workov-home: insert point missing in ' + f + ', skipped'); return; }
    s = s.replace(after, () => after + '\n\n' + helper.replace(/\n+$/, '\n'));
  }
  write(f, o, s); done++;
}

patch('.claude/scripts/dashboard-server.py', 'def _wv_loc(', [['str(Path.home() / "Workov" / "router")', '_wv_loc("router")']], PY, 'from pathlib import Path\n');
patch('.claude/scripts/telemetry.py', 'def _wv_loc(', [['neutral = home / "Workov" / "router"', 'neutral = Path(_wv_loc("router", None if Path(home) == Path.home() else home))']], PY, 'from pathlib import Path\n');
patch('.claude/scripts/router-loop.sh', 'wv_loc()', [['NEUTRAL="${WV_ROUTER_HOME:-$HOME/Workov/router}"', SH.replace(/\n+$/, '\n') + 'NEUTRAL="${WV_ROUTER_HOME:-$(wv_loc router)}"']]);
console.log(done ? 'data location resolver installed in ' + done + ' file(s)' : 'data location already resolved');
