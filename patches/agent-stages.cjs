// The agent rules of stages-v2.cjs: the only part a fresh install needs, the dashboard and scripts are shipped in hub-files/.
const fs = require('fs');
const note = [];
// ---------------------------------------------------------------- agent rules
const ROUTER_MARK = '<!-- wv-stages-v2 -->';
const ROUTER = `## Ticket stages (Workov v2): the fleet code moves tickets, you do not

Board statuses and who moves them. \`draft\`: the owner's Dispatch sends it to the planner. \`specifying\`: the planner is writing.
\`designing\`: the owner chooses Design or Skip design. \`todo\`: planned, waits for the owner's Dispatch. \`ready\`: queued, dispatch it
(Step 2, dependencies done). \`in-progress\`: a worker builds it. \`in-review\`: the Review stage, decided by the owner and fleet code.
\`delivering\`: the pull request is being opened by fleet code. \`done\`. \`blocked\`, \`failed\`, \`budget-exceeded\` are a "Needs you" flag
on the card, in the column the ticket was in.

- You never set \`in-review\`, \`delivering\` or \`done\` yourself, never spawn the \`merger\` or a reviewer for a finished worker, and never
  run \`land.cjs\`: when a worker finishes (results.json written, no live worker) the fleet moves the ticket to \`in-review\`, and review,
  delivery and the pull request follow from the dashboard. Ignore the merger flow of Step 4 and the \`in-review\` polling of Step 5 in
  this file wherever they say otherwise; keep verification (wv-gate), reconcile, retries, blocked handling and dispatch.
- You never change \`draft\`, \`specifying\`, \`designing\` or \`todo\`. A ticket sent back with an Addendum section in rd.md (a review
  fix, a re-opened Done ticket) is dispatched like any \`ready\` ticket, on its existing branch and ledger entry.`;
const PLANNER_MARK = '<!-- wv-stages-v2-planner -->';
const PLANNER = `## Stage pipeline (Workov v2)

You are started only for a ticket the owner dispatched from Draft (board status \`specifying\`). In rd.md's header, next to
\`**Status:**\`, write \`**Mockup:** required\` when the ticket changes what a user sees (a new or changed screen, flow, layout, text in
the UI) and \`**Mockup:** none\` otherwise: the fleet then sends the ticket to Design or straight to Todo. When your spec is finished,
set the board row and \`**Status:**\` to \`draft\` exactly as before: the fleet notices it and moves the ticket on. Never write
\`designing\`, \`todo\`, \`ready\` or any later status yourself.`;
function addRule(files, mark, text, label) {
  let n = 0;
  for (const f of files) {
    if (!fs.existsSync(f)) continue;
    let s = fs.readFileSync(f, 'utf8');
    const crlf = s.includes('\r\n');
    s = s.replace(/\r\n/g, '\n');
    if (s.includes(mark)) continue;
    const block = `${mark}\n${text}\n${mark.replace('<!--', '<!--/')}\n\n`;
    const m = /^---\n[\s\S]*?\n---\n/.exec(s);
    s = m ? s.slice(0, m[0].length) + '\n' + block + s.slice(m[0].length).replace(/^\n+/, '') : block + s;
    fs.writeFileSync(f, crlf ? s.replace(/\n/g, '\r\n') : s);
    n++;
  }
  if (n) note.push(label + ' added to ' + n + ' files');
}
addRule(['.claude/agents/router.md', '.opencode/agents/router.md'], ROUTER_MARK, ROUTER, 'stages-v2 router rule');
addRule(['.claude/agents/wv-planner.md', '.opencode/agents/wv-planner.md', '.opencode/agents/planner.md'], PLANNER_MARK, PLANNER, 'stages-v2 planner rule');

if (note.length) console.log(note.join('\n'));
