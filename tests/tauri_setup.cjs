'use strict';
// Run with node tests/tauri_setup.cjs on Linux or macOS. The installer and Git
// clone are real. No system keyring, provider, process signal or dashboard is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const kit = path.resolve(__dirname, '..');
const home = fs.mkdtempSync(path.join(os.tmpdir(), 'workov-setup-'));
const hub = path.join(home, 'Workov', 'hub');
const dataDir = path.join(home, 'profile');
const repo = path.join(home, 'Example shop');

function isolate() {
  const bin = path.join(home, 'bin');
  fs.mkdirSync(bin);
  for (const name of ('bash basename cat chmod cmp cp date dirname find git head ln ls mkdir mktemp mv ' +
      'readlink rm sed sort tail tr python3').split(' ')) {
    const real = execFileSync('/bin/sh', ['-c', 'command -v "$1"', 'sh', name], { encoding: 'utf8' }).trim();
    fs.symlinkSync(real, path.join(bin, name));
  }
  fs.symlinkSync(process.execPath, path.join(bin, 'node'));
  // Keep the native process.env binding. Replacing the whole object would
  // leave os.homedir() pointing at the developer's desktop profile.
  for (const key of Object.keys(process.env)) delete process.env[key];
  Object.assign(process.env, {
    HOME: home, USERPROFILE: home, PATH: bin, TMPDIR: home, XDG_CONFIG_HOME: path.join(home, '.config'),
    WORKOV_HOME: path.join(home, 'Workov'), WV_HUB_DIR: hub, WV_FLEETS_DIR: path.join(home, 'Workov/fleets'),
    GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: os.devNull, GIT_ALLOW_PROTOCOL: 'file', GIT_TERMINAL_PROMPT: '0',
    PYTHONNOUSERSITE: '1', WORKOV_RUNTIME_PREVIEW: '1', LANG: 'C.UTF-8',
  });
  assert.equal(os.homedir(), home);
  fs.writeFileSync(path.join(bin, 'ps'), '#!/bin/sh\nexit 0\n', { mode: 0o700 });
  fs.writeFileSync(path.join(bin, 'claude'), `#!/bin/sh
if [ "$2" = login ]; then echo https://example.invalid/login; else echo '{"loggedIn":false}'; fi
`, { mode: 0o700 });
}

async function run() {
  isolate();
  const events = [];
  let folder = repo, approve = true, changePid = false, pidStart = 'time 1', hosted = true;
  const ctx = {
    home, hub, port: 0, kit, dataDir, prefs: {}, save: () => events.push('save'),
    native: async (method, args) => {
      events.push([method, args]);
      if (method === 'folder') return folder;
      if (method === 'confirm') {
        if (changePid) pidStart = 'time 2';
        return approve;
      }
      if (method === 'launch') {
        assert.equal(args.hub, hub);
        ctx.port = 5098;
        return { ok: true };
      }
    },
    post: async route => { events.push(route); return { status: hosted ? 200 : 0 }; },
  };

  const platform = require('../app/platform');
  const procs = require('../app/processes');
  const quit = require('../app/quit-all');
  const realQuit = quit.quitAll;
  const pid = 1234567;
  const fake = (id, name, args, parent = 1) => ({
    ProcessId: id, Name: name, CommandLine: name + ' ' + args, ParentProcessId: parent,
    Start: pidStart, WorkingSetSize: 1024,
  });
  const unrelated = [
    fake(23, 'node', 'vitest test'), fake(24, 'bash', '/other/.claude/scripts/router-loop.sh'),
    fake(25, 'cloudflared', '--url http://127.0.0.1:5098'),
    fake(26, 'python', path.join(home, 'other/.claude/scripts/dashboard-server.py')),
  ];
  let dead = false;
  procs.snapshot = async () => dead ? unrelated : [
    ...unrelated, fake(pid, 'python3', path.join(hub, '.claude/scripts/dashboard-server.py') + ' --port 5098'),
    fake(pid + 1, 'node', 'npm-cli.js test', pid)
  ];
  const killed = [], commands = [];
  platform.killTree = async (target, start) => {
    killed.push([target, start]);
    if (target === pid) dead = true;
    return { ok: true };
  };
  quit.quitAll = options => realQuit({
    ...options, win: false, kill: platform.killTree,
    exec: async (cmd, args) => { commands.push([cmd, ...args]); return { ok: true, out: '' }; }
  });
  const { call, stop } = require('../app/src-tauri/node/setup.cjs')(ctx);

  const initial = await call('setup:checks');
  assert(!initial.ready);
  assert(initial.items.filter(i => ['claude', 'opencode', 'codex', 'google'].includes(i.id)).every(i => !i.required));
  await assert.rejects(call('setup:open', 'file:///tmp/'));
  await assert.rejects(call('setup:open', 'https://example.invalid'));
  await assert.rejects(call('setup:arbitrary'));
  await call('setup:open', initial.items.find(i => i.id === 'git').link);
  await call('setup:claudeLogin');
  assert(events.some(([method, args]) => method === 'open' && args.url === 'https://example.invalid/login'));
  assert(await call('setup:googleSkip'));
  assert(await call('setup:codexSkip'));
  assert.equal((await call('setup:checks')).offer.length, 0);
  assert.equal(await call('about:version'), require('../app/package.json').version);
  await call('setup:testNotification');
  assert.equal(events.at(-1)[0], 'notify');
  console.log('PASS provider checks, login handoff, optional accounts, notifications and About');

  // Never trust a path from the renderer. The native picker controls the selection.
  assert.equal((await call('setup:addProject', { repo: kit })).ok, false);
  assert(!fs.existsSync(hub));
  const git = (...args) => execFileSync('git', ['-C', repo, ...args], { encoding: 'utf8' });
  fs.mkdirSync(repo);
  git('init', '-q', '-b', 'main');
  fs.writeFileSync(path.join(repo, 'README.md'), 'Test');
  git('add', '.');
  git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'sample');
  approve = false;
  assert((await call('setup:addProject')).cancelled);
  assert(!fs.existsSync(hub));
  approve = true;
  const first = call('setup:addProject');
  assert.equal((await call('setup:addProject')).ok, false);
  const added = await first;
  if (!added.ok) throw Error(added.error);
  assert.equal(added.root, path.join(home, 'Workov/fleets/Example-shop'));
  assert.equal(git('status', '--porcelain'), '');
  assert.deepEqual(fs.readdirSync(repo).sort(), ['.git', 'README.md']);
  const settings = dir => JSON.parse(fs.readFileSync(path.join(dir, 'specs/worker-fleet.config.json'), 'utf8'));
  assert.equal(settings(hub).runtimeProfile.mode, 'unconfigured');
  assert(settings(added.root));
  assert((await call('setup:checks')).ready);
  assert.equal(events.filter(([method]) => method === 'launch').length, 1);
  assert.equal(events.find(([method]) => method === 'launch')[1].approved, true);
  assert((await call('setup:launch')).ok);
  assert.equal(events.filter(([method]) => method === 'launch').at(-1)[1].approved, false);
  folder = null;
  assert((await call('setup:pickFleet')).cancelled);
  folder = repo;
  assert.equal((await call('setup:pickFleet')).ok, false);
  folder = hub;
  assert((await call('setup:pickFleet')).ok);
  console.log('PASS neutral hub creation, managed clone, no source changes, folder picker and launch');

  const job = path.join(hub, 'job');
  fs.mkdirSync(job, { recursive: true });
  fs.writeFileSync(path.join(job, 'dashboard-server.pid'), String(pid));
  assert.deepEqual((await call('proc:list')).map(row => row.pid), [pid, pid + 1]);
  assert.equal((await call('proc:stop', { pid: 23, start: pidStart })).ok, false);
  approve = false;
  assert((await call('proc:stop', { pid, start: pidStart })).cancelled);
  approve = changePid = true;
  assert.equal((await call('proc:stop', { pid, start: pidStart })).ok, false);
  assert.deepEqual(killed, []);
  changePid = false;
  assert((await call('proc:stop', { pid: pid + 1, start: pidStart })).ok);
  assert.deepEqual(killed, [[pid + 1, pidStart]]);
  console.log('PASS process ownership, explicit confirmation and PID reuse guard');

  approve = false;
  assert((await call('quit:all')).cancelled);
  hosted = false;
  approve = true;
  assert.equal((await call('quit:all')).ok, false);
  assert.deepEqual(commands, []);
  assert.equal(ctx.quitting, false);
  assert.deepEqual(ctx.prefs, {});
  hosted = true;
  assert((await call('quit:all')).ok);
  assert.deepEqual(ctx.prefs, { resumeFleet: true, resumeHub: hub });
  assert(events.includes('/api/ws/pty/killall'));
  assert.equal(events.at(-1)[0], 'exit');
  assert.deepEqual(commands[0].slice(-2), [hub, added.root]);
  assert.deepEqual(commands[1].slice(-2), ['.claude/scripts/start-dashboard.sh', '--stop']);
  assert.equal(commands.length, 2);
  assert.deepEqual(killed, [[pid + 1, pidStart], [pid, pidStart]]);
  stop();
  console.log('PASS scoped shutdown with simulated commands, no unrelated process or service stopped');
}

run().catch(error => {
  const log = path.join(dataDir, 'add-project.log');
  if (fs.existsSync(log)) console.error(fs.readFileSync(log, 'utf8').slice(-650));
  console.error(error);
  process.exitCode = 1;
}).finally(() => fs.rmSync(home, { recursive: true, force: true }));
