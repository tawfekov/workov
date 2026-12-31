// Saved accounts: save, switch (tokens and profile swap, mcpOAuth kept), token rotation kept, remove. Uses a temp home, never real credentials.
const assert = require('node:assert'), fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const home = fs.mkdtempSync(path.join(os.tmpdir(), 'wv-acct-'));
fs.mkdirSync(path.join(home, '.claude'));
const fake = { isEncryptionAvailable: () => true, encryptString: (s) => Buffer.from('x' + s), decryptString: (b) => String(b).slice(1) };
const put = (email, uuid, rt) => {
  fs.writeFileSync(path.join(home, '.claude', '.credentials.json'), JSON.stringify({ mcpOAuth: { keep: 1 }, claudeAiOauth: { accessToken: 'a-' + rt, refreshToken: rt, subscriptionType: 'max' } }));
  const f = path.join(home, '.claude.json'); const j = fs.existsSync(f) ? JSON.parse(fs.readFileSync(f)) : { other: 'untouched' };
  j.oauthAccount = { accountUuid: uuid, emailAddress: email, organizationName: 'Org ' + email }; fs.writeFileSync(f, JSON.stringify(j));
};
const A = require('../app/accounts.js').create({ home, file: path.join(home, 'accounts.json'), safeStorage: fake });
const cur = () => JSON.parse(fs.readFileSync(path.join(home, '.claude.json'))).oauthAccount.emailAddress;
const rt = () => JSON.parse(fs.readFileSync(path.join(home, '.claude', '.credentials.json'))).claudeAiOauth.refreshToken;

put('one@x.com', 'u1', 'r1'); A.saveCurrent();
put('two@x.com', 'u2', 'r2'); A.saveCurrent();
assert.deepStrictEqual(A.list().map((a) => [a.email, a.current]), [['one@x.com', false], ['two@x.com', true]]);
assert.ok(!fs.readFileSync(path.join(home, 'accounts.json'), 'utf8').includes('r1'), 'tokens must not be stored in clear');

assert.strictEqual(A.switchTo('u1'), true);
assert.strictEqual(cur(), 'one@x.com'); assert.strictEqual(rt(), 'r1');
assert.deepStrictEqual(JSON.parse(fs.readFileSync(path.join(home, '.claude', '.credentials.json'))).mcpOAuth, { keep: 1 });
assert.strictEqual(JSON.parse(fs.readFileSync(path.join(home, '.claude.json'))).other, 'untouched');

// the live account refreshed its token: switching away must keep the newest one
put('one@x.com', 'u1', 'r1-rotated');
A.switchTo('u2'); assert.strictEqual(rt(), 'r2');
A.switchTo('u1'); assert.strictEqual(rt(), 'r1-rotated');

assert.strictEqual(A.switchTo('nope'), false);
assert.strictEqual(A.remove('u2'), true); assert.strictEqual(A.list().length, 1);
fake.isEncryptionAvailable = () => false; assert.throws(() => A.saveCurrent(), /cannot encrypt/);
console.log('accounts ok');
