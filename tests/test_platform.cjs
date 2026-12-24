// The parts that differ between Windows, macOS and Linux, on the system this runs on. Run: node tests/test_platform.cjs
const assert = require('assert'), { spawn } = require('child_process'), path = require('path');
const P = require('../app/platform'), procs = require('../app/processes');
(async () => {
  assert(path.isAbsolute(P.which('node')), 'node is found'); assert.strictEqual(P.which('no-such-program-here'), ''); assert(P.bash(), 'bash is found'); assert(P.has(P.python()), 'python is found');
  const env = { PATH: ['.', 'bin'].join(path.delimiter) }; assert.strictEqual(P.which('node', env), '', 'a relative folder in PATH never counts');
  const [a, b] = P.parsePs('  12     1  2048 Thu Dec 24 18:00:00 2026 /usr/bin/python3 -I /home/me/hub/.claude/scripts/dashboard-server.py --port 3080\n 13 12 100 Thu Dec  3 08:00:00 2026 bash .claude/scripts/router-loop.sh\n');
  assert.deepStrictEqual([a.ProcessId, a.Name, a.WorkingSetSize, a.Start], [12, 'python3', 2048 * 1024, 'Thu Dec 24 18:00:00 2026']); assert.strictEqual(b.Name, 'bash');
  const rows = procs.classify([a, b], 0); assert.deepStrictEqual(rows.map((r) => r.kind), ['dashboard', 'router']); assert(/hub/.test(rows[0].label), rows[0].label);
  assert.deepStrictEqual(P.family([a, b], 12), [13, 12]);
  const t = P.ownTemp('wv-test-own'), st = require('fs').statSync(t); assert(st.isDirectory()); if (!P.WIN) assert.strictEqual(st.mode & 0o777, 0o700);
  // a real process with a child: both are listed, both end
  const kid = 'setInterval(()=>{},1000)', p = spawn(process.execPath, ['-e', `require('child_process').spawn(process.execPath,['-e',${JSON.stringify(kid)}]);${kid}`], { stdio: 'ignore' });
  let fam = []; for (let i = 0; i < 10 && fam.length < 2; i++) { await new Promise((r) => setTimeout(r, 500)); fam = P.family(await P.snapshot(), p.pid); }
  assert.strictEqual(fam.length, 2, 'the child is seen'); assert.deepStrictEqual(await P.killTree(p.pid), { ok: true });
  let left = fam; for (let i = 0; i < 10 && left.length; i++) { await new Promise((r) => setTimeout(r, 500)); const now = new Set((await P.snapshot()).map((x) => x.ProcessId)); left = fam.filter((x) => now.has(x)); }
  assert.deepStrictEqual(left, [], 'nothing is left'); console.log('platform: ok (' + process.platform + ')');
})().catch((e) => { console.error(e); process.exit(1); });
