#!/usr/bin/env node
// reopen-ticket: bring back "Re-open with a note" on Done tickets. The compact drawer made the note box always visible but clipped (its display
// overrode [hidden]), and the card quick buttons skipped note actions. Now: the box hides properly, and a Done card gets a Re-open button
// that opens a note dialog. Idempotent.
// usage: node reopen-ticket.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('reopen-ticket: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
if (h.includes('wv-reopen')) { console.log('reopen-ticket: already applied'); process.exit(0); }
function sub(a, b) { if (h.split(a).length !== 2) { console.error('reopen-ticket: anchor not found/unique: ' + a.slice(0, 60)); process.exit(3); } h = h.replace(a, () => b); }
sub(`#ticket-drawer .drawer-footer .stage-ask, #ticket-drawer .drawer-footer .stage-note {`, `.stage-note[hidden] { display: none !important; } /* wv-reopen */\n  #ticket-drawer .drawer-footer .stage-ask {`);
sub(`text: 'Send back', onclick`, `text: a.send || 'Send back', onclick`);
sub(`        const rev = all.find((a) => a && a.type === 'review-menu');\n        const btns = simple.slice(0, rev ? 1 : 2);\n        if (!btns.length && !rev) return null;\n        const w = zEl('span', 'z-qa');`,
`        const rev = all.find((a) => a && a.type === 'review-menu');\n        const note = all.find((a) => a && a.type === 'note'); // wv-reopen\n        const btns = simple.slice(0, rev ? 1 : 2);\n        if (!btns.length && !rev && !note) return null;\n        const w = zEl('span', 'z-qa');`);
sub(`        if (rev) w.append(buildReviewMenu(d, rev));\n        return w;`,
`        if (rev) w.append(buildReviewMenu(d, rev));\n        if (note) {\n          const b = zEl('button', 'z-btn z-sm', 'Re-open');\n          b.type = 'button';\n          b.title = 'Re-open this ticket with a note on what is wrong';\n          b.setAttribute('aria-label', 'Re-open ticket ' + d.id);\n          b.addEventListener('click', (e) => { e.stopPropagation(); if (!isAuthed()) return openAuthModal(); wvChangesDialog(d, { op: 'note', title: 'Re-open', hint: 'What is wrong? The same ticket and branch go back to the builder with your note.', send: 'Re-open' }); });\n          w.append(b);\n        }\n        return w;`);
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('reopen-ticket: applied');
