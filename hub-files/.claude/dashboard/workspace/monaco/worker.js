/* Monaco web worker loader: same-origin file (the dashboard allows workers from 'self' only in the workspace page). */
self.MonacoEnvironment = { baseUrl: new URL('./', self.location.href).href };
importScripts(new URL('./vs/base/worker/workerMain.js', self.location.href).href);
