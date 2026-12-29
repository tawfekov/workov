// First-run checks for the Workeve app (main process): what is installed, whether Claude is signed in, and the sign-in itself.
'use strict';
const { spawn, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const { WIN, has, python, bash: gitBash, openTerminal } = require('./platform');
const ver = (cmd, args) => { const r = spawnSync(cmd, args, { encoding: 'utf8', windowsHide: true, shell: false }); return r.status === 0 ? String(r.stdout || r.stderr).trim().split('\n')[0].slice(0, 40) : ''; };

// `claude auth status` prints JSON; it needs no network and returns in well under a second
function claudeStatus() {
  if (!has('claude')) return { installed: false, loggedIn: false };
  const r = spawnSync('claude', ['auth', 'status'], { encoding: 'utf8', windowsHide: true, shell: true, timeout: 15000 });
  try {
    const j = JSON.parse(r.stdout);
    return { installed: true, loggedIn: !!j.loggedIn, email: j.email || '', org: j.orgName || '', plan: j.subscriptionType || '', expires: j.loginExpiresAt || '' };
  } catch { return { installed: true, loggedIn: false }; }
}

// the same check without freezing the app: the chat asks every few minutes and on every focus, and a synchronous spawn here
// stalls every window of the app while it runs
const { execFile } = require('node:child_process');
const runAsync = (cmd, args, opt) => new Promise((resolve) => execFile(cmd, args, { encoding: 'utf8', windowsHide: true, ...opt }, (err, stdout, stderr) => resolve({ err, stdout: String(stdout || ''), stderr: String(stderr || '') })));
let claudeCache = { at: 0, val: null, inflight: null };
function claudeStatusAsync() {
  if (claudeCache.val && Date.now() - claudeCache.at < 60000) return Promise.resolve(claudeCache.val);
  if (claudeCache.inflight) return claudeCache.inflight;
  claudeCache.inflight = (async () => {
    let val;
    if (!has('claude')) val = { installed: false, loggedIn: false };
    else {
      const r = await runAsync('claude', ['auth', 'status'], { shell: true, timeout: 15000 });
      try { const j = JSON.parse(r.stdout); val = { installed: true, loggedIn: !!j.loggedIn, email: j.email || '', org: j.orgName || '', plan: j.subscriptionType || '', expires: j.loginExpiresAt || '' }; } catch { val = { installed: true, loggedIn: false }; }
    }
    claudeCache = { at: Date.now(), val, inflight: null }; return val;
  })();
  return claudeCache.inflight;
}

// opens the browser sign-in; resolves when the CLI exits (it exits after the browser flow finishes)
let loginProc = null;
function claudeLogin() {
  try { if (loginProc) loginProc.kill(); } catch { /* already gone */ }
  return new Promise((resolve) => {
    // the CLI prints the sign-in address and opens the browser itself; if it cannot, the address is opened here as a new tab
    const p = spawn('claude', ['auth', 'login', '--claudeai'], { shell: true, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
    loginProc = p;
    let opened = false;
    const sniff = (b) => { const m = !opened && /https:\/\/[^\s"'<>\x00-\x1f]+/.exec(String(b)); if (m) { opened = true; try { require('electron').shell.openExternal(m[0]); } catch { /* the CLI's own browser launch is the fallback */ } } };
    p.stdout.on('data', sniff); p.stderr.on('data', sniff);
    const done = () => { if (loginProc === p) loginProc = null; claudeCache = { at: 0, val: null, inflight: null }; resolve(claudeStatus()); };
    p.on('exit', done); p.on('error', done);
    setTimeout(() => { try { p.kill(); } catch { /* already gone */ } }, 5 * 60 * 1000);
  });
}

// the code the browser shows when it cannot hand the sign-in back by itself: typed into the waiting CLI
function claudeLoginCode(code) {
  const c = String(code || '').trim();
  if (!c || !loginProc || !loginProc.stdin || loginProc.stdin.destroyed) return false;
  try { loginProc.stdin.write(c + '\n'); return true; } catch { return false; }
}

// Gemini on your Google plan, through Antigravity CLI (agy): Gemini CLI no longer serves personal Google accounts. `agy --print /usage` answers at
// once without spending tokens, and only succeeds when somebody is signed in
const agyPath = () => {
  const home = require('node:os').homedir();
  const own = path.join(home, '.gemini', 'bin', WIN ? 'agy.exe' : 'agy');
  if (fs.existsSync(own)) return own;
  return has('agy') ? 'agy' : '';
};
let gemCache = { at: 0, val: null };
function geminiStatus(fresh) {
  if (!fresh && gemCache.val && Date.now() - gemCache.at < 30000) return gemCache.val; // the start screen asks every 4 s and the check takes seconds
  const exe = agyPath();
  if (!exe) return (gemCache = { at: Date.now(), val: { installed: false, loggedIn: false, email: '' } }).val;
  const r = spawnSync(exe, ['--print', '/usage', '--output-format', 'json'], { encoding: 'utf8', windowsHide: true, timeout: 40000, cwd: require('node:os').homedir() });
  let loggedIn = false;
  try { loggedIn = JSON.parse(r.stdout).status === 'SUCCESS'; } catch { /* not signed in */ }
  return (gemCache = { at: Date.now(), val: { installed: true, loggedIn, email: '' } }).val;
}
// the CLI asks to sign in on its first start, so it opens in its own console window and the start screen notices by itself
function googleLogin() {
  const exe = agyPath();
  gemCache = { at: 0, val: null };
  if (!exe) return geminiStatus();
  try { openTerminal(exe); } catch { /* the page keeps showing the step */ }
  return { installed: true, loggedIn: false, email: '' };
}
// a skipped optional step is remembered and never offered again (the Setup and checks page still lists it)
const onboardingFile = () => path.join(require('node:os').homedir(), '.workov', 'onboarding.json');
function onboarding() { try { return JSON.parse(fs.readFileSync(onboardingFile(), 'utf8')) || {}; } catch { return {}; } }
function skip(key) {
  try { fs.mkdirSync(path.dirname(onboardingFile()), { recursive: true }); fs.writeFileSync(onboardingFile(), JSON.stringify({ ...onboarding(), [key]: true }, null, 2)); return true; } catch { return false; }
}
const googleSkip = () => skip('googleSkipped'), codexSkip = () => skip('codexSkipped');

// Codex on your ChatGPT plan: `codex login status` answers from this PC, without a model call
let codexCache = { at: 0, val: null };
function codexStatus(fresh) {
  if (!fresh && codexCache.val && Date.now() - codexCache.at < 30000) return codexCache.val;
  let val = { installed: false, loggedIn: false };
  if (has('codex')) { const r = spawnSync('codex', ['login', 'status'], { encoding: 'utf8', windowsHide: true, shell: true, timeout: 15000 }); val = { installed: true, loggedIn: r.status === 0 }; }
  return (codexCache = { at: Date.now(), val }).val;
}
// the sign-in runs in a console window of its own and opens the browser; the start screen notices by itself
function codexLogin() {
  codexCache = { at: 0, val: null };
  if (!has('codex')) return codexStatus();
  try { openTerminal('codex', ['login']); } catch { /* the page keeps showing the step */ }
  return { installed: true, loggedIn: false };
}


// at least one project is registered (a clone under <data folder>/fleets; the hub itself is never a project)
function hasProject() {
  try {
    const list = JSON.parse(fs.readFileSync(path.join(require('node:os').homedir(), '.workov', 'fleets.json'), 'utf8'));
    return (Array.isArray(list) ? list : []).some((f) => f && f.root && fs.existsSync(f.root));
  } catch { return false; }
}

function checks(cfg) {
  const claude = claudeStatus();
  const gem = geminiStatus(), skipped = !!onboarding().googleSkipped, cx = codexStatus(), cxSkipped = !!onboarding().codexSkipped;
  const fleetOk = fs.existsSync(path.join(cfg.fleet, 'specs', 'worker-fleet.config.json'));
  const list = [
    { id: 'claude', name: 'Claude account', required: true, ok: claude.loggedIn, detail: claude.loggedIn ? `${claude.email}${claude.plan ? ' · ' + claude.plan : ''}${claude.org ? ' · ' + claude.org : ''}` : claude.installed ? 'Not signed in' : 'Claude Code is not installed', hint: claude.installed ? 'Sign in with your Claude account (chat, planner and designer use it)' : 'Install Claude Code, then sign in', action: claude.installed ? 'claude-login' : 'link', link: 'https://claude.com/download' },
    { id: 'git', name: WIN ? 'Git Bash' : 'Git and bash', required: true, ok: !!gitBash() && (WIN || has('git')), detail: gitBash() && (WIN || has('git')) ? 'found' : 'missing', hint: 'The fleet scripts run in bash and use git', action: 'link', link: 'https://git-scm.com/downloads' },
    { id: 'python', name: 'Python 3', required: true, ok: has(python()), detail: has(python()) ? ver(python(), ['--version']) : 'missing', hint: 'The dashboard server is Python', action: 'link', link: 'https://www.python.org/downloads/' },
    { id: 'node', name: 'Node.js', required: true, ok: has('node'), detail: has('node') ? ver('node', ['--version']) : 'missing', hint: 'Patches and the planner use Node', action: 'link', link: 'https://nodejs.org/' },
    { id: 'opencode', name: 'OpenCode', required: true, ok: has('opencode'), detail: has('opencode') ? 'found' : 'missing', hint: 'Workers run on OpenCode (npm i -g opencode-ai)', action: 'link', link: 'https://opencode.ai/docs/' },
    { id: 'fleet', name: 'A project', required: true, ok: fleetOk && hasProject(), detail: fleetOk && hasProject() ? 'hub ' + cfg.fleet : 'Add the repository the fleet will work on', hint: 'The hub (dashboard and router) and the fleet of the project are created for you; your repository is not touched', action: 'add-project' },
    { id: 'google', name: 'Google account (Gemini via Antigravity)', required: false, ok: gem.loggedIn, skipped, detail: gem.loggedIn ? 'signed in' : skipped ? 'skipped' : gem.installed ? 'Not signed in' : 'Antigravity CLI is not installed', hint: 'Optional: run implementing workers on your Google AI plan (Gemini through Antigravity CLI)', action: gem.installed ? 'google-login' : 'link', link: 'https://antigravity.google/docs/cli/install' },
    { id: 'codex', name: 'ChatGPT account (Codex)', required: false, ok: cx.loggedIn, skipped: cxSkipped, detail: cx.loggedIn ? 'signed in' : cxSkipped ? 'skipped' : cx.installed ? 'Not signed in' : 'Codex CLI is not installed (npm install -g @openai/codex)', hint: 'Optional: run workers, the router or the desktop pet on your ChatGPT plan', action: cx.installed ? 'codex-login' : 'link', link: 'https://learn.chatgpt.com/docs/codex/cli' },
    { id: 'cloudflared', name: 'cloudflared (phone link)', required: false, ok: has('cloudflared'), detail: has('cloudflared') ? 'found' : 'optional', hint: 'Only needed to open the dashboard on your phone', action: 'link', link: 'https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/' },
  ];
  return { items: list, ready: list.filter((x) => x.required).every((x) => x.ok), claude, offer: [!gem.loggedIn && !skipped && 'google', !cx.loggedIn && !cxSkipped && 'codex'].filter(Boolean) };
}

const claudeForget = () => { claudeCache = { at: 0, val: null, inflight: null }; };
module.exports = { claudeForget, googleLogin, googleSkip, codexStatus, codexLogin, codexSkip, geminiStatus, checks, claudeStatus, claudeStatusAsync, claudeLogin, claudeLoginCode, gitBash };
