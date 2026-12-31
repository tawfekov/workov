#!/usr/bin/env node
// remove-git-tab: the Workspace page covers git, so the old Git views go: the Git page (#tab-git), the Git tab of the ticket drawer,
// and the Git button on the project cards (their "Open workspace" button stays). The git script is replaced by a small stub, so
// nothing polls or throws, and any old caller of wvGit.openProject opens the workspace instead. #git in the URL opens the Workspace.
// Server routes (/api/git/...) are not touched. Runs after dashboard-topbar. Idempotent: each step acts only while its old text is there.
// usage: node remove-git-tab.cjs <path to dashboard/index.html>
const fs = require('fs');
const path = require('path');
const file = process.argv[2] || path.join(process.cwd(), '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('remove-git-tab: no dashboard file at ' + file); process.exit(2); }
let h = fs.readFileSync(file, 'utf8');
const NL = h.includes('\r\n') ? '\r\n' : '\n';
if (NL === '\r\n') h = h.replace(/\r+\n/g, '\n');
const before = h;
const soft = (re, rep) => { h = h.replace(re, () => rep); };

// 1. the page, the drawer tab button and the drawer tab content
soft(/      <!-- Git: files and worktrees of one project -->\n      <section id="tab-git"[\s\S]*?<\/section>\n/, '');
soft(/ *<button type="button" class="d-tab-btn"[^\n]*id="dtab-git"[^\n]*<\/button>\n/, '');
soft(/ *<div id="d-tab-content-git"[^\n]*<\/div><\/div>\n/, '');
// 2. drawer tab switch no longer asks the git script for anything
soft(/ *if \(tabName === 'git' && window\.wvGit\) window\.wvGit\.drawer\(\);\n/, '');
// 3. the project card: no Git button (the workspace buttons are added to the same footer by workspace)
soft(/ *var git = zc\('button', 'z-btn'\); git\.type = 'button'; git\.append\(zi\('git'\)[^\n]*\n/, '');
soft(/f\.append\(open, git\);/, 'f.append(open);');
// 4. #git (old links, bookmarks) goes to the Workspace page
soft(/ *git: 'git',\n/g, '');
if (!h.includes("git: 'workspace'")) {
  const a = 'const HASH_VIEW = {\n';
  const i = h.indexOf(a);
  if (i < 0) { console.error('remove-git-tab: ANCHOR MISSING: HASH_VIEW'); process.exit(1); }
  h = h.slice(0, i + a.length) + "        git: 'workspace',\n" + h.slice(i + a.length);
}
// 5. the git script becomes a stub (no polling, no listeners on the removed elements)
const STUB = '<script id="wvg-js">\n/* remove-git-tab: the Git page and drawer tab are gone; the Workspace page covers git */\nwindow.wvGit = { openProject: function (name) { if (window.wvWorkspace) window.wvWorkspace.open(name); else if (window.switchMainTab) switchMainTab(\'workspace\'); }, drawer: function () {} };\n</script>';
if (/<script id="wvg-js">[\s\S]*?<\/script>/.test(h)) soft(/<script id="wvg-js">[\s\S]*?<\/script>/, STUB);

if (h === before) { console.log('remove-git-tab: already applied'); process.exit(0); }
if (NL === '\r\n') h = h.replace(/\n/g, '\r\n');
fs.writeFileSync(file, h);
console.log('remove-git-tab: applied');
