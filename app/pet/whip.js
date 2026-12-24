// The whip: the shape of the lash over time, and its sound. Both are built the way a real whip works: a loop rolls from the
// handle to the thin tip, getting tighter and faster, and the crack is the tip breaking the sound barrier.
'use strict';
(function (root, make) { if (typeof module === 'object' && module.exports) module.exports = make(); else root.PetWhip = make(); })(typeof self !== 'undefined' ? self : globalThis, function () {
  const RAISE = 0.34, CRACK = 0.62, END = 1.5, N = 44;
  const cl = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v)), mix = (a, b, t) => a + (b - a) * t, smooth = (t) => { t = cl(t); return t * t * (3 - 2 * t); };
  // points of the lash at time t, from the hand to the tip. `len` in pixels; the hand sits right of and above the target (mirror it for the other side)
  function shape(t, target, len) {
    const reach = 0.86 * len, aim = Math.PI - 0.5; // the straight line from hand to target
    const rest = { x: target.x - Math.cos(aim) * reach, y: target.y - Math.sin(aim) * reach };
    const up = smooth(t / RAISE), go = smooth((t - RAISE + 0.05) / 0.17), back = smooth((t - CRACK - 0.1) / 0.5);
    const hand = { x: rest.x + mix(30, 62, up) * (1 - go) + back * 46, y: rest.y + mix(46, -58, up) * (1 - go) - back * 12 };
    const roll = Math.pow(cl((t - RAISE) / (CRACK - RAISE)), 1.7), after = Math.max(0, t - CRACK), slack = smooth(after / 0.55);
    const pts = [[hand.x, hand.y]], width = mix(0.34, 0.07, roll), seg = len / N; let x = hand.x, y = hand.y;
    const trail = mix(1.15, -0.5, up); // where the lash hangs before the throw: down, then streaming out behind
    for (let i = 0; i < N; i++) {
      const s = (i + 0.5) / N, passed = smooth((roll * (1 + width * 2) - s) / width + 0.5 - width);
      let a = trail - (1 - up) * s * 0.3 + Math.sin(s * 5 - t * 13) * 0.16 * (0.3 + s);
      a = mix(a, aim - Math.PI * 2, passed); // turning over the top, never through the floor
      a += Math.sin(s * 9 - after * 34) * 0.55 * s * Math.exp(-after * 5) * (after > 0 ? 1 : 0) + Math.sin(s * Math.PI) * 0.12 * passed;
      a = mix(a, aim - Math.PI * 2 - (0.95 * s + 0.1) * 0.9, slack * s); // gravity takes the light end after the crack
      x += Math.cos(a) * seg; y += Math.sin(a) * seg; pts.push([x, y]);
    }
    if (roll > 0.8 && after < 0.12) { const k = smooth((roll - 0.8) / 0.2) * (1 - smooth(after / 0.12)), e = pts[N], dx = target.x - e[0], dy = target.y - e[1]; pts.forEach((p, i) => { const w = Math.pow(i / N, 1.4) * k; p[0] += dx * w; p[1] += dy * w; }); }
    return { pts, hand, back };
  }
  // one mono clip whose crack lands exactly CRACK seconds in, so it is started together with the animation
  function sound(rate, rand = Math.random) {
    const n = Math.floor(rate * (CRACK + 0.75)), dry = new Float32Array(n), out = new Float32Array(n), ci = Math.floor(CRACK * rate); let lo = 0, bp = 0, hp = 0, prev = 0, lp = 0, lp2 = 0;
    for (let i = 0; i < n; i++) {
      const t = i / rate, w = rand() * 2 - 1; let v = 0;
      if (i < ci) { // air: a soft swing back, then a whoosh that climbs as the loop speeds up
        const u = cl((t - RAISE) / (CRACK - RAISE)), f = u > 0 ? mix(380, 3400, u * u) : mix(240, 420, t / RAISE), k = 2 * Math.sin(Math.PI * Math.min(f, rate / 7) / rate);
        lo += k * bp; hp = w - lo - 0.55 * bp; bp += k * hp; v = bp * (u > 0 ? 0.05 + 0.42 * Math.pow(u, 2.6) : 0.1 * Math.sin(Math.PI * cl(t / RAISE)));
      } else {
        const c = (i - ci) / rate, high = w - prev; // shock wave, a bright burst, and the slap underneath
        if (c < 0.0011) v += 1.5 * (1 - 2 * c / 0.0011); if (c > 0.0032 && c < 0.004) v -= 0.6;
        lp += 0.35 * (w - lp); v += high * 0.62 * Math.exp(-c / 0.0045) + w * 0.42 * Math.exp(-c / 0.013) + lp * 0.5 * Math.exp(-c / 0.034) + Math.sin(6.283 * (150 + 90 * Math.exp(-c / 0.012)) * c) * 0.42 * Math.exp(-c / 0.03);
      }
      prev = w; dry[i] = v;
    }
    const taps = [[0.021, 0.2], [0.037, 0.17], [0.058, 0.13], [0.089, 0.1], [0.131, 0.07], [0.19, 0.045]].map(([d, g]) => [Math.floor(d * rate), g]);
    for (let i = 0; i < n; i++) { let e = 0; for (const [d, g] of taps) if (i >= d) e += dry[i - d] * g; lp2 += 0.22 * (e - lp2); const c = (i - ci) / rate; if (c > 0) lp2 += (rand() * 2 - 1) * 0.012 * Math.exp(-c / 0.17); out[i] = Math.tanh((dry[i] + lp2) * 1.15) * 0.92 * (i > n - 800 ? (n - i) / 800 : 1); }
    return out;
  }
  return { shape, sound, RAISE, CRACK, END };
});
