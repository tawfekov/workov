#!/usr/bin/env node
// tmzm-review-cwd: the Claude review of a ticket runs in the ticket's worktree (when it has one), so its session is listed under that worktree
// and not among the chats of the project folder. The worktree has no .claude/agents (git-ignored), so the wv-reviewer agent is passed inline.
// Idempotent (marker); fails loudly when the anchor is missing. usage: node tmzm-review-cwd.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'scripts', 'review.cjs');
if (!fs.existsSync(file)) { console.error('tmzm-review-cwd: no review.cjs in ' + hub); process.exit(2); }
let t = fs.readFileSync(file, 'utf8');
const crlf = t.includes('\r\n'); if (crlf) t = t.replace(/\r\n/g, '\n');
if (t.includes('wv-review-cwd')) { console.log('tmzm-review-cwd: already applied'); process.exit(0); }
const a = "const child = spawn('claude', ['-p', '--agent', 'wv-reviewer', '--model', model,";
if (t.split(a).length !== 2) { console.error('tmzm-review-cwd: anchor not found exactly once'); process.exit(1); }
const helper = `// wv-review-cwd: the reviewer agent as an inline definition (a ticket worktree has no .claude/agents)
const inlineAgent = (() => {
  try {
    const m = /^---\\n([\\s\\S]*?)\\n---\\n([\\s\\S]*)$/.exec(fs.readFileSync(path.resolve('.claude/agents/wv-reviewer.md'), 'utf8').replace(/\\r\\n/g, '\\n'));
    if (!m) return null;
    const fm = {};
    for (const l of m[1].split('\\n')) { const k = /^(\\w+):\\s*(.*)$/.exec(l); if (k) fm[k[1]] = k[2].replace(/^"|"$/g, ''); }
    return { description: fm.description || 'Final review of one ticket', prompt: m[2].trim(), tools: String(fm.tools || '').split(',').map((s) => s.trim()).filter(Boolean) };
  } catch { return null; }
})();
const reviewCwd = worktree && inlineAgent && fs.existsSync(worktree) ? worktree : undefined;
`;
const call = "const child = spawn('claude', ['-p', ...(reviewCwd ? ['--agents', JSON.stringify({ 'wv-reviewer': inlineAgent })] : []), '--agent', 'wv-reviewer', '--model', model,";
t = t.replace(a, () => call);
// the options object of that spawn: add cwd
const optsOld = "'--strict-mcp-config', prompt], { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });";
if (t.split(optsOld).length !== 2) { console.error('tmzm-review-cwd: spawn options anchor not found exactly once'); process.exit(1); }
t = t.replace(optsOld, () => "'--strict-mcp-config', prompt], { cwd: reviewCwd, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });");
// the helper goes right before the first use of `worktree` after it is computed: before the line that builds `where`
const w = "const where = worktree ?";
if (t.split(w).length !== 2) { console.error('tmzm-review-cwd: helper anchor not found exactly once'); process.exit(1); }
t = t.replace(w, () => helper + w);
fs.writeFileSync(file, crlf ? t.replace(/\n/g, '\r\n') : t);
console.log('tmzm-review-cwd: review.cjs updated');
