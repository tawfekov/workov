#!/usr/bin/env node
// tmzm-review-branch: review.cjs found a ticket's branch only in the router's `dispatched` list (job/router-state.json). The router forgets a ticket
// once it was blocked and retried, so a complete ticket put back in review failed with "no branch recorded for ticket NNN". The branch name follows the
// ticket folder (feat/<folder name>): when the router has no entry, that branch is used if it exists. The dashboard's own lookup gets the same fallback.
// usage: node tmzm-review-branch.cjs <project folder or hub dir> [more]. Idempotent.
const fs = require('fs');
const path = require('path');
let bad = 0;
for (const arg of process.argv.slice(2)) {
  const dir = path.resolve(arg);
  const rv = path.join(dir, '.claude', 'scripts', 'review.cjs');
  if (fs.existsSync(rv)) {
    let s = fs.readFileSync(rv, 'utf8'); const crlf = s.includes('\r\n'); if (crlf) s = s.replace(/\r\n/g, '\n');
    const a = "if (!/^[A-Za-z0-9._/-]+$/.test(branch)) { console.error(`no branch recorded for ticket ${nnn}`); process.exit(2); }\n";
    if (s.includes('wv-review-branch')) console.log('tmzm-review-branch: already applied ' + rv);
    else if (s.split(a).length !== 2) { console.error('tmzm-review-branch: anchor not found once in ' + rv); bad = 1; }
    else {
      s = s.replace(a, () => "if (!branch) { try { git('rev-parse', '--verify', '--quiet', `refs/heads/feat/${slug}`); branch = `feat/${slug}`; } catch {} } // wv-review-branch: the router forgets a retried ticket, the branch follows the folder name\n" + a);
      fs.writeFileSync(rv, crlf ? s.replace(/\n/g, '\r\n') : s); console.log('tmzm-review-branch: updated ' + rv);
    }
  } else console.log('tmzm-review-branch: no review.cjs in ' + dir);
  const sv = path.join(dir, '.claude', 'scripts', 'dashboard-server.py');
  if (fs.existsSync(sv)) {
    let p = fs.readFileSync(sv, 'utf8'); const crlf = p.includes('\r\n'); if (crlf) p = p.replace(/\r\n/g, '\n');
    const b = '                    return b if re.fullmatch(r"[A-Za-z0-9._/-]+", b) else ""\n    return ""\n';
    if (p.includes('wv-review-branch')) console.log('tmzm-review-branch: already applied ' + sv);
    else if (p.split(b).length !== 2) { console.error('tmzm-review-branch: server anchor not found once in ' + sv); bad = 1; }
    else {
      p = p.replace(b, () => b.replace('    return ""\n', '    # wv-review-branch: no router entry (a retried ticket): the branch that follows the ticket folder\n    try:\n        td = next((d for d in sorted((Path(root) / "specs" / "tickets").iterdir()) if d.is_dir() and d.name.startswith(tid + "-")), None)\n        if td and subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet", "refs/heads/feat/" + td.name], capture_output=True, creationflags=WV_NOWIN).returncode == 0:\n            return "feat/" + td.name\n    except Exception:\n        pass\n    return ""\n'));
      fs.writeFileSync(sv, crlf ? p.replace(/\n/g, '\r\n') : p); console.log('tmzm-review-branch: updated ' + sv);
    }
  }
}
process.exit(bad);
