#!/usr/bin/env node
// tmzm-review-warn: a ticket in review that is below 100% cannot be reviewed (the 100% rule sends it back to the builder). The Review menu
// of a card, row and drawer now shows a small amber warning with the reason, so Review is not a surprise. Needs wv-stage.py's "incomplete" option. Idempotent.
// usage: node tmzm-review-warn.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('tmzm-review-warn: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
if (h.includes('wv-review-warn')) { console.log('tmzm-review-warn: already applied'); process.exit(0); }
const a = "        add(sel, '', 'Review…');\n";
if (h.split(a).length !== 2) { console.error('tmzm-review-warn: anchor found ' + (h.split(a).length - 1) + ' times'); process.exit(1); }
h = h.replace(a, () => "        add(sel, '', o.incomplete ? 'Review… ⚠ ' + ((/(\\d+)%/.exec(o.incomplete) || [])[1] || '') + '%' : 'Review…'); // wv-review-warn\n"
  + "        if (o.incomplete) { sel.title = 'Below 100%, so Review sends it back to the builder. ' + o.incomplete; sel.style.cssText += ';border-color:#d9a000;color:#b07800'; }\n");
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('tmzm-review-warn: dashboard updated');
