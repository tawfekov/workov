'use strict';
// What the pet remembers about its owner: short facts in one local file. Only a small, relevant part is ever sent to Claude.
const fs = require('node:fs');
const path = require('node:path');
const MAX = 200, LEN = 200;
const plain = (s) => String(s).toLowerCase().replace(/[\u064b-\u0652\u0640]/g, '').replace(/[أإآ]/g, 'ا').replace(/[^\p{L}\p{N} ]/gu, ' ').replace(/\s+/g, ' ').trim();
const words = (s) => new Set(plain(s).split(' ').filter((w) => w.length > 2));
const SECRET = /(password|passcode|api[ _-]?key|token|secret|كلمة (السر|المرور))\s*(is|=|:|هي)|\b(sk|ghp|glpat|xox[a-z])[-_][\w-]{8,}|\b\d{13,19}\b/i;

function create(file) {
  let list = []; try { const d = JSON.parse(fs.readFileSync(file, 'utf8')); if (Array.isArray(d)) list = d.filter((f) => f && typeof f.text === 'string'); } catch { /* nothing remembered yet */ }
  const save = () => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file + '.tmp', JSON.stringify(list, null, 1), { mode: 0o600 }); fs.renameSync(file + '.tmp', file); };
  const overlap = (f, w) => { let n = 0; for (const x of words(f.text)) if (w.has(x)) n++; return n; };
  return {
    all: () => list.map((f) => ({ ...f })),
    add(text, kind) {
      text = String(text || '').replace(/[\r\n<>]+/g, ' ').trim().slice(0, LEN); if (!text) return null;
      if (SECRET.test(text)) return { refused: true };
      const same = list.find((f) => plain(f.text) === plain(text)); if (same) { same.at = Date.now(); save(); return same; }
      const f = { id: require('node:crypto').randomUUID().slice(0, 8), text, kind: kind === 'preference' ? 'preference' : 'fact', at: Date.now() };
      list.push(f); while (list.length > MAX) list.splice(list.findIndex((x) => x.kind === 'fact') >= 0 ? list.findIndex((x) => x.kind === 'fact') : 0, 1); save(); return f;
    },
    remove(id) { const n = list.length; list = list.filter((f) => f.id !== id); if (n !== list.length) save(); return n !== list.length; },
    clear() { list = []; save(); },
    find(q, n = 8) { const w = words(q); return list.map((f) => [overlap(f, w), f]).filter(([s]) => s > 0).sort((a, b) => b[0] - a[0] || b[1].at - a[1].at).slice(0, n).map(([, f]) => ({ ...f })); },
    // the part that goes into the prompt: preferences first, then what matches the question, then the newest, up to `budget` characters
    pick(q = '', budget = 1200) {
      const w = words(q), rank = (f) => (f.kind === 'preference' ? 1000 : 0) + overlap(f, w) * 100; const out = [];
      for (const f of [...list].sort((a, b) => rank(b) - rank(a) || b.at - a.at)) { if (budget - f.text.length - 3 < 0) continue; budget -= f.text.length + 3; out.push(f.text); }
      return out;
    },
  };
}
module.exports = { create };
