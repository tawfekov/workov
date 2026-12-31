// The one start screen. It checks everything while it loads, starts the fleet when all is well and goes straight to the
// dashboard in this same window. Only when a required step is missing does it turn into the onboarding list.
'use strict';
const $ = (id) => document.getElementById(id);
const force = /[?&]force=1/.test(location.search);
let busy = false, launching = false, timer = 0, offering = [];
const SKIP = { google: 'googleSkip', codex: 'codexSkip' }; // the optional accounts, each offered once
function h(tag, cls, text, parent) { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; if (parent) parent.append(n); return n; }
const PENDING = ['Claude account', 'Git Bash', 'Python 3', 'Node.js', 'OpenCode', 'Fleet folder'];

function pending() {
  const list = $('list'); list.replaceChildren();
  for (const n of PENDING) { const row = h('div', 'step', null, list); h('span', 'mark', '·', row); const i = h('div', 'info', null, row); h('b', null, n, i); }
}
function rows(r) {
  const list = $('list'); list.replaceChildren();
  for (const it of r.items) {
    if (r.ready && !force && (it.ok || !r.offer.includes(it.id))) continue; // ready: only the optional accounts may still be shown, once
    const optional = !it.required && !!r.guidance;
    const row = h('div', 'step ' + (it.ok ? 'ok' : optional ? '' : 'bad') + (it.id === 'claude' && !optional ? ' primary' : ''), null, list);
    row.setAttribute('role', 'listitem');
    h('span', 'mark', it.ok ? '✓' : it.required ? '!' : '–', row);
    const info = h('div', 'info', null, row), t = h('b', null, it.name, info); if (!it.required) h('span', 'opt', 'optional', t);
    h('span', null, it.ok ? it.detail : it.hint + (it.detail ? ' · ' + it.detail : ''), info);
    if (!it.ok) {
      const label = { 'claude-login': 'Sign in to Claude', link: 'Get it', 'google-login': 'Connect to Google', 'codex-login': 'Connect to ChatGPT', 'pick-fleet': 'Choose folder', 'add-project': 'Add a project' }[it.action];
      const b = h('button', 'btn' + (it.id === 'claude' && !optional ? ' primary' : ''), label, row); b.type = 'button';
      b.onclick = async () => {
        if (busy) return; busy = true; b.disabled = true;
        if (it.action === 'google-login' || it.action === 'codex-login') { /* handled below */ }
        else if (it.action === 'claude-login') { $('msg').textContent = 'Finish signing in in your browser…'; await fleetSetup.claudeLogin(); $('msg').textContent = ''; }
        else if (it.action === 'pick-fleet') await fleetSetup.pickFleet(); else if (it.action === 'add-project') await fleetSetup.addProject(); else await fleetSetup.open(it.link);
        if (it.action === 'google-login') { $('msg').textContent = 'Choose “Login with Google” in the window that opened…'; await fleetSetup.googleLogin(); }
        if (it.action === 'codex-login') { $('msg').textContent = 'Finish signing in with ChatGPT in your browser…'; await fleetSetup.codexLogin(); }
        busy = false; check();
      };
      if (SKIP[it.id] && !it.skipped) {
        const sk = h('button', 'btn', 'Skip', row); sk.type = 'button';
        sk.onclick = async () => { if (busy) return; busy = true; sk.disabled = true; await fleetSetup[SKIP[it.id]](); busy = false; check(); };
      }
    }
  }
}
async function launch() {
  if (launching) return; launching = true; clearInterval(timer);
  $('title').textContent = 'Starting ' + window.APP_NAME; $('lead').textContent = 'Opening the dashboard…'; $('bar').hidden = false;
  const r = await fleetSetup.launch();
  if (r && r.ok) return; // the window is already moving to the dashboard
  launching = false; $('bar').hidden = true; $('lead').textContent = 'The dashboard did not start in time. Check Python and the fleet folder, then try again.'; $('foot').hidden = false; timer = setInterval(check, 4000);
}
let asking = false; // one round at a time
async function check() {
  if (busy || launching || asking) return;
  asking = true; const r = await fleetSetup.checks().finally(() => { asking = false; }); if (!r || busy || launching) return;
  offering = [];
  if (r.ready && !force && !r.offer.length) { rows(r); return launch(); }
  if (r.ready && !force) { // everything required is in place: offer the optional accounts once, then continue
    $('bar').hidden = true; $('foot').hidden = false; rows(r);
    $('title').textContent = r.offer.length > 1 ? 'Optional accounts' : 'One optional step'; $('lead').textContent = 'Connect another account to run agents on its plan, or skip. You will not be asked again; you can still connect later on the Providers page.';
    offering = r.offer; $('go').hidden = false; $('go').textContent = 'Continue without it'; if (!timer) timer = setInterval(check, 4000); return;
  }
  $('bar').hidden = true; $('foot').hidden = false; rows(r);
  $('title').textContent = r.ready ? 'Setup and checks' : 'Let’s finish setting up';
  $('lead').textContent = r.guidance || (r.ready ? 'Everything required is in place.' : r.claude.loggedIn ? 'A required tool is missing. Fix it below and this screen continues by itself.' : 'Claude comes first: the chat, planner and designer run on your Claude account. This screen continues by itself when each step is done.');
  $('go').textContent = 'Open the dashboard'; $('go').hidden = !r.ready; if (!timer) timer = setInterval(check, 4000);
}
// theme and light/dark: the same saved choice the chat uses (chat-boot.js reads it before the first paint)
(function () {
  const root = document.documentElement, btn = $('theme'), themes = ['workov', 'andon', 'cyberpunk'], names = { workov: 'Workov', andon: 'Andon', cyberpunk: 'Cyberpunk' };
  const label = () => { btn.textContent = 'Theme: ' + (names[root.dataset.theme] || 'Workov'); $('mode').textContent = root.dataset.mode === 'light' ? 'Dark mode' : 'Light mode'; };
  const save = () => { try { localStorage.setItem('chat.theme', root.dataset.theme); localStorage.setItem('chat.mode', root.dataset.mode); } catch { /* not saved */ } };
  btn.onclick = () => { root.dataset.theme = themes[(themes.indexOf(root.dataset.theme) + 1) % themes.length]; save(); label(); };
  $('mode').onclick = () => { root.dataset.mode = root.dataset.mode === 'light' ? 'dark' : 'light'; save(); label(); };
  label();
})();
$('recheck').onclick = check;
$('notify').onclick = () => fleetSetup.testNotification();
$('go').onclick = async () => { for (const id of offering) await fleetSetup[SKIP[id]](); force ? fleetSetup.launch() : launch(); };
window.addEventListener('focus', check); // coming back from the browser or an installer re-checks by itself
pending(); check();
