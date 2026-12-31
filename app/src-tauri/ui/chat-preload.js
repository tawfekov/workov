// Adapt Workov's bundled renderer to Tauri. The phone page has its own restricted bridge.
(() => {
  const methods = [
    'say', 'answer', 'interrupt', 'discard', 'sendNow', 'setModel', 'setPermissionMode',
    'pickFolder', 'pickFiles', 'newChat', 'sessions', 'resume', 'renameSession', 'deleteSession',
    'state', 'openDashboard', 'claude', 'claudeLogin', 'claudeLoginCode', 'accounts', 'accountSave',
    'accountSwitch', 'accountRemove', 'saveClip', 'stopTask', 'taskOutput', 'background', 'folders',
    'setFolder', 'context', 'usage', 'rewind', 'thinking', 'mcpToggle', 'files', 'openPath', 'forgetRecent',
  ];
  const invoke = (name, args) => window.workov.invoke('chat:' + name, args);
  const api = {};
  for (const name of methods) api[name] = args => invoke(name, args);
  // WebKit supplies File objects for pasted images. chat.js copies them via saveClip.
  api.pathOf = () => '';
  let receive = () => {};
  const prefs = new URLSearchParams(location.search);
  const embedded = prefs.get('host') === 'desktop' || prefs.get('embedded') === '1';
  api.on = callback => {
    receive = callback;
    window.workov.listen((event, payload) => {
      if (event !== 'theme' || embedded) receive(event, payload);
    });
    if (embedded) invoke('currentTheme').then(value => { if (value) receive('theme', value); });
  };
  api.replay = async () => {
    for (const [event, data] of await invoke('replay')) receive(event, data);
  };
  window.fleetChat = Object.freeze(api);
})();
