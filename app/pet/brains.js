'use strict';
// Which mind the pet uses: Claude (brain.js), or OpenCode and Codex (brain-cli.js). The owner chooses it in the pet's settings; a change starts a new conversation.
function create(o) {
  const made = {}, now = () => (o.cfg().brain === 'claude' ? (made.claude ||= require('./brain').create(o)) : (made.cli ||= require('./brain-cli').create(o))), all = (f) => Object.values(made).forEach((b) => b[f]());
  return { warm() { now().warm(); }, say: (text, where) => now().say(text, where), stop() { all('stop'); }, end() { all('end'); }, forget() { all('forget'); } };
}
module.exports = { create };
