// Preload of the dashboard window. It tells the page it is inside the desktop app (which shows the Chat tab) and lets the
// page place or hide the chat view. main.js only honours these calls from the dashboard page on 127.0.0.1.
'use strict';
const { contextBridge, ipcRenderer } = require('electron');
// the start screen's calls (main.js answers them only for start.html in this window)
const setupApi = {}; for (const c of ['checks', 'claudeLogin', 'googleLogin', 'googleSkip', 'codexLogin', 'codexSkip', 'pickFleet', 'addProject', 'open', 'testNotification', 'launch']) setupApi[c] = (a) => ipcRenderer.invoke('setup:' + c, a);
if (/\/start\.html/.test(location.pathname)) contextBridge.exposeInMainWorld('fleetSetup', setupApi);
contextBridge.exposeInMainWorld('fleetShell', {
  chatShow: (rect) => ipcRenderer.invoke('shell:chatShow', rect),
  chatHide: () => ipcRenderer.invoke('shell:chatHide'),
  openProcesses: () => ipcRenderer.invoke('shell:openProcesses'),
  addProject: () => ipcRenderer.invoke('shell:addProject'),
  petSettings: () => ipcRenderer.invoke('shell:petSettings'),
  quitAll: () => ipcRenderer.invoke('shell:quitAll'), // asks first
  chatSnapshot: () => ipcRenderer.invoke('shell:chatSnapshot'),
  chatTheme: (s) => ipcRenderer.invoke('shell:chatTheme', s),
  chatFolder: (p) => ipcRenderer.invoke('shell:chatFolder', p),
  chatActive: (who) => ipcRenderer.invoke('shell:chatActive', who),
  chatAttach: (t) => ipcRenderer.invoke('shell:chatAttach', t),
  // the Chat page: any folder on disk (native dialog, desktop window only) and the recent-folders list
  chatPickFolder: () => ipcRenderer.invoke('shell:chatPickFolder'),
  chatForgetRecent: (p) => ipcRenderer.invoke('shell:chatForgetRecent', p),
});
