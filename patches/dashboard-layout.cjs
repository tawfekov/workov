#!/usr/bin/env node
// dashboard-layout: REPLACES the old shell, board, ticket drawer header and page layouts of the dashboard with the
// approved Workov mockup structure (workov-mockups). It is not an overlay: the old markup and render functions are
// cut out by exact anchors and the mockup's own markup/functions take their place, wired to the same ids, data
// hooks and endpoints. Idempotent (marker below). Fails loudly when an anchor is missing.
// usage: node dashboard-layout.cjs <path to dashboard/index.html>
const fs = require('fs');
const path = require('path');
const file = process.argv[2] || path.join(process.cwd(), '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('dashboard-layout: no dashboard file at ' + file); process.exit(2); }
const here = __dirname;
const rd = (n) => fs.readFileSync(path.join(here, n), 'utf8');
let h = fs.readFileSync(file, 'utf8');
if (h.includes('id="wv-layout-css"')) { console.log('dashboard-layout: already applied'); process.exit(0); }
const NL = h.includes('\r\n') ? '\r\n' : '\n';
if (NL === '\r\n') h = h.replace(/\r\n/g, '\n');
const die = (m) => { console.error('dashboard-layout: ANCHOR MISSING: ' + m); process.exit(1); };
const once = (s, a) => { const i = s.indexOf(a); if (i < 0) die(a.slice(0, 90)); return i; };
function sub(a, b) { const i = once(h, a); h = h.slice(0, i) + b + h.slice(i + a.length); }
function cut(start, end, rep, keepEnd = true) {
  const i = once(h, start); const j = h.indexOf(end, i + start.length);
  if (j < 0) die('end of region: ' + end.slice(0, 90));
  h = h.slice(0, i) + rep + (keepEnd ? h.slice(j) : h.slice(j + end.length));
}

// ---- 1. one scrollbar style (the old block set scrollbar-color, which wins over ::-webkit-scrollbar in Chromium)
cut("      * {\n        scrollbar-color: var(--line-strong) transparent;\n      }\n      ::-webkit-scrollbar {",
    "      @media (prefers-reduced-motion: no-preference) {\n        html {\n          scroll-behavior: smooth;",
    '      /* scrollbars: see wv-layout-css (one style everywhere) */\n');

// ---- 2. icon sprite + shell (top bar)
sub('    <svg width="0" height="0" style="position: absolute" aria-hidden="true" focusable="false">', rd('dashboard-layout.sprite.html.txt') + '    <svg width="0" height="0" style="position: absolute" aria-hidden="true" focusable="false">');
cut('    <header class="top">', '    </header>\n', rd('dashboard-layout.shell.html.txt'), false);
sub("document.documentElement.classList.toggle('sys-wide', wide);", "document.documentElement.classList.remove('sys-wide'); // dashboard-layout: status lives in the System panel; only auth + live stay in the bar");
cut("          const tier2 = $('#tier2'),\n            strip = $('#t2-status');",
    "        } else {\n          move('swarm-badge', $('[data-slot=\"swarm\"]'));",
    "          const acts = $('#acts-wide'),\n            sysBtn = $('#system-btn');\n          move('swarm-badge', $('[data-slot=\"swarm\"]'));\n          move('resume-swarm-btn', $('[data-slot=\"swarm\"]'));\n          move('watchdog-last-badge', $('[data-slot=\"watchdog\"]'));\n          move('notify-badge', $('[data-slot=\"notify\"]'));\n          move('tunnel-badge', $('[data-slot=\"tunnel\"]'));\n          ['live-badge', 'auth-status'].forEach((id) => move(id, acts, sysBtn));\n          ['copy-url-btn', 'refresh-toggle', 'refresh-now'].forEach((id) => move(id, $('#sys-actions')));\n");
sub("        setText($('#appbar-text'), word + (callCount > 0 ? ' · ' + callCount + ' need you' : ''));",
    "        setText($('#appbar-text'), word + (callCount > 0 ? ' · ' + callCount + ' need you' : ''));\n        const zl = $('#z-lamp-wrap'); if (zl) zl.setAttribute('data-lamp', lamp);\n        if (typeof zAndon === 'function') zAndon();");

// ---- 3. board: markup
{
  const startA = '      <section id="tab-kanban" class="tab-content active" aria-labelledby="h-board">';
  const routerA = '            <details id="wv-router" class="wv-panel"';
  const endA = '\n          </div>\n        </div>\n      </section>\n\n      <!-- Ring (ticket 091) -->';
  const i = once(h, startA); const r = once(h, routerA); const e = h.indexOf(endA, r);
  if (e < 0) die('board section end');
  const tail = h.slice(r, e);
  h = h.slice(0, i) + rd('dashboard-layout.board.html.txt') + tail + '\n          </div>\n        </div></div>\n      </section>\n\n      <!-- Ring (ticket 091) -->' + h.slice(e + endA.length);
}

// ---- 4. board: render code (old stage columns, drag, filter, list view, andon strip are removed)
cut('      function applyStageState() {', '      // ticket 093: the step track, the attempt and the spend', '');
cut('      function syncDraggable() {', '      function dropClasses(over, ready) {', '');
cut('      // Filter and the Done groups act by class and attribute only', '      // ===== extra filters (popup) and the optional list view =====', '');
cut('      function setBoardView(v) {', '      // ===== Needs you =====', `      function wireBoardFilters() {
        const btn = $('#board-filters-btn'), pop = $('#board-filters-pop');
        btn.addEventListener('click', () => setFilterPop(pop.hidden));
        $('#ff-done').addEventListener('click', () => { setFilterPop(false); btn.focus(); });
        $('#ff-clear').addEventListener('click', () => {
          boardUi.f = { status: new Set(), prio: new Set(), need: false, paused: false };
          buildFilterPop();
          applyBoardFilter();
        });
        pop.addEventListener('change', (e) => {
          const t = e.target;
          const g = t.getAttribute('data-fg'), k = t.getAttribute('data-fk');
          if (!g) return;
          if (g === 'show') boardUi.f[k] = t.checked;
          else if (t.checked) boardUi.f[g].add(k);
          else boardUi.f[g].delete(k);
          applyBoardFilter();
        });
        document.addEventListener('mousedown', (e) => {
          if (!pop.hidden && !pop.contains(e.target) && !btn.contains(e.target)) setFilterPop(false);
        });
        document.addEventListener('keydown', (e) => {
          if (e.key === 'Escape' && !pop.hidden) { e.stopPropagation(); setFilterPop(false); btn.focus(); }
        }, true);
        wireZBoard();
      }

`);
cut('      function renderLanes(agentRows) {', '      // ===== drag a draft onto Queue to approve (ticket 093) =====', rd('dashboard-layout.board.js.txt') + '\n');
cut("        $('#andon').addEventListener('click', (e) => {", "        wireGraph();",
    "");
sub("'.ticket-card[data-ticket=\"' + ticketId.replace(/[\"\\\\]/g, '') + '\"] .ticket-open',", "'[data-ticket=\"' + ticketId.replace(/[\"\\\\]/g, '') + '\"].z-tk2, [data-ticket=\"' + ticketId.replace(/[\"\\\\]/g, '') + '\"].z-rw',");
// the board-projects script: expose the project list (name, group, count) to the picker
sub("names = (d.projects || []).map(function (p) { return p.name; });", "names = (d.projects || []).map(function (p) { return p.name; });\n        window.wvProjectList = (d.projects || []).map(function (p) { return { name: p.name, group: p.group || '', count: (p.tickets || []).length }; });");


// ---- 6. ticket drawer: header (state chip, step rail, state banner) and footer replaced, existing tabs/content kept
{
  const co = '          <div id="drawer-callout" class="callout" hidden>';
  const ci = once(h, co); const ce = h.indexOf('\n          </div>\n', ci);
  if (ce < 0) die('drawer callout end');
  const callout = h.slice(ci, ce + '\n          </div>\n'.length);
  h = h.slice(0, ci) + h.slice(ci + callout.length);
  sub('<div class="drawer-panel" role="dialog"', '<div class="drawer-panel z-dr" role="dialog"');
  cut('        <div class="drawer-header">', '        <div class="drawer-tabs" role="tablist"', rd('dashboard-layout.drawer.html.txt').replace('@@CALLOUT@@', callout.trim()));
  cut('        <div class="drawer-footer">', '      </div>\n    </div>\n\n    <!-- Lightbox', rd('dashboard-layout.drawer.foot.html.txt'));
  sub('      async function openTicketDrawer(ticketId, opts) {', rd('dashboard-layout.drawer.js.txt') + '\n      async function openTicketDrawer(ticketId, opts) {');
  sub('        renderActionRow(currentTicket);\n        renderDrawerStageActions(currentTicket);\n      }', '        renderActionRow(currentTicket);\n        renderDrawerStageActions(currentTicket);\n        zDrawerSync();\n      }');
}


// ---- 7. projects page: markup + render (the data hooks, group picker, fleet switch and per-ticket actions are kept)
{
  const a = '      <section id="tab-projects" class="tab-content" aria-labelledby="h-projects">';
  const b = '      <!-- Git: files and worktrees of one project -->';
  cut(a, b, rd('dashboard-layout.projects.html.txt'));
  cut("          function render(d) {\n            box.textContent = '';\n            var act = d.workerActive || [];", '          function run(p, t, op, label) {', rd('dashboard-layout.projects.js.txt'));
}


// ---- 8. the other pages: ring, graph, telemetry, ports, audit (page header pattern, panelboxes, tiles); inner ids kept
{
  const pages = {};
  rd('dashboard-layout.pages.html.txt').split(/^@@@ /m).slice(1).forEach((b) => { const k = b.split('\n', 1)[0].trim(); pages[k] = b.slice(b.indexOf('\n') + 1); });
  cut('      <section id="tab-ring"', '      <!-- Graph -->', pages.ring);
  cut('      <section id="tab-graph"', '      <!-- Telemetry -->', pages.graph);
  cut('      <section id="tab-telemetry"', '      <!-- Ports -->', pages.telemetry);
  cut('<section id="tab-ports"', '      <!-- All projects -->', pages.ports);
  cut('      <section id="tab-audit"', '    </main>', pages.audit);
  // ports: cards in the mockup's shape
  cut("                { class: 'port-card' },", "                h('span', {\n                  class: 'badge ' + (p.online ? 'badge-emerald' : 'badge-accent'),\n                  text: p.online ? 'LISTENING' : 'OFFLINE',", "                { class: 'z-port' + (p.online ? '' : ' off') },\n                h('div', { class: 'z-n', text: String(p.port || '') }),\n                h('div', { class: 'z-pn' }, h('span', { class: 'z-lamp-dot ' + (p.online ? 'run' : '') , 'aria-hidden': 'true' }), h('span', { text: p.label })),\n");
  sub("                h('span', {\n                  class: 'badge ' + (p.online ? 'badge-emerald' : 'badge-accent'),\n                  text: p.online ? 'LISTENING' : 'OFFLINE',\n                }),", "                h('span', { class: 'z-chip ' + (p.online ? 'z-run' : ''), text: p.online ? 'listening' : 'offline' }),");
  sub("              { class: 'port-card worker-port-card', 'data-ticket': String(p.ticket) },", "              { class: 'z-port worker-port-card', 'data-ticket': String(p.ticket) },");
  sub("                class: 'badge ' + (p.online ? 'badge-emerald' : 'badge-accent'),\n                text: p.online ? 'DEV SERVER UP' : 'NO DEV SERVER',", "                class: 'z-chip ' + (p.online ? 'z-run' : ''),\n                text: p.online ? 'dev server up' : 'no dev server',");
  // audit: table cells
  sub("{ 'data-label': 'Time', class: 'audit-mono', text: e.ts || '' }", "{ 'data-label': 'Time', class: 'z-mono', text: e.ts || '' }");
  sub("class: isOk ? 'audit-outcome-ok' : 'audit-outcome-err',\n                  text: outcome,", "class: isOk ? 'z-ok' : 'z-bad',\n                  text: outcome,");
  sub("{\n                  'data-label': 'IP hash',\n                  class: 'audit-mono',", "{\n                  'data-label': 'IP hash',\n                  class: 'z-mono z-muted',");
  // providers: the page header pattern around the existing tabs/cards
  cut('        <div class="pvp-wrap">\n          <div class="pvp-head">', '          <div class="pvp-tabs"', '        <div class="pvp-wrap z-pg">\n          <div class="pvp-head z-pg-h">\n            <h1 id="h-providers">Providers</h1><p class="pvp-sub" id="pvp-sub">The AI runtimes Workov can use, and which one each role runs on.</p><span class="z-sp"></span><button type="button" class="z-btn" id="pvp-refresh"><svg class="z-i" aria-hidden="true"><use href="#zi-sync"/></svg> Refresh list</button>\n          </div>\n');
  sub('      <h1 id="h-providers" class="sr-only">Providers</h1>\n', '');
}

// ---- 5. CSS (last, so the ported design system is the final word)
const css = rd('dashboard-layout.reset.css') + rd('dashboard-layout.css') + '\n' + rd('dashboard-layout.extra.css');
sub('</body>', '<style id="wv-layout-css">\n' + css + '\n</style>\n</body>');

if (NL === '\r\n') h = h.replace(/\n/g, '\r\n');
fs.writeFileSync(file, h);
console.log('dashboard-layout: applied');
