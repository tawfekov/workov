// The pet itself: an original desert jerboa drawn in SVG and posed by springs, so any move can be interrupted by any other.
// The ears are its status light: folded down = asleep, up = listening, one up = thinking, flat back = whipped.
'use strict';
const PetRig = (() => {
  const NS = 'http://www.w3.org/2000/svg';
  const C = { ink: '#6a483c', fur: '#ecd0a8', shade: '#dcb48a', cream: '#fff7ea', pink: '#f0b5a6', dark: '#93695a', eye: '#4b3036', tear: '#a9d3e8' };
  let uid = 0;
  const el = (t, a, p) => { const n = document.createElementNS(NS, t); for (const k in a) n.setAttribute(k, a[k]); if (p) p.append(n); return n; };
  const lerp = (a, b, t) => a + (b - a) * t, cl = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v)), S = Math.sin;
  const ease = (t) => 1 - Math.pow(1 - cl(t), 4);
  // resting pose. y up; angles in degrees, ears and arms measured outward from straight up / straight down
  const REST = { y: 0, x: 0, sx: 1, sy: 1, rot: 0, tilt: 0, hx: 0, hy: 0, earL: 17, earR: 17, bend: 0, armL: 14, armR: 14, footL: 0, footR: 0, toe: 0, eye: 1, happy: 0, lx: 0, ly: 0, brow: 0, smile: 0.55, open: 0, blush: 0.2, tail: 0, tears: 0, sweat: 0, lap: 0, zzz: 0 };
  const SPRING = { earL: [110, 11], earR: [110, 11], bend: [80, 8], tail: [38, 6], sx: [300, 21], sy: [300, 21], rot: [130, 16], tilt: [90, 16], hy: [120, 18], hx: [120, 18], eye: [900, 52], open: [900, 50], lx: [200, 24], ly: [200, 24], lap: [300, 26], armL: [420, 26], armR: [420, 26], y: [500, 30] };
  const POSE = {
    idle: (t) => ({ sy: 1 + 0.011 * S(t * 1.5), sx: 1 - 0.006 * S(t * 1.5), hy: 0.8 * S(t * 1.5 - 0.6), tilt: 2.2 * S(t * 0.45), tail: 9 * S(t * 0.7), eye: 0.93, earL: 15 + 2 * S(t * 0.7) + (S(t * 0.55) > 0.99 ? 16 : 0), earR: 15 + 2 * S(t * 0.7 + 1) }),
    listening: (t) => ({ earL: 4, earR: 4, tilt: 6, eye: 1.06, hy: -2, tail: 8 * S(t * 1.1), smile: 0.45, sy: 1.015 + 0.008 * S(t * 1.6) }),
    thinking: (t) => ({ earL: 44, earR: 5 + 3 * S(t * 1.2), tilt: -6, lx: 0.7 * S(t * 0.6), ly: -0.8, armR: -122, smile: 0.1, brow: 0.3, tail: 14 * S(t * 1.5) }),
    talking: (t) => ({ earL: 14 + 3 * S(t * 3), earR: 14 + 3 * S(t * 3 + 1), tilt: 3 * S(t * 1.4), hy: -1 * Math.abs(S(t * 3)), armR: 34 + 14 * S(t * 1.7), smile: 0.7, tail: 10 * S(t * 1.3) }),
    asking: (t) => ({ earL: 8, earR: 30, tilt: 7, armL: 48, armR: 48, brow: 0.3, smile: 0.3, eye: 1.04, tail: 6 * S(t * 1.2) }),
    asleep: (t) => ({ earL: 114, earR: 110, hy: 15 + 1.8 * S(t * 1.1), tilt: 5, eye: 0, sy: 0.91 + 0.016 * S(t * 1.1), sx: 1.06 - 0.009 * S(t * 1.1), armL: 4, armR: 4, smile: 0.4, tail: -46, zzz: 0.8, blush: 0.35 }),
    held: (t) => ({ earL: 30, earR: 30, armL: 118 + 10 * S(t * 15), armR: 118 - 10 * S(t * 15), footL: -9 + 5 * S(t * 13), footR: -9 - 5 * S(t * 13), toe: 34, eye: 1.18, smile: 0, open: 0.35, sy: 1.07, sx: 0.95 }),
    air: () => ({ earL: 34, earR: 34, armL: 96, armR: 96, footL: -5, footR: -5, toe: 28, eye: 1.12, open: 0.3, sy: 1.06, sx: 0.96 }),
  };
  // how it stands while saying something with feeling; `a` shrinks the movement when calm motion is on
  const MOOD = {
    normal: () => ({}),
    happy: (t, a) => ({ y: 4 * Math.abs(S(t * 5)) * a, happy: S(t * 1.6) > -0.2 ? 1 : 0, smile: 1, blush: 1, earL: 10 + 9 * S(t * 5) * a, earR: 10 + 9 * S(t * 5 + 1) * a, tilt: 6 * S(t * 2.5) * a, armL: 40 + 16 * S(t * 5) * a, armR: 40 - 16 * S(t * 5) * a, tail: 26 * S(t * 5) * a }),
    sad: (t, a) => ({ hy: 7 + 1.2 * S(t * 1.6) * a, tilt: 5, earL: 90, earR: 86, eye: 0.62, brow: 0.9, smile: -0.8, lx: 0, ly: 0.7, armL: 6, armR: -118, tears: 0.75, tail: -34, sy: 0.96 }),
    angry: (t, a) => ({ sx: 1.03, hy: 2, tilt: 4 * S(t * 6) * a, earL: 62, earR: 62, eye: 0.84, brow: -1, smile: -0.7, blush: 1, armL: 58, armR: 58 + 24 * S(t * 7) * a, footR: 7 * Math.max(0, S(t * 9)) * a, tail: 30 * S(t * 8) * a }),
    excited: (t, a) => ({ y: 13 * Math.abs(S(t * 6.5)) * a, eye: 1.16, smile: 1, blush: 0.9, earL: 6 + 14 * S(t * 13) * a, earR: 6 + 14 * S(t * 13 + 1) * a, armL: 112 + 12 * S(t * 13) * a, armR: 112 - 12 * S(t * 13) * a, tail: 34 * S(t * 8) * a }),
    sleepy: (t, a) => ({ hy: 8 + 3 * S(t * 0.9) * a, tilt: 7 * S(t * 0.7) * a, earL: 74, earR: 66, eye: 0.38, smile: 0.2, armL: 5, armR: 5, tail: -30, sy: 0.96 }),
  };
  const JAW = { sad: 0.65, angry: 1.1, excited: 1.1, sleepy: 0.6 };
  // moves: seconds, and the pose at time t. `a` is how much to shake: near zero when the owner asked for calm motion
  const MOVES = {
    laugh: [2.6, (t, a) => ({ y: 4 * Math.abs(S(t * 7.5)) * a, rot: 2 * S(t * 3.7) * a, tilt: 5 * S(t * 3.7) * a - 3, happy: 1, open: 0.55 + 0.15 * S(t * 15) * a, smile: 1, armL: 20, armR: -118, earL: 20 + 8 * S(t * 7.5) * a, earR: 20 + 8 * S(t * 7.5 + 1) * a, blush: 1, tail: 22 * S(t * 4.5) * a })],
    cry: [3.8, (t, a) => ({ hy: 8, tilt: 3 * S(t * 1.8) * a, y: 1.2 * Math.abs(S(t * 5)) * a, earL: 88, earR: 88, armL: -128 + 5 * S(t * 5) * a, armR: -128 - 5 * S(t * 5) * a, eye: 0.6, brow: 0.8, smile: -0.8, open: 0.16, tears: 1, tail: -34, sy: 0.97 })],
    spin: [1.15, (t, a) => ({ turn: a < 0.5 ? 0 : 360 * ease((t - 0.14) / 0.85), y: a < 0.5 ? 0 : 66 * S(Math.PI * cl((t - 0.12) / 0.86)), sy: t < 0.14 ? 0.8 : 1, sx: t < 0.14 ? 1.14 : 1, happy: 1, armL: 104, armR: 104, earL: 40, earR: 40, smile: 1, open: 0.4 })],
    jump: [0.17, () => ({ sy: 0.72, sx: 1.18, earL: 46, earR: 46, armL: 46, armR: 46, ly: -1 })],
    giggle: [0.9, (t, a) => ({ rot: 3 * S(t * 14) * a * (1 - t), happy: 1, open: 0.45, smile: 1, blush: 1, earL: 30, earR: 30, sy: 0.96 })],
    wake: [1.1, (t, a) => (t < 0.35 ? { eye: 0.35, hy: 6, earL: 60, earR: 8, sy: 0.95 } : { rot: 4 * S(t * 18) * a * (1.1 - t), earL: 4, earR: 4, eye: 1.15, sy: 1.05, smile: 0.8 })],
    whip: [5.4, (t, a) => (t < 0.62 ? { lx: 0.4, earR: t > 0.36 ? 2 : 17 } : t < 1.25
      ? { y: 40 * S(Math.PI * cl((t - 0.62) / 0.5)) * Math.max(a, 0.3), eye: 1.34, open: 1, smile: 0, earL: 74, earR: 74, armL: 128, armR: 128, toe: 24, tail: 50, sy: 1.1, sx: 0.93 }
      : { lap: 1, hy: 7, ly: 1, armL: 26 + 9 * S(t * 34) * a, armR: 26 - 9 * S(t * 34) * a, eye: 0.82, brow: -0.8, smile: -0.1, earL: 58, earR: 58, sweat: 1, x: 0.8 * S(t * 40) * a, tail: 16 * S(t * 16) * a })],
  };
  function mount(svg) {
    svg.setAttribute('viewBox', '0 0 280 290'); svg.replaceChildren();
    const id = 'pet' + ++uid, defs = el('defs', {}, svg), grad = (n, a, b) => { const g = el('linearGradient', { id: id + n, x1: 0, y1: 0, x2: 0, y2: 1 }, defs); el('stop', { offset: 0, 'stop-color': a }, g); el('stop', { offset: 1, 'stop-color': b }, g); return `url(#${id + n})`; };
    const FUR = grad('f', '#f5dfbd', '#e6c398'), EAR = grad('e', '#e9c89f', '#f3dbb8'), INNER = grad('i', '#f7cdbf', '#eba999'), BELLY = grad('b', '#fffaf1', '#fbead2');
    const glow = el('radialGradient', { id: id + 'c' }, defs); el('stop', { offset: 0, 'stop-color': '#ee9c8c', 'stop-opacity': 0.75 }, glow); el('stop', { offset: 1, 'stop-color': '#ee9c8c', 'stop-opacity': 0 }, glow);
    const SCARF = 'color-mix(in srgb, var(--accent) 68%, #fff3e0)';
    const line = { stroke: C.ink, 'stroke-width': 2.6, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' };
    const shadow = el('ellipse', { cx: 140, cy: 279, rx: 52, ry: 6, fill: '#1a0f08' }, svg);
    const hit = el('g', { class: 'pet-hit' }, svg), root = el('g', {}, hit);
    const tailO = el('path', { fill: 'none', stroke: C.ink, 'stroke-width': 9, 'stroke-linecap': 'round' }, root), tailI = el('path', { fill: 'none', stroke: C.fur, 'stroke-width': 4.4, 'stroke-linecap': 'round' }, root);
    const tuft = el('g', {}, root); el('path', { d: 'M0,7 C-13,2 -17,-20 -4,-46 C-2,-40 2,-38 5,-40 C16,-20 13,2 0,7Z', fill: C.dark, ...line }, tuft); el('path', { d: 'M-9,-20 C-9,-29 -7,-37 -4,-42 C-2,-37 2,-35 5,-37 C9,-30 10,-25 9,-19 C5,-25 2,-19 0,-24 C-3,-18 -5,-24 -9,-20Z', fill: C.cream }, tuft);
    const foot = (s) => { const g = el('g', {}, root); el('path', { d: 'M-15,-9 C-14,-17 2,-18 14,-14 C28,-10 30,-1 20,0 L-10,0 C-16,0 -16,-4 -15,-9Z', transform: `scale(${s},1)`, fill: FUR, ...line }, g); el('path', { d: `M${s * 18},-8 L${s * 21},-3 M${s * 11},-9 L${s * 13},-3`, ...line, 'stroke-width': 1.6, fill: 'none' }, g); return g; };
    const footL = foot(-1), footR = foot(1);
    el('path', { d: 'M0,-104 C20,-104 38,-64 40,-37 C41,-12 24,-5 0,-5 C-24,-5 -41,-12 -40,-37 C-38,-64 -20,-104 0,-104Z', fill: FUR, ...line }, root);
    el('path', { d: 'M0,-80 C15,-80 26,-57 27,-38 C27,-17 15,-9 0,-9 C-15,-9 -27,-17 -27,-38 C-26,-57 -15,-80 0,-80Z', fill: BELLY }, root);
    const lap = el('g', {}, root); el('path', { d: 'M-31,-44 Q-31,-48 -27,-48 L27,-48 Q31,-48 31,-44 L35,-12 L-35,-12Z', fill: '#d5dae0', ...line }, lap); el('circle', { cx: 0, cy: -30, r: 4.5, fill: 'var(--accent)' }, lap);
    const arm = (s) => { const g = el('g', {}, root); el('path', { d: 'M-7,-3 C-8,12 -7,24 0,27 C7,24 8,12 7,-3 C4,-8 -4,-8 -7,-3Z', fill: FUR, ...line }, g); el('path', { d: 'M-2.5,25 L-2.5,20 M2.5,25 L2.5,20', ...line, 'stroke-width': 1.4, fill: 'none' }, g); g.dataset.s = s; return g; };
    const armBL = arm(-1), armBR = arm(1);
    const scarf = el('g', {}, root); const knot = el('path', { d: 'M20,-84 C34,-80 40,-68 37,-59 C30,-61 21,-68 16,-78Z', fill: SCARF, ...line }, scarf); el('path', { d: 'M-30,-91 C-16,-81 16,-81 30,-91 C33,-84 31,-79 26,-76 C10,-68 -10,-68 -26,-76 C-31,-79 -33,-84 -30,-91Z', fill: SCARF, ...line }, scarf);
    const head = el('g', {}, root);
    const ear = () => { const g = el('g', {}, head); return { g, o: el('path', { fill: EAR, ...line }, g), i: el('path', { fill: INNER }, g) }; };
    const eL = ear(), eR = ear();
    el('path', { d: 'M0,-77 C31,-77 51,-59 53,-38 C54,-31 60,-25 57,-19 C55,-15 51,-15 49,-12 C40,-3 22,0 0,0 C-22,0 -40,-3 -49,-12 C-51,-15 -55,-15 -57,-19 C-60,-25 -54,-31 -53,-38 C-51,-59 -31,-77 0,-77Z', fill: FUR, ...line }, head);
    el('path', { d: 'M0,-74 C4,-67 5,-59 0,-52 C-5,-59 -4,-67 0,-74Z', fill: C.shade, opacity: 0.6 }, head);
    // a short ruffled tuft of hair between the ears
    el('path', { d: 'M-19,-73 C-21,-82 -17,-89 -10,-92 C-11,-87 -9,-84 -6,-83 C-5,-92 1,-99 10,-101 C7,-95 8,-90 11,-87 C14,-91 18,-93 23,-93 C19,-88 20,-80 17,-72 C8,-66 4,-61 1,-59 C-1,-64 -9,-68 -19,-73Z', fill: C.dark, ...line }, head);
    el('path', { d: 'M-6,-78 C-3,-83 0,-88 4,-91 M6,-76 C8,-80 11,-83 14,-85', ...line, 'stroke-width': 1.4, fill: 'none', opacity: 0.55 }, head);
    const face = el('g', {}, head);
    el('path', { d: 'M0,-30 C13,-32 26,-25 26,-15 C25,-6 13,-3 0,-3 C-13,-3 -25,-6 -26,-15 C-26,-25 -13,-32 0,-30Z', fill: C.cream, opacity: 0.9 }, face);
    const blushes = [-1, 1].map((s) => el('ellipse', { cx: s * 38, cy: -19, rx: 12, ry: 8, fill: `url(#${id}c)` }, face));
    const eyes = [-1, 1].map((s) => { const g = el('g', {}, face), ball = el('g', {}, g); el('ellipse', { rx: 8.6, ry: 10.8, fill: C.eye }, ball); el('ellipse', { cy: 4.6, rx: 5.8, ry: 4.6, fill: '#a87058', opacity: 0.7 }, ball); el('path', { d: 'M-9,-5 C-6.5,-12 5,-12.5 9,-5.5', transform: `scale(${s},1)`, fill: 'none', stroke: C.eye, 'stroke-width': 2.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }, ball); const shine = el('g', {}, ball); el('circle', { cx: 3, cy: -4.5, r: 2.9, fill: '#fff' }, shine); el('circle', { cx: -3, cy: 4, r: 1.3, fill: '#fff', opacity: 0.8 }, shine); return { g, ball, shine, lid: el('path', { fill: 'none', ...line }, g), s }; });
    const brows = [-1, 1].map((s) => ({ s, p: el('path', { fill: 'none', ...line, stroke: C.dark, 'stroke-width': 4.4 }, face) }));
    el('path', { d: 'M-4.5,-25 Q0,-28 4.5,-25 Q3.5,-20.5 0,-19.5 Q-3.5,-20.5 -4.5,-25Z', fill: '#e59a8c', ...line, 'stroke-width': 1.5 }, face);
    const mouth = el('path', { fill: '#a8584f', ...line, 'stroke-width': 2.1 }, face);
    const whisk = el('path', { fill: 'none', ...line, 'stroke-width': 1.1, opacity: 0.45 }, face);
    const tears = [0, 1, 2, 3].map((i) => el('path', { d: 'M0,-7 C5,0 5,6 0,6 C-5,6 -5,0 0,-7Z', fill: C.tear, stroke: C.ink, 'stroke-width': 1.2, 'data-i': i }, head));
    const sweat = [0, 1].map(() => el('path', { d: 'M0,-7 C5,0 5,6 0,6 C-5,6 -5,0 0,-7Z', fill: C.tear, stroke: C.ink, 'stroke-width': 1.8 }, head));
    const zs = [0, 1, 2].map(() => el('path', { d: 'M-6,-6 L6,-6 L-6,6 L6,6', fill: 'none', stroke: '#fff7ea', 'stroke-width': 3, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', style: 'paint-order:stroke;filter:drop-shadow(0 1px 1px rgb(0 0 0/.7))' }, svg));
    const p = { ...REST }, v = Object.fromEntries(Object.keys(REST).map((k) => [k, 0]));
    let T = Math.random() * 9, state = 'idle', body = '', move = null, blink = 2, talk = 0, look = { x: 0, y: 0 }, sway = 0, calm = false, done = null, mood = 'normal';
    function draw(turn) {
      const lift = Math.max(0, p.y);
      root.setAttribute('transform', `translate(${140 + p.x},${277 - p.y}) translate(0,-85) rotate(${p.rot + turn}) translate(0,85) scale(${p.sx},${p.sy})`);
      shadow.setAttribute('opacity', body ? 0 : 0.28 / (1 + lift / 40)); shadow.setAttribute('rx', 54 / (1 + lift / 90) * p.sx);
      const tx = 74 + p.tail * 0.55, ty = -112 + Math.abs(p.tail) * 0.75, d = `M30,-20 C62,-6 84,-28 ${70 + p.tail * 0.15},-62 S${tx - 12},${ty + 26} ${tx},${ty}`;
      tailO.setAttribute('d', d); tailI.setAttribute('d', d); tuft.setAttribute('transform', `translate(${tx},${ty}) rotate(${24 + p.tail * 1.5})`);
      footL.setAttribute('transform', `translate(-23,${-p.footL}) rotate(${-p.toe})`); footR.setAttribute('transform', `translate(23,${-p.footR}) rotate(${p.toe})`);
      armBL.setAttribute('transform', `translate(-31,-66) rotate(${p.armL})`); armBR.setAttribute('transform', `translate(31,-66) rotate(${-p.armR})`);
      for (const [n, a] of [[armBL, p.armL], [armBR, p.armR]]) { const front = a < -55; if (front !== (n.nextSibling === null || n.nextSibling === armBR && armBR.nextSibling === null)) front ? root.append(n) : root.insertBefore(n, scarf); }
      lap.setAttribute('transform', `translate(0,${26 * (1 - p.lap)})`); lap.setAttribute('opacity', cl(p.lap * 1.6 - 0.3)); knot.setAttribute('transform', `rotate(${p.tail * 0.35 + p.bend * 0.5} 20 -84)`);
      head.setAttribute('transform', `translate(${p.hx},${-84 + p.hy}) rotate(${p.tilt})`);
      for (const [e, s, a] of [[eL, -1, p.earL], [eR, 1, p.earR]]) {
        const b = p.bend + s * Math.max(0, a - 40) * 0.12, L = 91;
        e.g.setAttribute('transform', `translate(${s * 27},-66) rotate(${s * a})`);
        e.o.setAttribute('d', `M-10,8 C${-23 + b * 0.3},-20 ${-21 + b * 0.8},${-L + 6} ${b},${-L} C${21 + b * 0.8},${-L + 6} ${23 + b * 0.3},-20 10,8Z`);
        e.i.setAttribute('d', `M-5,0 C${-14 + b * 0.3},-20 ${-12 + b * 0.8},${-L + 18} ${b * 0.9},${-L + 11} C${12 + b * 0.8},${-L + 18} ${14 + b * 0.3},-20 5,0Z`);
      }
      face.setAttribute('transform', `translate(${p.lx * 4},${p.ly * 3})`);
      for (const e of eyes) {
        const shut = p.eye < 0.18 || p.happy > 0.5; e.g.setAttribute('transform', `translate(${e.s * 26 + p.lx * 2},${-37 + p.ly * 1.5})`);
        e.ball.setAttribute('transform', `scale(${Math.min(1.12, 0.94 + p.eye * 0.06)},${Math.max(0.05, p.eye)})`); e.ball.setAttribute('visibility', shut ? 'hidden' : 'visible'); e.shine.setAttribute('transform', `translate(${p.lx * 2},${p.ly * 2})`);
        e.lid.setAttribute('visibility', shut ? 'visible' : 'hidden'); e.lid.setAttribute('d', p.happy > 0.5 ? 'M-9,4 Q0,-9 9,4' : `M-9,-1 Q0,7 9,-1`);
      }
      for (const b of brows) b.p.setAttribute('d', `M${b.s * 17},${-55.5 - p.brow * 5} Q${b.s * 26},${-59.5 - p.brow} ${b.s * 34},${-54.5 + p.brow * 4}`);
      const o = cl(p.open, 0, 1.1), w = 6.5 + 2.5 * Math.abs(p.smile) - (p.smile === 0 ? 2 : 0), c = p.smile * 4.5;
      mouth.setAttribute('fill', o > 0.08 ? '#a8584f' : 'none'); mouth.setAttribute('d', o > 0.08 ? `M${-w},${-15 - c * 0.2} Q0,${-15 + c * 0.5 - (p.smile < 0 ? 6 : 0)} ${w},${-15 - c * 0.2} Q${w * 0.8},${-12 + o * 10} 0,${-12 + o * 11} Q${-w * 0.8},${-12 + o * 10} ${-w},${-15 - c * 0.2}Z` : `M${-w},${-14 - c * 0.4} Q${-w / 2},${-14 + c} 0,${-16 + c * 0.35} Q${w / 2},${-14 + c} ${w},${-14 - c * 0.4}`);
      const q = p.bend * 0.25; whisk.setAttribute('d', `M-31,-19 L${-62 + q},${-25} M-31,-13 L${-61 + q},-9 M31,-19 L${62 + q},-25 M31,-13 L${61 + q},-9`);
      blushes.forEach((b) => b.setAttribute('opacity', p.blush));
      tears.forEach((n, i) => { const s = i % 2 ? 1 : -1, f = (T * 0.9 + i * 0.27) % 1; n.setAttribute('opacity', p.tears * (f < 0.85 ? 1 : 0)); n.setAttribute('transform', `translate(${s * (30 + f * 22)},${-30 - S(f * Math.PI) * 14 + f * 62}) rotate(${-s * f * 40})`); });
      sweat.forEach((n, i) => { const s = i ? 1 : -1, f = (T * 1.3 + i * 0.5) % 1; n.setAttribute('opacity', p.sweat * (1 - f)); n.setAttribute('transform', `translate(${s * (54 + f * 20)},${-58 - f * 18}) rotate(${s * 45})`); });
      zs.forEach((n, i) => { const f = (T * 0.28 + i / 3) % 1; n.setAttribute('opacity', cl(p.zzz) * S(f * Math.PI)); n.setAttribute('transform', `translate(${196 + f * 34 + S(f * 7) * 5},${152 - f * 74}) scale(${0.6 + f * 0.8})`); });
    }
    const api = {
      hit,
      tick(dt) {
        dt = Math.min(dt, 0.05); T += dt; let turn = 0;
        const want = { ...REST, lx: look.x, ly: look.y, ...(POSE[state] || POSE.idle)(T) };
        if (state === 'talking') { Object.assign(want, (MOOD[mood] || MOOD.normal)(T, calm ? 0.06 : 1)); want.open = talk * (JAW[mood] || 1); }
        if (body && state !== 'asleep') Object.assign(want, POSE[body](T));
        if (body === 'held') Object.assign(want, POSE.held(T), { zzz: 0 });
        if (move) { move.t += dt; const [len, f] = MOVES[move.name]; if (move.t >= len) { move = null; const cb = done; done = null; if (cb) cb(); } else { const m = f(move.t, calm ? 0.06 : 1); turn = m.turn || 0; delete m.turn; Object.assign(want, { zzz: 0 }, m); } }
        blink -= dt; if (blink < 0) { if (blink < -0.11) blink = 1.6 + Math.random() * 4; else want.eye = Math.min(want.eye, 0.1); }
        want.bend = cl(-sway * 0.035, -34, 34); want.rot += cl(sway * (body === 'held' ? 0.03 : 0.006), -32, 32); want.tail += cl(-sway * 0.05, -40, 40);
        if (calm) { want.sx = 1; want.sy = state === 'asleep' ? 0.9 : 1; }
        for (let n = 0; n < 2; n++) for (const k in REST) { const [K, D] = SPRING[k] || [260, 26], h = dt / 2; v[k] += (K * (want[k] - p[k]) - D * v[k]) * h; p[k] += v[k] * h; }
        draw(turn);
      },
      play(name, cb) { if (!MOVES[name]) return false; move = { name, t: 0 }; done = cb || null; return true; },
      state(s) { state = s; }, body(b) { body = b; }, get moving() { return move && move.name; }, stop() { move = null; done = null; },
      look(x, y) { look = { x: cl(x, -1, 1), y: cl(y, -1, 1) }; }, sway(s) { sway = s; }, mouth(o) { talk = o; }, mood(m) { mood = m; }, calm(b) { calm = b; },
      land(speed) { const k = cl(speed / 1600) * (calm ? 0.2 : 1); v.sy -= 7 * k; v.sx += 5.5 * k; v.earL += 900 * k; v.earR += 900 * k; v.tail += 500 * k; },
    };
    draw(0); return api;
  }
  return { mount, moves: Object.keys(MOVES), moods: Object.keys(MOOD) };
})();
