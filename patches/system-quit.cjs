#!/usr/bin/env node
// system-quit: "Quit Workov" at the end of the System panel. Desktop app only: the app asks first, then stops everything. Idempotent.
// usage: node system-quit.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('system-quit: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
if (h.includes('id="wv-system-quit-js"')) { console.log('system-quit: already applied'); process.exit(0); }
const at = '<script id="wv-topbar-js">';
if (h.split(at).length !== 2) { console.error('system-quit: anchor not found/unique'); process.exit(3); }
h = h.replace(at, () => `<script id="wv-system-quit-js">
(function () {
  var s = window.fleetShell, sheet = document.querySelector('#system-panel .sheet');
  if (!s || !s.quitAll || !sheet) return;
  var box = document.createElement('div'); box.id = 'sys-quit'; box.style.cssText = 'margin-top:20px;padding-top:16px;border-top:1px solid var(--line)';
  var b = document.createElement('button'); b.type = 'button'; b.className = 'btn danger'; b.style.width = '100%'; b.textContent = 'Quit Workov…';
  var n = document.createElement('div'); n.style.cssText = 'color:var(--text-3);font-size:12px;margin-top:6px'; n.textContent = 'Stops the agents, router, dashboard and phone link too. You are asked first.';
  b.addEventListener('click', function () { s.quitAll(); });
  box.append(b, n); sheet.append(box);
})();
</script>
` + at);
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('system-quit: applied');
