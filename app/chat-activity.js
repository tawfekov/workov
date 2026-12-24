// Workeve chat: Activity. One place to see everything that runs besides the main turn: subagents, background commands and monitors.
// Header pill ("N running") and the composer's Background chip open a panel inside the view; each item opens a detail view
// (a subagent's own live transcript, or a command's live output tail). Fed by the SDK's task_* messages and, for a resumed
// chat, rebuilt from the tool calls in the transcript. Loaded after chat.js and uses its helpers (h, svg, tools, summary).
'use strict';
(function () {
  const $ = (id) => document.getElementById(id);
  const KIND = { agent: 'Subagent', bash: 'Command', monitor: 'Monitor', workflow: 'Workflow' };
  const TYPE_KIND = { local_agent: 'agent', remote_agent: 'agent', local_bash: 'bash', monitor: 'monitor', local_workflow: 'workflow' };
  const STATUS = { running: 'Running', done: 'Done', failed: 'Failed', stopped: 'Stopped' };
  const MAX_ENTRIES = 150, MAX_SUB_NODES = 400, OUT_TAIL = 4000, OUT_MORE = 60000;
  let entries = new Map(), byTask = new Map(), seq = 0, live = new Set(), liveSeen = new Set();
  let dirty = 0, tick = 0, openKey = null, view = 'list', panel = null, body = null, anchor = null;
  let detail = null; // { key, alive, moved: {ph, el}, ... }
  const api = { hist: false };

  const ago = (ms) => { const s = Math.max(0, Math.round(ms / 1000)); return s < 60 ? s + 's' : s < 3600 ? Math.floor(s / 60) + 'm ' + (s % 60 ? (s % 60) + 's' : '').trim() : Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm'; };
  const num = (n) => (n >= 1000 ? (n / 1000).toFixed(n >= 10000 ? 0 : 1) + 'k' : String(n));
  const first = (s, n) => String(s || '').trim().split('\n')[0].slice(0, n || 120);
  const elapsed = (e) => { const end = e.status === 'running' ? Date.now() : e.end; return e.dur != null && e.status !== 'running' ? e.dur : e.start && end ? end - e.start : null; };

  function mk(key, kind) { const e = { key, id: '', toolId: '', kind, title: '', type: '', cmd: '', prompt: '', status: 'running', start: Date.now(), end: 0, dur: null, tools: 0, tokens: 0, last: '', summary: '', result: '', bg: false, notified: false, final: false, stopping: false, order: ++seq, subIds: new Set() }; entries.set(key, e); trim(); return e; }
  function trim() {
    if (entries.size <= MAX_ENTRIES) return;
    for (const [k, e] of entries) { if (entries.size <= MAX_ENTRIES) break; if (e.status !== 'running' && k !== openKey) drop(k); }
  }
  function drop(k) { const e = entries.get(k); if (!e) return; if (e.id) byTask.delete(e.id); entries.delete(k); const t = tools[e.toolId]; if (t && t.line) { t.line.remove(); t.line = null; } }

  // ---- feeding: tool calls (live and restored) ----
  const isBgText = (s) => /(in the background|async agent launched|running in background|started in the background)/i.test(s || '');
  api.tool = function (id, text, isErr) {
    const t = tools[id]; if (!t) return;
    const i = t.input || {}; let kind = null;
    if (t.name === 'Agent' || t.name === 'Task') kind = 'agent'; else if (t.name === 'Bash' && i.run_in_background) kind = 'bash'; else if (t.name === 'Monitor') kind = 'monitor';
    if (!kind) return;
    const key = 'tu:' + id; let e = entries.get(key); if (!e) { e = mk(key, kind); e.toolId = id; if (api.hist) { e.start = 0; e.final = true; } }
    e.title = kind === 'agent' ? (i.description || e.title || 'Subagent') : (i.description || first(i.command) || e.title || KIND[kind]);
    if (i.subagent_type) e.type = i.subagent_type; if (i.command) e.cmd = i.command; if (i.prompt) e.prompt = i.prompt;
    if (kind === 'agent' && !t.line) { t.row.classList.add('agent'); t.line = document.createElement('div'); t.line.className = 'act-line'; t.sm.append(t.line); }
    if (text != null) {
      e.result = String(text).slice(0, 20000); e.resolved = true;
      if (isBgText(text)) e.bg = true;
      const m = !e.id && /\b(?:ID|task[_ ]?id|agentId)\s*[:=]?\s*([A-Za-z0-9_-]{4,})/i.exec(text || ''); if (m && kind !== 'agent') { e.id = m[1]; byTask.set(e.id, e); }
      if (isErr) e.failed = true;
    }
    settle(e); schedule();
  };
  // a subagent's own step arrived (its message carries parent_tool_use_id)
  api.sub = function (pid, b) {
    const e = entries.get('tu:' + pid), t = tools[pid]; if (t && t.subs) { const c = t.subs; while (c.children.length > MAX_SUB_NODES) c.firstElementChild.remove(); }
    if (!e) return;
    if (b.type === 'tool_use' && b.id && !e.subIds.has(b.id)) { e.subIds.add(b.id); e.tools = Math.max(e.tools, e.subIds.size); const [v, g] = summary(b.name, b.input || {}).split('|'); e.last = v + (g ? ' ' + first(g, 90) : ''); }
    else if (b.type === 'text' && b.text) e.last = first(b.text, 120);
    schedule();
  };
  function settle(e) {
    if (e.notified) return;
    if (e.final || api.hist && e.resolved) { if (e.resolved) { e.status = e.failed ? 'failed' : 'done'; e.final = true; if (e.bg && !e.failed) e.last = e.last || 'Ran in the background (restored from the transcript)'; } return; }
    if (!e.resolved) { e.status = 'running'; return; }
    if (e.failed) { e.status = 'failed'; e.end = e.end || Date.now(); return; }
    if (e.kind === 'agent' && !e.bg) { e.status = 'done'; e.end = e.end || Date.now(); return; }
    if (e.kind !== 'agent') e.bg = true;
    // a background task is running until the SDK says it ended (notification) or it leaves the live set after having been in it
    if (e.id && liveSeen.has(e.id) && !live.has(e.id)) { e.status = 'done'; e.end = e.end || Date.now(); } else e.status = 'running';
  }

  // ---- feeding: the SDK's task messages ----
  function entryFor(m, create) {
    let e = (m.tool_use_id && entries.get('tu:' + m.tool_use_id)) || (m.task_id && byTask.get(m.task_id)) || null;
    if (!e && create && !m.ambient && !m.skip_transcript) { e = mk(m.tool_use_id ? 'tu:' + m.tool_use_id : 'task:' + m.task_id, TYPE_KIND[m.task_type] || 'bash'); if (m.tool_use_id) e.toolId = m.tool_use_id; }
    if (e && m.task_id && !e.id) { e.id = m.task_id; byTask.set(e.id, e); }
    return e;
  }
  api.sys = function (m) {
    if (m.subtype === 'background_tasks_changed') {
      live = new Set(); for (const x of m.tasks || []) {
        if (x.ambient) continue; live.add(x.task_id); liveSeen.add(x.task_id);
        let e = byTask.get(x.task_id);
        if (!e) { e = mk('task:' + x.task_id, TYPE_KIND[x.task_type] || 'bash'); e.id = x.task_id; byTask.set(e.id, e); e.title = x.description || e.title; e.bg = true; }
        if (x.subagent_type) e.type = x.subagent_type; e.bg = true;
      }
      for (const e of entries.values()) if (e.status === 'running' && e.id && liveSeen.has(e.id) && !live.has(e.id) && e.resolved) settle(e);
      schedule(); return;
    }
    if (m.subtype === 'task_started') {
      const e = entryFor(m, true); if (!e) return;
      e.start = Date.now(); e.status = 'running'; e.notified = false; e.final = false; e.end = 0; e.dur = null;
      if (m.description) e.title = m.description; if (m.subagent_type) e.type = m.subagent_type; if (m.prompt) e.prompt = e.prompt || m.prompt;
      if (m.task_type && TYPE_KIND[m.task_type]) e.kind = TYPE_KIND[m.task_type]; if (m.is_backgrounded) e.bg = true; if (m.parent_task_id) e.parent = m.parent_task_id;
      schedule(); return;
    }
    const e = entryFor(m, false); if (!e) return;
    if (m.subtype === 'task_progress') {
      if (m.usage) { e.tokens = m.usage.total_tokens || e.tokens; e.tools = Math.max(e.tools, m.usage.tool_uses || 0); e.dur = null; }
      e.last = m.summary ? first(m.summary, 140) : m.last_tool_name ? 'Using ' + m.last_tool_name.replace(/^mcp__/, '').replace(/__/g, ' > ') : (m.description ? first(m.description, 120) : e.last);
    } else if (m.subtype === 'task_updated') {
      const p = m.patch || {};
      if (p.is_backgrounded) e.bg = true; if (p.description) e.title = p.description;
      if (!e.notified && p.status && p.status !== 'running' && p.status !== 'pending' && p.status !== 'paused') { e.status = p.status === 'completed' ? 'done' : p.status === 'failed' ? 'failed' : 'stopped'; e.end = p.end_time || Date.now(); }
    } else if (m.subtype === 'task_notification') {
      e.notified = true; e.status = m.status === 'completed' ? 'done' : m.status === 'failed' ? 'failed' : 'stopped'; e.end = Date.now(); e.stopping = false;
      e.summary = String(m.summary || '').slice(0, 20000); if (e.summary) e.last = first(e.summary, 140);
      if (m.usage) { e.tokens = m.usage.total_tokens || e.tokens; e.tools = Math.max(e.tools, m.usage.tool_uses || 0); e.dur = m.usage.duration_ms || null; }
      if (m.reason === 'worker_restart') e.last = 'Stopped when the worker restarted';
    }
    schedule();
  };

  // ---- rendering (one pass per frame) ----
  function schedule() { if (!dirty) dirty = requestAnimationFrame(render); }
  function counts() { let run = 0; for (const e of entries.values()) if (e.status === 'running') run++; return run; }
  function sorted() { return [...entries.values()].sort((a, b) => (b.status === 'running') - (a.status === 'running') || b.order - a.order); }
  function metaText(e) {
    const p = [KIND[e.kind] + (e.type && e.kind === 'agent' ? ' · ' + e.type : ''), STATUS[e.status] + (e.stopping && e.status === 'running' ? ' (stopping)' : '')];
    const el = elapsed(e); if (el != null) p.push(ago(el)); if (e.tools) p.push(e.tools + (e.tools === 1 ? ' tool' : ' tools')); if (e.tokens) p.push(num(e.tokens) + ' tokens'); return p.join(' · ');
  }
  function statusIcon(e) {
    if (e.status === 'running') return h('span', 'spin');
    return svg(e.status === 'done' ? 'check' : e.status === 'stopped' ? 'stop' : 'x');
  }
  function render() {
    dirty = 0; const run = counts(), pill = $('actPill'), total = entries.size;
    if (pill) { pill.hidden = !total; pill.classList.toggle('run', run > 0); pill.querySelector('.n').textContent = run ? run + ' running' : 'Activity · ' + total; pill.querySelector('.nn').textContent = run || total; pill.querySelector('.spin').style.display = run ? '' : 'none'; pill.title = run ? run + ' running in the background. Click to see what each is doing.' : 'Subagents and background commands of this chat'; }
    const chip = $('bgChip'); if (chip && total) { chip.style.display = ''; $('bgText').textContent = run ? 'Activity · ' + run + ' running' : 'Activity'; }
    for (const e of entries.values()) { const t = tools[e.toolId]; if (t && t.line) { t.line.className = 'act-line ' + e.status; t.line.textContent = (e.status === 'running' ? 'Working' : STATUS[e.status]) + (e.tools ? ' · ' + e.tools + (e.tools === 1 ? ' tool' : ' tools') : '') + (e.last ? ' · ' + e.last : ''); } }
    if (run && !tick) tick = setInterval(() => { if (!counts()) { clearInterval(tick); tick = 0; } schedule(); }, 1000);
    if (!panel || panel.hidden) return;
    if (view === 'list') paintList(); else paintDetail();
    const c = panel.querySelector('.ap-count'); c.textContent = run ? run + ' running' : total ? total + ' total' : '';
  }

  // ---- the panel ----
  function build() {
    if (panel) return;
    panel = h('div', 'act-panel', null, document.body); panel.hidden = true; panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-label', 'Activity');
    const hd = h('div', 'ap-head', null, panel);
    const back = h('button', 'ap-ibtn ap-back', null, hd); back.type = 'button'; back.setAttribute('aria-label', 'Back to the list'); back.append(svg('chev')); back.onclick = toList;
    h('b', 'ap-title', 'Activity', hd); h('span', 'ap-count', '', hd);
    const x = h('button', 'ap-ibtn ap-x', null, hd); x.type = 'button'; x.setAttribute('aria-label', 'Close'); x.append(svg('x')); x.onclick = close;
    body = h('div', 'ap-body', null, panel);
    panel.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') { ev.stopPropagation(); if (view === 'detail') toList(); else close(); } });
    document.addEventListener('click', (ev) => { if (panel.hidden) return; const p = ev.composedPath(); if (p.includes(panel) || (anchor && p.includes(anchor)) || p.includes($('actPill')) || p.includes($('bgChip'))) return; close(); });
    addEventListener('resize', () => { if (!panel.hidden) place(); });
  }
  function place() {
    const r = document.documentElement.classList.contains('embedded');
    if (!r && anchor && anchor.id === 'bgChip') { const b = anchor.getBoundingClientRect(); panel.style.top = 'auto'; panel.style.bottom = Math.max(8, innerHeight - b.top + 6) + 'px'; panel.style.right = '12px'; panel.style.maxHeight = Math.max(160, b.top - 16) + 'px'; }
    else { panel.style.bottom = 'auto'; panel.style.top = ''; panel.style.right = ''; panel.style.maxHeight = ''; }
    panel.classList.toggle('detail', view === 'detail');
  }
  function open(a) { build(); anchor = a || $('actPill'); panel.hidden = false; view = 'list'; place(); closePopSafe(); if (anchor) anchor.setAttribute('aria-expanded', 'true'); paintList(true); const f = panel.querySelector('.ap-item'); if (f) f.focus(); render(); }
  function closePopSafe() { try { if (typeof closePop === 'function') closePop(); } catch { /* not open */ } }
  function close() { if (!panel || panel.hidden) return; leaveDetail(); panel.hidden = true; view = 'list'; for (const b of [$('actPill'), $('bgChip')]) if (b) b.setAttribute('aria-expanded', 'false'); if (anchor && anchor.isConnected) anchor.focus(); }
  api.toggle = function (a) { build(); if (!panel.hidden && (!a || anchor === a)) close(); else open(a); };
  api.open = open; api.close = close;
  api.openTool = function (toolId) { build(); const e = entries.get('tu:' + toolId) || [...entries.values()].find((x) => x.toolId === toolId); if (!e) return; if (panel.hidden) { anchor = $('actPill'); panel.hidden = false; closePopSafe(); } toDetail(e.key); };

  let listNodes = new Map();
  function paintList(force) {
    if (view !== 'list') return;
    const items = sorted(); if (force) { body.replaceChildren(); listNodes = new Map(); }
    if (!items.length) { if (!body.querySelector('.ap-none')) { body.replaceChildren(); listNodes = new Map(); const n = h('div', 'ap-none', null, body); h('div', null, 'Nothing is running', n); h('small', null, 'Subagents, background commands and monitors started by Claude show up here, live.', n); } return; }
    if (body.querySelector('.ap-none')) body.replaceChildren();
    let host = body.querySelector('.ap-list'); if (!host) { host = h('div', 'ap-list', null, body); listNodes = new Map(); }
    const seen = new Set(); let prev = null;
    for (const e of items) {
      seen.add(e.key); let n = listNodes.get(e.key);
      if (!n) {
        const el = h('div', 'ap-item', null, null); el.tabIndex = 0; el.setAttribute('role', 'button'); el.dataset.key = e.key;
        const ico = h('span', 'ap-ico', null, el), mn = h('div', 'ap-main', null, el);
        n = { el, ico, t: h('div', 'ap-t', null, mn), m: h('div', 'ap-m', null, mn), l: h('div', 'ap-last', null, mn), stop: null, st: '' }; listNodes.set(e.key, n);
        el.onclick = (ev) => { if (ev.target.closest('.ap-stop')) return; toDetail(e.key); };
        el.onkeydown = (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toDetail(e.key); } };
      }
      n.el.className = 'ap-item ' + e.status;
      if (n.st !== e.status) { n.st = e.status; n.ico.replaceChildren(statusIcon(e)); }
      n.t.textContent = e.title || KIND[e.kind]; n.t.title = e.title; n.m.textContent = metaText(e); n.l.textContent = e.last || (e.status === 'running' ? 'Working…' : ''); n.l.hidden = !n.l.textContent;
      const stoppable = e.status === 'running' && e.id;
      if (stoppable && !n.stop) { n.stop = h('button', 'mini ap-stop', 'Stop', n.el); n.stop.type = 'button'; n.stop.onclick = () => stop(e); }
      if (!stoppable && n.stop) { n.stop.remove(); n.stop = null; }
      if (n.stop) { n.stop.disabled = e.stopping; n.stop.textContent = e.stopping ? 'Stopping' : 'Stop'; }
      if (prev ? prev.nextSibling !== n.el : host.firstChild !== n.el) host.insertBefore(n.el, prev ? prev.nextSibling : host.firstChild);
      prev = n.el;
    }
    for (const [k, n] of listNodes) if (!seen.has(k)) { n.el.remove(); listNodes.delete(k); }
  }
  function stop(e) { if (!e.id) return; e.stopping = true; schedule(); Promise.resolve(fleetChat.stopTask(e.id)).then((ok) => { if (ok === false) { e.stopping = false; schedule(); } }, () => { e.stopping = false; schedule(); }); }

  // ---- detail view ----
  function toList() { leaveDetail(); view = 'list'; panel.classList.remove('detail'); panel.querySelector('.ap-back').style.visibility = 'hidden'; panel.querySelector('.ap-title').textContent = 'Activity'; place(); paintList(true); render(); const k = openKey; openKey = null; const n = k && listNodes.get(k); if (n) n.el.focus(); }
  function leaveDetail() {
    if (!detail) return; detail.alive = false; clearTimeout(detail.timer);
    if (detail.moved && detail.moved.ph.isConnected) detail.moved.ph.replaceWith(detail.moved.el);
    detail = null;
  }
  function toDetail(key) {
    const e = entries.get(key); if (!e) return; leaveDetail(); view = 'detail'; openKey = key; place();
    panel.querySelector('.ap-back').style.visibility = 'visible'; body.replaceChildren();
    const D = detail = { key, alive: true, moved: null, timer: 0, shown: {}, out: '', more: false };
    D.head = h('div', 'ap-dh', null, body); D.name = h('div', 'ap-dname', null, D.head); D.badge = h('span', 'ap-badge', null, D.head); D.time = h('span', 'ap-time', null, D.head);
    D.stopBtn = h('button', 'mini danger ap-stop', 'Stop', D.head); D.stopBtn.type = 'button'; D.stopBtn.onclick = () => stop(entries.get(key) || e);
    D.sub = h('div', 'ap-dsub', null, body);
    if (e.kind === 'agent') {
      D.pw = section('Task given to it', true); D.prompt = h('div', 'md ap-prompt', null, D.pw.body);
      D.tw = section('Transcript', true); D.cnt = h('span', 'ap-cnt', null, D.tw.sum); D.trans = h('div', 'ap-trans', null, D.tw.body);
      const t = tools[e.toolId];
      if (t && t.subs) { const ph = document.createComment('subagent steps'); t.subs.replaceWith(ph); D.trans.append(t.subs); D.moved = { ph, el: t.subs }; D.subs = t.subs; }
      D.empty = h('div', 'ap-empty', null, D.trans);
      D.rw = section('Result', true); D.res = h('div', 'md ap-res', null, D.rw.body);
    } else {
      D.cw = section('Command', true); D.cmd = h('pre', 'ap-cmd', null, D.cw.body);
      D.ow = section('Live output', true); D.pre = h('pre', 'ap-out', null, D.ow.body); D.more = h('button', 'mini ap-more', 'Show more', D.ow.body); D.more.type = 'button'; D.more.hidden = true;
      D.more.onclick = () => { D.full = !D.full; D.out = ''; D.more.textContent = D.full ? 'Show less' : 'Show more'; pollOut(D, true); };
      D.xw = section('Exit status', true); D.exit = h('div', 'ap-exit', null, D.xw.body);
      pollOut(D);
    }
    paintDetail(true);
  }
  function section(label, openIt) {
    const d = h('details', 'ap-sec', null, body); d.open = !!openIt; const sum = h('summary', null, null, d); sum.append(svg('chev', 'chev'), label); return { d, sum, body: h('div', 'ap-sbody', null, d) };
  }
  function paintDetail() {
    const D = detail, e = D && entries.get(D.key); if (!D || !e) return;
    panel.querySelector('.ap-title').textContent = KIND[e.kind] + (e.type && e.kind === 'agent' ? ' · ' + e.type : '');
    D.name.textContent = e.title || KIND[e.kind]; D.name.title = e.title;
    if (D.badgeSt !== e.status + e.stopping) { D.badgeSt = e.status + e.stopping; D.badge.className = 'ap-badge ' + e.status; D.badge.replaceChildren(...(e.status === 'running' ? [h('span', 'spin')] : []), STATUS[e.status] + (e.stopping && e.status === 'running' ? ' (stopping)' : '')); }
    const el = elapsed(e); D.time.textContent = el != null ? ago(el) : '';
    D.stopBtn.hidden = !(e.status === 'running' && e.id); D.stopBtn.disabled = e.stopping; D.stopBtn.textContent = e.stopping ? 'Stopping' : 'Stop';
    D.sub.textContent = [e.tools ? e.tools + (e.tools === 1 ? ' tool' : ' tools') : '', e.tokens ? num(e.tokens) + ' tokens' : '', e.last && e.status === 'running' ? e.last : ''].filter(Boolean).join(' · '); D.sub.hidden = !D.sub.textContent;
    if (e.kind === 'agent') {
      const p = String(e.prompt || (tools[e.toolId] && tools[e.toolId].input && tools[e.toolId].input.prompt) || '');
      if (D.shown.p !== p) { D.shown.p = p; D.prompt.replaceChildren(); if (p) window.renderMarkdown(p, D.prompt); else h('div', 'ap-empty', e.status === 'running' ? 'Still being written…' : 'No task text recorded.', D.prompt); }
      const n = D.subs ? D.subs.children.length : 0; D.cnt.textContent = n ? n + (n === 1 ? ' step' : ' steps') : '';
      D.empty.textContent = n ? '' : e.status === 'running' ? 'Waiting for its first step…' : api.hist || e.final ? 'Its steps are not kept in a restored chat.' : 'It made no tool calls.'; D.empty.hidden = !!n;
      if (D.subs && n !== D.shown.n) { const first = D.shown.n == null; D.shown.n = n; if (first) { /* opened: stay at the top */ } else { const b = D.trans.closest('.ap-body'); if (b && b.scrollHeight - b.scrollTop - b.clientHeight < 160) requestAnimationFrame(() => { b.scrollTop = b.scrollHeight; }); } }
      const r = e.notified ? e.summary : (!e.bg && e.resolved ? e.result : ''); D.rw.d.hidden = !r;
      if (r && D.shown.r !== r) { D.shown.r = r; D.res.replaceChildren(); window.renderMarkdown(r, D.res); }
    } else {
      if (D.shown.c !== e.cmd) { D.shown.c = e.cmd; D.cmd.textContent = e.cmd ? '$ ' + e.cmd : e.title; }
      const done = e.status !== 'running'; D.xw.d.hidden = !done;
      D.exit.className = 'ap-exit ' + e.status; D.exit.textContent = done ? (e.status === 'done' ? 'Finished' : e.status === 'failed' ? 'Failed' : 'Stopped') + (e.summary ? ' · ' + first(e.summary, 300) : e.result && e.failed ? ' · ' + first(e.result, 300) : '') : '';
      if (done && !D.finalPoll) { D.finalPoll = true; pollOut(D, true); }
    }
  }
  async function pollOut(D, once) {
    if (!D.alive) return; clearTimeout(D.timer); const e = entries.get(D.key); if (!e) return;
    let r = null; try { r = e.id ? await fleetChat.taskOutput(e.id) : null; } catch { /* keep what is shown */ }
    if (!D.alive) return; const cur = entries.get(D.key), running = cur && cur.status === 'running';
    let txt = (r && r.output) || ''; const cap = D.full ? OUT_MORE : OUT_TAIL, cut = txt.length > cap; if (cut) txt = '…\n' + txt.slice(-cap);
    const msg = txt || (running ? 'No output yet…' : (r && r.error) || (e.id ? 'No output.' : 'Output is not available for a restored command.'));
    if (msg !== D.out) { D.out = msg; const near = D.pre.scrollHeight - D.pre.scrollTop - D.pre.clientHeight < 40; D.pre.textContent = msg; if (near) D.pre.scrollTop = D.pre.scrollHeight; }
    D.more.hidden = !(cut || D.full) || !txt;
    if (!once && running) D.timer = setTimeout(() => pollOut(D), 1500);
  }

  api.reset = function () {
    if (panel && !panel.hidden) { leaveDetail(); view = 'list'; panel.classList.remove('detail'); panel.querySelector('.ap-back').style.visibility = 'hidden'; panel.querySelector('.ap-title').textContent = 'Activity'; }
    else leaveDetail();
    entries = new Map(); byTask = new Map(); live = new Set(); liveSeen = new Set(); listNodes = new Map(); seq = 0; openKey = null; clearInterval(tick); tick = 0;
    if (dirty) { cancelAnimationFrame(dirty); dirty = 0; }
    if (panel && !panel.hidden) paintList(true); render();
  };
  const pill = $('actPill'); if (pill) pill.onclick = () => api.toggle(pill);
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && panel && !panel.hidden && !panel.contains(ev.target)) { ev.stopPropagation(); if (view === 'detail') toList(); else close(); } }, true);
  window.Act = api;
})();
