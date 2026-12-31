// Quit stops everything of this hub in the right order and nothing else. No real process is touched. Run: node tests/test_quit_all.cjs
const assert = require('assert'), fs = require('fs'), os = require('os'), path = require('path');
const { quitAll, leftovers } = require('../app/quit-all');
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'wv-quit-')), hub = path.join(tmp, 'hub'), home = path.join(tmp, 'home');
for (const d of [path.join(hub, 'job'), path.join(hub, '.claude', 'scripts'), path.join(home, '.wv-bin')]) fs.mkdirSync(d, { recursive: true });
fs.writeFileSync(path.join(hub, '.claude', 'scripts', 'start-dashboard.sh'), ''); fs.writeFileSync(path.join(home, '.wv-bin', 'wv-stop.py'), '');
const P = (ProcessId, Name, CommandLine) => ({ ProcessId, Name, CommandLine });
const mine = [P(1, 'python3.exe', `python3 ${hub}\\.claude\\scripts\\dashboard-server.py --port 3082`), P(2, 'bash.exe', 'bash "' + hub + '/.claude/scripts/router-loop.sh"'), P(3, 'cloudflared.exe', 'cloudflared tunnel run --url http://127.0.0.1:3082 fleet')];
const others = [P(4, 'python.exe', 'python C:/other/hub/.claude/scripts/dashboard-server.py'), P(5, 'cloudflared.exe', 'cloudflared --url http://127.0.0.1:30820'), P(6, 'node.exe', 'node npm-cli.js test'), P(7, 'claude.exe', 'claude -r'), P(8, 'bash.exe', 'bash -c "cat .claude/scripts/router-loop.sh | head"')];
(async () => {
  others.push(P(9, 'bash', 'bash /other/hub/.claude/scripts/router-loop.sh'),
    P(10, 'bash', 'bash .claude/scripts/router-loop.sh'),
    P(11, 'bash', 'bash -c "cat ' + hub + '/.claude/scripts/router-loop.sh"'),
    P(12, 'python3', 'python3 ' + hub + '/.claude/scripts/dashboard-server.py.bak'));
  const windows = P(13, 'bash.exe', '"C:\\Program Files\\Git\\bin\\bash.exe" "C:\\My Hub\\.claude\\scripts\\router-loop.sh"');
  assert.deepStrictEqual(leftovers([windows], 'c:/my hub', 3082), [windows]);
  assert.deepStrictEqual(leftovers([windows], 'c:/other hub', 3082), []);
  assert.deepStrictEqual(leftovers([...mine, ...others], hub, 3082).map((p) => p.ProcessId), [1, 2, 3]);
  let alive = [...mine, ...others]; const calls = [];
  const exec = async (cmd, args) => { const line = [path.basename(cmd), ...args.map((a) => path.basename(a))].join(' '); calls.push(line); if (/wv-stop/.test(line)) assert(fs.existsSync(path.join(hub, 'job', 'fleet-off')), 'nothing new may start before the agents stop'); if (/^taskkill/.test(line)) alive = alive.filter((p) => String(p.ProcessId) !== args[1]); return { ok: true, out: '' }; };
  const o = { hub, port: 3082, bash: 'bash', home, snapshot: async () => alive, exec, win: true };
  assert.deepStrictEqual(await quitAll(o), { wasOn: true, agents: true, left: [] });
  assert.deepStrictEqual(calls.map((c) => (/wv-stop|service stop|--stop|taskkill/.exec(c) || [])[0]), ['wv-stop', 'service stop', '--stop', 'taskkill', 'taskkill', 'taskkill']);
  assert.deepStrictEqual(alive, others);
  assert.strictEqual((await quitAll(o)).wasOn, false, 'a fleet that was already off is not switched on at the next start');
  alive = [...mine]; assert.deepStrictEqual((await quitAll({ ...o, exec: async () => ({ ok: false, out: 'no' }) })), { wasOn: false, agents: false, left: mine.map((p) => p.Name) });
  fs.rmSync(tmp, { recursive: true, force: true }); console.log('quit-all: ok');
})().catch((e) => { console.error(e); process.exit(1); });
