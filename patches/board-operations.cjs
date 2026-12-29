#!/usr/bin/env node
// board-operations: redesign of the Board's Filters popover (project picker, status / priority / attention chips, group by, layout, applied-filter chips,
// sticky footer, 375px sheet) and of the Fleet & operations section (status card grid + a detail area, collapsed by default, state remembered).
// Runs after dashboard-views. Idempotent: every block sits between markers and is refreshed on each run; fails loudly when an anchor is missing.
// usage: node board-operations.cjs <path to dashboard/index.html>
const fs = require('fs');
const path = require('path');
const file = process.argv[2] || path.join(process.cwd(), '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('board-operations: no dashboard file at ' + file); process.exit(2); }
const here = __dirname;
const rd = (n) => fs.readFileSync(path.join(here, n), 'utf8').replace(/\r\n/g, '\n');
let h = fs.readFileSync(file, 'utf8');
if (!h.includes('id="wv-views-css"')) { console.error('board-operations: dashboard-views has not been applied to this dashboard yet'); process.exit(1); }
const NL = h.includes('\r\n') ? '\r\n' : '\n';
if (NL === '\r\n') h = h.replace(/\r+\n/g, '\n');
const before = h;
const die = (m) => { console.error('board-operations: ANCHOR MISSING: ' + m); process.exit(1); };

// a block between two markers: refreshed when present, else placed by its anchors (start..end replaced, the end text is kept)
function region(open, close, body, start, end) {
  const blk = open + '\n' + body.replace(/\n$/, '') + '\n' + close + '\n';
  const i = h.indexOf(open);
  if (i >= 0) {
    const j = h.indexOf(close, i);
    if (j < 0) die('closing marker ' + close);
    h = h.slice(0, i) + blk + h.slice(j + close.length + 1);
    return;
  }
  const a = h.indexOf(start);
  if (a < 0) die(start.slice(0, 90));
  if (end == null) { h = h.slice(0, a) + blk + h.slice(a); return; }
  const b = h.indexOf(end, a + start.length);
  if (b < 0) die('end of region: ' + end.slice(0, 90));
  h = h.slice(0, a) + blk + h.slice(b);
}

// 1. markup: the toolbar (project picker, layout, group, search, Filters popover, andon strip) -> one Filters popover + applied chips
region('<!--bo:bar-->', '<!--/bo:bar-->', rd('board-operations.bar.html.txt'), '          <div class="z-bbar">\n', '          <div id="bd-root"');
// 2. markup: the Fleet & operations header -> status cards + toggle; the legacy panels stay in #z-ops-body
region('<!--bo:ops-->', '<!--/bo:ops-->', rd('board-operations.ops.html.txt'), '          <h2 class="z-sec z-gap" id="wv-ops-h">Fleet and operations</h2>\n          <div class="z-ops">\n', '            <section id="wv-run"');
// 3. script: later declarations of the same functions win (the originals stay as they were)
region('/*<bo:js>*/', '/*</bo:js>*/', rd('board-operations.js.txt'), '      // ===== Needs you =====\n      function computeAttention', null);
// 4. css, right after the rebuild2 css
{
  const css = '<style id="wv-board-operations-css">\n' + rd('board-operations.css').replace(/\n$/, '') + '\n</style>\n';
  const re = /<style id="wv-board-operations-css">[\s\S]*?<\/style>\n/;
  if (re.test(h)) h = h.replace(re, () => css);
  else {
    const a = h.indexOf('<style id="wv-views-css">');
    const b = h.indexOf('</style>\n', a);
    if (a < 0 || b < 0) die('wv-views-css block');
    h = h.slice(0, b + 9) + css + h.slice(b + 9);
  }
}
if (h === before) { console.log('board-operations: already applied'); process.exit(0); }
fs.writeFileSync(file, NL === '\r\n' ? h.replace(/\n/g, '\r\n') : h);
console.log('board-operations: applied');
