#!/usr/bin/env node
// quick-actions: compact ticket drawer (collapsible details, one row of buttons), quick action buttons on board cards and rows
// (Dispatch / Retry / Resume / Pause / Review from the server's own action list), "Dispatch all" / "Retry all" on a group, and the removal
// of the duplicate drawer max-height rules. Runs after chat-desktop. Idempotent (markers); fails loudly when an anchor is missing.
// usage: node quick-actions.cjs [hub dir]   (default: the current directory)
const fs = require('fs');
const path = require('path');
const here = __dirname;
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('quick-actions: no dashboard in ' + hub); process.exit(2); }
const rd = (n) => fs.readFileSync(path.join(here, n), 'utf8').replace(/\r\n/g, '\n').replace(/\n$/, '');
let h = fs.readFileSync(file, 'utf8');
const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
const before = h;
function once(anchor, repl, marker) {
  if (h.includes(marker)) return;
  const n = h.split(anchor).length - 1;
  if (n !== 1) { console.error('quick-actions: anchor found ' + n + ' times: ' + anchor.slice(0, 70)); process.exit(1); }
  h = h.replace(anchor, () => repl);
}
once('      function zOpen(d) {\n', rd('quick-actions.js.txt') + '\n      function zOpen(d) {\n', 'function zQuick(');
once('        zBind(art, d);\n        return art;', '        const qa = zQuick(d);\n        if (qa) art.append(qa);\n        zBind(art, d);\n        return art;', 'const qa = zQuick(d);\n        if (qa) art.append(qa)');
once("        r.append(go);\n        zBind(r, d);", "        const end = zEl('span', 'z-end');\n        const qa = zQuick(d);\n        if (qa) end.append(qa);\n        end.append(go);\n        r.append(end);\n        zBind(r, d);", "zEl('span', 'z-end')");
once("        const gb = zEl('div', 'z-gb');\n", "        const gb = zEl('div', 'z-gb');\n        const bulk = zBulk(g, items);\n        if (bulk) gb.append(bulk);\n", 'const bulk = zBulk(g, items)');
const qcss = '<style id="wv-quick-css">\n' + rd('quick-actions.css') + '\n</style>';
if (h.includes('id="wv-quick-css"')) h = h.replace(/<style id="wv-quick-css">[\s\S]*?<\/style>/, () => qcss); // the stylesheet is refreshed on every run
else once('<script id="wv-topbar-js">', qcss + '\n<script id="wv-drawer-min-js">\n' + rd('quick-actions.drawer.js.txt') + '\n</script>\n<script id="wv-topbar-js">', 'id="wv-quick-css"');
// the drawer head height was set three times (58%); the quick stylesheet sets it once
[['.z-drawer .z-ds-top{padding:14px 16px 12px;border-bottom:1px solid var(--line);overflow:auto;max-height:58%}', '.z-drawer .z-ds-top{padding:14px 16px 12px;border-bottom:1px solid var(--line);overflow:auto}'],
 ['.z-dr .z-ds-top{flex:none;max-height:58%;overflow:auto;', '.z-dr .z-ds-top{flex:none;overflow:auto;'],
 ['.z-dr .z-ds-top{max-height:58%}\n', '']].forEach(([a, b]) => { if (h.includes(a)) h = h.replace(a, () => b); });
if (h === before) { console.log('quick-actions: already applied'); process.exit(0); }
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('quick-actions: dashboard updated');
