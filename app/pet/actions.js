'use strict';
// What the pet can do in Workov. Looking around happens at once; everything that changes something goes through confirm() first, here and not in the
// prompt, so no text inside a ticket or a web page can make the pet change anything by itself.
const fs = require('node:fs');
const path = require('node:path');
const driver = require('./driver');
const PAGES = { board: 'kanban', projects: 'projects', workspace: 'workspace', chat: 'chat', providers: 'providers', telemetry: 'telemetry', ring: 'ring', graph: 'graph', ports: 'ports', audit: 'audit', office: 'office' };
const RUNNING = ['in-progress', 'delivering', 'specifying', 'designing'];
const MOVES = ['laugh', 'cry', 'flip', 'spin', 'jump', 'walk', 'left', 'right', 'left-bit', 'right-bit', 'center', 'whip'];
const one = (s, n = 120) => String(s || '').replace(/[\r\n|]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, n);

// ---------- files: archive, restore and new drafts (the board has no action for these) ----------
const boardFile = (root) => path.join(root, 'specs', 'tickets', 'BOARD.md');
const store = (home) => path.join(home, '.workov', 'history', 'pet-archive.json');
const readJson = (f, d) => { try { return JSON.parse(fs.readFileSync(f, 'utf8').replace(/^\uFEFF/, '')); } catch { return d; } };
const write = (f, s) => { fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f + '.pet.tmp', s); fs.renameSync(f + '.pet.tmp', f); };
const rowOf = (text, id) => text.split(/\r?\n/).find((l) => new RegExp(`^\\|\\s*${id}\\s*\\|`).test(l));
function insertRow(text, row) { const nl = text.includes('\r\n') ? '\r\n' : '\n', lines = text.split(/\r?\n/); let at = -1; lines.forEach((l, i) => { if (/^\|\s*(\d{3,}|-{3,}|:?-+:?)\s*\|/.test(l)) at = i; }); if (at < 0) throw new Error('The board file has no ticket table.'); lines.splice(at + 1, 0, row); return lines.join(nl); }
function archiveTicket(home, project, id) {
  const f = boardFile(project.root), text = fs.readFileSync(f, 'utf8'), row = rowOf(text, id); if (!row) throw new Error('The ticket is not on the board.');
  const a = readJson(store(home), []); a.push({ kind: 'ticket', project: project.name, root: project.root, id, row, at: new Date().toISOString() }); write(store(home), JSON.stringify(a, null, 1));
  const nl = text.includes('\r\n') ? '\r\n' : '\n'; write(f, text.split(/\r?\n/).filter((l) => l !== row).join(nl));
}
function restore(home, i) {
  const a = readJson(store(home), []), x = a[i]; if (!x) throw new Error('Nothing to restore.');
  if (x.kind === 'ticket') { const f = boardFile(x.root), t = fs.readFileSync(f, 'utf8'); if (rowOf(t, x.id)) throw new Error('Ticket ' + x.id + ' is already on the board.'); write(f, insertRow(t, x.row)); } else { const f = path.join(home, '.workov', 'fleets.json'), l = readJson(f, null); if (!Array.isArray(l)) throw new Error('The project list could not be read.'); if (!l.some((p) => p.name === x.entry.name)) l.push(x.entry); write(f, JSON.stringify(l, null, 2)); }
  a.splice(i, 1); write(store(home), JSON.stringify(a, null, 1)); return x;
}
function archiveProject(home, name) {
  const f = path.join(home, '.workov', 'fleets.json'), l = readJson(f, null), entry = Array.isArray(l) && l.find((p) => p.name === name); if (!entry) throw new Error('The project is not in the list.');
  const a = readJson(store(home), []); a.push({ kind: 'project', project: name, entry, at: new Date().toISOString() }); write(store(home), JSON.stringify(a, null, 1)); write(f, JSON.stringify(l.filter((p) => p !== entry), null, 2));
}
function draftTicket(root, title, what) {
  if (!title.trim()) throw new Error('Provide a ticket title.');
  if (!what.trim()) throw new Error('Provide a request for the planner.');
  // The number and board row must come from the same snapshot, even across two app processes.
  const lock = path.join(root, 'job', 'pico-draft.lock');
  fs.mkdirSync(path.dirname(lock), { recursive: true });
  try {
    fs.writeFileSync(lock, String(process.pid), { flag: 'wx' });
  } catch (e) {
    if (e.code === 'EEXIST') throw new Error('Another draft is being created in this project. Try again shortly.');
    throw e;
  }
  try {
    return publishDraft(root, title, what);
  } finally {
    fs.unlinkSync(lock);
  }
}
function publishDraft(root, title, what) {
  const dir = path.join(root, 'specs', 'tickets'), f = boardFile(root), text = fs.readFileSync(f, 'utf8');
  const briefs = path.join(root, 'job', 'briefs');
  const used = [...fs.readdirSync(dir), ...(fs.existsSync(briefs) ? fs.readdirSync(briefs) : []),
    ...text.split(/\r?\n/).filter((l) => /^\s*\|/.test(l)).map((l) => l.replace(/^\s*\|\s*/, ''))];
  const next = used.reduce((max, name) => Math.max(max, Number(/^(\d{3,})\b/.exec(name)?.[1] || 0)), 0) + 1;
  if (!Number.isSafeInteger(next)) throw new Error('The board contains an invalid ticket number.');
  const id = String(next).padStart(3, '0');
  const slug = title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'ticket', d = path.join(dir, `${id}-${slug}`);
  const brief = path.join(briefs, id + '.md'), rd = path.join(d, 'rd.md');
  const board = insertRow(text, '| ' + id + ' | ' + title + ' | draft       | solo | alongside |');
  // Reserve the number before publishing the row that enables Dispatch.
  fs.mkdirSync(briefs, { recursive: true });
  fs.writeFileSync(brief, what + '\n', { flag: 'wx' });
  let created = false;
  try {
    fs.mkdirSync(d);
    created = true;
    fs.writeFileSync(rd, '# ' + id + ': ' + title + '\n\n**Status:** draft\n**Mode:** solo\n\n## What the owner asked for\n\n' + what + '\n');
    if (fs.readFileSync(f, 'utf8') !== text) throw new Error('The board changed, please try again.');
    write(f, board);
    return id;
  } catch (e) {
    fs.rmSync(brief, { force: true });
    if (created) { fs.rmSync(rd, { force: true }); fs.rmdirSync(d); }
    throw e;
  }
}

function create({ home, get, act, run, show, chat, confirm, pet, memory, addProject }) {
  const projects = async () => { const r = await get('/api/wv/projects'); if (!r.json) throw new Error('Workov is not answering.'); return r.json.projects || []; };
  const norm = (s) => String(s || '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
  const project = async (name) => { const l = await projects(), k = norm(name), hit = l.filter((p) => norm(p.name) === k), near = hit.length ? hit : l.filter((p) => k && norm(p.name).includes(k)); if (near.length === 1) return near[0]; throw new Error(near.length ? 'Which one: ' + near.map((p) => p.name).slice(0, 8).join(', ') + '?' : 'No such project. Projects: ' + l.map((p) => p.name).join(', ')); };
  const ref = (p, t) => `${p.prefix}-${t.id}`;
  const ticket = async (q) => { const l = await projects(), s = String(q).toUpperCase().trim(), all = l.flatMap((p) => p.tickets.map((t) => [p, t])); let hit = all.filter(([p, t]) => ref(p, t) === s); if (!hit.length && /^#?\d+$/.test(s)) { const n = s.replace(/^#/, '').padStart(3, '0'); hit = all.filter(([, t]) => t.id === n); } if (hit.length === 1) return hit[0]; throw new Error(hit.length ? 'Which one: ' + hit.map(([p, t]) => `${ref(p, t)} in ${p.name} (${one(t.title, 50)})`).slice(0, 8).join('; ') + '?' : 'No such ticket.'); };
  const ok = async (r) => { const j = r.json || {}; return r.status === 200 ? one(j.note || 'Done.', 300) : 'Workov refused: ' + one(j.error || 'no answer', 300); };
  const no = 'The owner declined.';
  const js = async (...a) => { show(); return run(driver.code(...a), true); };

  // z is zod: handed in because the SDK that needs it is loaded late
  return (z) => { const s = z.string(), S = (d) => z.string().describe(d); return [
    { name: 'pet_move', about: 'Do a movement on the desktop. Call it every time the owner asks you to move, jump, flip, spin, walk, laugh or cry; saying it is not doing it. left and right go all the way to that side, left-bit and right-bit take a small step.', input: { move: z.enum(MOVES) }, run: ({ move }) => { pet.move(move); return 'ok'; } },
    { name: 'pet_sleep', about: 'Go to sleep, when the owner says goodbye or good night.', run: () => { pet.sleep(); return 'ok'; } },
    { name: 'open_page', about: 'Open a Workov page.', input: { page: z.enum([...Object.keys(PAGES), 'system']) }, run: async ({ page }) => { show(); await run(page === 'system' ? "document.getElementById('system-btn').click();0" : `(()=>{const b=document.querySelector('.tab-btn[data-tab="${PAGES[page]}"]');window.switchMainTab?switchMainTab('${PAGES[page]}'):b&&b.click()})();0`); return 'Opened ' + page + '.'; } },
    { name: 'open_workspace', about: "Open a project's code workspace (files, git, terminal), or that of one ticket.", input: { project: s.optional(), ticket: s.optional() }, run: async (a) => { let p, wt = ''; if (a.ticket) { const [q, t] = await ticket(a.ticket); p = q; show(); const j = await run("fetch('/api/ws/projects',{headers:{Authorization:'Bearer '+(localStorage.getItem('worker_fleet_token')||'')}}).then(r=>r.json()).catch(()=>({}))"); const w = (j && j.projects) || []; const m = Array.isArray(w) && w.find((x) => x.name === q.name); wt = ((m && m.worktrees) || []).find((x) => String(x).split('-')[0] === t.id) || ''; } else p = await project(a.project); show(); await run(`window.wvWorkspace.open(${JSON.stringify(p.name)},${JSON.stringify(wt)});0`); return `Opened the workspace of ${p.name}${wt ? ', ' + wt : a.ticket ? ' (this ticket has no own worktree)' : ''}.`; } },
    { name: 'open_ticket', about: 'Show a ticket.', input: { ticket: S('like EJA-028') }, run: async (a) => { const [p, t] = await ticket(a.ticket); show(); await run(`switchMainTab&&switchMainTab('kanban');openTicketDrawer(${JSON.stringify(ref(p, t))});0`); return `Opened ${ref(p, t)}: ${one(t.title)}.`; } },
    { name: 'scroll', about: 'Scroll the page or the open ticket.', input: { to: z.enum(['up', 'down', 'top', 'bottom']) }, run: async ({ to }) => { show(); await run(`(()=>{const v=(e)=>{const r=e.getBoundingClientRect();return e.scrollHeight>e.clientHeight+20&&r.width*r.height>40000&&/auto|scroll/.test(getComputedStyle(e).overflowY)};const l=[...document.querySelectorAll('#ticket-drawer .drawer-body,dialog[open] *,main,main *')].filter(v);const e=l[0]||document.scrollingElement;const h=e.clientHeight*.8;e.scrollTo({top:{up:e.scrollTop-h,down:e.scrollTop+h,top:0,bottom:e.scrollHeight}['${to}'],behavior:'smooth'})})();0`); return 'ok'; } },
    { name: 'list_projects', about: 'All projects with ticket counts.', run: async () => (await projects()).map((p) => `${p.name}: ${p.tickets.filter((t) => t.status !== 'done').length} open, ${p.runningCount} running`).join('\n') },
    { name: 'list_tickets', about: 'Tickets that are open, need the owner, or run.', input: { project: s.optional(), only: z.enum(['open', 'needs_you', 'running', 'done']).optional() }, run: async (a) => { const l = a.project ? [await project(a.project)] : await projects(), f = { needs_you: (t) => t.needsYou, running: (t) => t.running, done: (t) => t.status === 'done' }[a.only] || ((t) => t.status !== 'done'); const r = l.flatMap((p) => p.tickets.filter(f).map((t) => `${ref(p, t)} [${t.stage}${t.needsYou ? ', needs the owner' : ''}${t.paused ? ', paused' : ''}] ${one(t.title, 80)}`)); return r.length ? r.slice(0, 40).join('\n') + (r.length > 40 ? `\nand ${r.length - 40} more` : '') : 'None.'; } },
    { name: 'read_ticket', about: 'Details of a ticket: state, its question, what can be done with it, and the start of its text.', input: { ticket: s }, run: async (a) => { const [p, t] = await ticket(a.ticket); let text = ''; try { const d = path.join(p.root, 'specs', 'tickets'), n = fs.readdirSync(d).find((x) => x.startsWith(t.id + '-')); text = fs.readFileSync(path.join(d, n, 'rd.md'), 'utf8').slice(0, 1800); } catch { /* no text yet */ } return { ticket: ref(p, t), project: p.name, title: t.title, status: t.status, stage: t.stage, needsOwner: t.needsYou, question: t.ask ? one(JSON.stringify(t.ask), 600) : undefined, waitsFor: t.waits, mergeRequest: t.prUrl || undefined, actions: (t.actions || []).map((x) => `${x.op}: ${x.label}${x.disabled ? ' (not now: ' + x.why + ')' : ''}`), text }; } },
    { name: 'ticket_action', about: 'Move a ticket on: use an op that read_ticket lists, or pause/resume. note is for ops that take text.', input: { ticket: s, op: s, choice: s.optional(), note: s.optional() }, run: async (a) => { const [p, t] = await ticket(a.ticket), l = [...(t.actions || []), ...((t.ask && t.ask.options) || [])], x = l.find((y) => y.op === a.op && (!a.choice || !y.choice || y.choice === a.choice)); if (!x && !['pause', 'resume'].includes(a.op)) return 'Not possible now. Possible: ' + (l.map((y) => y.op).join(', ') || 'pause'); if (x && x.disabled) return 'Not now: ' + x.why; if (!await confirm({ title: `${x ? x.label : a.op === 'pause' ? 'Pause' : 'Resume'}: ${ref(p, t)}?`, detail: `${one(t.title, 90)}, in ${p.name}${a.note ? '. Note: ' + a.note : ''}`, yes: one(x ? x.label : a.op, 24) })) return no; return ok(await act('wv_stage', { ticket: t.id, project: p.name, op: a.op, ...(a.choice ? { choice: a.choice } : {}), ...(a.note ? { note: a.note } : {}) })); } },
    { name: 'create_ticket', about: 'Add a draft ticket. Nothing is built until the owner dispatches it.', input: { project: s, title: S('short, English'), what: S('what the owner wants, in full') }, run: async (a) => { const p = await project(a.project), title = one(a.title, 100), what = String(a.what).slice(0, 4000); if (!await confirm({ title: `Create a ticket in ${p.name}?`, detail: title + '\n\n' + what, yes: 'Create' })) return no; return `Created draft ${p.prefix}-${draftTicket(p.root, title, what)}.`; } },
    { name: 'archive_ticket', about: 'Delete a ticket: it leaves the board, its files stay, and it can be restored.', input: { ticket: s }, run: async (a) => { const [p, t] = await ticket(a.ticket); if (t.running || RUNNING.includes(t.status)) return 'It is being worked on. Pause it first.'; if (!await confirm({ title: `Archive ${ref(p, t)}?`, detail: `${one(t.title, 90)}. It leaves the board; you can restore it later.`, yes: 'Archive' })) return no; archiveTicket(home, p, t.id); return 'Archived.'; } },
    { name: 'add_project', about: 'Open the Add project window, where the owner enters the repository.', run: () => { show(); addProject(); return 'The Add project window is open.'; } },
    { name: 'archive_project', about: 'Remove a project from Workov. Its files stay, and it can be restored.', input: { project: s }, run: async (a) => { const p = await project(a.project); if (p.runningCount || p.tickets.some((t) => t.running)) return 'Agents are working in it. Pause them first.'; if (!await confirm({ title: `Remove ${p.name} from Workov?`, detail: 'Its folder and tickets stay on this PC. You can restore it later.', yes: 'Remove' })) return no; archiveProject(home, p.name); return 'Removed from the list.'; } },
    { name: 'restore', about: 'List what was archived, or bring one back by its number.', input: { number: z.number().int().optional() }, run: async (a) => { const l = readJson(store(home), []); if (a.number === undefined) return l.map((x, i) => `${i}: ${x.kind} ${x.project} ${x.id || ''}`).join('\n') || 'Nothing is archived.'; const x = l[a.number]; if (!x) return 'No such number.'; if (!await confirm({ title: `Restore ${x.kind} ${x.id || x.project}?`, detail: x.project, yes: 'Restore' })) return no; restore(home, a.number); return 'Restored.'; } },
    { name: 'fleet', about: 'Start all agents, stop all agents, or pause after the current step.', input: { do: z.enum(['start', 'stop', 'pause']) }, run: async (a) => { const T = { start: ['Start the fleet?', 'Agents begin to work on waiting tickets.', 'Start', 'wv_fleet_start'], stop: ['Stop the fleet?', 'All running agents stop. Their work is kept.', 'Stop', 'wv_fleet_stop'], pause: ['Pause all agents?', 'No new work starts until you resume.', 'Pause', 'wv_pause_all'] }[a.do]; if (!await confirm({ title: T[0], detail: T[1], yes: T[2] })) return no; return ok(await act(T[3])); } },
    { name: 'see_page', about: 'Read the Workov page that is open: its text and numbered controls. Use before press or fill, for anything without its own tool.', run: () => js('see') },
    { name: 'press', about: 'Press a numbered control from see_page.', input: { number: z.number().int() }, run: async (a) => { const i = await js('ask', a.number); if (!i || i.error) return i || 'No page.'; if (!i.harmless && !await confirm({ title: `Press “${i.label}”?`, detail: 'On the page that is open in Workov.', yes: 'Press it' })) return no; return js('press', a.number, undefined, i.label); } },
    { name: 'fill', about: 'Type into, or choose in, a numbered control from see_page.', input: { number: z.number().int(), value: s }, run: async (a) => { const i = await js('ask', a.number); if (!i || i.error) return i || 'No page.'; if (!i.harmless && !await confirm({ title: `Change “${i.label}”?`, detail: 'To: ' + a.value, yes: 'Change it' })) return no; return js('fill', a.number, a.value, i.label); } },
    { name: 'ask_chat', about: "Send a request to Workov's Chat, where the full Claude agent works on code and files in the chat's open folder. Opens the Chat page; the answer appears there.", input: { message: s }, run: async (a) => { const m = String(a.message).slice(0, 4000); if (!await confirm({ title: 'Send this to Chat?', detail: m, yes: 'Send' })) return no; show(); await run("switchMainTab('chat');0"); await chat(m); return 'Sent. The answer appears on the Chat page.'; } },
    { name: 'remember', about: 'Save one lasting fact or preference of the owner, as a short sentence.', input: { text: s, kind: z.enum(['preference', 'fact']) }, run: (a) => { if (!pet.cfg().remember) return 'The owner turned memory off.'; const r = memory.add(a.text, a.kind); return r && r.refused ? 'Not saved: that looks like a password or key.' : 'Saved.'; } },
    { name: 'recall', about: 'Search what was saved about the owner, when it is not already in your notes.', input: { about: s }, run: (a) => memory.find(a.about).map((f) => f.id + ': ' + f.text).join('\n') || 'Nothing about that.' },
    { name: 'forget', about: 'Delete a saved fact by the id from recall.', input: { id: s }, run: (a) => (memory.remove(a.id) ? 'Forgotten.' : 'No such id.') },
  ]; };
}
// one line about what the owner is looking at, sent along with each message
const WHERE = "(()=>{const t=document.querySelector('.tab-btn[aria-current=page],.tab-btn.active'),d=document.getElementById('ticket-drawer'),o=d&&d.getClientRects().length&&!d.hidden&&getComputedStyle(d).visibility!=='hidden';return 'page: '+((t&&t.dataset.tab)||'?').replace('kanban','board')+(o?', open ticket: '+((document.getElementById('drawer-tid')||{}).textContent||'').trim():'')})()";
module.exports = { create, PAGES, WHERE, archiveTicket, archiveProject, restore, draftTicket };
