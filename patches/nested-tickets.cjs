#!/usr/bin/env node
// nested-tickets: nested view of the board. A ticket that waits for another ticket (its "waits" list) is shown right under that ticket, indented
// with a connector, when both are in the same group (One column, Side by side) or the same column (Columns). A ticket whose blocker is in
// another group, column or project, or is filtered out, stays where it is. A switch in the board settings turns it off. Idempotent.
// usage: node nested-tickets.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('nested-tickets: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8'); const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
if (h.includes('wv-nest')) { console.log('nested-tickets: already applied'); process.exit(0); }
const helpers = `      // wv-nest: a ticket that waits for another ticket of the same group or column is listed under it.
      ZB.nest = safeStorageGet('wv_board_nest') !== '0';
      function zNestList(items, keyOf) {
        const info = new Map();
        if (!ZB.nest || items.length < 2) return { order: items.slice(), info };
        const by = new Map();
        items.forEach((e) => [e.id, e.projectRaw].forEach((k) => { if (k) by.set((e.project || '') + '|' + k, e); }));
        const parent = new Map();
        items.forEach((d) => {
          for (const w of d.waits || []) {
            const p = by.get((d.project || '') + '|' + w);
            if (p && p !== d && (!keyOf || keyOf(p) === keyOf(d))) { parent.set(d, p); break; }
          }
        });
        const depthOf = (d) => { let n = 0, x = d; const seen = new Set([d]); while (parent.has(x)) { x = parent.get(x); if (seen.has(x)) return -1; seen.add(x); n++; } return n; };
        items.forEach((d) => { if (depthOf(d) < 0) parent.delete(d); }); // a loop of waits: nobody is nested
        const kids = new Map();
        items.forEach((d) => { const p = parent.get(d); if (p) { if (!kids.has(p)) kids.set(p, []); kids.get(p).push(d); } });
        const order = [];
        const walk = (d, depth) => { order.push(d); if (depth > 0) info.set(d.id, { depth: Math.min(depth, 3), parent: parent.get(d).id }); (kids.get(d) || []).forEach((k) => walk(k, depth + 1)); };
        items.filter((d) => !parent.has(d)).forEach((d) => walk(d, 0));
        return { order, info };
      }
      // mark the rows or cards of a container whose blocker is the element just above them in the same container
      function zNestApply(box, info) {
        if (!info.size) return;
        const els = {};
        box.querySelectorAll('[data-ticket]').forEach((e) => { els[e.getAttribute('data-ticket')] = e; });
        info.forEach((n, id) => {
          const e = els[id], p = els[n.parent];
          if (!e || !p || e.parentElement !== p.parentElement) return;
          e.classList.add('z-nest');
          e.style.setProperty('--nd', String(n.depth));
          e.setAttribute('data-nest-of', n.parent);
        });
      }
      function zNestBind() {
        const c = document.getElementById('bd-nest');
        if (!c || c.dataset.bound) return;
        c.dataset.bound = '1';
        c.checked = ZB.nest;
        c.addEventListener('change', () => { ZB.nest = c.checked; safeStorageSet('wv_board_nest', c.checked ? '1' : '0'); zPaint(); });
      }
`;
const edits = [
  ["      function zGroup(g, items, inSplit, key) {\n", (m) => helpers + m],
  ["        items.slice(0, cap).forEach((d) => gb.append(zRow(d, inSplit)));\n", () => "        const nl = zNestList(items);\n        nl.order.slice(0, cap).forEach((d) => gb.append(zRow(d, inSplit)));\n        zNestApply(gb, nl.info);\n"],
  ["        if (c.subs) items.sort((a, b) => subIx(subOf(a)) - subIx(subOf(b)));\n", (m) => m + "        const nl = zNestList(items, (d) => subOf(d) + '|' + (ZB.cgroup === 'project' ? d.project || '' : ZB.cgroup === 'group' ? zGrpOf(d) : ''));\n        items.splice(0, items.length, ...nl.order);\n"],
  ["        col.append(h3, cs);\n        return col;\n", () => "        zNestApply(cs, nl.info);\n        col.append(h3, cs);\n        return col;\n"],
  ["      function zPaint() {\n        const root = document.getElementById('bd-root');\n        if (!root) return;\n", (m) => m + "        zNestBind();\n"],
  ['                    <section class="bo-sec" aria-labelledby="bo-h-ly"><h3 id="bo-h-ly">Layout</h3>', (m) => '                    <section class="bo-sec"><label class="bo-chk" style="display:flex;gap:8px;align-items:center;cursor:pointer"><input type="checkbox" id="bd-nest"> <span>Nest a ticket under the ticket it waits for (same group or column)</span></label></section>\n' + m],
  ['<style id="wv-prlink-css">', (m) => '<style id="wv-nest-css">.z-rw.z-nest{margin-left:calc(var(--nd,1)*18px);border-left:2px solid var(--line)}.z-tk2.z-nest{position:relative;margin-left:calc(var(--nd,1)*14px)}.z-tk2.z-nest::before{content:"";position:absolute;left:-11px;top:-7px;height:calc(50% + 7px);width:9px;border-left:2px solid var(--line);border-bottom:2px solid var(--line);border-bottom-left-radius:6px;pointer-events:none}</style>\n' + m],
];
for (const [a] of edits) if (h.split(a).length !== 2) { console.error('nested-tickets: anchor found ' + (h.split(a).length - 1) + ' times: ' + a.trim().slice(0, 70)); process.exit(1); }
for (const [a, f] of edits) h = h.replace(a, () => f(a));
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('nested-tickets: dashboard updated');
