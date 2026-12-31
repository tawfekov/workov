#!/usr/bin/env node
// Smoke test of a hub's dashboard: inline, workspace and quick tour scripts parse, both Python modules compile, the import resolver
// works on a throwaway project, and quick-actions is idempotent on a copy of the dashboard. No server is started and the hub is not changed.
// usage: node tests/smoke_dashboard.cjs [hub dir]   (default: ~/Workov/hub)
const fs = require('fs'), os = require('os'), path = require('path'), vm = require('vm');
const { spawnSync } = require('child_process');
const hub = path.resolve(process.argv[2] || path.join(os.homedir(), 'Workov', 'hub'));
const dash = path.join(hub, '.claude', 'dashboard'), scripts = path.join(hub, '.claude', 'scripts');
const patches = path.join(__dirname, '..', 'patches');
let fails = 0;
const ok = (n) => console.log('ok   ' + n);
const bad = (n, why) => { fails++; console.log('FAIL ' + n + (why ? ': ' + String(why).split('\n')[0].slice(0, 200) : '')); };
const check = (n, fn) => { try { fn(); ok(n); } catch (e) { bad(n, e.message || e); } };
const py = (args, input) => spawnSync(process.platform === 'win32' ? 'python' : 'python3', args, { encoding: 'utf8', input });

check('inline scripts of index.html parse', () => {
  const html = fs.readFileSync(path.join(dash, 'index.html'), 'utf8');
  let n = 0;
  for (const m of html.matchAll(/<script(?![^>]*\bsrc)[^>]*>([\s\S]*?)<\/script>/g)) { new vm.Script(m[1], { filename: 'inline-' + (++n) }); }
  if (!n) throw new Error('no inline scripts found');
});
check('workspace/app.js parses', () => new vm.Script(fs.readFileSync(path.join(dash, 'workspace', 'app.js'), 'utf8'), { filename: 'app.js' }));
check('quick tour script parses', () => new vm.Script(fs.readFileSync(path.join(dash, 'vendor', 'workov-guide-v1.js'), 'utf8'), { filename: 'workov-guide-v1.js' }));
for (const f of ['dashboard-server.py', 'wv_workspace.py']) {
  check(f + ' compiles', () => { const r = py(['-I', '-c', 'import sys;compile(open(sys.argv[1],encoding="utf-8").read(),sys.argv[1],"exec")', path.join(scripts, f)]); if (r.status) throw new Error(r.stderr); });
}
check('import resolver finds files and refuses to leave the project', () => {
  const t = fs.mkdtempSync(path.join(os.tmpdir(), 'wv-smoke-'));
  fs.mkdirSync(path.join(t, 'src', 'ui'), { recursive: true });
  fs.writeFileSync(path.join(t, 'src', 'ui', 'Button.tsx'), 'export default function Button(){}\nexport const size = 1\n');
  fs.writeFileSync(path.join(t, 'src', 'App.tsx'), "import B from './ui/Button'\n");
  fs.writeFileSync(path.join(t, 'tsconfig.json'), '{"compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"]}}}');
  const code = 'import sys,json;sys.path.insert(0,sys.argv[1]);import wv_workspace as w\n' +
    'a=w.op_resolve(sys.argv[2],{"spec":["./ui/Button"],"from":["src/App.tsx"]});b=w.op_resolve(sys.argv[2],{"spec":["@/ui/Button"],"from":["src/App.tsx"]})\n' +
    'c=w.op_resolve(sys.argv[2],{"spec":["../../../etc/passwd"],"from":["src/App.tsx"]});d=w.op_files(sys.argv[2])\n' +
    'print(json.dumps([a.get("path"),b.get("path"),c.get("found"),sorted(d["files"])]))';
  const r = py(['-I', '-c', code, scripts, t]);
  fs.rmSync(t, { recursive: true, force: true });
  if (r.status) throw new Error(r.stderr.split('\n').filter(Boolean).pop());
  const [a, b, c, files] = JSON.parse(r.stdout);
  if (a !== 'src/ui/Button.tsx' || b !== 'src/ui/Button.tsx') throw new Error('relative or alias import not resolved: ' + a + ' / ' + b);
  if (c !== false) throw new Error('a path outside the project resolved');
  if (files.length !== 3) throw new Error('file list has ' + files.length + ' entries, expected 3');
});
check('quick-actions is idempotent', () => {
  const t = fs.mkdtempSync(path.join(os.tmpdir(), 'wv-smoke-'));
  fs.mkdirSync(path.join(t, '.claude', 'dashboard'), { recursive: true });
  fs.copyFileSync(path.join(dash, 'index.html'), path.join(t, '.claude', 'dashboard', 'index.html'));
  const run = () => spawnSync(process.execPath, [path.join(patches, 'quick-actions.cjs'), t], { encoding: 'utf8' });
  run(); const one = fs.readFileSync(path.join(t, '.claude', 'dashboard', 'index.html'));
  const r2 = run(); const two = fs.readFileSync(path.join(t, '.claude', 'dashboard', 'index.html'));
  fs.rmSync(t, { recursive: true, force: true });
  if (r2.status) throw new Error(r2.stderr);
  if (Buffer.compare(one, two)) throw new Error('second run changed the file');
});
console.log(fails ? '\n' + fails + ' check(s) failed' : '\nall checks passed');
process.exit(fails ? 1 : 0);
