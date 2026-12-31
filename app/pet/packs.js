'use strict';
// The offline models: what they are, where they come from, and their checksums. Downloaded once, on request; a file that does not match is refused.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { execFile } = require('node:child_process');
const GH = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/',
  CO = 'https://huggingface.co/csukuangfj/sherpa-onnx-cohere-transcribe-2.0-nano-int8/resolve/e8087fbfca7657daa7b26e19b91f4c4ce4f366ac/';
const PACKS = {
  ears: [
    { url: GH + 'asr-models/silero_vad.onnx', to: 'vad/silero_vad.onnx', bytes: 643854, sha: '9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6' },
    { url: GH + 'kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2', to: 'wake', unpack: true, bytes: 17626723, sha: 'f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a' },
    // Cohere Transcribe 2 nano (Apache-2.0): Arabic dialects and English, finds the language itself
    { url: CO + 'cohere-encoder.int8.onnx', to: 'speech/cohere-encoder.int8.onnx', bytes: 754558826, sha: '7625f9d004119645e2060e4838ac89eeece62b7908d69b210a4d33af56723104' },
    { url: CO + 'cohere-decoder.int8.onnx', to: 'speech/cohere-decoder.int8.onnx', bytes: 199935724, sha: '2cf352c3c11f894d5bee528a5adbaa66751dd541655996085e3fb0d7a52ed706' },
    { url: CO + 'tokens.txt', to: 'speech/tokens.txt', bytes: 207432, sha: '21ab6cd6f8e45f78021764f2e904e66434ff3a82508463a7f0a218eada320899' },
    // tells the owner's voice from other people's
    { url: GH + 'speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx', to: 'speaker.onnx', bytes: 26530589, sha: 'ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b' },
  ],
  voice: [{ url: GH + 'tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2', to: 'voice', unpack: true, bytes: 128774318, sha: '82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427' }],
};
const size = (n) => PACKS[n].reduce((a, f) => a + f.bytes, 0);

function create(dir, { get = fetch } = {}) {
  const busy = {}; const mark = (n) => path.join(dir, n + (n === 'ears' ? '-2' : '') + '.ok');
  const can = (n) => n !== 'ears' || process.platform === 'win32'; // the speech model needs a newer sherpa-onnx than npm has; only the Windows build of it is bundled (native/)
  const has = (n) => can(n) && fs.existsSync(mark(n));
  async function one(f, tick, signal) {
    const out = path.join(dir, f.to), part = out + '.part'; fs.mkdirSync(path.dirname(out), { recursive: true });
    const r = await get(f.url, { signal }); if (!r.ok) throw new Error('The download answered ' + r.status + '.');
    const hash = crypto.createHash('sha256'), fd = fs.openSync(part, 'w'); let n = 0;
    try { for await (const c of r.body) { hash.update(c); fs.writeSync(fd, c); n += c.length; tick(c.length); if (n > f.bytes) break; } } finally { fs.closeSync(fd); }
    if (n !== f.bytes || hash.digest('hex') !== f.sha) { fs.rmSync(part, { force: true }); throw new Error('The download was damaged. Try again.'); }
    if (!f.unpack) { fs.renameSync(part, out); return; }
    fs.rmSync(out, { recursive: true, force: true }); fs.mkdirSync(out, { recursive: true });
    await new Promise((ok, no) => execFile(process.platform === 'win32' ? path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe') : 'tar', ['-xjf', part, '-C', out, '--strip-components', '1'], { windowsHide: true }, (e) => (e ? no(new Error('The download could not be unpacked.')) : ok())));
    fs.rmSync(part, { force: true });
  }
  return {
    has, size, busy: (n) => !!busy[n],
    async install(n, progress = () => {}) {
      if (!can(n)) throw new Error('Hearing works on Windows only for now. Moves and the voice work here.');
      if (busy[n]) return false; const ac = busy[n] = new AbortController(); let done = 0, last = 0; const total = size(n);
      try { for (const f of PACKS[n]) await one(f, (k) => { done += k; if (Date.now() - last > 200) { last = Date.now(); progress(done, total); } }, ac.signal); fs.writeFileSync(mark(n), new Date().toISOString()); return true; } finally { delete busy[n]; }
    },
    cancel(n) { if (busy[n]) busy[n].abort(); },
    remove(n) { fs.rmSync(mark(n), { force: true }); for (const f of PACKS[n]) fs.rmSync(path.join(dir, f.to), { recursive: true, force: true }); },
  };
}
module.exports = { create, PACKS, size };
