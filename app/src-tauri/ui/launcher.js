const setup = document.querySelector('#setup');
setup.onclick = () => window.__TAURI__.core.invoke('desktop', {method:'setup:openWindow',args:null});
const retry = document.querySelector('button');
const title = document.querySelector('h1');
const message = document.querySelector('#message');

async function connect() {
  setup.hidden = retry.hidden = true;
  title.textContent = 'Connecting to your hub';
  message.textContent = 'Checking the local dashboard…';
  try {
    await window.__TAURI__.core.invoke('connect');
  } catch (error) {
    title.textContent = 'Couldn’t open Workov';
    message.textContent = typeof error === 'string' ? error : 'Reopen the desktop preview and try again.';
    setup.hidden = retry.hidden = false;
    retry.focus();
  }
}

retry.addEventListener('click', connect);
connect();
