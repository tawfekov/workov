// Workeve Chat page. Renders Claude's turn as a timeline, the way the VS Code extension shows it: streamed text, thinking rows,
// one collapsible row per tool call (diffs for edits, output for commands), a live plan, and Allow/Deny cards.
'use strict';
const $ = (id) => document.getElementById(id);
if ($('brandText')) $('brandText').textContent = window.APP_NAME + ' Chat';
document.title = window.APP_NAME + ' Chat';
const log = $('log'), box = $('box'), scroller = $('scroll');
const ICON = { Read: 'file', Edit: 'edit', MultiEdit: 'edit', Write: 'edit', NotebookEdit: 'edit', Bash: 'term', Grep: 'search', Glob: 'search', WebSearch: 'search', WebFetch: 'search' };
let files = [], cmds = [], busy = false, stick = true, turn = null, live = {}, tools = {}, streamed = new Set(), todoCard = null, menuIdx = 0, thinkCount = 0;

function svg(name, cls) { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); if (cls) s.setAttribute('class', cls); const u = document.createElementNS('http://www.w3.org/2000/svg', 'use'); u.setAttribute('href', '#i-' + name); s.append(u); return s; }
function h(tag, cls, text, parent) { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; if (parent) parent.append(n); return n; }
const base = (p) => (p && p.name ? p.name : String(p || '').split(/[\\/]/).pop());
const json = (o) => { try { return JSON.stringify(o, null, 2); } catch { return String(o); } };
const typing = h('div', 'typing'); const dots = h('span', 'dots', null, typing); for (let i = 0; i < 3; i++) h('i', null, null, dots);
const typingText = h('span', null, 'Working', typing), typingTime = h('span', null, '', typing); let typingTimer = 0, typingSince = 0;
function placeTyping() { if (typing.parentNode !== log || log.lastChild !== typing) log.append(typing); }
function working(text) { typingText.textContent = text; }
function bottom() { if (busy) placeTyping(); if (stick) scroller.scrollTop = scroller.scrollHeight; }
scroller.addEventListener('scroll', () => { stick = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80; $('jump').classList.toggle('show', !stick); });
$('jump').onclick = () => { stick = true; bottom(); };
function clearEmpty() { const e = log.querySelector('.empty'); if (e) e.remove(); }
function empty() {
  log.replaceChildren(); const e = h('div', 'empty', null, log); h('h2', null, 'What should we work on?', e); h('div', null, 'Claude can read and change files, run commands, and use your skills and MCP servers.', e);
  const s = h('div', 'sug', null, e);
  for (const t of ['What changed in this repo today?', 'Explain how the router decides what to dispatch', 'Review my uncommitted changes']) { const b = h('button', null, t, s); b.onclick = () => { box.value = t; box.focus(); }; }
}
box.addEventListener('input', () => { if (busy) $('goIcon').firstChild.setAttribute('href', box.value.trim() ? '#i-send' : '#i-stop'); });
function setBusy(b) {
  busy = b; if (typeof paintBg === 'function') paintBg(); $('work').classList.toggle('show', b); typing.classList.toggle('show', b); clearInterval(typingTimer);
  if (b) { typingSince = Date.now(); working('Working'); typingTime.textContent = ''; placeTyping(); typingTimer = setInterval(() => { const s = Math.round((Date.now() - typingSince) / 1000); typingTime.textContent = s >= 5 ? s + 's' : ''; }, 1000); bottom(); } else typing.remove(); $('goIcon').firstChild.setAttribute('href', b ? '#i-stop' : '#i-send'); $('go').setAttribute('aria-label', b ? 'Stop' : 'Send');
}

// ---------- the timeline ----------
// A resumed session replays the raw user turns, which carry the wrappers Claude Code adds around them: system reminders, slash-command
// markers, IDE context, pasted-text tags. Show only what the person wrote.
function cleanUserText(raw) {
  let t = String(raw == null ? '' : raw);
  t = t.replace(/<(system-reminder|local-command-caveat|local-command-stdout|local-command-stderr|ide_opened_file|ide_selection|user-prompt-submit-hook|task-notification)\b[^>]*>[\s\S]*?<\/\1>/gi, '');
  t = t.replace(/<command-message>[\s\S]*?<\/command-message>/gi, '');
  t = t.replace(/<command-name>\s*([\s\S]*?)\s*<\/command-name>\s*(?:<command-args>\s*([\s\S]*?)\s*<\/command-args>)?/gi, (m, n, a) => (n + (a ? ' ' + a : '')).trim() + '\n');
  t = t.replace(/<\/?(pasted_content|command-args|command-contents|context)\b[^>]*>/gi, '');
  return t.replace(/\n{3,}/g, '\n\n').trim();
}
// a message waiting for the running turn to end: can be discarded or sent into the turn now
function queuedBlock(d) {
  clearEmpty(); const u = h('div', 'user queued', null, log); u.dataset.q = d.uuid; const who = h('div', 'who', null, u); h('span', 'avatar', 'T', who); who.append('You'); h('span', 'qtag', 'Queued · waiting for the AI to finish', who);
  const acts = h('div', 'acts2', null, who);
  const now = h('button', 'mini', 'Send now', acts); now.type = 'button'; now.title = 'Send it into the running turn instead of waiting'; now.onclick = () => { now.disabled = true; fleetChat.sendNow(d.uuid); };
  const del = h('button', 'mini danger', 'Cancel', acts); del.type = 'button'; del.title = 'Cancel this queued message; it will not be sent'; del.onclick = () => { del.disabled = true; fleetChat.discard(d.uuid); };
  if (d.text) { const t = h('div', null, d.text, u); t.style.whiteSpace = 'pre-wrap'; t.dir = 'auto'; }
  if (d.files && d.files.length) { const f = h('div', 'files', null, u); for (const p of d.files) { const c = h('span', 'file', null, f); c.append(svg('file'), base(p)); } }
  bottom();
}
function dropQueued(uuid) { const e = log.querySelector('.user.queued[data-q="' + uuid + '"]'); if (e) { e.remove(); return true; } return false; }
function userBlock(text, attached, uuid) {
  const wasQueued = uuid ? dropQueued(uuid) : false;
  clearEmpty(); const u = h('div', 'user', null, log); const who = h('div', 'who', null, u); h('span', 'avatar', 'T', who); who.append('You');
  if (wasQueued) { const q = h('span', 'qtag ok', 'Picked up by the AI', who); setTimeout(() => q.remove(), 4000); }
  const acts = h('div', 'acts2', null, who); const cp = h('button', 'mini', 'Copy', acts); cp.type = 'button'; cp.onclick = () => navigator.clipboard.writeText(text || '');
  if (uuid) { const rw = h('button', 'mini', 'Rewind files', acts); rw.type = 'button'; rw.title = 'Restore the files to how they were before this message'; rw.onclick = () => rewind(uuid, rw); }
  if (text) { const t = h('div', null, text, u); t.style.whiteSpace = 'pre-wrap'; t.dir = 'auto'; }
  if (attached && attached.length) { const f = h('div', 'files', null, u); for (const p of attached) { const c = h('span', 'file', null, f); c.append(svg('file'), base(p)); } }
  turn = null; bottom();
}
function turnBody() {
  if (turn) return turn; clearEmpty();
  const a = h('div', 'asst', null, log), b = h('span', 'badge', null, a); b.append(svg('spark'));
  turn = h('div', 'body', null, a); return turn;
}
function copyable(d, getText) { const w = d.parentNode; if (d.parentNode.classList.contains('md-wrap')) return; const wrap = document.createElement('div'); wrap.className = 'md-wrap'; w.replaceChild(wrap, d); wrap.append(d); const b = h('button', 'mini', 'Copy', wrap); b.type = 'button'; b.onclick = () => { navigator.clipboard.writeText(getText()); b.textContent = 'Copied'; setTimeout(() => (b.textContent = 'Copy'), 1200); }; }
function textBlock(text) { const d = h('div', 'md', null, turnBody()); window.renderMarkdown(text, d); copyable(d, () => text); return d; }
function thinkBlock(text) {
  const t = turnBody(), b = h('button', 'think', null, t); b.type = 'button'; b.setAttribute('aria-expanded', 'false'); b.append(svg('chev'), 'Thinking');
  const body = h('div', 'think-body', text || '', t); body.dir = 'auto'; b.onclick = () => b.setAttribute('aria-expanded', b.getAttribute('aria-expanded') !== 'true');
  return { btn: b, body, started: Date.now() };
}

function summary(name, i) {
  i = i || {};
  switch (name) {
    case 'Read': case 'Edit': case 'Write': case 'MultiEdit': case 'NotebookEdit': return ['Read', 'Edit', 'Write', 'Edit', 'Edit'][['Read', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit'].indexOf(name)] + '|' + (i.file_path || i.notebook_path || '');
    case 'Bash': return 'Run|' + String(i.command || '').split('\n')[0];
    case 'Grep': return 'Search|' + (i.pattern || '') + (i.path ? ' in ' + i.path : '');
    case 'Glob': return 'Find|' + (i.pattern || '');
    case 'WebFetch': return 'Fetch|' + (i.url || '');
    case 'WebSearch': return 'Web search|' + (i.query || '');
    case 'Task': case 'Agent': return 'Agent|' + (i.description || '');
    default: return name.replace(/^mcp__/, '').replace(/__/g, ' › ') + '|' + (i && Object.keys(i).length ? json(i).replace(/\s+/g, ' ').slice(0, 80) : '');
  }
}
function diffLines(from, to, host) {
  const add = (cls, sign, text) => { const l = h('div', 'l ' + cls, null, host); h('i', null, '', l); h('b', null, sign, l); l.append(text); };
  if (from) for (const x of String(from).split('\n')) add('d', '−', x);
  if (to) for (const x of String(to).split('\n')) add('a', '+', x);
}
// wv-difflines: lines of a changed text; an empty text is 0 lines, and a MultiEdit adds up all its edits
const nlines = (v) => { v = String(v == null ? '' : v); return v ? v.split('\n').length : 0; };
const editLines = (i, key) => (i && Array.isArray(i.edits) ? i.edits.reduce((n, e) => n + nlines(e && e[key]), 0) : nlines(i && i[key]));
function fillDetail(row, name, i, result, isErr) {
  const d = row.querySelector('.detail'); d.replaceChildren(); i = i || {};
  if (name === 'Edit' || name === 'MultiEdit') {
    d.classList.add('diff'); h('div', 'diffhead', i.file_path || '', d);
    for (const e of name === 'Edit' ? [i] : (i.edits || [])) diffLines(e.old_string, e.new_string, d);
  } else if (name === 'Write') { d.classList.add('diff'); h('div', 'diffhead', i.file_path || '', d); diffLines('', String(i.content || '').split('\n').slice(0, 60).join('\n'), d); }
  else if (name === 'Bash') { h('pre', null, '$ ' + (i.command || ''), d); }
  else if (name !== 'Read') { h('pre', null, json(i), d); }
  if (result != null && name !== 'Edit' && name !== 'MultiEdit' && name !== 'Write') { h('div', 'lbl', isErr ? 'Error' : 'Result', d); h('pre', null, String(result).slice(0, 6000), d); }
}
function toolRow(id, name, input, into) {
  if (name === 'TodoWrite') return todoUpdate(id, input);
  const host = into || turnBody(), row = h('details', 'tool', null, host), sm = h('summary', null, null, row);
  const ic = h('span', 'ico', null, sm); ic.append(svg(ICON[name] || 'spark'));
  const [verb, target] = summary(name, input).split('|');
  h('span', 'verb', verb, sm); const tg = h('span', 'target', target, sm);
  if (['Read', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit'].includes(name)) { tg.classList.add('link'); tg.title = 'Show in folder'; tg.onclick = (e) => { e.preventDefault(); e.stopPropagation(); fleetChat.openPath(tg.textContent); }; }
  const st = h('span', 'state', null, sm); h('span', 'spin', null, st); sm.append(svg('chev', 'chev'));
  h('div', 'detail', null, row); fillDetail(row, name, input);
  const isAgent = name === 'Task' || name === 'Agent';
  const subs = isAgent ? h('div', 'subs', null, row) : null;
  if (isAgent) { const vb = h('button', 'btn sm', 'View', sm); vb.type = 'button'; vb.onclick = (e) => { e.preventDefault(); e.stopPropagation(); agentDialog(id); }; }
  tools[id] = { row, name, input, st, sm, subs }; bottom(); return tools[id];
}
function toolInput(id, input) {
  const t = tools[id]; if (!t || !input) return; t.input = input;
  const [verb, target] = summary(t.name, input).split('|'); t.sm.querySelector('.target').textContent = target; fillDetail(t.row, t.name, input);
  if (t.name === 'Edit' || t.name === 'MultiEdit') t.row.open = true;
}
function toolResult(id, content, isErr) {
  const t = tools[id]; if (!t) return;
  const text = typeof content === 'string' ? content : (content || []).map((x) => x.text || '').join('\n');
  t.st.replaceChildren();
  if (isErr) { t.row.classList.add('err'); t.st.append('failed'); } else {
    t.st.append(svg('check')); const n = text ? text.split('\n').length : 0;
    if (t.name === 'Read' && n) t.st.append(n + ' lines'); else if (t.name === 'Edit' || t.name === 'MultiEdit') { const i = t.input || {}, a = editLines(i, 'new_string'), d = editLines(i, 'old_string'); t.st.replaceChildren(h('span', 'plus', '+' + a), h('span', 'minus', '−' + d)); }
  }
  fillDetail(t.row, t.name, t.input, text, isErr);
}
// The subagent's window: it stays live while the agent works (steps and answer appear as they arrive), shows its state, and closes on Esc or a click outside.
function agentDialog(id) {
  const t = tools[id]; if (!t) return;
  const dlg = document.createElement('dialog'); dlg.className = 'agent-dlg'; document.body.append(dlg);
  const head = h('div', 'ad-head', null, dlg), ttl = h('div', 'ad-title', null, head), badge = h('span', 'ad-badge', null, head);
  const xb = h('button', 'ad-x', null, head); xb.type = 'button'; xb.setAttribute('aria-label', 'Close'); xb.append(svg('x')); xb.onclick = () => dlg.close();
  const main = h('div', 'ad-main', null, dlg);
  const sec = (label, extra) => { const w = h('section', 'ad-sec', null, main); const l = h('div', 'ad-lbl', label, w); if (extra) l.append(extra); return w; };
  const promptW = sec('Task given to it'), stepsCount = h('span', 'ad-count'), stepsW = sec('What it did', stepsCount), ansW = sec('Its answer');
  const promptBox = h('div', 'ad-prompt', null, promptW), body = h('div', 'agent-body', null, stepsW), ansBox = h('div', 'ad-answer md', null, ansW);
  const cp = h('button', 'mini', 'Copy', promptW.firstChild); cp.type = 'button'; cp.onclick = () => { navigator.clipboard.writeText(String((t.input || {}).prompt || '')); cp.textContent = 'Copied'; setTimeout(() => (cp.textContent = 'Copy'), 1200); };
  const answerText = () => { const r = t.row.querySelector('.detail pre:last-of-type'); return r && t.row.querySelector('.detail .lbl') && !t.st.querySelector('.spin') ? r.textContent.trim() : ''; };
  let shown = '', last = 0;
  const paint = () => {
    const i = t.input || {}, running = !!t.st.querySelector('.spin'), failed = t.row.classList.contains('err');
    ttl.replaceChildren(svg('spark'), h('b', null, i.subagent_type || 'Agent'), h('span', null, i.description || ''));
    badge.className = 'ad-badge ' + (running ? 'run' : failed ? 'bad' : 'ok'); badge.replaceChildren(...(running ? [h('span', 'spin')] : []), running ? 'Working' : failed ? 'Failed' : 'Done');
    const p = String(i.prompt || ''); if (p !== shown) { shown = p; promptBox.replaceChildren(); if (p) window.renderMarkdown(p, promptBox); else h('div', 'kv', 'Still being written…', promptBox); }
    const n = t.subs ? t.subs.children.length : 0;
    if (n !== last) { last = n; const near = body.scrollHeight - body.scrollTop - body.clientHeight < 40; body.replaceChildren(); for (const c of t.subs.children) body.append(c.cloneNode(true)); if (near) body.scrollTop = body.scrollHeight; }
    if (!n) { body.replaceChildren(); h('div', 'kv', running ? 'Waiting for its first step…' : 'It made no tool calls.', body); }
    stepsCount.textContent = n ? n + (n === 1 ? ' step' : ' steps') : '';
    const ans = answerText(); ansW.style.display = ans ? '' : 'none'; if (ans && ans !== ansBox.dataset.t) { ansBox.dataset.t = ans; ansBox.replaceChildren(); window.renderMarkdown(ans, ansBox); }
  };
  paint();
  const mo = new MutationObserver(() => { if (!dlg.__raf) dlg.__raf = requestAnimationFrame(() => { dlg.__raf = 0; paint(); }); });
  mo.observe(t.row, { childList: true, subtree: true, attributes: true, characterData: true });
  dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
  dlg.addEventListener('close', () => { mo.disconnect(); dlg.remove(); });
  dlg.showModal();
}
function todoUpdate(id, input) {
  const items = (input && input.todos) || [];
  if (!todoCard || !todoCard.isConnected) { todoCard = h('div', 'todo', null, turnBody()); }
  todoCard.replaceChildren(); const done = items.filter((x) => x.status === 'completed').length;
  const hd = h('h5', null, null, todoCard); h('span', null, 'Plan', hd); h('span', null, done + ' of ' + items.length, hd);
  for (const x of items) {
    const r = h('div', 'row' + (x.status === 'completed' ? ' done' : x.status === 'in_progress' ? ' now' : ''), null, todoCard), c = h('span', 'chk', null, r);
    if (x.status === 'completed') c.append(svg('check')); else if (x.status === 'in_progress') h('span', 'spin', null, c);
    r.append(x.status === 'in_progress' && x.activeForm ? x.activeForm : x.content);
  }
  bottom(); return null;
}

// ---------- messages from the engine ----------
function onBlock(b, m, fromHistory) {
  const par = m.parent_tool_use_id && tools[m.parent_tool_use_id] && tools[m.parent_tool_use_id].subs;
  if (par) {
    if (b.type === 'tool_use') { if (tools[b.id]) toolInput(b.id, b.input); else toolRow(b.id, b.name, b.input, par); }
    else if (b.type === 'tool_result') toolResult(b.tool_use_id, b.content, b.is_error);
    else if (b.type === 'text' && m.type === 'assistant' && b.text) { const e = h('div', 'md sub-text', null, par); window.renderMarkdown(b.text, e); }
    return;
  }
  if (b.type === 'text' && m.type === 'assistant') { if (!streamed.has(m.message.id)) textBlock(b.text); }
  else if (b.type === 'thinking') { if (!streamed.has(m.message.id)) { const t = thinkBlock(b.thinking); t.btn.lastChild.textContent = 'Thought'; } }
  else if (b.type === 'tool_use') { if (tools[b.id]) toolInput(b.id, b.input); else toolRow(b.id, b.name, b.input); }
  else if (b.type === 'tool_result') toolResult(b.tool_use_id, b.content, b.is_error);
  else if (b.type === 'text' && m.type === 'user' && fromHistory) { const t = cleanUserText(b.text); if (t) userBlock(t, []); }
}
// background shells, monitors and subagents: the CLI reports the full live set on every change
let bgTasks = [];
const BG_KIND = { local_bash: 'Shell', monitor: 'Monitor', local_agent: 'Subagent', remote_agent: 'Subagent', local_workflow: 'Workflow' };
function paintBg() {
  const live = bgTasks.filter((t) => !t.ambient), c = $('bgChip');
  c.style.display = live.length || busy ? '' : 'none'; $('bgText').textContent = live.length ? 'Background · ' + live.length : 'Background';
  if ($('pop').dataset.for === 'bgChip') { const on = $('pop').classList.contains('show'); if (on) { closePop(); openBg(); } }
}
// the tool row (in the chat) that started a background task, matched by its description
function toolForTask(t) {
  const want = String(t.description || '').trim(), agent = t.task_type === 'local_agent' || t.task_type === 'remote_agent'; let hit = null;
  for (const id in tools) {
    const x = tools[id], i = x.input || {}, isA = x.name === 'Agent' || x.name === 'Task';
    if (agent !== isA || (!agent && x.name !== 'Bash' && x.name !== 'Monitor')) continue;
    if (String(i.description || '').trim() === want || String(i.command || '').trim() === want || (want && String(i.command || '').startsWith(want.replace(/…$/, '')))) hit = id;
  }
  return hit;
}
// a background shell or monitor: its command and a live tail of what it prints
function shellDialog(t) {
  const dlg = document.createElement('dialog'); dlg.className = 'agent-dlg'; document.body.append(dlg);
  const head = h('div', 'ad-head', null, dlg), ttl = h('div', 'ad-title', null, head), badge = h('span', 'ad-badge run', null, head);
  const xb = h('button', 'ad-x', null, head); xb.type = 'button'; xb.setAttribute('aria-label', 'Close'); xb.append(svg('x')); xb.onclick = () => dlg.close();
  ttl.append(svg('spark'), h('b', null, BG_KIND[t.task_type] || 'Task'), h('span', null, t.description || t.task_id));
  const main = h('div', 'ad-main', null, dlg), w = h('section', 'ad-sec', null, main); h('div', 'ad-lbl', 'Output (last part)', w);
  const out = h('pre', 'ad-out', null, w); const ti = tools[toolForTask(t)]; if (ti && ti.input && ti.input.command) h('div', 'ad-cmd', '$ ' + ti.input.command, main);
  main.insertBefore(w, null);
  let alive = true;
  const poll = async () => {
    if (!alive) return;
    const r = await fleetChat.taskOutput(t.task_id), running = bgTasks.some((x) => x.task_id === t.task_id);
    const near = out.scrollHeight - out.scrollTop - out.clientHeight < 40; out.textContent = (r && r.output) || (running ? 'No output yet…' : (r && r.error) || 'No output.'); if (near) out.scrollTop = out.scrollHeight;
    badge.className = 'ad-badge ' + (running ? 'run' : 'ok'); badge.replaceChildren(...(running ? [h('span', 'spin')] : []), running ? 'Running' : 'Finished');
    if (alive) setTimeout(poll, running ? 1500 : 8000);
  };
  poll();
  dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
  dlg.addEventListener('close', () => { alive = false; dlg.remove(); });
  dlg.showModal();
}
function openTask(t) { const id = toolForTask(t); if (id && (t.task_type === 'local_agent' || t.task_type === 'remote_agent')) agentDialog(id); else shellDialog(t); }
function runInBackground() { if (busy) { fleetChat.background(); const c = $('bgChip'); c.classList.add('flash'); setTimeout(() => c.classList.remove('flash'), 900); } }
document.addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'b') { e.preventDefault(); runInBackground(); } });
function openBg() {
  pop($('bgChip'), (p) => {
    const live = bgTasks.filter((t) => !t.ambient);
    if (busy) { const it = h('div', 'it', null, p); it.tabIndex = 0; h('b', null, 'Run in background', it).append(h('kbd', null, 'Ctrl+B')); h('span', null, 'Move the running command or subagent to the background and keep chatting', it); it.onclick = () => { closePop(); runInBackground(); }; }
    if (!live.length) { h('div', 'kv', 'Nothing running in the background', p).style.color = 'var(--faint)'; return; }
    for (const t of live) {
      const it = h('div', 'it', null, p); it.title = 'Click to see what it is doing'; h('b', null, (BG_KIND[t.task_type] || t.task_type || 'Task') + (t.subagent_type ? ' · ' + t.subagent_type : ''), it); h('span', null, t.description || t.task_id, it);
      it.onclick = () => { closePop(); openTask(t); };
      const x = h('button', 'mini', 'Stop', it); x.type = 'button'; x.onclick = (e) => { e.stopPropagation(); fleetChat.stopTask(t.task_id); x.disabled = true; x.textContent = 'Stopping'; };
    }
  });
}
$('bgChip').onclick = openBg;
function onMessage(m, fromHistory) {
  if (m.type === 'system' && m.subtype === 'background_tasks_changed') { if (!fromHistory) { bgTasks = m.tasks || []; paintBg(); } return; }
  if (m.type === 'stream_event') { if (m.parent_tool_use_id) return null; return onStream(m.event); } // a subagent's pieces arrive whole, so its stream never mixes with the main one
  if (m.type === 'assistant' || m.type === 'user') {
    const c = m.message && m.message.content;
    if (typeof c === 'string') { if (m.type === 'user' && fromHistory) { const t = cleanUserText(c); if (t) userBlock(t, []); } return; }
    for (const b of c || []) onBlock(b, m, fromHistory);
    if (m.type === 'user' && !(c || []).some((b) => b.type === 'tool_result')) turn = null;
  } else if (m.type === 'result') {
    setBusy(false); turn = null; live = {};
    if (m.is_error) h('div', 'msg-err', (m.errors && m.errors.join('\n')) || m.result || 'The turn failed.', log);
    loadSessions(); paintContext();
  }
}
function onStream(ev) {
  if (ev.type === 'message_start') { live = {}; streamed.add(ev.message.id); }
  else if (ev.type === 'content_block_start') {
    const cb = ev.content_block;
    working(cb.type === 'thinking' ? 'Thinking' : cb.type === 'tool_use' ? 'Running ' + cb.name.replace(/^mcp__/, '').replace(/__/g, ' › ') : 'Writing');
    if (cb.type === 'text') live[ev.index] = { type: 'text', text: '', el: h('div', 'md', null, turnBody()) };
    else if (cb.type === 'thinking') live[ev.index] = { type: 'thinking', t: thinkBlock('') };
    else if (cb.type === 'tool_use') { toolRow(cb.id, cb.name, {}); live[ev.index] = { type: 'tool', id: cb.id, json: '' }; }
  } else if (ev.type === 'content_block_delta') {
    const l = live[ev.index]; if (!l) return; const d = ev.delta;
    if (d.type === 'text_delta') { l.text += d.text; if (!l.raf) l.raf = requestAnimationFrame(() => { l.raf = 0; window.renderMarkdown(l.text, l.el); bottom(); }); }
    else if (d.type === 'thinking_delta') { l.t.body.textContent += d.thinking; bottom(); }
    else if (d.type === 'input_json_delta') l.json += d.partial_json;
  } else if (ev.type === 'content_block_stop') {
    const l = live[ev.index]; if (!l) return;
    if (l.type === 'text') { window.renderMarkdown(l.text, l.el); copyable(l.el, () => l.text); }
    else if (l.type === 'thinking') l.t.btn.lastChild.textContent = 'Thought for ' + Math.max(1, Math.round((Date.now() - l.t.started) / 1000)) + ' seconds';
    else if (l.type === 'tool') { try { toolInput(l.id, JSON.parse(l.json || '{}')); } catch { /* the final message carries the input */ } if (tools[l.id] && tools[l.id].name === 'TodoWrite') { try { todoUpdate(l.id, JSON.parse(l.json)); } catch { /* same */ } } }
    bottom();
  }
}

async function rewind(uuid, btn) {
  const d = await fleetChat.rewind({ uuid, dry: true });
  if (!d || !d.canRewind) { h('div', 'note', 'Cannot rewind: ' + ((d && d.error) || 'no checkpoint for that message'), log); return; }
  const n = d.filesChanged ? d.filesChanged.length : 0;
  if (!confirm('Restore ' + n + ' file(s) to how they were before this message? Your chat stays as it is.')) return;
  const r = await fleetChat.rewind({ uuid, dry: false }); btn.textContent = r && r.canRewind ? 'Rewound' : 'Failed'; h('div', 'note', r && r.canRewind ? 'Files restored to before that message.' : 'Rewind failed: ' + ((r && r.error) || ''), log); bottom();
}

// ---------- permissions ----------
function permission(d) {
  clearEmpty(); const c = h('div', 'perm', null, log); c.setAttribute('role', 'alertdialog'); c.dataset.id = d.id;
  const hd = h('div', 'ph', null, c); hd.append(svg('shield'), d.subagent ? 'A subagent needs your answer' : (d.title || (d.displayName + ' needs your permission')));
  if (d.reason) h('div', 'why', d.reason, c);
  const done = (label) => { c.classList.add('done'); h('div', 'res', label, c); };
  const respond = (allow, always, input) => { fleetChat.answer({ id: d.id, allow, always, input }); done(allow ? (always ? 'Allowed, and remembered' : 'Allowed') : 'Denied'); turn = null; };
  const acts = h('div', 'acts');
  if (d.toolName === 'AskUserQuestion') { questions(c, d, respond); return; }
  if (d.toolName === 'ExitPlanMode') { const p = h('div', 'md', null, c); p.style.padding = '8px 14px'; window.renderMarkdown(String((d.input && d.input.plan) || ''), p); }
  else if (['Edit', 'MultiEdit', 'Write'].includes(d.toolName)) { const df = h('div', 'detail diff', null, c); h('div', 'diffhead', (d.input && d.input.file_path) || '', df); if (d.toolName === 'Write') diffLines('', String(d.input.content || '').split('\n').slice(0, 80).join('\n'), df); else for (const e of d.toolName === 'Edit' ? [d.input] : d.input.edits || []) diffLines(e.old_string, e.new_string, df); }
  else { h('pre', null, d.blockedPath ? d.blockedPath + '\n' + (d.input.command || json(d.input)) : (d.input.command || d.input.file_path || json(d.input)), c); }
  c.append(acts);
  const mk = (label, cls, fn, kbd) => { const b = h('button', 'btn ' + cls, null, acts); b.type = 'button'; b.append(label); if (kbd) h('kbd', null, kbd, b); b.onclick = fn; return b; };
  const allow = mk('Allow', 'primary', () => respond(true, false), 'Enter');
  if (d.toolName !== 'ExitPlanMode') mk('Always allow', '', () => respond(true, true));
  mk('Deny', 'danger', () => respond(false, false), 'Esc');
  c.addEventListener('keydown', (e) => { if (e.key === 'Escape') respond(false, false); });
  allow.focus(); bottom();
}
function questions(c, d, respond) {
  const qs = (d.input && d.input.questions) || [], getters = [];
  qs.forEach((q, qi) => {
    const multi = !!q.multiSelect, group = 'q' + d.id + '_' + qi;
    const wrap = h('div', 'qwrap', null, c); h('div', 'qtitle', q.question, wrap); h('small', 'qhint', multi ? 'Pick one or more, or add your own' : 'Pick one, or write your own', wrap);
    const list = h('div', 'qlist', null, wrap), boxes = [];
    const opt = (label, desc) => {
      const l = h('label', 'qopt', null, list), i = document.createElement('input'); i.type = multi ? 'checkbox' : 'radio'; i.name = group; l.append(i);
      const t = h('span', null, null, l); h('b', null, label, t); if (desc) h('small', null, desc, t);
      return i;
    };
    for (const o of q.options || []) { const i = opt(o.label, o.description); boxes.push([i, o.label]); }
    const oi = opt('Other', ''), ot = document.createElement('input'); ot.type = 'text'; ot.className = 'qother'; ot.placeholder = multi ? 'Add your own answer...' : 'Type your own answer...'; oi.parentElement.append(ot);
    ot.addEventListener('input', () => { if (ot.value && !oi.checked) oi.checked = true; });
    ot.addEventListener('focus', () => { if (!multi) oi.checked = true; });
    getters.push(() => {
      const v = boxes.filter(([i]) => i.checked).map(([, l]) => l); const x = ot.value.trim(); if (oi.checked && x) v.push(x);
      wrap.classList.toggle('missing', !v.length); return [q.question, v.join(', ')];
    });
  });
  const acts = h('div', 'acts', null, c), go = h('button', 'btn primary', 'Send answers', acts); go.type = 'button';
  const skip = h('button', 'btn danger', 'Skip', acts); skip.type = 'button'; skip.onclick = () => respond(false, false); // otherwise a question could only be left by interrupting the turn
  c.addEventListener('keydown', (e) => { if (e.key === 'Escape') respond(false, false); });
  go.onclick = () => {
    const answers = {}; let ok = true;
    for (const g of getters) { const [k, v] = g(); if (!v) ok = false; answers[k] = v; }
    if (!ok) return;
    respond(true, false, { questions: qs, answers });
  };
}

// ---------- composer ----------
function chips() {
  $('chips').replaceChildren(...files.map((f, i) => { const c = h('span', 'chip'); c.append(svg('file'), base(f)); c.firstChild.style.width = '13px'; const x = h('button', null, null, c); x.type = 'button'; x.setAttribute('aria-label', 'Remove ' + base(f)); x.append(svg('x')); x.firstChild.style.width = '12px'; x.onclick = () => { files.splice(i, 1); chips(); }; return c; }));
  $('chips').style.display = files.length ? 'flex' : 'none';
}
const hist = []; let histAt = -1;
async function send() {
  const text = box.value.trim();
  if (busy && !text && !files.length) { fleetChat.interrupt(); return; }
  if (!text && !files.length) return;
  if (text && hist[0] !== text) hist.unshift(text); histAt = -1;
  closeMenu(); box.value = ''; grow(); const f = files; files = []; chips();
  if (text === '/login') { claudeSignIn(); return; }
  if (text === '/clear') { await newChat(); return; }
  if (text === '/model') { openModels(); return; }
  if (text === '/mode') { openModes(); return; }
  if (text === '/usage' || text === '/context') { $('ctxChip').click(); return; }
  const wasBusy = busy; stick = true; setBusy(true);
  try { await fleetChat.say({ text, files: f }); } catch (e) { setBusy(wasBusy); h('div', 'msg-err', String((e && e.message) || e), log); bottom(); }
}
function resetView() { bgTasks = []; streamed = new Set(); tools = {}; live = {}; todoCard = null; turn = null; setBusy(false); empty(); }
async function newChat() { await fleetChat.newChat(); resetView(); loadSessions(); }
function grow() { box.style.height = 'auto'; box.style.height = Math.min(box.scrollHeight, 200) + 'px'; }
function closeMenu() { $('menu').classList.remove('show'); }
function menuItems() { return [...$('menu').querySelectorAll('.it')]; }
function pick(it) { if (it.dataset.file) return pickFile(it); box.value = '/' + it.dataset.name + ' '; closeMenu(); box.focus(); grow(); }
function openMenu(q) {
  const all = [{ name: 'clear', description: 'Start a fresh chat', kind: 'Commands' }, { name: 'login', description: 'Sign in to Claude, with a code if needed', kind: 'Commands' }, { name: 'model', description: 'Pick the model', kind: 'Commands' }, { name: 'mode', description: 'Manual, Auto-edit, Auto, Plan or Allow all', kind: 'Commands' }, { name: 'usage', description: 'Context, cost and plan limits', kind: 'Commands' }, ...cmds.map((c) => ({ ...c, kind: c.name.includes(':') || c.description.length ? 'Skills' : 'Commands' }))];
  const list = all.filter((c) => c.name.toLowerCase().includes(q.toLowerCase())).slice(0, 40), m = $('menu'); m.replaceChildren();
  if (!list.length) { closeMenu(); return; }
  let last = ''; menuIdx = 0;
  for (const c of list) {
    if (c.kind !== last) { h('div', 'sec', c.kind, m); last = c.kind; }
    const it = h('div', 'it' + (m.querySelector('.it') ? '' : ' on'), null, m); it.dataset.name = c.name; it.setAttribute('role', 'option');
    h('b', null, '/' + c.name, it); h('span', null, (c.description || '').slice(0, 80), it); it.onmousedown = (e) => { e.preventDefault(); pick(it); };
  }
  m.classList.add('show');
}
let mentionReq = 0;
async function openMentions(q) {
  const req = ++mentionReq, list = (await fleetChat.files(q)) || []; if (req !== mentionReq) return;
  const m = $('menu'); m.replaceChildren(); if (!list.length) { closeMenu(); return; } menuIdx = 0; h('div', 'sec', 'Files', m);
  for (const f of list) { const it = h('div', 'it' + (m.querySelector('.it') ? '' : ' on'), null, m); it.dataset.file = f; it.setAttribute('role', 'option'); h('b', null, f.split('/').pop(), it); h('span', null, f, it); it.onmousedown = (e) => { e.preventDefault(); pickFile(it); }; }
  m.classList.add('show');
}
function pickFile(it) { const pos = box.selectionStart, before = box.value.slice(0, pos).replace(/@(\S*)$/, '@' + it.dataset.file + ' '); box.value = before + box.value.slice(pos); closeMenu(); box.focus(); box.selectionStart = box.selectionEnd = before.length; grow(); }
box.addEventListener('input', () => {
  grow(); const m = /^\/(\S*)$/.exec(box.value); if (m) { openMenu(m[1]); return; }
  const at = /@(\S*)$/.exec(box.value.slice(0, box.selectionStart)); if (at) openMentions(at[1]); else closeMenu();
});
box.addEventListener('keydown', (e) => {
  const open = $('menu').classList.contains('show'), items = menuItems();
  if (open && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); items[menuIdx].classList.remove('on'); menuIdx = (menuIdx + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length; items[menuIdx].classList.add('on'); items[menuIdx].scrollIntoView({ block: 'nearest' }); return; }
  if (open && (e.key === 'Tab' || e.key === 'Enter')) { e.preventDefault(); pick(items[menuIdx]); return; }
  if (e.key === 'Escape') { if (open) closeMenu(); else if (busy) fleetChat.interrupt(); return; }
  if (e.key === 'ArrowUp' && !box.value.includes('\n') && box.selectionStart === 0 && histAt + 1 < hist.length) { e.preventDefault(); box.value = hist[++histAt]; grow(); return; }
  if (e.key === 'ArrowDown' && histAt >= 0 && box.selectionStart === box.value.length) { e.preventDefault(); box.value = histAt > 0 ? hist[--histAt] : ((histAt = -1), ''); grow(); return; }
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});
$('go').onclick = send;
function readFile(f) { return new Promise((res) => { const r = new FileReader(); r.onload = () => res({ name: f.name, type: f.type, data: String(r.result).split(',')[1] || '' }); r.readAsDataURL(f); }); }
async function addFiles(list) { for (const f of list) { if (fleetChat.web) { if (f.size <= 8 * 1024 * 1024) files.push(await readFile(f)); } else { let p = ''; try { p = fleetChat.pathOf(f); } catch { /* not a file on disk */ } if (!p && f.size <= 25 * 1024 * 1024) { const r = await readFile(f); p = await fleetChat.saveClip(r); } if (p) files.push(p); } } chips(); }
$('attach').onclick = async () => { if (fleetChat.web) { $('fileIn').click(); return; } files.push(...((await fleetChat.pickFiles()) || [])); chips(); };
$('fileIn').onchange = () => { addFiles($('fileIn').files); $('fileIn').value = ''; };
box.addEventListener('paste', (e) => { const fl = [...e.clipboardData.items].filter((it) => it.kind === 'file').map((it) => it.getAsFile()); if (fl.length) { e.preventDefault(); addFiles(fl); } });
for (const ev of ['dragover', 'dragenter']) addEventListener(ev, (e) => { e.preventDefault(); $('drop').classList.add('drop'); });
addEventListener('dragleave', (e) => { if (!e.relatedTarget) $('drop').classList.remove('drop'); });
addEventListener('drop', (e) => { e.preventDefault(); $('drop').classList.remove('drop'); addFiles(e.dataTransfer.files); });

// ---------- header and sidebar ----------
const MODES = [
  ['default', 'Manual', 'Asks before every change and command'],
  ['acceptEdits', 'Auto-edit', 'Edits files without asking; still asks for commands'],
  ['auto', 'Auto', 'Claude decides what is safe to run on its own'],
  ['plan', 'Plan', 'Reads and plans only; changes nothing'],
  ['bypassPermissions', 'Allow all', 'Never asks. Use only in a folder you trust'],
];
const MODELS = [['', 'Default model', 'What your Claude plan picks'], ['sonnet', 'Sonnet', 'Fast and capable for most work'], ['opus', 'Opus', 'Strongest, slower, uses the plan faster'], ['haiku', 'Haiku', 'Fastest and lightest']];
let curMode = 'default', curModel = '';
function pop(anchor, build) {
  const p = $('pop'); if (p.classList.contains('show') && p.dataset.for === anchor.id) { closePop(); return; }
  p.replaceChildren(); p.dataset.for = anchor.id; build(p); const r = anchor.getBoundingClientRect();
  p.classList.add('show'); p.style.left = Math.max(8, Math.min(r.left, innerWidth - p.offsetWidth - 8)) + 'px'; p.style.top = Math.max(8, r.top - p.offsetHeight - 8) + 'px';
  document.querySelectorAll('.chip2').forEach((c) => c.setAttribute('aria-expanded', String(c === anchor)));
}
function closePop() { $('pop').classList.remove('show'); delete $('pop').dataset.for; document.querySelectorAll('.chip2').forEach((c) => c.setAttribute('aria-expanded', 'false')); }
document.addEventListener('click', (e) => { if (!$('pop').contains(e.target) && !e.target.closest('.chip2')) closePop(); });
function choose(anchor, list, cur, apply) {
  pop(anchor, (p) => { for (const [id, name, desc] of list) { const it = h('div', 'it' + (id === cur ? ' cur' : ''), null, p); it.tabIndex = 0; h('b', null, name, it); h('span', null, desc, it); const go = () => { closePop(); apply(id); }; it.onclick = go; it.onkeydown = (ev) => { if (ev.key === 'Enter') go(); }; } });
}
// Switching mode or model while a turn is streaming is accepted by the SDK but only confirmed once that turn ends
// (its own 'state' broadcast arrives late), so the chip is painted right away instead of waiting for that echo.
const openModes = () => choose($('modeChip'), MODES, curMode, (m) => { curMode = m; const d = MODES.find((x) => x[0] === m) || MODES[0]; $('modeText').textContent = d[1]; $('modeChip').className = 'chip2 mode-' + m; fleetChat.setPermissionMode(m); });
const openModels = () => choose($('modelChip'), MODELS, curModel, (m) => { curModel = m; $('modelText').textContent = (MODELS.find((x) => x[0] === m) || MODELS[0])[1]; fleetChat.setModel(m); });
const THINK = [[null, 'Thinking: normal', 'Claude decides how much to think'], [0, 'Thinking: off', 'Fastest, no extended thinking'], [8000, 'Thinking: deeper', 'Up to 8k thinking tokens'], [31999, 'Thinking: maximum', 'Up to 32k thinking tokens, slower']];
let curThink = null;
$('thinkChip').onclick = () => choose($('thinkChip'), THINK.map(([v, n, d]) => [String(v), n, d]), String(curThink), (v) => { curThink = v === 'null' ? null : Number(v); $('thinkText').textContent = THINK.find((x) => String(x[0]) === v)[1]; fleetChat.thinking(curThink); });
$('modeChip').onclick = openModes; $('modelChip').onclick = openModels;
function paintState(s) {
  $('folderName').textContent = s.cwd; $('folder').title = s.cwd;
  curMode = s.permissionMode || 'default'; curModel = ['sonnet', 'opus', 'haiku'].find((x) => String(s.model || '').includes(x)) || '';
  const m = MODES.find((x) => x[0] === curMode) || MODES[0]; $('modeText').textContent = m[1]; $('modeChip').className = 'chip2 mode-' + curMode;
  $('modelText').textContent = (MODELS.find((x) => x[0] === curModel) || MODELS[0])[1];
}
async function paintContext() {
  const c = await fleetChat.context(); if (!c) return; $('ctxRing').style.setProperty('--p', c.pct); $('ctxRing').classList.toggle('hot', c.pct >= 85);
  $('ctxText').textContent = c.pct + '%'; $('ctxChip').title = 'Context: ' + c.used.toLocaleString() + ' of ' + c.max.toLocaleString() + ' tokens. Click for usage.';
}
$('ctxChip').onclick = async () => {
  const [c, u] = await Promise.all([fleetChat.context(), fleetChat.usage()]);
  pop($('ctxChip'), (p) => {
    h('div', 'sec', 'This chat', p);
    const row = (k, v) => { const r = h('div', 'row', null, p); r.append(k); h('b', null, v, r); };
    if (c) { row('Context used', c.used.toLocaleString() + ' / ' + c.max.toLocaleString() + ' (' + c.pct + '%)'); const b = h('div', 'bar', null, p); h('i', null, null, b).style.width = Math.min(100, c.pct) + '%'; }
    if (u && u.session) { row('Cost so far', '$' + (u.session.total_cost_usd || 0).toFixed(3)); row('Lines changed', '+' + (u.session.total_lines_added || 0) + ' / −' + (u.session.total_lines_removed || 0)); }
    if (u && u.rate_limits) { h('div', 'sec', 'Your Claude plan' + (u.subscription_type ? ' (' + u.subscription_type + ')' : ''), p); for (const [k, lab] of [['five_hour', '5-hour window'], ['seven_day', '7-day window']]) { const w = u.rate_limits[k]; if (w && w.utilization != null) { row(lab, Math.round(w.utilization) + '% used'); const b = h('div', 'bar', null, p); h('i', null, null, b).style.width = Math.min(100, w.utilization) + '%'; } } }
    if (!c && !u) h('div', 'row', 'Send a message first; usage appears once a chat is running.', p);
    const cp = h('div', 'it', null, p); h('b', null, 'Compact this chat', cp); h('span', null, 'Summarize it to free up context', cp); cp.onclick = () => { closePop(); box.value = '/compact'; send(); };
  });
};
box.addEventListener('keydown', (e) => { if (e.key === 'Tab' && e.shiftKey) { e.preventDefault(); const i = MODES.findIndex((x) => x[0] === curMode), m = MODES[(i + 1) % MODES.length]; curMode = m[0]; $('modeText').textContent = m[1]; $('modeChip').className = 'chip2 mode-' + m[0]; fleetChat.setPermissionMode(m[0]); } });
$('new').onclick = newChat;
$('dash').onclick = () => fleetChat.openDashboard();
$('folder').onclick = async (e) => {
  e.stopPropagation(); const m = $('folderMenu'); if (m.classList.contains('show')) { m.classList.remove('show'); return; }
  const f = await fleetChat.folders(), r = $('folder').getBoundingClientRect(); m.replaceChildren();
  m.style.top = r.bottom + 6 + 'px'; m.style.left = Math.max(8, r.left) + 'px';
  const row = (title, path, cur) => { const it = h('div', 'it' + (cur ? ' cur' : ''), null, m); it.setAttribute('role', 'menuitem'); it.tabIndex = 0; h('b', null, title, it); h('span', null, path, it); const go = async () => { m.classList.remove('show'); if (await fleetChat.setFolder(path)) newChat(); }; it.onclick = go; it.onkeydown = (ev) => { if (ev.key === 'Enter') go(); }; };
  if (!fleetChat.web) { const browse = h('div', 'it', null, m); h('b', null, 'Browse for a folder…', browse); browse.tabIndex = 0; browse.onclick = async () => { m.classList.remove('show'); if (await fleetChat.pickFolder()) newChat(); }; }
  h('div', 'sec', 'Fleet', m); row('Fleet folder', f.fleet, f.fleet === f.current);
  if (f.worktrees.length) { h('div', 'sec', 'Worker folders (one per ticket)', m); for (const w of f.worktrees) row(w.split(/[\\/]/).pop(), w, w === f.current); }
  if (f.recent.length) { h('div', 'sec', 'Recent', m); for (const w of f.recent) row(w.split(/[\\/]/).pop() || w, w, w === f.current); }
  m.classList.add('show');
};
document.addEventListener('click', (e) => { const m = $('folderMenu'); if (!m.contains(e.target)) m.classList.remove('show'); });

// the Claude account: always visible; without a sign-in the chat is locked and the chip is the way in
let claudeOk = true; const placeholder = box.placeholder;
async function claudeChip() {
  const s = (await fleetChat.claude()) || {}; claudeOk = !!s.loggedIn;
  $('claudeChip').classList.toggle('warn', !claudeOk); $('claudeDot').className = 'dot' + (claudeOk ? '' : ' off');
  $('claudeText').textContent = claudeOk ? (s.email || 'Claude') + (s.plan ? ' · ' + s.plan : '') : s.installed === false ? 'Install Claude Code' : 'Sign in to Claude';
  $('claudeChip').title = claudeOk ? 'Signed in to Claude' + (s.org ? ' (' + s.org + ')' : '') + '. Click to switch or add an account.' : 'Chat is locked until you sign in to Claude.';
  box.disabled = !claudeOk; $('go').disabled = !claudeOk && !busy; box.placeholder = claudeOk ? placeholder : 'Sign in to Claude to chat';
}
// sign-in: the browser does it on its own; if it cannot hand back, the code it shows is pasted into this card
let loginCard = null;
async function claudeSignIn() {
  if (fleetChat.web) return;
  if (loginCard && !loginCard.isConnected) loginCard = null;
  if (loginCard) { loginCard.querySelector('input').focus(); return; }
  $('claudeText').textContent = 'Finish in your browser…';
  const card = loginCard = h('div', 'login-card', null, log);
  h('b', null, 'Sign in to Claude', card);
  h('p', null, 'Finish in the browser window that opened. If it does not return here by itself, paste the authorization code it shows.', card);
  const row = h('form', 'login-row', null, card), inp = h('input', null, null, row), go = h('button', null, 'Submit', row);
  inp.placeholder = 'Authorization code'; inp.autocomplete = 'off'; inp.spellcheck = false; go.type = 'submit';
  const note = h('div', 'login-note', null, card);
  row.onsubmit = async (e) => { e.preventDefault(); const v = inp.value.trim(); if (!v) return; const sent = await fleetChat.claudeLoginCode(v); note.textContent = sent ? 'Code sent. Checking…' : 'The sign-in is no longer waiting. Click the account badge to start again.'; if (sent) inp.value = ''; };
  stick = true; bottom(); inp.focus();
  await fleetChat.claudeLogin(); card.remove(); loginCard = null; claudeChip();
}
// saved accounts: one click to switch, no browser. The chip opens the list; signing in with another account saves it too.
$('claudeChip').onclick = async (e) => {
  if (fleetChat.web) return;
  e.stopPropagation(); const m = $('acctMenu'); if (m.classList.contains('show')) { m.classList.remove('show'); return; }
  const r = $('claudeChip').getBoundingClientRect(); m.style.top = r.bottom + 6 + 'px'; m.style.left = Math.max(8, r.left) + 'px';
  const draw = async () => {
    const list = await fleetChat.accounts(); m.replaceChildren();
    const saved = Array.isArray(list) ? list : [];
    h('div', 'sec', 'Saved accounts', m);
    if (list && list.error) h('div', 'row', list.error, m);
    else if (!saved.length) h('div', 'row', 'None yet. Save the account you are signed in to, or sign in with another one.', m);
    for (const a of saved) {
      const it = h('div', 'it' + (a.current ? ' cur' : ''), null, m); it.tabIndex = 0; it.setAttribute('role', 'menuitem');
      h('b', null, a.email, it); h('span', null, (a.plan || 'Claude') + (a.org ? ' \u00B7 ' + a.org : '') + (a.current ? ' \u00B7 in use' : ''), it);
      const go = async () => { if (a.current) { m.classList.remove('show'); return; } m.classList.remove('show'); $('claudeText').textContent = 'Switching…'; const ok = await fleetChat.accountSwitch(a.id); await claudeChip(); if (ok === true) newChat(); };
      it.onclick = go; it.onkeydown = (ev) => { if (ev.key === 'Enter') go(); };
      const x = h('button', 'x', '\u00D7', it); x.type = 'button'; x.title = 'Forget this saved account'; x.setAttribute('aria-label', 'Forget ' + a.email);
      x.onclick = async (ev) => { ev.stopPropagation(); if (!confirm('Forget the saved account ' + a.email + '? You can sign in to it again later.')) return; await fleetChat.accountRemove(a.id); draw(); };
    }
    if (claudeOk && !saved.some((a) => a.current)) { const sv = h('div', 'it', null, m); h('b', null, 'Save the current account', sv); h('span', null, 'Keep it here to switch back with one click', sv); sv.onclick = async () => { await fleetChat.accountSave(); draw(); }; }
    const add = h('div', 'it', null, m); h('b', null, 'Sign in with another account\u2026', add); h('span', null, 'Opens the browser; the account is saved here afterwards', add);
    add.onclick = () => { m.classList.remove('show'); claudeSignIn(); };
  };
  await draw(); m.classList.add('show');
};
document.addEventListener('click', (e) => { const m = $('acctMenu'); if (!m.contains(e.target)) m.classList.remove('show'); });
claudeChip(); setInterval(claudeChip, 300000); addEventListener('focus', claudeChip);
function theme(t, mode) {
  const r = document.documentElement; if (t) { r.dataset.theme = t; $('theme').value = t; } if (mode) r.dataset.mode = mode;
  try { localStorage.setItem('chat.theme', r.dataset.theme); localStorage.setItem('chat.mode', r.dataset.mode); } catch { /* not saved */ }
}
$('theme').value = document.documentElement.dataset.theme;
$('theme').onchange = () => theme($('theme').value);
$('mode').onclick = () => theme(null, document.documentElement.dataset.mode === 'dark' ? 'light' : 'dark');
async function loadSessions() {
  const list = (await fleetChat.sessions()) || [], host = $('sessions'); host.replaceChildren();
  if (!list.length) { h('div', 'kv', 'none yet', host).style.color = 'var(--faint)'; return; }
  for (const s of list.slice(0, 15)) {
    const row = h('div', 'sess-row', null, host), b = h('button', 'sess', String(s.title).slice(0, 60), row); b.type = 'button'; if (s.live) { b.title = 'Still working in the background'; b.prepend('\u25CF '); } h('small', null, new Date(s.at).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }), b);
    b.onclick = async () => { await fleetChat.resume(s.id); h('div', 'note', 'Resumed. Your next message continues this chat.', log); stick = true; bottom(); };
    const ed = h('button', 'sess-act', '\u270E', row); ed.type = 'button'; ed.title = 'Rename'; ed.setAttribute('aria-label', 'Rename chat');
    ed.onclick = () => {
      const inp = document.createElement('input'); inp.className = 'sess-edit'; inp.value = String(s.title).slice(0, 120); row.replaceChildren(inp); inp.focus(); inp.select();
      let done = false; const fin = async (save) => { if (done) return; done = true; if (save && inp.value.trim() && inp.value.trim() !== s.title) await fleetChat.renameSession({ id: s.id, title: inp.value.trim() }); loadSessions(); };
      inp.onkeydown = (e) => { if (e.key === 'Enter') fin(true); else if (e.key === 'Escape') fin(false); }; inp.onblur = () => fin(true);
    };
    const del = h('button', 'sess-act danger', '\u2715', row); del.type = 'button'; del.title = 'Delete'; del.setAttribute('aria-label', 'Delete chat');
    del.onclick = async () => { if (!confirm('Delete this chat? It cannot be brought back.')) return; await fleetChat.deleteSession({ id: s.id }); loadSessions(); };
  }
}
function meta(d) {
  cmds = d.commands; const c = $('cmds'); c.replaceChildren();
  for (const x of cmds.slice(0, 60)) { const e = h('div', 'cmd', '/' + x.name, c); e.title = x.description; e.onclick = () => { box.value = '/' + x.name + ' '; box.focus(); }; }
  const m = $('mcp'); m.replaceChildren(); if (!d.mcp.length) h('div', 'kv', 'none configured', m).style.color = 'var(--faint)';
  for (const s of d.mcp) { const k = h('div', 'kv mcp-row', null, m); h('span', 'dot' + (s.status === 'connected' ? '' : ' off'), null, k); k.append(s.name); k.title = s.status + '. Click to turn ' + (s.status === 'disabled' ? 'on' : 'off'); k.onclick = () => fleetChat.mcpToggle({ name: s.name, on: s.status === 'disabled' }); }
}
function followDashboard(d) {
  const r = document.documentElement; r.classList.remove('pending'); r.dataset.theme = d.style; r.dataset.mode = d.mode;
  for (const [k, v] of Object.entries(d.tokens || {})) r.style.setProperty('--' + k, v);
  const rc = parseFloat((d.tokens || {})['r-control']); r.style.setProperty('--rk', Number.isFinite(rc) ? String(Math.min(1.6, rc / 6)) : '1');
  r.style.setProperty('--rpill', Number.isFinite(rc) && rc < 3 ? rc + 'px' : '999px');
  if ($('theme')) $('theme').value = d.style;
}
fleetChat.on((kind, d) => {
  if (kind === 'theme') followDashboard(d);
  else if (kind === 'user') { userBlock(d.text, d.files, d.uuid); setBusy(true); }
  else if (kind === 'queued') queuedBlock(d);
  else if (kind === 'queuedGone') dropQueued(d.uuid);
  else if (kind === 'reset') resetView();
  else if (kind === 'hist') onMessage(d, true);
  else if (kind === 'permissionDone') { const c = log.querySelector('.perm[data-id="' + d.id + '"]:not(.done)'); if (c) { c.classList.add('done'); h('div', 'res', 'Answered', c); } }
  else if (kind === 'message') onMessage(d); else if (kind === 'permission') permission(d); else if (kind === 'meta') meta(d);
  else if (kind === 'state') paintState(d); else if (kind === 'idle') setBusy(false);
  else if (kind === 'error') { setBusy(false); h('div', 'msg-err', String(d), log); bottom(); }
});
// a reload (Ctrl+R, the dashboard refreshing) starts a blank page: ask the engine for the shown chat again so a running one keeps showing
fleetChat.state().then((s) => { paintState(s); empty(); chips(); loadSessions(); box.focus(); if (s && (s.running || s.hasLog)) fleetChat.replay(); });
