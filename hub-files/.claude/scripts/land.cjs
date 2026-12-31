#!/usr/bin/env node
// land.cjs — token-free delivery for worker-fleet tickets at Workov (GitLab MR + Plane + Ejad HR).
//   node .claude/scripts/land.cjs land <NNN> <branch> [--dry-run]
//   node .claude/scripts/land.cjs status <branch>          -> prints opened | merged | closed | none
// Ticket folder specs/tickets/NNN-*/: rd.md may carry "**Plane:** <IDENT>-<n>" (and may carry
// "**Ejad HR task:** <uuid>"). Optional delivery pack in <ticket>/delivery/: mr-title.txt, mr.md
// (screenshots as ![caption](screens/NN-name.png)), tracker.md, screens/*.png. Without it, the title
// comes from rd.md's first heading and the body from results.md.
// Secrets come only from the environment (or Windows user env vars): PLANE_API_KEY, HR_EMAIL, HR_PASS;
// the GitLab token from `glab config get token --host <host>`. Nothing secret is printed or written.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

// Per-person settings: ~/.claude/ejadtask.json (see profile.example.json in workov).
const profileFile = process.env.EJADTASK_PROFILE || path.join(require('node:os').homedir(), '.claude', 'ejadtask.json');
const PROFILE = fs.existsSync(profileFile) ? JSON.parse(fs.readFileSync(profileFile, 'utf8')) : {};
const ME = { gitlab: PROFILE.gitlabUserId, hr: PROFILE.ejadHrEmployeeId };
const REVIEWER = () => {
  const today = new Date().toISOString().slice(0, 10);
  const r = (PROFILE.reviewers || []).find((x) => !x.until || today <= x.until);
  return r ? r.gitlabUserId : null;
};
// Never derive a tracker endpoint from ambient credentials or a missing profile.
const PLANE = { base: PROFILE.planeBaseUrl && `${PROFILE.planeBaseUrl.replace(/\/$/, '')}/api/v1`, ws: PROFILE.planeWorkspace };
const HR = PROFILE.ejadHrApi;
function requireProfile(service, fields) {
  const missing = fields.filter((key) => !PROFILE[key]);
  if (missing.length) throw new Error(`${service} requires ${missing.join(', ')} in ${profileFile}. Configure it using profile.example.json.`);
}
const [mode, a1, a2] = process.argv.slice(2);
const DRY = process.argv.includes('--dry-run');

const sh = (cmd, args) => execFileSync(cmd, args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true }).trim();
function env(name) {
  if (process.env[name]) return process.env[name];
  if (process.platform !== 'win32') return '';
  try {
    return sh('powershell', ['-NoProfile', '-Command', `[Environment]::GetEnvironmentVariable('${name}','User')`]);
  } catch {
    return '';
  }
}
function gitlab() {
  const url = sh('git', ['remote', 'get-url', 'origin']);
  const m = /^(?:git@([^:]+):|https?:\/\/(?:[^@/]+@)?([^/]+)\/)(.+?)(?:\.git)?$/.exec(url);
  if (!m) throw new Error('cannot parse origin remote');
  const host = m[1] || m[2];
  const token = sh('glab', ['config', 'get', 'token', '--host', host]);
  if (!token) throw new Error(`no glab token for ${host}`);
  return { api: `https://${host}/api/v4/projects/${encodeURIComponent(m[3])}`, token };
}
async function req(url, opts = {}) {
  const r = await fetch(url, opts);
  const text = await r.text();
  let body;
  try { body = JSON.parse(text); } catch { body = text; }
  if (!r.ok) throw new Error(`${opts.method || 'GET'} ${url.replace(/\?.*/, '')} -> ${r.status} ${JSON.stringify(body).slice(0, 200)}`);
  return body;
}
const json = (method, headers, body) => ({ method, headers: { ...headers, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const log = (...a) => console.log(...a);
const write = async (label, fn) => (DRY ? log('[dry-run]', label) : (await fn(), log('ok', label)));

// GitHub origin: the PR is made with `gh` instead of the GitLab API. Screenshots cannot be uploaded to a PR
// on GitHub, so they are pushed on their own immutable branch (wv-screens/<ticket>-<tree>) and the description points at them.
function remote() {
  const url = sh('git', ['remote', 'get-url', 'origin']);
  const m = /^(?:git@([^:]+):|https?:\/\/(?:[^@/]+@)?([^/]+)\/)(.+?)(?:\.git)?$/.exec(url);
  if (!m) throw new Error('cannot parse origin remote');
  return { host: m[1] || m[2], slug: m[3] };
}
const onGithub = () => remote().host === 'github.com';
const gh = (...args) => sh('gh', args);

// The branch the PR targets: rd.md "## Base branch" ("open the PR against `dev`"), else config baseBranch, else main.
function baseBranchOf(t) {
  const rd = readLocal(t.root, 'rd.md');
  const sec = /^## Base branch\s*\n([\s\S]*?)(?=\n## |(?![\s\S]))/m.exec(rd);
  const m = sec && /(?:PR|pull request|MR)[^`\n]*against[^`\n]*`([^`\s]+)`/i.exec(sec[1]);
  if (m) return m[1];
  try { return JSON.parse(fs.readFileSync('specs/worker-fleet.config.json', 'utf8')).baseBranch || 'main'; } catch { return 'main'; }
}

async function pushScreens(t, body) {
  const used = t.screens.filter((f) => body.includes(`screens/${f}`));
  if (!used.length) return body;
  const { slug } = remote();
  const num = path.basename(t.ticketDir || 'pack').split('-')[0];
  const NL = String.fromCharCode(10), TAB = String.fromCharCode(9);
  const idx = path.join(require('node:os').tmpdir(), `wv-land-screens-${process.pid}.idx`);
  const I = { GIT_INDEX_FILE: idx };
  try { fs.unlinkSync(idx); } catch {}
  let commit, tree;
  try {
    const info = used.map((f) => `100644 ${sh('git', ['hash-object', '-w', path.join(t.screenDir, 'screens', f)])}${TAB}${num}/${f}`);
    shEnv(I, 'git', ['update-index', '--add', '--index-info'], info.join(NL) + NL);
    tree = shEnv(I, 'git', ['write-tree']);
    const id = { GIT_AUTHOR_NAME: 'wv-fleet', GIT_AUTHOR_EMAIL: 'wv-fleet@localhost', GIT_AUTHOR_DATE: '2000-01-01T00:00:00Z', GIT_COMMITTER_NAME: 'wv-fleet', GIT_COMMITTER_EMAIL: 'wv-fleet@localhost', GIT_COMMITTER_DATE: '2000-01-01T00:00:00Z' };
    commit = shEnv(id, 'git', ['commit-tree', tree, '-F', '-'], `screenshots of ticket ${num}${NL}`); // same files, same commit: a re-run pushes nothing new
  } finally {
    try { fs.unlinkSync(idx); } catch {}
  }
  const ref = `wv-screens/${num}-${tree.slice(0, 8)}`;
  await write(`git push origin ${commit.slice(0, 8)}:refs/heads/${ref} (${used.length} screenshots)`, () => sh('git', ['push', 'origin', `${commit}:refs/heads/${ref}`]));
  for (const f of used) body = body.split(`screens/${f}`).join(`https://github.com/${slug}/blob/${commit}/${num}/${f}?raw=true`);
  return body;
}

// Push the branch and open (or update) the PR. draft=true: the fleet's merger; deliver (draft=false) marks it ready.
async function openPr(t, branch, draft) {
  const base = baseBranchOf(t);
  await publishBranch(t, branch, `origin/${base}`);
  const body = await pushScreens(t, t.body);
  const title = t.title.replace(/^(draft:\s*)+/i, '');
  const file = path.join(require('node:os').tmpdir(), `wv-pr-body-${process.pid}.md`);
  fs.writeFileSync(file, body, 'utf8');
  try {
    const open = JSON.parse(gh('pr', 'list', '--head', branch, '--state', 'open', '--json', 'number,url,isDraft') || '[]')[0];
    if (open) {
      await write(`update PR #${open.number}${draft ? ' (draft)' : ' (ready)'}`, () => {
        gh('pr', 'edit', String(open.number), '--title', title, '--body-file', file);
        if (!draft && open.isDraft) gh('pr', 'ready', String(open.number));
      });
      return open.url;
    }
    const merged = JSON.parse(gh('pr', 'list', '--head', branch, '--state', 'merged', '--json', 'number,url') || '[]')[0];
    if (merged) { log(`PR #${merged.number} is already merged: no new PR opened`); return merged.url; }
    let url = '(dry-run PR url)';
    await write(`create PR${draft ? ' (draft)' : ''} against ${base}`, () => {
      url = gh('pr', 'create', '--base', base, '--head', branch, '--title', title, '--body-file', file, '--assignee', '@me', ...(draft ? ['--draft'] : [])).split('\n').pop().trim();
    });
    return url;
  } finally {
    try { fs.unlinkSync(file); } catch {}
  }
}

async function mrFor(gl, branch) {
  const list = await req(`${gl.api}/merge_requests?source_branch=${encodeURIComponent(branch)}&order_by=updated_at`, { headers: { 'PRIVATE-TOKEN': gl.token } });
  return list.find((m) => m.state === 'opened') || list[0] || null;
}

// No delivery/mr.md: build a description that passes mrBodyProblems from rd.md's Summary and results.md's Summary,
// with every delivery screenshot, instead of pasting results.md (its tables and extra sections always fail the check).
function autoBody(rd, results, screens) {
  const section = (text, name) => (new RegExp(String.raw`^## ${name}\s*\n([\s\S]*?)(?=\n## |(?![\s\S]))`, 'm').exec(text) || [])[1] || '';
  const clean = (x) => x.replace(/\*\*|`|\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\s+/g, ' ').trim();
  const cut = (x, n = 150) => (x.length > n ? `${x.slice(0, n - 1).replace(/\s+\S*$/, '')}...` : x);
  const sentences = clean(section(rd, 'Summary')).split(/(?<=[.!?])\s+/).filter(Boolean).slice(0, 3);
  const impl = section(results, 'Summary').split('\n').filter((l) => /^\s*[-*] /.test(l)).map((l) => clean(l.replace(/^\s*[-*] /, ''))).filter(Boolean).slice(0, 5);
  const bullets = (a) => a.map((x) => `- ${cut(x)}`).join('\n');
  const shots = screens.length ? `\n\n## Screenshots\n${screens.map((f) => `![${f.replace(/\.\w+$/, '').replace(/^\d+-/, '').replace(/-/g, ' ')}](screens/${f})`).join('\n')}` : '';
  return `## Summary\n${bullets(sentences.length ? sentences : ['See the ticket spec.'])}\n\n## Implementation\n${bullets(impl.length ? impl : ['See the ticket results and evidence.'])}${shots}\n`;
}

// Text in the delivery pack is published as the PR title/body or tracker comment.
// Check every component, including the pack itself, before reading through it.
function checkPath(file) {
  for (let p = path.resolve(file); p !== process.cwd() && p !== path.dirname(p); p = path.dirname(p)) {
    if (fs.lstatSync(p, { throwIfNoEntry: false })?.isSymbolicLink()) throw new Error(`refusing symbolic link in delivery path: ${p}`);
  }
}
function readLocal(dir, name) {
  const file = path.join(dir, name);
  checkPath(file);
  return fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '';
}

// Screenshots are published separately. A link disguised as an image must never
// cause the uploader to read a private answer from elsewhere on disk.
function screenshots(pack) {
  const dir = path.join(pack, 'screens');
  checkPath(dir);
  if (!fs.existsSync(dir)) return [];
  if (!fs.lstatSync(pack).isDirectory() || !fs.lstatSync(dir).isDirectory()) throw new Error('invalid screenshot directory');
  return fs.readdirSync(dir, { withFileTypes: true })
    .filter((e) => e.isFile() && /\.(png|jpe?g)$/i.test(e.name) && !/[\\\r\n\t]/.test(e.name))
    .map((e) => e.name).sort();
}

function ticket(nnn) {
  const dir = fs.readdirSync('specs/tickets').find((d) => d.startsWith(`${nnn}-`));
  if (!dir) throw new Error(`ticket ${nnn} not found in specs/tickets`);
  if (/[\\\r\n\t]/.test(dir)) throw new Error('invalid ticket directory name');
  const root = path.join('specs/tickets', dir);
  // The delivery pack is not committed: look in the main checkout, then in the worker worktrees.
  const packs = [root, ...(fs.existsSync('.claude/worktrees') ? fs.readdirSync('.claude/worktrees').map((w) => path.join('.claude/worktrees', w, root)) : [])];
  const packRoot = packs.find((r) => fs.existsSync(path.join(r, 'delivery'))) || root;
  const screens = screenshots(path.join(packRoot, 'delivery'));
  const read = (f) => {
    const base = f.startsWith('delivery/') ? packRoot : root;
    return readLocal(base, f);
  };
  const rd = read('rd.md');
  const plane = (/\*\*Plane:\*\*\s*([A-Z][A-Z0-9]*-\d+)/.exec(rd) || [])[1];
  // Plain GitHub tickets need no tracker header. Reject a malformed explicit identifier.
  if (!plane && /\*\*Plane:\*\*/i.test(rd) && !/\*\*Plane:\*\*\s*none\b/i.test(rd)) throw new Error(`invalid Plane item in rd.md of ${dir}`);
  return {
    root, packRoot, screenDir: path.join(packRoot, 'delivery'), plane, ticketDir: `${TICKETS}/${dir}`,
    hrTask: (/\*\*Ejad HR task:\*\*\s*([0-9a-f-]{36})/.exec(rd) || [])[1] || null,
    title: read('delivery/mr-title.txt').trim() || `feat: ${((/^#\s+(.+)$/m.exec(rd) || [])[1] || dir).trim()}`,
    body: read('delivery/mr.md') || autoBody(rd, read('results.md'), screens),
    tracker: read('delivery/tracker.md').trim() || `Delivered ticket ${dir}.`,
    screens,
  };
}

async function uploadScreens(gl, t, body) {
  for (const f of t.screens) {
    const ref = `screens/${f}`;
    if (!body.includes(ref)) continue;
    if (DRY) { log('[dry-run] upload', ref); continue; }
    const form = new FormData();
    form.append('file', new Blob([fs.readFileSync(path.join(t.screenDir, ref))]), f);
    const up = await req(`${gl.api}/uploads`, { method: 'POST', headers: { 'PRIVATE-TOKEN': gl.token }, body: form });
    body = body.split(ref).join(up.url);
    log('ok upload', f);
  }
  return body;
}

async function plane(t, mrUrl) {
  if (!t.plane) return log('skip Plane: the ticket has no Plane item');
  const key = env('PLANE_API_KEY');
  if (!key) return log('skip Plane: PLANE_API_KEY not set');
  const H = { 'X-API-Key': key };
  const [ident, seq] = t.plane.split('-');
  const projects = await req(`${PLANE.base}/workspaces/${PLANE.ws}/projects/`, { headers: H });
  const project = (projects.results || projects).find((p) => p.identifier === ident);
  if (!project) throw new Error(`Plane project ${ident} not found`);
  const P = `${PLANE.base}/workspaces/${PLANE.ws}/projects/${project.id}`;
  let item = null;
  for (let cursor = ''; !item; ) {
    const page = await req(`${P}/issues/?per_page=100${cursor ? `&cursor=${cursor}` : ''}`, { headers: H });
    item = (page.results || []).find((i) => String(i.sequence_id) === seq) || null;
    if (item || !page.next_page_results) break;
    cursor = page.next_cursor;
  }
  if (!item) throw new Error(`Plane item ${t.plane} not found`);
  const states = await req(`${P}/states/`, { headers: H });
  const review = (states.results || states).find((s) => /review/i.test(s.name));
  const html = `<p>${t.tracker.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/\n+/g, '<br>')}</p><p>MR: <a href="${mrUrl}">${mrUrl}</a></p>`;
  await write(`Plane ${t.plane} comment`, () => req(`${P}/issues/${item.id}/comments/`, json('POST', H, { comment_html: html })));
  if (review && item.state !== review.id) await write(`Plane ${t.plane} -> ${review.name}`, () => req(`${P}/issues/${item.id}/`, json('PATCH', H, { state: review.id })));
}

async function ejadHr(t, mrUrl, title) {
  if (!t.plane && !t.hrTask) return log('skip Ejad HR: the ticket has no Plane item or Ejad HR task');
  if (!HR) return log('skip Ejad HR: ejadHrApi not configured');
  const email = env('HR_EMAIL');
  const pass = env('HR_PASS');
  if (!email || !pass) return log('skip Ejad HR: HR_EMAIL/HR_PASS not set');
  const login = await req(`${HR}/auth/login`, json('POST', {}, { email, password: pass }));
  const H = { Authorization: `Bearer ${login.accessToken || login.token}` };
  let id = t.hrTask;
  if (!id) {
    const line = `Imported from Plane ${t.plane}`;
    for (let p = 1, projects; !id; p++) {
      projects = await req(`${HR}/projects?limit=100&page=${p}`, { headers: H });
      for (const pr of projects.items || []) {
        for (let q = 1; !id; q++) {
          const tasks = await req(`${HR}/projects/${pr.id}/tasks?limit=100&page=${q}`, { headers: H });
          id = ((tasks.items || []).find((x) => (x.description || '').includes(line)) || {}).id || null;
          if (q >= (tasks.meta?.pages ?? 1)) break;
        }
        if (id) break;
      }
      if (p >= (projects.meta?.pages ?? 1)) break;
    }
  }
  if (!id) return log(`skip Ejad HR: no task mirrors ${t.plane}`);
  await write('Ejad HR -> REVIEW', () => req(`${HR}/tasks/${id}`, json('PATCH', H, { status: 'REVIEW', assigneeId: ME.hr })));
  await write('Ejad HR MR link', () => req(`${HR}/tasks/${id}/links`, json('POST', H, { url: mrUrl, label: title.slice(0, 80) })));
  await write('Ejad HR comment', () => req(`${HR}/tasks/${id}/comments`, json('POST', H, { body: `${t.tracker}\nMR: ${mrUrl}`.slice(0, 4000) })));
}

// A headless delivery pack (.delivery/<task>/, from /task ejad): same shape as a ticket's delivery folder.
function pack(dir, planeId) {
  const read = (f) => readLocal(dir, f);
  return {
    root: dir, screenDir: dir, plane: planeId, hrTask: null,
    title: read('mr-title.txt').trim(), body: read('mr.md'), tracker: read('tracker.md').trim(),
    screens: screenshots(dir),
  };
}

// Restore the base ticket tree in EVERY outgoing commit, including commits which
// later deleted private files. Only add the approved public files after replay.
const TICKETS = 'specs/tickets';
function shEnv(env, cmd, args, input) {
  return execFileSync(cmd, args, { encoding: 'utf8', input, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true, env: { ...process.env, ...env } }).trim();
}
function withoutTickets(branch, baseRef) {
  const baseName = (baseRef || 'origin/main').replace(/^origin\//, '');
  shRetry('git', ['fetch', '-q', 'origin', baseName]);
  const base = sh('git', ['merge-base', branch, baseRef || 'origin/main']);
  let baseTickets = true;
  try { sh('git', ['cat-file', '-e', `${base}:${TICKETS}`]); } catch { baseTickets = false; }
  const commits = sh('git', ['rev-list', '--reverse', '--parents', `${base}..${branch}`]).split(String.fromCharCode(10)).filter(Boolean);
  const idx = path.join(require('node:os').tmpdir(), `wv-land-${process.pid}.idx`);
  const I = { GIT_INDEX_FILE: idx };
  let parent = base;
  let parentTree = sh('git', ['rev-parse', `${base}^{tree}`]);
  let changed = false; // a branch with nothing to strip is pushed as it is: replayed commits would get new hashes
  try {
    for (const line of commits) {
      const [c, ...ps] = line.split(' ');
      if (ps.length > 1) throw new Error(`merge commit ${c} on ${branch}: rebase the branch first`);
      shEnv(I, 'git', ['read-tree', c]);
      if (baseTickets || shEnv(I, 'git', ['ls-files', '--', TICKETS])) {
        shEnv(I, 'git', ['restore', '--source', base, '--staged', '--', TICKETS]);
      }
      const tree = shEnv(I, 'git', ['write-tree']);
      if (tree !== sh('git', ['rev-parse', `${c}^{tree}`])) changed = true;
      if (tree === parentTree) { changed = true; continue; }
      const [an, ae, ad, cn, ce, cd] = sh('git', ['log', '-1', '--format=%an%x00%ae%x00%aI%x00%cn%x00%ce%x00%cI', c]).split(String.fromCharCode(0));
      const id = { GIT_AUTHOR_NAME: an, GIT_AUTHOR_EMAIL: ae, GIT_AUTHOR_DATE: ad, GIT_COMMITTER_NAME: cn, GIT_COMMITTER_EMAIL: ce, GIT_COMMITTER_DATE: cd };
      parent = shEnv(id, 'git', ['commit-tree', tree, '-p', parent, '-F', '-'], sh('git', ['log', '-1', '--format=%B', c]) + String.fromCharCode(10));
      parentTree = tree;
    }
  } finally {
    try { fs.unlinkSync(idx); } catch {}
  }
  if (!changed) return sh('git', ['rev-parse', branch]);
  if (parent === base) throw new Error(`${branch} has no changes besides local ticket files`);
  return parent;
}

// The ticket's spec and evidence travel with its MR: rd.md, eval.md, results, mockup notes, harness and evidence/ are added as one commit on top of
// the (stripped) branch, so the reviewer finds what was asked, what was checked and the proof next to the code. Not pushed: delivery/ (the MR pack: its
// screenshots go into the description), user-decision.md (the owner's private answers), anything that looks like credentials, and files over 2 MB.
// One evidence file per check: E-5-about.png, E-5-390.png... become E-5.png. Best effort: a delivery never fails because of it.
function mergeEvidence(dir) {
  const tool = path.join(require('node:os').homedir(), '.wv-bin', 'wv-evidence.py');
  if (!fs.existsSync(tool)) return;
  try { const out = sh(process.platform === 'win32' ? 'python' : 'python3', [tool, dir]); if (out) log('ok', out); } catch (e) { log('note', 'evidence not merged: ' + String((e && e.stderr) || e).trim().slice(0, 300)); }
}
// E-5-about.png is gone from the ticket folder and E-5.png (or E-5.log) is there instead
function mergedAway(file) {
  const m = /^(E-\d+)-.+\.(png|jpe?g|webp|log|txt)$/i.exec(path.basename(file));
  return !!m && !fs.existsSync(file) && fs.existsSync(path.join(path.dirname(file), m[1] + (/log|txt/i.test(m[2]) ? '.log' : '.png')));
}
function addTicketFiles(sha, t) {
  if (!t || !t.ticketDir) return sha;
  const dir = t.resultsRoot || t.root;
  if (!fs.lstatSync(dir).isDirectory()) throw new Error('invalid ticket directory');
  const NL = String.fromCharCode(10), TAB = String.fromCharCode(9);
  const publicDocs = new Set(['rd.md', 'eval.md', 'contract.md', 'results.md', 'results.json', 'mockup-notes.md']);
  const publicDirs = new Set(['harness', 'evidence']);
  const skipDir = new Set(['delivery', 'node_modules', '__pycache__', '.git']);
  const skipFile = /^user-decision\.md$|credential|secret|token|password|\.env/i;
  // The optional merger reads log parts before the file walk. Never feed it
  // symlinks or filtered files that could be copied into an allowed log.
  const ev = path.join(dir, 'evidence');
  if (fs.existsSync(ev) && fs.lstatSync(ev).isDirectory() &&
      !fs.readdirSync(ev, { withFileTypes: true }).some((e) => e.isSymbolicLink() || skipFile.test(e.name))) {
    mergeEvidence(dir);
  }
  // The merger can replace several parts with a single file and rewrite results.json.
  const results = t.resultsRoot && JSON.parse(fs.readFileSync(path.join(dir, 'results.json'), 'utf8'));
  const proof = results && new Set(results.checks.map((c) => `${t.ticketDir}/${c.evidence}`));
  const files = [];
  const walk = (d, rel) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      if (e.name.startsWith('.') || /[\\\r\n\t]/.test(e.name) || skipFile.test(e.name)) continue;
      if (d === dir && !(e.isDirectory() ? publicDirs : publicDocs).has(e.name)) continue;
      if (e.isDirectory()) { if (!skipDir.has(e.name)) walk(path.join(d, e.name), `${rel}/${e.name}`); continue; }
      if (!e.isFile()) continue;
      const target = `${rel}/${e.name}`;
      if (proof && target.startsWith(`${t.ticketDir}/evidence/`) && !proof.has(target)) continue;
      const full = path.join(d, e.name);
      if (fs.statSync(full).size > 2 * 1024 * 1024) continue;
      files.push([full, target]);
    }
  };
  walk(dir, t.ticketDir);
  if (proof) {
    const included = new Set(files.map(([, rel]) => rel));
    for (const file of [`${t.ticketDir}/eval.md`, `${t.ticketDir}/results.json`, ...proof]) {
      if (!included.has(file)) throw new Error(`required file excluded by delivery filters or 2 MB limit: ${file}`);
    }
  }
  if (!files.length) return sha;
  const idx = path.join(require('node:os').tmpdir(), `wv-land-files-${process.pid}.idx`);
  const I = { GIT_INDEX_FILE: idx };
  try {
    shEnv(I, 'git', ['read-tree', sha]);
    const info = files.map(([full, rel]) => `100644 ${sh('git', ['hash-object', '-w', full])}${TAB}${rel}`);
    // parts that were merged into one file leave the branch too
    const merged = fs.existsSync(path.join(dir, 'evidence')) && shEnv(I, 'git', ['ls-files', '--', `${t.ticketDir}/evidence`]).split(NL).filter((p) => p && mergedAway(path.join(dir, p.slice(t.ticketDir.length + 1))));
    for (const p of merged || []) info.push(`0 ${'0'.repeat(40)}${TAB}${p}`);
    shEnv(I, 'git', ['update-index', '--index-info'], info.join(NL) + NL);
    const tree = shEnv(I, 'git', ['write-tree']);
    if (tree === sh('git', ['rev-parse', `${sha}^{tree}`])) return sha; // already in the branch: nothing to add
    return shEnv({}, 'git', ['commit-tree', tree, '-p', sha, '-F', '-'], `docs(${path.basename(t.ticketDir).split('-')[0]}): add the ticket spec and evidence${NL}`);
  } finally {
    try { fs.unlinkSync(idx); } catch {}
  }
}

// The MR description is for the reviewer: only what they need, short and clear. Caps: Summary 3 bullets, Implementation 5,
// Notes 4 (only important notes), each bullet one line (160 characters), the whole text 30 lines without Screenshots, and
// no sections other than Summary / Implementation / Screenshots / Notes.
function mrBodyProblems(body) {
  const problems = [];
  const caps = { Summary: 3, Implementation: 5, Notes: 4 };
  const parts = String(body || '').replace(/\r\n/g, '\n').split(/^## /m).slice(1);
  let lines = 0;
  for (const part of parts) {
    const name = part.split('\n')[0].trim();
    const rest = part.split('\n').slice(1).filter((l) => l.trim());
    if (!['Summary', 'Implementation', 'Screenshots', 'Notes'].includes(name)) problems.push(`section "${name}" is not allowed`);
    if (name === 'Screenshots') continue;
    lines += rest.length + 1;
    const bullets = rest.filter((l) => /^\s*[-*] /.test(l));
    if (caps[name] && bullets.length > caps[name]) problems.push(`${name} has ${bullets.length} bullets (max ${caps[name]})`);
    for (const l of rest) if (l.length > 160) { problems.push(`a line in ${name} is ${l.length} characters (max 160)`); break; }
  }
  if (lines > 30) problems.push(`the description is ${lines} lines without screenshots (max 30)`);
  for (const need of ['Summary', 'Implementation']) if (!parts.some((x) => x.startsWith(need))) problems.push(`the ${need} section is missing`);
  return problems;
}

// Push and open or update the MR. draft=true (the fleet's merger): nothing is marked delivered yet;
// Claude's review then runs `deliver`, which marks it ready and moves Plane and Ejad HR.
// 100% rule: never open or deliver an MR for a ticket whose results.json is below 100%.
function assertComplete(t) {
  if (!t.ticketDir) return;
  const { check } = require('./completion-check.cjs');
  const dir = [t.packRoot, t.root].find((d) => d && fs.existsSync(path.join(d, 'results.json'))) || t.root;
  for (const name of ['eval.md', 'results.json']) checkPath(path.join(dir, name));
  t.resultsRoot = dir;
  const r = check(dir);
  if (!r.ok) throw new Error(`ticket ${path.basename(t.ticketDir)} is ${r.pct}% complete, not 100%: ${r.bad.slice(0, 6).join('; ')}. Send it back to the builder.`);
}

async function openMr(t, branch, draft) {
  assertComplete(t);
  if (!t.title || !t.body) throw new Error('the delivery pack has no mr-title.txt or mr.md');
  const mrProblems = mrBodyProblems(t.body);
    if (mrProblems.length) {
      const msg = 'the MR description is too long or off-format: ' + mrProblems.join('; ');
      if (!draft) throw new Error(msg + '. Shorten delivery/mr.md and deliver again.');
      log('WARN ' + msg);
    }
  if (t.plane) requireProfile('Plane', ['planeBaseUrl', 'planeWorkspace']);
  if (t.hrTask) requireProfile('Ejad HR', ['ejadHrApi', 'ejadHrEmployeeId']);
  if (onGithub()) return openPr(t, branch, draft);
  requireProfile('GitLab assignment', ['gitlabUserId']);
  const gl = gitlab();
  await publishBranch(t, branch);
  const body = await uploadScreens(gl, t, t.body);
  const reviewer = REVIEWER();
  // This GitLab ignores the API's `draft` field: the "Draft: " title prefix is what makes an MR a draft.
  const title = `${draft ? 'Draft: ' : ''}${t.title.replace(/^(draft:\s*)+/i, '')}`;
  const fields = { title, description: body, assignee_ids: [ME.gitlab], reviewer_ids: reviewer ? [reviewer] : [], remove_source_branch: false };
  let mr = await mrFor(gl, branch);
  if (mr && mr.state === 'opened') {
    await write(`update MR !${mr.iid}${draft ? ' (draft)' : ' (ready)'}`, async () => (mr = await req(`${gl.api}/merge_requests/${mr.iid}`, json('PUT', { 'PRIVATE-TOKEN': gl.token }, { ...fields, draft }))));
  } else if (mr && mr.state === 'merged' && mr.merged_at && (() => { try { return new Date(sh('git', ['log', '-1', '--format=%cI', branch])) <= new Date(mr.merged_at); } catch { return false; } })()) {
    // the branch has nothing newer than its merged MR: opening another MR here made a duplicate draft (009 got !68 after !65 merged)
    log(`MR !${mr.iid} is already merged and the branch has no newer commit: no new MR opened`);
  } else {
    await write(`create MR${draft ? ' (draft)' : ''}`, async () => (mr = await req(`${gl.api}/merge_requests`, json('POST', { 'PRIVATE-TOKEN': gl.token }, { ...fields, draft, source_branch: branch, target_branch: 'main' }))));
  }
  return mr?.web_url || '(dry-run MR url)';
}

// Push and open or update the MR. draft=true (the fleet's merger): nothing is marked delivered yet;
// Claude's review then runs `deliver`, which marks it ready and moves Plane and Ejad HR.
// wv-skip-push: the git server sometimes closes an SSH connection ("Could not read from remote repository"): a read-only call is tried again a few times.
function shRetry(cmd, args, tries = 4) {
  let err;
  for (let i = 0; i < tries; i++) {
    try { return sh(cmd, args); } catch (e) { err = e; if (i < tries - 1) Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 2000 * (i + 1)); }
  }
  throw err;
}
function workerTip(branch) {
  const sha = sh('git', ['show-ref', '--verify', '--hash', `refs/heads/${branch}`]);
  const i = process.argv.indexOf('--approved-commit');
  if (i >= 0 && process.argv[i + 1] !== sha) throw new Error(`${branch} changed since approval. Review the new commit first.`);
  return sha;
}

// Track only tips we successfully pushed for this clean code revision. A proof
// update may extend that tip, never an arbitrary commit fetched from origin.
// A normal Git push rejects concurrent or unrelated changes on the remote.
async function publishBranch(t, branch, baseRef) {
  const source = workerTip(branch);
  const code = withoutTickets(source, baseRef);
  let sha = addTicketFiles(code, t);
  const ref = `refs/workov/deliveries/${code}/${branch}`;
  let previous;
  try { previous = sh('git', ['show-ref', '--verify', '--hash', ref]); } catch { /* first publication */ }
  if (previous) {
    const tree = sh('git', ['rev-parse', `${sha}^{tree}`]);
    sha = tree === sh('git', ['rev-parse', `${previous}^{tree}`])
      ? previous
      : sh('git', ['commit-tree', tree, '-p', previous, '-m', 'docs: update the ticket spec and evidence']);
  }
  if (workerTip(branch) !== source) throw new Error(`${branch} changed during delivery`);
  await write(`git push origin ${branch} (${sha.slice(0, 8)}, local ticket files removed, evidence kept)`, () => {
    sh('git', ['push', 'origin', `${sha}:refs/heads/${branch}`]);
    sh('git', ['update-ref', ref, sha]);
  });
}

async function land(nnn, branch) {
  const landing = branchLanding(nnn);
  if (landing) return landOnBranch(nnn, branch, landing);
  const url = await openMr(ticket(nnn), branch, true);
  log(`MR_URL ${url}`);
}

// rd.md "## Landing" with "- Mode: branch": push onto an existing branch instead of opening an MR.
function branchLanding(nnn) {
  const dir = fs.readdirSync('specs/tickets').find((d) => d.startsWith(`${nnn}-`));
  if (!dir) return null;
  const rd = readLocal(path.join('specs/tickets', dir), 'rd.md').replace(/\r\n/g, '\n');
  const sec = /^## Landing\n([\s\S]*?)(?=\n## |$)/m.exec(rd);
  if (!sec || !/^- Mode:\s*branch\s*$/im.test(sec[1])) return null;
  const t = /^- Target branch:\s*(\S+)\s*$/im.exec(sec[1]);
  if (!t) throw new Error('Landing mode "branch" needs "- Target branch: <name>"');
  const mr = /^- MR:\s*(\S+)\s*$/im.exec(sec[1]);
  return { target: t[1], mr: mr ? mr[1] : '' };
}

async function landOnBranch(nnn, branch, { target, mr }) {
  const NL = String.fromCharCode(10);
  shRetry('git', ['fetch', '-q', 'origin', target]);
  const ref = `origin/${target}`;
  assertComplete(ticket(nnn));
  const source = workerTip(branch);
  const sha = withoutTickets(source, ref);
  const leaked = sh('git', ['diff', '--name-only', ref, sha, '--', TICKETS]);
  if (leaked) throw new Error(`ticket files would be pushed, nothing was pushed: ${leaked.split(NL).join(', ')}`);
  try {
    sh('git', ['merge-base', '--is-ancestor', ref, sha]);
  } catch {
    throw new Error(`${target} has moved on: rebase ${branch} onto ${ref} first (this never force-pushes)`);
  }
  const files = sh('git', ['diff', '--name-only', ref, sha]);
  if (!files) throw new Error(`${branch} has no changes on top of ${ref}`);
  if (workerTip(branch) !== source) throw new Error(`${branch} changed during delivery`);
  await write(`git push origin ${sha.slice(0, 8)}:refs/heads/${target} (no ticket files, no MR opened or changed)`, () =>
    sh('git', ['push', 'origin', `${sha}:refs/heads/${target}`]),
  );
  log(`LANDED_ON ${target} ${sha}`);
  log(`FILES ${files.split(NL).join(', ')}`);
  if (mr) log(`MR_URL ${mr}`);
}

// A delivered ticket is handed over (MR ready, Plane and Ejad HR in Review): the fleet has nothing left to track, so
// its board row becomes done instead of staying in-progress or in-review until someone merges.
function markDone(nnn) {
  const file = 'specs/tickets/BOARD.md';
  if (!nnn || !fs.existsSync(file)) return;
  const text = fs.readFileSync(file, 'utf8');
  const row = /^(\|\s*)(\d{3,})(\s*\|[^|]*\|\s*)(in-progress|in-review|delivering|blocked|ready|draft)(\s*\|)/gmi;
  const next = text.replace(row, (m, a, n, b, status, c) => (n === nnn ? `${a}${n}${b}done${' '.repeat(Math.max(0, status.length - 4))}${c}` : m));
  if (next !== text) write(`board ${nnn} -> done`, async () => fs.writeFileSync(file, next));
}

async function deliver(t, branch) {
  const url = await openMr(t, branch, false);
  await plane(t, url);
  await ejadHr(t, url, t.title);
  if (t.ticketDir) markDone(path.basename(t.ticketDir).split('-')[0]);
  log(`MR_URL ${url}`);
}

(async () => {
  const opt = (name) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : null; };
  if (mode === 'land' && a1 && a2) return land(a1, a2);
  if (mode === 'deliver' && a1 && /^\d+$/.test(a1) && a2) return deliver(ticket(a1), a2);
  if (mode === 'deliver' && a1 && opt('--pack') && opt('--plane')) return deliver(pack(opt('--pack'), opt('--plane')), a1);
  if (mode === 'status' && a1) {
    if (onGithub()) {
      const prs = JSON.parse(gh('pr', 'list', '--head', a1, '--state', 'all', '--json', 'state') || '[]');
      const st = (prs.find((x) => x.state === 'OPEN') || prs[0] || {}).state;
      return log(st ? { OPEN: 'opened', MERGED: 'merged', CLOSED: 'closed' }[st] : 'none');
    }
    const mr = await mrFor(gitlab(), a1);
    return log(mr ? mr.state : 'none');
  }
  console.error([
    'usage: land.cjs land <NNN> <branch>                         (fleet merger: push + draft MR)',
    '       land.cjs deliver <NNN> <branch>                      (after review: MR ready, Plane, Ejad HR)',
    '       land.cjs deliver <branch> --pack <dir> --plane <ID>  (headless delivery pack)',
    '       land.cjs status <branch>',
    '       add --dry-run to print the writes without doing them',
  ].join('\n'));
  process.exit(2);
})().catch((e) => {
  console.error(`wv-land: ${e.message}`);
  process.exit(1);
});
