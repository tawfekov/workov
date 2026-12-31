#!/usr/bin/env node
// 100% rule: a ticket is only complete when every check of eval.md passed.
// usage: node completion-check.cjs <ticket-folder | NNN> [--root <repo>]   exit 0 = COMPLETE, 1 = INCOMPLETE, 2 = cannot tell
// Counts results.json: build/lint/test/typecheck + one PASS entry per E-N of eval.md (a SKIP counts only when eval.md allows it).
const fs = require('fs');
const path = require('path');

// Only a nonempty regular file in this ticket's evidence directory counts as proof.
function hasEvidence(dir, relative) {
  if (typeof relative !== 'string' || !relative.startsWith('evidence/')) return false;
  try {
    let stat;
    for (const part of relative.split('/')) {
      if (!part || part.startsWith('.') || /[\\:\r\n\t]|^user-decision\.md$|credential|secret|token|password|\.env/i.test(part)) return false;
      dir = path.join(dir, part);
      stat = fs.lstatSync(dir);
      if (stat.isSymbolicLink()) return false;
    }
    return stat.isFile() && stat.size > 0;
  } catch { return false; }
}

function check(ticketDir) {
  const rj = path.join(ticketDir, 'results.json');
  const ev = path.join(ticketDir, 'eval.md');
  if (!fs.existsSync(rj)) return { ok: false, pct: 0, bad: ['results.json is missing'] };
  let d;
  try { d = JSON.parse(fs.readFileSync(rj, 'utf8')); } catch (e) { return { ok: false, pct: 0, bad: ['results.json is not valid JSON'] }; }
  const evalText = fs.existsSync(ev) ? fs.readFileSync(ev, 'utf8') : '';
  const ids = [...new Set([...evalText.matchAll(/^###\s+(E-\d+)\b/gm)].map((m) => m[1]))];
  // Every template requires all four results, even for repos without a corresponding script.
  const required = ['build', 'lint', 'test', 'typecheck'];
  const skippable = (k) => required.includes(k) && new RegExp(
    '^[ \\t]*(?:[-*+]\\s*)?[*`]*' + k + '[*`]*\\s*[:|–-]\\s*[*`]*SKIP\\s*\\([^()\\r\\n]*\\w[^()\\r\\n]*\\)', 'im'
  ).test(evalText);
  const total = [];
  const bad = [];
  const automated = d?.automated || {};
  for (const k of new Set([...required, ...Object.keys(automated)])) {
    const v = automated[k];
    total.push(k);
    if (v !== 'PASS' && !(v === 'SKIP' && skippable(k))) bad.push(`automated ${k} is ${v ?? 'missing'}`);
  }
  const byId = new Map();
  for (const c of Array.isArray(d?.checks) ? d.checks : []) {
    if (!c?.id || byId.has(c.id)) bad.push('missing or duplicate check ID');
    else byId.set(c.id, c);
  }
  for (const id of ids) {
    total.push(id);
    const c = byId.get(id);
    if (!c) bad.push(`${id} has no entry`);
    else if (c.status !== 'PASS') bad.push(`${id} is ${c.status}`);
    else if (!hasEvidence(ticketDir, c.evidence)) bad.push(`${id} has no evidence file`);
  }
  if (!ids.length) bad.push('eval.md lists no E-N checks to count');
  const pct = total.length ? Math.floor(((total.length - bad.length) * 100) / total.length) : 0;
  return { ok: bad.length === 0, pct: Math.max(0, pct), bad };
}

function resolve(arg, root) {
  if (fs.existsSync(path.join(arg, 'eval.md'))) return arg;
  const dir = path.join(root, 'specs', 'tickets');
  if (!fs.existsSync(dir)) return null;
  const hit = fs.readdirSync(dir).find((n) => n === arg || n.startsWith(arg + '-'));
  return hit ? path.join(dir, hit) : null;
}

if (require.main === module) {
  const argv = process.argv.slice(2);
  const i = argv.indexOf('--root');
  const root = i >= 0 ? argv[i + 1] : process.cwd();
  const target = argv.find((a, j) => !a.startsWith('--') && argv[j - 1] !== '--root');
  const dir = target && resolve(target, root);
  if (!dir) { console.log('CANNOT TELL: no ticket folder'); process.exit(2); }
  const r = check(dir);
  console.log(r.ok ? 'COMPLETE 100%' : `INCOMPLETE ${r.pct}%: ${r.bad.join('; ')}`);
  process.exit(r.ok ? 0 : 1);
}
module.exports = { check, resolve };
