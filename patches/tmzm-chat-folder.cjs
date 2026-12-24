#!/usr/bin/env node
// tmzm-chat-folder: in the desktop app the Chat tab is a webview that stays alive, so the app never hears that the owner came back to it.
// This tells the app ("chatActive") every time the Chat tab is shown, so it puts the Chat page's own folder and conversation back after the
// Workspace moved the shared chat engine to another project. Needs the app build that has shell.chatActive. Idempotent.
// usage: node tmzm-chat-folder.cjs [hub dir]
const fs = require('fs');
const path = require('path');
const hub = path.resolve(process.argv[2] || process.cwd());
const file = path.join(hub, '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('tmzm-chat-folder: no dashboard in ' + hub); process.exit(2); }
let h = fs.readFileSync(file, 'utf8');
const crlf = h.includes('\r\n'); if (crlf) h = h.replace(/\r\n/g, '\n');
if (h.includes('shell.chatActive')) { console.log('tmzm-chat-folder: already applied'); process.exit(0); }
const a = "    onChat = tab === 'chat';\n";
if (h.split(a).length !== 2) { console.error('tmzm-chat-folder: anchor found ' + (h.split(a).length - 1) + ' times'); process.exit(1); }
h = h.replace(a, () => a + "    if (onChat && shell.chatActive) { try { shell.chatActive('chat'); } catch (e) { /* an older app: nothing to restore */ } }\n");
fs.writeFileSync(file, crlf ? h.replace(/\n/g, '\r\n') : h);
console.log('tmzm-chat-folder: dashboard updated');
