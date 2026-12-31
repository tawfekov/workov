'use strict';
// The process around speech-core.js: messages in, messages out.
// Electron utility processes and Node fork() carry the same typed payloads.
const port = process.parentPort || {
  postMessage: (message) => { if (process.connected) process.send(message); },
  on: (event, listen) => process.on(event, (data) => listen({ data })),
};
if (!process.parentPort) process.once('disconnect', () => process.exit(0));
const send = (kind, data) => port.postMessage({ kind, data });
const core = require('./speech-core').create({ dir: process.argv[2], emit: send });
port.on('message', ({ data: { kind, data } }) => {
  if (kind === 'exit') process.exit(0);
  try { const r = core[kind](data); if (kind === 'set') send('ready', r); } catch (e) { send('error', { message: kind + ': ' + String((e && e.message) || e) }); }
});
