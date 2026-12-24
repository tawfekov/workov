#!/usr/bin/env node
// tmzm-drawer-head: a wider ticket drawer whose head shows each action once. The ticket's own stage actions stay in view; priority,
// the checker and "Stop worker" open under "More". Buttons that repeated another one (Dispatch, Pause, "Answer the worker", "Open logs")
// or could never work for the ticket's state are gone. Runs after tmzm-reopen. Idempotent.
// usage: node tmzm-drawer-head.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('tmzm-drawer-head: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
const css = '<style id="wv-drawer-head-css">\n' + fs.readFileSync(path.join(__dirname, 'tmzm-drawer-head.css'), 'utf8').replace(/\r\n/g, '\n') + '</style>\n';
const before = h;
function sub(a, b) { if (h.split(a).length !== 2) { console.error('tmzm-drawer-head: anchor not found/unique: ' + a.slice(0, 70)); process.exit(3); } h = h.replace(a, () => b); }
if (h.includes('id="wv-drawer-head-css"')) h = h.replace(/<style id="wv-drawer-head-css">[\s\S]*?<\/style>\n/, () => css);
else {
  sub(`              <div id="drawer-stage-container"></div>
              <div id="drawer-action-container"></div>
              <div id="drawer-control-container"></div>`,
  `              <div id="drawer-stage-container"></div>
              <details id="wv-dr-more">
                <summary class="btn">More<svg class="z-i" aria-hidden="true"><use href="#zi-chev"/></svg></summary>
                <div class="wv-dr-row">
                  <div id="drawer-action-container"></div>
                  <div id="drawer-control-container"></div>
                </div>
              </details>`);
  // the stage buttons already have Dispatch, and the question box above already sends the answer
  sub(`        if (st === 'draft') {
          box.append(
            h(`, `        if (st === 'draft' && !(t && (t.actions || []).some((a) => a.op === 'dispatch'))) {
          box.append(
            h(`);
  const from = h.indexOf("        } else if (decision) {\n          box.append("), to = h.indexOf('      function renderControlRow(', from);
  if (from < 0 || to < 0) { console.error('tmzm-drawer-head: the answer button was not found'); process.exit(3); }
  h = h.slice(0, from) + '        }\n      }\n\n' + h.slice(to);
  sub(`          t ? t.status : '',
        ].join('|');`, `          t ? t.status : '',
          wvStageOps(ticketId),
        ].join('|');`);
  sub(`      function controlSignature(ticketId) {`, `      function wvStageOps(ticketId) {
        const t = ticketById(ticketId);
        return ((t && t.actions) || []).map((a) => a.op).join(',');
      }
      function controlSignature(ticketId) {`);
  sub(`        box.append(pauseBtn);`, `        if (st !== 'done' && !/\\b(pause|resume)\\b/.test(wvStageOps(ticketId))) box.append(pauseBtn);`);
  sub(`        box.append(stopBtn);`, `        // nothing to stop before a worker started or after the ticket is done
        if (!['done', 'draft', 'todo', 'specifying', 'designing'].includes(st)) box.append(stopBtn);`);
  sub(`        currentTicket = ticketId;
        const want = '#ticket/' + ticketId;`, `        if (currentTicket !== ticketId) document.getElementById('wv-dr-more').open = false;
        currentTicket = ticketId;
        const want = '#ticket/' + ticketId;`);
  // "Open logs" opened the Live tab that is right above it
  const lb = /          <button type="button" class="z-btn" id="z-dr-logs">.*<\/button>\n/;
  if (!lb.test(h)) { console.error('tmzm-drawer-head: Open logs was not found'); process.exit(3); }
  h = h.replace(lb, '');
  sub('<script id="tmzm-nav-js">', css + '<script id="tmzm-nav-js">');
}
if (h === before) { console.log('tmzm-drawer-head: already applied'); process.exit(0); }
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('tmzm-drawer-head: applied');
