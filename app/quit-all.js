'use strict';
// Quit Workov completely: agents, router, OpenCode service, dashboard and phone tunnel stop too, not only this app.
// Order matters: first nothing new may start (job/fleet-off), then the agents stop (wv-stop.py saves their uncommitted work as patches),
// then what they ran on. Every step is best effort and bounded in time; the result says what is still running.
const fs = require('node:fs');
const path = require('node:path');
const { execFile } = require('node:child_process');

const { WIN, python, killTree } = require('./platform');
// Only this hub's own dashboard and tunnel, and the router loop: never another program that merely looks similar.
function leftovers(all, hub, port) {
  const windows = WIN || /^[A-Za-z]:[\\/]/.test(hub);
  const norm = (s) => {
    const value = String(s || '').replace(/\\/g, '/');
    return windows ? value.toLowerCase() : value;
  };
  const root = norm(hub).replace(/\/+$/, '') + '/';
  const router = root + '.claude/scripts/router-loop.sh';
  return all.filter((p) => {
    const c = norm(p.CommandLine).trim(), n = String(p.Name || '');
    if (/^python3?(\.exe)?$/i.test(n)) {
      const script = root + '.claude/scripts/dashboard-server.py';
      return [' ' + script + ' ', ' "' + script + '" '].some((arg) => (c + ' ').includes(arg));
    }
    if (/^bash(\.exe)?$/i.test(n)) {
      const args = c.replace(/^(?:"[^"]+"|\S+)\s+/, '');
      return args === router || args === '"' + router + '"';
    }
    if (/^cloudflared(\.exe)?$/i.test(n)) return new RegExp('127\\.0\\.0\\.1:' + port + '(?!\\d)').test(c);
    return false;
  });
}

function run(cmd, args, opts) {
  return new Promise((resolve) => execFile(cmd, args, { windowsHide: true, maxBuffer: 16 * 1024 * 1024, ...opts }, (err, out, errOut) => resolve({ ok: !err, out: String(out || '') + String(errOut || '') })));
}

async function quitAll({ hub, port, bash, home, snapshot, log = () => {}, exec = run, win = WIN, kill = killTree, scope }) {
  const job = path.join(hub, 'job'), off = path.join(job, 'fleet-off');
  const wasOn = !fs.existsSync(off); // the caller switches the fleet on again at the next start
  try { if (wasOn && fs.existsSync(job)) fs.writeFileSync(off, new Date().toISOString()); } catch (e) { log('fleet-off not written: ' + e.message); }
  const step = async (name, cmd, args, opts) => { const r = await exec(cmd, args, opts); log(`${name}: ${r.ok ? 'done' : 'failed'} ${r.out.trim().slice(-600)}`); return r.ok; };
  // Tauri can attach to an existing hub. Use the kit's scoped stop command in
  // that case and leave services shared with unrelated applications alone.
  const stop = scope ? path.join(scope.kit, 'wv-bin', 'wv-stop.py') : path.join(home, '.wv-bin', 'wv-stop.py');
  let agents = true;
  if (fs.existsSync(stop)) agents = await step('agents', win ? 'python' : python(), ['-I', stop, ...(scope ? [hub, ...scope.projects] : [])], { timeout: 120000 });
  else if (scope) agents = false;
  if (!scope) await step('opencode service', ...(win ? [process.env.ComSpec || 'cmd.exe', ['/d', '/c', 'opencode', 'service', 'stop']] : ['opencode', ['service', 'stop']]), { timeout: 20000 });
  if (bash && fs.existsSync(path.join(hub, '.claude', 'scripts', 'start-dashboard.sh'))) await step('dashboard', bash, ['.claude/scripts/start-dashboard.sh', '--stop'], { cwd: hub, timeout: 40000 });
  let left = [];
  for (let i = 0; i < 2; i++) {
    try { left = leftovers(await snapshot(), hub, port); } catch (e) { log('process list failed: ' + e.message); return { wasOn, agents, left: null }; }
    if (!left.length || i) break;
    for (const p of left) {
      if (win && !scope) await step('stop ' + p.ProcessId, 'taskkill.exe', ['/PID', String(p.ProcessId), '/T', '/F'], { timeout: 15000 });
      else { const r = await kill(p.ProcessId, p.Start); log(`stop ${p.ProcessId}: ${r.ok ? 'done' : 'failed ' + r.error}`); }
    }
  }
  return { wasOn, agents, left: left.map((p) => p.Name) };
}
module.exports = { quitAll, leftovers };
