'use strict';
// The desktop pet, main-process side: its floating window, settings window, microphone rule, and who is doing what when.
// asleep -> (wake name or click) -> listening -> thinking -> talking -> listening ... It sleeps only when told to, and then only its name or a click wakes it.
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const Config = require('./config'), Words = require('./words'), { langOf } = require('./speech-core');
const { WHERE } = require('./actions');

function createPet({ dataDir, modelsDir, home, cfgOf, saveCfg, sdk, claudePath, get, act, main, chatPage, showMain, chat, addProject, log = () => {}, desktop }) {
  // Electron owns its own windows. Tauri supplies a host for the same pet state machine.
  const { BrowserWindow, ipcMain, screen, session, utilityProcess, nativeTheme } = desktop || require('electron');
  const dir = path.join(dataDir, 'pet'), models = modelsDir || path.join(dir, 'models'), packs = require('./packs').create(models), ME = path.join(dir, 'voice.json'), memory = require('./memory').create(path.join(dir, 'memory.json'));
  let cfg = Config.clean(cfgOf()), win = null, setWin = null, ears = null, earsOk = false, mode = 'asleep', rested = false, timer = null, light = false, asking = null, turn = 0, open = 0, thinking = false, mood = 'normal', near = false, recording = false, loud = 0, asked = null, told = '', since = 0, marks = {}, used = null, solid = false, watch = null;
  const send = (k, d) => { if (desktop) return desktop.emit('pet', k, d); if (win && !win.isDestroyed()) win.webContents.send('pet', k, d); };
  const tell = (k, d) => { if (desktop) return desktop.emit('pet-settings', k, d); if (setWin && !setWin.isDestroyed()) setWin.webContents.send('pet', k, d); };
  // the owner's voice, as numbers it cannot be played back from; kept only on this PC
  let me = null, enrolling = false; try { const v = JSON.parse(fs.readFileSync(ME, 'utf8')); if (Array.isArray(v) && v.length > 100 && v.every(Number.isFinite)) me = v; } catch { /* not learned yet */ }
  function learned(v) { enrolling = false; me = v; try { fs.mkdirSync(dir, { recursive: true }); fs.writeFileSync(ME, JSON.stringify(v), { mode: 0o600 }); } catch (e) { log('pet voice: ' + e.message); } send('act', 'laugh'); set('listening'); tell('enrol', 1); pushStatus(); }
  function enrol(on) {
    if (!on) { enrolling = false; if (ears) ears.postMessage({ kind: 'enrol', data: false }); if (mode === 'listening') set('listening'); return; }
    if (!packs.has('ears')) return; if (!cfg.enabled || !cfg.listen || cfg.muted) change({ enabled: true, listen: true, muted: false });
    setTimeout(() => { if (mode === 'asleep') wake(); if (mode !== 'listening') { stopTalk(); set('listening'); } enrolling = true; if (ears) ears.postMessage({ kind: 'enrol', data: true }); }, win ? 0 : 2500);
  }
  const status = () => ({ cfg, packs: Object.fromEntries(['ears', 'voice'].map((n) => [n, { has: packs.has(n), busy: packs.busy(n), mb: Math.round(packs.size(n) / 1e6) }])), wake: earsOk, knowsMe: !!me, facts: memory.all(), voices: Config.VOICES, brains });
  // the runtimes and models to choose from: the same list the Settings page of the dashboard shows
  let brains = { has: {}, models: {} }, finding = null;
  async function findBrains(tries = 0) { // right after a start the dashboard needs up to a minute for its first list, so it is asked again while the window is open
    clearTimeout(finding);
    const has = require('../platform').has, m = { claude: ['claude-haiku-5-5', 'claude-sonnet-5-5', 'claude-opus-5-5'], opencode: [], codex: ['default'] };
    try { const r = await get('/api/wv/settings?scope=global'), o = (r.json && r.json.modelOptions) || {}; for (const k in m) if (Array.isArray(o[k]) && o[k].length) m[k] = k === 'claude' ? [...new Set([...m[k], ...o[k].filter((x) => x.includes('-'))])] : o[k]; } catch { /* the dashboard is not up yet: the short list stays */ }
    const loading = has('opencode') && !m.opencode.length && tries < 20;
    brains = { has: { claude: true, opencode: has('opencode'), codex: has('codex') }, models: m, loading }; tell('status', status());
    if (loading && setWin) finding = setTimeout(() => { if (setWin) findBrains(tries + 1); }, 4000);
  }
  let testing = null;
  function testBrain() { // one tiny question to the chosen model, without the pet's tools
    if (testing) return; let said = ''; const end = (ok, text) => { const b = testing; testing = null; if (b) b.end(); tell('brainTest', { ok, text: String(text).slice(0, 300) }); };
    testing = require('./brains').create({ sdk, claudePath, dir: path.join(dir, 'session'), cfg: () => cfg, memory: { pick: () => [], find: () => [] }, tools: () => [], emit(k, d) { if (k === 'sentence') said += d + ' '; else if (k === 'done') end(!!said, said || 'It gave no answer.'); else if (k === 'failed') { log('pet brain test: ' + d); end(false, d); } } });
    testing.say('Say hello in five words or less.');
  }
  const pushStatus = () => { send('cfg', { cfg, ears: canHear() }); tell('status', status()); };

  // ---------- states ----------
  const canHear = () => (recording || (cfg.listen && !cfg.muted)) && packs.has('ears');
  function set(m) { const turned = (mode === 'asleep') !== (m === 'asleep'); mode = m; send('mode', m); if (turned && !desktop) mouse(); clearTimeout(timer); if (m === 'listening') timer = setTimeout(rest, 300000); if (ears) ears.postMessage({ kind: 'hold', data: m === 'talking' || m === 'thinking' }); }
  function sleep() { if (mode === 'asleep') return; drop(); stopTalk(); if (asking) answer(false); set('asleep'); light = false; brain.end(); stopEars(); startEars(); } // a fresh process holds only the small wake model: about 1 GB is free while it sleeps
  // awake but nobody has talked for five minutes (the big model can take half a minute to come back on a busy PC): still listening, without the big models and the Claude session. The next words bring them back.
  function rest() { if (mode !== 'listening' || light) return; if (near || recording || enrolling || packs.busy('ears') || packs.busy('voice')) { timer = setTimeout(rest, 30000); return; } light = true; brain.end(); stopEars(); startEars(); }
  function wake() { if (mode !== 'asleep') return; send('act', 'wake'); set('listening'); earMode(); warm(); }
  function warm() { light = false; if (!desktop) brain.warm(); if (ears) ears.postMessage({ kind: 'warm', data: { speak: cfg.speak && packs.has('voice') } }); }
  function earMode() { if (ears) ears.postMessage({ kind: 'mode', data: !canHear() ? 'off' : mode === 'asleep' ? 'asleep' : 'awake' }); }
  function stopTalk() { turn++; open = 0; thinking = false; if (ears) ears.postMessage({ kind: 'quiet' }); send('hush'); brain.stop(); }
  // the stop button, a click while it talks, or "stop": it says nothing more and drops what it was hearing
  function hush() { if (mode === 'asleep') return; if (asking) answer(false); drop(); stopTalk(); near = false; if (ears) ears.postMessage({ kind: 'cancel' }); send('voice', false); set('listening'); }
  // Start and stop by hand: it takes in everything until the owner says it is done, however noisy the room is or long the pauses are. It works with
  // listening switched off too: the microphone is then open only in between.
  function drop() { if (!recording) return; recording = false; send('rec', false); earMode(); pushStatus(); }
  function record(on) {
    if (!on) { if (!recording) return; if (ears) ears.postMessage({ kind: 'record', data: false }); near = false; drop(); return; }
    if (!packs.has('ears')) { settings('Listening'); return; } if (recording || enrolling) return;
    if (mode === 'asleep') wake(); if (thinking || open > 0) stopTalk(); if (mode !== 'asking') set('listening');
    recording = true; earMode(); if (ears) ears.postMessage({ kind: 'record', data: true }); pushStatus(); send('rec', true);
  }
  // the microphone button. Off in the middle of a sentence: what was said so far still gets its answer.
  function hearMe(on) {
    if (!packs.has('ears')) { settings('Listening'); return; }
    if (on) { if (cfg.muted || !cfg.listen) change({ muted: false, listen: true }); if (mode === 'asleep') wake(); else if (mode !== 'listening') hush(); return; }
    if (near && ears) ears.postMessage({ kind: 'done' }); near = false; send('voice', false); change({ muted: true });
  }
  function finish() {
    if (open > 0 || thinking || asking || mode === 'asleep') return; set('listening');
    if (used) log('pet turn: ' + JSON.stringify({ in: used.input_tokens, cached: used.cache_read_input_tokens, wrote: used.cache_creation_input_tokens, out: used.output_tokens, ms: marks })); used = null; // what a turn cost and how long it took
  }

  // ---------- what the owner says ----------
  async function heard(text, typed, manual) {
    if (mode === 'asleep' && !typed) return; // words that were still being worked out when it went to sleep
    if (!text && manual) { send('error', ['I didn’t hear anything', 'Check your microphone, then press start and try again.']); if (mode !== 'asking') set('listening'); return; }
    if (!text) { if (!typed) { send('pause', false); if (mode === 'listening') send('note', ''); } return; }
    if (asking) { const a = Words.answer(text); if (a !== null) { answer(a); return; } if (!typed) return; answer(false); }
    if (mode === 'asleep') wake(); if (light) warm();
    const busy = thinking || open > 0; if (busy && !typed && !manual && !me && Words.echo(text, told)) { send('pause', false); return; }
    const m = Words.match(text, cfg.name); if (m === 'hush') { hush(); return; }
    if (m && busy && m !== 'sleep') { send('pause', false); send('act', m); return; }
    if (m) { send('note', ''); if (m === 'sleep') sleep(); else send('act', m); if (mode !== 'asleep') set('listening'); return; }
    // still talking after a pause: both halves are one question, unless the first one is already being answered or acted on
    if (!typed && thinking && asked && !told && !asked.acted && Date.now() - asked.at < 10000) text = asked.text.replace(/[.…،,]+$/, '') + ' ' + text;
    if (thinking || open > 0) stopTalk();
    asked = { text, at: Date.now(), acted: false }; told = ''; thinking = true; since = Date.now(); marks = {}; const t = ++turn; set('thinking'); send('heard', text);
    let where = ''; const w = !desktop && main(); if (desktop) where = await desktop.where(); else if (w && w.isVisible()) where = await Promise.race([w.webContents.executeJavaScript(WHERE).catch(() => ''), new Promise((r) => setTimeout(r, 400, ''))]);
    if (t === turn) brain.say(text.slice(0, 2000), String(where || '').slice(0, 120));
  }
  const mark = (k) => { if (!marks[k]) { marks[k] = Date.now() - since; } };
  function say(text) {
    told += ' ' + text;
    mark('words');
    const id = turn + ':' + Math.random().toString(36).slice(2, 8), sid = cfg.twoVoices && langOf(text) === 'ar' ? cfg.voiceAr : cfg.voice; open++;
    const voice = cfg.speak && packs.has('voice') && ears; if (mode !== 'talking') set('talking'); send('say', { id, text, mood: cfg.feeling ? mood : 'normal', voice: !!voice });
    if (voice) ears.postMessage({ kind: 'speak', data: { id, text, sid, speed: cfg.rate * (cfg.feeling ? { sad: 0.92, sleepy: 0.88, excited: 1.08, angry: 1.04 }[mood] || 1 : 1) } });
  }
  // a change waits here until the owner clicks or says yes; silence for a minute means no
  function confirm(card) {
    if (asking) answer(false);
    return new Promise((resolve) => { const t = setTimeout(() => answer(false), 60000); asking = (v) => { clearTimeout(t); asking = null; send('asked'); if (mode === 'asking') set(thinking ? 'thinking' : 'listening'); resolve(v); }; if (!win) { answer(false); return; } set('asking'); send('ask', card); });
  }
  function answer(v) { if (asking) asking(!!v); }

  const petApi = { cfg: () => cfg, move: (m) => send('act', m), sleep: () => { setTimeout(function wait() { if (open > 0 || thinking) setTimeout(wait, 300); else sleep(); }, 300); } };
  // front: what the owner is looking at, which is the Chat page's own view while that is open
  const run = async (code, front) => { if (desktop) return desktop.drive(code, front); const v = front && chatPage ? chatPage() : null; if (v) return v.executeJavaScript(code, true); const w = main(); if (!w) throw new Error('The Workov window is not ready.'); if (w.webContents.isLoading()) await new Promise((r) => { const t = setTimeout(r, 8000); w.webContents.once('did-finish-load', () => { clearTimeout(t); setTimeout(r, 800); }); }); return w.webContents.executeJavaScript(code, true); };
  const tools = require('./actions').create({ home, get, act, run, show: showMain, chat, confirm, pet: petApi, memory, addProject });
  const mind = () => ({ opencode: 'OpenCode', codex: 'Codex' }[cfg.brain] || 'Claude');
  const brain = require('./brains').create({ sdk, claudePath, dir: path.join(dir, 'session'), cfg: () => cfg, memory, tools: (z) => tools(z), emit(kind, d) {
    if (kind === 'mood') mood = d; else if (kind === 'sentence') { if (mode !== 'asleep') say(d); }
    else if (kind === 'acted') { if (asked) asked.acted = true; }
    else if (kind === 'done') { thinking = false; used = d.usage; send('end'); finish(); tell('status', status()); }
    else if (mode === 'asleep' || (!thinking && !open)) log('pet brain: ' + d); // nobody is waiting for an answer: it starts again with the next question
    else { thinking = false; log('pet brain: ' + d); send('error', /log ?in|sign in|auth|credential|401/i.test(d) ? [mind() + ' is signed out', cfg.brain === 'claude' ? 'Open Workov and sign in to Claude, then ask me again.' : `Sign in to ${mind()} again or choose another model in my settings, under Brain.`] : ['I can’t reach ' + mind(), cfg.brain === 'claude' ? 'I can still do moves. Check your connection, then ask me again.' : 'I can still do moves. Try another model in my settings, under Brain.']); set('listening'); }
  } });

  // ---------- ears and voice process ----------
  function startEars() {
    if (ears || !(packs.has('ears') || packs.has('voice'))) return;
    const p = ears = desktop ? desktop.speech(models) : utilityProcess.fork(path.join(__dirname, 'speech-worker.js'), [models], { serviceName: 'Workov pet speech', stdio: 'ignore' });
    p.on('spawn', () => { try { os.setPriority(p.pid, os.constants.priority.PRIORITY_ABOVE_NORMAL); } catch { /* it only starts to talk later */ } });
    p.on('message', ({ kind, data }) => {
      if (ears !== p) return; // it was told to go: its last words must not wake the pet
      if (kind === 'ready') { earsOk = !!(data && data.wake); tell('status', status()); }
      else if (kind === 'wake') wake(); else if (kind === 'clap') { if (cfg.clap && (mode === 'listening' || mode === 'thinking')) { if (mode === 'listening') set('listening'); send('act', 'whip'); } }
      else if (kind === 'enrol') tell('enrol', data); else if (kind === 'enrolled') learned(data);
      else if (kind === 'stranger') { near = false; send('pause', false); if (mode === 'listening') { set('listening'); send('voice', false); } }
      else if (kind === 'voice') { near = true; if (light) warm(); if (mode === 'listening') send('voice', true); else if (mode === 'talking' || mode === 'thinking') send('pause', true); } // it goes quiet at once, and goes on if it was nothing
      else if (kind === 'hearing') { if (mode === 'listening') send('note', '…'); } else if (kind === 'heard') { near = false; if (mode === 'listening') set('listening'); heard(data.text, false, data.manual); }
      else if (kind === 'full') record(false); else if (kind === 'loud') loud = data; else if (kind === 'loading') send('loading', data);
      else if (kind === 'audio') { if (data.id.startsWith('test:')) tell('audio', data); else { mark('sound'); send('audio', data); } }
      else if (kind === 'error') { log('pet speech: ' + data.message); if (data.id) send('mute', data.id); }
    });
    p.on('exit', (c) => { if (ears === p) { ears = null; drop(); earsOk = false; log('pet speech stopped: ' + c); if (cfg.enabled && c) setTimeout(() => { if (cfg.enabled) startEars(); }, 5000); } });
    earsSet(); earMode();
  }
  function earsSet() { if (ears) ears.postMessage({ kind: 'set', data: { wakeName: cfg.wakeName, wake: cfg.wake, pause: cfg.pause, clap: cfg.clap, clapLevel: cfg.clapLevel, language: cfg.language, onlyMe: cfg.onlyMe, me, loud } }); }
  // It closes itself: that gives its memory back at once. A killed process can hold on to 1 GB for minutes, so that is only for one that does not answer.
  function stopEars() { const p = ears; ears = null; earsOk = false; if (!p) return; const late = setTimeout(() => { try { p.kill(); } catch { /* already gone */ } }, 8000); p.once('exit', () => clearTimeout(late)); p.postMessage({ kind: 'exit' }); }

  // ---------- windows ----------
  const PREFS = { preload: path.join(__dirname, 'preload.js'), partition: 'pet', sandbox: true, contextIsolation: true, nodeIntegration: false, autoplayPolicy: 'no-user-gesture-required' };
  const mine = (e) => [win, setWin].some((w) => w && !w.isDestroyed() && e.sender === w.webContents);
  function lock(w) { w.webContents.setWindowOpenHandler(() => ({ action: 'deny' })); w.webContents.on('will-navigate', (e) => e.preventDefault()); }
  const areas = () => screen.getAllDisplays().map((d) => ({ ...d.workArea }));
  function place(a) { if (!win || win.isDestroyed()) return; win.setBounds({ x: a.x, y: a.y, width: a.width, height: a.height }); send('origin', { x: a.x, y: a.y, width: a.width, height: a.height }); }
  // Clicks go through the window, except on the pet, so it has to know where the mouse is. Awake, Windows and macOS forward every movement, which costs
  // processor time all day; asleep it looks a few times a second instead. Linux forwards nothing, so there it always looks.
  const looks = () => process.platform === 'linux' || mode === 'asleep';
  function through() { if (win && !win.isDestroyed()) win.setIgnoreMouseEvents(!solid, { forward: !looks() }); }
  function mouse() {
    clearInterval(watch); through(); if (!win || !looks()) return; let was = ''; const w = win;
    watch = setInterval(() => { if (w.isDestroyed()) return; const p = screen.getCursorScreenPoint(), k = p.x + ',' + p.y; if (k === was) return; was = k; const b = w.getBounds(); send('cursor', { x: p.x - b.x, y: p.y - b.y }); }, mode === 'asleep' ? 120 : 60);
  }
  function start(asleep) {
    if (win) return;
    if (desktop) {
      win = desktop;
      mode = asleep ? 'asleep' : 'listening';
      desktop.show(cfg);
      return;
    }
    const all = areas(), at = all.find((a) => cfg.at && cfg.at.x >= a.x && cfg.at.x < a.x + a.width && cfg.at.y >= a.y && cfg.at.y <= a.y + a.height) || { ...screen.getPrimaryDisplay().workArea };
    win = new BrowserWindow({ x: at.x, y: at.y, width: at.width, height: at.height, frame: false, transparent: true, resizable: false, movable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true, hasShadow: false, show: false, title: cfg.name, webPreferences: { ...PREFS, backgroundThrottling: false } });
    win.setBounds(at); // Windows opens it at the wrong size on a screen with another scale, and the pet then stands below its own window
    solid = false; mouse(); win.setAlwaysOnTop(cfg.onTop, 'floating'); lock(win);
    win.loadFile(path.join(__dirname, 'pet.html')); win.on('closed', () => { win = null; clearInterval(watch); }); const w = win;
    w.webContents.on('did-finish-load', () => { if (w.isDestroyed()) return; send('start', { areas: areas(), origin: at, at: cfg.at || null, cfg, ears: canHear(), dark: nativeTheme.shouldUseDarkColors }); w.showInactive(); set(asleep ? 'asleep' : 'listening'); startEars(); earMode(); if (!asleep) warm(); });
    w.webContents.on('render-process-gone', (_e, d) => { log('pet window gone: ' + d.reason); if (!w.isDestroyed()) w.destroy(); });
  }
  function stop() { drop(); clearTimeout(timer); light = false; rested = mode === 'asleep'; if (asking) answer(false); brain.end(); stopEars(); mode = 'asleep'; if (win) { if (desktop) desktop.hide(); else if (!win.isDestroyed()) win.destroy(); } win = null; }
  function settings(tab) {
    if (desktop) { setWin = desktop; desktop.settings(tab); return; }
    if (setWin) { setWin.show(); setWin.focus(); if (tab) tell('tab', tab); return; }
    setWin = new BrowserWindow({ width: 860, height: 660, minWidth: 620, minHeight: 460, title: 'Pet settings', backgroundColor: nativeTheme.shouldUseDarkColors ? '#111214' : '#f7f7f5', icon: path.join(__dirname, '..', 'icon.png'), webPreferences: PREFS });
    setWin.removeMenu(); lock(setWin); setWin.loadFile(path.join(__dirname, 'settings.html'), { query: { tab: tab || '', dark: nativeTheme.shouldUseDarkColors ? '1' : '' } }); setWin.on('closed', () => { setWin = null; });
  }
  function change(c) {
    const was = cfg, at = cfg.at; cfg = Config.patch(cfg, c); if (at) cfg.at = at; saveCfg(cfg);
    if (cfg.enabled !== was.enabled) { if (cfg.enabled) start(); else stop(); }
    if (win && cfg.onTop !== was.onTop) { if (desktop) desktop.top(cfg.onTop); else win.setAlwaysOnTop(cfg.onTop, 'floating'); }
    if (['wakeName', 'wake', 'pause', 'clap', 'clapLevel', 'language', 'onlyMe'].some((k) => cfg[k] !== was[k])) earsSet();
    if (cfg.muted !== was.muted || cfg.listen !== was.listen) { if (!recording) earMode(); }
    if (['prompt', 'name', 'character', 'reply', 'remember', 'brain', 'modelClaude', 'modelOpencode', 'modelCodex'].some((k) => cfg[k] !== was[k])) brain.forget();
    pushStatus();
  }
  async function install(n) {
    if (!['ears', 'voice'].includes(n) || packs.busy(n)) return;
    tell('progress', { n, done: 0, total: packs.size(n) });
    try { stopEars(); await packs.install(n, (done, total) => tell('progress', { n, done, total })); } catch (e) { tell('packError', { n, message: e.name === 'AbortError' ? '' : String(e.message || e) }); log('pet pack ' + n + ': ' + e.message); }
    if (cfg.enabled) startEars(); pushStatus();
  }

  if (!desktop) {
    const S = session.fromPartition('pet'), own = (wc) => !!win && !win.isDestroyed() && wc === win.webContents || !!setWin && !setWin.isDestroyed() && wc === setWin.webContents;
    S.setPermissionRequestHandler((wc, perm, ok, d) => ok(perm === 'media' && own(wc) && !(d.mediaTypes || []).includes('video'))); S.setPermissionCheckHandler((wc, perm) => perm === 'media' && !!wc && own(wc));
  }
  const on = {
    solid: (v) => { solid = v === true; through(); }, focus: (v) => { if (!win) return; if (v) win.focus(); else win.blur(); },
    audio: (a) => { if (ears && canHear() && a instanceof Float32Array && a.length <= 16000) ears.postMessage({ kind: 'audio', data: a }); },
    raw: (a) => { if (ears && canHear() && a instanceof Float32Array && a.length <= 16000) ears.postMessage({ kind: 'raw', data: a }); },
    enrol: (v) => enrol(v === true), forgetVoice: () => { me = null; loud = 0; fs.rmSync(ME, { force: true }); earsSet(); pushStatus(); },
    typed: (t) => heard(String(t || '').trim().slice(0, 2000), true), answer: (v) => answer(v === true), wake, sleep, busy: () => { if (mode === 'listening') set('listening'); },
    typing: () => { if (mode === 'asleep') wake(); },
    spoken: (id) => { if (String(id).split(':')[0] !== String(turn)) return; open = Math.max(0, open - 1); finish(); }, hush, hear: (v) => hearMe(v === true), record: (v) => record(v === true),
    area: (a) => { const x = areas().find((b) => a && b.x === a.x && b.y === a.y); if (x) place(x); }, at: (p) => { if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) { cfg.at = { x: Math.round(p.x), y: Math.round(p.y) }; saveCfg(cfg); } },
    settings, change: (c) => change(c && typeof c === 'object' ? c : {}), install, cancel: (n) => packs.cancel(n), remove: (n) => { if (!['ears', 'voice'].includes(n) || packs.busy(n)) return; stopEars(); setTimeout(() => { try { packs.remove(n); } catch (e) { log('pet pack: ' + e.message); } if (cfg.enabled) startEars(); pushStatus(); }, 400); },
    testBrain, status: () => { pushStatus(); findBrains(); }, addFact: (t) => { const r = memory.add(t, 'preference'); if (r && r.refused) tell('memoryNote', 'That looks like a password or key, so it was not saved.'); brain.forget(); tell('status', status()); }, removeFact: (i) => { memory.remove(String(i)); brain.forget(); tell('status', status()); }, clearFacts: () => { memory.clear(); brain.forget(); tell('status', status()); },
    test: (t) => { if (!packs.has('voice')) return; startEars(); ears.postMessage({ kind: 'speak', data: { id: 'test:1', text: String(t.text).slice(0, 200), sid: Number(t.sid) || 0, speed: cfg.rate } }); }, act: (m) => { if (!cfg.enabled) change({ enabled: true }); setTimeout(() => { if (mode === 'asleep' && m !== 'sleep') wake(); if (m === 'sleep') sleep(); else send('act', String(m)); }, win ? 0 : 1200); },
  };
  if (!desktop) {
    ipcMain.on('pet', (e, k, d) => { if (mine(e) && Object.hasOwn(on, k)) { try { on[k](d); } catch (x) { log('pet ' + k + ': ' + x.message); } } });
    const moved = () => { if (!win) return; const a = areas(); send('areas', a); const b = win.getBounds(); place(a.find((x) => x.x === b.x && x.y === b.y) || { ...screen.getPrimaryDisplay().workArea }); };
    for (const ev of ['display-added', 'display-removed', 'display-metrics-changed']) screen.on(ev, moved);
  } else {
    // Events specific to a WebView window are handled by Tauri, outside the Node sidecar.
    desktop.dispatch = (key, data) => {
      if (key === 'ready') {
        if (!win) throw new Error('The pet is disabled.');
        startEars(); earMode();
        if (mode === 'listening') { set(mode); warm(); }
        return { cfg, ears: canHear(), at: cfg.at || null, mode };
      }
      if (key === 'settingsClosed') { setWin = null; clearTimeout(finding); return; }
      if (!Object.hasOwn(on, key) || ['solid', 'focus', 'area'].includes(key)) throw new Error('Unsupported pet action.');
      return on[key](data);
    };
  }
  if (cfgOf() && cfgOf().at) cfg.at = cfgOf().at;
  if (cfg.enabled) start(true); // with the app it starts asleep: small, and not listening to the room
  return { settings, change, cfg: () => cfg, stop, mainHidden: () => { if (cfg.stay === 'window' && win) stop(); }, mainShown: () => { if (cfg.stay === 'window' && cfg.enabled) start(rested); }, _test: { heard, confirm, answer, brain, memory, packs, window: () => win, settingsWindow: () => setWin, mode: () => mode, tools } };
}
module.exports = { createPet };
