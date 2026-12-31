'use strict';
// The pet's ears and voice, all on this PC (sherpa-onnx): wake name, voice detection, speech to text, whose voice it is, clap, and the Supertonic voices.
// Runs in its own process (speech-worker.js) because every one of these calls blocks. Nothing here writes audio anywhere.
const fs = require('node:fs');
const path = require('node:path');
const RATE = 16000;

// The wake name. A small model writes down what it hears in English letters, roughly: "Hey Pico" comes out as HEY PECO, HAPIKO or HIGH PEACO. So the
// name is compared by sound: vowels are loose, P is also B (as in Arabic), C is K. It has to be the whole word, right after "hey", or said alone:
// everyday Arabic such as "hiyya bikull" (HE HAD BECOME) or "ya akhi bikoon" stays asleep.
const SOUND = [[/^X/, '[XKS]+'], [/^(CK|C|K|Q)/, '[CKQG]+H?'], [/^(PH|F|V)/, '(?:PH|[FV])+'], [/^(P|B)/, '[PB]+'], [/^(S|Z)/, '[SZC]+'], [/^(T|D)/, '[TD]+'], [/^(G|J)/, '[GJ]+'], [/^[AEIOUYW]+/, '[AEIOUYWH ]*'], [/^H/, 'H?']];
function sound(word) {
  let out = '';
  while (word) { const [re, to] = SOUND.find(([r]) => r.test(word)) || [/^./, word[0] + '+ ?'], n = re.exec(word)[0].length; out += n === word.length && to.endsWith(' ]*') ? '[AEIOUYWH]+' : to; word = word.slice(n); }
  return out;
}
// null when the name cannot be used: it needs English letters. sure 0..1: above a quarter, the name alone is enough
function called(wakeName, sure = 0.5) {
  const w = String(wakeName).toUpperCase().replace(/[^A-Z ]/g, ' ').trim().split(/\s+/).filter(Boolean), greets = w.length > 1 && /^(HEY|HI|YA|HELLO|OK|OKAY)$/.test(w[0]), name = greets ? w.slice(1) : w; if (name.join('').length < 2) return null;
  const n = name.map(sound).join(' ?'), g = !greets ? '' : /^OK/.test(w[0]) ? 'O[KC]+[AEIOUY]* ?' : w[0] === 'HELLO' ? 'H[AEIOU]L+[AEIOUW]* ?' : '(?:H[AEIOUY]*(?:GH)?|YA) ?', full = new RegExp(`(?:^| )${g}${n}(?= |$)`), alone = new RegExp(`^(?:[AI] ?)?${n}$`);
  return (text) => { const t = String(text).toUpperCase().trim().replace(/^(AND? )+/, '').replace(/( AND?)+$/, ''); return full.test(t) || (sure > 0.25 && alone.test(t)); };
}

// Hand claps, from the unprocessed microphone. It looks at fast changes only (treble), where a clap towers over voices and fans.
// A clap rings on in the room for a moment; a key or a mouse click is over at once. A small sound model (judge) then rules out
// typing, knocks, voices and coughs, and knows repeated clapping. Tuned on real recordings, half of them kept aside to check it.
function clapper(level = 0.5, judge = null) {
  const W = 80, KEEP = 14400, min = Math.max(0.02, 0.095 - 0.09 * level); let bg = 0.002, part = [], prev = 0, n = 0, last = -999, rest = 0, open = [], near = [], hist = [0, 0, 0], past = new Float32Array(0);
  const real = (c) => { const sum = (a, b, k) => c.b.slice(a, b).reduce((x, y) => x + y[k], 0), pk = Math.max(...c.b.slice(0, 5).map((x) => x[0])), p = c.b.findIndex((x) => x[0] === pk), tail = sum(p + 4, p + 12, 0) / 8 / pk, bright = Math.sqrt(sum(p, p + 4, 1) / (sum(p, p + 4, 2) + 1e-12)); return pk > min && tail > 0.12 && tail < 0.9 && bright > 0.42 && bright < 1.1; };
  return (samples, talking) => {
    let hit = false; const all = new Float32Array(past.length + samples.length); all.set(past); all.set(samples, past.length);
    for (let i = 0; i < samples.length; i++) {
      part.push(samples[i]); if (part.length < W) continue;
      let e = 0, q = 0; for (const x of part) { e += x * x; q += (x - prev) * (x - prev); prev = x; } const d = Math.sqrt(q / W); part = []; n++; if (rest) rest--;
      for (const c of open) c.b.push([d, q, e]);
      if (d > bg * 4 && d > 0.02 && d > hist[0] * 2.5 && n - last > 16) { last = n; near.push(n); open.push({ b: [[d, q, e]] }); }
      bg += (Math.min(d, bg * 2 + 0.0005) - bg) * 0.04; hist = [hist[1], hist[2], d];
      if (open.length && open[0].b.length >= 60) { // 0.3 seconds later the whole sound is known
        const c = open.shift(); near = near.filter((x) => n - x < 260); if (rest) continue; const ok = !talking && near.length < 5 && real(c), // five in a row is typing or steps
          end = past.length + i + 1, j = judge && judge(all.slice(Math.max(0, end - KEEP), end));
        if (j ? j.clap > 0.15 || (ok && Math.log((j.hands + 1e-6) / (j.other + 1e-6)) > -5.2) : ok) { hit = true; rest = 200; }
      }
    }
    past = all.slice(-KEEP); return hit;
  };
}
// what the sound model hears in 0.9 seconds
const HANDS = ['Clapping', 'Applause', 'Hands', 'Finger snapping', 'Slap, smack'], OTHER = ['Speech', 'Laughter', 'Cough', 'Sneeze', 'Breathing', 'Walk, footsteps', 'Typing', 'Computer keyboard', 'Door', 'Creak', 'Wood', 'Animal'];
function soundJudge(sherpa) {
  const dir = path.join(__dirname, '..', 'native', 'clap').replace(/app\.asar(?=[\\/])/, 'app.asar.unpacked'), t = new sherpa.AudioTagging({ model: { ced: path.join(dir, 'model.int8.onnx'), numThreads: 1, debug: 0, provider: 'cpu' }, labels: path.join(dir, 'class_labels_indices.csv'), topK: 527 });
  return (samples) => { const st = t.createStream(); st.acceptWaveform({ samples, sampleRate: RATE }); const r = { clap: 0, hands: 0, other: 0 }; for (const e of t.compute(st, 527)) { if (e.name === 'Clapping' || e.name === 'Applause') r.clap = Math.max(r.clap, e.prob); if (HANDS.includes(e.name)) r.hands = Math.max(r.hands, e.prob); else if (OTHER.includes(e.name)) r.other = Math.max(r.other, e.prob); } return r; };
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
  let hear; const judge = (x) => { if (hear === undefined) { try { hear = soundJudge(sherpa); } catch { hear = null; /* without it, only the rule decides */ } } return hear && hear(x); };
  const at = (...p) => path.join(dir, ...p), threads = Math.max(2, Math.min(6, Math.floor(require('node:os').cpus().length / 2)));
  let opts = {}, mode = 'off', held = false, kws = null, ks = null, isName = null, quiet = 99, sofar = 0, maybe = 0, before = [], vad = null, asr = null, who = null, me = null, enrol = null, sure = 0, talk = [], shown = false, spoke = 0, parts = [], ends = 0, clock = 0, own = new Map(), sid = 0, rec = null, past = [], from = 0, last = 0, began = 0, peak = 0, ready = null, tts = null, clap = null, left = new Float32Array(0), voiced = false;
  let speaking = Promise.resolve(), stopAt = 0;

  function wakeUp() {
    isName = called(opts.wakeName || 'Hey Pico', opts.wake ?? 0.5); const model = (n) => at('wake', `${n}-epoch-12-avg-2-chunk-16-left-64.int8.onnx`), tokens = at('wake', 'tokens.txt');
    if (!isName || !fs.existsSync(tokens)) return null;
    return kws || new sherpa.OnlineRecognizer({ featConfig: { sampleRate: RATE, featureDim: 80 }, modelConfig: { transducer: { encoder: model('encoder'), decoder: model('decoder'), joiner: model('joiner') }, tokens, numThreads: 1, provider: 'cpu', debug: 0 }, decodingMethod: 'modified_beam_search', maxActivePaths: 8 });
  }
  // asleep: silence costs nothing, the model only runs while there is a sound
  function doze(chunk) {
    if (!kws) return; let e = 0; for (const x of chunk) e += x * x; const loud = Math.sqrt(e / chunk.length) > 0.0025;
    if (loud) quiet = 0; else quiet++;
    if (quiet > 10) { ks = null; sofar = maybe = 0; before.push(chunk); if (before.length > 3) before.shift(); return; }
    const feed = ks && sofar < 100 ? [chunk] : [...(ks ? [] : before), chunk]; if (!ks || sofar >= 100) { ks = kws.createStream(); sofar = maybe = 0; } before = []; sofar++; // a new line every ten seconds
    for (const samples of feed) ks.acceptWaveform({ samples, sampleRate: RATE }); while (kws.isReady(ks)) kws.decode(ks);
    const hit = isName(kws.getResult(ks).text); if (!maybe) maybe = hit ? 1 : 0; else if (++maybe > 4) { maybe = 0; if (hit) { ks = null; before = []; emit('wake'); } } // "he beco..." may still become another word: wait 0.4 seconds
  }
  // about 1 GB, so only while there is a conversation: it comes with the first words and goes with the process after a quiet while
  function words() {
    if (asr) return; emit('loading', true);
    asr = new sherpa.OfflineRecognizer({ featConfig: { sampleRate: RATE, featureDim: 80 }, modelConfig: { cohereTranscribe: { encoder: at('speech', 'cohere-encoder.int8.onnx'), decoder: at('speech', 'cohere-decoder.int8.onnx'), usePunct: true, useItn: true }, tokens: at('speech', 'tokens.txt'), numThreads: threads, provider: 'cpu', debug: 0 } });
    emit('loading', false);
  }
  function ears() {
    if (!vad) vad = new sherpa.Vad({ sileroVad: { model: at('vad', 'silero_vad.onnx'), threshold: 0.6, minSpeechDuration: 0.3, minSilenceDuration: 0.55, maxSpeechDuration: 20, windowSize: 512 }, sampleRate: RATE, numThreads: 1, provider: 'cpu', debug: 0 }, 30);
    if (!who && fs.existsSync(at('speaker.onnx'))) who = new sherpa.SpeakerEmbeddingExtractor({ model: at('speaker.onnx'), numThreads: 2, debug: false });
  }
  // a voice as a list of numbers; two recordings of one person point the same way (1 = same, about 0.15 = strangers)
  function print(samples, rate = RATE) { const st = who.createStream(); st.acceptWaveform({ samples, sampleRate: rate }); const v = who.compute(st, false), n = Math.hypot(...v) || 1; return Array.from(v, (x) => x / n); }
  const like = (samples) => print(samples).reduce((a, x, i) => a + x * me[i], 0);
  const guard = () => !!(opts.onlyMe && me && who);
  // the shorter the sound, the less it proves; just after a sure match, a short "yes" is trusted a little more
  function mine(samples) { if (!guard()) return true; const sec = samples.length / RATE, p = like(samples), need = sec >= 1.5 ? 0.42 : sec >= 0.8 ? 0.35 : Date.now() - sure < 20000 ? 0.24 : 0.33; if (p >= 0.42) sure = Date.now(); return p >= need; }
  function voice() {
    if (!tts) { const f = (n) => at('voice', n); tts = new sherpa.OfflineTts({ model: { supertonic: { durationPredictor: f('duration_predictor.int8.onnx'), textEncoder: f('text_encoder.int8.onnx'), vectorEstimator: f('vector_estimator.int8.onnx'), vocoder: f('vocoder.int8.onnx'), ttsJson: f('tts.json'), unicodeIndexer: f('unicode_indexer.bin'), voiceStyle: f('voice.bin') }, numThreads: threads, provider: 'cpu', debug: 0 }, maxNumSentences: 1 }); }
  }
  function transcribe(samples) {
    words();
    const go = (lang) => { const st = asr.createStream(); st.setOption('language', lang); st.acceptWaveform({ samples, sampleRate: RATE }); asr.decode(st); return once(String(asr.getResult(st).text || '').trim()); };
    let text = go({ ar: 'ar', en: 'en' }[opts.language] || 'auto'); if (text && !['ar', 'en'].includes(opts.language) && foreign(text)) text = go('ar');
    return NOISE.test(text) ? '' : text;
  }
  // While the pet itself talks, its own voice can come back through the speakers
  const echo = (samples) => { const o = held && who && own.get(sid); if (!o) return false; const v = print(samples), dot = (b) => v.reduce((a, x, i) => a + x * b[i], 0), p = dot(o); return p > 0.5 && (!me || p > dot(me)); };
  // What was said between two real silences is one message, however many short pauses it has
  function settle() {
    const said = parts; parts = []; ends = 0; if (!said.length) return;
    emit('hearing'); const gap = new Float32Array(RATE * 0.2), out = []; let some = [], n = 0;
    const flush = () => { if (some.length) { const x = ready && some.length === 1 && ready.seg === some[0] ? ready.text : transcribe(joined(some.flatMap((s) => [s, gap]))); if (x) out.push(x); } some = []; n = 0; };
    for (const s of said) { if (n + s.length > RATE * 25) flush(); some.push(s); n += s.length; } flush();
    ready = null; shown = false; emit('heard', { text: out.join(' ') });
  }
  // Follows the owner through other people's talk, where there is never a real silence. Once somebody speaks, the last second is compared with the
  // owner's voice again and again: from = where the owner began, last = when they were last heard. Without a learned voice, loudness has to do:
  // the owner is the one close to the microphone.
  const cut = (a, b) => { const x = joined(past), end = clock - x.length; return x.slice(Math.max(0, a - end), Math.max(0, b - end)); };
  const rms = (x) => { let e = 0; for (const v of x) e += v * v; return Math.sqrt(e / (x.length || 1)); };
  function follow(chunk) {
    past.push(chunk); if (past.length > 260) past.shift(); if (!voiced) return;
    const loud = rms(chunk), n = Math.round((clock - began) / 1600); if (!guard()) { peak = Math.max(peak * 0.999, loud); if (loud > peak * 0.25) { if (!from) from = began; last = clock; } return; }
    if (from && loud > peak * 0.2 && who.sure) last = clock;
    if (n < 6 || n % 4) return; const near = joined(past.slice(-12)), v = level(near); who.sure = v >= Math.max(0.008, (opts.loud || 0) * 0.35) && like(near) > (from ? 0.25 : 0.33); if (!who.sure) return;
    peak = Math.max(...past.slice(-12).map(rms)); if (!from) { from = Math.max(began, clock - RATE * 1.6); last = clock; }
  }
  // Written down as soon as there is a short silence, while it waits to see if more comes: then the answer does not have to wait for it
  function early() { if (parts.length === 1 && asr && parts[0].length < RATE * 25) ready = { seg: parts[0], text: transcribe(parts[0]) }; }
  // how loud the owner usually is: people further from the microphone are much quieter
  function known(x) { if (!guard()) return; const v = level(x); opts.loud = opts.loud ? opts.loud * 0.7 + v * 0.3 : v; emit('loud', opts.loud); }
  function take(seg) {
    if (from) { const x = cut(Math.max(began - RATE * 0.3, from), Math.min(clock, last + RATE * 0.25)); from = 0; if (x.length > RATE * 0.3) { sure = Date.now(); known(x); return x; } }
    if (level(seg) < Math.max(0.008, (opts.loud || 0) * 0.25) || !mine(seg)) return null; if (Date.now() - sure < 500) known(seg); return seg;
  }
  function segments() {
    let got = false;
    while (!vad.isEmpty()) {
      const seg = vad.front(false).samples; vad.pop();
      if (enrol) { enrol.push(seg); const sec = enrol.reduce((a, x) => a + x.length, 0) / RATE; if (sec >= 12) { const v = print(joined(enrol)); opts.onlyMe !== false && emit('loud', opts.loud = level(joined(enrol))); enrol = null; me = v; sure = Date.now(); emit('enrolled', v); } else emit('enrol', sec / 12); continue; }
      const x = take(seg); if (!x || echo(x)) { if (!parts.length) { shown = false; emit('stranger'); } continue; }
      parts.push(x); got = true; ends = clock + Math.max(0, (opts.pause ?? 1.2) - 0.55) * RATE;
    }
    return got;
  }
  // In a recording made by hand, leaves out what is surely somebody else: far quieter than the loudest talker, or a long stretch in a clearly different voice
  function others(list) {
    const v = list.map(rms), top = [...v].sort((a, b) => b - a)[Math.floor(Math.min(list.length * 0.05, 20))] || 0, runs = []; let run = null;
    v.forEach((e, i) => { if (e < Math.max(0.004, top * 0.3)) return; if (!run || i - run[1] > 6) runs.push(run = [i, i]); else run[1] = i; });
    const kept = runs.map(([a, b]) => joined(list.slice(Math.max(0, a - 3), b + 4))).filter((x) => !guard() || x.length < RATE * 1.8 || like(x) > 0.15);
    return joined(kept.length ? kept : list);
  }
  // The owner pressed start: everything until they press stop is the message. No waiting for silence.
  function record(on) {
    if (on) { clear(); rec = []; ears(); return; }
    if (!rec) return; const some = rec.some((c) => rms(c) >= 0.006), x = some ? others(rec) : null; rec = null; let text = '';
    if (some) { emit('hearing'); const out = []; for (let i = 0; i < x.length;) { let end = Math.min(x.length, i + RATE * 25); if (end < x.length) { let low = Infinity; for (let k = end - RATE * 5; k < end; k += 1600) { const r = rms(x.subarray(k, k + 1600)); if (r < low) { low = r; end = k + 800; } } } out.push(transcribe(x.slice(i, end))); i = end; } text = out.filter(Boolean).join(' '); } // long talk is cut at its quietest moments
    emit('heard', { text, manual: true });
  }
  function audio(chunk) {
    if (mode === 'off') return; clock += chunk.length;
    if (mode === 'asleep') { doze(chunk); return; }
    if (rec) { rec.push(chunk); if (rec.length >= 1800) { emit('full'); } return; }
    const all = new Float32Array(left.length + chunk.length); all.set(left); all.set(chunk, left.length); let i = 0;
    for (; i + 512 <= all.length; i += 512) vad.acceptWaveform(all.subarray(i, i + 512));
    left = all.slice(i);
    const on = vad.isDetected(); if (on !== voiced) { voiced = on; spoke = Date.now(); talk = on ? [...before] : []; if (on) { began = clock - before.length * 1600; from = last = peak = 0; if (who) who.sure = false; } }
    before.push(chunk); if (before.length > 4) before.shift(); // the first moment of speech, from before it was sure
    if (!enrol) follow(chunk);
    // "Listening" appears once it is clear that it is speech, and the owner's
    if (on && !shown) { talk.push(chunk); const k = talk.length; if ((k === (guard() ? 8 : 6) || k === 13 || (guard() && from && k > 13 && k % 3 === 0)) && (!guard() || from || (level(joined(talk)) >= (opts.loud || 0) * 0.3 && like(joined(talk)) > 0.25)) && !(held && (level(joined(talk)) < 0.008 || echo(joined(talk))))) { shown = true; emit('voice', true); words(); } }
    const got = segments();
    // the owner has finished, but the room has not
    if (voiced && from && clock - last > (opts.pause ?? 1.2) * RATE) { vad.flush(); segments(); vad.reset(); voiced = false; settle(); return; }
    if (got && !voiced) early();
    if (parts.length && !voiced && clock >= ends) settle();
  }
  // loudness of the loudest fifth, so pauses do not count
  function level(x) { const e = []; for (let i = 0; i + 320 <= x.length; i += 320) { let s = 0; for (let k = i; k < i + 320; k++) s += x[k] * x[k]; e.push(Math.sqrt(s / 320)); } e.sort((a, b) => b - a); return e[Math.floor(e.length / 5)] || 0; }
  function joined(list) { const out = new Float32Array(list.reduce((a, x) => a + x.length, 0)); let n = 0; for (const x of list) { out.set(x, n); n += x.length; } return out; }
  function clear() { left = new Float32Array(0); if (vad) { vad.reset(); while (!vad.isEmpty()) vad.pop(); } ks = null; before = []; quiet = 99; maybe = 0; voiced = shown = false; talk = []; parts = []; rec = ready = null; past = []; from = last = 0; }
  return {
    // the wake model is cheap and always ready; the speech model is only loaded when the pet is awake
    set(o) { const w = [opts.wakeName, opts.wake].join(); opts = { ...opts, ...o }; if ('me' in o) me = o.me; if (!kws || w !== [opts.wakeName, opts.wake].join()) { kws = wakeUp(); ks = null; } clap = clapper(opts.clapLevel, judge); if (mode === 'awake') ears(); return { wake: !!kws }; },
    mode(m) { mode = m; if (m === 'awake') ears(); clear(); },
    hold(b) { held = b; }, // busy thinking or talking: it still listens, so the owner can cut in
    cancel() { clear(); },
    // the owner pressed the button: what was said so far is the whole message
    done() { if (mode !== 'awake' || !vad) return; vad.flush(); segments(); settle(); clear(); },
    record,
    audio, transcribe,
    raw(chunk) { if (mode === 'awake' && opts.clap && clap && clap(chunk, voiced || Date.now() - spoke < 700)) emit('clap'); },
    enrol(on) { enrol = on ? [] : null; if (on) { ears(); emit('enrol', 0); } },
    speak({ id, text, sid: as, speed }) {
      const born = Date.now();
      speaking = speaking.then(async () => {
        if (born < stopAt) return;
        voice();
        const a = await tts.generateAsync({ text, sid: as, speed, enableExternalBuffer: false, generationConfig: { sid: as, speed, numSteps: 5, extra: { lang: langOf(text) } } });
        if (who && !own.has(as) && a.samples.length > a.sampleRate * 1.5) own.set(as, print(a.samples.slice(0, a.sampleRate * 4), a.sampleRate)); sid = as;
        if (born >= stopAt) emit('audio', { id, samples: a.samples, rate: a.sampleRate });
      }).catch((e) => emit('error', { id, message: String((e && e.message) || e) }));
      return speaking;
    },
    warm({ speak } = {}) { if (mode === 'awake') words(); if (speak) voice(); },
    quiet() { stopAt = Date.now() + 1; },
  };
}
module.exports = { create, called, clapper, langOf, foreign, once, NOISE };
