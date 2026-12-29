#!/usr/bin/env node
// dashboard-views: second stage of the Workov dashboard rebuild (runs after dashboard-layout). Board: every project by default, columns
// grouped by project with collapsible groups, Permission state from real permission requests, spend of the day. Ring, Graph,
// Providers (with loading/empty/error states and a roles table), Chat page shell with the quick project picker, Office floor plan,
// and the bigger scale (14px base, 44px rows, 48px top bar). Idempotent (marker below); fails loudly when an anchor is missing.
// usage: node dashboard-views.cjs <path to dashboard/index.html>
const fs = require('fs');
const path = require('path');
const file = process.argv[2] || path.join(process.cwd(), '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('dashboard-views: no dashboard file at ' + file); process.exit(2); }
const here = __dirname;
const rd = (n) => fs.readFileSync(path.join(here, n), 'utf8').replace(/\r\n/g, '\n');
let h = fs.readFileSync(file, 'utf8');
if (!h.includes('id="wv-layout-css"')) { console.error('dashboard-views: dashboard-layout has not been applied to this dashboard yet'); process.exit(1); }
const NL = h.includes('\r\n') ? '\r\n' : '\n';
if (NL === '\r\n') h = h.replace(/\r+\n/g, '\n'); // also heals doubled carriage returns left by an older patch
const reg = (n, t) => '/*<rb2:' + n + '>*/\n' + t.replace(/\n$/, '') + '\n/*</rb2:' + n + '>*/\n';
const die = (m) => { console.error('dashboard-views: ANCHOR MISSING: ' + m); process.exit(1); };
const once = (s, a) => { const i = s.indexOf(a); if (i < 0) die(a.slice(0, 90)); return i; };
function sub(a, b) { const i = once(h, a); h = h.slice(0, i) + b + h.slice(i + a.length); }
function cut(start, end, rep, keepEnd = true) {
  const i = once(h, start); const j = h.indexOf(end, i + start.length);
  if (j < 0) die('end of region: ' + end.slice(0, 90));
  h = h.slice(0, i) + rep + (keepEnd ? h.slice(j) : h.slice(j + end.length));
}

// ---- stage 3 (every run, both paths): no 'Needs you' strip/column on the Board, Planning & draft first, loading state of the project picker.
// Each step is idempotent: it acts only when the old text is still there and dies only when neither old nor new text is found.
function stage3() {
  const soft = (re, rep) => { if (re.test(h)) { h = h.replace(re, () => rep); return true; } return false; };
  const need = (oldS, newS, why) => { if (h.includes(newS)) return; const i = h.indexOf(oldS); if (i < 0) die(why || oldS.slice(0, 90)); h = h.slice(0, i) + newS + h.slice(i + oldS.length); };
  // markup: the strip, its andon cell; the permission list (Allow / Deny) moves to the Ring page's own Needs-you list
  soft(/ *<div><span>Needs you<\/span><b class="z-tab-num" id="bd-a-need">[^<]*<\/b><\/div>\n/, '');
  soft(/ *<section class="z-attention" id="calls"[^>]*>(?:(?!<\/section>)[\s\S])*?id="calls-more"[^>]*>[^<]*<\/button>\s*<\/section>\n/, '');
  if (!h.includes('id="perm-list"')) need('<div id="ring-needs-list"></div>', '<div id="ring-needs-list"></div>\n              <div id="perm-list" aria-live="polite"></div>', 'ring needs list');
  soft(/id="bd-pm-count">0</, 'id="bd-pm-count">\u2026<');
  // css only the strip used
  soft(/\.z-attention:not\(\.expanded\) \.attention-row:nth-child\(n\+5\)\{[^}]*\}\n\.z-attention:not\(\.over-limit\) #calls-more\{[^}]*\}\n\.z-attention #calls-more\{[^}]*\}\n/, '');
  // script: renderAttention keeps feeding the Ring and the nav badge, but no longer writes into the removed strip
  need("        if (changed('attention', sig)) {\n          const list = $('#attention-list');", "        const list = $('#attention-list');\n        if (list && changed('attention', sig)) {", 'renderAttention list');
  soft(/        const calls = \$\('#calls'\);\n[\s\S]*?        setText\(plate, String\(n\)\);\n/, '');
  soft(/        \$\('#calls-more'\)\.addEventListener\('click', \(\) => \{[\s\S]*?\n        \}\);\n/, '');
  soft(/      function renderStations\(callCount\) \{\n        const strip = \$\('#bd-a-need'\);\n[^\n]*\n      \}\n/, '      function renderStations() {}\n');
  soft(/The worker wants to run something\. Decide below\./, 'The worker wants to run something. Allow or deny it in the Needs you list on the Ring page.');
  // renderLanes: a ticket gets its Permission state on the first paint (the lookup used to land in zPermSync only)
  need("          d.zs = zState(d);\n          d.stage = stageOfCard(d);", "          d.permReq = typeof zPermFor === 'function' ? zPermFor(d) : null;\n          d.zs = zState(d);\n          d.stage = stageOfCard(d);", 'renderLanes zs');
  // chat page: the account chip joins the folder bar, and the engine's commands / MCP servers join the conversations sidebar
  need('<span class="z-sp"></span><span class="z-kbd" title="Open the project picker">Ctrl P</span></div>',
    '<span class="z-sp"></span><button type="button" class="z-btn" id="z-acct" aria-haspopup="menu" title="Claude account" hidden><span class="z-dot" id="z-acct-dot"></span><span id="z-acct-name">Claude</span><svg class="z-i" aria-hidden="true"><use href="#zi-chev"/></svg></button><span class="z-kbd" id="z-kbd" title="Open the project picker">Ctrl P</span></div>', 'chat bar');
  need('<div class="z-scroll" id="z-conv-list" role="list"></div></aside>',
    '<div class="z-scroll" id="z-conv-list" role="list"></div>\n    <div class="z-sidx" id="z-side-x" hidden><h4 id="z-cmds-h">Commands &amp; skills</h4><div class="z-cmds" id="z-cmds"></div><h4 id="z-mcp-h">MCP servers</h4><div id="z-mcp"></div></div></aside>', 'chat sidebar');
  // columns and status groups
  const cols = rd('dashboard-views.cols.js.txt');
  const re = /(?:      \/\/ status groups[^\n]*\n(?:      \/\/[^\n]*\n)*)?      const Z_GROUPS = \[[\s\S]*?\n      \];\n      const Z_COLS = \[[\s\S]*?\n      \];\n/;
  if (!re.test(h)) die('Z_GROUPS / Z_COLS');
  h = h.replace(re, () => cols);
  // columns: a status group may pick its tickets with its own test (Ready / Todo are two groups of the same state); the stage jump knows Draft now
  soft(/list\.filter\(\(d\) => g\.of\.includes\(d\.zs\)\)\.sort\(zSort\)/, '"list.filter((d) => (g.pick ? g.pick(d) : g.of.includes(d.zs))).sort(zSort)"'.slice(1, -1));
  soft(/const g = \{ draft: 'plan', plan: 'plan',/, "const g = { draft: 'draft', plan: 'plan',");
  soft(/\(\{ plan: 'plan', ready: 'ready', run: 'run', rev: 'rev', done: 'done' \}\[g\]\)/, "({ plan: 'plan', draft: 'draft', ready: 'ready', run: 'run', rev: 'rev', done: 'done' }[g])");
  // the project list answered: repaint the picker and the board (and a failed list is told apart from an empty one)
  soft(/foreign = next; window\.wvProjectsLoaded = true; fill\(\);\n        if \(sig !== last\) \{ last = sig; redraw\(\); \}/, 'foreign = next; window.wvProjectsLoaded = true; window.wvProjectsErr = false; fill();\n        if (window.zBoardRefresh) window.zBoardRefresh();\n        if (sig !== last) { last = sig; redraw(); }');
  soft(/\.catch\(function \(\) \{ \/\* the board still shows the local tickets \*\/ window\.wvProjectsLoaded = true; redraw\(\); \}\);/, '.catch(function () { /* the board still shows the local tickets */ window.wvProjectsLoaded = true; window.wvProjectsErr = true; if (window.zBoardRefresh) window.zBoardRefresh(); redraw(); });');
  if (!h.includes('window.zBoardRefresh) window.zBoardRefresh();\n        if (sig')) die('projects load hook');

  // ---- the Projects page: calm refresh (diff before painting, keyed card cache, scroll and focus kept, slow and hidden-tab aware polling)
  // and a clean custom select for the group of a project card
  const swapOnce = (done, re, rep, why) => { if (h.includes(done)) return; if (!re.test(h)) die(why); h = h.replace(re, () => rep); };
  swapOnce("window.zSelect({ label: 'Group'", /          function wvGroupPicker\(p\) \{\n[\s\S]*?            return sel;\n          \}\n/, [
    "          function wvGroupPicker(p) {",
    "            var cur = p.group && p.group !== 'Other' ? p.group : '';",
    "            var names = (window.wvProjectGroups || []).slice(); if (cur && names.indexOf(cur) < 0) names.push(cur);",
    "            var opts = [{ value: '', label: 'Other (no group)' }].concat(names.map(function (g) { return { value: g, label: g }; }));",
    "            var sel;",
    "            function save(v) {",
    "              var msg = document.getElementById('projects-msg');",
    "              var hh = { 'Content-Type': 'application/json' }; var tk = token(); if (tk) hh.Authorization = 'Bearer ' + tk;",
    "              sel.zDisable(true);",
    "              fetch('/api/action', { method: 'POST', headers: hh, body: JSON.stringify({ action: 'wv_project_group', project: p.name, group: v }) })",
    "                .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })",
    "                .then(function (x) { if (msg) msg.textContent = x.ok ? p.name + ' is in ' + (x.j.group || 'Other') + '.' : (x.j && x.j.error) || 'Could not change the group.'; if (!x.ok) sel.zSet(cur); sel.zDisable(false); load(); })",
    "                .catch(function () { if (msg) msg.textContent = 'Could not reach the dashboard.'; sel.zSet(cur); sel.zDisable(false); });",
    "            }",
    "            sel = window.zSelect({ label: 'Group', ariaLabel: 'Group of ' + p.name, title: 'Group of ' + p.name, value: cur, options: opts, searchPlaceholder: 'Search groups\\u2026', minWidth: 220,",
    "              action: { label: 'New group\\u2026', run: function () { var v = (window.prompt('Name of the new group') || '').trim(); if (v) save(v); } }, onChange: function (v) { save(v); } });",
    "            return sel;",
    "          }",
    ""].join('\n'), 'wvGroupPicker');
  swapOnce('function zPjCommit(', /          function render\(d\) \{ ui\.d = d; paint\(\); \}\n          function paint\(\) \{\n            var d = ui\.d; if \(!d\) return;\n/, [
    "          function render(d) { var s = JSON.stringify(d); if (s === ui.sig) return; ui.sig = s; ui.d = d; paint(); }",
    "          // paint into a detached box, then swap it in at once: no empty frame, so the scroll position and focus survive; unchanged cards are reused as they are",
    "          var zPjCache = {};",
    "          function zPjCard(p, c) { var s = JSON.stringify([p, (window.wvProjectGroups || []).join('|')]); var e = zPjCache[p.name]; if (e && e.s === s) return e.el; var n = pcard(p, c); zPjCache[p.name] = { s: s, el: n }; return n; }",
    "          function zPjCommit(live, nb, keep) {",
    "            var sc = [], wy = window.scrollY;",
    "            for (var n = live; n; n = n.parentElement) if (n.scrollTop) sc.push([n, n.scrollTop]);",
    "            live.replaceChildren.apply(live, Array.prototype.slice.call(nb.childNodes));",
    "            sc.forEach(function (x) { x[0].scrollTop = x[1]; }); if (window.scrollY !== wy) window.scrollTo(0, wy);",
    "            if (keep && document.activeElement !== keep && document.contains(keep)) { try { keep.focus({ preventScroll: true }); } catch (e) { /* gone */ } }",
    "          }",
    "          function paint() {",
    "            var d = ui.d; if (!d) return;",
    "            var live = document.getElementById('projects-board'), box = document.createElement('div');",
    "            var zAe = document.activeElement; zAe = zAe && live.contains(zAe) ? zAe : null;",
    ""].join('\n'), 'render/paint of the projects page');
  swapOnce('zPjCommit(live, box, zAe); return; }', /if \(!list\.length\) \{ box\.append\(zc\('p', 'z-muted', 'No project matches\.'\)\); return; \}/, "if (!list.length) { box.append(zc('p', 'z-muted', 'No project matches.')); zPjCommit(live, box, zAe); return; }", 'empty projects list');
  swapOnce('g[1].forEach(function (x) { cards.append(zPjCard(', /g\[1\]\.forEach\(function \(x\) \{ cards\.append\(pcard\(x\.p, x\.c\)\); \}\);/, 'g[1].forEach(function (x) { cards.append(zPjCard(x.p, x.c)); });', 'cards loop');
  swapOnce('            zPjCommit(live, box, zAe);\n          }\n          (function () {', /              box\.append\(sec\);\n            \}\);\n          \}\n(          \(function \(\) \{\n            var q = document\.getElementById\('pj-q'\))/, "              box.append(sec);\n            });\n            zPjCommit(live, box, zAe);\n          }\n          (function () {\n            var q = document.getElementById('pj-q')", 'end of paint');
  swapOnce('function zPjTick()', /          function load\(\) \{\n            var h = \{\}; var tk = token\(\);[\s\S]*?timer = setInterval\(load, 5000\); \}\n          \};\n/, [
    "          var zPjBusy = false, zPjLast = 0, zPjSlowT = null, zPjActive = false, zPjHad = false, zPjTab = document.getElementById('tab-projects');",
    "          // nothing refreshes while a dialog, a menu or a select is open, a field of the page has focus, or the tab is hidden",
    "          function zPjHold() { return !!(document.querySelector('dialog[open], .wsx-menu') || (window.zSelectOpen && window.zSelectOpen()) ); }",
    "          function load() {",
    "            if (zPjBusy) return; zPjBusy = true;",
    "            var h = {}; var tk = token(); if (tk) h.Authorization = 'Bearer ' + tk;",
    "            zPjSlowT = setTimeout(function () { if (zPjTab) zPjTab.classList.add('z-pj-slow'); }, 4000);",
    "            fetch('/api/wv/projects', { headers: h }).then(function (r) { return r.json(); }).then(function (d) { zPjHad = true; render(d); })",
    "              .catch(function () { if (!zPjHad) { box.textContent = ''; box.append(el('div', 'note-s', 'Could not read the projects. Check the token in the System panel.')); } })",
    "              .then(function () { zPjBusy = false; zPjLast = Date.now(); clearTimeout(zPjSlowT); if (zPjTab) zPjTab.classList.remove('z-pj-slow'); });",
    "          }",
    "          function zPjTick() { timer = null; if (!zPjActive) return; if (!document.hidden && !zPjHold()) load(); timer = setTimeout(zPjTick, 15000); }",
    "          document.addEventListener('visibilitychange', function () { if (zPjActive && !document.hidden && Date.now() - zPjLast > 15000 && !zPjHold()) load(); });",
    "          var prev = window.wvNavSync;",
    "          window.wvNavSync = function (tab) {",
    "            if (prev) prev(tab);",
    "            if (timer) { clearTimeout(timer); timer = null; }",
    "            zPjActive = tab === 'projects';",
    "            if (zPjActive) { load(); timer = setTimeout(zPjTick, 15000); }",
    "          };",
    ""].join('\n'), 'projects load / polling');
  soft(/<div id="projects-board" aria-live="polite">/, '<div id="projects-board">');
}

const UI_TAG = () => '<script id="wv-views-ui">\n' + rd('dashboard-views.ui.js.txt') + '</script>\n';
const GATE_HEAD = '<style id="wv-paint-gate">html.z-pre body{visibility:hidden}html.z-pre{background:var(--bg,#121314)}</style>\n<script id="wv-paint-gate-js">document.documentElement.classList.add("z-pre");setTimeout(function(){document.documentElement.classList.remove("z-pre")},15000);</script>\n';
const GATE_END = '<script id="wv-paint-gate-end">document.documentElement.classList.remove("z-pre");</script>\n';
if (h.includes('id="wv-views-css"')) {
  // upgrade in place: refresh the self-contained blocks and regions, add the paint gate when missing
  const before = h;
  const swap = (re, rep) => { if (re.test(h)) h = h.replace(re, () => rep); };
  h = h.replace(/Chat runs inside the Workeve desktop app/g, 'Chat runs inside the Workov desktop app');
  swap(/<style id="wv-views-css">[\s\S]*?<\/style>/, '<style id="wv-views-css">\n' + rd('dashboard-views.css') + '\n</style>');
  swap(/<script id="wv-views-chat">[\s\S]*?<\/script>/, '<script id="wv-views-chat">\n' + rd('dashboard-views.chat.js.txt') + '</script>');
  swap(/<script id="wv-views-office">[\s\S]*?<\/script>/, '<script id="wv-views-office">\n' + rd('dashboard-views.office.js.txt') + '</script>');
  if (h.includes('id="wv-views-ui"')) swap(/<script id="wv-views-ui">[\s\S]*?<\/script>\n/, UI_TAG()); else sub('<script id="wv-views-office">', UI_TAG() + '<script id="wv-views-office">');
  // end anchor of each region, for dashboards applied before the region markers existed
  const REG_END = { board: '      function renderLanes(agentRows) {', ring: '      function ringDrawUnder(m) {', graph: '      function graphKeydown(e) {', 'prov-load': '        /* ---------- planner ---------- */', 'prov-card': '        function head(p, on) {' };
  for (const n of ['board', 'ring', 'graph', 'prov-load', 'prov-card']) {
    const re = new RegExp('/\\*<rb2:' + n + '>\\*/[\\s\\S]*?/\\*</rb2:' + n + '>\\*/\\n');
    const txt = rd('dashboard-views.' + n + '.js.txt');
    if (re.test(h)) { swap(re, reg(n, txt)); continue; }
    // unmarked region: from the first line of the asset to the end anchor; a missing start leaves the file alone
    const first = txt.slice(0, txt.indexOf('\n') + 1);
    const i = h.indexOf(first);
    if (i < 0) continue;
    const j = h.indexOf(REG_END[n], i + first.length);
    if (j < 0) die('end of region ' + n + ': ' + REG_END[n].trim());
    h = h.slice(0, i) + reg(n, txt) + h.slice(j);
  }
  if (!h.includes('id="wv-paint-gate"')) { sub('</head>', GATE_HEAD + '</head>'); sub('</body>', GATE_END + '</body>'); }
  stage3();
  if (h === before) { console.log('dashboard-views: already applied'); process.exit(0); }
  if (NL === '\r\n') h = h.replace(/\n/g, '\r\n');
  fs.writeFileSync(file, h); console.log('dashboard-views: upgraded'); process.exit(0);
}

// ---- 1. board
cut('      function zPaint() {', '      function renderLanes(agentRows) {', reg('board', rd('dashboard-views.board.js.txt')));
sub("      function zState(d) {\n        if (d.status === 'done') return 'done';\n        if (d.paused) return 'pause';", "      function zState(d) {\n        if (d.status === 'done') return 'done';\n        if (d.paused) return 'pause';\n        if (d.permReq) return 'perm';");
sub("        if (s === 'att') return d.ask && d.ask.text", "        if (s === 'perm') return d.permReq ? 'Waiting for permission: ' + cut(String(d.permReq.action || 'a command'), 60) : 'Waiting for permission';\n        if (s === 'att') return d.ask && d.ask.text");
// (the Permission lookup in renderLanes is added by stage3, so a fresh run and an upgrade end up identical)
sub('ZB.layout, ZB.group, ZB.doneAll]) +', "ZB.layout, ZB.group, ZB.cgroup, ZB.doneAll, infos.map((d) => d.permReq && d.permReq.id)]) +");
sub("return { name: p.name, group: p.group || '', count: (p.tickets || []).length }; });", "return { name: p.name, group: p.group || '', root: p.root || '', count: (p.tickets || []).length }; });");
sub("          const { requests } = await res.json();\n          const box = $('#perm-list');", "          const { requests } = await res.json();\n          window.wvPermReqs = requests || [];\n          if (window.zPermSync) window.zPermSync();\n          const box = $('#perm-list');");

// ---- 2. ring
cut('          <div id="ring-figure" role="group"', '          <p id="ring-summary" class="sr-only"></p>', '          <div id="ring-figure" role="group" aria-label="Fleet ring" aria-describedby="ring-summary" data-fleet="idle"></div>\n');
sub('<div id="ring-under" class="ring-under z-ringside">', '<div id="ring-under" class="ring-under z-ringside">\n            <div class="z-tiles" id="z-ring-tiles" aria-label="Fleet totals"></div>');
cut('      function ringDrawFigure(m) {', '      function ringDrawUnder(m) {', reg('ring', rd('dashboard-views.ring.js.txt')));
sub("      function ringDrawUnder(m) {\n        if (changed('ring-need'", "      function ringDrawUnder(m) {\n        zRingTiles(m);\n        if (changed('ring-need'");

// ---- 3. graph
cut('      function buildGraphNode(t, m, chip) {', '      function graphKeydown(e) {', reg('graph', rd('dashboard-views.graph.js.txt')));

// ---- 4. providers
sub('            <div class="pvp-grid" id="pvp-grid"></div>\n            <button type="button" class="btn btn-sm" id="pvp-more" hidden>Show more</button>',
  '            <div id="pvp-status" class="z-pvstatus" role="status" aria-live="polite" hidden></div>\n            <div class="pvp-grid" id="pvp-grid"></div>\n            <button type="button" class="btn btn-sm" id="pvp-more" hidden>Show more</button>\n            <h2 class="z-sec z-gap" id="pvp-roles-h">Roles</h2>\n            <div id="pvp-roles-body" aria-labelledby="pvp-roles-h"></div>');
cut('        function skeleton() {', '        /* ---------- planner ---------- */', reg('prov-load', rd('dashboard-views.prov-load.js.txt')));
cut('        function card(p) {', '        function head(p, on) {', reg('prov-card', rd('dashboard-views.prov-card.js.txt')));

// ---- 5. chat shell and office
sub('<div id="chat-host" class="chat-host"><p class="note-s chat-note" id="chat-note">Chat runs inside the Workov desktop app. It is not available from a browser or the phone link.</p></div></section>',
`<div class="z-cpg" id="z-cpg">
  <aside class="z-convs" id="z-convs" aria-label="Conversations"><div class="z-sec-h">Chats<span class="z-sp"></span><button type="button" id="z-chat-new" class="z-btn z-sm z-ghost" aria-label="New chat"><svg class="z-i" aria-hidden="true"><use href="#zi-plus"/></svg></button></div>
    <label class="z-search"><svg class="z-i" aria-hidden="true"><use href="#zi-search"/></svg><span class="z-sr">Search chats</span><input id="z-chat-q" placeholder="Search chats\u2026" autocomplete="off"></label>
    <div class="z-scroll" id="z-conv-list" role="list"></div></aside>
  <div class="z-thread" id="z-thread">
    <div class="z-bar2"><button type="button" class="z-btn" id="z-folder" aria-haspopup="listbox" aria-expanded="false" aria-controls="z-picker"><svg class="z-i" aria-hidden="true"><use href="#zi-folder"/></svg><span id="z-folder-name">Choose a folder</span><svg class="z-i" aria-hidden="true"><use href="#zi-chev"/></svg></button><span class="z-muted" id="z-chat-why" hidden></span><span class="z-sp"></span><span class="z-kbd" title="Open the project picker">Ctrl P</span></div>
    <div class="z-picker" id="z-picker" role="listbox" aria-label="Choose project folder" hidden>
      <div class="z-q"><svg class="z-i" aria-hidden="true"><use href="#zi-search"/></svg><input id="z-pk-q" placeholder="Jump to a project or ticket folder\u2026" aria-label="Filter projects" autocomplete="off"><span class="z-kbd">Ctrl P</span></div>
      <div class="z-scroll" id="z-pk-list"></div>
      <footer><span>\u2191\u2193 move</span><span>Enter choose</span><span>Tab open worktrees</span><span style="margin-left:auto">Esc close</span></footer>
    </div>
    <div id="chat-host" class="chat-host"><p class="note-s chat-note" id="chat-note">Chat runs inside the Workov desktop app. It is not available from a browser or the phone link.</p></div>
  </div>
</div></section>`);
sub('<iframe id="office-frame" class="office-frame" title="The Workov office" allow="fullscreen"></iframe></section>',
`<div class="z-pg"><div class="z-pg-in">
  <div class="z-pg-h"><h1>Office</h1><p>Who is doing what, right now. <span id="z-office-sub"></span></p><span class="z-sp"></span>
    <div class="z-seg" id="z-office-mode" role="group" aria-label="Office view"><button type="button" data-om="plan" aria-pressed="true">Floor plan</button><button type="button" data-om="3d" aria-pressed="false">3D office</button></div></div>
  <div class="z-floor" id="z-floor" role="group" aria-label="Office floor plan"></div>
  <iframe id="office-frame" class="office-frame" title="The Workov office" allow="fullscreen" hidden></iframe>
</div></div></section>`);
sub("if (tab === 'office') { if (!frame.getAttribute('src')) frame.src =", "if (tab === 'office') { if (window.wvOfficeMode === '3d' && !frame.getAttribute('src')) frame.src =");

// ---- 6. css + scripts (last, so they have the final word and wrap the nav hooks of every earlier script)
const css = rd('dashboard-views.css');
sub('</body>', '<style id="wv-views-css">\n' + css + '\n</style>\n<script id="wv-views-chat">\n' + rd('dashboard-views.chat.js.txt') + '</script>\n' + UI_TAG() + '<script id="wv-views-office">\n' + rd('dashboard-views.office.js.txt') + '</script>\n' + GATE_END + '</body>');
sub('</head>', GATE_HEAD + '</head>');

stage3();
if (NL === '\r\n') h = h.replace(/\n/g, '\r\n');
fs.writeFileSync(file, h);
console.log('dashboard-views: applied');
