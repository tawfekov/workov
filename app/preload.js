// Gives the chat page a small, fixed set of calls. Nothing else of Node or Electron reaches the page.
'use strict';
const { contextBridge, ipcRenderer, webUtils } = require('electron');

const calls = ['say', 'answer', 'interrupt', 'discard', 'sendNow', 'setModel', 'setPermissionMode', 'pickFolder', 'pickFiles', 'newChat', 'replay', 'sessions', 'resume', 'renameSession', 'deleteSession', 'state', 'openDashboard', 'claude', 'claudeLogin', 'claudeLoginCode', 'accounts', 'accountSave', 'accountSwitch', 'accountRemove', 'saveClip', 'stopTask', 'taskOutput', 'background', 'folders', 'setFolder', 'context', 'usage', 'rewind', 'thinking', 'mcpToggle', 'files', 'openPath', 'forgetRecent'];
const api = {};
for (const c of calls) api[c] = (a) => ipcRenderer.invoke('chat:' + c, a);
api.pathOf = (file) => webUtils.getPathForFile(file);
api.on = (cb) => { ipcRenderer.on('chat:event', (_e, kind, data) => cb(kind, data)); };
contextBridge.exposeInMainWorld('fleetChat', api);
