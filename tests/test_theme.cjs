// Exercise the scripts that restore the theme before first paint. Run with node tests/test_theme.cjs.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const read = file => fs.readFileSync(path.join(__dirname, '..', file), 'utf8');
const chat = read('app/chat-boot.js');
const dashboard = read('hub-files/.claude/dashboard/index.html');
const hub = dashboard.match(/<script\b[^>]*>([\s\S]*?)<\/script>/)[1];
const legacy = 'tmzm';

function boot(script, saved, { search = '', readOnly = false } = {}) {
  const attributes = {};
  const documentElement = {
    classList: { add() {} },
    setAttribute(key, value) { attributes[key] = value; },
  };
  const localStorage = {
    getItem(key) {
      if (!saved) throw new Error('Storage disabled');
      return saved[key] ?? null;
    },
    setItem(key, value) {
      if (readOnly) throw new Error('Storage full');
      saved[key] = value;
    },
  };
  vm.runInNewContext(script, {
    document: { documentElement }, localStorage, location: { search }, URLSearchParams,
    window: { matchMedia: () => ({ matches: false }) },
  });
  return [attributes['data-theme'], attributes['data-mode']];
}

for (const [prefix, script] of [['mc', hub], ['chat', chat]]) {
  test(prefix + '.theme migrates without changing the mode or other settings', () => {
    for (const mode of ['light', 'dark']) {
      const saved = { [prefix + '.theme']: legacy, [prefix + '.mode']: mode, 'mc.theme.andon': 'auto' };
      const expected = { ...saved, [prefix + '.theme']: 'workov' };
      assert.deepEqual(boot(script, saved, { readOnly: true }), ['workov', mode]);
      assert.deepEqual(boot(script, saved), ['workov', mode]);
      assert.deepEqual(saved, expected);
      assert.deepEqual(boot(script, saved), ['workov', mode]);
    }
    const saved = { [prefix + '.theme']: 'cyberpunk' };
    assert.deepEqual(boot(script, saved), ['cyberpunk', 'dark']);
    assert.equal(saved[prefix + '.theme'], 'cyberpunk');
  });
}

test('chat and dashboard theme pickers show Workov for the new ID', () => {
  assert.ok(/<option\b[^>]*value="workov"[^>]*>\s*Workov\s*<\/option>/.test(read('app/chat.html')), 'chat picker');
  assert.ok(/data-zn-style="workov"[^>]*>(?:\s*<[^>]+>)*\s*Workov\s*</.test(dashboard), 'dashboard picker');
});

test('new and storage-blocked windows start safely', () => {
  assert.deepEqual(boot(chat, {}), ['workov', 'dark']);
  assert.deepEqual(boot(chat, null), ['workov', 'dark']);
  assert.deepEqual(boot(hub, {}), [undefined, 'dark']); // Andon uses the default palette.
  assert.doesNotThrow(() => boot(hub, null));
});

test('embedded chat follows the dashboard and preserves standalone preferences', () => {
  const saved = { 'chat.theme': legacy, 'chat.mode': 'dark' };
  for (const theme of [legacy, 'workov']) {
    const search = '?embedded=1&theme=' + theme + '&mode=light';
    assert.deepEqual(boot(chat, saved, { search }), ['workov', 'light']);
    assert.deepEqual(saved, { 'chat.theme': legacy, 'chat.mode': 'dark' });
  }
});
