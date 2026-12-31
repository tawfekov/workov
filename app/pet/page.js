// The floating pet's page: draws it, moves it, plays its voice, listens to the microphone and shows what it says. Decisions are made in index.js.
'use strict';
const $ = (s) => document.querySelector(s), mk = (t, a = {}, ...kids) => { const n = document.createElement(t); for (const k in a) k === 'on' ? Object.entries(a.on).forEach(([e, f]) => n.addEventListener(e, f)) : a[k] === true ? n.setAttribute(k, '') : a[k] != null && a[k] !== false && n.setAttribute(k, a[k]); n.append(...kids.filter((x) => x != null)); return n; };

// 0.4: about 115 pixels tall at 100%
const BASE = 0.4, pet = $('#pet'), bubble = $('#bubble'), menu = $('#menu'), api = window.petApi;
let cfg = PetConfig.clean({}), mode = 'listening', origin = { x: 0, y: 0, width: innerWidth, height: innerHeight }, areas = [origin], ears = false, worn = '', phys = null, wanderAt = 8, held = false, lastAt = '';
const rig = PetRig.mount($('#petSvg')), still = matchMedia('(prefers-reduced-motion:reduce)'), calm = () => cfg.calm || still.matches;
const dims = () => ({ half: 58 * BASE * cfg.size, tall: 235 * BASE * cfg.size });
// the body lives in screen coordinates; this window covers one screen, so everything drawn is shifted by its corner
const at = () => ({ x: phys.body.x - origin.x, y: phys.body.y - origin.y });

// ---------- the bubble ----------
let hideT = 0;
function show(node, m) { clearTimeout(hideT); bubble.replaceChildren(node); if (m) bubble.dataset.mood = m; else delete bubble.dataset.mood; const was = bubble.hidden; bubble.hidden = false; place(); if (was && !calm()) bubble.animate([{ opacity: 0, translate: '0 8px' }, { opacity: 1, translate: '0 0' }], { duration: 200, easing: 'cubic-bezier(.16,1,.3,1)' }); }
function hide() { clearTimeout(hideT); if (bubble.querySelector('input')) api.send('focus', false); bubble.hidden = true; bubble.replaceChildren(); }
const hideSoon = (ms) => { clearTimeout(hideT); hideT = setTimeout(() => { if (!bubble.querySelector('input,.ask,.rec')) hide(); }, ms); };
const dots = () => mk('span', { class: 'dots', role: 'img', 'aria-label': 'Thinking' }, mk('i'), mk('i'), mk('i'));

// ---------- what it says: sentences play one after another; their loudness moves the mouth and brings in the words ----------
let audio = null, queue = [], now = null, reply = null, paused = false;
const ctx = () => { audio ||= new AudioContext(); if (!paused && audio.state === 'suspended') audio.resume(); return audio; };
let restA = 0; const quietSoon = () => { clearTimeout(restA); restA = setTimeout(() => { if (audio && !now && !queue.length && !crack) audio.suspend(); }, 5000); }; // an open sound output costs processor time even in silence
function say(d) { queue.push({ ...d, clip: null }); if (!d.voice) queue.at(-1).clip = 'none'; next(); }
function next() {
  if (paused || now || !queue.length || !queue[0].clip) return; const s = now = queue.shift(); rig.mood(s.mood);
  if (!reply || !reply.isConnected) { reply = mk('p', { class: 'say', dir: 'auto' }); show(mk('div', {}, reply), s.mood); }
  s.said = mk('span'); s.rest = mk('span', { class: 'soon' }, (reply.textContent ? ' ' : '') + s.text); s.full = s.rest.textContent; reply.append(s.said, s.rest); place(); s.t = 0;
  if (s.clip === 'none') { s.len = Math.max(1.2, s.text.length / 15); return; }
  const c = ctx(), b = c.createBuffer(1, s.clip.samples.length, s.clip.rate), src = s.src = c.createBufferSource(), g = c.createGain(); b.copyToChannel(s.clip.samples, 0); g.gain.value = cfg.volume; src.buffer = b; src.connect(g).connect(c.destination); if (c.state === 'suspended') c.resume(); src.start(); s.len = b.duration;
}
function speak(dt) {
  if (paused) { rig.mouth(0); return; }
  const s = now; s.t += dt; const f = Math.min(1, s.t / Math.max(0.1, s.len - 0.1)), n = f >= 1 ? s.full.length : s.full.lastIndexOf(' ', Math.ceil(f * s.full.length));
  if (n > s.said.textContent.length) { s.said.textContent = s.full.slice(0, n); s.rest.textContent = s.full.slice(n); }
  if (s.clip === 'none') rig.mouth(0.25 + 0.5 * Math.abs(Math.sin(s.t * 15))); else { const i = Math.floor(s.t * s.clip.rate), w = 1024; let e = 0; for (let k = i; k < i + w && k < s.clip.samples.length; k++) e += s.clip.samples[k] ** 2; e = Math.sqrt(e / w) * 6; rig.mouth(e < 0.1 ? 0 : Math.min(1, 0.12 + e * 0.88)); }
  if (s.t >= s.len) { now = null; rig.mouth(0); api.send('spoken', s.id); next(); }
}
// the owner started to talk: hold the sentence where it is, and go on from there if it was only a noise
function pause(v) { if (paused === v) return; paused = v; if (audio) { if (v) audio.suspend(); else audio.resume(); } if (!v) next(); }
function hush() { pause(false); if (now && now.src) { try { now.src.stop(); } catch { /* ended */ } } now = null; queue = []; reply = null; rig.mouth(0); buttons(); }

// ---------- moves ----------
// One after another, so "jump and then flip" does both. Talking does not stop a move.
let moves = [], lastOrder = 0;
function act(name) { const n = performance.now(); if (n - lastOrder > 1500) { moves = []; if (rig.moving !== 'whip') rig.stop(); phys.stop(); } lastOrder = n; if (name === 'whip') { if (!crack && !grab) { moves = []; phys.stop(); whip(); } return; } if (moves.length < 6) moves.push(name); }
function nextMove() {
  if (!moves.length || rig.moving || crack || grab || phys.body.goal != null || (cfg.gravity && !phys.body.grounded && performance.now() - lastOrder < 2500)) return; const name = moves.shift(), a = phys.area(); restT = 0;
  if (['left', 'right', 'center'].includes(name)) phys.goTo(name); else if (/-bit$/.test(name)) phys.goTo(phys.body.x + (name === 'left-bit' ? -170 : 170) * cfg.size); else if (name === 'walk') phys.goTo(phys.body.x > a.x + a.width / 2 ? a.x + a.width * 0.25 : a.x + a.width * 0.75);
  else if (name === 'jump') rig.play('jump', () => phys.jump(calm() ? 420 : 950)); else if (name === 'flip') { rig.play('jump', () => { phys.jump(calm() ? 420 : 1050); rig.play('spin'); }); } else rig.play(name);
}
let crack = null;
function whip() { quietSoon(); hide(); rig.stop(); rig.play('whip'); crack = { t: 0, hit: false, side: at().x > innerWidth - 420 * BASE * cfg.size ? -1 : 1 }; if (!cfg.sounds) return; try { const c = ctx(), d = PetWhip.sound(c.sampleRate), b = c.createBuffer(1, d.length, c.sampleRate), s = c.createBufferSource(), g = c.createGain(); b.copyToChannel(d, 0); g.gain.value = cfg.volume; s.buffer = b; s.connect(g).connect(c.destination); s.start(); } catch { /* no sound device */ } }
const SVG = (d, a) => { const e = document.createElementNS('http://www.w3.org/2000/svg', 'path'); e.setAttribute('d', d); for (const k in a) e.setAttribute(k, a[k]); return e; };
// a tapered strip around a line: thick at the hand, a thread at the tip
function strip(pts, wide, thin) {
  const L = [], R = [], n = pts.length - 1; pts.forEach((p, i) => { const a = pts[Math.max(0, i - 1)], z = pts[Math.min(n, i + 1)], l = Math.hypot(z[0] - a[0], z[1] - a[1]) || 1, w = (wide + (thin - wide) * Math.pow(i / n, 0.7)) / 2, nx = -(z[1] - a[1]) / l * w, ny = (z[0] - a[0]) / l * w; L.push([p[0] + nx, p[1] + ny]); R.unshift([p[0] - nx, p[1] - ny]); });
  return 'M' + [...L, ...R].map((q) => q[0].toFixed(1) + ',' + q[1].toFixed(1)).join('L') + 'Z';
}
function drawWhip(dt) {
  const w = $('#whip'); if (!crack) return; crack.t += dt; const t = crack.t, k = BASE * cfg.size, body = phys.body, b = at(), s = crack.side; if (!crack.at) crack.at = { x: b.x + s * 20 * k, y: b.y - 60 * k };
  if (t > PetWhip.END) { crack = null; w.replaceChildren(); return; }
  const lash = (q) => { const r = PetWhip.shape(q, { x: 0, y: 0 }, 330 * k); return { pts: r.pts.map(([x, y]) => [crack.at.x + s * x, crack.at.y + y]) }; }, now = lash(t), pts = now.pts, out = [];
  const fast = t > PetWhip.RAISE + 0.08 && t < PetWhip.CRACK + 0.03; if (fast) for (const [d, o] of [[0.03, 0.1], [0.015, 0.2]]) out.push(SVG(strip(lash(t - d).pts, 8 * k, 2 * k), { fill: '#7b4a2c', stroke: 'none', opacity: o }));
  const line = (a) => 'M' + a.map((q) => q[0].toFixed(1) + ',' + q[1].toFixed(1)).join('L');
  out.push(SVG(strip(pts, 12.5 * k, 3.4 * k), { fill: '#3b2318', stroke: 'none' }), SVG(strip(pts, 8.5 * k, 1.4 * k), { fill: '#83502f', stroke: 'none' }), SVG(line(pts.slice(0, 32)), { stroke: '#c18d5f', 'stroke-width': 2.2 * k, 'stroke-dasharray': `${3.4 * k} ${4.6 * k}`, opacity: 0.85 }));
  const e = pts.at(-1), f = pts.at(-4), a = Math.atan2(e[1] - f[1], e[0] - f[0]); out.push(SVG([-0.45, 0, 0.45].map((d) => `M${e[0]},${e[1]} l${Math.cos(a + d) * 11 * k},${Math.sin(a + d) * 11 * k}`).join(''), { stroke: '#e8d3b4', 'stroke-width': 1.5 * k }));
  const h = pts[0], g = pts[3], u = Math.atan2(h[1] - g[1], h[0] - g[0]), along = (d) => `${h[0] + Math.cos(u) * d * k},${h[1] + Math.sin(u) * d * k}`; out.push(SVG(`M${along(-4)} L${along(52)}`, { stroke: '#3b2318', 'stroke-width': 17 * k }), SVG(`M${along(-4)} L${along(52)}`, { stroke: '#5a3522', 'stroke-width': 12 * k }), SVG(`M${along(2)} L${along(46)}`, { stroke: '#a9764a', 'stroke-width': 12 * k, 'stroke-linecap': 'butt', 'stroke-dasharray': `${2.4 * k} ${6 * k}` }), SVG(`M${along(54)} L${along(55)}`, { stroke: '#3b2318', 'stroke-width': 21 * k }));
  const c = (t - PetWhip.CRACK) / 0.42; if (c > 0 && c < 1) { // the snap in the air, then dust and a few hairs
    const { x, y } = crack.at, q = 1 - Math.pow(1 - c, 3), ring = (8 + q * 46) * k; if (c < 0.45) out.push(SVG(`M${x - ring},${y} a${ring},${ring * 0.8} 0 1 0 ${ring * 2},0 a${ring},${ring * 0.8} 0 1 0 ${-ring * 2},0`, { stroke: '#fff6e2', 'stroke-width': (1 - c / 0.45) * 6 * k, opacity: 0.9 }));
    for (let i = 0; i < 7; i++) { const z = i * 0.9 + 0.3, d = (10 + q * (34 + i * 5)) * k, r = (4 + q * 9 - (i % 3)) * k, px = x + Math.cos(z) * d, py = y + Math.sin(z) * d * 0.75 - q * 8 * k; out.push(SVG(`M${px - r},${py} a${r},${r} 0 1 0 ${r * 2},0 a${r},${r} 0 1 0 ${-r * 2},0`, { fill: '#f0dfc4', stroke: 'none', opacity: 0.6 * (1 - c) }), SVG(`M${px},${py} q${4 * k},${-6 * k} ${9 * k},${(-2 + c * 14) * k}`, { stroke: '#d9b288', 'stroke-width': 1.7 * k, opacity: 1 - c })); }
  }
  w.style.opacity = t > PetWhip.END - 0.25 ? (PetWhip.END - t) / 0.25 : 1; w.replaceChildren(...out);
  if (t >= PetWhip.CRACK && !crack.hit) {
    crack.hit = true; body.vx = -s * (calm() ? 60 : 420); const el = $('#word'); el.textContent = cfg.word; el.dir = 'auto'; el.style.fontSize = 62 * Math.max(0.75, cfg.size) + 'px';
    const wx = Math.min(innerWidth - el.offsetWidth - 14, Math.max(14, b.x - el.offsetWidth / 2)), wy = Math.max(10, b.y - 335 * k), o = `translate(${wx}px,${wy}px) rotate(-6deg) `;
    el.animate(calm() ? [{ opacity: 1, transform: o }, { opacity: 1, transform: o, offset: 0.8 }, { opacity: 0, transform: o }] : [{ opacity: 0, transform: o + 'scale(.3)' }, { opacity: 1, transform: o + 'scale(1.16)', offset: 0.1 }, { opacity: 1, transform: o + 'scale(1)', offset: 0.2 }, { opacity: 1, transform: o + 'scale(1)', offset: 0.78 }, { opacity: 0, transform: o + 'translateY(-14px) scale(.96)' }], { duration: 1500, easing: 'cubic-bezier(.16,1,.3,1)' });
  }
}


// ---------- the two buttons beside it ----------
// Microphone: listen to me / stop listening. Stop: be quiet, or drop what you are hearing. They show while the mouse is on the pet; stop also
// whenever there is something to stop, and the microphone while it is off.
const tools = $('#tools'), micBtn = $('#micBtn'), stopBtn = $('#stopBtn'); let over = false, overT = 0, hearing = false, rec = false, slow = false;
function buttons() {
  go();
  const on = ears && mode !== 'asleep', stop = rec || hearing || !!now || queue.length > 0 || ['talking', 'thinking'].includes(mode), label = rec ? 'Done, answer me' : on ? 'Stop listening by itself' : 'Listen by itself';
  stopBtn.hidden = !stop; micBtn.setAttribute('aria-pressed', on); micBtn.classList.toggle('muted', cfg.muted && !rec); micBtn.setAttribute('aria-label', label); micBtn.title = label; tools.hidden = !!grab || !(over || stop || cfg.muted);
}
// started by hand: it says so until the owner presses Done
function recording() {
  if (!rec) return; const open = !!mic;
  show(mk('div', { class: 'rec' }, open ? mk('span', { class: 'wave' }, ...Array.from({ length: 9 }, () => mk('i'))) : dots(), mk('span', {}, open ? 'Listening until you press Done' : 'Opening the microphone'), open ? mk('button', { class: 'btn primary', on: { click: () => api.send('record', false) } }, 'Done') : null));
  if (!open) setTimeout(recording, 150);
}
function hover(v) { if (v) { clearTimeout(overT); overT = 0; if (!over) { over = true; buttons(); } } else if (over && !overT) overT = setTimeout(() => { overT = 0; over = false; buttons(); }, 900); }
micBtn.addEventListener('click', () => (rec ? api.send('record', false) : api.send('hear', !(ears && mode !== 'asleep')))); stopBtn.addEventListener('click', () => { hearing = false; api.send('hush'); });

// ---------- hands ----------
let grab = null, trail = [], clickT = 0;
rig.hit.addEventListener('pointerdown', (e) => { if (e.button) return; e.preventDefault(); go(); closeMenu(); rig.hit.setPointerCapture(e.pointerId); grab = { x: e.screenX, y: e.screenY, dx: phys.body.x - e.screenX, dy: phys.body.y - e.screenY, moved: false }; trail = [[e.screenX, e.screenY, performance.now()]]; });
rig.hit.addEventListener('pointermove', (e) => {
  if (!grab) return; if (!grab.moved && Math.hypot(e.screenX - grab.x, e.screenY - grab.y) < 5) return;
  if (!grab.moved) { grab.moved = true; tools.hidden = true; phys.hold(); rig.stop(); pet.classList.add('held'); }
  trail.push([e.screenX, e.screenY, performance.now()]); if (trail.length > 8) trail.shift(); phys.carry(e.screenX + grab.dx, e.screenY + grab.dy);
});
function release(e) {
  if (!grab) return; const g = grab; grab = null; buttons(); pet.classList.remove('held'); api.send('busy');
  if (g.moved) { const n = performance.now(), r = trail.filter((p) => n - p[2] < 110), a = r[0], z = r.at(-1); let vx = 0, vy = 0; if (a && z && z[2] > a[2]) { vx = (z[0] - a[0]) / (z[2] - a[2]) * 1000; vy = (z[1] - a[1]) / (z[2] - a[2]) * 1000; } phys.drop(vx, vy); return; }
  if (!e || e.type !== 'pointerup') return; // the system took the mouse away: that is not a click
  const n = performance.now(); if (n - clickT < 320) { clickT = 0; type(); return; } clickT = n; if (mode === 'asleep') api.send('wake'); else if (mode === 'talking') api.send('hush'); else rig.play('giggle');
}
rig.hit.addEventListener('pointerup', release); rig.hit.addEventListener('pointercancel', release); rig.hit.addEventListener('lostpointercapture', release);
rig.hit.addEventListener('contextmenu', (e) => { e.preventDefault(); openMenu(e.clientX, e.clientY); });
function type() {
  api.send('typing'); api.send('focus', true);
  const input = mk('input', { type: 'text', 'aria-label': 'Message to ' + cfg.name, placeholder: 'Ask or tell me something', dir: 'auto', maxlength: 2000 });
  show(mk('div', {}, mk('form', { id: 'typer', on: { submit(e) { e.preventDefault(); const t = input.value.trim(); if (!t) return; hide(); api.send('typed', t); }, keydown(e) { if (e.key === 'Escape') { hide(); api.send('busy'); } } } }, input, mk('button', { class: 'btn primary' }, 'Send')))); setTimeout(() => input.focus(), 60);
}
function openMenu(x, y) {
  const it = (label, f, note) => mk('button', { role: 'menuitem', on: { click() { closeMenu(); f(); } } }, label, note ? mk('span', {}, note) : null), ch = (c) => () => api.send('change', c);
  menu.replaceChildren(...[mode === 'asleep' ? it('Wake up', () => api.send('wake')) : it('Go to sleep', () => api.send('sleep')), mk('hr'), rec ? it('Done, answer me', () => api.send('record', false)) : it('Start listening', () => api.send('record', true), 'Until you stop it'), rec ? it('Cancel', () => api.send('hush')) : null, it(cfg.muted ? 'Listen by itself' : 'Stop listening by itself', ch(cfg.muted ? { muted: false, listen: true } : { muted: true })), it('Type to ' + cfg.name, type, 'Double-click'), mk('hr'), it('Settings', () => api.send('settings')), it('Hide ' + cfg.name, ch({ enabled: false }))].filter(Boolean));
  menu.hidden = false; menu.style.left = Math.min(x, innerWidth - menu.offsetWidth - 8) + 'px'; menu.style.top = Math.min(y, innerHeight - menu.offsetHeight - 8) + 'px'; api.send('focus', true); menu.querySelector('button').focus();
}
function closeMenu() { if (menu.hidden) return; menu.hidden = true; api.send('focus', false); }
addEventListener('blur', () => { menu.hidden = true; });
menu.addEventListener('keydown', (e) => { const l = [...menu.querySelectorAll('button')], i = l.indexOf(document.activeElement); if (e.key === 'Escape') closeMenu(); if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); l[(i + (e.key === 'ArrowDown' ? 1 : -1) + l.length) % l.length].focus(); } });
document.addEventListener('pointerdown', (e) => { if (!menu.contains(e.target)) closeMenu(); });
// only the pet, its bubble and its menu catch the mouse; everywhere else clicks go to the desktop underneath
let solid = false;
function touch(x, y) { const e = document.elementFromPoint(x, y), v = !!grab || (!!e && (pet.contains(e) || bubble.contains(e) || menu.contains(e) || tools.contains(e))); hover(!!e && (pet.contains(e) || tools.contains(e))); if (v !== solid) { solid = v; api.send('solid', v); } }
document.addEventListener('mousemove', (e) => { if (grab && !e.buttons) release(); touch(e.clientX, e.clientY); if (phys && mode !== 'asleep' && mode !== 'talking') { const b = at(); rig.look((e.clientX - b.x) / 320, (e.clientY - (b.y - 90)) / 260); } });
document.addEventListener('mouseleave', () => { hover(false); if (!grab && solid) { solid = false; api.send('solid', false); } });

// ---------- drawing ----------
let placed = '';
function place() {
  if (!phys) return; const k = BASE * cfg.size, b = at(); const spot = k + ',' + b.x + ',' + b.y + ',' + innerWidth; if (spot === placed && bubble.hidden && tools.hidden) return; placed = spot;
  pet.style.width = 280 * k + 'px'; pet.style.height = 290 * k + 'px'; pet.style.transform = `translate(${b.x - 140 * k}px,${b.y - 279 * k}px)`;
  if (!tools.hidden) { const r = b.x + dims().half + 52 < innerWidth; tools.style.transform = `translate(${r ? b.x + dims().half + 16 : b.x - dims().half - 48}px,${Math.min(innerHeight - 74, b.y - 120 * k - 16)}px)`; }
  if (bubble.hidden) return; const w = bubble.offsetWidth, h = bubble.offsetHeight, x = Math.min(innerWidth - w - 10, Math.max(10, b.x - w / 2)), up = b.y - 246 * k - h - 8, below = up < 8;
  bubble.classList.toggle('below', below); bubble.style.transform = `translate(${x}px,${below ? Math.min(b.y + 14, innerHeight - 10 - h) : up}px)`; bubble.style.setProperty('--tail', Math.min(w - 20, Math.max(20, b.x - x)) + 'px');
}
let last = performance.now(), px = 0, restT = 0, nap = 0, parked = false;
// Asleep and settled, it is a still picture: nothing is drawn until an order comes or the mouse touches it
function go() { nap = 0; if (!parked) return; parked = false; last = performance.now(); requestAnimationFrame(frame); }
function frame(t) {
  const b = phys.body, calmNow = phys.still() && !crack && !now && !rig.moving && !grab, gap = !calmNow ? 0 : mode === 'asleep' ? 200 : over || hearing || mode !== 'listening' ? 30 : 200; // at rest it only breathes: a few pictures a second are enough
  if (mode !== 'asleep' || !calmNow) nap = 0; else if (nap > 3) { parked = true; return; }
  if (gap) setTimeout(() => requestAnimationFrame(frame), gap); else requestAnimationFrame(frame);
  const dt = Math.min(0.25, (t - last) / 1000); last = t; if (dt <= 0) return; nap += dt;
  for (const e of phys.tick(dt)) if (e.type === 'land' || e.type === 'wall') rig.land(e.speed);
  const a = phys.area(); if (a.x !== origin.x || a.y !== origin.y) api.send('area', a);
  nextMove(); rig.sway((b.x - px) / dt); px = b.x; rig.body(b.held ? 'held' : cfg.gravity && !b.grounded ? 'air' : '');
  if (now) speak(dt); if (mode === 'listening' && bubble.hidden && cfg.wander && calmNow && (wanderAt -= dt) < 0) { wanderAt = 6 + Math.random() * 9; phys.goTo(a.x + Math.random() * a.width); }
  if (calmNow && (restT += dt) > 2) { restT = 0; const s = Math.round(b.x) + ',' + Math.round(b.y); if (s !== lastAt) { lastAt = s; api.send('at', { x: b.x, y: b.y }); } }
  const wave = bubble.hidden ? null : bubble.querySelectorAll('.wave i'); if (wave) wave.forEach((n, i) => { n.style.transform = `scaleY(${0.2 + 0.75 * Math.abs(Math.sin(t / 170 + i * 0.9) * Math.sin(t / 410 + i))})`; });
  let d = dt; while (d > 0.05) { rig.tick(0.05, true); d -= 0.05; } rig.tick(d); try { drawWhip(dt); } catch (e) { crack = null; $('#whip').replaceChildren(); console.error(e); } place(); // a drawing mistake must never block the next move
}

// ---------- microphone ----------
let raw = null, mic = null, micFor = '';
function shut() { for (const m of [mic, raw]) if (m) { m.stream.getTracks().forEach((t) => t.stop()); m.ctx.close(); } mic = raw = null; }
async function listen() {
  const asleep = mode === 'asleep', want = ears ? (asleep ? 'asleep:' : 'awake:') + cfg.mic : ''; if (want === micFor) return; micFor = want; if (!want) { shut(); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { ...(cfg.mic ? { deviceId: { ideal: cfg.mic } } : {}), echoCancellation: !asleep, noiseSuppression: true, autoGainControl: true, channelCount: 1 } }); // asleep it says nothing, so there is no echo to remove; without the other two it misses its name from across the room
    if (micFor !== want) { stream.getTracks().forEach((t) => t.stop()); return; }
    const c = new AudioContext({ sampleRate: 16000 }); await c.audioWorklet.addModule('mic.js'); if (micFor !== want) { stream.getTracks().forEach((t) => t.stop()); c.close(); return; }
    const n = new AudioWorkletNode(c, 'pet-mic', { numberOfOutputs: 0, processorOptions: { asleep } }); n.port.onmessage = (e) => api.send('audio', e.data); c.createMediaStreamSource(stream).connect(n); shut(); mic = { stream, ctx: c }; clapFeed(); // the old one stays open until now, so no word is lost when it wakes up
    stream.getAudioTracks()[0].onended = () => { if (!mic || mic.stream !== stream) return; micFor = ''; setTimeout(listen, 2000); };
  } catch (e) { if (micFor !== want) return; shut(); micFor = 'failed'; card('I can’t hear anything', e.name === 'NotAllowedError' ? 'Windows blocks the microphone. Allow it for desktop apps in Settings, Privacy, Microphone. You can double-click me to type.' : 'No microphone was found. Plug one in, or double-click me to type.'); }
}
// The speech feed has noise reduction, which wipes out a clap completely. Claps get a second feed without any processing.
async function clapFeed() {
  const m = mic, want = !!m && cfg.clap && mode !== 'asleep'; if (!want && raw) { raw.stream.getTracks().forEach((t) => t.stop()); raw.ctx.close(); raw = null; } if (!want || raw) return;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { deviceId: { exact: m.stream.getAudioTracks()[0].getSettings().deviceId }, echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 } });
    if (mic !== m || raw || mode === 'asleep') { stream.getTracks().forEach((t) => t.stop()); return; }
    const c = new AudioContext({ sampleRate: 16000 }); raw = { stream, ctx: c }; await c.audioWorklet.addModule('mic.js'); const n = new AudioWorkletNode(c, 'pet-mic', { numberOfOutputs: 0 }); n.port.onmessage = (e) => { if (cfg.clap && (mode === 'listening' || mode === 'thinking')) api.send('raw', e.data); }; c.createMediaStreamSource(stream).connect(n);
  } catch { /* claps are for fun: speech still works */ }
}
navigator.mediaDevices.addEventListener('devicechange', () => { if (ears && !mic) { micFor = ''; listen(); } });
function card(title, text, acts) { show(mk('div', { class: 'ask', role: 'group', 'aria-label': title }, mk('b', { dir: 'auto' }, title), mk('span', { class: 'what', dir: 'auto' }, text), acts || null)); if (!acts) setTimeout(() => { if (bubble.textContent.startsWith(title)) hide(); }, 9000); }

// ---------- orders from index.js ----------
const on = {
  cursor(p) { if (!solid) touch(p.x, p.y); },
  start(d) { areas = d.areas; origin = d.origin; document.documentElement.dataset.mode = d.dark ? 'dark' : 'light'; cfg = d.cfg; phys = PetPhysics.create({ areas, x: d.at ? d.at.x : origin.x + origin.width * 0.8, y: d.at ? d.at.y : origin.y + origin.height * 0.4, ...dims(), gravity: cfg.gravity, bounce: cfg.bounce }); px = phys.body.x; on.cfg(d); rig.state('idle'); requestAnimationFrame(frame); },
  cfg(d) { const g = cfg.gravity; cfg = d.cfg; if (worn !== cfg.character + cfg.look) { worn = cfg.character + cfg.look; rig.dress(cfg.character, cfg.look); } ears = d.ears; rig.calm(calm()); if (phys) phys.set({ ...dims(), bounce: cfg.bounce, ...(g !== cfg.gravity ? { gravity: cfg.gravity } : {}) }); $('#petSvg').setAttribute('aria-label', cfg.name + ', the desktop pet'); buttons(); listen(); clapFeed(); },
  origin(o) { origin = o; }, areas(a) { areas = a; phys.set({ areas: a }); },
  mode(m) { if (mode === 'talking' && m === 'listening') { reply = null; hideSoon(2600); } mode = m; rig.state(m === 'listening' ? 'idle' : m); if (m !== 'talking') { rig.mood('normal'); rig.mouth(0); } if (m === 'asleep') { hide(); hush(); moves = []; rig.stop(); phys.stop(); } if (m !== 'listening') hearing = false; buttons(); listen(); clapFeed(); quietSoon(); },
  pause,
  voice(v) { hearing = v && mode === 'listening'; buttons(); if (mode !== 'listening') return; rig.state(v ? 'listening' : 'idle'); if (v && (bubble.hidden || !bubble.querySelector('input'))) show(mk('div', { class: 'hear' }, mk('span', { class: 'wave' }, ...Array.from({ length: 9 }, () => mk('i'))), mk('span', {}, 'Listening'))); else if (!v) hideSoon(2500); },
  note(t) { if (!t) { if (!bubble.querySelector('input,.ask,.rec')) hide(); } else if (!rec) show(mk('div', { class: 'hear' }, dots(), slow ? mk('span', {}, 'Getting my ears ready') : null)); },
  rec(v) { rec = v; if (v) recording(); else if (bubble.querySelector('.rec')) hide(); buttons(); },
  loading(v) { slow = v; if (!v || rec) return; setTimeout(() => { if (slow && !rec && mode === 'listening' && (bubble.hidden || bubble.querySelector('.hear'))) { show(mk('div', { class: 'hear' }, dots(), mk('span', {}, 'Getting my ears ready. You can already talk.'))); const t = setInterval(() => { if (!slow) { clearInterval(t); if (bubble.querySelector('.hear')) hideSoon(600); } }, 300); } }, 2500); },
  heard(t) { hush(); show(mk('div', {}, mk('p', { class: 'heard', dir: 'auto' }, 'You: ' + t), dots())); },
  say, audio(d) { const s = queue.find((x) => x.id === d.id); if (s) { s.clip = d; next(); } }, mute(id) { const s = queue.find((x) => x.id === id); if (s) { s.clip = 'none'; next(); } },
  end() { if (!now && !queue.length && bubble.querySelector('.dots')) hide(); }, hush() { hush(); hide(); }, act,
  ask(c) { hush(); const go = (v) => () => { hide(); api.send('answer', v); }; show(mk('div', { class: 'ask', role: 'group', 'aria-label': 'Confirm action' }, mk('b', { dir: 'auto' }, c.title), mk('span', { class: 'what', dir: 'auto' }, c.detail), mk('div', { class: 'acts' }, mk('button', { class: 'btn', on: { click: go(false) } }, 'Cancel'), mk('button', { class: 'btn primary', dir: 'auto', on: { click: go(true) } }, c.yes)), mk('p', { class: 'hint' }, ears ? 'Or say “yes” or “cancel”.' : 'I wait one minute.'))); },
  asked() { if (bubble.querySelector('.ask')) hide(); }, error(e) { hush(); card(e[0], e[1]); },
};
api.on((k, d) => { if (Object.hasOwn(on, k) && (phys || k === 'start')) { on[k](d); if (phys && k !== 'cursor') go(); } });
