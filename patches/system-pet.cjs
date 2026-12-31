#!/usr/bin/env node
// system-pet: a "Desktop pet…" button in the System panel that opens the pet's settings. Desktop app only. Runs after system-quit. Idempotent.
// usage: node system-pet.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('system-pet: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
if (h.includes('id="wv-system-pet-js"')) { console.log('system-pet: already applied'); process.exit(0); }
const at = '<script id="wv-system-quit-js">';
if (h.split(at).length !== 2) { console.error('system-pet: anchor not found/unique'); process.exit(3); }
h = h.replace(at, () => `<script id="wv-system-pet-js">
(function () {
  var s = window.fleetShell, sheet = document.querySelector('#system-panel .sheet');
  if (!s || !s.petSettings || !sheet) return;
  var b = document.createElement('button'); b.type = 'button'; b.className = 'btn'; b.style.cssText = 'width:100%;margin-top:20px'; b.textContent = 'Desktop pet…';
  b.addEventListener('click', function () { s.petSettings(); }); sheet.append(b);
})();
</script>
` + at);
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('system-pet: applied');
