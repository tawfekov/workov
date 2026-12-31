// First-run checks for the Workeve app (main process): what is installed, whether Claude is signed in, and the sign-in itself.
'use strict';
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const { WIN, has, which, python, bash: gitBash, openTerminal } = require('./platform');
// Nothing on the start screen may wait inside the main process: it asks every few seconds, and one slow program would freeze every window. So each
// check is a background process; whoever asks meanwhile gets the same run, and a good answer is kept longer than a bad one.
function probe(run, good, bad = 3000) { let at = 0, val = null, now = null; const f = (fresh) => { if (now) return now; if (!fresh && val && Date.now() - at < (val.ok ? good : bad)) return Promise.resolve(val); const p = now = run().then((v) => { if (now === p) { at = Date.now(); val = v; now = null; } return v; }); return p; }; f.last = () => val; f.forget = () => { val = null; now = null; }; return f; }
const versions = new Map();
const ver = async (cmd, args) => { if (!versions.get(cmd)) { const r = await runAsync(cmd, args, { timeout: 10000 }); versions.set(cmd, r.err ? '' : (r.stdout || r.stderr).trim().split('\n')[0].slice(0, 40)); } return versions.get(cmd); };

// `claude auth status` prints JSON; it needs no network and returns in well under a second. It runs beside the app, not in it: the chat asks every few minutes and on every focus, and a synchronous spawn here
// stalls every window of the app while it runs
const { execFile } = require('node:child_process');
const runAsync = (cmd, args, opt) => new Promise((resolve) => execFile(cmd, args, { encoding: 'utf8', windowsHide: true, ...opt }, (err, stdout, stderr) => resolve({ err, stdout: String(stdout || ''), stderr: String(stderr || '') })));
let claudeCache = { at: 0, val: null, inflight: null };
const claudeForget = () => { claudeCache = { at: 0, val: null, inflight: null }; };
function claudeStatusAsync() {
  if (claudeCache.val && Date.now() - claudeCache.at < 60000) return Promise.resolve(claudeCache.val);
  if (claudeCache.inflight) return claudeCache.inflight;
  // Missing CLI resolves synchronously. Keep this request even when its
  // result replaces the cache before the caller gets the promise.
  const current = claudeCache;
  current.inflight = (async () => {
    let val;
    if (!has('claude')) val = { installed: false, loggedIn: false };
    else {
      const r = await runAsync('claude', ['auth', 'status'], { shell: WIN, timeout: 15000 });
      try { const j = JSON.parse(r.stdout); val = { installed: true, loggedIn: !!j.loggedIn, email: j.email || '', org: j.orgName || '', plan: j.subscriptionType || '', expires: j.loginExpiresAt || '' }; } catch { val = { installed: true, loggedIn: false }; }
    }
    if (claudeCache === current) claudeCache = { at: Date.now(), val, inflight: null };
    return val;
  })();
  return current.inflight;
}

// opens the browser sign-in; resolves when the CLI exits (it exits after the browser flow finishes)
let loginProc = null;
function stopLogin() {
  try { loginProc?.kill(); } catch { /* already gone */ }
}
function claudeLogin(openExternal = (url) => require('electron').shell.openExternal(url)) {
  stopLogin();
  return new Promise((resolve) => {
    // the CLI prints the sign-in address and opens the browser itself; if it cannot, the address is opened here as a new tab
    const p = spawn('claude', ['auth', 'login', '--claudeai'], { shell: WIN, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
    loginProc = p;
    let opened = false;
    const sniff = (b) => {
      const m = !opened && /https:\/\/[^\s"'<>\x00-\x1f]+/.exec(String(b));
      if (!m) return;
      opened = true;
      // The CLI's own browser launch remains the fallback.
      Promise.resolve().then(() => openExternal(m[0])).catch(() => {});
    };
    p.stdout.on('data', sniff); p.stderr.on('data', sniff);
    const timer = setTimeout(() => { if (loginProc === p) stopLogin(); }, 5 * 60 * 1000);
    const done = () => { clearTimeout(timer); if (loginProc === p) loginProc = null; claudeForget(); claudeCheck.forget(); resolve(claudeStatusAsync()); };
    p.on('exit', done); p.on('error', done);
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
  // Use the same executable as the dashboard and worker dispatcher.
  const exe = which('agy');
  if (exe) return exe;
  const home = require('node:os').homedir();
  const own = path.join(home, '.gemini', 'bin', WIN ? 'agy.exe' : 'agy');
  return fs.existsSync(own) ? own : '';
};
const geminiStatus = probe(async () => {
  const exe = agyPath(); if (!exe) return { ok: false, installed: false, loggedIn: false, email: '' };
  const r = await runAsync(exe, ['--print', '/usage', '--output-format', 'json'], { timeout: 40000, cwd: require('node:os').homedir() }); let loggedIn = false;
  try { loggedIn = JSON.parse(r.stdout).status === 'SUCCESS'; } catch { /* not signed in */ }
  return { ok: loggedIn, installed: true, loggedIn, email: '' };
}, 10 * 60000, 30000);
// the CLI asks to sign in on its first start, so it opens in its own console window and the start screen notices by itself
function googleLogin() {
  const exe = agyPath();
  geminiStatus.forget();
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
const codexStatus = probe(async () => { if (!has('codex')) return { ok: false, installed: false, loggedIn: false }; const r = await runAsync('codex', ['login', 'status'], { shell: WIN, timeout: 15000 }); return { ok: !r.err, installed: true, loggedIn: !r.err }; }, 10 * 60000);
// the sign-in runs in a console window of its own and opens the browser; the start screen notices by itself
function codexLogin() {
  codexStatus.forget();
  if (!has('codex')) return codexStatus();
  try { openTerminal('codex', ['login']); } catch { /* the page keeps showing the step */ }
  return { installed: true, loggedIn: false };
}


// at least one project is registered (a clone under <data folder>/fleets; the hub itself is never a project)
function hasProject() {
  try {
    const list = JSON.parse(fs.readFileSync(path.join(require('node:os').homedir(), '.workov', 'fleets.json'), 'utf8').replace(/^\uFEFF/, ''));
    return (Array.isArray(list) ? list : []).some((f) => f && f.root && fs.existsSync(f.root));
  } catch { return false; }
}

const claudeCheck = probe(async () => { claudeForget(); const v = await claudeStatusAsync(); return { ...v, ok: v.loggedIn }; }, 60000);
// a slow answer does not hold the screen: the step says it is being checked, and the next round has the answer
const soon = (check, ms = 6000) => { let t; return Promise.race([check(), new Promise((ok) => { t = setTimeout(() => ok(check.last() || { installed: true, loggedIn: false, checking: true }), ms); })]).finally(() => clearTimeout(t)); };
async function checks(cfg) {
  const [claude, gem, cx, pyVer, nodeVer] = await Promise.all([claudeCheck(), soon(geminiStatus), soon(codexStatus), has(python()) ? ver(python(), ['--version']) : '', has('node') ? ver('node', ['--version']) : '']);
  const skipped = !!onboarding().googleSkipped, cxSkipped = !!onboarding().codexSkipped;
  const fleetOk = fs.existsSync(path.join(cfg.fleet, 'specs', 'worker-fleet.config.json'));
  const list = [
    { id: 'claude', name: 'Claude account', required: true, ok: claude.loggedIn, detail: claude.loggedIn ? `${claude.email}${claude.plan ? ' · ' + claude.plan : ''}${claude.org ? ' · ' + claude.org : ''}` : claude.installed ? 'Not signed in' : 'Claude Code is not installed', hint: claude.installed ? 'Sign in with your Claude account (chat, planner and designer use it)' : 'Install Claude Code, then sign in', action: claude.installed ? 'claude-login' : 'link', link: 'https://claude.com/download' },
    { id: 'git', name: WIN ? 'Git Bash' : 'Git and bash', required: true, ok: !!gitBash() && (WIN || has('git')), detail: gitBash() && (WIN || has('git')) ? 'found' : 'missing', hint: 'The fleet scripts run in bash and use git', action: 'link', link: 'https://git-scm.com/downloads' },
    { id: 'python', name: 'Python 3', required: true, ok: has(python()), detail: has(python()) ? pyVer : 'missing', hint: 'The dashboard server is Python', action: 'link', link: 'https://www.python.org/downloads/' },
    { id: 'node', name: 'Node.js', required: true, ok: has('node'), detail: has('node') ? nodeVer : 'missing', hint: 'Patches and the planner use Node', action: 'link', link: 'https://nodejs.org/' },
    { id: 'opencode', name: 'OpenCode', required: true, ok: has('opencode'), detail: has('opencode') ? 'found' : 'missing', hint: 'Workers run on OpenCode (npm i -g opencode-ai)', action: 'link', link: 'https://opencode.ai/docs/' },
    { id: 'fleet', name: 'A project', required: true, ok: fleetOk && hasProject(), detail: fleetOk && hasProject() ? 'hub ' + cfg.fleet : 'Add the repository the fleet will work on', hint: 'The hub (dashboard and router) and the fleet of the project are created for you; your repository is not touched', action: 'add-project' },
    { id: 'google', name: 'Google account (Gemini via Antigravity)', required: false, ok: gem.loggedIn, skipped, detail: gem.loggedIn ? 'signed in' : gem.checking ? 'checking…' : skipped ? 'skipped' : gem.installed ? 'Not signed in' : 'Antigravity CLI is not installed', hint: 'Optional: run implementing workers on your Google AI plan (Gemini through Antigravity CLI)', action: gem.installed ? 'google-login' : 'link', link: 'https://antigravity.google/docs/cli/install' },
    { id: 'codex', name: 'ChatGPT account (Codex)', required: false, ok: cx.loggedIn, skipped: cxSkipped, detail: cx.loggedIn ? 'signed in' : cx.checking ? 'checking…' : cxSkipped ? 'skipped' : cx.installed ? 'Not signed in' : 'Codex CLI is not installed (npm install -g @openai/codex)', hint: 'Optional: run workers, the router or the desktop pet on your ChatGPT plan', action: cx.installed ? 'codex-login' : 'link', link: 'https://learn.chatgpt.com/docs/codex/cli' },
    { id: 'cloudflared', name: 'cloudflared (phone link)', required: false, ok: has('cloudflared'), detail: has('cloudflared') ? 'found' : 'optional', hint: 'Only needed to open the dashboard on your phone', action: 'link', link: 'https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/' },
  ];
  return { items: list, ready: list.filter((x) => x.required).every((x) => x.ok), claude, offer: [!gem.loggedIn && !gem.checking && !skipped && 'google', !cx.loggedIn && !cx.checking && !cxSkipped && 'codex'].filter(Boolean) };
}

module.exports = { claudeForget, googleLogin, googleSkip, codexStatus, codexLogin, codexSkip, geminiStatus, checks, claudeStatusAsync, claudeLogin, claudeLoginCode, stopLogin, gitBash };
