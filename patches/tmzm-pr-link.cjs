#!/usr/bin/env node
// tmzm-pr-link: a board card of a ticket that is in review, delivering or done shows a "Pull request" link (the delivery step stores the
// address as prUrl) so the PR opens straight from the card. The link does not open the ticket drawer. Idempotent.
// usage: node tmzm-pr-link.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('tmzm-pr-link: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
if (h.includes('wv-prlink-css')) { console.log('tmzm-pr-link: already applied'); process.exit(0); }
const a = "        const qa = zQuick(d);\n        if (qa) art.append(qa);\n        zBind(art, d);\n        return art;\n      }\n      function zRow(";
const b = '<script id="wv-drawer-min-js">';
if (h.split(a).length !== 2 || h.split(b).length !== 2) { console.error('tmzm-pr-link: anchors not found once'); process.exit(1); }
const code = "        if (d.pr && (s === 'done' || s === 'rev' || s === 'deliv') && mdSafeUrl(d.pr)) { // wv-prlink\n"
  + "          const pl = zEl('a', 'z-prl', 'Pull request \\u2197');\n"
  + "          pl.href = mdSafeUrl(d.pr); pl.target = '_blank'; pl.rel = 'noopener noreferrer'; pl.title = d.pr;\n"
  + "          pl.addEventListener('click', (e) => e.stopPropagation()); pl.addEventListener('keydown', (e) => e.stopPropagation());\n"
  + "          art.append(pl);\n        }\n";
h = h.replace(a, () => code + a);
const css = '<style id="wv-prlink-css">.z-prl{display:inline-flex;align-self:flex-start;margin-top:8px;padding:2px 9px;border:1px solid var(--border,#8886);border-radius:999px;font-size:12px;font-weight:600;color:var(--purple,#7c5cff);text-decoration:none}.z-prl:hover,.z-prl:focus-visible{background:var(--purple,#7c5cff);color:#fff;outline:none}</style>\n';
h = h.replace(b, () => css + b);
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('tmzm-pr-link: dashboard updated');
