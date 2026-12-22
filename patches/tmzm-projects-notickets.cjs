#!/usr/bin/env node
// tmzm-projects-notickets: the Projects page cards no longer carry the collapsible "Tickets (n)" list (markup, render code, css).
// The card keeps its ticket counts bar, the Open board / Git / Workspace / Editor buttons and the group select.
// For a hub that already has tmzm-rebuild applied (fresh installs get the same from the tmzm-rebuild.* assets). Idempotent.
// usage: node tmzm-projects-notickets.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const F = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(F)) { console.error('tmzm-projects-notickets: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(F, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
const a = "            if (p.tickets.length) {\n              var det = zc('details', 'z-tkl')";
const endMark = "              card.append(det);\n            }\n";
let n = 0;
const i = h.indexOf(a);
if (i >= 0) { const j = h.indexOf(endMark, i); if (j < 0) { console.error('tmzm-projects-notickets: ANCHOR MISSING (end of ticket list block)'); process.exit(1); } h = h.slice(0, i) + h.slice(j + endMark.length); n++; }
const css = h.replace(/^\.z-tk[lr][^\n]*\n/gm, '');
if (css !== h) { h = css; n++; }
if (!n) { console.log('tmzm-projects-notickets: already applied'); process.exit(0); }
fs.writeFileSync(F, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('tmzm-projects-notickets: applied');
