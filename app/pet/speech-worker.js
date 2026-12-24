'use strict';
// The process around speech-core.js: messages in, messages out.
const port = process.parentPort;
const send = (kind, data) => port.postMessage({ kind, data });
const core = require('./speech-core').create({ dir: process.argv[2], emit: send });
port.on('message', ({ data: { kind, data } }) => {
  if (kind === 'exit') process.exit(0);
  try { const r = core[kind](data); if (kind === 'set') send('ready', r); } catch (e) { send('error', { message: kind + ': ' + String((e && e.message) || e) }); }
});
