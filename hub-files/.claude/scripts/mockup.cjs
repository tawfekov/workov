#!/usr/bin/env node
// mockup.cjs: run the Claude designer (agent wv-designer) inside the fleet, so the mockup is a fleet job.
// The designer works headless in this checkout; every step it takes streams into job/logs/<NNN>-designer.log, which
// the dashboard shows in the ticket's Logs tab, and its writer heartbeat (job/status-designer-<NNN>.json) shows it as
// an agent on the ticket. Usage (from the fleet folder):
//   node .claude/scripts/plan.cjs <NNN-slug> <brief-file> [--model sonnet] [--resume <session-id>] [--answer <file>]
// --resume continues the designer's session (e.g. after the user answered its open questions, given with --answer).
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');

const args = process.argv.slice(2);
const opt = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args.splice(i, 2)[1] : null;
};
// DESIGNER_RUNTIME: --model wins; else the dashboard's choice in specs/worker-fleet.config.json (models.designer).
const cliModel = opt('--model');
let model = cliModel || 'sonnet';
let runtime = cliModel && cliModel.includes('/') ? 'opencode' : 'claude';
if (!cliModel) {
  try {
    const pc =
      (JSON.parse(fs.readFileSync('specs/worker-fleet.config.json', 'utf8')).models || {})
        .designer || {};
    if (pc.runtime === 'opencode' && pc.opencode && pc.opencode.model) {
      runtime = 'opencode';
      model = pc.opencode.model;
    } else if (pc.claude && pc.claude.model) model = pc.claude.model;
  } catch {
    /* keep the default */
  }
}
if (!cliModel) {
  try {
    // the layered settings (ticket > project > global), through ./wv-settings.cjs
    const tk = (process.argv.slice(2).find((a) => /^\d{3,}-/.test(a)) || '').split('-')[0], S = require('./wv-settings.cjs').setting;
    const rtc = S('models.designer.runtime', { ticket: tk }), ocm = S('models.designer.opencode.model', { ticket: tk }), clm = S('models.designer.claude.model', { ticket: tk });
    if (rtc === 'opencode' && ocm) { runtime = 'opencode'; model = ocm; }
    else if (clm) { runtime = 'claude'; model = clm; }
  } catch { /* keep the choice above */ }
}
const resume = opt('--resume');
const answerFile = opt('--answer');
const suffix = opt('--suffix'); // e.g. v2: write mockup-v2.html and leave mockup.html untouched
const [slug, briefFile] = args;
if (!slug || !/^\d{3,}-[a-z0-9-]+$/.test(slug) || false) {
  console.error(
    'usage: node .claude/scripts/mockup.cjs <NNN-slug> [brief-file] [--suffix v2] [--model sonnet] [--resume <session-id> --answer <file>]',
  );
  process.exit(2);
}
if (!fs.existsSync('specs/worker-fleet.config.json')) {
  console.error('run it from the fleet folder');
  process.exit(2);
}
const nnn = slug.split('-')[0];
fs.mkdirSync('job/logs', { recursive: true });
const logFile = path.join('job', 'logs', `${nnn}-designer.log`);
const beatFile = path.join('job', `status-designer-${nnn}.json`);
const out = fs.openSync(logFile, 'a');
const hhmm = () => new Date().toTimeString().slice(0, 8);
const clip = (s, n) => {
  s = String(s ?? '')
    .replace(/\s+/g, ' ')
    .trim();
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
};
const line = (s) => fs.writeSync(out, `[${hhmm()}] ${s}\n`);
const beat = (phase, note) => {
  const now = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
  fs.writeFileSync(
    beatFile,
    JSON.stringify({ ticket: slug, phase, updatedAt: now, note, branch: null }, null, 2),
  );
};

let prompt;
if (resume) {
  prompt = answerFile
    ? `The user answered your open questions:\n\n${fs.readFileSync(answerFile, 'utf8')}\n\nFinish the mockup.`
    : 'Continue the mockup.';
} else {
  prompt = `Design the mockup of the ticket \`specs/tickets/${slug}\`.${briefFile ? ' The brief is in \`' + briefFile + '\`.' : ''} Follow your instructions in order: study first, then build, check with screenshots, then write the notes.${suffix ? ' Write mockup-' + suffix + '.html and mockup-notes-' + suffix + '.md instead; do not touch mockup.html or mockup-notes.md.' : ''}`;
  if (!fs.existsSync(beatFile)) beat('reading-code', 'designer starting');
}
line(`▶ designer (${model}) ${resume ? `resuming ${resume}` : 'starting'}: ${clip(prompt, 200)}`);

let child;
if (runtime === 'opencode') {
  // The same ticket-writer instructions, run by OpenCode on the chosen model. The prompt goes through a file so no
  // quoting can break it on Windows.
  const body = fs
    .readFileSync('.claude/agents/wv-designer.md', 'utf8')
    .replace(/\r\n/g, '\n')
    .replace(/^---\n[\s\S]*?\n---\n/, '');
  fs.mkdirSync('.opencode/agents', { recursive: true });
  fs.writeFileSync(
    '.opencode/agents/wv-designer.md',
    `---\ndescription: Designs the mockup of one fleet ticket\nmode: primary\nmodel: ${model}\n---\n${body}`,
  );
  const promptFile = path.join('job', `designer-prompt-${nnn}.md`);
  fs.writeFileSync(promptFile, prompt);
  const ocArgs = ['run', '--agent', 'wv-designer', '-m', model, '--format', 'json'];
  if (resume) ocArgs.push('--session', resume);
  ocArgs.push(`Read ${promptFile.replace(/\\/g, '/')} and do what it says.`);
  child = spawn('opencode', ocArgs, {
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
    shell: process.platform === 'win32',
  });
} else {
  const cli = [
    '-p',
    '--agent',
    'wv-designer',
    '--model',
    model,
    '--permission-mode',
    'auto',
    '--output-format',
    'stream-json',
    '--verbose',
    '--strict-mcp-config', // the designer takes its own screenshots with a Playwright script, never an MCP server
  ];
  if (resume) cli.push('--resume', resume);
  cli.push(prompt);
  child = spawn('claude', cli, { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
}
let buf = '';
let session = resume || '';
let lastResult = '';
child.stdout.on('data', (d) => {
  buf += d.toString('utf8');
  let i;
  while ((i = buf.indexOf('\n')) >= 0) {
    const raw = buf.slice(0, i).trim();
    buf = buf.slice(i + 1);
    if (!raw) continue;
    let ev;
    try {
      ev = JSON.parse(raw);
    } catch {
      line(clip(raw, 300));
      continue;
    }
    if (runtime === 'opencode') {
      if (ev.sessionID && ev.sessionID !== session) {
        session = ev.sessionID;
        line(`session ${session}`);
      }
      const part = ev.part || {};
      if (ev.type === 'text' && part.text) {
        lastResult = part.text;
        part.text
          .split('\n')
          .filter((l) => l.trim())
          .forEach((l) => line(l));
      } else if (ev.type === 'tool_use')
        line(`→ ${part.tool} ${clip(JSON.stringify((part.state || {}).input), 220)}`);
      else if (ev.type === 'step_finish' && part.reason === 'stop') line(`■ done · ${model}`);
      continue;
    }
    if (ev.type === 'system' && ev.subtype === 'init') {
      session = ev.session_id || session;
      line(`session ${session}`);
    } else if (ev.type === 'assistant') {
      for (const c of ev.message?.content || []) {
        if (c.type === 'text' && c.text.trim())
          c.text
            .split('\n')
            .filter((l) => l.trim())
            .forEach((l) => line(l));
        else if (c.type === 'tool_use') line(`→ ${c.name} ${clip(JSON.stringify(c.input), 220)}`);
      }
    } else if (ev.type === 'user') {
      for (const c of ev.message?.content || []) {
        if (c.type !== 'tool_result') continue;
        const text = Array.isArray(c.content)
          ? c.content.map((x) => x.text || '').join('\n')
          : String(c.content ?? '');
        text
          .split('\n')
          .filter((l) => l.trim())
          .slice(0, 3)
          .forEach((l) => line(`  ⎿ ${clip(l, 200)}`));
      }
    } else if (ev.type === 'result') {
      lastResult = ev.result || '';
      line(
        `■ ${ev.subtype || 'done'} · ${ev.num_turns ?? '?'} turns · $${(ev.total_cost_usd ?? 0).toFixed(2)}`,
      );
    }
  }
});
child.stderr.on('data', (d) =>
  d
    .toString('utf8')
    .split('\n')
    .filter((l) => l.trim())
    .forEach((l) => line(`stderr: ${clip(l, 300)}`)),
);
child.on('close', (code) => {
  let phase = '';
  try {
    phase = JSON.parse(fs.readFileSync(beatFile, 'utf8')).phase;
  } catch {}
  if ((code !== 0 || runtime === 'opencode') && phase !== 'done' && phase !== 'waiting-user')
    beat(
      'waiting-user',
      `designer stopped (exit ${code}); see the Logs tab. Resume: --resume ${session}`,
    );
  // a clean exit that left a stale in-progress heartbeat must never show as stalled
  else if (code === 0 && phase !== 'done' && phase !== 'waiting-user') {
    let ok = false;
    try { ok = fs.existsSync(path.join('specs', 'tickets', slug, suffix ? `mockup-${suffix}.html` : 'mockup.html')); } catch {}
    if (ok) beat('done', 'designer finished'); else beat('waiting-user', `designer ended without a mockup; see the Logs tab. Resume: --resume ${session}`);
  }
  line(`designer exited ${code} · heartbeat ${phase || 'none'} · resume with --resume ${session}`);
  fs.closeSync(out);
  if (lastResult) console.log(lastResult);
  console.log(`DESIGNER_SESSION ${session}`);
  process.exit(code ?? 1);
});
