// The desktop pet's settings: defaults and the one place that checks a value before it is kept. Used by main.js and by both pet pages.
'use strict';
(function (root, make) { if (typeof module === 'object' && module.exports) module.exports = make(); else root.PetConfig = make(); })(typeof self !== 'undefined' ? self : globalThis, function () {
  const num = (min, max, def) => ({ def, ok: (v) => typeof v === 'number' && Number.isFinite(v), fix: (v) => Math.min(max, Math.max(min, v)) });
  const bool = (def) => ({ def, ok: (v) => typeof v === 'boolean', fix: (v) => v });
  const one = (list, def) => ({ def, ok: (v) => list.includes(v), fix: (v) => v });
  const text = (max, def, empty) => ({ def, ok: (v) => typeof v === 'string' && (empty || v.trim().length > 0), fix: (v) => v.replace(/[\u0000-\u001f<>]/g, '').trim().slice(0, max) || def });
  const model = (def) => ({ def, ok: (v) => typeof v === 'string' && /^([A-Za-z0-9][A-Za-z0-9._:/~-]{0,120})?$/.test(v), fix: (v) => v || def }); // a model name goes on a command line: nothing else fits
  const FIELDS = {
    enabled: bool(false),
    character: one(['jerboa', 'fox', 'cat', 'owl', 'dragon', 'robot', 'axolotl', 'raccoon'], 'jerboa'), look: one([0, 1, 2, 3], 0), name: text(24, 'Pico'), size: num(0.6, 1.4, 1), onTop: bool(true), stay: one(['running', 'window'], 'running'),
    gravity: bool(true), bounce: num(0, 0.8, 0.35), wander: bool(false), calm: bool(false),
    speak: bool(true), voiceKind: one(['any', 'male', 'female'], 'any'), voice: num(0, 9, 5), twoVoices: bool(false), voiceAr: num(0, 9, 6), reply: one(['same', 'ar', 'en'], 'same'), feeling: bool(true), rate: num(0.7, 1.4, 1), volume: num(0, 1, 0.8),
    mic: text(200, '', true), muted: bool(false), language: one(['both', 'ar', 'en'], 'both'), wake: num(0, 1, 0.5), pause: num(0.6, 3, 1.2),
    onlyMe: bool(true), listen: bool(true), wakeName: text(24, 'Hey Pico'), prompt: text(1500, '', true), remember: bool(true),
    brain: one(['claude', 'opencode', 'codex'], 'claude'), modelClaude: model('claude-haiku-5-5'), modelOpencode: model(''), modelCodex: model('default'),
    clap: bool(true), clapLevel: num(0, 1, 0.5), word: text(12, 'WORK!'), sounds: bool(true),
  };
  function clean(raw) {
    const out = {}; raw = raw && typeof raw === 'object' ? raw : {};
    for (const [k, f] of Object.entries(FIELDS)) out[k] = f.ok(raw[k]) ? f.fix(raw[k]) : f.def;
    return out;
  }
  // a change from a page: only known fields with a valid value go through. A new name is also the name it wakes up to, unless the owner chose a
  // wake name of their own; the wake name needs English letters, so a name in Arabic leaves it as it is
  function patch(cur, change) {
    const next = { ...clean(cur) };
    for (const [k, v] of Object.entries(change && typeof change === 'object' ? change : {})) if (Object.hasOwn(FIELDS, k) && FIELDS[k].ok(v)) next[k] = FIELDS[k].fix(v);
    if (next.name !== cur.name && !(change && 'wakeName' in change) && ['Hey ' + cur.name, FIELDS.wakeName.def].includes(cur.wakeName) && /^[a-z][a-z' -]*$/i.test(next.name)) next.wakeName = FIELDS.wakeName.fix('Hey ' + next.name);
    return next;
  }
  const VOICES = [[0, 'Salma'], [1, 'Noor'], [2, 'Layla'], [3, 'Maya'], [4, 'Rana'], [5, 'Omar'], [6, 'Karim'], [7, 'Sami'], [8, 'Adam'], [9, 'Ziad']].map(([id, name]) => ({ id, name, kind: id < 5 ? 'female' : 'male' }));
  return { clean, patch, FIELDS, VOICES };
});
