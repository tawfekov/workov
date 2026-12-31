// Everything that differs between Windows, macOS and Linux, in one place: finding programs, bash, the process list and stopping a process.
'use strict';
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const { execFile, spawn } = require('node:child_process');
const WIN = process.platform === 'win32', MAC = process.platform === 'darwin';

// An app started from the Dock or a Linux menu gets a very short PATH: add the usual places, so the tools the owner installed are found (also by child processes).
function fixPath(env = process.env) {
  if (WIN) return; const h = os.homedir(), have = String(env.PATH || '').split(':').filter(Boolean);
  const more = ['/opt/homebrew/bin', '/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin', path.join(h, '.local/bin'), path.join(h, '.opencode/bin'), path.join(h, '.npm-global/bin'), path.join(h, '.local/share/pnpm'), path.join(h, 'Library/pnpm'), path.join(h, '.bun/bin')];
  env.PATH = [...have, ...more.filter((d) => !have.includes(d) && fs.existsSync(d))].join(':');
}
// full path of a program, or ''. No process is started for it, and only absolute folders count, so a file in the current folder is never picked up.
function which(name, env = process.env) {
  const ends = WIN ? ['.exe', '.cmd', '.bat', '.com'] : [''];
  for (const d of String(env.PATH || env.Path || '').split(path.delimiter)) {
    const dir = d.replace(/^"|"$/g, ''); if (!path.isAbsolute(dir)) continue;
    for (const x of ends) { const f = path.join(dir, name + x); try { if (!fs.statSync(f).isFile()) continue; if (!WIN) fs.accessSync(f, fs.constants.X_OK); return f; } catch { /* not here */ } }
  }
  return '';
}
const has = (name) => !!which(name);
const python = () => (WIN ? (has('python') ? 'python' : 'python3') : has('python3') ? 'python3' : 'python');
function bash() { return WIN ? ['C:\\Program Files\\Git\\bin\\bash.exe', 'C:\\Program Files (x86)\\Git\\bin\\bash.exe'].find((p) => fs.existsSync(p)) || null : which('bash') || null; }

const PS = "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,@{n='Start';e={$_.CreationDate.ToString('o')}},CommandLine,WorkingSetSize | ConvertTo-Json -Compress";
// "  12   1  2048 Thu Dec 24 18:00:00 2026 /usr/bin/python3 -I x.py" -> the same fields Windows gives
function parsePs(text) {
  return String(text).split('\n').map((l) => /^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+\s+\S+\s+\d+\s+[\d:]+\s+\d+)\s+(.*)$/.exec(l)).filter(Boolean).map((m) => {
    const exe = m[5].split(/\s/)[0]; return { ProcessId: +m[1], ParentProcessId: +m[2], WorkingSetSize: m[3] * 1024, Start: m[4].replace(/\s+/g, ' '), Name: path.posix.basename(exe), ExecutablePath: exe, CommandLine: m[5] };
  });
}
function snapshot() {
  return new Promise((resolve, reject) => {
    const done = (read) => (err, out) => { if (err) return reject(err); try { resolve(read(out)); } catch (e) { reject(e); } };
    if (WIN) execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', PS], { maxBuffer: 64 * 1024 * 1024, windowsHide: true, timeout: 30000 }, done((o) => { const j = JSON.parse(o); return Array.isArray(j) ? j : [j]; }));
    else execFile('ps', ['-axww', '-o', 'pid=,ppid=,rss=,lstart=,args='], { maxBuffer: 64 * 1024 * 1024, timeout: 30000, env: { ...process.env, LC_ALL: 'C' } }, done(parsePs));
  });
}
// a process and everything it started, children first
function family(all, pid) {
  const out = [], seen = new Set(); const go = (id) => { if (seen.has(id)) return; seen.add(id); for (const p of all) if (p.ParentProcessId === id) go(p.ProcessId); out.push(id); };
  go(pid); return out;
}
async function killTree(pid, expectedStart) {
  const changed = { ok: false, error: 'That process has already ended or changed.' };
  if (WIN && expectedStart && !(await snapshot()).some(p => p.ProcessId === pid && p.Start === expectedStart)) return changed;
  if (WIN) return new Promise((ok) => execFile('taskkill.exe', ['/PID', String(pid), '/T', '/F'], { windowsHide: true, timeout: 20000 }, (err) => ok(err ? { ok: false, error: String(err.message || err).slice(0, 200) } : { ok: true })));
  try {
    const was = await snapshot(), ids = family(was, pid).filter((i) => i > 1 && i !== process.pid), born = new Map(was.map((p) => [p.ProcessId, p.Start]));
    if (expectedStart && born.get(pid) !== expectedStart) return changed;
    const hit = (list, sig) => { for (const i of list) try { process.kill(i, sig); } catch { /* already gone */ } };
    const alive = async () => { const now = new Map((await snapshot()).map((p) => [p.ProcessId, p.Start])); return ids.filter((i) => now.has(i) && now.get(i) === born.get(i)); }; // same id and same start: never a new process that got the number
    hit(ids, 'SIGTERM'); let left = ids;
    for (let i = 0; i < 6 && left.length; i++) { await new Promise((r) => setTimeout(r, 500)); left = await alive(); }
    if (left.length) { hit(left, 'SIGKILL'); await new Promise((r) => setTimeout(r, 300)); left = await alive(); }
    return left.length ? { ok: false, error: 'It did not stop.' } : { ok: true };
  } catch (e) { return { ok: false, error: String(e.message || e).slice(0, 200) }; }
}
// a program the owner has to answer, in a terminal window of its own
function openTerminal(exe, args = []) { // args: fixed words of ours only
  const cwd = os.homedir(), go = (cmd, args) => { const p = spawn(cmd, args, { detached: true, stdio: 'ignore', windowsHide: false, cwd }); p.on('error', () => {}); p.unref(); return true; };
  if (WIN) return go('cmd.exe', ['/k', exe, ...args]);
  const full = path.isAbsolute(exe) ? exe : which(exe); if (!full) return false; if (MAC) return args.length ? go('osascript', ['-e', `tell application "Terminal" to do script "'${full}' ${args.join(' ')}"`, '-e', 'tell application "Terminal" to activate']) : go('open', ['-a', 'Terminal', full]);
  const t = ['x-terminal-emulator', 'gnome-terminal', 'konsole', 'xfce4-terminal', 'xterm'].find(has); return t ? go(t, t === 'gnome-terminal' ? ['--', full, ...args] : ['-e', full, ...args]) : false;
}
// a temp folder only this user can read; on Linux and macOS /tmp is shared, so the name carries the user and a folder of somebody else is refused
function ownTemp(name) {
  const dir = path.join(os.tmpdir(), WIN ? name : `${name}-${process.getuid()}`); fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  if (!WIN) { const s = fs.lstatSync(dir); if (!s.isDirectory() || s.uid !== process.getuid()) throw new Error('The temp folder ' + dir + ' belongs to somebody else.'); fs.chmodSync(dir, 0o700); }
  return dir;
}
// Linux has no login item: a small file in the autostart folder does it. An AppImage runs from a mount that is gone later, so its own file is named.
const desktopEntry = (exe, name) => `[Desktop Entry]\nType=Application\nName=${name}\nExec="${exe.replace(/(["`$\\])/g, '\\$1').replace(/%/g, '%%')}" --hidden\nTerminal=false\nX-GNOME-Autostart-enabled=true\n`;
function linuxAutostart(on, name, exe = process.env.APPIMAGE || process.execPath, base = process.env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config')) {
  const f = path.join(base, 'autostart', name.toLowerCase() + '.desktop');
  if (on) { fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f, desktopEntry(exe, name)); } else fs.rmSync(f, { force: true });
  return f;
}
module.exports = { linuxAutostart, ownTemp, WIN, MAC, fixPath, which, has, python, bash, snapshot, parsePs, family, killTree, openTerminal };
