// Workov: a worker (or teammate) never summons an agent or subagent. On 2026-12 workers started tester agents for evaluations
// and ran expensive self-reviews (reviewer subagents, /code-review, /simplify, /security-review, nested `claude -p` runs), which
// repeats what other steps already do and costs a lot. Rule: no Agent/Task, no delegating to tester/reviewer/checker/explorer,
// no nested agent processes. The worker runs the eval.md checks itself, directly with Bash (nothing else in the pipeline runs the
// ticket's eval.md before review: the review step reads the diff only), and only a CHEAP self-review is allowed: re-read its own
// `git diff` and run the project's own fast checks. Idempotent; run with cwd = a fleet root or the hub; files that do not exist
// are skipped. Technical enforcement lives in wv-bin/wv-dispatch.py (claude --disallowedTools, opencode task deny) and in the
// agent frontmatter written here (claude `tools` without Agent + `disallowedTools`, opencode `permission.task: deny`).
const fs = require('fs');
const path = require('path');
const MARK = '<!-- wv-no-agents -->';
const END = '<!--/ wv-no-agents -->';
const BLOCK = `## Never summon an agent (binding, overrides anything below)

- You are the builder. Never start, summon or delegate to any agent or subagent: no \`Agent\` or \`Task\` tool, no tester,
  reviewer, checker, explorer, planner or any other helper, and no nested agent process (\`claude -p\`, \`opencode run\`,
  \`agy\`, \`gemini\`, \`kilo\`, \`copilot\`, a codex run) for testing, evaluation or review. Each one is expensive and repeats a step
  Workov already has. The only exception is \`delegate-task.sh\` for implementation subtasks that rd.md lists under
  \`## Delegatable subtasks\` when the owner enabled \`models.worker.delegateCli\` (never for tests or reviews).
- **Evaluation is yours, run directly.** Run the checks of \`eval.md\` yourself with Bash and the browser script, exactly as
  each check's Type says (read \`.claude/agents/tester.md\` as a how-to for the evidence and result format; do not start it).
  Save evidence under \`specs/tickets/NNN-slug/evidence/\` and write \`evidence/tester-results.json\` yourself.
- **Self-review is cheap and manual.** Re-read your own \`git diff\` against \`rd.md\` (\`Do not touch\`, missing requirements,
  out-of-scope changes) and run the project's own fast local checks (typecheck, lint, unit tests, build, the commands
  named in \`eval.md\`) through \`bash .claude/scripts/heavy-run.sh\`. Fix what you find. Never run \`/code-review\`,
  \`/simplify\`, \`/security-review\` or a multi-agent sweep: Workov runs its own review step after you finish.`;

const STEPS = `4. **Run the eval checks yourself (no agents)**: with the dev server up on \`$PORT\`, run the automated checks (\`build\`,
   \`lint\`, \`test\`, \`typecheck\`) and every \`E-1..E-N\` of \`eval.md\` directly with Bash, each exactly as its declared Type
   says (Browser: \`bash .claude/scripts/browser.sh\`; HTTP: \`curl\`; CLI and Test: the command). Read \`.claude/agents/tester.md\`
   for the evidence and result format, but never start the tester or any other agent. Save outputs and screenshots under
   \`specs/tickets/NNN-slug/evidence/\`, write \`evidence/tester-results.json\` yourself and log to \`job/logs/<ticket>-checks.log\`.
   - If a check fails, fix the root cause and re-run only that check, then the full list once at the end.
   - Name your own browser session with \`bash .claude/scripts/browser.sh --session-for worker NNN\`, pass \`--session <that name>\` on every
     \`browser.sh\` call, close it when you are done, and never run \`close --all\` or use another agent's browser session.
5. **Cheap self-check (no agents, no review skills)**: re-read your own \`git diff\` against \`rd.md\` (\`Do not touch\`, missing
   requirements, out-of-scope changes) and run the project's own fast checks directly. Fix what you find. Never spawn a
   \`reviewer\` or any agent and never run \`/code-review\`, \`/simplify\` or \`/security-review\`: review is a separate Workov step
   run by the router after you finish.
`;

function readLF(f) {
  const raw = fs.readFileSync(f, 'utf8');
  return { s: raw.replace(/\r\n/g, '\n'), crlf: raw.includes('\r\n') };
}

function fixFrontmatter(s, dir, name) {
  const m = /^---\n([\s\S]*?)\n---\n/.exec(s);
  if (!m) return s;
  let fm = m[1].split('\n');
  if (dir === '.claude/agents') {
    fm = fm.map((l) => {
      if (!/^tools:/.test(l)) return l;
      const items = l.replace(/^tools:\s*/, '').replace(/\([^)]*\)/g, (g) => g.replace(/,/g, '\u0001')).split(',').map((x) => x.trim().replace(/\u0001/g, ',')).filter(Boolean)
        .filter((x) => !/^(Agent|Task)(\(.*\))?$/.test(x));
      return 'tools: ' + items.join(', ');
    });
    if (!fm.some((l) => /^disallowedTools:/.test(l))) {
      const i = fm.findIndex((l) => /^tools:/.test(l));
      fm.splice(i >= 0 ? i + 1 : fm.length, 0, 'disallowedTools: Agent, Task');
    }
  } else if (!fm.some((l) => /^permission:/.test(l))) {
    fm.push('permission:', '  task: deny');
  }
  return '---\n' + fm.join('\n') + '\n---\n' + s.slice(m[0].length);
}

function rewriteWorkerSteps(s) {
  // steps 4 (Run Tester) and 5 (Run Reviewer / No reviewer) up to step 6 (Write Results)
  const re = /^4\. \*\*Run Tester\*\*[\s\S]*?(?=^6\. \*\*Write Results)/m;
  if (re.test(s)) s = s.replace(re, () => STEPS);
  s = s.replace(/- Before the tester's final run, apply the ticket's `## Final review`[^\n]*\n/, () =>
    '- Do not run code review, security review or simplify yourself and never spawn a reviewer or any agent: Workov runs its own review step after you finish.\n');
  s = s.replace(/- \*\*Gates unchanged\*\*: the `tester`[^\n]*\n/, () =>
    '- **Gates unchanged**: you still run every eval.md check yourself (step 4); delegation never bypasses a check.\n');
  s = s.replace(/^- \*\*Tester\*\*: save the tester subprocess output to[^\n]*\n/m, () =>
    '- **Checks**: save your check output to `job/logs/<ticket>-checks.log` (append per attempt; an attempt suffix is allowed, e.g. `job/logs/<ticket>-a2-checks.log`).\n');
  s = s.replace(/^- \*\*Reviewer\*\*: save the reviewer output to[^\n]*\n/m, '');
  s = s.replace(/"reviewer": "APPROVED\|CHANGES_REQUIRED"/, '"reviewer": "NOT_RUN"');
  s = s.replace(/`reviewer` is the final reviewer verdict, /, '`reviewer` is always `NOT_RUN` (review is a separate step), ');
  s = s.replace(/has the tester run eval\.md and the reviewer check the diff/, 'runs eval.md itself');
  s = s.replace(/has the tester run eval\.md/, 'runs eval.md itself (no agents)');
  s = s.replace(/runs eval\.md itself, fixes what they find/, 'runs eval.md itself, fixes what fails');
  s = s.replace(/When the tester or checker reports `NEEDS-USER`, or you find/, 'When a check reports `NEEDS-USER`, or you find');
  return s;
}

function rewriteTeammateSteps(s) {
  s = s.replace(/run `tester`( and `reviewer`)? against `eval\.md`/, 'run the `eval.md` checks yourself with Bash (no agents)');
  s = s.replace(/^   - Browser sessions: when you start `tester`, give it your teammate name so it names its browser session `tester NNN-<your name>`\. If you use the browser yourself, name/m,
    '   - Browser sessions: name');
  return s;
}

let n = 0;
for (const dir of ['.claude/agents', '.opencode/agents']) {
  for (const name of ['worker', 'teammate']) {
    const f = path.join(dir, name + '.md');
    if (!fs.existsSync(f)) continue;
    const { s: s0, crlf } = readLF(f);
    if (s0.includes(MARK)) continue;
    let s = fixFrontmatter(s0, dir, name);
    s = name === 'worker' ? rewriteWorkerSteps(s) : rewriteTeammateSteps(s);
    const block = `${MARK}\n${BLOCK}\n${END}\n\n`;
    const m = /^---\n[\s\S]*?\n---\n/.exec(s);
    s = m ? s.slice(0, m[0].length) + '\n' + block + s.slice(m[0].length).replace(/^\n+/, '') : block + s;
    fs.writeFileSync(f, crlf ? s.replace(/\n/g, '\r\n') : s);
    n++;
  }
}
if (n) console.log('worker-no-agents rule added to ' + n + ' agent files');
