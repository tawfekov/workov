// Workeve chat engine (main process). One live Claude session per chat window, on the Claude plan (the CLI's own login).
// It loads the user's settings, skills, slash commands, MCP servers and plugins the way Claude Code does, asks for every
// tool call through Allow/Deny cards, and talks to the page only over local IPC (nothing here is reachable from the tunnel).
'use strict';
const fs = require('node:fs');
const path = require('node:path');

let sdkPromise = null;
const defaultSdk = () => (sdkPromise ||= import('@anthropic-ai/claude-agent-sdk'));

// Sessions the fleet started itself (a worker, planner, designer or reviewer runs `claude -p`) are not chats. The entrypoint cannot tell them apart
// from a chat (the app's own chat records "sdk-cli" or "sdk-ts" too), but a fleet run always starts with its ticket prompt.
// The chat list of a project folder hides them; the list of a ticket worktree (a linked git worktree) shows them, so a ticket's agent sessions live there.
const FLEET_PROMPT = /^\s*(Review ticket\b|Write the ticket\b|Build ticket \d{3,}\b|Design the\b[^\n]*\bticket\b)|specs\/tickets\/\d{3,}-[^\s`]*[\s\S]{0,200}job\/briefs\//;
function fleetSession(dir, id) {
  try {
    const f = path.join(require('node:os').homedir(), '.claude', 'projects', path.resolve(dir).replace(/[^a-zA-Z0-9]/g, '-'), String(id) + '.jsonl');
    const fd = fs.openSync(f, 'r');
    try {
      const b = Buffer.alloc(65536), n = fs.readSync(fd, b, 0, b.length, 0);
      for (const line of b.toString('utf8', 0, n).split('\n')) {
        if (!line.includes('"type":"user"')) continue;
        let o; try { o = JSON.parse(line); } catch { continue; }
        if (o.isMeta) continue;
        const c = o.message && o.message.content;
        const t = typeof c === 'string' ? c : (Array.isArray(c) ? c.filter((x) => x && x.type === 'text').map((x) => x.text).join(' ') : '');
        return FLEET_PROMPT.test(t.slice(0, 600));
      }
      return false;
    } finally { fs.closeSync(fd); }
  } catch { return false; }
}
function linkedWorktree(dir) { try { return fs.statSync(path.join(dir, '.git')).isFile(); } catch { return false; } }

const IMAGE_TYPES = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp' };

// what the terminal turns on and an embedded session does not: the Artifact tools (CLAUDE_CODE_ARTIFACT), the Claude in Chrome browser tools (--chrome)
// and the link to the VS Code extension (--ide, connects only while an editor with the extension is open)
const TERMINAL_EXTRAS = () => ({ env: { ...process.env, CLAUDE_CODE_ARTIFACT: '1' }, extraArgs: { chrome: null, ide: null } });

function createEngine({ send: out, cwd, claudePath, sdk = defaultSdk, warmup = true }) {
  let state = { cwd, model: '', permissionMode: 'default', sessionId: '' };
  // A run is one live Claude session with its own query, queue and transcript. Only `cur` is shown; a run that is left while it is
  // still working (another chat opened, New chat) keeps going in `bg` and can be switched back to with everything it said meanwhile.
  const bg = new Set();
  const LOGGED = new Set(['user', 'message', 'permission', 'permissionDone', 'queued', 'queuedGone', 'error', 'idle', 'hist']);
  const newRun = () => ({ q: null, inbox: null, running: false, pending: new Map(), abort: null, turnActive: false, held: [], log: [], meta: null, sessionId: '', cwd: state.cwd, model: state.model, permissionMode: state.permissionMode });
  let cur = newRun(), seq = 0;
  const send = out;

  // everything a run says goes through here: kept in its transcript (so a reloaded page or a switched-back chat can replay it)
  // and shown only while the run is the visible one
  function emit(run, kind, data) {
    if (LOGGED.has(kind) && !(kind === 'message' && data && data.type === 'stream_event')) { run.log.push([kind, data]); if (run.log.length > 3000) run.log.splice(0, run.log.length - 2000); }
    if (run === cur) { send(kind, data); return; }
    if (kind === 'permission') send('bgPermission', { sessionId: run.sessionId, title: data.title || data.displayName || data.toolName });
    else if (kind === 'message' && data && data.type === 'result') send('bgDone', { sessionId: run.sessionId, error: !!data.is_error });
  }

  function queue() {
    const items = [], waiters = [];
    return {
      push(m) { const w = waiters.shift(); if (w) w({ value: m, done: false }); else items.push(m); },
      close() { while (waiters.length) waiters.shift()({ value: undefined, done: true }); items.push(null); },
      [Symbol.asyncIterator]() { return { next: () => (items.length ? Promise.resolve(items[0] === null ? { done: true } : { value: items.shift(), done: false }) : new Promise((r) => waiters.push(r))) }; },
    };
  }

  function content(text, files) {
    const blocks = [];
    const notes = [];
    for (const f of files || []) {
      const ext = path.extname(f).toLowerCase();
      if (IMAGE_TYPES[ext]) {
        try { blocks.push({ type: 'image', source: { type: 'base64', media_type: IMAGE_TYPES[ext], data: fs.readFileSync(f).toString('base64') } }); continue; } catch { /* falls through to a path note */ }
      }
      notes.push('@' + f);
    }
    blocks.push({ type: 'text', text: (notes.length ? notes.join(' ') + '\n' : '') + text });
    return blocks;
  }

  // Only Allow all is approved here without a card; a subagent's tools ask like the main agent's. Questions to the user are never auto-answered:
  // a subagent asking one pauses it (and so the main agent) until the user answers.
  async function canUseTool(run, toolName, input, opts) {
    const sub = !!(opts && opts.agentID);
    if (toolName !== 'AskUserQuestion' && run.permissionMode === 'bypassPermissions') {
      if (run === cur) send('autoallow', { toolName, subagent: sub, agentID: (opts && opts.agentID) || '' });
      return { behavior: 'allow', updatedInput: input };
    }
    const id = 'p' + ++seq;
    emit(run, 'permission', { id, toolName, input, subagent: sub, agentID: (opts && opts.agentID) || '', title: opts.title || '', displayName: opts.displayName || toolName, reason: opts.decisionReason || '', blockedPath: opts.blockedPath || '' });
    return new Promise((resolve) => {
      run.pending.set(id, { resolve, suggestions: opts.suggestions, input, tool: toolName });
      opts.signal.addEventListener('abort', () => { if (run.pending.delete(id)) emit(run, 'permissionDone', { id }); resolve({ behavior: 'deny', message: 'Cancelled' }); }, { once: true });
    });
  }

  function answer(id, allow, always, input) {
    const run = [cur, ...bg].find((r) => r.pending.has(id)); if (!run) return;
    const p = run.pending.get(id);
    run.pending.delete(id);
    p.resolve(allow ? { behavior: 'allow', updatedInput: input || p.input, ...(always && p.suggestions ? { updatedPermissions: p.suggestions } : {}) } : { behavior: 'deny', message: 'The user denied this.' });
    emit(run, 'permissionDone', { id });
  }

  async function pump(run, stream) {
    try {
      for await (const m of stream) {
        if (m.type === 'system' && m.subtype === 'init') {
          run.sessionId = m.session_id || run.sessionId; run.model = m.model || run.model;
          if (run === cur) { state.sessionId = run.sessionId; state.model = run.model; send('state', { ...state, tools: (m.tools || []).length }); }
          refreshMeta(run); refreshMetaSoon(run); // the servers are still connecting when a session starts: look again as they come up
        }
        if (m.type === 'system' && m.subtype === 'commands_changed') refreshMeta(run);
        emit(run, 'message', m);
        if (m.type === 'result') { run.turnActive = false; flushHeld(run); }
      }
    } catch (e) { emit(run, 'error', String((e && e.message) || e)); }
    for (const id of [...run.pending.keys()]) { run.pending.delete(id); emit(run, 'permissionDone', { id }); } // a run that ended leaves no question open
    run.running = false; run.q = null; run.turnActive = false; bg.delete(run); emit(run, 'idle', {});
  }

  function deliver(run, it) {
    run.turnActive = true;
    emit(run, 'user', { uuid: it.uuid, text: it.text, files: (it.files || []).map((f) => String(f).split(/[\/]/).pop()) });
    run.inbox.push({ type: 'user', uuid: it.uuid, message: { role: 'user', content: content(it.text, it.files) }, parent_tool_use_id: null });
  }
  function flushHeld(run) { if (run.held.length && run.running && run.inbox) deliver(run, run.held.shift()); }

  // MCP servers connect one after another after the session has started, so the first status list shows nearly all of them as off: ask again a few times
  function refreshMetaSoon(run) { for (const ms of [2500, 7000, 15000, 30000, 60000]) setTimeout(() => { if (run.q && run.running) refreshMeta(run); }, ms); }
  // The commands, skills and MCP servers are only known to a started session, and a session only starts with the first message, so a chat that has
  // just been opened showed an empty panel. A throwaway session with no message in it (it writes no chat) is started in the background and asked for them
  // a few times while the servers connect; the real session takes over as soon as it starts.
  let warm = null;
  async function warmMeta() {
    if (warm) { try { warm.ac.abort(); warm.inbox.close(); } catch { /* already gone */ } warm = null; }
    const dir = state.cwd; if (!dir) return;
    const w = warm = { ac: new AbortController(), inbox: queue() };
    try {
      const { query } = await sdk();
      const q = query({ prompt: w.inbox, options: { cwd: dir, abortController: w.ac, canUseTool: async () => ({ behavior: 'deny', message: '' }), permissionMode: 'default', settingSources: ['user', 'project', 'local'], systemPrompt: { type: 'preset', preset: 'claude_code' }, ...(claudePath ? { pathToClaudeCodeExecutable: claudePath } : {}), ...TERMINAL_EXTRAS() } });
      (async () => { try { for await (const m of q) { /* nothing is asked of it */ } } catch { /* stopped */ } })();
      for (const ms of [400, 2500, 5000, 8000, 15000, 30000]) {
        await new Promise((r) => setTimeout(r, ms));
        if (warm !== w || cur.running || state.cwd !== dir) return;
        try {
          const [commands, mcp] = await Promise.all([q.supportedCommands(), q.mcpServerStatus().catch(() => [])]);
          if (warm !== w || cur.running) return;
          cur.meta = { commands: commands.map((c) => ({ name: c.name, description: c.description })), mcp: mcp.map((x) => ({ name: x.name, status: x.status })) };
          send('meta', cur.meta);
          if (mcp.length && !mcp.some((x) => x.status === 'pending')) break;
        } catch { /* the next round asks again */ }
      }
    } catch { /* the panel fills at the first message, as it always did */ }
    finally { if (warm === w) warm = null; try { w.ac.abort(); w.inbox.close(); } catch { /* already gone */ } }
    // a chat page that was opened or attached after the data came (the workspace chat loads lazily) is handed it again
    for (const ms of [8000, 25000, 60000]) setTimeout(() => { if (!cur.running && cur.meta && state.cwd === dir) send('meta', cur.meta); }, ms);
  }

  async function refreshMeta(run) {
    try {
      const [commands, mcp] = await Promise.all([run.q.supportedCommands(), run.q.mcpServerStatus().catch(() => [])]);
      run.meta = { commands: commands.map((c) => ({ name: c.name, description: c.description })), mcp: mcp.map((s) => ({ name: s.name, status: s.status })) };
      if (run === cur) send('meta', run.meta);
    } catch { /* the meta panel stays as it was */ }
  }

  async function start(run, resume) {
    const { query } = await sdk();
    run.inbox = queue(); run.abort = new AbortController(); run.running = true;
    const options = {
      cwd: run.cwd, abortController: run.abort, canUseTool: (n, i, o) => canUseTool(run, n, i, o), allowDangerouslySkipPermissions: true, includePartialMessages: true, enableFileCheckpointing: true,
      // newer models send thinking blocks empty unless the summary is asked for, which left the Thought row with nothing to open
      thinking: { type: 'adaptive', display: 'summarized' },
      permissionMode: run.permissionMode, settingSources: ['user', 'project', 'local'], ...TERMINAL_EXTRAS(),
      systemPrompt: { type: 'preset', preset: 'claude_code' },
      ...(run.model ? { model: run.model } : {}), ...(resume ? { resume } : {}), ...(claudePath ? { pathToClaudeCodeExecutable: claudePath } : {}),
    };
    run.q = query({ prompt: run.inbox, options });
    pump(run, run.q);
  }

  // truly stop a run (its query ends, waiting cards are denied, queued messages are dropped)
  function abortRun(run) {
    try { if (run.abort) run.abort.abort(); if (run.inbox) run.inbox.close(); } catch { /* already closed */ }
    run.pending.forEach((p) => p.resolve({ behavior: 'deny', message: 'Cancelled' })); run.pending.clear();
    for (const x of run.held.splice(0)) emit(run, 'queuedGone', { uuid: x.uuid });
    run.turnActive = false; run.q = null; run.running = false; bg.delete(run);
  }
  // leave the visible run: one that is still working goes on in the background, an idle one is simply let go
  function detach() {
    cur.model = state.model; cur.permissionMode = state.permissionMode;
    if (cur.running) bg.add(cur);
    cur = newRun();
    state.sessionId = '';
  }
  function show(run) { // make a background run the visible one
    cur.model = state.model; cur.permissionMode = state.permissionMode;
    if (cur.running) bg.add(cur);
    bg.delete(run); cur = run;
    state.sessionId = run.sessionId; state.cwd = run.cwd; state.model = run.model; state.permissionMode = run.permissionMode;
  }

  if (warmup) setTimeout(() => { if (!cur.running && !cur.meta) warmMeta(); }, 1500);
  return {
    state: () => ({ ...state, running: cur.running, hasLog: cur.log.length > 0 }),
    // the page asks for this when it (re)loads: it gets the visible run's transcript again, so a reload never looks like a stop
    // `to` = the one page that asked (a reload of the Chat tab must not re-draw the Workspace chat, which shares this engine); no `to` = everyone (the phone link)
    replay(to) {
      const out = to ? (k, d) => { try { if (!to.isDestroyed()) to.send('chat:event', k, d); } catch { /* page gone */ } } : send;
      out('reset', {});
      for (const [k, d] of cur.log) out(k, d);
      out('state', { ...state, running: cur.running });
      if (cur.meta) out('meta', cur.meta);
      return true;
    },
    async say({ text, files }) {
      const run = cur;
      // starting takes a moment (the SDK loads first): a second send in that gap must wait for the same start, not start a second process that would stream every message twice
      if (!run.running) await (run.starting || (run.starting = start(run, state.sessionId || undefined).finally(() => { run.starting = null; })));
      const uuid = require('node:crypto').randomUUID();
      const it = { uuid, text, files: files || [] };
      if (run.turnActive) { run.held.push(it); emit(run, 'queued', { uuid, text, files: it.files.map((f) => String(f).split(/[\/]/).pop()) }); return uuid; }
      deliver(run, it);
      return uuid;
    },
    // drop a queued message before it is sent
    discard(uuid) { const i = cur.held.findIndex((x) => x.uuid === uuid); if (i < 0) return false; cur.held.splice(i, 1); emit(cur, 'queuedGone', { uuid }); return true; },
    // send a queued message into the running turn now instead of waiting for it to end
    sendNow(uuid) { const i = cur.held.findIndex((x) => x.uuid === uuid); if (i < 0 || !cur.running || !cur.inbox) return false; deliver(cur, cur.held.splice(i, 1)[0]); return true; },
    async rewind(uuid, dry) { if (!cur.q) return { canRewind: false, error: 'Start a chat first.' }; try { return await cur.q.rewindFiles(uuid, { dryRun: !!dry }); } catch (e) { return { canRewind: false, error: String((e && e.message) || e) }; } },
    async setThinking(tokens) { state.thinking = tokens; if (cur.q) await cur.q.setMaxThinkingTokens(tokens); },
    async toggleMcp(name, on) { if (cur.q) { await cur.q.toggleMcpServer(name, !!on); refreshMeta(cur); } },
    files(query) { return listFiles(state.cwd, String(query || '')); },
    answer,
    stopTask(id) { return cur.q ? cur.q.stopTask(String(id)).then(() => true, () => false) : false; },
    background() { return cur.q ? cur.q.backgroundTasks().catch(() => false) : false; },
    async taskOutput(id) { try { const r = await cur.q.request({ subtype: "get_task_output", task_id: String(id) }); const o = (r && (r.response || r)) || {}; return { output: String(o.output || ""), truncated: !!o.truncated }; } catch (e) { return { output: "", error: String((e && e.message) || e) }; } },
    interrupt() { if (cur.q) cur.q.interrupt().catch(() => {}); },
    async setModel(model) { state.model = model; cur.model = model; if (cur.q) await cur.q.setModel(model || undefined); send('state', { ...state }); },
    async setPermissionMode(mode) {
      const before = state.permissionMode;
      state.permissionMode = mode; cur.permissionMode = mode;
      try { if (cur.q) await cur.q.setPermissionMode(mode); } catch (e) { state.permissionMode = before; cur.permissionMode = before; send('state', { ...state }); send('error', 'Could not switch the permission mode: ' + String((e && e.message) || e)); return; }
      // cards that were waiting when Allow all went on are approved now (questions stay)
      if (mode === 'bypassPermissions') for (const [id, p] of [...cur.pending]) { if (p.tool === 'AskUserQuestion') continue; cur.pending.delete(id); p.resolve({ behavior: 'allow', updatedInput: p.input }); emit(cur, 'permissionDone', { id }); }
      send('state', { ...state });
    },
    // another folder or a new chat leaves the shown run as it is (a working one keeps working) and opens a fresh one
    async setCwd(dir) { detach(); state.cwd = dir; cur.cwd = dir; send('state', { ...state }); if (warmup) warmMeta(); },
    newChat() { const m = cur.meta; detach(); if (m && !cur.meta) { cur.meta = m; send('meta', m); } },
    // stop the shown run for good
    reset() { abortRun(cur); cur = newRun(); state.sessionId = ''; },
    async sessions() { const s = await sdk(); const live = new Set([cur, ...bg].filter((r) => r.running && r.sessionId).map((r) => r.sessionId)); const own = linkedWorktree(state.cwd) ? (x) => true : (x) => !fleetSession(state.cwd, x.sessionId); return (await s.listSessions({ dir: state.cwd, limit: 60, includeWorktrees: false })).filter(own).slice(0, 20).map((x) => ({ id: x.sessionId, title: x.summary || x.firstPrompt || x.sessionId, at: x.lastModified, live: live.has(x.sessionId) })); },
    async renameSession(id, title) { const s = await sdk(); await s.renameSession(String(id), String(title || '').slice(0, 120), { dir: state.cwd }); return true; },
    async deleteSession(id) {
      const s = await sdk(); await s.deleteSession(String(id), { dir: state.cwd });
      for (const r of [...bg]) if (r.sessionId === id) abortRun(r);
      if (state.sessionId === id) { abortRun(cur); cur = newRun(); state.sessionId = ''; }
      return true;
    },
    async resume(id) {
      const live = [...bg].find((r) => r.sessionId === id);
      if (live) { show(live); this.replay(); return { messages: [], live: true }; }
      if (cur.sessionId === id && (cur.running || cur.log.length)) { this.replay(); return { messages: [], live: true }; }
      detach(); cur.sessionId = id; state.sessionId = id; send('reset', {}); send('state', { ...state });
      try { const s = await sdk(); const messages = await s.getSessionMessages(id, { dir: state.cwd }); for (const m of messages) emit(cur, 'hist', m); return { messages }; } catch { return { messages: [] }; }
    },
    async context() { if (!cur.q) return null; try { const c = await cur.q.getContextUsage({ detail: 'summary' }); return { used: c.totalTokens, max: c.maxTokens, pct: Math.round(c.percentage) }; } catch { return null; } },
    async usage() {
      if (!cur.q) return null;
      try { const u = await cur.q.usage_EXPERIMENTAL_MAY_CHANGE_DO_NOT_RELY_ON_THIS_API_YET({ skipBehaviors: true }); return JSON.parse(JSON.stringify(u)); } catch { return null; }
    },
    async compact() { return this.say({ text: '/compact' }); },
    stopAll() { for (const r of [cur, ...bg]) abortRun(r); },
  };
}

// file names under the working folder for @-mentions; skips heavy folders, cached for a few seconds
let fileCache = { dir: '', at: 0, list: [] };
function listFiles(dir, q) {
  if (fileCache.dir !== dir || Date.now() - fileCache.at > 20000) {
    const out = [], skip = new Set(['node_modules', '.git', 'dist', 'dist-installer', '.angular', '.next', 'coverage', '__pycache__']);
    const walk = (d, depth) => { if (out.length > 6000 || depth > 6) return; let ents = []; try { ents = fs.readdirSync(d, { withFileTypes: true }); } catch { return; } for (const e of ents) { if (skip.has(e.name)) continue; const full = path.join(d, e.name); if (e.isDirectory()) walk(full, depth + 1); else out.push(path.relative(dir, full).split(path.sep).join('/')); } };
    walk(dir, 0); fileCache = { dir, at: Date.now(), list: out };
  }
  const k = q.toLowerCase();
  return fileCache.list.filter((f) => f.toLowerCase().includes(k)).sort((a, b) => a.length - b.length).slice(0, 30);
}

module.exports = { createEngine };
