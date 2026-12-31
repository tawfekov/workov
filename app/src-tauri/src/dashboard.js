// Runs in the verified top-level dashboard. Native privileges live in Rust.
(() => {
  if (window !== window.top || location.pathname !== '/') return;
  const invoke = (method, args = null) => window.__TAURI__.core.invoke('shell', {method, args});
  const shell = {};
  for (const name of ['openProcesses','addProject','petSettings','quitAll','chatTheme',
    'chatFolder','chatActive','chatAttach','chatPickFolder','chatForgetRecent']) {
    shell[name] = arg => invoke(name, arg).catch(() => null);
  }
  shell.chatSnapshot = async () => null;
  shell.chatHide = shell.chatShow = () => schedule();
  window.fleetShell = Object.freeze(shell);

  // The existing dashboard lays out Electron <webview> placeholders. Put a
  // separate, bundled Tauri WebView over the corresponding visible rectangle.
  let previous = '', scheduled = false, busy = false;
  function schedule() {
    if (scheduled || busy) return;
    scheduled = true;
    requestAnimationFrame(place);
  }
  function rectangle() {
    const chat = document.querySelector('#tab-chat.active');
    const host = chat || document.querySelector('#wsx-chat-host');
    if (!host) return null;
    const rect = host.getBoundingClientRect();
    let x = Math.max(0, rect.left), y = Math.max(0, rect.top);
    let width = Math.min(innerWidth, rect.right) - x, height = Math.min(innerHeight, rect.bottom) - y;
    if (width < 80 || height < 80) return null;
    for (const overlay of document.querySelectorAll('dialog[open], #system-panel, #views-more, .drawer-panel, [role=dialog], .wsx-shield, [role=menu]')) {
      if (host.contains(overlay) || overlay.hidden || getComputedStyle(overlay).visibility === 'hidden') continue;
      const r = overlay.getBoundingClientRect();
      if (r.width && r.height && r.right > x && r.bottom > y && r.top < y+height && r.left < x+width) return null;
    }
    return {x,y,width,height,workspace:!chat};
  }
  async function place() {
    scheduled = false;
    const bounds = rectangle(), state = JSON.stringify(bounds);
    if (state === previous) return;
    previous = state;
    busy = true;
    try {
      await invoke('layout', bounds);
      if (bounds?.workspace) {
        const node = document.querySelector('#wsx-chat-webview');
        if (node) node.dispatchEvent(new Event('dom-ready'));
      }
    } catch {
      if (bounds) document.querySelector('#chat-webview')?.dispatchEvent(new Event('did-fail-load'));
    } finally { busy = false; schedule(); }
  }
  document.addEventListener('DOMContentLoaded', () => {
    const sheet = document.querySelector('#system-panel .sheet');
    if (sheet) {
      // Share the dashboard's themed controls, including hover and focus states.
      const actions = document.createElement('div');
      actions.className = 'sys-actions';
      actions.setAttribute('role', 'group');
      actions.setAttribute('aria-label', 'Desktop actions');
      actions.style.gridTemplateColumns = 'minmax(0, 1fr)';
      actions.style.margin = '8px 0 0';
      for (const [label, method] of [
        ['Setup & checks', 'setup'],
        ['Open chat in a new window', 'chat'],
        ['About Workov', 'about'],
      ]) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn';
        btn.dataset.desktopAction = method;
        btn.textContent = label;
        btn.addEventListener('click', () => invoke(method));
        actions.append(btn);
      }
      sheet.insertBefore(actions, sheet.querySelector('#sys-quit'));
    }
    new MutationObserver(schedule).observe(document.body, {
      attributes:true, attributeFilter:['class','style','hidden','open'], childList:true, subtree:true
    });
    const resize = new ResizeObserver(schedule);
    for (const host of document.querySelectorAll('#tab-chat,#wsx-chat-host')) resize.observe(host);
    addEventListener('scroll', schedule, true);
    addEventListener('resize', schedule);
    schedule();
  });
})();
