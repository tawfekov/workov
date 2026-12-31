'use strict';
// Assemble the read-only installation kit and Node helper. Keep the same relative
// paths as a checkout so the helper can find install.sh and the shared services.
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

const app = path.resolve(__dirname, '..');
const root = path.dirname(app);
const runtime = path.join(app, 'src-tauri', 'runtime');
const files = [
  'LICENSE', 'install.sh', 'uninstall.sh', 'exclude.txt', 'profile.example.json',
  'commands', 'overlay', 'hub-files', 'wv-bin', 'patches/office', 'patches/workspace.vendor',
  'patches/install-files.py',
  ...[
    'agents', 'worker', 'agent-implementer', 'resource-rules', 'ask-before-skip',
    'never-discard', 'router-no-heavy', 'designer', 'worker-worktree', 'router-drafts-wait',
    'router-projects', 'router-gate-skips', 'agent-stages', 'worker-no-agents', 'evidence-sheets',
  ].map(name => 'patches/' + name + '.cjs'),
  ...[
    'LICENSE', '.agents/skills', '.claude', '.codex/config.toml', '.opencode/agents',
    'opencode.json', 'specs/worker-fleet.config.json',
  ].map(name => 'vendor/worker-fleet/' + name),
  ...[
    'package.json', 'src-tauri/node', 'native/clap',
    'accounts.js', 'add-project.js', 'platform.js', 'processes.js', 'quit-all.js',
    'setup.js', 'workov-home.js', 'chat-engine.js', 'chat-bridge.js',
    // The phone bridge serves these separately from Tauri's embedded assets.
    'chat.html', 'chat.css', 'chat.js', 'chat-activity.js', 'chat-boot.js', 'chat-md.js', 'chat-web.js',
  ].map(name => 'app/' + name),
  ...[
    'actions', 'brain-cli', 'brain', 'brains', 'cast', 'config', 'driver', 'index', 'memory',
    'packs', 'speech-core', 'speech-worker', 'tool-server', 'words',
  ].map(name => 'app/pet/' + name + '.js'),
];

// Use the index for membership and executable bits, including on Windows.
const tracked = execFileSync('git', ['ls-files', '-sz', '--error-unmatch', '--', ...files],
  { cwd: root, encoding: 'utf8' }).split('\0').filter(Boolean);
process.umask(0o022);
fs.rmSync(runtime, { recursive: true, force: true });
for (const record of tracked) {
  const file = record.slice(record.indexOf('\t') + 1);
  if (file.endsWith('/hooks/test_fleet_hook.py')) continue;
  const src = path.join(root, file);
  const dest = path.join(runtime, file);
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  if (file === 'vendor/worker-fleet/.agents/skills') {
    // The vendor installer supports Git's core.symlinks=false representation.
    fs.writeFileSync(dest, '../.claude/skills');
  } else {
    if (!fs.lstatSync(src).isFile()) throw Error('Expected regular file ' + file);
    fs.copyFileSync(src, dest);
  }
  fs.chmodSync(dest, record.startsWith('100755 ') ? 0o755 : 0o644);
}

// Stage installed packages exactly once at their locked paths. Walking all of
// node_modules would also ship the Tauri CLI, other targets and npm metadata.
function copyPackage(src, dest) {
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const name = entry.name;
    if (name.startsWith('.') || ['node_modules', 'test', 'tests', 'examples', 'docs'].includes(name)) continue;
    const from = path.join(src, name), to = path.join(dest, name);
    if (entry.isDirectory()) copyPackage(from, to);
    else if (entry.isFile() && /^(?:licen[cs]e.*|notice.*|claude|.*\.(?:[cm]?js|json|node|so|dll|dylib|exe))$/i.test(name)) {
      fs.copyFileSync(from, to);
      fs.chmodSync(to, (fs.statSync(from).mode & 0o111) ? 0o755 : 0o644);
    }
  }
}

const { packages } = require('../package-lock.json');
const libc = process.platform === 'linux' && (process.report.getReport().header.glibcVersionRuntime ? 'glibc' : 'musl');
for (const [dir, pkg] of Object.entries(packages)) {
  if (!dir || pkg.dev || (pkg.os && !pkg.os.includes(process.platform)) ||
      (pkg.cpu && !pkg.cpu.includes(process.arch)) || (pkg.libc && !pkg.libc.includes(libc))) continue;
  if (!/^node_modules\//.test(dir) || dir.split('/').includes('..')) throw Error('Unexpected lockfile path ' + dir);
  const src = path.join(app, dir);
  const dest = path.join(runtime, 'app', dir);
  if (!fs.existsSync(path.join(src, 'package.json')) || require(path.join(src, 'package.json')).version !== pkg.version) {
    throw Error('Missing or outdated ' + dir + '. Run npm ci in app with optional dependencies enabled.');
  }
  copyPackage(src, dest);
}
