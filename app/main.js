// Workeve: Windows launcher (stage 1).
// - starts with Windows (tray), keeps the dashboard + router loop + tunnel running through the fleet's own
//   start-dashboard.sh (it is idempotent: it reuses a healthy server), restarts them if they die
// - shows the dashboard in its own window (it is the same page as on the phone, loaded from this computer)
// - tray: open, status, pause all, restart router, start with Windows, quit; notifications for provider problems
// The window loads only 127.0.0.1; the dashboard token is read by this process and never given to the page.
'use strict';
const { app, BrowserWindow, Tray, Menu, Notification, shell, nativeImage, dialog, ipcMain, WebContentsView } = require('electron');
const { createEngine } = require('./chat-engine');
const setup = require('./setup');
const { createBridge } = require('./chat-bridge');
const path = require('node:path');
const fs = require('node:fs');
const http = require('node:http');
const { spawn, spawnSync } = require('node:child_process');

// The one place the app's own display name comes from: package.json's "productName" (also what electron-builder
// names the installer, the Start Menu shortcut and the Apps list entry — change it there, nowhere else, then rebuild).
const PKG = require('./package.json');
const APP_NAME = PKG.productName || 'Workov';
const SELFTEST = process.argv.includes('--selftest');
let START_HIDDEN = process.argv.includes('--hidden'); // on macOS also when it was opened at sign-in (known once the app is ready)
// WV_TEST_DIR gives tests their own data, config and instance lock, so they never touch an installed copy
if (process.env.WV_TEST_DIR) app.setPath('userData', path.join(process.env.WV_TEST_DIR, 'userData'));
// This folder name stays fixed across rebrands on purpose, so settings and logins are never lost on a rename.
const CFG_FILE = path.join(process.env.WV_TEST_DIR || app.getPath('appData'), 'Workeve', 'config.json');
// the neutral hub: dashboard, router loop, shared config and token. It belongs to no project (projects are clones in <data folder>/fleets).
// Where the data folders live is resolved once, first thing (WORKOV_HOME, else ~/.workov/location.json, else ~/Workov) and exported to every child process.
const WORKOV = require('./workov-home').apply();
const HUB_DIR = path.normalize(WORKOV.hub);
const DEFAULTS = { fleet: HUB_DIR, autostart: false };

// the app used to be called Workov Fleet: keep its settings
const OLD_CFG = path.join(path.dirname(path.dirname(CFG_FILE)), 'EjadFleet', 'config.json');
if (!fs.existsSync(CFG_FILE) && fs.existsSync(OLD_CFG)) { try { fs.mkdirSync(path.dirname(CFG_FILE), { recursive: true }); fs.copyFileSync(OLD_CFG, CFG_FILE); } catch { /* starts fresh */ } }
let cfg = { ...DEFAULTS };
try { cfg = { ...DEFAULTS, ...JSON.parse(fs.readFileSync(CFG_FILE, 'utf8')) }; } catch { /* first run */ }
// a saved hub path from before the data location was a setting (<home>/Workov/hub) follows the setting
if (path.normalize(String(cfg.fleet || '')).toLowerCase() === path.normalize(WORKOV.legacyHub).toLowerCase()) cfg.fleet = HUB_DIR;
const saveCfg = () => { fs.mkdirSync(path.dirname(CFG_FILE), { recursive: true }); fs.writeFileSync(CFG_FILE, JSON.stringify(cfg, null, 2)); };

let pet = null; // the desktop pet (pet/index.js)
let win = null, tray = null, quitting = false, lastStart = 0, lastNotified = '', status = { text: 'starting…', ok: false };

// ---------- the fleet folder ----------
function fleetJson(rel) { try { return JSON.parse(fs.readFileSync(path.join(cfg.fleet, rel), 'utf8').replace(/^\uFEFF/, '')); } catch { return null; } }
function port() { const c = fleetJson('specs/worker-fleet.config.json'); return (c && c.dashboard && Number(c.dashboard.port)) || 3080; }
function token() { const a = fleetJson('job/dashboard-auth.json'); return a && a.authToken || ''; }
// This window is the owner's own: hand it the full-access token through the dashboard's own one-time bootstrap
// (?token=... -> stored in localStorage, then stripped from the URL by the page itself), so it opens already signed
// in instead of showing PIN REQUIRED. Never done for a remote visitor — this only ever runs inside this app.
function dashboardUrl() { const t = token(); return `http://127.0.0.1:${port()}/` + (t ? `?token=${encodeURIComponent(t)}` : ''); }
const plat = require('./platform'); plat.fixPath(); const gitBash = plat.bash;

function prerequisites() {
  const { has } = plat;
  return [
    ['Fleet folder', fs.existsSync(path.join(cfg.fleet, 'specs', 'worker-fleet.config.json')), 'Pick the fleet folder (tray menu)'],
    ['Git and bash', !!gitBash(), 'Install Git'],
    ['Python', has(plat.python()), 'Install Python 3'],
    ['Node', has('node'), 'Install Node.js'],
    ['OpenCode', has('opencode'), 'Install OpenCode (pnpm add -g opencode)'],
    ['Claude Code', has('claude'), 'Install Claude Code (needed for chat, planner, designer)'],
    ['cloudflared', has('cloudflared'), 'Install cloudflared (only for the phone link)'],
  ].map(([name, ok, hint]) => ({ name, ok, hint }));
}

// ---------- talking to the dashboard ----------
function request(method, p, body) {
  return new Promise((resolve) => {
    const data = body ? JSON.stringify(body) : null;
    const headers = { 'content-type': 'application/json' };
    if (method === 'POST') { headers.authorization = 'Bearer ' + token(); headers.origin = `http://127.0.0.1:${port()}`; if (data) headers['content-length'] = Buffer.byteLength(data); }
    const req = http.request({ host: '127.0.0.1', port: port(), path: p, method, headers, timeout: 5000 }, (res) => {
      let raw = ''; res.on('data', (d) => (raw += d)); res.on('end', () => { let j = null; try { j = JSON.parse(raw); } catch { /* not json */ } resolve({ status: res.statusCode, json: j }); });
    });
    req.on('timeout', () => { req.destroy(); resolve({ status: 0, json: null }); });
    req.on('error', () => resolve({ status: 0, json: null }));
    if (data) req.write(data);
    req.end();
  });
}
const get = (p) => request('GET', p);
const act = (action, extra) => request('POST', '/api/action', { action, ...(extra || {}) });

function startServices() {
  if (quitting) return; // nothing is started again while Workov closes
  if (Date.now() - lastStart < 45000) return; // never hammer: start-dashboard.sh needs a moment
  const bash = gitBash();
  if (!bash || !fs.existsSync(path.join(cfg.fleet, '.claude', 'scripts', 'start-dashboard.sh'))) return;
  lastStart = Date.now();
  fs.mkdirSync(path.dirname(CFG_FILE), { recursive: true });
  const logPath = path.join(path.dirname(CFG_FILE), 'launcher.log');
  const stamp = () => new Date().toISOString();
  const append = (line) => { try { fs.appendFileSync(logPath, `[${stamp()}] ${line}\n`); } catch { /* best effort */ } };
  append('spawning: ' + bash + ' .claude/scripts/start-dashboard.sh (cwd ' + cfg.fleet + ')');
  // Windows note: `detached: true` with inherited raw-fd stdio can silently fail to actually run the child (no error,
  // no exit, no output — observed on this machine). Not detaching is fine here: we .unref() right away, so this
  // process exiting never waits on the child; windowsHide keeps it from flashing a console.
  let child;
  try {
    child = spawn(bash, ['.claude/scripts/start-dashboard.sh'], { cwd: cfg.fleet, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
  } catch (e) {
    append('spawn threw: ' + String((e && e.message) || e));
    return;
  }
  child.stdout.on('data', (d) => append('[out] ' + String(d).trimEnd()));
  child.stderr.on('data', (d) => append('[err] ' + String(d).trimEnd()));
  child.on('error', (e) => append('spawn error event: ' + String((e && e.message) || e)));
  child.on('exit', (code, sig) => append(`exited: code=${code} signal=${sig}`));
  child.unref();
}

// ---------- status, tray, notifications ----------
function toast(title, body, onClick) {
  if (!Notification.isSupported()) return;
  const n = new Notification({ title, body, icon: path.join(__dirname, 'icon.png') }); n.on('click', onClick || open); n.show();
}
function notify(key, title, body) {
  if (key === lastNotified) return;
  lastNotified = key; toast(title, body);
}
let wasWorking = null, lastPending = '';
async function watchTickets(o) {
  const now = new Set((o && o.working) || []);
  if (wasWorking) for (const id of wasWorking) if (!now.has(id)) toast('Ticket ' + id + ' stopped building', 'Open the board to see whether it finished or needs you.');
  wasWorking = now;
  const f = await get('/api/wv/failover'), p = f.json && f.json.pending;
  const key = p ? JSON.stringify(p).slice(0, 80) : '';
  if (key && key !== lastPending) toast('Model switch waiting for you', 'The failover watchdog suggests a change. Open Providers to apply or dismiss it.');
  lastPending = key;
}
async function poll() {
  if (quitting) return false;
  const r = await get('/api/wv/router');
  if (r.status !== 200 || !r.json) { status = { text: 'dashboard not running: starting it…', ok: false }; startServices(); updateTray(); return false; }
  // the fleet was running when Workov was quit: switch it on again
  if (cfg.resumeFleet && (await act('wv_fleet_start')).status === 200) { delete cfg.resumeFleet; saveCfg(); }
  const o = await get('/api/wv/overview');
  const working = (o.json && o.json.working) || [];
  const issue = o.json && o.json.issue;
  watchTickets(o.json).catch(() => {});
  status = { text: `router ${r.json.state}${working.length ? ` · building ${working.join(', ')}` : ''}`, ok: true, state: r.json.state, issue };
  if (issue) notify('issue:' + issue.message.slice(0, 40), 'Provider problem', issue.message.slice(0, 160));
  else if (r.json.state === 'stuck') notify('stuck', 'Router looks stuck', 'Open the dashboard to restart it (the watchdog restarts it after 12 minutes).');
  else lastNotified = '';
  updateTray();
  // the dashboard may have moved to another port since this window loaded (a restart can pick the next free one):
  // follow it instead of staying on an address that no longer answers
  try { const cur = win && win.webContents.getURL(); if (cur && /^http:\/\/127\.0\.0\.1:\d+\//.test(cur) && new URL(cur).port !== String(port())) win.loadURL(dashboardUrl()); } catch { /* window is closing */ }
  return true;
}
let hiddenAt = 0;
const STALE_MS = 2 * 60 * 1000; // a window left in the tray this long reloads before it's shown again
function open() {
  if (!win) { createWindow(); win.show(); win.focus(); return; }
  const stale = hiddenAt && Date.now() - hiddenAt > STALE_MS;
  if (stale && /^http:\/\/127\.0\.0\.1:/.test(win.webContents.getURL())) win.webContents.reloadIgnoringCache();
  hiddenAt = 0; growWindow();
  if (win.isMinimized()) win.restore();
  win.show(); win.focus();
  if (pet) pet.mainShown();
}
function menu() {
  return Menu.buildFromTemplate([
    { label: 'Open ' + APP_NAME, click: open },
    { label: 'Open chat in its own window', click: openChat },
    { label: status.text, enabled: false },
    { type: 'separator' },
    { label: 'Pause all', click: () => act('wv_pause_all') },
    { label: 'Start fleet', click: () => act('wv_fleet_start') },
    { label: 'Restart router (fresh session)', click: () => act('wv_router_restart') },
    { type: 'separator' },
    { label: plat.WIN ? 'Start with Windows' : 'Start when I sign in', type: 'checkbox', checked: !!cfg.autostart, click: (i) => { cfg.autostart = i.checked; saveCfg(); applyLoginItem(); } },
    { label: 'Add project…', click: () => addProject(win) },
    { label: 'Choose fleet folder…', click: chooseFleet },
    { label: 'Chat from the phone link', type: 'checkbox', checked: cfg.remoteChat !== false, click: (i) => { cfg.remoteChat = i.checked; saveCfg(); } },
    { label: 'Background processes…', click: openProcesses },
    ...(pet ? [{ label: 'Desktop pet', type: 'checkbox', checked: pet.cfg().enabled, click: (i) => { pet.change({ enabled: i.checked }); if (i.checked && !cfg.petSeen) { cfg.petSeen = true; saveCfg(); pet.settings('Voice'); } } }, { label: 'Pet settings…', click: () => pet.settings() }] : []),
    { label: 'Setup & checks…', click: openSetup },
    { label: 'About ' + APP_NAME, click: openAbout },
    { type: 'separator' },
    { label: 'Quit ' + APP_NAME + '…', click: () => confirmQuit() },
  ]);
}
// ---------- quit: everything of Workov stops, after a warning ----------
let askingQuit = false;
function startPet() {
  try {
    pet = require('./pet').createPet({
      dataDir: path.dirname(CFG_FILE), modelsDir: path.join(WORKOV.root, 'pet-models'), home: require('node:os').homedir(), cfgOf: () => cfg.pet, saveCfg: (c) => { cfg.pet = c; saveCfg(); updateTray(); },
      sdk: () => import('@anthropic-ai/claude-agent-sdk'), claudePath: bundledClaude(), get, act, main: () => (win && !win.isDestroyed() && /^http:\/\/127\.0\.0\.1:/.test(win.webContents.getURL()) ? win : null), chatPage: () => (chatView && chatViewShown && win && win.isVisible() && !chatView.webContents.isDestroyed() ? chatView.webContents : null), showMain: () => { if (!win || !win.isVisible() || win.isMinimized()) open(); },
      chat: async (text) => { await new Promise((r) => setTimeout(r, 900)); if (!engine) throw new Error('Chat is not ready.'); await engine.say({ text }); }, addProject: () => addProject(win),
      log: (l) => { try { fs.appendFileSync(path.join(path.dirname(CFG_FILE), 'launcher.log'), `[${new Date().toISOString()}] ${l}\n`); } catch { /* best effort */ } },
    });
  } catch (e) { pet = null; console.error('pet: ' + ((e && e.stack) || e)); } // the app works without it
}
async function confirmQuit(parent) {
  if (askingQuit || quitting) return;
  askingQuit = true;
  const building = [...(wasWorking || [])];
  const box = { type: 'warning', buttons: ['Cancel', 'Quit and stop everything'], defaultId: 0, cancelId: 0, noLink: true, title: 'Quit ' + APP_NAME, message: 'Quit ' + APP_NAME + ' and stop everything?',
    detail: (building.length ? 'Building now: ' + building.join(', ') + '.\n\n' : '') + 'All agents, the router, the dashboard, the phone link and the OpenCode service will stop. Dev servers and tests running inside your project folders stop too.\n\nUnfinished work stays in its ticket folder, and the fleet continues the next time you open ' + APP_NAME + '.\n\nTo keep it working in the background, close the window instead.' };
  const r = await (parent && parent.isVisible() ? dialog.showMessageBox(parent, box) : dialog.showMessageBox(box));
  askingQuit = false;
  if (r.response !== 1) return;
  quitting = true;
  toast('Closing ' + APP_NAME, 'Stopping the agents and services. This can take a minute.');
  if (tray) { tray.setToolTip(APP_NAME + ': closing…'); tray.setContextMenu(Menu.buildFromTemplate([{ label: 'Closing ' + APP_NAME + '…', enabled: false }])); }
  if (!fs.existsSync(path.join(cfg.fleet, 'job', 'fleet-off'))) { cfg.resumeFleet = true; saveCfg(); } // saved first: a quit that is cut short must not leave the fleet off
  if (pet) pet.stop();
  for (const w of BrowserWindow.getAllWindows()) w.hide();
  await Promise.race([request('POST', '/api/ws/pty/killall', {}), new Promise((ok) => setTimeout(ok, 2000))]); // while the dashboard still answers
  const res = await require('./quit-all').quitAll({ hub: cfg.fleet, port: port(), bash: gitBash(), home: require('node:os').homedir(), snapshot: procs.snapshot,
    log: (l) => { try { fs.appendFileSync(path.join(path.dirname(CFG_FILE), 'launcher.log'), `[${new Date().toISOString()}] quit: ${l}\n`); } catch { /* best effort */ } } });
  if (!res.agents || !res.left || res.left.length) await dialog.showMessageBox({ type: 'warning', title: APP_NAME, message: 'Some parts may still be running', detail: 'Details are in ' + path.join(path.dirname(CFG_FILE), 'launcher.log') + '. You can end them from the ' + (plat.MAC ? 'Activity Monitor.' : plat.WIN ? 'Task Manager.' : 'system monitor.'), buttons: ['Close'] });
  app.quit();
}
function updateTray() { if (!tray || quitting) return; tray.setToolTip(APP_NAME + ': ' + status.text); tray.setContextMenu(menu()); }
// On Windows it is always registered, switched on or off: that way Task Manager and Windows Settings list Workov under Startup apps even while it is off.
function applyLoginItem() { if (process.env.WV_NO_AUTOSTART || !app.isPackaged) return; const on = !!cfg.autostart; if (!plat.WIN && !plat.MAC) { try { plat.linuxAutostart(on, APP_NAME); } catch (e) { console.error('autostart: ' + e.message); } return; } app.setLoginItemSettings(process.platform === 'win32' ? { openAtLogin: true, enabled: on, args: ['--hidden'] } : { openAtLogin: on }); }
// a change the owner made in Task Manager or Windows Settings counts
function readLoginItem() {
  if (process.platform !== 'win32' || process.env.WV_NO_AUTOSTART || !app.isPackaged) return; const same = (p) => path.normalize(String(p)).toLowerCase() === path.normalize(process.execPath).toLowerCase();
  const it = (app.getLoginItemSettings({ args: ['--hidden'] }).launchItems || []).find((x) => x.scope === 'user' && same(x.path)); if (it && it.enabled !== !!cfg.autostart) { cfg.autostart = it.enabled; saveCfg(); }
}
// ---------- add a project: its fleet is created from the bundled kit; the repository is not touched ----------
let addingProject = false;
async function addProject(parent) {
  if (addingProject) return { ok: false, error: 'A project is already being added.' };
  const ap = require('./add-project');
  const bash = require('./setup').gitBash();
  if (!bash) { dialog.showErrorBox('Git is missing', 'Install Git first (the fleet scripts need git and bash).'); return { ok: false }; }
  const r = await dialog.showOpenDialog(parent || undefined, { title: 'Choose the project folder (a git repository)', properties: ['openDirectory'] });
  if (r.canceled || !r.filePaths[0]) return { ok: false, cancelled: true };
  const repo = r.filePaths[0];
  if (!ap.isGitRepo(repo)) { dialog.showMessageBox(parent || undefined, { type: 'warning', message: 'That folder is not a git repository.', detail: 'Pick the folder that contains the .git folder of your project.' }); return { ok: false }; }
  const name = path.basename(repo);
  addingProject = true;
  const hub = await ensureHub(bash);
  if (!hub.ok) { addingProject = false; dialog.showMessageBox(parent || undefined, { type: 'error', message: 'Could not create the hub', detail: (hub.error || '') + ' The log is at ' + hub.log }); return hub; }
  toast('Adding ' + name, 'Creating its fleet. This takes a minute or two; you will be told when it is ready.');
  const res = await ap.install({ app, bash, repo, name, logFile: path.join(app.getPath('userData'), 'add-project.log') });
  addingProject = false;
  if (!res.ok) { dialog.showMessageBox(parent || undefined, { type: 'error', message: 'Could not add ' + name, detail: (res.error || '') + ' The log is at ' + res.log }); return res; }
  // a project is never the hub: the dashboard runs from the neutral hub (cfg.fleet), whose board shows every project
  lastStart = 0; poll();
  toast(name + ' added', 'Its tickets now appear on the board.');
  return res;
}

// First run: create the neutral hub and point the app at it. A config that already points at a folder with its own fleet tooling
// (an older install, where a project was the hub) keeps running as it is; wv-migrate-hub.py moves that to a neutral hub.
async function ensureHub(bash) {
  if (fs.existsSync(path.join(cfg.fleet, 'specs', 'worker-fleet.config.json'))) return { ok: true, root: cfg.fleet };
  const res = await require('./add-project').installHub({ app, bash, dir: HUB_DIR, logFile: path.join(app.getPath('userData'), 'add-project.log') });
  if (res.ok) { cfg.fleet = HUB_DIR; saveCfg(); lastStart = 0; }
  return res;
}

async function chooseFleet(parent) {
  const r = await dialog.showOpenDialog(parent || undefined, { title: 'Choose the fleet folder (it contains specs/worker-fleet.config.json)', properties: ['openDirectory'], defaultPath: cfg.fleet });
  if (!r.canceled && r.filePaths[0]) { cfg.fleet = r.filePaths[0]; saveCfg(); lastStart = 0; poll(); }
}
function showPrereq() {
  const p = prerequisites();
  dialog.showMessageBox({ type: p.every((x) => x.ok) ? 'info' : 'warning', title: 'Prerequisites', message: p.map((x) => `${x.ok ? '✔' : '✘'}  ${x.name}${x.ok ? '' : ' — ' + x.hint}`).join('\n') });
}

// ---------- the chat (local only: the page talks to this process over IPC, never over the network) ----------
// One engine, shown in two places: a view laid over the dashboard's Chat tab, and an optional window of its own.
let chatWin = null, chatView = null, chatViewShown = false, chatGuests = new Set(), engine = null, lastTheme = null, bridge = null;
const CHAT_PREFS = () => ({ preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true });
function lockChat(wc) {
  wc.setWindowOpenHandler(({ url }) => { if (/^https:\/\//.test(url)) shell.openExternal(url); return { action: 'deny' }; });
  wc.on('will-navigate', (e) => e.preventDefault());
}
function chatContents() {
  const list = [chatWin, chatView].filter((x) => x && !(x.isDestroyed && x.isDestroyed())).map((x) => x.webContents).filter((w) => !w.isDestroyed());
  for (const g of chatGuests) if (!g.isDestroyed()) list.push(g); // the chats inside the dashboard: the Chat tab's and the Workspace side chat's <webview>s
  return list;
}
function ensureChatView() {
  if (chatView) return chatView;
  chatView = new WebContentsView({ webPreferences: CHAT_PREFS() });
  const bg = (lastTheme && lastTheme.tokens.bg) || '#0f0e0b'; chatView.setBackgroundColor(bg); // no white flash before the page paints
  const query = { embedded: '1', name: APP_NAME }; if (lastTheme) { query.theme = lastTheme.style; query.mode = lastTheme.mode; if (/^#[0-9a-f]{3,8}$/i.test(bg)) query.bg = bg; }
  lockChat(chatView.webContents); chatView.webContents.loadFile(path.join(__dirname, 'chat.html'), { query });
  chatView.webContents.on('did-finish-load', () => { if (lastTheme) chatView.webContents.send('chat:event', 'theme', lastTheme); });
  return chatView;
}
function hideChatView() { if (chatView && chatViewShown && win) { try { win.contentView.removeChildView(chatView); } catch { /* already off */ } } chatViewShown = false; }
function fromDashboard(e) { return !!win && e.sender === win.webContents && e.senderFrame && e.senderFrame.url.startsWith(`http://127.0.0.1:${port()}/`); }
function openChat() {
  if (chatWin) { chatWin.show(); chatWin.focus(); return; }
  chatWin = new BrowserWindow({
    width: 1100, height: 820, minWidth: 420, minHeight: 500, backgroundColor: '#0f0e0b', title: APP_NAME + ' Chat', autoHideMenuBar: true,
    icon: path.join(__dirname, 'icon.png'), webPreferences: CHAT_PREFS(),
  });
  lockChat(chatWin.webContents);
  chatWin.on('closed', () => { chatWin = null; });
  chatWin.loadFile(path.join(__dirname, 'chat.html'), { query: { name: APP_NAME } });
}
// inside the installed app the bundled Claude binary sits next to app.asar, not inside it
function bundledClaude() { try { const p = require.resolve(`@anthropic-ai/claude-agent-sdk-${process.platform}-${process.arch}/claude${plat.WIN ? '.exe' : ''}`).replace('app.asar', 'app.asar.unpacked'); return fs.existsSync(p) ? p : ''; } catch { return ''; } }
function rememberFolder(p) { cfg.chatCwd = p; cfg.chatRecent = [p, ...(cfg.chatRecent || []).filter((x) => x !== p)].slice(0, 8); saveCfg(); }
function setupChat() {
  const push = (kind, data) => {
    for (const w of chatContents()) w.send('chat:event', kind, data);
    if (bridge) bridge.publish(kind, data);
    const seen = (chatWin && chatWin.isVisible() && chatWin.isFocused()) || (chatViewShown && win && win.isVisible() && win.isFocused());
    if (kind === 'permission' && !seen) toast('Claude is waiting for your permission', String(data.title || data.displayName || data.toolName).slice(0, 120), () => { if (chatViewShown || !chatWin) open(); else openChat(); });
    if (kind === 'bgPermission') toast('A background chat is waiting for your permission', String(data.title || '').slice(0, 120), open);
    if (kind === 'bgDone') toast('A background chat finished', data.error ? 'The turn ended with an error.' : 'Open the chat list to see it.', open);
    if (kind === 'message' && data.type === 'result' && !seen) toast('Claude finished', data.is_error ? 'The turn ended with an error.' : String(data.result || 'Done').slice(0, 120), open);
  };
  engine = createEngine({ send: push, cwd: cfg.chatCwd || path.dirname(cfg.fleet), claudePath: bundledClaude() });
  const own = (e) => chatContents().some((w) => w === e.sender); // only our own chat pages may call these
  const h = (name, fn) => ipcMain.handle('chat:' + name, (e, a) => (own(e) ? fn(a, e) : null));
  // the engine calls. The page in this app reaches them over IPC; the phone reaches the allowed ones through the bridge.
  // The Chat page and the Workspace side chat share one engine, so one folder at a time. The Chat page's own choice is remembered and put back when the owner returns to it from the Workspace.
  const slot = { chat: { folder: cfg.chatCwd || '', sid: '' }, ws: { folder: '', sid: '' } }; let owner = 'chat'; // owner: the view the engine is showing now
  const sameDir = (a, b) => !!a && !!b && (process.platform === 'win32' ? path.normalize(a).toLowerCase() === path.normalize(b).toLowerCase() : path.normalize(a) === path.normalize(b));
  const applyFolder = async (p) => { p = String(p || ''); if (!fs.existsSync(p) || !fs.statSync(p).isDirectory()) return null; await engine.setCwd(p); push('reset', {}); return p; };
  // Make the engine show `who`'s folder and conversation: what the other view was showing is remembered, and this view's own chat is resumed, so going back and forth loses nothing.
  const activate = async (who, folder) => {
    const s = slot[who]; folder = String(folder || s.folder || ''); if (!folder) return null;
    const now = engine.state();
    const switching = owner !== who; // only a real hand-over between the two views restores a chat; a repeated call (a refresh, an account change) must never replace the chat that is open
    if (switching) { slot[owner].sid = now.sessionId || ''; owner = who; }
    if (!sameDir(s.folder, folder)) s.sid = ''; s.folder = folder;
    const sid = switching ? s.sid : ''; s.sid = '';
    if (sameDir(now.cwd, folder) && (!sid || now.sessionId === sid)) return folder; // already showing it: never restart a conversation for nothing
    const r = await applyFolder(folder); if (!r) return null;
    if (sid) { try { await engine.resume(sid); push('state', engine.state()); } catch { /* the chat is gone: the fresh one stays */ } }
    return r;
  };
  const calls = {
    say: (a) => engine.say({ text: String((a && a.text) || ''), files: Array.isArray(a && a.files) ? a.files.filter((f) => typeof f === 'string') : [] }),
    answer: (a) => { engine.answer(a.id, !!a.allow, !!a.always, a.input); },
    interrupt: () => engine.interrupt(),
    discard: (id) => engine.discard(String(id || '')),
    sendNow: (id) => engine.sendNow(String(id || '')),
    stopTask: (id) => engine.stopTask(id),
    background: () => engine.background(),
    taskOutput: (id) => engine.taskOutput(id),
    setModel: (m) => engine.setModel(String(m || '')),
    setPermissionMode: (m) => engine.setPermissionMode(['default', 'acceptEdits', 'plan', 'bypassPermissions', 'auto'].includes(m) ? m : 'default'),
    state: () => engine.state(),
    newChat: () => { engine.newChat(); push('reset', {}); push('state', engine.state()); },
    replay: () => engine.replay(),
    sessions: () => engine.sessions().catch(() => []),
    renameSession: (a) => engine.renameSession(String(a.id), String(a.title || '')).catch(() => false),
    deleteSession: (a) => engine.deleteSession(String(a.id)).catch(() => false),
    resume: async (id) => { await engine.resume(String(id)); push('state', engine.state()); return {}; },
    claude: () => { accounts.refreshIfSaved(); return setup.claudeStatusAsync(); },
    folders: () => {
      const fleet = cfg.fleet, parent = path.dirname(fleet), stem = path.basename(fleet) + '-', wt = [];
      try { for (const d of fs.readdirSync(parent, { withFileTypes: true })) if (d.isDirectory() && d.name.startsWith(stem)) wt.push(path.join(parent, d.name)); } catch { /* none */ }
      // every project registered in ~/.workov/fleets.json with its worktrees (<project>-tickets/* and the older <project>-<id> folders), for the chat folder picker
      const projects = [];
      try {
        const rows = JSON.parse(fs.readFileSync(path.join(require('node:os').homedir(), '.workov', 'fleets.json'), 'utf8').replace(/^\uFEFF/, ''));
        for (const r of Array.isArray(rows) ? rows : []) {
          if (!r || typeof r.root !== 'string' || !fs.existsSync(r.root)) continue;
          const root = path.normalize(r.root), par = path.dirname(root), base = path.basename(root), wts = [];
          const tdir = path.join(par, base + '-tickets');
          try { for (const d of fs.readdirSync(tdir, { withFileTypes: true })) if (d.isDirectory()) wts.push({ name: d.name, path: path.join(tdir, d.name) }); } catch { /* no tickets folder */ }
          try { for (const d of fs.readdirSync(par, { withFileTypes: true })) if (d.isDirectory() && d.name.startsWith(base + '-') && d.name !== base + '-tickets') wts.push({ name: d.name, path: path.join(par, d.name) }); } catch { /* none */ }
          projects.push({ name: String(r.name || base), group: String(r.group || ''), root, worktrees: wts });
        }
      } catch { /* no registry yet: the list below still has the fleet folder */ }
      const isDir = (p) => { try { return fs.statSync(p).isDirectory(); } catch { return false; } };
      return { current: engine.state().cwd, fleet, worktrees: wt, recent: (cfg.chatRecent || []).filter(isDir), recentAll: (cfg.chatRecent || []).map((p) => ({ path: p, missing: !isDir(p) })), projects };
    },
    setFolder: async (p) => { const r = await applyFolder(p); if (r) { rememberFolder(r); slot.chat.folder = r; slot.chat.sid = ''; owner = 'chat'; } return r; },
    context: () => engine.context(),
    usage: () => engine.usage(),
    rewind: (a) => engine.rewind(String(a.uuid), !!a.dry),
    thinking: (n) => engine.setThinking(n === null ? null : Math.max(0, Math.min(63999, Number(n) || 0))),
    mcpToggle: (a) => engine.toggleMcp(String(a.name), !!a.on),
    files: (q) => engine.files(q),
  };
  for (const k of Object.keys(calls)) h(k, (a) => calls[k](a));
  ipcMain.removeHandler('chat:replay'); h('replay', (a, e) => engine.replay(e.sender)); // only the page that asked gets its transcript again
  const ownerCalls = {};
  bridge = createBridge({ calls, ownerCalls, enabled: () => cfg.remoteChat !== false, assetDir: __dirname, fleetDir: () => cfg.fleet });
  bridge.start();
  h('openDashboard', () => { hideChatView(); open(); });
  h('openPath', (p) => { p = String(p || ''); const full = path.isAbsolute(p) ? p : path.join(engine.state().cwd, p); if (fs.existsSync(full)) shell.showItemInFolder(full); });
  // saved accounts hold tokens: they are owner-only calls of the desktop app, never in `calls` (that list is also served to the phone link)
  const accounts = require('./accounts').create({ home: require('node:os').homedir(), file: path.join(app.getPath('userData'), 'accounts.json'), safeStorage: require('electron').safeStorage });
  const guard = (fn) => { try { return fn(); } catch (err) { return { error: String(err && err.message || err) }; } };
  h('claudeLogin', async () => { const r = await setup.claudeLogin(); if (r && r.loggedIn) guard(() => accounts.saveCurrent()); return r; });
  h('accounts', () => guard(() => accounts.list()));
  h('accountSave', () => guard(() => { accounts.saveCurrent(); return accounts.list(); }));
  h('accountSwitch', (id) => guard(() => { const ok = accounts.switchTo(id); setup.claudeForget(); return ok; }));
  h('accountRemove', (id) => guard(() => { accounts.remove(id); return accounts.list(); }));
  Object.assign(ownerCalls, { accounts: () => guard(() => accounts.list()), accountSave: () => guard(() => { accounts.saveCurrent(); return accounts.list(); }), accountSwitch: (id) => guard(() => { const ok = accounts.switchTo(id); setup.claudeForget(); return ok; }), accountRemove: (id) => guard(() => { accounts.remove(id); return accounts.list(); }) });
  // a pasted screenshot has no file on disk: keep it as one so it travels like any attached file
  h('saveClip', (a) => {
    const ext = ({ 'image/png': '.png', 'image/jpeg': '.jpg', 'image/gif': '.gif', 'image/webp': '.webp' })[String(a && a.type)] || path.extname(String((a && a.name) || '')) || '.png';
    const dir = plat.ownTemp('workeve-clips');
    const file = path.join(dir, 'pasted-' + Date.now() + '-' + Math.random().toString(36).slice(2, 6) + ext);
    fs.writeFileSync(file, Buffer.from(String((a && a.data) || ''), 'base64')); return file;
  });
  h('claudeLoginCode', (code) => setup.claudeLoginCode(code));
  // forget one recent folder (owner-only: not in `calls`, so the phone link cannot reach it)
  const forgetRecent = (p) => { p = path.normalize(String(p || '')); cfg.chatRecent = (cfg.chatRecent || []).filter((x) => path.normalize(x) !== p); if (cfg.chatCwd && path.normalize(cfg.chatCwd) === p) delete cfg.chatCwd; saveCfg(); return cfg.chatRecent; };
  h('forgetRecent', (p) => forgetRecent(p));
  h('pickFolder', async (_a, e) => { const parent = BrowserWindow.fromWebContents(e.sender) || win; const r = await dialog.showOpenDialog(parent, { title: 'Folder Claude should work in', properties: ['openDirectory'], defaultPath: engine.state().cwd }); if (r.canceled || !r.filePaths[0]) return null; rememberFolder(r.filePaths[0]); slot.chat.folder = r.filePaths[0]; slot.chat.sid = ''; owner = 'chat'; await engine.setCwd(r.filePaths[0]); return r.filePaths[0]; });
  h('pickFiles', async (_a, e) => { const parent = BrowserWindow.fromWebContents(e.sender) || win; const r = await dialog.showOpenDialog(parent, { title: 'Attach files or images', properties: ['openFile', 'multiSelections'] }); return r.canceled ? [] : r.filePaths; });
  ipcMain.handle('shell:chatShow', (e, r) => {
    if (!fromDashboard(e) || !r) return;
    const v = ensureChatView(), b = { x: Math.round(+r.x || 0), y: Math.round(+r.y || 0), width: Math.max(50, Math.round(+r.width || 0)), height: Math.max(50, Math.round(+r.height || 0)) };
    if (!chatViewShown) { win.contentView.addChildView(v); chatViewShown = true; v.webContents.focus(); }
    v.setBounds(b);
  });
  ipcMain.handle('shell:chatTheme', (e, s) => {
    if (!fromDashboard(e) || !s || typeof s !== 'object') return;
    const tokens = {}; // only plain design values are passed on
    for (const [k, v] of Object.entries(s.tokens || {})) if (/^[a-z0-9-]{1,30}$/.test(k) && typeof v === 'string' && v.length < 400 && !/[<>;{}]/.test(v)) tokens[k] = v;
    const style = s.style === 'tmzm' ? 'workov' : s.style; // older dashboard
    lastTheme = { style: ['andon', 'cyberpunk', 'workov'].includes(style) ? style : 'andon', mode: s.mode === 'light' ? 'light' : 'dark', tokens };
    for (const w of chatContents()) w.send('chat:event', 'theme', lastTheme);
    if (chatView && !chatView.webContents.isDestroyed() && /^#[0-9a-f]{3,8}$/i.test(tokens.bg || '')) chatView.setBackgroundColor(tokens.bg);
  });
  ipcMain.handle('shell:chatSnapshot', async (e) => {
    if (!fromDashboard(e) || !chatView || !chatViewShown || chatView.webContents.isDestroyed()) return null;
    try { return 'data:image/jpeg;base64,' + (await chatView.webContents.capturePage()).toJPEG(85).toString('base64'); } catch { return null; }
  });
  ipcMain.handle('shell:openProcesses', (e) => { if (fromDashboard(e)) openProcesses(); });
  ipcMain.handle('shell:petSettings', (e) => { if (fromDashboard(e) && pet) pet.settings(); });
  ipcMain.handle('shell:quitAll', (e) => { if (fromDashboard(e)) confirmQuit(win); });
  ipcMain.handle('shell:addProject', async (e) => { if (fromDashboard(e)) return addProject(win); });
  ipcMain.handle('shell:chatHide', (e) => { if (fromDashboard(e)) hideChatView(); });
  // the Workspace page keeps the chat folder on the selected project / ticket worktree, and can put the current file or selection into the composer
  ipcMain.handle('shell:chatFolder', async (e, p) => {
    if (!fromDashboard(e)) return null; p = path.normalize(String(p || ''));
    const same = (a, b) => (process.platform === 'win32' ? path.normalize(a).toLowerCase() === path.normalize(b).toLowerCase() : path.normalize(a) === path.normalize(b));
    // a fleet project or one of its ticket worktrees, or any other folder the Workspace has open (Open folder): the call is the dashboard window's only
    const f = calls.folders(), isDir = (d) => { try { return fs.statSync(d).isDirectory(); } catch { return false; } }, ok = (f.projects || []).some((x) => same(x.root, p) || x.worktrees.some((w) => same(w.path, p))) || isDir(p);
    if (!ok || same(engine.state().cwd, p)) return ok ? p : null; // already there: do nothing (a second call must never restart the conversation)
    return activate('ws', p); // the Workspace follows its project without touching the Chat page's remembered folder or the recent list
  });
  // the Chat page's "Open folder" and recent-folder removal: the dashboard window only (never the phone link, never another window)
  // the dashboard shows the Chat tab again: put the Chat page's own folder and conversation back (the Workspace may have moved the engine meanwhile)
  ipcMain.handle('shell:chatActive', async (e, who) => { if (!fromDashboard(e) || who !== 'chat') return null; return activate('chat'); });
  ipcMain.handle('shell:chatPickFolder', async (e) => {
    if (!fromDashboard(e)) return null;
    const r = await dialog.showOpenDialog(win, { title: 'Folder Claude should work in', properties: ['openDirectory'], defaultPath: engine.state().cwd });
    if (r.canceled || !r.filePaths[0]) return null;
    return calls.setFolder(path.normalize(r.filePaths[0]));
  });
  ipcMain.handle('shell:chatForgetRecent', (e, p) => (fromDashboard(e) ? forgetRecent(p) : null));
  ipcMain.handle('shell:chatAttach', (e, text) => { if (!fromDashboard(e)) return; for (const w of chatContents()) w.send('chat:event', 'attach', { text: String(text || '').slice(0, 8000) }); });
}

// ---------- start screen: checks, onboarding and launch all happen in the main window ----------
function openSetup() { if (!win) createWindow(); win.loadFile(path.join(__dirname, 'start.html'), { query: { force: '1', name: APP_NAME } }); open(); }
function setupIpc() {
  const ok = (e) => win && e.sender === win.webContents && e.senderFrame && /\/start\.html/.test(e.senderFrame.url);
  ipcMain.handle('setup:checks', (e) => (ok(e) ? setup.checks(cfg) : null));
  ipcMain.handle('setup:claudeLogin', (e) => (ok(e) ? setup.claudeLogin() : null));
  ipcMain.handle('setup:googleLogin', (e) => (ok(e) ? setup.googleLogin() : null));
  ipcMain.handle('setup:googleSkip', (e) => (ok(e) ? setup.googleSkip() : null));
  ipcMain.handle('setup:codexLogin', (e) => (ok(e) ? setup.codexLogin() : null));
  ipcMain.handle('setup:codexSkip', (e) => (ok(e) ? setup.codexSkip() : null));
  ipcMain.handle('setup:pickFleet', async (e) => { if (!ok(e)) return; await chooseFleet(win); });
  ipcMain.handle('setup:addProject', async (e) => { if (!ok(e)) return; await addProject(win); });
  ipcMain.handle('setup:open', (e, url) => { if (ok(e) && /^https:\/\//.test(String(url))) shell.openExternal(String(url)); });
  ipcMain.handle('setup:testNotification', (e) => { if (ok(e)) toast('Notifications work', 'You will hear about finished tickets, provider problems and permission requests.'); });
  ipcMain.handle('setup:launch', async (e) => {
    if (!ok(e)) return { ok: false };
    lastStart = 0; startServices();
    for (let n = 0; n < 60; n++) { if (await poll()) { if (win) win.loadURL(dashboardUrl()); return { ok: true }; } if (n % 10 === 9) { lastStart = 0; startServices(); } await new Promise((r) => setTimeout(r, 1500)); }
    return { ok: false };
  });
}

// ---------- about ----------
let aboutWin = null;
ipcMain.handle('about:version', (e) => (aboutWin && e.sender === aboutWin.webContents ? require('./package.json').version : null));
function openAbout() {
  if (aboutWin) { aboutWin.show(); aboutWin.focus(); return; }
  aboutWin = new BrowserWindow({ width: 380, height: 520, resizable: false, backgroundColor: '#0f0e0b', title: 'About ' + APP_NAME, autoHideMenuBar: true, icon: path.join(__dirname, 'icon.png'),
    webPreferences: { preload: path.join(__dirname, 'about-preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true } });
  lockChat(aboutWin.webContents);
  aboutWin.on('closed', () => { aboutWin = null; });
  aboutWin.loadFile(path.join(__dirname, 'about.html'), { query: { name: APP_NAME } });
}

// ---------- background processes: see what runs and stop it, after a warning ----------
const procs = require('./processes');
let procWin = null;
const fromProc = (e) => !!procWin && e.sender === procWin.webContents;
ipcMain.handle('proc:list', async (e) => (fromProc(e) ? procs.list() : []));
ipcMain.handle('proc:stop', async (e, pid, start) => {
  if (!fromProc(e) || !Number.isInteger(pid) || typeof start !== 'string') return { ok: false, error: 'Not allowed.' };
  const row = (await procs.list()).find((r) => r.pid === pid && r.start === start);
  if (!row) return { ok: false, error: 'That process has already ended or changed.' };
  const r = await dialog.showMessageBox(procWin, { type: 'warning', buttons: ['Cancel', 'Stop it'], defaultId: 0, cancelId: 0, noLink: true,
    title: 'Stop this background process?', message: 'Stop "' + row.label + '"?',
    detail: [row.risk, 'Stopping it can break something that is running right now, and it cannot be undone. Only continue if it is stuck or you started it by mistake.'].join(String.fromCharCode(10, 10)) });
  if (r.response !== 1) return { cancelled: true };
  return procs.stop(pid, start);
});
function openProcesses() {
  if (procWin) { procWin.show(); procWin.focus(); return; }
  procWin = new BrowserWindow({ width: 780, height: 640, minWidth: 560, minHeight: 420, backgroundColor: '#0f0e0b', title: 'Background processes', autoHideMenuBar: true, icon: path.join(__dirname, 'icon.png'),
    webPreferences: { preload: path.join(__dirname, 'processes-preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true } });
  lockChat(procWin.webContents);
  procWin.on('closed', () => { procWin = null; });
  procWin.loadFile(path.join(__dirname, 'processes.html'), { query: { name: APP_NAME } });
}

// ---------- the window ----------
function createWindow() {
  win = new BrowserWindow({
    ...savedBounds(), minWidth: 420, minHeight: 600, backgroundColor: '#0f0e0b', autoHideMenuBar: true, show: false,
    icon: path.join(__dirname, 'icon.png'),
    webPreferences: { preload: path.join(__dirname, 'shell-preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false, webviewTag: true },
  });
  const isLocal = (url) => url.startsWith(`http://127.0.0.1:${port()}/`); // asked each time: the port follows the chosen fleet folder
  // The chat lives in the dashboard's Chat tab as a <webview>: a real part of the page, so the navbar menu, the options panel and every
  // dialog can cover it like any other tab (a native overlay view always draws above the page). The page only asks for a webview;
  // WHAT it loads and with which privileges is decided here: our own chat page, our own preload, no node, sandboxed.
  win.webContents.on('will-attach-webview', (e, webPreferences, params) => {
    if (!win || !isLocal(win.webContents.getURL())) { e.preventDefault(); return; }
    const q = { embedded: '1', name: APP_NAME };
    if (lastTheme) { q.theme = lastTheme.style; q.mode = lastTheme.mode; if (/^#[0-9a-f]{3,8}$/i.test(lastTheme.tokens.bg || '')) q.bg = lastTheme.tokens.bg; }
    params.src = require('node:url').pathToFileURL(path.join(__dirname, 'chat.html')).href + '?' + new URLSearchParams(q).toString();
    delete webPreferences.preloadURL; delete params.preload;
    webPreferences.preload = path.join(__dirname, 'preload.js');
    webPreferences.nodeIntegration = false; webPreferences.nodeIntegrationInSubFrames = false; webPreferences.contextIsolation = true;
    webPreferences.sandbox = true; webPreferences.webSecurity = true; webPreferences.allowRunningInsecureContent = false;
    params.allowpopups = 'false';
  });
  win.webContents.on('did-attach-webview', (e, wc) => {
    chatGuests.add(wc); lockChat(wc);
    wc.on('did-finish-load', () => { if (lastTheme && !wc.isDestroyed()) wc.send('chat:event', 'theme', lastTheme); });
    wc.once('destroyed', () => { chatGuests.delete(wc); });
  });
  win.webContents.setWindowOpenHandler(({ url }) => { if (/^https:\/\//.test(url) || isLocal(url)) shell.openExternal(url); return { action: 'deny' }; }); // the dashboard's own links (a ticket's mockup) open in the system browser
  win.webContents.on('will-navigate', (e, url) => { if (!isLocal(url) && !url.startsWith(require('node:url').pathToFileURL(__dirname).href + '/')) { e.preventDefault(); if (/^https:\/\//.test(url)) shell.openExternal(url); } });
  win.on('close', (e) => { if (!quitting) { e.preventDefault(); win.hide(); hiddenAt = Date.now(); if (pet) pet.mainHidden(); } });
  win.on('closed', () => { win = null; chatViewShown = false; });
  win.loadFile(path.join(__dirname, 'start.html'), { query: { name: APP_NAME } });
  growLater = cfg.window ? !!cfg.window.maximized : true;
  win.once('ready-to-show', () => { if (!START_HIDDEN) { growWindow(); win.show(); } }); // maximizing shows a hidden window, so a hidden start leaves it for open()
  let saveTimer = null;
  const remember = () => { clearTimeout(saveTimer); saveTimer = setTimeout(saveWindow, 400); };
  for (const ev of ['resize', 'move', 'maximize', 'unmaximize']) win.on(ev, remember);
  win.on('close', saveWindow);
}

let growLater = false;
function growWindow() { if (growLater && win) { growLater = false; win.maximize(); } }
// ---------- window position and size: opens maximized the first time, then where and how big it was left ----------
const isRect = (r) => !!r && [r.x, r.y, r.width, r.height].every((n) => Number.isFinite(n)) && r.width >= 420 && r.height >= 600;
function savedBounds() {
  const w = cfg.window;
  if (isRect(w)) {
    // only reuse a spot that is still visible on a connected screen (a monitor may have been unplugged)
    const { screen } = require('electron');
    const visible = screen.getAllDisplays().some((d) => { const a = d.workArea; return w.x < a.x + a.width - 80 && w.x + w.width > a.x + 80 && w.y >= a.y - 20 && w.y < a.y + a.height - 80; });
    if (visible) return { x: w.x, y: w.y, width: w.width, height: w.height };
  }
  return { width: 1360, height: 900 };
}
function saveWindow() {
  if (!win || win.isDestroyed() || win.isMinimized() || growLater) return;
  const r = win.getNormalBounds();
  if (!isRect(r)) return;
  cfg.window = { x: r.x, y: r.y, width: r.width, height: r.height, maximized: win.isMaximized() };
  try { saveCfg(); } catch { /* settings folder not writable: the window just opens maximized next time */ }
}

if (!SELFTEST && !app.requestSingleInstanceLock()) { quitting = true; app.quit(); }
// quitting must leave no shell behind: ask the dashboard to kill every Workspace terminal first (best effort, 2 s), then really quit
let termsKilled = false;
app.on('before-quit', (e) => {
  if (!quitting && !SELFTEST) { e.preventDefault(); confirmQuit(win); return; } // Cmd+Q or the menu: the same question and clean stop as the tray's Quit
  if (termsKilled) return;
  termsKilled = true;
  if (bridge) bridge.stop(); if (engine) engine.stopAll(); if (pet) pet.stop();
  e.preventDefault();
  Promise.race([request('POST', '/api/ws/pty/killall', {}), new Promise((r) => setTimeout(r, 2000))]).catch(() => {}).then(() => app.quit());
});
app.on('second-instance', open);
app.on('window-all-closed', () => { /* stays in the tray */ });

app.whenReady().then(async () => {
  if (plat.MAC && app.getLoginItemSettings().wasOpenedAtLogin) START_HIDDEN = true;
  if (!plat.WIN) require('electron').powerMonitor.on('shutdown', () => { quitting = true; }); // the computer turns off: no question may hold it up
  if (SELFTEST) {
    const pre = prerequisites(); startServices();
    let r = null; for (let i = 0; i < 12 && !(r && r.status === 200); i++) { await new Promise((x) => setTimeout(x, 2500)); r = await get('/api/wv/router'); }
    const ok = !!(r && r.status === 200);
    const pj = ok ? await get('/api/wv/projects') : null;
    const out = JSON.stringify({ selftest: true, fleet: cfg.fleet, port: port(), prerequisites: pre.map((p) => `${p.ok ? 'ok ' : 'MISSING '}${p.name}`), dashboard: ok ? 'reachable' : 'NOT reachable', router: ok ? r.json.state : null, projects: pj && pj.json ? (pj.json.projects || []).map((p) => p.name + ' ' + p.prefix) : null, hubIsProject: pj && pj.json ? (pj.json.projects || []).some((p) => path.resolve(p.root).toLowerCase() === path.resolve(cfg.fleet).toLowerCase()) : null, tokenFound: !!token() }, null, 1);
    fs.mkdirSync(path.dirname(CFG_FILE), { recursive: true }); fs.writeFileSync(path.join(path.dirname(CFG_FILE), 'selftest.json'), out); console.log(out);
    app.exit(ok ? 0 : 1); return;
  }
  const img = nativeImage.createFromPath(path.join(__dirname, 'icon.png'));
  tray = new Tray(img.isEmpty() ? await app.getFileIcon(process.execPath, { size: 'small' }) : img.resize({ width: 32, height: 32, quality: 'best' }));
  tray.on('click', open); tray.on('double-click', open);
  app.setAppUserModelId('app.workeve');
  setupChat(); setupIpc(); readLoginItem(); applyLoginItem(); createWindow(); startPet(); updateTray();
  if (START_HIDDEN) { const first = await setup.checks(cfg); if (!first.ready) toast(APP_NAME + ' needs setup', first.claude.loggedIn ? 'A required tool is missing. Open ' + APP_NAME + ' to finish.' : 'Sign in to Claude to use the chat and planner.', open); }
  if (process.argv.includes('--chat')) openChat();
  setInterval(poll, 15000);
});
