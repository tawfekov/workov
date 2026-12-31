// The optional accounts of the first screen: Codex and Google are offered once, each can be skipped, and the page calls only channels that exist.
// Run: node tests/test_onboarding.cjs
const assert = require('node:assert'), fs = require('node:fs'), os = require('node:os'), path = require('node:path'), cp = require('node:child_process');
const APP = path.join(__dirname, '..', 'app') + path.sep, home = fs.mkdtempSync(path.join(os.tmpdir(), 'wv-onb-')); os.homedir = () => home;
let installed = true, signedIn = false; const ran = [], opened = [];
cp.spawnSync = () => { throw new Error('a check may not block the app'); }; let slow = 0;
cp.execFile = (cmd, args, opt, done) => { ran.push([cmd, ...args].join(' ')); setTimeout(() => done(cmd === 'codex' && signedIn ? null : new Error('1'), '', ''), cmd === 'codex' ? slow : 0); };
const P = require(APP + 'platform'); P.has = (n) => n !== 'agy' && (n !== 'codex' || installed); P.openTerminal = (...a) => { opened.push(a); return true; };
const S = require(APP + 'setup'), step = (r, id) => r.items.find((x) => x.id === id), cfg = { fleet: home }; let n = 0; const T = [], t = (name, f) => T.push([name, f]);
t('Codex is an optional step with its own sign-in', async () => { await S.codexStatus(true); const r = (await S.checks(cfg)), c = step(r, 'codex'); assert.deepStrictEqual([c.required, c.ok, c.action, c.detail], [false, false, 'codex-login', 'Not signed in']); assert.deepStrictEqual(r.offer, ['google', 'codex']); assert.ok(ran.includes('codex login status')); S.codexLogin(); assert.deepStrictEqual(opened, [['codex', ['login']]]); });
t('without the program it links to the guide and opens nothing', async () => { installed = false; await S.codexStatus(true); const c = step((await S.checks(cfg)), 'codex'); assert.strictEqual(c.action, 'link'); assert.match(c.link, /^https:\/\//); S.codexLogin(); assert.strictEqual(opened.length, 1); installed = true; });
t('signed in: not offered', async () => { signedIn = true; await S.codexStatus(true); const r = (await S.checks(cfg)); assert.ok(step(r, 'codex').ok && !r.offer.includes('codex')); signedIn = false; await S.codexStatus(true); });
t('a skip is remembered for that step only', async () => { S.codexSkip(); assert.deepStrictEqual((await S.checks(cfg)).offer, ['google']); S.googleSkip(); assert.deepStrictEqual((await S.checks(cfg)).offer, []); assert.deepStrictEqual(JSON.parse(fs.readFileSync(path.join(home, '.workov', 'onboarding.json'), 'utf8')), { codexSkipped: true, googleSkipped: true }); });
t('every call of the page has a channel and a handler', () => { const read = (f) => fs.readFileSync(APP + f, 'utf8'), page = read('start-page.js'), list = /for \(const c of \[([^\]]+)\]\) setupApi/.exec(read('shell-preload.js'))[1], main = read('main.js'); const used = new Set([...page.matchAll(/fleetSetup\.(\w+)/g)].map((m) => m[1]).concat([...page.matchAll(/: '(\w+Skip)'/g)].map((m) => m[1]))); assert.ok(used.has('codexSkip') && used.has('codexLogin')); for (const c of used) { assert.ok(list.includes(`'${c}'`), c); assert.ok(main.includes(`'setup:${c}'`), c); } assert.ok(!page.includes('offerGoogle')); });
t('onboarding sees projects registered with a byte order mark', async () => {
  for (const dir of ['specs', '.workov']) fs.mkdirSync(path.join(home, dir), { recursive: true });
  fs.writeFileSync(path.join(home, 'specs', 'worker-fleet.config.json'), '{}');
  fs.writeFileSync(path.join(home, '.workov', 'fleets.json'), '\uFEFF' + JSON.stringify([{ name: 'Shop', root: home }]));
  assert.ok(step(await S.checks(cfg), 'fleet').ok);
});
t('Antigravity checks and sign-in prefer PATH, then the home installation', async () => {
  const name = P.WIN ? 'agy.exe' : 'agy', previous = process.env.PATH;
  const local = path.join(home, '.gemini', 'bin', name), system = path.join(home, 'bin', name);
  try {
    process.env.PATH = path.dirname(system);
    for (const file of [local, system]) {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.writeFileSync(file, '', { mode: 0o755 });
    }
    for (const expected of [system, local, system]) {
      S.geminiStatus.forget();
      await S.geminiStatus();
      assert.ok(ran.at(-1).startsWith(expected + ' --print '), ran.at(-1));
      S.googleLogin();
      assert.deepStrictEqual(opened.at(-1), [expected]);
      fs.renameSync(expected, expected === system ? system + '.bak' : local + '.bak');
      if (expected === local) fs.renameSync(system + '.bak', system);
    }
  } finally { process.env.PATH = previous; S.geminiStatus.forget(); }
});
t('a slow program does not hold the screen, and is asked once at a time', async () => { ran.length = 0; slow = 7000; S.codexStatus.forget(); const t0 = Date.now(), [r] = await Promise.all([S.checks(cfg), S.checks(cfg)]); assert.ok(Date.now() - t0 < 6800); assert.strictEqual(step(r, 'codex').detail, 'checking…'); assert.strictEqual(ran.filter((x) => x === 'codex login status').length, 1); });
(async () => { for (const [name, f] of T) { try { await f(); n++; console.log('ok', name); } catch (e) { console.error('FAIL', name, e.stack); process.exitCode = 1; } } fs.rmSync(home, { recursive: true, force: true }); console.log(`${n}/${T.length} passed`); process.exit(); })();
