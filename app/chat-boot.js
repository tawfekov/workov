// Older installations and dashboards can still send the previous theme ID.
function chatThemeId(id) {
  if (id === 'tmzm') return 'workov';
  return ['andon', 'cyberpunk', 'workov'].includes(id) ? id : null;
}

// Sets the saved theme and light/dark mode before the first paint, so the window never flashes the wrong colours.
(function () {
  var r = document.documentElement, theme = 'workov', mode = '';
  var q = new URLSearchParams(location.search);
  window.APP_NAME = /^[^<>&"']{1,40}$/.test(q.get('name') || '') ? q.get('name') : 'Workov';
  if (q.get('web') === '1') document.write('<script src="chat-web.js"><\/script>');
  if (q.get('embedded') === '1') {
    r.classList.add('embedded');
    // Only the dashboard controls the embedded theme. Leave standalone preferences alone.
    theme = chatThemeId(q.get('theme'));
    if (theme) {
      mode = q.get('mode') === 'light' ? 'light' : 'dark';
      if (/^#[0-9a-f]{3,8}$/i.test(q.get('bg') || '')) r.style.setProperty('--bg', q.get('bg'));
    } else {
      theme = 'andon';
      r.classList.add('pending'); setTimeout(function () { r.classList.remove('pending'); }, 800);
    }
  } else {
    try {
      var saved = localStorage.getItem('chat.theme');
      var current = chatThemeId(saved);
      theme = current || theme;
      mode = localStorage.getItem('chat.mode');
      if (current && current !== saved) localStorage.setItem('chat.theme', current);
    } catch (e) { /* private or read-only storage */ }
  }
  if (mode !== 'dark' && mode !== 'light') mode = window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  r.setAttribute('data-theme', theme); r.setAttribute('data-mode', mode);
})();
