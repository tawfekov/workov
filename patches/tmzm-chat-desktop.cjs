#!/usr/bin/env node
// tmzm-chat-desktop: the saved-account calls of the chat page (accounts / accountSave / accountSwitch / accountRemove) work from the
// dashboard on THIS computer. The dashboard server tells the app's chat bridge whether the request is local (it decides, the browser
// cannot: a client-sent flag is overwritten); a phone, tunnel or proxied request never gets it and is refused with a clear message.
// Needs the app build that carries the owner calls in chat-bridge.js. Idempotent. usage: node tmzm-chat-desktop.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const S = path.join(hub, '.claude', 'scripts', 'dashboard-server.py');
if (!fs.existsSync(S)) { console.error('tmzm-chat-desktop: no dashboard in ' + hub); process.exit(2); }
let s = fs.readFileSync(S, 'utf8'); const crlf = s.includes('\r\n'); if (crlf) s = s.replace(/\r\n/g, '\n');
if (s.includes('req["_desktop"]')) { console.log('tmzm-chat-desktop: already applied'); process.exit(0); }
const a1 = '                        code, payload = wv_run_action(action, req, ticket_id)\n';
const a2 = '    return wv_chat_request("POST", "/call", {"call": call, "args": req.get("args")}, timeout=180)';
if (!s.includes(a1)) { console.error('tmzm-chat-desktop: ANCHOR MISSING (action dispatch)'); process.exit(1); }
if (!s.includes(a2)) { console.error('tmzm-chat-desktop: ANCHOR MISSING (wv_chat_call)'); process.exit(1); }
s = s.replace(a1, () => '                        if action == "chat_call":\n                            req = dict(req)\n                            req["_desktop"] = bool(self._is_local())  # tmzm-chat-desktop: set here, never taken from the browser\n' + a1);
s = s.replace(a2, () => '    return wv_chat_request("POST", "/call", {"call": call, "args": req.get("args"), "desktop": req.get("_desktop") is True}, timeout=180)');
fs.writeFileSync(S, crlf ? s.replace(/\n/g, '\r\n') : s);
console.log('tmzm-chat-desktop: applied');
