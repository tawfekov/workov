// Local, packaged pages only. Events are addressed to individual WebViews.
(() => {
  const handlers = new Set();
  window.workov = Object.freeze({
    invoke: (method, args = null) => window.__TAURI__.core.invoke('desktop', {method, args}),
    listen(fn) {
      handlers.add(fn);
      return () => handlers.delete(fn);
    },
    dispatch(event, payload) {
      for (const fn of handlers) fn(event, payload);
    }
  });
})();
