'use strict';
// This module lives in the private Node process. Only the bundled chat WebView can
// use the full interface. The phone bridge and dashboard each have a smaller API.
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const sdk = () => import('@anthropic-ai/claude-agent-sdk');
const isDirectory = p => { try { return path.isAbsolute(p) && fs.statSync(p).isDirectory(); } catch { return false; } };
const sameDir = (a, b) => process.platform === 'win32' ? path.normalize(a).toLowerCase() === path.normalize(b).toLowerCase() : path.normalize(a) === path.normalize(b);
const children = p => {
  try { return fs.readdirSync(p, { withFileTypes: true }).filter(d => d.isDirectory()).map(d => d.name); }
  catch { return []; }
};

function projects(home) {
  let rows;
  try { rows = JSON.parse(fs.readFileSync(path.join(home, '.workov', 'fleets.json'), 'utf8').replace(/^\uFEFF/, '')); }
  catch { return []; }
  if (!Array.isArray(rows)) return [];
  return rows.filter(r => isDirectory(r?.root)).map(r => {
    const root = path.normalize(r.root), parent = path.dirname(root), base = path.basename(root);
    const tickets = path.join(parent, base + '-tickets');
    const worktrees = children(tickets).map(name => ({ name, path: path.join(tickets, name) }));
    for (const name of children(parent)) {
      if (name.startsWith(base + '-') && name !== base + '-tickets') worktrees.push({ name, path: path.join(parent, name) });
    }
    return { name: String(r.name || base), group: String(r.group || ''), root, worktrees };
  });
}

// The OS keyring holds one random key per Tauri profile. Never fall back to
// plaintext or a temporary login key that disappears at the next reboot.
function osEntry(file) {
  const { Entry } = require('@napi-rs/keyring');
  const id = crypto.createHash('sha256').update(file).digest('hex');
  return new Entry('app.workov.preview', 'claude-' + id, { linux: { store: 'secret-service' } });
}

function encryptedStore(file, entry) {
  function key(create) {
    const store = entry(file);
    let bytes = store.getSecret();
    if (bytes == null && create) {
      // A locked or replaced keyring must never silently invalidate earlier saves.
      if (fs.existsSync(file) && JSON.parse(fs.readFileSync(file, 'utf8')).length) throw Error();
      const generated = crypto.randomBytes(32);
      store.setSecret(generated);
      bytes = store.getSecret();
      if (!bytes || !generated.equals(Buffer.from(bytes))) throw Error();
    }
    if (bytes?.length !== 32) throw Error();
    return Buffer.from(bytes);
  }
  return {
    isEncryptionAvailable() { try { entry(file); return true; } catch { return false; } },
    encryptString(value) {
      const iv = crypto.randomBytes(12);
      const cipher = crypto.createCipheriv('aes-256-gcm', key(true), iv);
      const body = Buffer.concat([cipher.update(value, 'utf8'), cipher.final()]);
      return Buffer.concat([iv, cipher.getAuthTag(), body]);
    },
    decryptString(bytes) {
      const cipher = crypto.createDecipheriv('aes-256-gcm', key(false), bytes.subarray(0, 12));
      cipher.setAuthTag(bytes.subarray(12, 28));
      return Buffer.concat([cipher.update(bytes.subarray(28)), cipher.final()]).toString('utf8');
    },
  };
}

function clip(plat, arg) {
  const limit = 25 * 1024 * 1024;
  if (typeof arg?.data !== 'string' || arg.data.length > Math.ceil(limit / 3) * 4) throw Error('Attachment exceeds 25 MB.');
  const bytes = Buffer.from(arg.data, 'base64');
  if (bytes.length > limit) throw Error('Attachment exceeds 25 MB.');
  const name = String(arg.name || 'pasted').replace(/[^a-zA-Z0-9._-]/g, '_').slice(-80);
  const ext = new Map([['image/png', '.png'], ['image/jpeg', '.jpg'], ['image/gif', '.gif'], ['image/webp', '.webp']]).get(arg.type);
  const file = path.join(plat.ownTemp('workov-clips'), crypto.randomUUID() + '-' + (ext ? 'image' + ext : name));
  fs.writeFileSync(file, bytes, { mode: 0o600, flag: 'wx' });
  return file;
}

function cleanTheme(value) {
  const tokens = {};
  for (const [k, v] of Object.entries(value?.tokens || {})) {
    if (/^[a-z0-9-]{1,30}$/.test(k) && typeof v === 'string' && v.length < 400 && !/[<>;{}\\]|url\s*\(/i.test(v)) tokens[k] = v;
  }
  const style = ['andon', 'cyberpunk', 'workov'].includes(value?.style) ? value.style : 'workov';
  return { style, mode: value?.mode === 'light' ? 'light' : 'dark', tokens };
}

module.exports = function createChat(ctx, { loadSdk = sdk, entry = osEntry } = {}) {
  const { home, dataDir, prefs, appDir } = ctx;
  const setup = require(path.join(appDir, 'setup.js'));
  const plat = require(path.join(appDir, 'platform.js'));
  const { createEngine } = require(path.join(appDir, 'chat-engine.js'));
  const { createBridge } = require(path.join(appDir, 'chat-bridge.js'));
  const file = path.join(dataDir, 'chat-accounts.json');
  const accounts = require(path.join(appDir, 'accounts.js')).create({ home, file, safeStorage: encryptedStore(file, entry) });
  let bridge = null, closed = false, theme = null;
  const notify = (title, body) => Promise.resolve(ctx.native('notify', { title, body, target: 'chat' })).catch(() => {});
  function push(kind, data) {
    if (closed) return;
    ctx.emit('chat', kind, data);
    bridge?.publish(kind, data);
    if (kind === 'permission' || kind === 'bgPermission') notify('Claude needs permission', 'Open Workov Chat to review the request.');
    if (kind === 'bgDone' || (kind === 'message' && data.type === 'result')) {
      notify(kind === 'bgDone' ? 'A background chat finished' : 'Claude finished', data.error || data.is_error ? 'The turn ended with an error.' : 'Open Workov Chat to read the reply.');
    }
  }

  const cwd = isDirectory(prefs.chatCwd) ? prefs.chatCwd : isDirectory(ctx.hub) ? path.dirname(ctx.hub) : home;
  // Loading chat or changing folders must not launch Claude or project MCP servers.
  const engine = createEngine({ send: push, cwd, sdk: loadSdk, warmup: false });
  const slots = { chat: { folder: cwd }, workspace: {} };
  let owner = 'chat';
  const recent = () => Array.isArray(prefs.chatRecent) ? prefs.chatRecent.filter(p => typeof p === 'string' && path.isAbsolute(p)) : [];
  function folders() {
    const fleet = ctx.hub || home, parent = path.dirname(fleet);
    const worktrees = children(parent).filter(n => n.startsWith(path.basename(fleet) + '-')).map(n => path.join(parent, n));
    const all = recent();
    return { current: engine.state().cwd, fleet, worktrees, projects: projects(home),
      recent: all.filter(isDirectory), recentAll: all.map(p => ({ path: p, missing: !isDirectory(p) })) };
  }
  function listed(p) {
    if (!isDirectory(p)) return false;
    const f = folders();
    return [f.fleet, ...f.recent, ...f.worktrees, ...f.projects.flatMap(r => [r.root, ...r.worktrees.map(w => w.path)])].some(item => sameDir(p, item));
  }
  async function activate(who, p = slots[who].folder) {
    if (!isDirectory(p)) return null;
    const slot = slots[who], current = engine.state(), switching = owner !== who;
    if (switching) slots[owner].session = current.sessionId;
    owner = who;
    const resume = switching && slot.folder && sameDir(slot.folder, p) && slot.session;
    slot.folder = p;
    slot.session = '';
    if (sameDir(current.cwd, p) && (!resume || current.sessionId === resume)) return p;
    await engine.setCwd(p);
    push('reset', {});
    if (resume) await engine.resume(resume);
    return p;
  }
  async function remember(p) {
    const selected = await activate('chat', p);
    if (!selected) return null;
    prefs.chatRecent = [selected, ...recent().filter(r => !sameDir(r, selected))].slice(0, 8);
    prefs.chatCwd = selected;
    ctx.save();
    return selected;
  }

  // Account snapshots never leave accounts.js. The webview only sees display
  // metadata and generic failure messages, even if the native keyring throws.
  function guard(fn) {
    try { return fn(); }
    catch {
      const error = 'Could not access saved accounts. Unlock your system keyring and try again.';
      notify('Claude accounts', error);
      return { error };
    }
  }
  const ownerCalls = {
    accounts: () => guard(() => accounts.list()),
    accountSave: () => guard(() => { accounts.saveCurrent(); return accounts.list(); }),
    accountRemove: id => guard(() => { accounts.remove(id); return accounts.list(); }),
    accountSwitch: id => guard(() => { const changed = accounts.switchTo(id); setup.claudeForget(); return changed; }),
  };
  const calls = {
    state: () => engine.state(),
    say: a => engine.say({ text: String(a?.text || ''), files: Array.isArray(a?.files) ? a.files.filter(f => typeof f === 'string') : [] }),
    answer: a => engine.answer(a.id, !!a.allow, !!a.always, a.input),
    interrupt: () => engine.interrupt(),
    discard: id => engine.discard(String(id)),
    sendNow: id => engine.sendNow(String(id)),
    stopTask: id => engine.stopTask(id),
    background: () => engine.background(),
    taskOutput: id => engine.taskOutput(id),
    setModel: model => engine.setModel(String(model || '')),
    setPermissionMode: mode => engine.setPermissionMode(['default', 'acceptEdits', 'plan', 'bypassPermissions', 'auto'].includes(mode) ? mode : 'default'),
    newChat() { engine.newChat(); push('reset', {}); push('state', engine.state()); },
    sessions: () => engine.sessions().catch(() => []),
    renameSession: a => engine.renameSession(a.id, a.title).catch(() => false),
    deleteSession: a => engine.deleteSession(a.id).catch(() => false),
    async resume(id) { await engine.resume(String(id)); push('state', engine.state()); return {}; },
    claude() { accounts.refreshIfSaved(); return setup.claudeStatusAsync(); },
    folders,
    setFolder: p => listed(p) ? remember(p) : null,
    context: () => engine.context(),
    usage: () => engine.usage(),
    rewind: a => engine.rewind(String(a.uuid), !!a.dry),
    thinking: n => engine.setThinking(n === null ? null : Math.max(0, Math.min(63999, Number(n) || 0))),
    mcpToggle: a => engine.toggleMcp(String(a.name), !!a.on),
    files: query => engine.files(query),
  };

  const desktop = {
    ...calls, ...ownerCalls,
    replay() {
      const events = [];
      engine.replay({ isDestroyed: () => false, send: (_, kind, data) => events.push([kind, data]) });
      return events;
    },
    async claudeLogin() {
      const result = await setup.claudeLogin(url => ctx.native('open', { url }));
      if (result?.loggedIn) guard(() => accounts.saveCurrent());
      return result;
    },
    claudeLoginCode: code => setup.claudeLoginCode(code),
    async pickFolder() {
      const chosen = await ctx.native('folder', { title: 'Choose a working folder for Claude', defaultPath: engine.state().cwd });
      return chosen ? remember(chosen) : null;
    },
    pickFiles: () => ctx.native('files', { title: 'Attach files or images' }),
    saveClip: a => clip(plat, a),
    openDashboard: () => ctx.native('dashboard', {}),
    openPath(p) {
      if (typeof p !== 'string' || !p) return;
      const full = path.resolve(engine.state().cwd, p);
      if (fs.existsSync(full)) return ctx.native('reveal', { path: full });
    },
    forgetRecent(p) {
      if (typeof p !== 'string') return recent();
      prefs.chatRecent = recent().filter(r => !sameDir(r, p));
      if (prefs.chatCwd && sameDir(prefs.chatCwd, p)) delete prefs.chatCwd;
      ctx.save();
      return prefs.chatRecent;
    },
    workspaceFolder: p => listed(p) ? activate('workspace', p) : null,
    chatActive: () => activate('chat'),
    attach: text => ctx.emit('chat', 'attach', { text: String(text || '').slice(0, 8000) }),
    theme(value) { theme = cleanTheme(value); ctx.emit('chat', 'theme', theme); },
    currentTheme: () => theme,
    remoteChat: on => togglePhone(on, true),
  };

  // Serialize tray clicks so a delayed listen cannot re-enable a disabled link.
  let pending = Promise.resolve();
  function togglePhone(on, save) {
    const next = pending.then(async () => {
      if (closed) return false;
      if (on === true && !bridge) {
        const { hub, port } = ctx;
        const identity = hub && port && (await ctx.get('/api/identity')).json;
        if (closed) return false;
        if (hub !== ctx.hub || port !== ctx.port || identity?.app !== 'worker-fleet' || identity.port !== port ||
            typeof identity.root !== 'string' || !sameDir(identity.root, hub) ||
            !fs.existsSync(path.join(hub, 'specs', 'worker-fleet.config.json'))) {
          throw Error('Connect a verified Workov hub before enabling phone chat.');
        }
        const instance = createBridge({ calls, ownerCalls, enabled: () => !closed && bridge === instance,
          assetDir: appDir, fleetDir: () => hub, exclusive: true });
        await instance.start();
        if (closed) { instance.stop(); return false; }
        bridge = instance;
      } else if (on !== true) { bridge?.stop(); bridge = null; }
      if (save) { prefs.remoteChat = !!bridge; ctx.save(); }
      return !!bridge;
    });
    pending = next.catch(() => {});
    return next;
  }
  return {
    async bind() {
      if (prefs.remoteChat !== true) return;
      try { await togglePhone(true, false); }
      catch {
        prefs.remoteChat = false;
        ctx.save();
        notify('Phone chat unavailable', 'Check that your hub is running and no other app is serving phone chat.');
      }
    },
    async call(method, args) {
      if (closed || !method.startsWith('chat:') || !Object.hasOwn(desktop, method.slice(5))) throw Error('Unsupported chat action.');
      return desktop[method.slice(5)](args);
    },
    stop() { closed = true; bridge?.stop(); bridge = null; engine.stopAll(); return pending; },
  };
};
