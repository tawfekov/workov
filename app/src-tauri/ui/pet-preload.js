// Adapt the shared pet renderer to named, per-window Tauri commands.
(() => {
  const { invoke, listen } = window.workov;
  const floating = location.pathname.endsWith('/pet.html');
  let notify;
  let asleep = false;
  let moving = false;
  let disposed = false;
  const fail = () => notify?.('error', ['Desktop pet unavailable', 'Reopen the pet from the tray.']);
  listen((event, value) => {
    if (event === 'audio') {
      const bytes = Uint8Array.from(atob(value.samples), c => c.charCodeAt(0));
      value = { ...value, samples: new Float32Array(bytes.buffer) };
    }
    if (event === 'mode') asleep = value === 'asleep';
    notify?.(event, value);
  });

  // Poll the cursor only in the click-through overlay. A normal window receives
  // its own mouse events. Schedule after the previous invocation has resolved.
  async function cursor() {
    if (disposed) return;
    try {
      notify('cursor', await invoke('pet:window:cursor'));
    } catch { return; }
    setTimeout(cursor, asleep ? 120 : 60);
  }

  async function ready() {
    const [state, layout] = await Promise.all([invoke('pet:ready'), invoke('pet:window:layout')]);
    notify('start', { ...state, ...layout, dark: matchMedia('(prefers-color-scheme: dark)').matches });
    notify('mode', state.mode);
    asleep = state.mode === 'asleep';
    if (layout.overlay) cursor();
  }

  window.petApi = Object.freeze({
    on(fn) {
      notify = fn;
      if (floating) ready().catch(fail);
    },
    send(key, value) {
      if (key === 'area') {
        if (moving) return;
        moving = true;
        invoke('pet:window:area', value).then(area => notify('origin', area))
          .catch(fail).finally(() => { moving = false; });
        return;
      }
      if (key === 'audio' || key === 'raw') {
        if (!(value instanceof Float32Array) || value.length > 16000) return;
        value = btoa(String.fromCharCode(...new Uint8Array(value.buffer, value.byteOffset, value.byteLength)));
      }
      const prefix = ['focus', 'solid'].includes(key) ? 'pet:window:' : 'pet:';
      invoke(prefix + key, value ?? null).catch(fail);
    },
  });
  window.addEventListener('pagehide', () => {
    disposed = true;
    if (!floating) invoke('pet:settingsClosed').catch(() => {});
  });
})();
