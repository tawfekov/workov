'use strict';
// Trusted sidecar adapter. The WebViews send action names, never page scripts or model paths.
const path = require('node:path');
const { fork } = require('node:child_process');
const { createPet } = require('../../pet');
const { WHERE } = require('../../pet/actions');

function createPetService(ctx) {
  let stopped = false;
  let windows = Promise.resolve();
  function windowAction(action, args = null) {
    // Keep rapid hide / show changes in order, even while the first WebView loads.
    windows = windows.catch(() => {}).then(() => !stopped && ctx.native('pet:' + action, args));
    windows.catch(() => ctx.emit('pet-settings', 'error', 'Could not open the pet window.'));
  }
  const desktop = {
    show: ({ at, onTop, name }) => windowAction('show', { at, onTop, name }),
    hide: () => windowAction('hide'),
    top: value => windowAction('top', value),
    settings: tab => windowAction('settings', { tab }),
    emit(target, event, data) {
      if (stopped) return;
      if (event === 'audio') {
        const a = data.samples;
        data = { ...data, samples: Buffer.from(a.buffer, a.byteOffset, a.byteLength).toString('base64') };
      }
      ctx.emit(target, event, data ?? null);
    },
    speech(models) {
      const child = fork(require.resolve('../../pet/speech-worker'), [models], {
        serialization: 'advanced', stdio: ['ignore', 'ignore', 'ignore', 'ipc'], windowsHide: true,
      });
      child.postMessage = message => { if (child.connected) child.send(message, () => {}); };
      child.once('error', () => desktop.emit('pet', 'error', ['Speech unavailable', 'Check the speech models in Pet settings.']));
      return child;
    },
    where: () => ctx.native('pet:drive', { script: WHERE, port: ctx.port, visible: true }).catch(() => ''),
    drive: (script, front) => ctx.native('pet:drive', { script, front, port: ctx.port }),
  };
  const pet = createPet({
    desktop,
    home: ctx.home,
    dataDir: ctx.dataDir,
    modelsDir: path.join(require('../../workov-home').resolve({ home: ctx.home }).root, 'pet-models'),
    cfgOf: () => ctx.prefs.pet,
    saveCfg: cfg => { ctx.prefs.pet = cfg; ctx.save(); },
    sdk: () => import('@anthropic-ai/claude-agent-sdk'),
    get: path => ctx.get(path),
    act: (name, args) => ctx.act(name, args),
    showMain: () => ctx.native('dashboard', {}).catch(() => {}),
    chat: async text => {
      await ctx.native('chat', {});
      await ctx.chat.call('chat:say', { text });
    },
    addProject: () => ctx.setup.call('setup:addProject', null).catch(() => {}),
  });
  return {
    async call(method, args) {
      if (stopped || !method.startsWith('pet:')) throw new Error('Unsupported pet action.');
      const key = method.slice(4);
      if (key === 'state') return pet.cfg();
      if (key === 'toggle') pet.change({ enabled: typeof args === 'boolean' ? args : !pet.cfg().enabled });
      else if (key === 'mainHidden') pet.mainHidden();
      else if (key === 'mainShown') pet.mainShown();
      else {
        if (key === 'audio' || key === 'raw') {
          if (typeof args !== 'string' || args.length > 85336) throw new Error('Invalid audio block.');
          const raw = Buffer.from(args, 'base64');
          if (raw.length % 4 || raw.length > 64000) throw new Error('Invalid audio block.');
          args = new Float32Array(raw.buffer, raw.byteOffset, raw.length / 4);
        }
        const result = await desktop.dispatch(key, args);
        if (!['change', 'settings'].includes(key)) return result ?? null;
      }
      await windows;
      return pet.cfg();
    },
    stop() {
      if (stopped) return;
      stopped = true;
      pet.stop();
    },
  };
}

module.exports = createPetService;
