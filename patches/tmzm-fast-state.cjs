#!/usr/bin/env node
// tmzm-fast-state: /api/state started 5+ PowerShell/python processes one after another on every refresh (about 1.2 s each on a busy Windows machine,
// 8 s in all), and each plain cache expiry blocked the request again, which froze the app while the board polled. The router-loop, router-run and
// turn-peek lookups now answer from their last result at once and refresh in the background (the server's own stale-while-revalidate helper).
// usage: node tmzm-fast-state.cjs [hub dir]. Idempotent.
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'scripts', 'dashboard-server.py');
if (!fs.existsSync(file)) { console.error('tmzm-fast-state: no dashboard in ' + hub); process.exit(2); }
let s = fs.readFileSync(file, 'utf8'); const crlf = s.includes('\r\n'); if (crlf) s = s.replace(/\r\n/g, '\n');
const edits = [
  ['@_wv_memo(4)\ndef wv_loop_pids():', '@_wv_swr(4, 30)  # wv-fast-state\ndef wv_loop_pids():'],
  ['@_wv_memo(4)\ndef wv_router_runs():', '@_wv_swr(4, 30)  # wv-fast-state\ndef wv_router_runs():'],
  ['@_wv_memo(10)\ndef _wv_turn_peek(tp, root):', '@_wv_swr(10, 60)  # wv-fast-state\ndef _wv_turn_peek(tp, root):'],
];
let n = 0;
for (const [a, b] of edits) {
  if (s.includes(b)) continue;
  if (s.split(a).length !== 2) { console.error('tmzm-fast-state: anchor not found once: ' + a.split('\n')[1]); process.exit(1); }
  s = s.replace(a, () => b); n++;
}
if (!n) { console.log('tmzm-fast-state: already applied'); process.exit(0); }
fs.writeFileSync(file, crlf ? s.replace(/\n/g, '\r\n') : s);
console.log('tmzm-fast-state: updated ' + n + ' lookups');
