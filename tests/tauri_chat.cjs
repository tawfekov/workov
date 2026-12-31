// Offline integration of the Tauri renderer adapter, real chat engine, account
// store and loopback bridge. Only the Claude SDK, OS keyring and dialogs are fakes.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const createChat = require('../app/src-tauri/node/chat.cjs');

function fixture(t) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'workov-chat-test-'));
  const appDir = path.resolve(__dirname, '../app');
  const hub = path.join(home, 'Workov', 'hub'), dataDir = path.join(home, 'data');
  const project = path.join(home, 'Workov', 'fleets', 'Site');
  const ticket = project + '-tickets/123';
  const picked = path.join(home, 'New folder');
  const prefs = {}, events = [], native = [], queries = [], answers = [];
  for (const dir of [ticket, project, picked, path.join(home, '.workov'), path.join(home, '.claude'),
    path.join(hub, 'specs'), path.join(hub, 'job')]) fs.mkdirSync(dir, { recursive: true });
  const doc = path.join(project, 'task.md');
  fs.writeFileSync(doc, 'test');
  fs.writeFileSync(path.join(hub, 'specs/worker-fleet.config.json'), '{}');
  fs.writeFileSync(path.join(home, '.workov/fleets.json'), JSON.stringify([{ root: project, group: 'Demo' }]));
  const ctx = {
    home, appDir, hub, dataDir, prefs, port: 3900, save() {},
    async get(route) {
      assert.equal(route, '/api/identity');
      return { status: 200, json: { app: 'worker-fleet', port: 3900, root: hub } };
    },
    emit(target, event, data) { assert.equal(target, 'chat'); events.push([event, data]); },
    async native(action, arg) {
      native.push([action, arg]);
      if (action === 'folder') return picked;
      if (action === 'files') return [doc];
    },
  };
  const sdk = {
    async listSessions() { return [{ sessionId: 'offline', summary: 'Past chat' }]; },
    async getSessionMessages() { return []; },
    async *query({ prompt, options }) {
      for await (const item of prompt) {
        queries.push([item, options]);
        const answer = await options.canUseTool('Read', { file_path: doc }, { signal: options.abortController.signal });
        answers.push(answer.behavior);
        yield { type: 'result', result: 'Fixture reply' };
      }
    },
  };
  let key = null;
  const entry = () => ({ getSecret: () => key, setSecret: bytes => { key = Buffer.from(bytes); } });
  const chat = createChat(ctx, { entry, loadSdk: async () => sdk });
  t.after(async () => { await chat.stop(); fs.rmSync(home, { recursive: true, force: true }); });
  const call = (name, args) => chat.call('chat:' + name, args);
  return { ctx, hub, home, project, ticket, picked, prefs, events, queries, native, answers, call, chat, doc, appDir, dataDir };
}

test('the preload exposes the existing renderer API and replays only to the requesting view', async t => {
  const { call, appDir, chat, events } = fixture(t);
  const page = { location: { search: '?host=desktop' }, URLSearchParams, window: {} };
  const received = [];
  page.window.workov = { invoke: chat.call, listen(fn) { this.dispatch = fn; } };
  vm.runInNewContext(fs.readFileSync(path.join(appDir, 'src-tauri/ui/chat-preload.js'), 'utf8'), page);
  const api = page.window.fleetChat;
  for (const match of fs.readFileSync(path.join(appDir, 'chat.js'), 'utf8').matchAll(/fleetChat\.(\w+)/g)) {
    if (match[1] !== 'web') assert.equal(typeof api[match[1]], 'function', match[1]);
  }
  assert.equal(api.remoteChat, undefined);
  await assert.rejects(chat.call('chat:constructor'));
  await assert.rejects(chat.call('setup:launch'));
  await call('theme', { style: 'workov', mode: 'dark', tokens: { bg: '#222', bad: 'url(resource)' } });
  api.on((kind, data) => received.push([kind, data]));
  await api.setModel('test-model');
  assert.equal(received[0][0], 'theme');
  assert.deepEqual(received[0][1].tokens, { bg: '#222' });
  assert.equal((await api.state()).model, 'test-model');
  const previous = events.length;
  await api.replay();
  assert.equal(events.length, previous);
  assert.deepEqual(received.map(([event]) => event), ['theme', 'reset', 'state']);
  assert.equal((await api.sessions())[0].title, 'Past chat');
});

test('native pickers, attachment storage, folders and workspace handoff stay scoped', async t => {
  const { home, project, ticket, picked, prefs, native, queries, call, doc } = fixture(t);
  assert.deepEqual((await call('folders')).projects[0].worktrees, [{ name: '123', path: ticket }]);
  assert.equal(await call('workspaceFolder', home), null);
  assert.equal(await call('pickFolder'), picked);
  assert.equal(await call('workspaceFolder', ticket), ticket);
  assert.equal(await call('chatActive'), picked);
  assert.equal(prefs.chatCwd, picked);
  assert.equal(await call('setFolder', project), project);
  assert.deepEqual(await call('files', 'task'), ['task.md']);
  await call('openPath', 'task.md');
  assert.deepEqual(native.at(-1), ['reveal', { path: doc }]);
  assert.deepEqual(await call('pickFiles'), [doc]);
  assert.deepEqual(await call('forgetRecent', picked), [project]);
  const old = process.env.TMPDIR;
  process.env.TMPDIR = home;
  try {
    const saved = await call('saveClip', { name: '../file', type: 'image/png', data: 'YWJj' });
    assert.ok(saved.startsWith(home + path.sep));
    assert.equal(fs.readFileSync(saved, 'utf8'), 'abc');
  } finally { if (old) process.env.TMPDIR = old; else delete process.env.TMPDIR; }
  assert.deepEqual(queries, []);
});

test('streamed turns retain queued work and require permission', async t => {
  const { call, events, native, queries, answers, doc } = fixture(t);
  const wait = async fn => {
    for (let i = 0; i < 80; i++) {
      if (fn()) return;
      await new Promise(resolve => setTimeout(resolve, 5));
    }
    assert.fail('Expected chat event never arrived');
  };
  await call('say', { text: 'first', files: [doc] });
  const id = await call('say', { text: 'second' });
  assert.equal(events.find(([kind]) => kind === 'queued')[1].uuid, id);
  for (const [i, allow] of [false, true].entries()) {
    const permissions = () => events.filter(([kind]) => kind === 'permission');
    await wait(() => permissions().length === i + 1);
    await call('answer', { id: permissions()[i][1].id, allow });
  }
  await wait(() => events.filter(([kind]) => kind === 'message').length === 2);
  assert.deepEqual(answers, ['deny', 'allow']);
  assert.equal(queries.length, 2);
  assert.equal(queries[0][0].message.content[0].text, '@' + doc + '\nfirst');
  assert.ok(native.some(([action]) => action === 'notify'));
  assert.ok(!JSON.stringify(native).includes('Fixture reply'));
  assert.ok((await call('replay')).some(([kind]) => kind === 'permissionDone'));
});

test('saved accounts round-trip with the OS key adapter and fail closed on keyring errors', async t => {
  const { ctx, home, dataDir, call } = fixture(t);
  const credentials = path.join(home, '.claude/.credentials.json');
  function signIn(id) {
    fs.writeFileSync(credentials, JSON.stringify({ claudeAiOauth: { refreshToken: id + '-private-value' } }));
    fs.writeFileSync(path.join(home, '.claude.json'), JSON.stringify({ oauthAccount: { emailAddress: id + '@example.test', accountUuid: id } }));
  }
  signIn('one');
  await call('accountSave');
  signIn('two');
  assert.equal((await call('accountSave')).length, 2);
  const saved = fs.readFileSync(path.join(dataDir, 'chat-accounts.json'), 'utf8');
  assert.ok(!saved.includes('private-value'));
  assert.ok(!JSON.stringify(await call('accounts')).includes('private-value'));
  const locked = createChat(ctx, { entry() { throw Error('keyring locked'); } });
  assert.ok((await locked.call('chat:accountSwitch', 'one')).error);
  assert.ok((await locked.call('chat:accountSave')).error);
  await locked.stop();
  assert.equal(fs.readFileSync(path.join(dataDir, 'chat-accounts.json'), 'utf8'), saved);
  assert.ok(await call('accountSwitch', 'one'));
  assert.equal(JSON.parse(fs.readFileSync(credentials)).claudeAiOauth.refreshToken, 'one-private-value');
  assert.equal((await call('accountRemove', 'two')).length, 1);
});

test('phone chat is opt-in, authenticates the bridge and cannot take over an active owner', async t => {
  const { ctx, hub, call, prefs } = fixture(t);
  const file = path.join(hub, 'job/chat-bridge.json');
  assert.ok(!fs.existsSync(file));
  ctx.port = 3901;
  await assert.rejects(call('remoteChat', true), /verified/);
  assert.ok(!fs.existsSync(file));
  ctx.port = 3900;
  assert.equal(await call('remoteChat', true), true);
  assert.equal(prefs.remoteChat, true);
  const record = JSON.parse(fs.readFileSync(file, 'utf8'));
  const base = 'http://127.0.0.1:' + record.port;
  const headers = { 'x-bridge-secret': record.secret, 'content-type': 'application/json' };
  const request = (call, args) => fetch(base + '/call', { method: 'POST', headers, body: JSON.stringify({ call, args }) });
  assert.equal((await fetch(base + '/status')).status, 401);
  assert.equal((await request('state')).status, 200);
  assert.equal((await request('accounts')).status, 403);
  assert.equal((await request('pickFolder')).status, 400);
  assert.equal((await request('setPermissionMode', 'bypassPermissions')).status, 403);
  const competing = createChat({ ...ctx, prefs: {} });
  await assert.rejects(competing.call('chat:remoteChat', true), /Another app/);
  await competing.stop();
  assert.equal((await request('state')).status, 200);
  const events = await fetch(base + '/events', { headers });
  assert.equal(events.status, 200);
  assert.equal(await call('remoteChat', false), false);
  assert.ok(!fs.existsSync(file));
  assert.equal(prefs.remoteChat, false);
  await assert.rejects(fetch(base + '/status', { headers }));
  const resumed = createChat({ ...ctx, prefs: { remoteChat: true } });
  t.after(() => resumed.stop());
  assert.ok(!fs.existsSync(file));
  await resumed.bind();
  assert.ok(fs.existsSync(file));
  await resumed.stop();
  assert.ok(!fs.existsSync(file));
});
