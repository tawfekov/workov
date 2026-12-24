// The agent part of dashboard-insight.cjs: the only part a fresh install needs, the dashboard itself is shipped in hub-files/.
const fs = require('fs');
// the worker hands build steps to the configured default implementer when the ticket names none
for (const f of ['.claude/agents/worker.md', '.opencode/agents/worker.md']) {
  if (!fs.existsSync(f)) continue;
  let w = fs.readFileSync(f, 'utf8');
  const old = '(default: you build it yourself)';
  if (w.includes(old)) {
    w = w.replace(old, () => '(default when rd.md names none: the CLI that `models.worker.delegateCli` in `specs/worker-fleet.config.json` names, if it is `copilot`, `kilo` or `antigravity`; otherwise you build it yourself)');
    fs.writeFileSync(f, w);
    console.log(f + ': default implementer from the config');
  }
}
