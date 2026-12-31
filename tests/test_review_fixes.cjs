// What the code and security review found in the app, the approvals plugin and the installer, kept from coming back. Run: node tests/test_review_fixes.cjs
const assert = require('assert'), fs = require('fs'), os = require('os'), path = require('path'), { pathToFileURL } = require('url'), { spawnSync } = require('child_process');
const root = path.join(__dirname, '..'), app = path.join(root, 'app'), tmp = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'wv-review-'))), sl = (p) => p.replace(/\\/g, '/');
const P = require(app + '/platform'), wait = (ms) => new Promise((r) => setTimeout(r, ms));
const tests = {
  async 'web requests of agents reach this computer only'() {
    fs.copyFileSync(root + '/overlay/.opencode/plugins/approvals.js', tmp + '/approvals.mjs'); const { reachesOut } = await import(pathToFileURL(tmp + '/approvals.mjs').href);
    for (const c of ['curl https://x.com', 'curl http://localhost.evil.example', 'curl http://localhost@evil.example', 'curl -s evil.com', 'curl http://localhost:3000 evil.com', 'iwr https://x.com', 'Invoke-RestMethod $u', 'curl http://$H/', 'curl -x evil.com http://localhost']) assert(reachesOut(c), c);
    for (const c of ['curl -s http://localhost:3000/a', 'curl -o out.json http://127.0.0.1:4200/x.js', 'curl localhost:3000', 'ls -la', 'curl -s http://localhost:3000 | head -5']) assert(!reachesOut(c), c);
  },
  'start at sign-in on Linux is a file that comes and goes'() {
    const f = P.linuxAutostart(true, 'Workov', '/opt/My Apps/work$ov 100%', tmp), t = fs.readFileSync(f, 'utf8'); assert(t.includes('Exec="/opt/My Apps/work\\$ov 100%%" --hidden\n'), t);
    P.linuxAutostart(false, 'Workov', 'x', tmp); assert(!fs.existsSync(f));
  },
  async 'a subagent asks before it uses a tool, unless everything is allowed'() {
    const src = fs.readFileSync(app + '/chat-engine.js', 'utf8'), fn = src.slice(src.indexOf('  async function canUseTool('), src.indexOf('  function answer(')), sent = [];
    const canUseTool = new Function('cur', 'send', 'emit', 'seq', fn + '\nreturn canUseTool;')(null, () => {}, (r, k) => sent.push(k), 0), opts = { agentID: 'a1', signal: new AbortController().signal };
    canUseTool({ permissionMode: 'default', pending: new Map() }, 'Bash', {}, opts); await wait(5); assert.deepStrictEqual(sent, ['permission']);
    assert.strictEqual((await canUseTool({ permissionMode: 'bypassPermissions', pending: new Map() }, 'Bash', {}, opts)).behavior, 'allow');
  },
  async 'an interrupted answer does not end the next one'() {
    const got = [], out = []; let push; const q = { async *[Symbol.asyncIterator]() { for (;;) yield await new Promise((r) => { push = r; }); }, interrupt: async () => {} };
    const say = (t) => ({ type: 'stream_event', event: { type: 'content_block_delta', delta: { type: 'text_delta', text: t } } }), give = async (m) => { push(m); await wait(5); };
    const b = require(app + '/pet/brain').create({ sdk: async () => ({ query: (o) => { got.push(o); return q; }, tool: () => ({}), createSdkMcpServer: () => ({}) }), dir: tmp, cfg: () => ({ remember: false, name: 'Pico', about: '', prompt: '' }), memory: { pick: () => [], find: () => [] }, tools: () => [], emit: (k, v) => out.push([k, v]) });
    await b.say('one'); await wait(5); await give(say('[calm] First answer. ')); b.stop(); await b.say('two'); out.length = 0;
    await give(say('Rest of the first. ')); await give({ type: 'result', is_error: true, subtype: 'error_during_execution' }); assert.deepStrictEqual(out, [], 'nothing of the old turn');
    await give(say('[calm] Second answer. ')); await give({ type: 'result', subtype: 'success', usage: {} }); assert(out.some(([k, v]) => k === 'sentence' && /Second/.test(v))); assert.strictEqual(out.filter(([k]) => k === 'done').length, 1); assert(!out.some(([k]) => k === 'failed')); b.end();
  },
  'the pet shows everything it is about to send'() {
    const s = fs.readFileSync(app + '/pet/actions.js', 'utf8'); assert(s.includes("title: 'Send this to Chat?', detail: m,")); assert(s.includes("detail: title + '\\n\\n' + what")); assert(!/detail: [^}]*one\((m|a\.(note|value|what))\b/.test(s));
  },
  'two projects with one folder name get a home each, the same project keeps its own'() {
    const s = fs.readFileSync(root + '/install.sh', 'utf8'), a = s.indexOf('  ORIGIN_URL="$(git -C "$TARGET"'), b = s.indexOf('  HOME_DIR="$FLEETS_DIR/$FOLDER"', a); assert(a > 0 && b > a);
    const git = (...x) => { const r = spawnSync('git', x, { encoding: 'utf8' }); assert.strictEqual(r.status, 0, r.stderr); }, fleets = sl(tmp + '/fleets');
    const pick = (t) => { const r = spawnSync(P.bash(), ['-c', `set -euo pipefail\nTARGET="$1"; FLEETS_DIR="$2"; NAME=shop; FOLDER=shop\n${s.slice(a, b)}\necho "PICK $FOLDER"`, 'x', t, fleets], { encoding: 'utf8' }); assert.strictEqual(r.status, 0, r.stderr); return /PICK (\S+)/.exec(r.stdout)[1]; };
    const one = sl(tmp + '/a/shop'), two = sl(tmp + '/b/shop'), three = sl(tmp + '/c/shop'); for (const d of [one, two, three]) git('init', '-q', d);
    git('-C', one, 'remote', 'add', 'origin', 'git@example.com:me/shop.git'); git('-C', two, 'remote', 'add', 'origin', 'https://example.com/other/shop.git'); assert.strictEqual(pick(one), 'shop');
    git('init', '-q', fleets + '/shop'); git('-C', fleets + '/shop', 'remote', 'add', 'origin', 'https://example.com/me/shop'); assert.strictEqual(pick(one), 'shop'); assert.strictEqual(pick(two), 'shop-2'); assert.strictEqual(pick(three), 'shop-2');
  },
};
(async () => {
  let bad = 0; for (const [n, f] of Object.entries(tests)) { try { await f(); console.log('ok ' + n); } catch (e) { bad++; console.error('FAIL ' + n + '\n' + (e.stack || e)); } }
  fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 5 }); process.exit(bad ? 1 : 0);
})();
