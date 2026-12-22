#!/usr/bin/env node
// tmzm-land-skip-push: a retried delivery used to build a NEW commit (new timestamp, same files) and push it, which origin refuses as
// non-fast-forward when an earlier attempt had already pushed the branch (and the delivery never force-pushes). Now, before pushing, it
// compares the files it would push with the branch on origin: identical files -> the push is skipped; anything else is pushed as before,
// so changes that only exist locally are still caught. The `git fetch` calls retry a few times because the git server sometimes closes an SSH connection.
// usage: node tmzm-land-skip-push.cjs <path to land.cjs> [more land.cjs paths]. Idempotent.
const fs = require('fs');
let bad = 0;
for (const file of process.argv.slice(2)) {
  if (!fs.existsSync(file)) { console.error('tmzm-land-skip-push: not found ' + file); bad = 1; continue; }
  let s = fs.readFileSync(file, 'utf8'); const crlf = s.includes('\r\n'); if (crlf) s = s.replace(/\r\n/g, '\n');
  if (s.includes('wv-skip-push')) { console.log('tmzm-land-skip-push: already applied ' + file); continue; }
  const push = "  await write(`git push origin ${branch} (${sha.slice(0, 8)}, local ticket files removed, evidence kept)`, () => sh('git', ['push', 'origin', `${sha}:refs/heads/${branch}`]));\n";
  const fetchBase = ["  sh('git', ['fetch', '-q', 'origin', baseName]);\n", "  sh('git', ['fetch', '-q', 'origin', 'main']);\n"].find((x) => s.includes(x)) || '';
  const openMr = "async function openMr(t, branch, draft) {\n";
  if (s.split(push).length !== 2 || !fetchBase || s.split(fetchBase).length !== 2 || s.split(openMr).length !== 2) { console.error('tmzm-land-skip-push: anchors not found once in ' + file); bad = 1; continue; }
  const helpers = `// wv-skip-push: the git server sometimes closes an SSH connection ("Could not read from remote repository"): a read-only call is tried again a few times.
function shRetry(cmd, args, tries = 4) {
  let err;
  for (let i = 0; i < tries; i++) {
    try { return sh(cmd, args); } catch (e) { err = e; if (i < tries - 1) Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 2000 * (i + 1)); }
  }
  throw err;
}
// A retried delivery builds a new commit (new timestamp) from the same files. When origin's branch already holds exactly these files there is
// nothing to push; if the files differ, something is not pushed yet and the push below runs as before (never a force push).
function alreadyPushed(branch, sha) {
  try {
    shRetry('git', ['fetch', '-q', 'origin', branch]);
    const remote = sh('git', ['rev-parse', 'FETCH_HEAD']);
    return sh('git', ['rev-parse', remote + '^{tree}']) === sh('git', ['rev-parse', sha + '^{tree}']);
  } catch { return false; } // no such branch on origin yet, or origin cannot be reached: the push decides
}

`;
  s = s.replace(openMr, () => helpers + openMr);
  s = s.replace(fetchBase, () => fetchBase.replace("  sh(", "  shRetry("));
  s = s.replace(push, () => "  if (alreadyPushed(branch, sha)) log('ok', `git push origin ${branch} skipped: origin already has these exact files (${sha.slice(0, 8)} not needed)`);\n  else " + push.trimStart());
  fs.writeFileSync(file, crlf ? s.replace(/\n/g, '\r\n') : s);
  console.log('tmzm-land-skip-push: updated ' + file);
}
process.exit(bad);
