// Workov: the dashboard server answered slowly, and slower the longer it ran. Every status request started PowerShell
// (Get-CimInstance, about 2.5 s each on Windows) up to three times, and /api/wv/projects started one Python process per
// project on top. The window asks every 15 s and the page more often, so requests piled up behind each other.
// Now those lookups are remembered for a few seconds, and requests that arrive together share one lookup instead of each
// starting their own. Idempotent; applied to .claude/scripts/dashboard-server.py.
const fs = require('fs');
const f = '.claude/scripts/dashboard-server.py';
if (!fs.existsSync(f)) process.exit(0);
let s = fs.readFileSync(f, 'utf8');
const crlf = s.includes('\r\n');
s = s.replace(/\r\n/g, '\n');
if (s.includes('wv-fast')) process.exit(0);
const memo = `# wv-fast: remember a slow lookup for a few seconds; callers that arrive together wait for one run instead of starting their own
import threading as _wvf_threading
def _wv_memo(ttl):
    def deco(fn):
        lock, box = _wvf_threading.Lock(), {}
        def wrapper(*a):
            with lock:
                hit = box.get(a)
                if hit and time.time() - hit[0] < ttl:
                    return hit[1]
                val = fn(*a)
                box[a] = (time.time(), val)
                return val
        wrapper.__wrapped__ = fn
        return wrapper
    return deco


`;
const rules = [
  ['def wv_loop_pids():', '@_wv_memo(4)\ndef wv_loop_pids():'],
  ['def wv_router_runs():', '@_wv_memo(4)\ndef wv_router_runs():'],
  ['def wv_wanted():', '@_wv_memo(8)\ndef wv_wanted():'],
];
let done = 0;
for (const [a, b] of rules) { if (s.split(a).length === 2) { s = s.replace(a, b); done++; } }
// the per-project "does its turn come now" peek: one Python start per project per request
const peek = 'r = subprocess.run([sys.executable, "-I", str(tp), root, "--peek"], capture_output=True, text=True, timeout=8, creationflags=WV_NOWIN)\n                turn = (r.stdout or "").strip()';
if (s.split(peek).length === 2) { s = s.replace(peek, 'turn = _wv_turn_peek(str(tp), root)'); done++; }
const helper = `@_wv_memo(10)
def _wv_turn_peek(tp, root):
    r = subprocess.run([sys.executable, "-I", tp, root, "--peek"], capture_output=True, text=True, timeout=8, creationflags=WV_NOWIN)
    return (r.stdout or "").strip()


`;
const anchor = 'def wv_projects():';
if (s.split(anchor).length !== 2 || done < 3) { console.log('server-fast: anchors not found, skipped'); process.exit(0); }
const i = s.indexOf('def wv_loop_pids():'); // the memo helper must exist before the first decorated function
const j = Math.min(i, s.indexOf('def wv_router_runs():'), s.indexOf(anchor));
const k = s.lastIndexOf('\n@_wv_memo', j) >= 0 && s.lastIndexOf('\n@_wv_memo', j) > j - 20 ? s.lastIndexOf('\n@_wv_memo', j) + 1 : j;
s = s.slice(0, k) + memo + s.slice(k);
s = s.replace('\ndef wv_projects():', '\n' + helper.trimEnd() + '\n\n\ndef wv_projects():');
fs.writeFileSync(f, crlf ? s.replace(/\n/g, '\r\n') : s);
console.log('dashboard lookups cached (' + done + ' places)');
