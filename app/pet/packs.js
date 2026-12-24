'use strict';
// The offline models: what they are, where they come from, and their checksums. Downloaded once, on request; a file that does not match is refused.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { execFile } = require('node:child_process');
const GH = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/', HF = 'https://huggingface.co/csukuangfj/sherpa-onnx-whisper-';
const whisper = (m, rev, enc, dec) => [['encoder.int8.onnx', ...enc], ['decoder.int8.onnx', ...dec], ['tokens.txt', 816730, 'b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126']].map(([f, bytes, sha]) => ({ url: `${HF}${m}/resolve/${rev}/${m}-${f}`, to: `whisper-${m}/${m}-${f}`, bytes, sha }));
const PACKS = {
  ears: [
    { url: GH + 'asr-models/silero_vad.onnx', to: 'vad/silero_vad.onnx', bytes: 643854, sha: '9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6' },
    { url: GH + 'kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2', to: 'wake', unpack: true, bytes: 17626723, sha: 'f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a' },
    ...whisper('base', 'bb53ee204431c90d314c1cc08d28d23e5b7927cc', [29120534, '0b8fb1304b6109976038efff5ace81720e00386f3ff6b54ee8c75291ca0a1e11'], [130672026, '9759d217388a01b3a4c7c15533201067b48ae819c4daafc8624e64b9409dc02d']),
  ],
  small: whisper('small', '8f3c18b358db4d1f2fc1eae49d75cd20989e4309', [112442483, '4cbe7b22fa9026b843b60a68640c747de05bafb1a11b57edc0e66c232d9f33a9'], [262226114, 'acad50b5c782696e91b55914cc5ab4f756f1532f76e22aa6fc615f39fb69a8ee']),
  voice: [{ url: GH + 'tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2', to: 'voice', unpack: true, bytes: 128774318, sha: '82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427' }],
};
const size = (n) => PACKS[n].reduce((a, f) => a + f.bytes, 0);

function create(dir, { get = fetch } = {}) {
  const busy = {}; const mark = (n) => path.join(dir, n + '.ok');
  const has = (n) => fs.existsSync(mark(n));
  async function one(f, tick, signal) {
    const out = path.join(dir, f.to), part = out + '.part'; fs.mkdirSync(path.dirname(out), { recursive: true });
    const r = await get(f.url, { signal }); if (!r.ok) throw new Error('The download answered ' + r.status + '.');
    const hash = crypto.createHash('sha256'), fd = fs.openSync(part, 'w'); let n = 0;
    try { for await (const c of r.body) { hash.update(c); fs.writeSync(fd, c); n += c.length; tick(c.length); if (n > f.bytes) break; } } finally { fs.closeSync(fd); }
    if (n !== f.bytes || hash.digest('hex') !== f.sha) { fs.rmSync(part, { force: true }); throw new Error('The download was damaged. Try again.'); }
    if (!f.unpack) { fs.renameSync(part, out); return; }
    fs.rmSync(out, { recursive: true, force: true }); fs.mkdirSync(out, { recursive: true });
    await new Promise((ok, no) => execFile(path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe'), ['-xjf', part, '-C', out, '--strip-components', '1'], { windowsHide: true }, (e) => (e ? no(new Error('The download could not be unpacked.')) : ok())));
    fs.rmSync(part, { force: true });
  }
  return {
    has, size, busy: (n) => !!busy[n],
    async install(n, progress = () => {}) {
      if (busy[n]) return false; const ac = busy[n] = new AbortController(); let done = 0, last = 0; const total = size(n);
      try { for (const f of PACKS[n]) await one(f, (k) => { done += k; if (Date.now() - last > 200) { last = Date.now(); progress(done, total); } }, ac.signal); fs.writeFileSync(mark(n), new Date().toISOString()); return true; } finally { delete busy[n]; }
    },
    cancel(n) { if (busy[n]) busy[n].abort(); },
    remove(n) { fs.rmSync(mark(n), { force: true }); for (const f of PACKS[n]) fs.rmSync(path.join(dir, f.to), { recursive: true, force: true }); },
  };
}
module.exports = { create, PACKS, size };
