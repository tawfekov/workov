#!/usr/bin/env node
// evidence-sheets: one evidence file per check. Nothing ever merged a check's screenshots, so a merge request carried E-5.png, E-5-about.png,
// E-5-about-390.png... Now land.cjs merges them (wv-evidence.py) before it adds the ticket's files to the branch, and takes the merged parts off the
// branch; the worker is told to run the same tool before it commits. Runs after worker-no-agents. Idempotent.
// usage: node evidence-sheets.cjs   (cwd = a fleet root or the hub; files that do not exist are skipped)
const fs = require('fs');
const path = require('path');
function edit(file, mark, fn) {
  if (!fs.existsSync(file)) return;
  const raw = fs.readFileSync(file, 'utf8'), crlf = raw.includes('\r\n');
  const s = raw.replace(/\r\n/g, '\n');
  if (s.includes(mark)) return;
  const out = fn(s);
  if (out === null) { console.error('evidence-sheets: anchor not found in ' + file); process.exitCode = 1; return; }
  fs.writeFileSync(file, crlf ? out.replace(/\n/g, '\r\n') : out);
  console.log('evidence-sheets: updated ' + file);
}
const once = (s, a, b) => (s.split(a).length === 2 ? s.replace(a, () => b) : null);

edit(path.join('.claude', 'scripts', 'land.cjs'), 'wv-evidence.py', (s) => {
  let o = once(s, "  if (!fs.existsSync(dir)) return sha;\n  const NL = String.fromCharCode(10), TAB = String.fromCharCode(9);\n  const skipDir",
    "  if (!fs.existsSync(dir)) return sha;\n  mergeEvidence(dir);\n  const NL = String.fromCharCode(10), TAB = String.fromCharCode(9);\n  const skipDir");
  o = o && once(o, "    const info = files.map(([full, rel]) => `100644 ${sh('git', ['hash-object', '-w', full])}${TAB}${rel}`);\n",
    "    const info = files.map(([full, rel]) => `100644 ${sh('git', ['hash-object', '-w', full])}${TAB}${rel}`);\n" +
    "    // parts that were merged into one file leave the branch too\n" +
    "    const merged = fs.existsSync(path.join(dir, 'evidence')) && shEnv(I, 'git', ['ls-files', '--', `${t.ticketDir}/evidence`]).split(NL).filter((p) => p && mergedAway(path.join(dir, p.slice(t.ticketDir.length + 1))));\n" +
    "    for (const p of merged || []) info.push(`0 ${'0'.repeat(40)}${TAB}${p}`);\n");
  return o && once(o, 'function addTicketFiles(sha, t) {\n',
    `// One evidence file per check: E-5-about.png, E-5-390.png... become E-5.png. Best effort: a delivery never fails because of it.
function mergeEvidence(dir) {
  const tool = path.join(require('node:os').homedir(), '.wv-bin', 'wv-evidence.py');
  if (!fs.existsSync(tool)) return;
  try { const out = sh(process.platform === 'win32' ? 'python' : 'python3', [tool, dir]); if (out) log('ok', out); } catch (e) { log('note', 'evidence not merged: ' + String((e && e.stderr) || e).trim().slice(0, 300)); }
}
// E-5-about.png is gone from the ticket folder and E-5.png (or E-5.log) is there instead
function mergedAway(file) {
  const m = /^(E-\\d+)-.+\\.(png|jpe?g|webp|log|txt)$/i.exec(path.basename(file));
  return !!m && !fs.existsSync(file) && fs.existsSync(path.join(path.dirname(file), m[1] + (/log|txt/i.test(m[2]) ? '.log' : '.png')));
}
function addTicketFiles(sha, t) {
`);
});

const RULE = '- **One evidence file per check.** When a check needs several screenshots or logs, save them as `E-5-about.png`, `E-5-about-390.png`..., then run\n' +
  '  `python ~/.wv-bin/wv-evidence.py specs/tickets/NNN-slug` once before you commit: it merges them into `E-5.png` (and `E-5.log`) and fixes the links in\n' +
  '  `results.json` and `results.md`. Never commit the separate parts.\n';
for (const dir of ['.claude/agents', '.opencode/agents']) for (const name of ['worker', 'teammate'])
  edit(path.join(dir, name + '.md'), 'wv-evidence.py', (s) => once(s, '- **Self-review is cheap and manual.**', RULE + '- **Self-review is cheap and manual.**'));
