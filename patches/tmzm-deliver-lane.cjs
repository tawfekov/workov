#!/usr/bin/env node
// tmzm-deliver-lane: a ticket that is Delivering used to be folded into "In review" (same state, same label). It now has its own state chip
// "Delivering" and the review group / column is called "In review & delivering" (inside the Columns layout the two are listed as sub-groups).
// usage: node tmzm-deliver-lane.cjs [hub dir]. Idempotent.
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('tmzm-deliver-lane: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
if (h.includes("deliv: ['Delivering'")) { console.log('tmzm-deliver-lane: already applied'); process.exit(0); }
const edits = [
  ["        rev: ['In review', 'rev'],\n", "        rev: ['In review', 'rev'],\n        deliv: ['Delivering', 'rev'],\n"],
  ["        { key: 'rev', name: 'In review', c: 'rev', of: ['rev'] },", "        { key: 'rev', name: 'In review & delivering', c: 'rev', of: ['rev', 'deliv'] },"],
  ["        { name: 'In review', of: ['rev'] },", "        { name: 'In review & delivering', of: ['rev', 'deliv'] },"],
  ["        if (d.status === 'in-review' || d.status === 'delivering') return 'rev';\n        if (d.status === 'ready'", "        if (d.status === 'delivering') return 'deliv';\n        if (d.status === 'in-review') return 'rev';\n        if (d.status === 'ready'"],
  ["        if (s === 'rev') return d.pr ? 'Pull request open' : 'Being reviewed';\n", "        if (s === 'rev') return d.pr ? 'Pull request open' : 'Being reviewed';\n        if (s === 'deliv') return d.pr ? 'Pull request open' : 'Opening the pull request';\n"],
  ["        rev: ['Ready for review', ''],\n", "        rev: ['Ready for review', ''],\n        deliv: ['Delivering', 'The pull request is being opened.'],\n"],
  ["        if (s === 'rev') return 4;\n", "        if (s === 'rev' || s === 'deliv') return 4;\n"],
];
for (const [a, b] of edits) {
  if (h.split(a).length !== 2) { console.error('tmzm-deliver-lane: anchor found ' + (h.split(a).length - 1) + ' times: ' + a.trim().slice(0, 70)); process.exit(1); }
}
for (const [a, b] of edits) h = h.replace(a, () => b);
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('tmzm-deliver-lane: dashboard updated');
