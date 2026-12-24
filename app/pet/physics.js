// The pet's body on the desktop: one point (its feet) with speed, gravity, a floor, walls, being carried and being thrown.
// Pure maths, in screen pixels and seconds, so it is tested without a window. Areas are the usable part of each screen (no taskbar).
'use strict';
(function (root, make) { if (typeof module === 'object' && module.exports) module.exports = make(); else root.PetPhysics = make(); })(typeof self !== 'undefined' ? self : globalThis, function () {
  const G = 2600, STEP = 1 / 120, MAX = 2600, HOP = 330, WALK = 190;
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  function create({ areas, x, y, half = 60, tall = 190, gravity = true, bounce = 0.35 }) {
    const b = { x, y, vx: 0, vy: 0, held: false, grounded: false, goal: null, half, tall, gravity, bounce, areas, left: 0 };
    const events = [];
    // the screen the pet is on, or the nearest one when it is over a gap or its monitor was unplugged
    function area() {
      let best = b.areas[0], d = Infinity; const py = b.y - 1;
      for (const a of b.areas) { const dx = Math.max(a.x - b.x, 0, b.x - (a.x + a.width)), dy = Math.max(a.y - py, 0, py - (a.y + a.height)), k = dx * dx + dy * dy; if (k < d) { d = k; best = a; } }
      return best;
    }
    // a wall is only solid when no other screen continues behind it at this height
    const open = (px) => b.areas.some((a) => px >= a.x && px < a.x + a.width && b.y - 1 >= a.y && b.y - 1 <= a.y + a.height);
    function step(dt) {
      if (b.held) return;
      const a = area(), floor = a.y + a.height;
      if (b.gravity) {
        if (b.goal != null && b.grounded) { // walking is a row of small hops, the way a jerboa moves
          const d = b.goal - b.x;
          if (Math.abs(d) < 10) { b.goal = null; b.vx = 0; events.push({ type: 'arrived' }); }
          else { b.vx = Math.sign(d) * Math.min(WALK * 1.4, Math.max(60, Math.abs(d) * 3)); b.vy = -HOP; b.grounded = false; events.push({ type: 'hop' }); }
        }
        if (!b.grounded || b.y < floor - 0.5) { b.grounded = false; b.vy = Math.min(MAX, b.vy + G * dt); }
      } else {
        if (b.goal != null) { const d = b.goal - b.x; if (Math.abs(d) < 6) { b.goal = null; events.push({ type: 'arrived' }); } else b.vx += (clamp(d * 3, -WALK * 1.6, WALK * 1.6) - b.vx) * Math.min(1, dt * 8); }
        const drag = Math.exp(-dt * 3); b.vx *= drag; b.vy *= drag; b.grounded = false;
        if (Math.hypot(b.vx, b.vy) < 3) { b.vx = 0; b.vy = 0; }
      }
      b.x += b.vx * dt; b.y += b.vy * dt;
      const L = a.x + b.half, R = a.x + a.width - b.half;
      if (b.x < L && b.vx <= 0 && !open(a.x - 2)) hitWall(L, -1); else if (b.x > R && b.vx >= 0 && !open(a.x + a.width + 1)) hitWall(R, 1);
      if (b.y - b.tall < a.y && b.vy < 0) { b.y = a.y + b.tall; b.vy = -b.vy * b.bounce; }
      if (b.y >= floor && b.vy >= 0) {
        const v = b.vy; b.y = floor;
        if (v > 60) events.push({ type: 'land', speed: v });
        if (b.gravity && b.goal == null && v * b.bounce > 90) { b.vy = -v * b.bounce; b.vx *= 0.8; } else { b.vy = 0; b.grounded = b.gravity; }
      }
      if (b.grounded && b.goal == null) { b.vx *= Math.exp(-dt * 9); if (Math.abs(b.vx) < 4) b.vx = 0; }
    }
    function hitWall(at, side) { const v = Math.abs(b.vx); b.x = at; b.vx = -b.vx * Math.max(0.2, b.bounce); if (b.goal != null) { b.goal = null; b.vx = 0; events.push({ type: 'arrived' }); } if (v > 260) events.push({ type: 'wall', speed: v, side }); }
    return {
      body: b,
      tick(dt) { b.left = Math.min(0.1, b.left + dt); while (b.left >= STEP) { step(STEP); b.left -= STEP; } return events.splice(0); },
      area,
      still: () => !b.held && b.goal == null && b.vx === 0 && b.vy === 0 && (b.grounded || !b.gravity),
      hold() { b.held = true; b.goal = null; b.grounded = false; b.vx = b.vy = 0; },
      carry(px, py) { b.x = px; b.y = py; },
      drop(vx, vy) { b.held = false; b.vx = clamp(vx || 0, -MAX, MAX); b.vy = clamp(vy || 0, -MAX, MAX); },
      jump(v = 900) { if (b.held || (b.gravity && !b.grounded)) return false; b.grounded = false; b.vy = -v; return true; },
      goTo(where) { if (b.held) return false; const a = area(); const L = a.x + b.half + 6, R = a.x + a.width - b.half - 6; b.goal = where === 'left' ? L : where === 'right' ? R : where === 'center' ? a.x + a.width / 2 : clamp(Number(where), L, R); return true; },
      stop() { b.goal = null; },
      set(o) { Object.assign(b, o); if (o.gravity === true) b.grounded = false; if (o.areas) { const a = area(); b.x = clamp(b.x, a.x + b.half, a.x + a.width - b.half); b.y = clamp(b.y, a.y + b.tall, a.y + a.height); b.grounded = false; } },
    };
  }
  return { create };
});
