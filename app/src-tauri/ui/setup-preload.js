// Expose just the existing renderer's API on each local Tauri page. The native
// host independently checks the window label and allowed command names.
(() => {
  'use strict';
  const invoke = (method, args) => window.workov.invoke(method, args);
  switch (location.pathname.split('/').pop()) {
    case 'start.html': {
      const setup = {};
      for (const name of ['checks', 'claudeLogin', 'googleLogin', 'googleSkip', 'codexLogin', 'codexSkip',
        'pickFleet', 'addProject', 'open', 'testNotification', 'launch']) {
        setup[name] = async arg => {
          try { return await invoke('setup:' + name, arg); }
          catch {
            const message = document.getElementById('msg');
            if (message) message.textContent = 'Could not complete the setup request. Please try again.';
            return name === 'checks' ? null : { ok: false };
          }
        };
      }
      window.fleetSetup = Object.freeze(setup);
      document.addEventListener('DOMContentLoaded', () => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn';
        button.textContent = 'Choose hub…';
        button.onclick = () => setup.pickFleet();
        document.getElementById('recheck').after(button);
      });
      break;
    }
    case 'processes.html':
      window.fleetProcesses = Object.freeze({
        list: () => invoke('proc:list'),
        stop: (pid, start) => invoke('proc:stop', { pid, start })
      });
      break;
    case 'about.html':
      window.fleetAbout = Object.freeze({ version: () => invoke('about:version') });
      break;
  }
})();
