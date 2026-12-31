'use strict';
// Run with node tests/tauri_pet.cjs after npm ci in app/src-tauri.
// No provider, network, microphone or downloaded model is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { fork } = require('node:child_process');
const { once } = require('node:events');
const createPet = require('../app/src-tauri/node/pet.cjs');

async function petTest(home) {
  const calls = [], events = [], prefs = {};
  const ctx = {
    home, dataDir: path.join(home, 'settings'), prefs,
    native: async (method, args) => calls.push([method, args]),
    save: () => JSON.stringify(prefs),
    emit: (label, event, data) => events.push([label, event, data]),
    get: async () => ({ status: 200, json: { modelOptions: { opencode: ['demo'] } } }),
  };
  const pet = createPet(ctx);
  const call = (name, data) => pet.call('pet:' + name, data);
  try {
    assert.equal((await call('state')).enabled, false);
    await call('settings', 'Brain');
    assert.deepEqual(calls.pop(), ['pet:settings', { tab: 'Brain' }]);
    await call('change', { enabled: true, listen: false, name: 'Pepper', character: 'fox', stay: 'window', brain: 'shell' });
    assert.equal(calls.pop()[0], 'pet:show');
    const start = await call('ready');
    assert.equal(start.ears, false);
    assert.equal(start.cfg.name, 'Pepper');
    assert.equal(start.cfg.brain, 'claude');
    assert.equal(start.cfg.wakeName, 'Hey Pepper');
    assert.equal(prefs.pet.character, 'fox');
    await call('typed', 'jump');
    await call('typed', 'اضحك');
    assert.deepEqual(events.filter(e => e[1] === 'act').map(e => e[2]), ['jump', 'laugh']);
    await call('change', { onTop: false });
    assert.deepEqual(calls.pop(), ['pet:top', false]);
    await call('typed', 'go to sleep');
    assert.deepEqual(events.at(-1), ['pet', 'mode', 'asleep']);
    await call('mainHidden');
    assert.equal(calls.pop()[0], 'pet:hide');
    await call('mainShown');
    assert.equal(calls.pop()[0], 'pet:show');
    assert.equal((await call('ready')).mode, 'asleep');
    await call('addFact', 'Use English by default');
    assert.equal(events.at(-1)[2].facts[0].text, 'Use English by default');
    await call('addFact', 'password: 12345');
    assert.ok(events.some(e => e[1] === 'memoryNote'));
    assert.equal(events.at(-1)[2].facts.length, 1);
    await call('clearFacts');
    assert.deepEqual(events.at(-1)[2].facts, []);
    await assert.rejects(call('drive', { script: 'forbidden' }), /Unsupported/);
    await assert.rejects(call('constructor'), /Unsupported/);
    await assert.rejects(call('raw', 'A'.repeat(88000)), /Invalid audio/);
    assert.equal((await call('toggle', false)).enabled, false);
    assert.equal(calls.pop()[0], 'pet:hide');
    assert.equal(calls.length, 0);
    await assert.rejects(call('ready'), /disabled/);
  } finally { pet.stop(); }
  await assert.rejects(call('state'));
}

async function speechTest(home) {
  // Child-process transport and real native module, with no voice pack on disk.
  const worker = fork(require.resolve('../app/pet/speech-worker'), [home], {
    env: { HOME: home, USERPROFILE: home, NODE_PATH: path.resolve(__dirname, '../app/src-tauri/node_modules') },
    serialization: 'advanced', stdio: ['ignore', 'ignore', 'pipe', 'ipc'],
  });
  const timer = setTimeout(() => worker.kill(), 10000);
  try {
    const exit = once(worker, 'exit');
    const ready = once(worker, 'message');
    worker.send({ kind: 'set', data: { wakeName: 'Hey Pico' } });
    const [reply] = await Promise.race([ready, exit]);
    assert.deepEqual(reply, { kind: 'ready', data: { wake: false } });
    worker.send({ kind: 'audio', data: new Float32Array(1600) });
    worker.send({ kind: 'exit' });
    assert.equal((await exit)[0], 0);
  } finally {
    clearTimeout(timer);
    if (worker.connected) worker.disconnect();
  }
}

(async () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'workov-pet-test-'));
  process.env.WORKOV_HOME = path.join(home, 'data');
  try {
    await petTest(home);
    console.log('PASS Tauri pet settings, local commands, memory and lifecycle');
    await speechTest(home);
    console.log('PASS speech worker startup, typed audio IPC and shutdown');
  } finally { fs.rmSync(home, { recursive: true, force: true }); }
})().catch(error => { console.error(error); process.exitCode = 1; });
