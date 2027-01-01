// The chat page draws every streamed message once. Runs the page's own streaming code with a small stand-in for the page.
// Run: node tests/test_chat_stream.cjs
const assert = require('node:assert'), fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '..', 'app', 'chat.js'), 'utf8').replace(/\r\n/g, '\n');
const code = src.slice(src.indexOf('let streaming = false;'), src.indexOf('async function rewind('));
assert.ok(code.includes('function onStream('), 'the streaming code was found');

function page() {
  const el = () => ({ kids: [], style: {}, text: '' }), body = el(), frames = new Map(); let id = 0;
  const all = (e) => e.text + e.kids.map(all).join('');
  const c = {
    live: {}, streamed: new Set(), tools: {}, Date, Math, JSON, Set,
    window: { renderMarkdown(t, into) { into.kids = []; into.text = t; } },
    h: (tag, cls, text, parent) => { const e = el(); if (text) e.text = text; if (parent) parent.kids.push(e); return e; },
    turnBody: () => body, bottom() {}, working() {}, copyable() {}, thinkBlock() {}, toolRow() {}, toolInput() {}, todoUpdate() {},
    requestAnimationFrame: (f) => { frames.set(++id, f); return id; }, cancelAnimationFrame: (n) => frames.delete(n),
  };
  vm.createContext(c); vm.runInContext(code, c);
  return { on: (e) => c.onStream(e), frame() { const l = [...frames.values()]; frames.clear(); l.forEach((f) => f()); }, shown: () => all(body) };
}
const start = { type: 'message_start', message: { id: 'm1' } }, stop = { type: 'content_block_stop', index: 0 };
const open = { type: 'content_block_start', index: 0, content_block: { type: 'text', text: '' } }, text = (t) => ({ type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: t } });

{ const p = page(); [start, open, text('Hello')].forEach(p.on); p.frame(); assert.strictEqual(p.shown(), 'Hello', 'it is shown while it is written'); p.on(text(' there')); p.on(stop); p.frame(); assert.strictEqual(p.shown(), 'Hello there'); }
{ const p = page(); [start, open, text('Short'), stop].forEach(p.on); p.frame(); assert.strictEqual(p.shown(), 'Short', 'a reply that ends within one frame'); }
{ const p = page(); [open, text('Second part'), stop].forEach(p.on); p.frame(); assert.strictEqual(p.shown(), '', 'the page joined in the middle: the whole message draws it, not the stream'); p.on(start); p.on(open); p.on(text('Next')); p.frame(); assert.strictEqual(p.shown(), 'Next', 'the next message streams again'); }
assert.match(src, /function resetView\(\) \{[^\n]*streaming = false/, 'a chat that is shown again starts over');
console.log('chat stream: every message is drawn once');
