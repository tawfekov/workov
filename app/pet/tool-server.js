'use strict';
// The pet's tools for a brain that is a command line program (OpenCode, Codex): a small MCP server on this PC only. It answers nobody without the
// secret of this run, which goes to the program through its environment, never on a command line.
const http = require('node:http'), crypto = require('node:crypto');
const LIMIT = 256 * 1024;

function create({ tools, z, onCall = () => {}, onList = () => {} }) {
  const secret = crypto.randomBytes(24).toString('hex'), want = Buffer.from('Bearer ' + secret), byName = new Map(tools.map((t) => [t.name, { ...t, schema: z.object(t.input || {}) }]));
  const list = [...byName.values()].map((t) => { const s = z.toJSONSchema(t.schema); delete s.$schema; return { name: t.name, description: t.about, inputSchema: s }; });
  const known = (h) => { const got = Buffer.from(String(h || '')); return got.length === want.length && crypto.timingSafeEqual(got, want); };
  async function call(p) {
    const t = byName.get(p && p.name), say = (text, isError) => ({ content: [{ type: 'text', text }], ...(isError ? { isError: true } : {}) });
    if (!t) return say('No such tool.', true);
    const a = t.schema.safeParse((p && p.arguments) || {}); if (!a.success) return say('Wrong input: ' + a.error.issues.map((i) => i.path.join('.') + ' ' + i.message).join('; ').slice(0, 300), true);
    onCall(t.name);
    try { const out = await t.run(a.data); return say(typeof out === 'string' ? out : JSON.stringify(out)); } catch (e) { return say('It failed: ' + String((e && e.message) || e).slice(0, 300), true); }
  }
  async function answer(m) {
    if (m.method === 'initialize') return { protocolVersion: (m.params && m.params.protocolVersion) || '2025-06-18', capabilities: { tools: {} }, serverInfo: { name: 'pet', version: '1.0.0' } };
    if (m.method === 'tools/list') { onList(); return { tools: list }; }
    if (m.method === 'tools/call') return call(m.params);
    if (m.method === 'ping') return {};
    return null;
  }
  const server = http.createServer((q, s) => {
    const end = (code, body) => { s.writeHead(code, { 'content-type': 'application/json' }); s.end(body === undefined ? '' : JSON.stringify(body)); };
    if (!known(q.headers.authorization) || q.headers.origin) { q.resume(); return end(401, { error: 'no' }); } // a web page always sends an origin
    if (q.method !== 'POST') { q.resume(); return end(405); }
    let raw = '', size = 0; q.setEncoding('utf8');
    q.on('data', (c) => { size += c.length; if (size > LIMIT) { q.destroy(); return; } raw += c; });
    q.on('end', async () => {
      let m; try { m = JSON.parse(raw); } catch { return end(400, { jsonrpc: '2.0', id: null, error: { code: -32700, message: 'Not JSON' } }); }
      if (!m || typeof m !== 'object' || m.id === undefined) return end(202); // a notification
      const result = await answer(m); end(200, result ? { jsonrpc: '2.0', id: m.id, result } : { jsonrpc: '2.0', id: m.id, error: { code: -32601, message: 'Unknown method' } });
    });
  });
  return { secret, async start() { await new Promise((ok, no) => { server.once('error', no); server.listen(0, '127.0.0.1', ok); }); server.unref(); return `http://127.0.0.1:${server.address().port}/mcp`; }, stop() { server.close(); if (server.closeAllConnections) server.closeAllConnections(); } };
}
module.exports = { create };
