// The pet on OpenCode or Codex: which program, with which limits, what it is told, and the local tool server. No model and no real program.
// Run: node tests/test_pet_brains.cjs
const assert = require('node:assert'), { EventEmitter } = require('node:events'), { PassThrough } = require('node:stream'), fs = require('node:fs'), os = require('node:os'), path = require('node:path'), http = require('node:http');
const P = path.join(__dirname, '..', 'app', 'pet') + path.sep, C = require(P + 'config'), Cli = require(P + 'brain-cli'), Brains = require(P + 'brains'), Tools = require(P + 'tool-server'), { z } = require(require.resolve('zod', { paths: [P] }));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'wv-brain-')); let n = 0; const T = [], t = (name, f) => T.push([name, f]), wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
// Keep real user configuration out of the fake CLI, including on developer machines.
process.env.XDG_CONFIG_HOME = path.join(tmp, 'owner-config');
process.env.XDG_DATA_HOME = path.join(tmp, 'owner-data');
function rig(cfg, plan, timeout) {
  const runs = [], out = [], killed = [], linked = []; let c = C.clean(cfg);
  const start = (name, args, opt) => { const p = new EventEmitter(); p.pid = runs.length + 1; p.stdin = new PassThrough(); p.stdout = new PassThrough(); p.stderr = new PassThrough(); const r = { name, args, env: opt.env, cwd: opt.cwd, text: '' }; runs.push(r); p.stdin.on('data', (d) => { r.text += d; }); p.stdin.on('end', async () => { if (args[0] === 'session') return; if (args[0] === 'serve') { p.stdout.write('server listening on http://127.0.0.1:7\n'); return; } await plan(r, (e) => p.stdout.write(JSON.stringify(e) + '\n'), (code) => { p.stdout.end(); p.stdout.on('end', () => p.emit('close', code)); p.stdout.resume(); }, p); }); return p; };
  const b = Cli.create({ dir: tmp, timeout, cfg: () => c, memory: { pick: () => ['likes tea'], find: () => [] }, tools: () => [{ name: 'list_tickets', about: 'x', input: {}, run: () => 'one' }], emit: (k, d) => out.push([k, d]), start, link: async (...a) => { linked.push(a.slice(0, 2)); }, kill: async (pid) => { killed.push(pid); } });
  return { b, runs, out, killed, linked, set: (x) => { c = C.patch(c, x); } };
}
const spoken = (out) => out.filter(([k]) => k !== 'acted').map(([k, d]) => (k === 'done' ? 'done' : `${k}:${d}`));
const oc = (r, say, end) => { say({ type: 'step_start', sessionID: 'ses_1' }); say({ type: 'text', sessionID: 'ses_1', part: { text: '[happy] Two are open. "Pay" waits.' } }); end(0); };
t('settings: runtime and model are checked; a name that could be a command is refused', () => { const c = C.clean({}); assert.deepStrictEqual([c.brain, c.modelClaude, c.modelOpencode, c.modelCodex], ['claude', 'claude-haiku-5-5', '', 'default']); for (const bad of ['a b', 'x&calc', 'a"b', '%PATH%', '-m', 'a|b', 'a\nb']) assert.strictEqual(C.patch(c, { modelOpencode: bad }).modelOpencode, '', bad); assert.strictEqual(C.patch(c, { modelOpencode: 'kilo/~x/flint-latest:free' }).modelOpencode, 'kilo/~x/flint-latest:free'); assert.strictEqual(C.patch(c, { brain: 'bash' }).brain, 'claude'); });
t('OpenCode: only the pet tools, the text through stdin, one session, deleted at the end', async () => {
  const x = rig({ brain: 'opencode', modelOpencode: 'nvidia/a' }, oc); await x.b.say('which are open? & calc', 'page: board'); await wait(); await x.b.say('and now?'); await wait();
  assert.ok(x.runs.every((r) => r.env.PWD === path.resolve(tmp)), 'one folder, so one connection to the tools');
  const [s, a, b] = x.runs, cfg = JSON.parse(s.env.OPENCODE_CONFIG_CONTENT); assert.strictEqual(path.basename(a.name), 'opencode'); assert.deepStrictEqual(s.args, ['serve', '--hostname', '127.0.0.1', '--port', '0']); assert.strictEqual(x.linked.length, 1); assert.ok(s.env.OPENCODE_SERVER_PASSWORD.length > 40 && a.env.OPENCODE_SERVER_PASSWORD === s.env.OPENCODE_SERVER_PASSWORD); assert.strictEqual(a.args[a.args.indexOf('--attach') + 1], 'http://127.0.0.1:7'); assert.deepStrictEqual(a.args.slice(-2), ['-m', 'nvidia/a']); assert.ok(!a.args.join(' ').includes('calc') && !a.args.includes('--auto') && a.text.includes('which are open? & calc') && a.text.includes('page: board'));
  assert.deepStrictEqual(cfg.agent.pet.permission, { '*': 'deny', skill: 'deny', 'pet_*': 'allow' }); assert.match(cfg.mcp.pet.url, /^http:\/\/127\.0\.0\.1:\d+\//); assert.ok(cfg.agent.pet.prompt.includes('running on OpenCode') && cfg.agent.pet.prompt.includes('likes tea')); assert.ok(!a.args.join(' ').includes(cfg.mcp.pet.headers.Authorization.slice(7)));
  assert.deepStrictEqual(spoken(x.out).slice(0, 4), ['mood:happy', 'sentence:Two are open.', 'sentence:"Pay" waits.', 'done']); assert.ok(!a.args.includes('--session')); assert.strictEqual(b.args[b.args.indexOf('--session') + 1], 'ses_1'); x.b.end(); assert.deepStrictEqual(x.killed, [1], 'its server ends with it'); assert.deepStrictEqual(x.runs[3].args, ['session', 'delete', 'ses_1']);
});
t('OpenCode: isolate config and tools while keeping the selected provider and normal credential store', async () => {
  const dir = path.join(process.env.XDG_CONFIG_HOME, 'opencode');
  fs.mkdirSync(dir, { recursive: true });
  const apiKey = 'fake-dashboard-key';
  const config = {
    provider: { nvidia: { options: { apiKey } }, other: { options: { apiKey: 'unused' } } },
    mcp: { owner: { enabled: true } }, plugin: ['external'], permission: { '*': 'allow' },
  };
  fs.writeFileSync(path.join(dir, 'opencode.jsonc'), JSON.stringify(config));
  process.env.OPENCODE_CONFIG = 'owner.json';
  process.env.OPENCODE_CONFIG_DIR = dir;
  process.env.OPENCODE_CONFIG_CONTENT = JSON.stringify(config);
  process.env.OPENCODE_PERMISSION = JSON.stringify(config.permission);
  const x = rig({ brain: 'opencode', modelOpencode: 'nvidia/a' }, oc);
  await x.b.say('Hello');
  await wait();
  x.b.end();
  assert.deepStrictEqual(x.runs.map(r => r.args[0]), ['serve', 'run', 'session']);
  for (const { env, args } of x.runs) {
    assert.strictEqual(env.HOME, path.resolve(tmp));
    assert.strictEqual(env.USERPROFILE, env.HOME);
    assert.notStrictEqual(env.XDG_CONFIG_HOME, process.env.XDG_CONFIG_HOME);
    assert.strictEqual(env.XDG_DATA_HOME, process.env.XDG_DATA_HOME);
    assert.strictEqual(env.OPENCODE_DISABLE_PROJECT_CONFIG, 'true');
    for (const key of ['OPENCODE_CONFIG', 'OPENCODE_CONFIG_DIR', 'OPENCODE_PERMISSION']) assert.strictEqual(env[key], undefined);
    assert.ok(!args.join(' ').includes(apiKey));
  }
  const isolated = JSON.parse(x.runs[0].env.OPENCODE_CONFIG_CONTENT);
  assert.deepStrictEqual(isolated.provider, { nvidia: { options: { apiKey } } });
  assert.deepStrictEqual(Object.keys(isolated.mcp), ['pet']);
  assert.ok(!isolated.plugin && !isolated.permission);
  assert.ok(!x.runs[1].env.OPENCODE_CONFIG_CONTENT && !x.runs[2].env.OPENCODE_CONFIG_CONTENT);
});
t('OpenCode: verify the authenticated MCP status endpoint before starting a turn', async () => {
  let response = '{"pet":{"status":"connected"}}', request;
  const server = http.createServer((q, s) => { request = q; s.end(response); });
  await new Promise(ok => server.listen(0, '127.0.0.1', ok));
  const connect = () => Cli.connect('http://127.0.0.1:' + server.address().port, 'secret', tmp, Promise.resolve());
  try {
    await connect();
    assert.strictEqual(request.url, '/mcp?directory=' + encodeURIComponent(path.resolve(tmp)));
    assert.strictEqual(request.headers.authorization, 'Basic ' + Buffer.from('opencode:secret').toString('base64'));
    for (response of ['<html>OpenCode</html>', '{"pet":{"status":"failed"}}', '{"pet":{"status":"connected"},"owner":{"status":"connected"}}']) {
      await assert.rejects(connect(), /pet tools/);
    }
  } finally { server.close(); }
});
t('OpenCode 2: its own status address, flag and way to delete a session', async () => {
  const answers = [[], [{ name: 'pet', status: { status: 'connected' } }]], asked = [];
  let last;
  const server = http.createServer((q, s) => { asked.push(q.url.split('?')[0]); last = answers.length ? answers.shift() : last; s.end(JSON.stringify({ location: {}, data: last })); });
  await new Promise(ok => server.listen(0, '127.0.0.1', ok));
  const connect = () => Cli.connect('http://127.0.0.1:' + server.address().port, 'secret', tmp, Promise.resolve());
  try {
    assert.strictEqual(await connect(), true);
    assert.deepStrictEqual(asked, ['/api/mcp', '/api/mcp'], 'an empty list is asked again');
    for (const l of [[{ name: 'pet', status: { status: 'failed' } }], [{ name: 'pet', status: { status: 'connected' } }, { name: 'owner', status: { status: 'connected' } }]]) {
      answers.push(l);
      await assert.rejects(connect(), /pet tools/);
    }
  } finally { server.close(); }
  const { args, drop } = Cli.PROGRAMS.opencode;
  assert.deepStrictEqual([true, false].map((v2) => args({ at: 'http://x', v2 })[1]), ['--server', '--attach']);
  assert.deepStrictEqual([true, false].map((v2) => drop('ses_1', v2).includes('--standalone')), [true, false]);
});
t('Codex: read-only, no shell, none of the owner’s settings; the conversation goes along', async () => {
  const x = rig({ brain: 'codex' }, (r, say, end) => { say({ type: 'thread.started', thread_id: 'a' }); say({ type: 'item.completed', item: { type: 'reasoning', text: 'hm' } }); say({ type: 'item.completed', item: { type: 'agent_message', text: '[normal] All good.' } }); end(0); }); await x.b.say('first'); await wait(); await x.b.say('second'); await wait();
  const [a, b] = x.runs, l = a.args.join(' '); for (const w of ['--sandbox read-only', '--ephemeral', '--ignore-user-config', 'features.shell_tool=false', 'approval_policy=never', 'bearer_token_env_var=WV_PET_TOKEN']) assert.ok(l.includes(w), w); assert.ok(!a.args.includes('-m') && !l.includes(a.env.WV_PET_TOKEN)); assert.ok(a.text.includes('running on Codex') && b.text.includes('Owner: first') && b.text.includes('You: All good.'));
  assert.deepStrictEqual(spoken(x.out).slice(0, 3), ['mood:normal', 'sentence:All good.', 'done']); x.b.end();
});
t('trouble is said: an error, no answer, a missing program; the next question starts again', async () => {
  let step = 0; const x = rig({ brain: 'opencode' }, (r, say, end) => { if (step++) return oc(r, say, end); say({ type: 'error', error: { type: 'provider.auth', message: 'Please sign in again' } }); end(1); }); await x.b.say('a'); await wait(); assert.deepStrictEqual(spoken(x.out), ['failed:Please sign in again']); await x.b.say('b'); await wait(); assert.ok(spoken(x.out).includes('done')); x.b.end();
  const y = rig({ brain: 'codex' }, (r, say, end) => end(3)); await y.b.say('a'); await wait(); assert.match(spoken(y.out)[0], /^failed:Codex gave no answer/); y.b.end();
});
t('partial replies do not hide failed turns, abnormal exits or timeouts', async () => {
  for (const failure of ['turn.failed', 'exit', 'timeout']) {
    let first = true;
    const x = rig({ brain: 'codex' }, (r, say, end) => {
      if (first) {
        first = false;
        say({ type: 'item.completed', item: { type: 'agent_message', text: 'Previous success.' } });
        return end(0);
      }
      say({ type: 'item.completed', item: { type: 'agent_message', text: 'I am checking now.' } });
      if (failure === 'turn.failed') say({ type: 'turn.failed', error: { message: 'Rejected' } });
      if (failure !== 'timeout') end(failure === 'exit' ? 1 : 0);
    }, 40);
    await x.b.say('first');
    await wait();
    assert.ok(spoken(x.out).includes('done'));
    x.out.length = 0;
    await x.b.say('second');
    await wait(70);
    const events = spoken(x.out);
    assert.ok(events.includes('sentence:I am checking now.'));
    assert.ok(!events.includes('done'));
    assert.match(events.at(-1), { 'turn.failed': /^failed:Rejected/, exit: /^failed:Codex stopped/, timeout: /^failed:Codex did not answer/ }[failure]);
    await x.b.say('retry');
    await wait();
    assert.ok(x.runs[2].text.includes('Previous success.'));
    assert.ok(!x.runs[2].text.includes('I am checking now.'));
    x.b.end();
  }
});
t('stop: the program ends and nothing of the old answer is said', async () => { let late; const x = rig({ brain: 'opencode' }, (r, say, end) => { late = () => oc(r, say, end); }); await x.b.say('a'); await wait(); x.b.stop(); late(); await wait(); assert.deepStrictEqual([x.killed, x.out], [[2], []], 'the server stays for the next question'); x.b.end(); });
t('waking starts OpenCode once; a question during it uses the same server, and sleep ends it', async () => { const x = rig({ brain: 'opencode' }, oc); x.b.warm(); await x.b.say('a'); await wait(); assert.deepStrictEqual(x.runs.map((r) => r.args[0]), ['serve', 'run']); x.b.end(); assert.ok(x.killed.includes(1)); const y = rig({ brain: 'opencode' }, oc); y.b.warm(); y.b.end(); await wait(50); assert.deepStrictEqual([y.killed, y.out], [y.runs.length ? [1] : [], []]); });
t('the choice of the owner decides which mind answers', async () => { let c = C.clean({}); const used = []; const b = Brains.create({ cfg: () => c, sdk: async () => { used.push('claude'); throw new Error('x'); }, dir: tmp, memory: { pick: () => [], find: () => [] }, tools: () => [], emit() {}, start: (name) => { used.push(path.basename(name)); throw new Error('x'); } }); await b.say('a'); c = C.patch(c, { brain: 'opencode' }); b.forget(); await b.say('a'); c = C.patch(c, { brain: 'codex' }); b.forget(); await b.say('a'); assert.deepStrictEqual(used, ['claude', 'opencode', 'codex']); b.end(); });
t('tool server: no secret, no answer; a web page gets none; wrong input is explained', async () => {
  const seen = [], s = Tools.create({ z, onCall: (x) => seen.push(x), tools: [{ name: 'read', about: 'r', input: { id: z.string() }, run: (a) => ({ got: a.id }) }, { name: 'bad', about: 'b', run: () => { throw new Error('boom'); } }] }), url = await s.start();
  const ask = (body, h = { authorization: 'Bearer ' + s.secret }) => new Promise((ok) => { const q = http.request(url, { method: 'POST', headers: h }, (r) => { let b = ''; r.on('data', (d) => { b += d; }); r.on('end', () => ok([r.statusCode, b && JSON.parse(b)])); }); q.end(typeof body === 'string' ? body : JSON.stringify(body)); }), call = (name, a) => ask({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: a } }).then(([, r]) => r.result);
  assert.strictEqual((await ask({}, {}))[0], 401); assert.strictEqual((await ask({}, { authorization: 'Bearer x' }))[0], 401); assert.strictEqual((await ask({}, { authorization: 'Bearer ' + s.secret, origin: 'http://evil' }))[0], 401); assert.strictEqual((await ask('{'))[0], 400); assert.strictEqual((await ask({ jsonrpc: '2.0', method: 'notifications/initialized' }))[0], 202);
  const l = (await ask({ jsonrpc: '2.0', id: 1, method: 'tools/list' }))[1].result.tools; assert.deepStrictEqual(l[0].inputSchema.required, ['id']); assert.strictEqual((await call('read', { id: '7' })).content[0].text, '{"got":"7"}'); assert.match((await call('read', {})).content[0].text, /Wrong input: id/); assert.match((await call('bad')).content[0].text, /boom/); assert.ok((await call('zzz')).isError); assert.deepStrictEqual(seen, ['read', 'bad']); s.stop();
});
(async () => { for (const [name, f] of T) { try { await f(); n++; console.log('ok', name); } catch (e) { console.error('FAIL', name, '\n', e.message, String(e.stack).split('\n').slice(1, 4).join('\n')); process.exitCode = 1; } } fs.rmSync(tmp, { recursive: true, force: true }); console.log(`${n} of ${T.length} passed`); process.exit(); })();
