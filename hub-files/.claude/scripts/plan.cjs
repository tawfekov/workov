#!/usr/bin/env node
// plan.cjs: run the ticket writer (agent wv-planner) inside the fleet, so planning is a fleet job.
// The planner works headless in this checkout; every step it takes streams into job/logs/<NNN>-planner.log, which
// the dashboard shows in the ticket's Logs tab, and its writer heartbeat (job/status-writer-<NNN>.json) shows it as
// an agent on the ticket. Usage (from the fleet folder):
//   node .claude/scripts/plan.cjs <NNN-slug> <brief-file> [--model sonnet] [--resume <session-id>] [--answer <file>]
// --resume continues the planner's session (e.g. after the user answered its open questions, given with --answer).
const fs = require('node:fs');
const path = require('node:path');
const { spawn, spawnSync } = require('node:child_process');

const args = process.argv.slice(2);
const opt = (name) => { const i = args.indexOf(name); return i >= 0 ? args.splice(i, 2)[1] : null; };
// PLANNER_RUNTIME: --model overrides a supported dashboard selection.
const cliModel = opt('--model');
const resume = opt('--resume');
const answerFile = opt('--answer');
const [slug, briefFile] = args;
if (!slug || !/^\d{3,}-[a-z0-9-]+$/.test(slug) || (!briefFile && !resume)) {
  console.error('usage: node .claude/scripts/plan.cjs <NNN-slug> <brief-file> [--model sonnet] [--resume <session-id> --answer <file>]');
  process.exit(2);
}
if (!fs.existsSync('specs/worker-fleet.config.json')) { console.error('run it from the fleet folder'); process.exit(2); }
const nnn = slug.split('-')[0];
fs.mkdirSync('job/logs', { recursive: true });
const logFile = path.join('job', 'logs', `${nnn}-planner.log`);
const beatFile = path.join('job', `status-writer-${nnn}.json`);
const out = fs.openSync(logFile, 'a');
const hhmm = () => new Date().toTimeString().slice(0, 8);
const clip = (s, n) => { s = String(s ?? '').replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
const line = (s) => fs.writeSync(out, `[${hhmm()}] ${s}\n`);
const beat = (phase, note) => {
  const now = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
  fs.writeFileSync(beatFile, JSON.stringify({ ticket: slug, phase, updatedAt: now, note, branch: null }, null, 2));
};

// Only an omitted choice gets the legacy default. Check before accepting a model override or reading an answer.
const setting = fs.existsSync(path.join(__dirname, 'wv-settings.cjs')) ? require('./wv-settings.cjs').setting : null;
const local = JSON.parse(fs.readFileSync('specs/worker-fleet.config.json', 'utf8').replace(/^\uFEFF/, '')).models?.planner;
const selected = setting?.('models.planner.runtime', { ticket: nnn }) ?? local?.runtime ?? 'claude';
if (selected !== 'claude' && selected !== 'opencode') {
  launchFailure(`Unsupported planner runtime: ${clip(selected, 60)}. Choose Claude or OpenCode in planner settings.`);
  process.exit(1);
}
const runtime = cliModel ? (cliModel.includes('/') ? 'opencode' : 'claude') : selected;
const model = cliModel || setting?.('models.planner.' + runtime + '.model', { ticket: nnn })
  || local?.[runtime]?.model || (runtime === 'claude' ? 'sonnet' : '');

let prompt;
if (resume) {
  prompt = answerFile ? `The user answered your open questions:\n\n${fs.readFileSync(answerFile, 'utf8')}\n\nFinish the ticket.` : 'Continue the ticket.';
} else {
  prompt = `Write the ticket \`specs/tickets/${slug}\`. The brief is in \`${briefFile}\`; read it first.`;
}
beat('reading-code', resume ? 'planner resuming' : 'planner starting'); // also on resume: the old waiting-user heartbeat would start it again
line(`▶ planner (${model}) ${resume ? `resuming ${resume}` : 'starting'}: ${clip(prompt, 200)}`);

function launchFailure(message) {
  line(message);
  beat('waiting-user', message);
  console.error(message);
}

function launch() {
  const options = { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true };
  if (runtime === 'claude') {
    const cli = ['-p', '--agent', 'wv-planner', '--model', model, '--permission-mode', 'auto', '--output-format', 'stream-json', '--verbose', '--strict-mcp-config'];
    if (resume) cli.push('--resume', resume);
    return spawn('claude', [...cli, prompt], options);
  }
  if (!/^[a-z0-9][a-z0-9._/:-]*$/i.test(model)) throw new Error('Choose a valid OpenCode planner model in the dashboard.');
  if (resume && !/^[a-z0-9_-]+$/i.test(resume)) throw new Error('Invalid OpenCode session ID.');
  // The installer patches the Claude agent with the fleet's stage rules. Share that body with
  // OpenCode for this invocation only, so parallel planners never overwrite each other's model.
  const body = fs.readFileSync('.claude/agents/wv-planner.md', 'utf8').replace(/^\uFEFF?---\r?\n[\s\S]*?\r?\n---\r?\n/, '').trim();
  let config;
  try { config = JSON.parse(process.env.OPENCODE_CONFIG_CONTENT || '{}'); }
  catch { throw new Error('OPENCODE_CONFIG_CONTENT must contain valid JSON.'); }
  config.agent ??= {};
  config.agent['wv-planner'] = { ...config.agent['wv-planner'], mode: 'primary', prompt: body, model };
  options.env = { ...process.env, PWD: process.cwd(), OPENCODE_CONFIG_CONTENT: JSON.stringify(config) };
  const cli = ['run', '--agent', 'wv-planner', '-m', model, '--format', 'json'];
  if (resume) cli.push('--session', resume);
  if (process.platform === 'win32') {
    if (spawnSync('where.exe', ['opencode'], { windowsHide: true }).status !== 0) {
      throw new Error('Install OpenCode and make sure opencode is on PATH.');
    }
    // Support npm's .cmd shim without passing owner text to cmd.exe.
    const file = 'job/planner-prompt-' + nnn + '.md';
    fs.writeFileSync(file, prompt);
    options.shell = true;
    cli.push('"Read ' + file + ' and do what it says."');
  } else cli.push(prompt);
  return spawn('opencode', cli, options);
}

let child;
try {
  child = launch();
} catch (error) {
  launchFailure('Could not start ' + runtime + ' planner. ' + error.message);
  process.exit(1);
}
child.on('error', (error) => {
  launchFailure('Could not start ' + runtime + '. Verify that it is installed and on PATH. ' + error.message);
});
let runtimeError = '';
let session = resume || '';
let lastResult = '';
require('node:readline').createInterface({ input: child.stdout }).on('line', (raw) => {
  if (!raw.trim()) return;
  let ev;
  try { ev = JSON.parse(raw); } catch { line(clip(raw, 300)); return; }
  if (!ev || typeof ev !== 'object') return;
  if (runtime === 'opencode') {
    const sid = ev.sessionID || ev.part?.sessionID;
    if (sid && sid !== session) { session = sid; line(`session ${session}`); }
    const part = ev.part || {};
    if (ev.type === 'text' && part.text) { lastResult = part.text; part.text.split('\n').filter((l) => l.trim()).forEach((l) => line(l)); }
    else if (ev.type === 'tool_use') line(`→ ${part.tool} ${clip(JSON.stringify((part.state || {}).input), 220)}`);
    else if (ev.type === 'step_finish' && part.reason === 'stop') line(`■ done · ${model}`);
    else if (ev.type === 'error') {
      runtimeError = clip(ev.error?.data?.message || ev.error?.message || ev.error?.name || 'Unknown error', 300);
      line('OpenCode error: ' + runtimeError);
    }
    return;
  }
  if (ev.type === 'system' && ev.subtype === 'init') {
    session = ev.session_id || session;
    line(`session ${session}`);
  } else if (ev.type === 'assistant') {
    for (const c of ev.message?.content || []) {
      if (c.type === 'text' && c.text.trim()) c.text.split('\n').filter((l) => l.trim()).forEach((l) => line(l));
      else if (c.type === 'tool_use') line(`→ ${c.name} ${clip(JSON.stringify(c.input), 220)}`);
    }
  } else if (ev.type === 'user') {
    for (const c of ev.message?.content || []) {
      if (c.type !== 'tool_result') continue;
      const text = Array.isArray(c.content) ? c.content.map((x) => x.text || '').join('\n') : String(c.content ?? '');
      text.split('\n').filter((l) => l.trim()).slice(0, 3).forEach((l) => line(`  ⎿ ${clip(l, 200)}`));
    }
  } else if (ev.type === 'result') {
    lastResult = ev.result || '';
    line(`■ ${ev.subtype || 'done'} · ${ev.num_turns ?? '?'} turns · $${(ev.total_cost_usd ?? 0).toFixed(2)}`);
  }
});
child.stderr.on('data', (d) => d.toString('utf8').split('\n').filter((l) => l.trim()).forEach((l) => line(`stderr: ${clip(l, 300)}`)));
child.on('close', (code) => {
  if (runtimeError) {
    code = code || 1;
    beat('waiting-user', 'OpenCode planner error: ' + runtimeError);
  }
  let phase = '';
  try { phase = JSON.parse(fs.readFileSync(beatFile, 'utf8')).phase; } catch {}
  if (code !== 0 && phase !== 'done' && phase !== 'waiting-user') beat('waiting-user', `planner stopped (exit ${code}); see the Logs tab. Resume: --resume ${session}`);
  // a clean exit that left a stale in-progress heartbeat (the agent skipped its final done beat) must never show as stalled
  else if (code === 0 && phase !== 'done' && phase !== 'waiting-user') {
    let ok = false;
    try { ok = fs.statSync(path.join('specs', 'tickets', slug, 'rd.md')).size > 1500 && fs.existsSync(path.join('specs', 'tickets', slug, 'eval.md')); } catch {}
    if (ok) beat('done', 'planner finished'); else beat('waiting-user', `planner ended without finishing the ticket files; see the Logs tab. Resume: --resume ${session}`);
  }
  line(`planner exited ${code} · heartbeat ${phase || 'none'} · resume with --resume ${session}`);
  fs.closeSync(out);
  if (lastResult) console.log(lastResult);
  console.log(`PLANNER_SESSION ${session}`);
  process.exit(code ?? 1);
});
