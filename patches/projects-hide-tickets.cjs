#!/usr/bin/env node
// projects-hide-tickets: the Projects page cards no longer carry the collapsible "Tickets (n)" list (markup, render code, css).
// The card keeps its ticket counts bar, the Open board / Git / Workspace / Editor buttons and the group select.
// For a hub that already has dashboard-layout applied (fresh installs get the same from the dashboard-layout.* assets). Idempotent.
// usage: node projects-hide-tickets.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const F = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(F)) { console.error('projects-hide-tickets: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(F, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
const a = "            if (p.tickets.length) {\n              var det = zc('details', 'z-tkl')";
const endMark = "              card.append(det);\n            }\n";
let n = 0;
const i = h.indexOf(a);
if (i >= 0) { const j = h.indexOf(endMark, i); if (j < 0) { console.error('projects-hide-tickets: ANCHOR MISSING (end of ticket list block)'); process.exit(1); } h = h.slice(0, i) + h.slice(j + endMark.length); n++; }
const css = h.replace(/^\.z-tk[lr][^\n]*\n/gm, '');
if (css !== h) { h = css; n++; }
if (!n) { console.log('projects-hide-tickets: already applied'); process.exit(0); }
fs.writeFileSync(F, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('projects-hide-tickets: applied');
