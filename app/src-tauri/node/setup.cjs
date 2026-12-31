'use strict';
// This module runs in the private Node host. Paths for installation and startup
// only come from native pickers, the launcher, or Workov's local configuration.
const fs = require('node:fs');
const path = require('node:path');
const platform = require('../../platform');
const projects = require('../../add-project');
const setup = require('../../setup');
const processes = require('../../processes');
const { leftovers, quitAll } = require('../../quit-all');
const { version } = require('../../package.json');

const config = 'specs/worker-fleet.config.json';
const installed = dir => typeof dir === 'string' && path.isAbsolute(dir) && fs.existsSync(path.join(dir, config));
const cancelled = { ok: false, cancelled: true };
const changed = { ok: false, error: 'That process has already ended or changed.' };

function projectRoots(home) {
  try {
    const file = path.join(home, '.workov', 'fleets.json');
    const entries = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
    return entries.map(item => item?.root).filter(root => installed(root) && path.resolve(root) !== path.parse(root).root);
  } catch { return []; }
}

// The shared classifier knows what a process does, but a matching name alone
// cannot establish ownership. Start with this hub's known processes and the
// Node host, then include their children. Never show raw command lines.
async function owned(ctx) {
  const all = await processes.snapshot();
  const ids = new Set([process.pid]);
  if (ctx.port && ctx.hub) {
    for (const p of leftovers(all, ctx.hub, ctx.port)) {
      if (p.ProcessId <= 1 || !p.Start || p.ProcessId === process.ppid) continue;
      if (/^python/i.test(p.Name) && !recorded('dashboard-server', p.ProcessId)) continue;
      if (/^cloudflared/i.test(p.Name) && !recorded('cloudflared', p.ProcessId)) continue;
      ids.add(p.ProcessId);
    }
  }
  for (const root of [...ids]) {
    for (const id of platform.family(all, root)) ids.add(id);
  }
  return all.filter(p => ids.has(p.ProcessId) && p.ProcessId > 1 && p.ProcessId !== process.ppid && p.Start);

  function recorded(name, pid) {
    try { return Number(fs.readFileSync(path.join(ctx.hub, 'job', name + '.pid'), 'utf8').trim()) === pid; }
    catch { return false; }
  }
}

module.exports = function createSetup(ctx) {
  let changing = false;
  const fleet = () => ctx.hub || require('../../workov-home').resolve().hub;
  const ask = (title, body) => ctx.native('confirm', { title, body });
  const notify = (title, body) => ctx.native('notify', { title, body }).catch(() => {});
  const report = async (title, error) => {
    await ctx.native('alert', { title, body: error });
    return { ok: false, error };
  };
  const links = new Set();

  async function checks() {
    const hub = fleet();
    const result = await setup.checks({ fleet: hub });
    // The local board and setup are useful before the owner has chosen a
    // runtime. Preserve each login option without requiring a second runtime.
    for (const item of result.items) {
      if (item.link) links.add(item.link);
      if (item.id === 'claude' || item.id === 'opencode') item.required = false;
      if (item.id === 'fleet') item.required = !installed(hub);
    }
    result.items.sort((a, b) => Number(b.required) - Number(a.required));
    result.ready = result.items.every(it => it.ok || !it.required);
    result.guidance = result.ready ? 'Open the dashboard to choose your runtime in Settings.'
      : 'Check Git, Python and Node.js. Then add a repository or choose an existing hub. Sign in only to the providers you use.';
    return result;
  }

  async function launch(hub, approved = false) {
    if (!installed(hub) || !fs.existsSync(path.join(hub, '.claude/scripts/start-dashboard.sh'))) {
      return report('Choose a Workov hub', 'Select a folder containing a Workov dashboard installation.');
    }
    if (!approved && (!ctx.port || hub !== ctx.hub)) {
      approved = await ask('Open this Workov hub?', 'Workov can run the dashboard startup script from this folder. Continue only if you trust it.\n\n' + hub);
      if (!approved) return cancelled;
    }
    const result = await ctx.native('launch', { hub, approved });
    if (!result?.ok) return report('Dashboard unavailable', result?.error || 'Check the dashboard log and try again.');
    return result;
  }

  async function addProject() {
    const bash = setup.gitBash();
    if (!bash) return report('Git is missing', 'Install Git and Bash to add a project.');
    const repo = await ctx.native('folder', { title: 'Choose a Git repository to add' });
    if (!repo) return cancelled;
    if (!path.isAbsolute(repo) || !projects.isGitRepo(repo)) return report('Invalid repository', 'Pick the project folder containing .git.');
    const hub = fleet();
    if (!hub || !path.isAbsolute(hub)) return report('Invalid hub', 'Choose a Workov hub first.');
    const name = path.basename(repo);
    const logFile = path.join(ctx.dataDir, 'add-project.log');
    const options = { kit: ctx.kit, bash, logFile };
    const first = !installed(hub);
    if (first && fs.existsSync(hub) && fs.readdirSync(hub).length) {
      return report('Hub folder is in use', 'Choose an existing Workov hub or an empty directory for a new one.');
    }
    if (!await ask('Add ' + name + '?', 'Workov will make a managed copy of ' + repo +
        ' and install shared tools in your home folder.\n\n' +
        (first ? 'Create a hub and start its dashboard in ' : 'Use the dashboard and startup script in ') + hub + '.')) return cancelled;
    if (first) {
      const result = await projects.installHub({ ...options, dir: hub });
      if (!result.ok) return report('Could not create the hub', result.error + ' See ' + logFile);
    }
    await notify('Adding ' + name, 'Preparing the managed project folder.');
    const result = await projects.install({ ...options, repo, name });
    if (!result.ok) return report('Could not add ' + name, result.error + ' See ' + logFile);
    await notify(name + ' added', 'Open the board to see this project.');
    if (!ctx.port || ctx.hub !== hub) {
      const opened = await launch(hub, true);
      if (!opened.ok) return { ...opened, added: true };
    }
    return result;
  }

  async function list() {
    return processes.classify(await owned(ctx), process.pid);
  }

  async function stop(args) {
    const { pid, start } = args || {};
    if (!Number.isSafeInteger(pid) || pid <= 1 || typeof start !== 'string' || !start) return changed;
    const find = async () => (await list()).find(row => row.pid === pid && row.start === start);
    const row = await find();
    if (!row) return changed;
    if (!await ask('Stop ' + row.label + '?', row.risk + '\n\nThis also stops its child processes.')) return cancelled;
    if ((await find())?.kind !== row.kind) return changed;
    return platform.killTree(pid, start);
  }

  async function quit() {
    const { hub, port, home } = ctx;
    if (!port || !installed(hub)) return report('Dashboard unavailable', 'Connect to a running Workov hub before stopping its services.');
    const detail = 'Stop this dashboard, its router, terminals, agents and tests in registered project folders. ' +
      'Workov will run this hub’s start-dashboard.sh --stop script. Continue only if you trust this folder. ' +
      'This can interrupt work in progress. Shared OpenCode services stay running.\n\n' + hub;
    if (!await ask('Quit Workov and stop its services?', detail)) return cancelled;
    if (hub !== ctx.hub || port !== ctx.port) return report('Hub changed', 'Open the new dashboard and try again.');
    ctx.quitting = true;
    try {
      // This authenticated workspace request also checks the hub identity and
      // recorded process ID. Do not run local scripts on a mismatched hub.
      const terminals = await ctx.post('/api/ws/pty/killall', {});
      if (terminals.status !== 200 || hub !== ctx.hub || port !== ctx.port) {
        ctx.quitting = false;
        return report('Could not stop Workov', 'The dashboard did not confirm shutdown of its terminals. Check the hub and retry.');
      }
      if (!fs.existsSync(path.join(hub, 'job/fleet-off'))) {
        ctx.prefs.resumeFleet = true;
        ctx.prefs.resumeHub = hub;
        ctx.save();
      }
      const result = await quitAll({
        hub, port, home, bash: setup.gitBash(), snapshot: () => owned(ctx),
        scope: { kit: ctx.kit, projects: projectRoots(home) }
      });
      if (!result.agents || !result.left || result.left.length) {
        await ctx.native('alert', { title: 'Some services may still be running', body: 'Check the process list before starting another hub.' });
      }
      await ctx.native('exit', {});
      return { ok: true };
    } catch (error) {
      ctx.quitting = false;
      throw error;
    }
  }

  async function call(method, args) {
    switch (method) {
      case 'setup:checks': return checks();
      case 'setup:claudeLogin': return setup.claudeLogin(url => ctx.native('open', { url }));
      case 'setup:googleLogin': return setup.googleLogin();
      case 'setup:googleSkip': return setup.googleSkip();
      case 'setup:codexLogin': return setup.codexLogin();
      case 'setup:codexSkip': return setup.codexSkip();
      case 'setup:open':
        if (!links.has(args) || !args.startsWith('https://')) throw Error('Unknown setup link.');
        return ctx.native('open', { url: args });
      case 'setup:testNotification': return notify('Workov notifications', 'Notifications are working.');
      case 'about:version': return version;
      case 'proc:list': return list();
      case 'proc:stop': return stop(args);
      case 'setup:launch':
      case 'setup:pickFleet':
      case 'setup:addProject':
      case 'quit:all':
        if (changing || ctx.quitting) return { ok: false, error: 'Another hub operation is in progress.' };
        changing = true;
        try {
          if (method === 'setup:launch') return await launch(fleet());
          if (method === 'setup:addProject') return await addProject();
          if (method === 'quit:all') return await quit();
          const hub = await ctx.native('folder', { title: 'Choose a trusted Workov hub', defaultPath: fleet() });
          return hub ? await launch(hub) : cancelled;
        } finally { changing = false; }
      default: throw Error('Unsupported setup operation.');
    }
  }
  return { call, stop: setup.stopLogin };
};
