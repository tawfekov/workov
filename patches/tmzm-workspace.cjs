#!/usr/bin/env node
// tmzm-workspace: the Workspace page (file explorer, Monaco editor, git, commit graph, terminal, side chat) + "Open workspace" /
// "Open in editor" buttons on the project cards.
//   * installs the workspace API as .claude/scripts/wv_workspace.py and hooks it into dashboard-server.py by two anchored lines
//   * installs the page assets under .claude/dashboard/workspace/ (own app + Monaco + xterm, all bundled, no CDN)
//   * adds the "Workspace" tab (nav button, tab section, styles, script) to .claude/dashboard/index.html
// Idempotent: every piece has a marker or is a byte-for-byte copy. Run after workspace-groups and tmzm-rebuild.
// usage: node tmzm-workspace.cjs [hub dir]   (default: the current directory)
const fs = require('fs');
const path = require('path');
const here = __dirname;
const hub = path.resolve(process.argv[2] || process.cwd());
const dashFile = path.join(hub, '.claude', 'dashboard', 'index.html');
const srvFile = path.join(hub, '.claude', 'scripts', 'dashboard-server.py');
const modFile = path.join(hub, '.claude', 'scripts', 'wv_workspace.py');
const ptyFile = path.join(hub, '.claude', 'scripts', 'wv_pty.py');
const assets = path.join(hub, '.claude', 'dashboard', 'workspace');
const die = (m) => { console.error('tmzm-workspace: ' + m); process.exit(1); };
if (!fs.existsSync(dashFile) || !fs.existsSync(srvFile)) { console.error('tmzm-workspace: no dashboard in ' + hub); process.exit(2); }
const rd = (n) => fs.readFileSync(path.join(here, n), 'utf8').replace(/\r\n/g, '\n');
let changed = [];

function copyIfDiff(src, dest) {
  const a = fs.readFileSync(src);
  if (fs.existsSync(dest) && Buffer.compare(a, fs.readFileSync(dest)) === 0) return;
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.writeFileSync(dest, a); changed.push(path.relative(hub, dest));
}
function copyTree(srcDir, destDir) {
  for (const e of fs.readdirSync(srcDir, { withFileTypes: true })) {
    const s = path.join(srcDir, e.name), d = path.join(destDir, e.name);
    if (e.isDirectory()) copyTree(s, d); else copyIfDiff(s, d);
  }
}
function editText(file, fn) {
  let t = fs.readFileSync(file, 'utf8'); const crlf = t.includes('\r\n'); if (crlf) t = t.replace(/\r\n/g, '\n');
  const out = fn(t); if (out === t) return false;
  fs.writeFileSync(file, crlf ? out.replace(/\n/g, '\r\n') : out); changed.push(path.relative(hub, file)); return true;
}

// ---- 1. server module + assets
copyIfDiff(path.join(here, 'tmzm-workspace.server.py.txt'), modFile);
copyIfDiff(path.join(here, 'tmzm-workspace.pty.py.txt'), ptyFile);  // ConPTY terminal (ctypes, no dependency)
copyIfDiff(path.join(here, 'tmzm-workspace.app.html'), path.join(assets, 'index.html'));
copyIfDiff(path.join(here, 'tmzm-workspace.app.css'), path.join(assets, 'app.css'));
copyIfDiff(path.join(here, 'tmzm-workspace.app.js'), path.join(assets, 'app.js'));
copyIfDiff(path.join(here, 'tmzm-workspace.worker.js'), path.join(assets, 'monaco', 'worker.js'));
const vend = path.join(here, 'tmzm-workspace.vendor');
if (!fs.existsSync(vend)) die('the bundled Monaco/xterm copy is missing next to this patch: tmzm-workspace.vendor/');
copyTree(vend, assets);

// ---- 2. dashboard-server.py: import + two route hooks (anchored; fails loudly)
editText(srvFile, (t) => {
  if (t.includes('# tmzm-workspace')) return t;
  const imp = 'import wv_git_view as wvg';
  let i = t.indexOf(imp); if (i < 0) die('ANCHOR MISSING (server): ' + imp);
  let eol = t.indexOf('\n', i);
  t = t.slice(0, eol + 1) + 'import wv_workspace as wsm  # noqa: E402  # tmzm-workspace: files, git, terminal API of the Workspace page (the terminal itself is wv_pty.py, a ConPTY pseudo console)\n' + t.slice(eol + 1);
  const g = '        if path.startswith("/api/git/"):\n            wv_git_route(self, parsed)';
  i = t.indexOf(g); if (i < 0) die('ANCHOR MISSING (server GET): ' + g.split('\n')[0]);
  t = t.slice(0, i) + '        if path.startswith("/api/ws/"):  # tmzm-workspace\n            wsm.route(self, parsed, "GET")\n            return\n\n' + t.slice(i);
  const post = t.indexOf('    def do_POST(self):'); if (post < 0) die('ANCHOR MISSING (server): def do_POST');
  const a = '        if path == "/api/action":'; i = t.indexOf(a, post); if (i < 0) die('ANCHOR MISSING (server POST): ' + a);
  t = t.slice(0, i) + '        if path.startswith("/api/ws/"):  # tmzm-workspace\n            wsm.route(self, parsed, "POST")\n            return\n\n' + t.slice(i);
  return t;
});

// ---- 3. index.html: nav button, tab section, css, script
editText(dashFile, (h) => {
  if (h.includes('id="tmzm-ws-css"')) {
    // already installed: refresh the three blocks in place when this patch carries newer ones (still idempotent: equal text = no change)
    const swap = (startMark, endMark, text) => { const i = h.indexOf(startMark); if (i < 0) return; const j = h.indexOf(endMark, i); if (j < 0) return; h = h.slice(0, i) + text + h.slice(j + endMark.length); };
    swap('<style id="tmzm-ws-css">', '</style>\n', '<style id="tmzm-ws-css">\n' + rd('tmzm-workspace.css') + '</style>\n');
    swap('<script id="tmzm-ws-js">', '</script>\n', rd('tmzm-workspace.js.txt'));
    swap('      <!-- Workspace (tmzm-workspace)', '      </section>\n', rd('tmzm-workspace.html.txt'));
    return h;
  }
  const die2 = (m) => die('ANCHOR MISSING (dashboard): ' + m);
  // nav: right after the Projects button (exists after tmzm-rebuild)
  const nav = /(<button type="button" class="tab-btn" data-tab="projects">[^\n]*<\/button>\n)/;
  if (!nav.test(h)) die2('the Projects nav button');
  h = h.replace(nav, (m) => m + '        <button type="button" class="tab-btn" data-tab="workspace"><span class="lbl">Workspace</span></button>\n');
  // tab section: before the Git page section
  const sec = '      <!-- Git: files and worktrees of one project -->';
  let i = h.indexOf(sec); if (i < 0) die2(sec);
  h = h.slice(0, i) + rd('tmzm-workspace.html.txt') + h.slice(i);
  // css + script before the end of the body
  const end = h.lastIndexOf('</body>'); if (end < 0) die2('</body>');
  h = h.slice(0, end) + '<style id="tmzm-ws-css">\n' + rd('tmzm-workspace.css') + '</style>\n' + rd('tmzm-workspace.js.txt') + h.slice(end);
  return h;
});

console.log(changed.length ? 'tmzm-workspace: applied (' + changed.length + ' file' + (changed.length === 1 ? '' : 's') + ' written)' : 'tmzm-workspace: already applied');
