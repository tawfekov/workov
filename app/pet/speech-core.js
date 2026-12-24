'use strict';
// The pet's ears and voice, all on this PC (sherpa-onnx): wake name, voice detection, speech to text, whose voice it is, clap, and the Supertonic voices.
// Runs in its own process (speech-worker.js) because every one of these calls blocks. Nothing here writes audio anywhere.
const fs = require('node:fs');
const path = require('node:path');
const RATE = 16000;

// The wake-name model knows word pieces ("▁P", "IC", "O"). Any split of the name into known pieces works, longest first.
function pieces(name, tokens) {
  const out = [];
  for (const word of String(name).toUpperCase().replace(/[^A-Z' ]/g, ' ').trim().split(/\s+/).filter(Boolean)) {
    let rest = '▁' + word;
    while (rest) { let n = rest.length; while (n && !tokens.has(rest.slice(0, n))) n--; if (!n) return null; out.push(rest.slice(0, n)); rest = rest.slice(n); }
  }
  return out.length ? out.join(' ') : null;
}

// One hand clap, from the unprocessed microphone. It looks at fast changes only (treble), where a clap towers over voices and fans.
// A clap stands alone; keys and mouse clicks come in rows, so anything with a neighbour is ignored.
function clapper(level = 0.5) {
  const W = 80, min = 0.25 - 0.22 * level; let bg = 0.002, buf = [], prev = 0, hot = null, since = 999, wait = 0, d0 = 0;
  return (samples) => {
    let hit = false;
    for (const s of samples) {
      buf.push(s); if (buf.length < W) continue;
      let e = 0, d = 0; for (const x of buf) { e += x * x; d += (x - prev) * (x - prev); prev = x; } e = Math.sqrt(e / W); d = Math.sqrt(d / W); buf = []; since++;
      if (wait && !--wait) hit = true;
      const jump = d > bg * 7 && d > 0.012 && d > e * 0.6;
      if (hot) { hot.n++; hot.d = Math.max(hot.d, d); if (d < hot.d * 0.4) { if (hot.n >= 2 && hot.n <= 10 && hot.d > min && hot.alone) { wait = 50; d0 = hot.d; } hot = null; since = 0; } else if (hot.n > 10) { hot = null; since = 0; wait = 0; } }
      else if (jump && since > 12) { if (wait && d > d0 * 0.3) wait = 0; hot = { d, n: 0, alone: since > 90 }; }
      bg += (Math.min(d, bg * 2 + 0.0005) - bg) * 0.04;
    }
    return hit;
  };
}

// what a speech model writes when it hears only noise
const X = '[^\\p{L}\\p{N}]*'; // anything but letters and digits, of any alphabet (\W would match every Arabic word)
const NOISE = new RegExp(`^(${X}|you|thank you|thanks for watching|bye|${X}(music|موسيقى|applause|تصفيق|blank_audio|silence)${X}|.*(اشتركوا في القناة|نانسي قنقر|ترجمة نانسي).*)[.!]*$`, 'iu');
// a speech model sometimes says a short sentence again and again: keep the first
function once(t) { const w = t.split(/\s+/); for (let n = 2; n <= w.length / 2; n++) { const a = w.slice(0, n).join(' '); if (w.slice(n, 2 * n).join(' ') === a && w.slice(2 * n).join(' ').split(a).join('').trim().length < a.length) return a; } return t; }
const langOf = (t) => (/[\u0600-\u06ff]/.test(t) ? 'ar' : 'en');
// Very short Arabic is sometimes written as French or Portuguese. English has none of their accents, and a longer English sentence has at least one of these words.
const ENGLISH = /\b(the|a|an|i|you|it|is|are|was|do|does|did|can|could|will|would|what|which|who|when|where|why|how|to|of|in|on|and|or|my|me|your|this|that|not|no|yes|please|go|open|show|stop|start|make|tell|have|has|all|for|with|hey|hi|hello|ok|okay|pico|ticket|project|page|workspace|chat)\b/i;
const foreign = (t) => langOf(t) === 'en' && (/[^\u0000-\u007f‘’“”–—…]/.test(t) || (t.trim().split(/\s+/).length > 2 && !ENGLISH.test(t)));

function create({ dir, emit, sherpa = require('sherpa-onnx-node') }) {
  const at = (...p) => path.join(dir, ...p), threads = Math.max(2, Math.min(6, Math.floor(require('node:os').cpus().length / 2)));
  let opts = {}, mode = 'off', held = false, kws = null, ks = null, vad = null, asr = null, who = null, me = null, enrol = null, tail = [], sure = 0, talk = [], shown = false, tts = null, clap = null, left = new Float32Array(0), voiced = false;
  let speaking = Promise.resolve(), stopAt = 0;

  function wakeUp() {
    const model = (n) => at('wake', `${n}-epoch-12-avg-2-chunk-16-left-64.int8.onnx`), tokens = at('wake', 'tokens.txt');
    if (!fs.existsSync(tokens)) return null;
    const known = new Set(fs.readFileSync(tokens, 'utf8').split('\n').map((l) => l.split(' ')[0]));
    const p = pieces(opts.wakeName || 'Hey Pico', known); if (!p) return null;
    const s = 0.22 - 0.2 * (opts.wake ?? 0.5); // sensitivity 0..1 -> how sure it must be
    return new sherpa.KeywordSpotter({ featConfig: { sampleRate: RATE, featureDim: 80 }, modelConfig: { transducer: { encoder: model('encoder'), decoder: model('decoder'), joiner: model('joiner') }, tokens, numThreads: 1, provider: 'cpu', debug: 0 },
      maxActivePaths: 4, numTrailingBlanks: 1, keywordsScore: 2, keywordsThreshold: Math.max(0.03, s), keywordsBuf: `${p} @wake\n`, keywordsBufSize: Buffer.byteLength(`${p} @wake\n`) });
  }
  function ears() {
    if (!vad) vad = new sherpa.Vad({ sileroVad: { model: at('vad', 'silero_vad.onnx'), threshold: 0.6, minSpeechDuration: 0.3, minSilenceDuration: 0.55, maxSpeechDuration: 20, windowSize: 512 }, sampleRate: RATE, numThreads: 1, provider: 'cpu', debug: 0 }, 30);
    if (!asr) asr = new sherpa.OfflineRecognizer({ featConfig: { sampleRate: RATE, featureDim: 80 }, modelConfig: { cohereTranscribe: { encoder: at('speech', 'cohere-encoder.int8.onnx'), decoder: at('speech', 'cohere-decoder.int8.onnx'), usePunct: true, useItn: true }, tokens: at('speech', 'tokens.txt'), numThreads: threads, provider: 'cpu', debug: 0 } });
    if (!who && fs.existsSync(at('speaker.onnx'))) who = new sherpa.SpeakerEmbeddingExtractor({ model: at('speaker.onnx'), numThreads: 2, debug: false });
  }
  // a voice as a list of numbers; two recordings of one person point the same way (1 = same, about 0.15 = strangers)
  function print(samples) { const st = who.createStream(); st.acceptWaveform({ samples, sampleRate: RATE }); const v = who.compute(st, false), n = Math.hypot(...v) || 1; return Array.from(v, (x) => x / n); }
  const like = (samples) => print(samples).reduce((a, x, i) => a + x * me[i], 0);
  const guard = () => !!(opts.onlyMe && me && who);
  // the shorter the sound, the less it proves; just after a sure match, a short "yes" is trusted a little more
  function mine(samples) { if (!guard()) return true; const sec = samples.length / RATE, p = like(samples), need = sec >= 1.5 ? 0.42 : sec >= 0.8 ? 0.35 : Date.now() - sure < 20000 ? 0.24 : 0.33; if (p >= 0.42) sure = Date.now(); return p >= need; }
  function voice() {
    if (!tts) { const f = (n) => at('voice', n); tts = new sherpa.OfflineTts({ model: { supertonic: { durationPredictor: f('duration_predictor.int8.onnx'), textEncoder: f('text_encoder.int8.onnx'), vectorEstimator: f('vector_estimator.int8.onnx'), vocoder: f('vocoder.int8.onnx'), ttsJson: f('tts.json'), unicodeIndexer: f('unicode_indexer.bin'), voiceStyle: f('voice.bin') }, numThreads: threads, provider: 'cpu', debug: 0 }, maxNumSentences: 1 }); }
  }
  function transcribe(samples) {
    const go = (lang) => { const st = asr.createStream(); st.setOption('language', lang); st.acceptWaveform({ samples, sampleRate: RATE }); asr.decode(st); return once(String(asr.getResult(st).text || '').trim()); };
    let text = go({ ar: 'ar', en: 'en' }[opts.language] || 'auto'); if (text && !['ar', 'en'].includes(opts.language) && foreign(text)) text = go('ar');
    return NOISE.test(text) ? '' : text;
  }
  function audio(chunk) {
    if (held || mode === 'off') return;
    if (mode === 'asleep') {
      tail.push(chunk); if (tail.length > 15) tail.shift(); if (!kws) return; ks.acceptWaveform({ samples: chunk, sampleRate: RATE });
      while (kws.isReady(ks)) { kws.decode(ks); if (kws.getResult(ks).keyword) { kws.reset(ks); if (guard() && like(joined(tail)) < 0.28) { emit('stranger'); return; } emit('wake'); return; } }
      return;
    }
    const all = new Float32Array(left.length + chunk.length); all.set(left); all.set(chunk, left.length); let i = 0;
    for (; i + 512 <= all.length; i += 512) vad.acceptWaveform(all.subarray(i, i + 512));
    left = all.slice(i);
    const on = vad.isDetected(); if (on !== voiced) { voiced = on; talk = []; if (!on && shown) { shown = false; emit('voice', false); } }
    // "Listening" appears once it is clear that it is speech, and the owner's
    if (on && !shown) { talk.push(chunk); if (talk.length === (guard() ? 10 : 4) && (!guard() || like(joined(talk)) > 0.25)) { shown = true; emit('voice', true); } }
    while (!vad.isEmpty()) {
      const seg = vad.front(false).samples; vad.pop();
      if (enrol) { enrol.push(seg); const sec = enrol.reduce((a, x) => a + x.length, 0) / RATE; if (sec >= 12) { const v = print(joined(enrol)); enrol = null; me = v; sure = Date.now(); emit('enrolled', v); } else emit('enrol', sec / 12); continue; }
      if (level(seg) < 0.008 || !mine(seg)) { emit('stranger'); continue; }
      emit('hearing'); emit('heard', { text: transcribe(seg) });
    }
  }
  // loudness of the loudest fifth, so pauses do not count
  function level(x) { const e = []; for (let i = 0; i + 320 <= x.length; i += 320) { let s = 0; for (let k = i; k < i + 320; k++) s += x[k] * x[k]; e.push(Math.sqrt(s / 320)); } e.sort((a, b) => b - a); return e[Math.floor(e.length / 5)] || 0; }
  function joined(list) { const out = new Float32Array(list.reduce((a, x) => a + x.length, 0)); let n = 0; for (const x of list) { out.set(x, n); n += x.length; } return out; }
  function clear() { left = new Float32Array(0); if (vad) { vad.reset(); while (!vad.isEmpty()) vad.pop(); } if (kws) ks = kws.createStream(); voiced = shown = false; talk = []; tail = []; }
  return {
    // the wake model is cheap and always ready; the speech model is only loaded when the pet is awake
    set(o) { const w = [opts.wakeName, opts.wake].join(); opts = { ...opts, ...o }; if ('me' in o) me = o.me; if (me && !who && fs.existsSync(at('speaker.onnx'))) who = new sherpa.SpeakerEmbeddingExtractor({ model: at('speaker.onnx'), numThreads: 2, debug: false }); if (!kws || w !== [opts.wakeName, opts.wake].join()) { kws = wakeUp(); ks = kws && kws.createStream(); } clap = clapper(opts.clapLevel); if (mode === 'awake') ears(); return { wake: !!kws }; },
    mode(m) { mode = m; if (m === 'awake') ears(); clear(); },
    hold(b) { held = b; clear(); },
    audio, transcribe,
    raw(chunk) { if (mode === 'awake' && opts.clap && clap && clap(chunk)) emit('clap'); },
    enrol(on) { enrol = on ? [] : null; if (on) { ears(); emit('enrol', 0); } },
    speak({ id, text, sid, speed }) {
      const born = Date.now();
      speaking = speaking.then(async () => {
        if (born < stopAt) return;
        voice();
        const a = await tts.generateAsync({ text, sid, speed, enableExternalBuffer: false, generationConfig: { sid, speed, numSteps: 5, extra: { lang: langOf(text) } } });
        if (born >= stopAt) emit('audio', { id, samples: a.samples, rate: a.sampleRate });
      }).catch((e) => emit('error', { id, message: String((e && e.message) || e) }));
      return speaking;
    },
    warm() { voice(); },
    quiet() { stopAt = Date.now() + 1; },
  };
}
module.exports = { create, pieces, clapper, langOf, foreign, once, NOISE };
