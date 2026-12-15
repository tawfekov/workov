// Workov: the ticket's Timeline shows the steps of a worker that runs on Gemini through Antigravity CLI (agy), as it does for Claude and OpenCode.
// agy writes its `--output-format stream-json` to job/logs/<NNN>-worker-run.log (events init / step_update / result); nothing read that format,
// so a Gemini worker's Timeline stayed empty. Each run (an `init` event) becomes a "worker" agent: text, tool calls with parameters and output or
// error, and its end. Apply after claude-worker-steps. Idempotent; a missing anchor is reported and skipped.
const fs = require('fs');
const path = require('path');
const S = '.claude/scripts/dashboard-server.py';
const MARK = 'wv-agy-worker-steps';
if (!fs.existsSync(S)) { console.log('agy-worker-steps: no server, skipped'); process.exit(0); }
const crlf = fs.readFileSync(S, 'utf8').includes('\r\n');
let s = fs.readFileSync(S, 'utf8').replace(/\r\n/g, '\n');
if (s.includes(MARK)) { console.log('agy-worker-steps: already applied'); process.exit(0); }
const hook = '        agents += wv_claude_worker_agents(ticket, base, limit)  # wv-claude-worker-steps\n';
const def = 'def wv_claude_log_agents(';
if (!s.includes(hook) || !s.includes(def)) { console.log('agy-worker-steps: anchors not found, skipped'); process.exit(0); }
const frag = fs.readFileSync(path.join(__dirname, 'agy-worker-steps.server.py.txt'), 'utf8').replace(/\r\n/g, '\n');
s = s.replace(hook, () => hook + '        agents += wv_agy_worker_agents(ticket, base, limit)  # ' + MARK + '\n');
s = s.replace(def, () => frag + def);
fs.writeFileSync(S, crlf ? s.replace(/\n/g, '\r\n') : s);
console.log('agy-worker-steps: applied');
