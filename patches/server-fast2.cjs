// Workov: second part of server-fast. /api/wv/projects still took 8-13 s: it asks about 14 ports (a closed port on Windows takes
// about 0.4 s to refuse) and starts one Python process per project. Port answers are now remembered for 5 s, and the board is
// served from its last result (at most 60 s old) while a fresh one is built in the background, so the page never waits for it.
// Idempotent; applied to .claude/scripts/dashboard-server.py after server-fast.
const fs = require('fs');
const f = '.claude/scripts/dashboard-server.py';
if (!fs.existsSync(f)) process.exit(0);
let s = fs.readFileSync(f, 'utf8');
const crlf = s.includes('\r\n');
s = s.replace(/\r\n/g, '\n');
if (!s.includes('def _wv_memo(ttl):')) process.exit(0);
let changed = false;
if (!s.includes('wv-fast-swr')) {
const swr = `# wv-fast-swr: answer from the last result at once (while it is younger than max_age) and rebuild it in the background
def _wv_swr(ttl, max_age):
    def deco(fn):
        lock, box, busy = _wvf_threading.Lock(), {}, set()
        def refresh(a):
            try:
                val = fn(*a)
                with lock:
                    box[a] = (time.time(), val)
            finally:
                busy.discard(a)
        def wrapper(*a):
            with lock:
                hit = box.get(a)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
            if hit and time.time() - hit[0] < max_age:
                if a not in busy:
                    busy.add(a)
                    _wvf_threading.Thread(target=refresh, args=(a,), daemon=True).start()
                return hit[1]
            busy.add(a)
            try:
                val = fn(*a)
            finally:
                busy.discard(a)
            with lock:
                box[a] = (time.time(), val)
            return val
        return wrapper
    return deco


`;
const a = 'def wv_port_open(port):';
const b = 'def wv_projects():';
if (s.split(a).length !== 2 || s.split(b).length !== 2) { console.log('server-fast2: anchors not found, skipped'); process.exit(0); }
const at = s.indexOf('def _wv_memo(ttl):');
const after = s.indexOf('\n\n\n', at) + 3; // end of _wv_memo
s = s.slice(0, after) + swr + s.slice(after);
s = s.replace(a, '@_wv_memo(5)\n' + a).replace(b, '@_wv_swr(6, 60)\n' + b);
  changed = true;
}
// the page's status request is answered from the last result (at most 30 s old) while a new one is built; the watchdog that
// decides whether to restart the router keeps calling the live function
const view = '_wv_router_status_view';
const call = 'self._send_json(200, wv_router_status())';
if (!s.includes(view) && s.split(call).length === 2 && s.split('\nclass FleetControlServer(').length === 2) {
  s = s.replace(call, 'self._send_json(200, ' + view + '())');
  s = s.replace('\nclass FleetControlServer(', '\n' + view + ' = _wv_swr(4, 30)(wv_router_status)\n\n\nclass FleetControlServer(');
  changed = true;
}
if (!changed) process.exit(0);
fs.writeFileSync(f, crlf ? s.replace(/\n/g, '\r\n') : s);
console.log('ports, the project board and the router status answered from a short memory');
