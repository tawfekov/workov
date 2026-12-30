'use strict';
// The pet's mind on OpenCode or Codex instead of Claude: one run of the program per message, for OpenCode against a server of its own that
// stays up while the pet is awake (OpenCode does not wait for tools: a run of its own would ask the model before it has them). Like the Claude session (brain.js) it gets the pet's
// tools and nothing else: no shell, no files, none of the owner's MCP servers. What the owner says goes in through stdin, never on a command line.
const fs = require('node:fs'), path = require('node:path'), { spawn } = require('node:child_process'), os = require('../platform'), { system, splitter, clean } = require('./brain'), Tools = require('./tool-server');
const TURNS = 16, WAIT = 120000;
const MODEL = /^[A-Za-z0-9][A-Za-z0-9._:/~-]{0,120}$/, SID = /^[\w-]{1,80}$/;

// Workov saves provider keys as JSON in the global opencode.jsonc file. Carry over
// model settings without loading the owner's MCP servers, plugins or permissions.
function modelSettings(model) {
  const root = process.env.XDG_CONFIG_HOME || path.join(require('node:os').homedir(), '.config');
  const settings = { provider: {} };
  for (const name of ['config.json', 'opencode.json', 'opencode.jsonc']) {
    let c;
    try { c = JSON.parse(fs.readFileSync(path.join(root, 'opencode', name), 'utf8').replace(/^\uFEFF/, '')); }
    catch { continue; } // no dashboard-managed settings in this file
    if (MODEL.test(c?.model || '')) settings.model = c.model;
    for (const [id, provider] of Object.entries(c?.provider || {})) {
      if (model && model.includes('/') && !model.startsWith(id + '/')) continue;
      const { apiKey, baseURL } = provider?.options || {};
      if (apiKey || baseURL) settings.provider[id] = { options: { apiKey, baseURL } };
    }
  }
  return settings;
}

function openCodeEnv(dir) {
  const home = require('node:os').homedir();
  const env = { ...process.env };
  // OpenCode merges inline settings with several config directories. A private
  // config root alone still reads ~/.opencode. Keep the data root for auth.json.
  for (const key of Object.keys(env)) {
    if (/^OPENCODE_(CONFIG.*|PERMISSION|TEST_HOME|SERVER_.*|TUI_CONFIG)$/i.test(key)) delete env[key];
  }
  return {
    ...env, HOME: dir, USERPROFILE: dir, XDG_CONFIG_HOME: path.join(dir, '.config'),
    XDG_DATA_HOME: env.XDG_DATA_HOME || path.join(home, '.local', 'share'),
    OPENCODE_DISABLE_PROJECT_CONFIG: 'true', OPENCODE_DISABLE_EXTERNAL_SKILLS: 'true',
  };
}

const PROGRAMS = {
  opencode: {
    label: 'OpenCode', keeps: true,
    serve: ['serve', '--hostname', '127.0.0.1', '--port', '0'],
    args: (r) => ['run', r.v2 ? '--server' : '--attach', r.at, '--format', 'json', '--agent', 'pet', '--title', 'Workov-pet', ...(r.sid ? ['--session', r.sid] : []), ...(MODEL.test(r.model) ? ['-m', r.model] : [])],
    env: (r) => ({ OPENCODE_SERVER_PASSWORD: r.tools.secret, OPENCODE_CONFIG_CONTENT: JSON.stringify({ ...modelSettings(r.model), share: 'disabled', snapshot: false,
      mcp: { pet: { type: 'remote', url: r.url, headers: { Authorization: 'Bearer ' + r.tools.secret }, oauth: false, enabled: true, timeout: 90000 } },
      agent: { pet: { mode: 'primary', description: 'The desktop pet', prompt: r.system, permission: { '*': 'deny', skill: 'deny', 'pet_*': 'allow' } } } }) }),
    read(e) { return { sid: e.sessionID, text: e.type === 'text' && e.part && e.part.text, error: e.type === 'error' && (e.error?.message || e.error?.data?.message || e.error?.type || 'OpenCode stopped') }; },
    drop: (sid, v2) => ['session', 'delete', sid, ...(v2 ? ['--standalone'] : [])], // OpenCode 2 would start its background service for this
  },
  codex: {
    label: 'Codex', keeps: false,
    args: (r) => ['exec', '--json', '--ephemeral', '--ignore-user-config', '--skip-git-repo-check', '--sandbox', 'read-only',
      ...['approval_policy=never', 'features.shell_tool=false', 'features.view_image=false', 'features.apps=false', 'agents.enabled=false', 'mcp_servers.pet.required=true', 'mcp_servers.pet.url=' + r.url, 'mcp_servers.pet.bearer_token_env_var=WV_PET_TOKEN',
        'mcp_servers.pet.default_tools_approval_mode=approve', 'mcp_servers.pet.tool_timeout_sec=90'].flatMap((x) => ['-c', x]), ...(MODEL.test(r.model) && r.model !== 'default' ? ['-m', r.model] : []), '-'], // approve: the app itself asks the owner before every change
    env: (r) => ({ WV_PET_TOKEN: r.tools.secret }),
    read(e) { const i = e.item || {}; return { text: e.type === 'item.completed' && i.type === 'agent_message' && i.text, error: (e.type === 'turn.failed' || e.type === 'error') && ((e.error && e.error.message) || e.message || 'Codex stopped') }; },
  },
};

// the first request makes OpenCode load this folder and connect to the tools; the pet's server hears when it has read their list
async function connect(url, secret, dir, listed) {
  const ask = async (at) => {
    const r = await fetch(`${url}${at}?directory=${encodeURIComponent(path.resolve(dir))}`, { headers: { authorization: 'Basic ' + Buffer.from('opencode:' + secret).toString('base64') }, signal: AbortSignal.timeout(20000) });
    return r.ok ? r.json().catch(() => null) : r.status;
  };
  // OpenCode 2 answers at /api/mcp with a list that fills while it connects, OpenCode 1 at /mcp once it is connected
  let list = await ask('/api/mcp'); const v2 = Array.isArray(list?.data), until = Date.now() + 20000;
  while (v2 && Date.now() < until && !(list?.data || []).some((x) => x.name === 'pet' && /^(connected|failed)$/.test(x.status?.status))) { await new Promise((ok) => setTimeout(ok, 200)); list = await ask('/api/mcp'); }
  const servers = v2 ? Object.fromEntries((list?.data || []).map((x) => [x.name, x.status])) : await ask('/mcp');
  if (typeof servers === 'number') throw new Error('OpenCode refused the connection (' + servers + ')');
  if (servers?.pet?.status !== 'connected' || Object.keys(servers).length !== 1) throw new Error('OpenCode could not connect exclusively to the pet tools.');
  let t; await Promise.race([listed, new Promise((_, no) => { t = setTimeout(() => no(new Error('OpenCode did not load the tools of the pet')), 20000); })]).finally(() => clearTimeout(t));
  await new Promise((ok) => setTimeout(ok, 250)); // it has the list; now it registers them
  return v2;
}

function create({ dir, cfg, memory, tools, emit, start = spawn, kill = os.killTree, link = connect, timeout = WAIT }) {
  let run = null, recap = [];
  // PWD: OpenCode takes its folder from there when it is set, and another folder would mean another connection to the tools
  const launch = (name, args, env) => { const exe = os.which(name); if (!exe && start === spawn) throw new Error(PROGRAMS[name].label + ' is not installed'); // a .cmd needs a shell on Windows: every argument is made here from fixed words and checked names
    const base = name === 'opencode' ? openCodeEnv(path.resolve(dir)) : process.env;
    return start(os.WIN ? name : exe || name, args, { cwd: dir, env: { ...base, PWD: path.resolve(dir), ...env }, shell: os.WIN, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] }); };
  const halt = (r) => { const p = r.p; r.p = null; r.busy = false; clearTimeout(r.timer); if (p && p.pid) Promise.resolve(kill(p.pid)).catch(() => {}); };
  const down = (r) => { r.tools.stop(); const s = r.server; r.server = null; if (s && s.pid) Promise.resolve(kill(s.pid)).catch(() => {}); };
  function end() { const r = run; run = null; if (!r) return; r.over = true; halt(r); down(r); if (r.sid && r.prog.drop) { try { const p = launch(r.name, r.prog.drop(r.sid, r.v2), {}); p.on('error', () => {}); p.stdin.end(); } catch { /* it stays in OpenCode's list */ } } }
  async function begin(text) {
    let listed; const isListed = new Promise((ok) => { listed = ok; }), c = cfg(), { z } = require('zod'), facts = c.remember ? memory.pick(text) : [];
    const r = { name: c.brain, prog: PROGRAMS[c.brain], model: c.brain === 'codex' ? c.modelCodex : c.modelOpencode, facts, turns: 0, log: [], system: system(c, facts) };
    r.tools = Tools.create({ tools: tools(z), z, onCall: () => { if (!r.over) emit('acted'); }, onList: () => listed() }); r.url = await r.tools.start(); fs.mkdirSync(dir, { recursive: true });
    if (r.prog.serve) try { await serve(r, isListed); } catch (e) { down(r); throw e; }
    return r;
  }
  async function serve(r, isListed) {
    const p = r.server = launch(r.name, r.prog.serve, r.prog.env(r)); let out = '', t; p.stdin.on('error', () => {}); p.stdin.end(); p.stderr.resume();
    p.on('close', () => { if (r.server === p) { r.server = null; if (run === r && !r.p) end(); } }); // gone by itself: the next question starts a new one
    r.at = await new Promise((ok, no) => {
      t = setTimeout(() => no(new Error(r.prog.label + ' did not start')), 30000); p.on('error', no); p.on('close', () => no(new Error(r.prog.label + ' did not start')));
      p.stdout.setEncoding('utf8'); p.stdout.on('data', (d) => { if (out === null) return; out += d; const m = /https?:\/\/127\.0\.0\.1:\d+/.exec(out); if (m) { out = null; ok(m[0]); } });
    }).finally(() => clearTimeout(t));
    r.v2 = await link(r.at, r.tools.secret, dir, isListed);
  }
  let gen = 0, asked = 0, starting = null;
  // one start at a time: a question asked while the pet is still waking uses the same one
  const ready = (text) => { if (run) return Promise.resolve(run); if (!starting) { const g = gen, p = starting = begin(text).then((r) => { if (g !== gen) { down(r); throw new Error('No longer needed.'); } run = r; return r; }).finally(() => { if (starting === p) starting = null; }); } return starting; };
  async function say(text, where) {
    const g = gen, turn = ++asked; let r;
    try { r = await ready(text); } catch (e) { if (g === gen && turn === asked) emit('failed', String((e && e.message) || e)); return; }
    if (turn !== asked || run !== r) return;
    if (r.p) halt(r);
    const extra = !r.turns && cfg().remember ? memory.find(text, 5).map((f) => f.text).filter((x) => !r.facts.includes(x)) : [], before = r.prog.keeps && r.sid ? [] : [...recap, ...r.log];
    const body = (r.prog.keeps ? '' : r.system + '\n\n') + (extra.length ? `<you_also_remember>\n${extra.join('\n')}\n</you_also_remember>\n` : '') + (before.length ? `<earlier>\n${before.join('\n')}\n</earlier>\n` : '') + (where ? `<workov_now>${where}</workov_now>\n` : '') + text;
    let p, said = '', bad = '', buf = '', err = ''; r.busy = true;
    try {
      const env = r.server ? { OPENCODE_SERVER_PASSWORD: r.tools.secret } : r.prog.env(r);
      p = r.p = launch(r.name, r.prog.args(r), env);
    } catch (e) { r.busy = false; emit('failed', String((e && e.message) || e)); return; }
    const live = () => run === r && r.p === p;
    const cut = splitter((m) => { if (live()) emit('mood', m); }, (s) => { const c = clean(s); if (c && live()) { said += c + ' '; emit('sentence', c); } });
    const finish = (code) => {
      if (!live()) return; clearTimeout(r.timer); cut.end(); r.p = null; r.busy = false; r.turns++;
      const failed = bad || code !== 0 || !said;
      if (!failed) {
        const l = [`Owner: ${text.slice(0, 160)}`, `You: ${said.slice(0, 200)}`];
        if (r.prog.keeps) recap = [...recap, ...l].slice(-8);
        else r.log.push(...l);
      }
      if (failed || r.turns >= TURNS) { if (r.log.length) recap = [...recap, ...r.log].slice(-8); end(); }
      if (failed) emit('failed', bad || err.trim().slice(-300) || `${r.prog.label} ${said ? 'stopped' : 'gave no answer'} (${code})`);
      else emit('done', {});
    };
    const line = (l) => { let e; try { e = JSON.parse(l); } catch { return; } if (!e || typeof e !== 'object') return; const x = r.prog.read(e); if (x.sid && SID.test(x.sid)) r.sid = x.sid; if (x.error) bad = String(x.error); if (x.text && live()) { cut.add(String(x.text)); cut.next(); } };
    p.stdout.setEncoding('utf8'); p.stderr.setEncoding('utf8');
    p.stdout.on('data', (d) => { buf += d; const l = buf.split('\n'); buf = l.pop(); l.forEach(line); }); p.stderr.on('data', (d) => { err = (err + d).slice(-2000); });
    p.on('error', (e) => { bad = String(e.message || e); finish(-1); }); p.on('close', (code) => { if (buf) line(buf); finish(code); });
    p.stdin.on('error', () => {}); p.stdin.end(body);
    r.timer = setTimeout(() => { if (live()) { bad = `${r.prog.label} did not answer in ${timeout / 1000} seconds. Try another model.`; if (p.pid) Promise.resolve(kill(p.pid)).catch(() => {}); finish(-1); } }, timeout);
  }
  const leave = () => { gen++; asked++; starting = null; end(); };
  return { warm() { if (PROGRAMS[cfg().brain].serve) ready('').catch(() => {}); }, say, stop() { asked++; if (run && run.busy) halt(run); }, end: leave, forget() { recap = []; leave(); } };
}
module.exports = { create, PROGRAMS, MODEL, connect };
