'use strict';
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('petApi', { send: (k, d) => ipcRenderer.send('pet', String(k), d), on: (f) => ipcRenderer.on('pet', (_e, k, d) => f(k, d)) });
