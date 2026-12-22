/* Workspace app: explorer, Monaco editor, blame, source control, commit graph, terminal.
   Runs inside the dashboard's Workspace tab as a same-origin iframe (own CSP: scripts and workers from 'self' only).
   All server text goes into the page with textContent; nothing from a file or from git is ever parsed as HTML. */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';
  var $ = function (s, r) { return (r || document).querySelector(s); };
  function el(tag, cls, text, parent) { var n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; if (parent) parent.append(n); return n; }
  function svgEl(tag, attrs, parent) { var n = document.createElementNS(NS, tag); for (var k in attrs) n.setAttribute(k, attrs[k]); if (parent) parent.append(n); return n; }
  function store(k, v) { try { if (v === undefined) return localStorage.getItem('wvws.' + k); if (v === null) localStorage.removeItem('wvws.' + k); else localStorage.setItem('wvws.' + k, v); } catch (e) { return null; } }
  var inFrame = window.parent !== window, P = inFrame ? window.parent : null;

  // ---------------------------------------------------------------- theme: copy the dashboard's tokens into this document
  var TOKENS = ['bg', 'surface-1', 'surface-2', 'surface-3', 'line', 'line-strong', 'text', 'text-2', 'text-3', 'lamp-run', 'lamp-attn', 'lamp-stop', 'lamp-info', 'lamp-off', 'readout-bg', 'btn-primary-bg', 'btn-primary-text', 'text-on-lamp', 'focus', 'shadow-float', 'font-ui', 'font-mono', 'font-display', 'r-control', 'purple'];
  var mode = 'dark';
  var themeSig = '';
  function syncTheme() {
    if (!P) return;
    try {
      var root = P.document.documentElement, cs = P.getComputedStyle(root), vals = TOKENS.map(function (k) { return cs.getPropertyValue('--' + k).trim(); }), sig = vals.join('|');
      if (sig === themeSig) return;   // nothing changed (this runs every 4 s): no style writes, no Monaco / terminal theme re-apply, so nothing repaints
      themeSig = sig;
      TOKENS.forEach(function (k, i) { if (vals[i]) document.documentElement.style.setProperty('--' + k, vals[i]); });
      var bg = hex(cs.getPropertyValue('--bg').trim() || '#000', '#000000'), lum = (parseInt(bg.slice(1, 3), 16) * 299 + parseInt(bg.slice(3, 5), 16) * 587 + parseInt(bg.slice(5, 7), 16) * 114) / 1000; mode = lum > 140 ? 'light' : 'dark';
      document.documentElement.style.colorScheme = mode;
      if (window.monaco) applyMonacoTheme();
      applyTermTheme();
    } catch (e) { /* cross-origin: keep defaults */ }
  }
  var cvs = document.createElement('canvas').getContext('2d');
  function hex(v, fb) { try { cvs.fillStyle = '#000'; cvs.fillStyle = v; var c = cvs.fillStyle; if (c[0] === '#') return c.length === 4 ? '#' + c[1] + c[1] + c[2] + c[2] + c[3] + c[3] : c; var m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(c); return m ? '#' + [m[1], m[2], m[3]].map(function (x) { return ('0' + (+x).toString(16)).slice(-2); }).join('') : fb; } catch (e) { return fb; } }
  function tk(name, fb) { var v = getComputedStyle(document.documentElement).getPropertyValue('--' + name).trim(); return v ? hex(v, fb) : fb; }
  function applyMonacoTheme() {
    var dark = mode === 'dark';
    monaco.editor.defineTheme('wv', {
      base: dark ? 'vs-dark' : 'vs', inherit: true, rules: [],
      colors: {
        'editor.background': tk('bg', dark ? '#111111' : '#ffffff'), 'editor.foreground': tk('text', dark ? '#eeeeee' : '#222222'),
        'editorLineNumber.foreground': tk('text-3', '#888888'), 'editorLineNumber.activeForeground': tk('text', '#dddddd'),
        'editor.lineHighlightBackground': tk('surface-2', '#222222'), 'editorGutter.background': tk('bg', '#111111'),
        'editorWidget.background': tk('surface-1', '#1a1a1a'), 'editorWidget.border': tk('line-strong', '#555555'),
        'editorSuggestWidget.background': tk('surface-1', '#1a1a1a'), 'input.background': tk('bg', '#111111'),
        'scrollbarSlider.background': tk('line-strong', '#555555'), 'scrollbarSlider.hoverBackground': tk('text-3', '#888888'), 'scrollbarSlider.activeBackground': tk('btn-primary-bg', '#c9a14a'), 'minimap.background': tk('bg', '#111111'),
        'diffEditor.insertedLineBackground': tk('lamp-run', '#2a6a35') + '22', 'diffEditor.removedLineBackground': tk('lamp-stop', '#a04a3a') + '22',
        'diffEditor.insertedTextBackground': tk('lamp-run', '#2a6a35') + '55', 'diffEditor.removedTextBackground': tk('lamp-stop', '#a04a3a') + '55'
      }
    });
    monaco.editor.setTheme('wv');
  }
  function termTheme() {
    var dk = mode === 'dark';
    return {
      background: tk('bg', dk ? '#111111' : '#ffffff'), foreground: tk('text', dk ? '#cccccc' : '#222222'), cursor: tk('btn-primary-bg', '#c9a14a'), cursorAccent: tk('bg', '#111111'), selectionBackground: tk('line-strong', '#555555') + '99',
      black: dk ? '#2b2b2b' : '#1f1f1f', red: tk('lamp-stop', '#cd3131'), green: tk('lamp-run', '#0dbc79'), yellow: tk('lamp-attn', '#e5e510'), blue: tk('lamp-info', '#2472c8'), magenta: dk ? '#bc3fbc' : '#a626a4', cyan: dk ? '#11a8cd' : '#0e7c86', white: dk ? '#e5e5e5' : '#6b6b6b',
      brightBlack: dk ? '#7f7f7f' : '#555555', brightRed: dk ? '#f14c4c' : '#cd3131', brightGreen: dk ? '#23d18b' : '#14a06a', brightYellow: dk ? '#f5f543' : '#b58900', brightBlue: dk ? '#3b8eea' : '#2472c8', brightMagenta: dk ? '#d670d6' : '#bc05bc', brightCyan: dk ? '#29b8db' : '#0598bc', brightWhite: dk ? '#ffffff' : '#111111'
    };
  }

  // sprite icons come from the dashboard so there is one icon set
  (function icons() {
    var sprite = document.createElementNS(NS, 'svg'); sprite.setAttribute('width', '0'); sprite.setAttribute('height', '0'); sprite.style.position = 'absolute'; sprite.setAttribute('aria-hidden', 'true');
    try { P.document.querySelectorAll('symbol[id^="zi-"]').forEach(function (s) { var c = document.createElementNS(NS, 'symbol'); c.id = s.id; c.setAttribute('viewBox', s.getAttribute('viewBox') || '0 0 16 16'); c.innerHTML = s.innerHTML; sprite.append(c); }); } catch (e) { /* standalone */ }
    [['zi-trash', 'M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5M7 7v4M9 7v4'], ['zi-edit', 'M3 13l.5-2.5 7-7 2 2-7 7zM9.5 4.5l2 2'], ['zi-undo', 'M5 3.5 2.5 6 5 8.5M2.5 6H9a3.5 3.5 0 0 1 0 7H6'], ['zi-branch', 'M5 3v7.5M5 10.5a1.8 1.8 0 1 0 0 .01M11 5.5a1.8 1.8 0 1 0 0 .01M11 7.3c0 2-2 3-6 3.2']].forEach(function (d) {
      if (sprite.querySelector('#' + d[0])) return; var c = document.createElementNS(NS, 'symbol'); c.id = d[0]; c.setAttribute('viewBox', '0 0 16 16'); var pa = document.createElementNS(NS, 'path'); pa.setAttribute('d', d[1]); c.append(pa); sprite.append(c);
    });
    document.body.prepend(sprite);
  })();
  function ic(name, cls) { var s = document.createElementNS(NS, 'svg'); s.setAttribute('class', 'i' + (cls ? ' ' + cls : '')); s.setAttribute('aria-hidden', 'true'); var u = document.createElementNS(NS, 'use'); u.setAttribute('href', '#zi-' + name); s.append(u); return s; }
  function btn(cls, label, iconName, text, onclick) { var b = el('button', cls); b.type = 'button'; if (label) { b.setAttribute('aria-label', label); b.title = label; } if (iconName) b.append(ic(iconName)); if (text) b.append(document.createTextNode(text)); if (onclick) b.addEventListener('click', onclick); return b; }

  // ---------------------------------------------------------------- state and api
  var S = { project: '', wt: '', sub: '', projects: [], ticketsDirs: {}, status: null, tabs: [], active: -1, pane: 'exp', expanded: new Set(), tree: {}, treeErrs: {}, blame: store('blame') !== '0', wtinfo: null, panelTab: 'term', graph: null, split: false, busy: 0 };
  var editor = null, editor2 = null, diffEd = null, dirtyBlock = false;

  function tok() { try { return localStorage.getItem('worker_fleet_token') || ''; } catch (e) { return ''; } }
  async function api(route, o) {
    o = o || {};
    var init = { method: 'GET', headers: {} }, t = tok(); if (t) init.headers.Authorization = 'Bearer ' + t;
    var url = '/api/ws/' + route;
    if (o.body) { init.method = 'POST'; init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(Object.assign({ project: S.project, wt: S.wt }, o.body)); }
    else url += '?' + new URLSearchParams(Object.assign({ project: S.project, wt: S.wt }, o.params || {}));
    var r = await fetch(url, init), j = {};
    try { j = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok) {
      if (r.status === 401 && P) P.postMessage({ type: 'ws-need-auth' }, location.origin);
      var err = new Error(r.status === 401 ? 'Sign in with your dashboard token first (the Sign in button of the dashboard).' : (j.error || 'Error ' + r.status)); err.status = r.status; throw err;
    }
    return j;
  }
  function toast(msg, bad) { var s = $('#status'), t = el('span', '', msg); if (bad) t.style.fontWeight = '700'; s.prepend(t); setTimeout(function () { t.remove(); }, 6000); }
  function fail(e) { toast(e && e.message || String(e), true); }
  var BASE = (location.pathname.replace(/index\.html$/, ''));
  function plural(n, w) { return n + ' ' + w + (n === 1 ? '' : 's'); }

  // ---------------------------------------------------------------- in-page dialog (alert/confirm/prompt do not exist in the desktop app)
  // ask({title, lines[], list[], input:{value,placeholder}, check:'text', confirm, cancel, danger}) -> Promise: true / the typed text, or null when cancelled
  function ask(o) {
    return new Promise(function (resolve) {
      var prev = document.activeElement, back = el('div', 'dlg-back', null, document.body), box = el('div', 'dlg', null, back);
      box.setAttribute('role', 'alertdialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-labelledby', 'dlg-t'); box.setAttribute('aria-describedby', 'dlg-b');
      var h = el('h2', '', o.title, box); h.id = 'dlg-t'; var b = el('div', 'dlg-b', null, box); b.id = 'dlg-b';
      (o.lines || []).forEach(function (t) { el('p', '', t, b); });
      if (o.list && o.list.length) { var ul = el('ul', 'dlg-l', null, b); o.list.slice(0, 8).forEach(function (t) { el('li', '', t, ul); }); if (o.list.length > 8) el('li', 'more', 'and ' + (o.list.length - 8) + ' more', ul); }
      var inp = null, chk = null;
      if (o.input) { inp = el('input', 'dlg-in', null, b); inp.type = 'text'; inp.value = o.input.value || ''; inp.placeholder = o.input.placeholder || ''; inp.setAttribute('aria-label', o.input.label || o.title); inp.autocomplete = 'off'; inp.spellcheck = false; }
      if (o.check) { var lb = el('label', 'dlg-ck', null, b); chk = el('input', '', null, lb); chk.type = 'checkbox'; el('span', '', o.check, lb); }
      var f = el('div', 'dlg-f', null, box), no = el('button', 'btn', o.cancel || 'Cancel', f), yes = el('button', 'btn ' + (o.danger ? 'danger' : 'pri'), o.confirm || 'OK', f); no.type = 'button'; yes.type = 'button';
      function sync() { yes.disabled = !!(chk && !chk.checked); }
      function done(v) { document.removeEventListener('keydown', key, true); back.remove(); try { if (prev && prev.focus) prev.focus(); } catch (e) { /* gone */ } resolve(v); }
      function go() { if (yes.disabled) return; done(inp ? inp.value : true); }
      function key(e) {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); done(null); }
        else if (e.key === 'Tab') { var f2 = [].slice.call(box.querySelectorAll('input,button')).filter(function (x) { return !x.disabled; }); if (!f2.length) return; var i = f2.indexOf(document.activeElement); e.preventDefault(); f2[(i + (e.shiftKey ? -1 : 1) + f2.length) % f2.length].focus(); }
        else if (e.key === 'Enter' && document.activeElement !== no && document.activeElement !== chk) { e.preventDefault(); e.stopPropagation(); go(); }
      }
      document.addEventListener('keydown', key, true);
      no.addEventListener('click', function () { done(null); }); yes.addEventListener('click', go);
      back.addEventListener('mousedown', function (e) { if (e.target === back) done(null); });
      if (chk) chk.addEventListener('change', sync); sync();
      (inp || (o.danger ? no : yes)).focus(); if (inp) inp.select();
    });
  }

  // ---------------------------------------------------------------- pop-up helper
  var popEl = $('#pop');
  function closePop() { var a = popEl._for; popEl.hidden = true; popEl.replaceChildren(); popEl.className = 'pop'; popEl._for = null; if (a && a.setAttribute) a.setAttribute('aria-expanded', 'false'); }
  function openPop(anchor, build, wide) {
    if (!popEl.hidden && popEl._for === anchor) { closePop(); return; }   // the same button again closes it
    closePop(); popEl.hidden = false; popEl._for = anchor; anchor.setAttribute('aria-haspopup', 'true'); anchor.setAttribute('aria-expanded', 'true'); build(popEl);
    var r = anchor.getBoundingClientRect(); popEl.style.left = Math.max(8, Math.min(r.left, innerWidth - popEl.offsetWidth - 8)) + 'px';
    var top = r.bottom + 4; if (top + popEl.offsetHeight > innerHeight - 8) top = Math.max(8, r.top - popEl.offsetHeight - 4); popEl.style.top = top + 'px';
  }
  popEl.addEventListener('keydown', function (e) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return; var it = [].slice.call(popEl.querySelectorAll('.opt:not([disabled])')); if (!it.length) return;
    var i = it.indexOf(document.activeElement); if (e.target.tagName === 'INPUT' && !(e.key === 'ArrowDown' && e.target.matches('.psearch'))) return;
    e.preventDefault(); i = i < 0 ? (e.key === 'ArrowDown' ? 0 : it.length - 1) : (i + (e.key === 'ArrowDown' ? 1 : -1) + it.length) % it.length; it[i].focus();
  });
  // a right-click menu: items are [label, icon, fn, hint]
  function openCtx(ev, items) {
    ev.preventDefault(); closePop(); popEl.hidden = false; popEl._for = null; popEl.classList.add('ctx-pop');
    items.forEach(function (it) { var b = el('button', 'opt', null, popEl); b.type = 'button'; b.append(ic(it[1]), el('span', '', it[0])); if (it[3]) el('small', '', it[3], b); b.addEventListener('click', function () { closePop(); it[2](); }); });
    var w = popEl.offsetWidth, h = popEl.offsetHeight; popEl.style.left = Math.max(8, Math.min(ev.clientX, innerWidth - w - 8)) + 'px'; popEl.style.top = Math.max(8, Math.min(ev.clientY, innerHeight - h - 8)) + 'px';
    var f = popEl.querySelector('.opt'); if (f) f.focus();
  }
  document.addEventListener('click', function (e) { if (!popEl.hidden && e.composedPath().indexOf(popEl) < 0 && !e.target.closest('[data-pop]')) closePop(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !popEl.hidden) { var a = popEl._for; closePop(); if (a && a.focus) a.focus(); } });
  window.addEventListener('blur', function () { closePop(); });   // focus moved to the chat or another window
  document.addEventListener('visibilitychange', function () { if (document.hidden) closePop(); });

  // ---------------------------------------------------------------- project switcher
  function curProject() { return S.projects.find(function (p) { return p.name === S.project; }); }
  function rootPath() { var p = curProject(); if (!p) return ''; var sep = p.root.indexOf('\\') >= 0 ? '\\' : '/', b = S.wt ? p.ticketsDir + sep + S.wt : p.root; return S.sub ? b + sep + S.sub.split('/').join(sep) : b; }
  function setRoot(project, wt, quiet, sub) {
    if (S.tabs.some(function (t) { return t.dirty; }) && !confirm('Some files have unsaved changes. Switch anyway?')) return false;
    S.tabs.slice().forEach(function (t) { disposeTab(t); }); S.tabs = []; S.active = -1; if (editor) editor.setModel(null); showSurface('none');
    S.project = project; S.wt = wt || ''; S.sub = sub || ''; S.tree = {}; S.treeErrs = {}; S.expanded = new Set(); S.status = null; S.wtinfo = null; S.graph = null;
    store('project', project); store('wt', S.wt); store('sub', S.sub);
    renderAll(); loadTree(S.sub); loadStatus(); loadWtInfo(); if (S.panelTab === 'graph') loadGraph(); if (S.panelTab === 'term') switchTerminals();
    if (P && !quiet) P.postMessage({ type: 'ws-root', project: S.project, wt: S.wt, sub: S.sub, path: rootPath() }, location.origin);
    return true;
  }
  function applyProjects(rows) { S.projects = rows.map(function (p) { p.ticketsDir = p.ticketsDir || (p.root.replace(/[\\/]+$/, '') + '-tickets'); return p; }); }
  function openSwitcher(anchor) {
    openPop(anchor, function (pop) {
      pop.classList.add('sw-pop');
      var view = el('div', '', null, pop);
      function projectsView() {
        view.replaceChildren();
        var q = el('input', 'psearch', null, view); q.type = 'search'; q.placeholder = 'Search projects…'; q.setAttribute('aria-label', 'Search projects');
        var list = el('div', 'sw-list', null, view);
        function folders(p, path, host, depth) {
          var key = p.name + '|' + path, cache = folders.c = folders.c || {};
          function paint(rows) {
            host.replaceChildren(); var dirs = rows.filter(function (e) { return e.dir && !e.ign; });
            if (!dirs.length) { var n = el('div', 'note sw-n', 'No subfolders.', host); n.style.paddingLeft = (34 + depth * 16) + 'px'; return; }
            dirs.forEach(function (e) {
              var rel = path ? path + '/' + e.name : e.name, row = el('div', 'sw-row' + (p.name === S.project && !S.wt && S.sub === rel ? ' cur' : ''), null, host); row.style.paddingLeft = (8 + depth * 16) + 'px';
              var x = el('button', 'sw-x', null, row); x.type = 'button'; x.setAttribute('aria-label', 'Show subfolders of ' + rel); x.setAttribute('aria-expanded', 'false'); x.append(ic('chev', 'chev')); x.firstChild.style.transform = 'rotate(-90deg)';
              var b = el('button', 'opt', null, row); b.type = 'button'; b.append(ic('folder'), el('span', '', e.name)); b.title = 'Open ' + rel + ' as the workspace folder';
              var sub = el('div', 'sw-sub', null, host); sub.hidden = true;
              x.addEventListener('click', function () { var open = sub.hidden; sub.hidden = !open; x.setAttribute('aria-expanded', open ? 'true' : 'false'); x.firstChild.style.transform = open ? '' : 'rotate(-90deg)'; if (open && !sub.childNodes.length) folders(p, rel, sub, depth + 1); });
              b.addEventListener('click', function () { closePop(); setRoot(p.name, '', false, rel); });
            });
          }
          if (cache[key]) { paint(cache[key]); return; }
          el('div', 'note sw-n', 'Loading…', host).style.paddingLeft = (34 + depth * 16) + 'px';
          api('tree', { params: { project: p.name, wt: '', path: path } }).then(function (r) { cache[key] = r.entries; paint(r.entries); }).catch(function (e) { host.replaceChildren(); el('div', 'err', e.message, host); });
        }
        function draw() {
          list.replaceChildren(); var f = q.value.trim().toLowerCase(), groups = {};
          S.projects.forEach(function (p) { (groups[p.group || 'Other'] = groups[p.group || 'Other'] || []).push(p); });
          Object.keys(groups).sort(function (a, b) { return (a === 'Other') - (b === 'Other') || (a === 'Folders') - (b === 'Folders') || a.localeCompare(b); }).forEach(function (g) {
            var rows = groups[g].filter(function (p) { return !f || p.name.toLowerCase().indexOf(f) >= 0 || g.toLowerCase().indexOf(f) >= 0; });
            if (!rows.length) return;
            el('div', 'grp', g, list);
            rows.forEach(function (p) {
              var row = el('div', 'sw-row' + (p.name === S.project && !S.wt && !S.sub ? ' cur' : ''), null, list);
              var x = el('button', 'sw-x', null, row); x.type = 'button'; x.setAttribute('aria-label', 'Show folders of ' + p.name); x.setAttribute('aria-expanded', 'false'); x.append(ic('chev', 'chev')); x.firstChild.style.transform = 'rotate(-90deg)';
              var b = el('button', 'opt', null, row); b.type = 'button'; b.append(ic('folder'), el('span', '', p.name)); b.title = 'Open the project folder';
              var sub = el('div', 'sw-sub', null, list); sub.hidden = true;
              x.addEventListener('click', function () { var open = sub.hidden; sub.hidden = !open; x.setAttribute('aria-expanded', open ? 'true' : 'false'); x.firstChild.style.transform = open ? '' : 'rotate(-90deg)'; if (open && !sub.childNodes.length) folders(p, '', sub, 1); });
              b.addEventListener('click', function () { closePop(); setRoot(p.name, '', false, ''); });
            });
          });
          if (!list.childNodes.length) el('div', 'note', 'Nothing matches.', list);
        }
        q.addEventListener('input', draw); draw(); q.focus();
        var of = el('button', 'opt sw-open', null, view); of.type = 'button'; of.append(ic('plus'), el('span', '', 'Open folder…')); of.addEventListener('click', function () { browser(''); });
      }
      function browser(path) {
        view.replaceChildren();
        var h = el('div', 'sw-bh', null, view), back = btn('btn sm', 'Back to projects', '', 'Projects', projectsView); h.append(back); el('span', 'sw-path', 'Loading…', h);
        api('browse', { params: { path: path } }).then(function (r) {
          h.replaceChildren(back); var pa = el('span', 'sw-path', r.path || 'Computer', h); pa.title = r.path || '';
          var l = el('div', 'sw-list', null, view);
          if (r.parent !== null && r.path) { var up = el('button', 'opt', null, l); up.type = 'button'; up.append(ic('chev', 'chev'), el('span', '', '.. (up one level)')); up.firstChild.style.transform = 'rotate(90deg)'; up.addEventListener('click', function () { browser(r.parent); }); }
          r.dirs.forEach(function (d) { var b = el('button', 'opt', null, l); b.type = 'button'; b.append(ic('folder'), el('span', '', d.name)); b.addEventListener('click', function () { browser(d.path); }); });
          if (!r.dirs.length) el('div', 'note', 'No subfolders here.', l);
          var f = el('div', 'sw-foot', null, view);
          if (r.path) {
            var add = el('button', 'btn pri', 'Use this folder', f); add.type = 'button'; add.disabled = !r.canAdd; var msg = el('div', 'sw-msg', r.canAdd ? 'It is added to your allowed folders (see the gear menu to remove it).' : r.why, f);
            add.addEventListener('click', function () { add.disabled = true; api('roots/add', { body: { path: r.path } }).then(function (x) { applyProjects(x.projects); closePop(); if (x.name) setRoot(x.name, '', false, ''); else renderSide(); }).catch(function (e) { msg.textContent = e.message; msg.classList.add('bad'); add.disabled = false; }); });
          } else el('div', 'sw-msg', r.why || '', f);
        }).catch(function (e) { h.replaceChildren(back); el('div', 'err', e.message, view); });
      }
      projectsView();
    });
  }

  // ---------------------------------------------------------------- branch pill and switcher (the project's MAIN folder only)
  function branchOf() {
    if (!S.wtinfo) return null;
    if (S.wt) { var w = (S.wtinfo.worktrees || []).filter(function (x) { return x.name === S.wt; })[0]; return w && w.branch ? w.branch : null; }
    return S.wtinfo.main || null;
  }
  function branchRow(side, p) {
    var bn = branchOf(); if (!bn || !p) return;
    var main = !S.wt && !p.extra, row = el('div', 'brrow', null, side);
    var pill = el(main ? 'button' : 'span', 'brpill' + (main ? '' : ' ro'), null, row); if (main) { pill.type = 'button'; pill.dataset.pop = '1'; pill.setAttribute('aria-haspopup', 'true'); pill.setAttribute('aria-expanded', 'false'); }
    pill.append(ic('branch'), el('span', 'nm', bn)); if (main) pill.append(ic('chev'));
    pill.title = bn + (main ? '\nClick to switch branch' : S.wt ? '\nBranch of this ticket worktree (switch branches in the main folder only)' : '');
    pill.setAttribute('aria-label', 'Branch ' + bn + (main ? ', switch branch' : ''));
    if (main) pill.addEventListener('click', function (e) { openBranches(e.currentTarget); });
  }
  function afterSwitch() {
    S.wtinfo = null; loadWtInfo(); S.tree = {}; loadTree(S.sub); S.expanded.forEach(loadTree); loadStatus(); S.graph = null; if (S.panelTab === 'graph') loadGraph(); reloadCleanTabs();
  }
  function openBranches(anchor) {
    openPop(anchor, function (pop) {
      pop.classList.add('br-pop');
      var q = el('input', 'psearch', null, pop); q.type = 'search'; q.placeholder = 'Switch to a branch, or type a new name'; q.setAttribute('aria-label', 'Search branches');
      var err = el('div', 'br-err', '', pop); err.setAttribute('role', 'alert');
      var list = el('div', 'br-list', null, pop), data = null, busy = false, showRemote = false;
      el('div', 'note', 'Loading branches\u2026', list);
      function go(body) {
        if (busy) return; busy = true; err.textContent = ''; list.setAttribute('aria-busy', 'true');
        api('switch', { body: body }).then(function (r) { closePop(); toast('Switched to ' + r.current); afterSwitch(); })
          .catch(function (e) { busy = false; list.removeAttribute('aria-busy'); err.textContent = e.message; });
      }
      function item(parent, cls, name, extra, fn) {
        var b = el('button', 'opt br-it' + cls, null, parent); b.type = 'button'; b.setAttribute('role', 'option'); b.title = name; b.append(ic('branch'), el('span', 'nm', name)); (extra || []).forEach(function (x) { b.append(x); }); b.addEventListener('click', fn); return b;
      }
      function draw() {
        list.replaceChildren(); var f = q.value.trim().toLowerCase(), n = 0;
        if (data.dirty) el('div', 'br-hint', 'You have uncommitted changes. Git refuses the switch if they would be overwritten.', list);
        var loc = data.local.filter(function (b) { return !f || b.name.toLowerCase().indexOf(f) >= 0; });
        if (loc.length) { el('div', 'grp', 'Local branches', list); loc.forEach(function (b) {
          var ex = []; if (b.current) ex.push(el('span', 'chip gold', 'current')); else if (b.elsewhere) ex.push(el('small', '', 'in a worktree'));
          if (b.ahead || b.behind) ex.push(el('small', 'ab', (b.ahead ? '\u2191' + b.ahead : '') + (b.ahead && b.behind ? ' ' : '') + (b.behind ? '\u2193' + b.behind : '')));
          if (b.gone) ex.push(el('small', '', 'upstream gone')); if (b.when && !b.current) ex.push(el('small', 'wh', b.when));
          item(list, b.current ? ' cur' : '', b.name, ex, function () { if (b.current) closePop(); else go({ name: b.name }); }); n++; }); }
        var rem = data.remote.filter(function (b) { return !f || b.name.toLowerCase().indexOf(f) >= 0; });
        if (rem.length && (f || showRemote)) { el('div', 'grp', 'Remote branches', list); rem.slice(0, 100).forEach(function (b) { item(list, '', b.name, [el('small', 'wh', 'creates a local copy')], function () { go({ name: b.name, remote: true }); }); n++; }); }
        else if (rem.length) { var sr = el('button', 'opt br-more', 'Show ' + plural(rem.length, 'remote branch') + '\u2026', list); sr.type = 'button'; sr.addEventListener('click', function () { showRemote = true; draw(); }); }
        var raw = q.value.trim();
        if (raw && !data.local.some(function (b) { return b.name === raw; }) && /^[A-Za-z0-9_][A-Za-z0-9._\/-]{0,200}$/.test(raw) && raw.indexOf('..') < 0 && !/[\/.]$/.test(raw)) {
          el('div', 'grp', 'New branch', list);
          var c = el('button', 'opt br-it br-new', null, list); c.type = 'button'; c.append(ic('plus'), el('span', 'nm', 'Create \u201c' + raw + '\u201d from ' + (data.current || 'HEAD'))); c.title = 'Create the branch ' + raw + ' and switch to it'; c.addEventListener('click', function () { go({ name: raw, create: true }); }); n++;
        }
        if (!n && !rem.length) el('div', 'note', f ? 'No branch matches. Type a valid name to create it.' : 'No branches.', list);
      }
      q.addEventListener('input', function () { err.textContent = ''; if (data) draw(); });
      q.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); var f = list.querySelector('.br-it:not(.cur)') || list.querySelector('.br-it'); if (f) f.click(); }
        else if (e.key === 'ArrowDown') { e.preventDefault(); var i = list.querySelector('.opt'); if (i) i.focus(); }
      });
      list.addEventListener('keydown', function (e) { if (e.key === 'ArrowUp' && document.activeElement === list.querySelector('.opt')) { e.preventDefault(); e.stopPropagation(); q.focus(); } });
      api('branches', { params: {} }).then(function (r) { data = r; draw(); }).catch(function (e) { list.replaceChildren(); el('div', 'err', e.message, list); });
      setTimeout(function () { q.focus(); }, 0);
    });
  }

  // ---------------------------------------------------------------- layout: rail + panes
  var RAIL = [['exp', 'Explorer', 'files'], ['search', 'Search', 'search'], ['scm', 'Source control', 'git'], ['tix', 'Tickets', 'ticket']];
  function renderRail() {
    var rail = $('#rail'); rail.replaceChildren();
    RAIL.forEach(function (r) {
      var b = btn('', r[1], r[2], '', function () { var phone = innerWidth <= 760, sd = $('#side'); if (phone && S.pane === r[0] && !sd.classList.contains('off')) { sd.classList.add('off'); return; } S.pane = r[0]; store('pane', r[0]); sd.classList.remove('off'); renderRail(); renderSide(); });
      b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', S.pane === r[0] ? 'true' : 'false');
      if (r[0] === 'scm' && S.status && S.status.entries.length) { b.append(el('span', 'badge', String(Math.min(S.status.entries.length, 99)))); b.setAttribute('aria-label', 'Source control, ' + S.status.entries.length + ' changes'); }
      rail.append(b);
    });
    el('span', 'sp', null, rail);
    var g = btn('', 'Settings', 'gear', '', function (e) { openSettings(e.currentTarget); }); g.dataset.pop = '1'; rail.append(g);
  }
  function openSettings(anchor) {
    api('settings').then(function (s) {
      openPop(anchor, function (pop) {
        el('div', 'grp', 'Open in editor uses', pop);
        [['auto', 'Automatic (VS Code first, then VSCodium)'], ['code', 'VS Code (code)' + (s.available.code ? '' : ' - not found')], ['codium', 'VSCodium (codium)' + (s.available.codium ? '' : ' - not found')]].forEach(function (o) {
          var b = el('button', 'opt' + (s.editor === o[0] ? ' cur' : ''), o[1], pop); b.type = 'button';
          b.addEventListener('click', function () { api('settings', { body: { editor: o[0] } }).then(function () { closePop(); toast('Editor setting saved'); }).catch(fail); });
        });
        var bl = el('button', 'opt' + (S.blame ? ' cur' : ''), 'Blame gutter and inline blame: ' + (S.blame ? 'on' : 'off'), pop); bl.type = 'button';
        bl.addEventListener('click', function () { S.blame = !S.blame; store('blame', S.blame ? '1' : '0'); closePop(); refreshDecos(); renderStatus(); });
        el('div', 'grp', 'Extra folders you allowed', pop);
        if (!(s.extraRoots || []).length) el('div', 'note sw-n', 'None. Use "Open folder…" in the project list to add one.', pop);
        (s.extraRoots || []).forEach(function (r) {
          var row = el('div', 'sw-row', null, pop), b = el('span', 'opt', null, row); b.append(ic('folder'), el('span', '', r)); b.title = r;
          var x = btn('', 'Remove ' + r + ' from the allowed folders', 'x', '', function () {
            api('roots/remove', { body: { path: r } }).then(function (res) {
              applyProjects(res.projects); closePop();
              if (!S.projects.some(function (q) { return q.name === S.project; })) { var f = S.projects[0]; if (f) setRoot(f.name, '', false, ''); else renderAll(); } else renderSide();
            }).catch(fail);
          }); x.className = 'sw-x'; row.append(x);
        });
      });
    }).catch(fail);
  }
  function openInEditor() { api('editor', { body: {} }).then(function (r) { toast('Opened in ' + r.editor); }).catch(fail); }

  function renderSide() {
    var side = $('#side'); side.replaceChildren();
    var p = curProject();
    var sw = btn('sw', 'Switch project', null, '', function (e) { openSwitcher(e.currentTarget); }); sw.dataset.pop = '1';
    sw.title = (p && p.group ? p.group + ' / ' : '') + (S.project || '');
    sw.append(el('span', 'grp', (p && p.group ? p.group : 'Project') + ' /'), el('span', 'nm', S.project || 'Choose a project'));
    if (S.wt) sw.append(el('span', 'chip gold', 'ticket'));
    sw.append(ic('chev')); side.append(sw);
    branchRow(side, p);
    if (S.sub && !S.wt) { var fb = el('div', 'tkbar', null, side); fb.append(ic('folder')); el('span', 'nm', S.project + ' / ' + S.sub, fb).title = S.sub; fb.append(btn('btn sm', 'Back to project root', '', 'Back to project root', function () { setRoot(S.project, '', false, ''); })); }
    if (S.wt) { var tb = el('div', 'tkbar', null, side); tb.append(ic('ticket')); el('span', 'nm', 'Ticket ' + S.wt, tb).title = S.wt; tb.append(btn('btn sm', 'Back to project', '', 'Back to project', function () { setRoot(S.project, ''); })); }
    if (!S.project) { el('div', 'note', 'No projects are registered yet. Add one on the Projects page.', side); return; }
    ({ exp: paneExplorer, search: paneSearch, scm: paneScm, tix: paneTickets }[S.pane] || paneExplorer)(side);
  }

  // ---------------------------------------------------------------- explorer
  var letters = {}, dirty = new Set();
  function computeLetters() {
    letters = {}; dirty = new Set();
    if (!S.status) return;
    S.status.entries.forEach(function (e) {
      var c = e.x === '?' ? 'U' : e.conflict ? 'C' : (e.y !== '.' ? e.y : e.x); if (c === 'R') c = 'R';
      letters[e.path] = c; var parts = e.path.split('/'); parts.pop(); var acc = '';
      parts.forEach(function (s) { acc = acc ? acc + '/' + s : s; dirty.add(acc); });
    });
  }
  function letterClass(c) { return c === 'M' || c === 'R' || c === 'C' || c === 'T' ? 'm' : c === 'A' || c === 'U' ? 'u' : c === 'D' ? 'd' : ''; }
  async function loadTree(path) {
    var gen = S.treeGen = S.treeGen || 0, proj = S.project, wt = S.wt, sub = S.sub;
    delete S.treeErrs[path];
    try { var r = await api('tree', { params: { path: path } }); if (proj !== S.project || wt !== S.wt || sub !== S.sub) return; S.tree[path] = r.entries; if (S.pane === 'exp') renderTreeOnly(); }
    catch (e) { if (proj !== S.project || wt !== S.wt || sub !== S.sub) return; S.treeErrs[path] = e.message || 'Could not read this folder'; if (S.pane === 'exp') renderTreeOnly(); }
  }
  // what the Explorer shows while a folder is still being read, if it cannot be read, and when it really is empty
  function treeState(path, depth, parent, empty) {
    var pad = (10 + depth * 14) + 'px';
    if (S.treeErrs[path]) {
      var li = el('li', 'note err', null, parent); li.style.paddingLeft = pad; li.setAttribute('role', 'alert');
      el('span', '', S.treeErrs[path] + ' ', li);
      var rb = btn('btn sm', 'Try again', '', 'Try again', function () { delete S.treeErrs[path]; loadTree(path); renderTreeOnly(); }); li.append(rb);
      return;
    }
    if (!S.tree[path]) {
      parent.setAttribute('aria-busy', 'true');
      for (var i = 0; i < (depth ? 2 : 7); i++) { var sk = el('li', 'sk', null, parent); sk.style.paddingLeft = pad; sk.setAttribute('aria-hidden', 'true'); el('i', '', null, sk).style.width = (40 + ((i * 37) % 45)) + '%'; }
      var sr = el('li', 'sr-only', 'Loading files…', parent); sr.setAttribute('role', 'status');
      return;
    }
    if (empty && !S.tree[path].length) { var e2 = el('li', 'note', depth ? 'Empty folder' : 'This folder is empty', parent); e2.style.paddingLeft = pad; }
  }
  var treeHost = null;
  function paneExplorer(side) {
    var h = el('div', 'side-h', 'Explorer', side); el('span', 'sp', null, h);
    h.append(btn('', 'New file', 'plus', '', newFile), btn('', 'Refresh', 'sync', '', function () { S.tree = {}; loadTree(S.sub); S.expanded.forEach(loadTree); loadStatus(); }), btn('', 'Open this folder in VS Code', 'code', '', openInEditor));
    var sc = el('div', 'scroll', null, side); treeHost = el('ul', 'tree', null, sc); treeHost.setAttribute('role', 'tree');
    renderTreeOnly();
  }
  function wtList(host) {
    var p = curProject(); if (!p) return;
    var info = {}; if (S.wtinfo) S.wtinfo.worktrees.forEach(function (w) { info[w.name] = w.branch; });
    function row(name, sub, sel, go) { var d = el('div', 'wt' + (sel ? ' sel' : ''), null, host); d.tabIndex = 0; d.setAttribute('role', 'button'); el('span', 'd', null, d); var m = el('span', '', null, d); el('span', 'nm', name, m); el('small', '', sub, m); d.addEventListener('click', go); d.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); }); if (sel) el('span', 'chip gold', 'open', d); }
    row(p.name + ' (main folder)', (S.wtinfo && S.wtinfo.main) || 'project root', !S.wt, function () { setRoot(p.name, ''); });
    p.worktrees.forEach(function (w) { row(w, info[w] || 'ticket worktree', S.wt === w, function () { setRoot(p.name, w); }); });
    if (!p.worktrees.length) el('div', 'note', 'No ticket worktrees yet.', host);
  }
  function renderTreeOnly() {
    if (!treeHost || !treeHost.isConnected) return; computeLetters(); S.rendering = true; treeHost.replaceChildren();
    if (!S.tree[S.sub]) { treeState(S.sub, 0, treeHost, true); S.rendering = false; return; }
    if (!S.tree[S.sub].length) { treeState(S.sub, 0, treeHost, true); S.rendering = false; return; }
    (function walk(path, depth, ul) {
      (S.tree[path] || []).forEach(function (e) {
        var rel = path ? path + '/' + e.name : e.name, li = el('li', '', null, ul), open = e.dir && S.expanded.has(rel);
        var cls = 'tr' + (letters[rel] && !e.dir ? (letterClass(letters[rel]) === 'm' ? ' mod' : letterClass(letters[rel]) === 'u' ? ' new' : letterClass(letters[rel]) === 'd' ? ' del' : '') : '') + (e.ign ? ' ign' : '') + (!e.dir && cur() && cur().path === rel ? ' sel' : '');
        var row = el('div', cls, null, li); row.style.paddingLeft = (10 + depth * 14) + 'px'; row.tabIndex = 0; row.setAttribute('role', 'treeitem'); row.dataset.path = rel;
        if (e.dir) { var ch = ic('chev', 'chev'); ch.style.transform = open ? '' : 'rotate(-90deg)'; row.append(ch, ic('folder')); } else { var sp = el('span', '', null, row); sp.style.width = '12px'; row.append(ic('file')); }
        if (S.renaming === rel) renameInput(row, rel, e.dir); else el('span', 'nm', e.name, row);
        if (e.dir && dirty.has(rel)) el('span', 'dot', null, row).title = 'changes inside';
        if (!e.dir && letters[rel]) el('span', 'st ' + letterClass(letters[rel]).replace('u', 'u'), letters[rel], row);
        if (S.renaming !== rel) {
          row.append(btn('act', 'Rename ' + e.name, 'edit', '', function (ev) { ev.stopPropagation(); startRename(rel); }), btn('act', 'Delete ' + e.name, 'trash', '', function (ev) { ev.stopPropagation(); deleteEntry(rel, e.dir); }));
          row.addEventListener('contextmenu', function (ev) { openCtx(ev, [['Rename', 'edit', function () { startRename(rel); }, 'F2'], ['Delete', 'trash', function () { deleteEntry(rel, e.dir); }, 'Del']]); });
        }
        var go = function () { if (e.dir) { if (open) S.expanded.delete(rel); else { S.expanded.add(rel); if (!S.tree[rel]) loadTree(rel); } renderTreeOnly(); } else openFile(rel); };
        row.addEventListener('click', go);
        row.addEventListener('keydown', function (ev) {
          if (ev.target !== row) return;
          if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); go(); }
          else if (ev.key === 'F2') { ev.preventDefault(); startRename(rel); }
          else if (ev.key === 'Delete') { ev.preventDefault(); deleteEntry(rel, e.dir); }
        });
        if (S.renaming === rel && S.renameErr) el('div', 'rn-err', S.renameErr, li).setAttribute('role', 'alert');
        if (open) { var cu = el('ul', '', null, li); if (S.tree[rel] && S.tree[rel].length) walk(rel, depth + 1, cu); else treeState(rel, depth + 1, cu, true); }
      });
    })(S.sub, 0, treeHost);
    S.rendering = false;
    var ri = treeHost.querySelector('input.rn'); if (ri && document.activeElement !== ri) { ri.focus(); if (S.renameFresh) { S.renameFresh = false; var dot = ri.value.lastIndexOf('.'); ri.setSelectionRange(0, dot > 0 ? dot : ri.value.length); } }
  }
  // ---- rename (inline, F2) and delete (dialog) of files and folders
  function affectedTabs(rel) { return S.tabs.filter(function (t) { return t.path === rel || t.path.indexOf(rel + '/') === 0; }); }
  function dropTab(t) { var i = S.tabs.indexOf(t); if (i < 0) return; t.dirty = false; closeTab(i); }
  function renameInput(row, rel, isDir) {
    var inp = el('input', 'rn', null, row); inp.type = 'text'; inp.value = S.renameVal; inp.setAttribute('aria-label', 'New name'); inp.autocomplete = 'off'; inp.spellcheck = false; inp.setAttribute('aria-invalid', S.renameErr ? 'true' : 'false');
    inp.addEventListener('click', function (e) { e.stopPropagation(); });
    inp.addEventListener('input', function () { S.renameVal = inp.value; if (S.renameErr) { S.renameErr = ''; var er = row.parentNode.querySelector('.rn-err'); if (er) er.remove(); inp.setAttribute('aria-invalid', 'false'); } });
    inp.addEventListener('keydown', function (e) { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); commitRename(rel, isDir); } else if (e.key === 'Escape') { e.preventDefault(); cancelRename(); } });
    inp.addEventListener('blur', function () { if (S.rendering || S.renameBusy || !inp.isConnected) return; cancelRename(); });
  }
  function startRename(rel) { closePop(); S.renaming = rel; S.renameVal = rel.split('/').pop(); S.renameErr = ''; S.renameFresh = true; if (S.pane !== 'exp') { S.pane = 'exp'; renderRail(); renderSide(); } else renderTreeOnly(); }
  function cancelRename() { if (!S.renaming) return; S.renaming = null; S.renameErr = ''; renderTreeOnly(); }
  async function commitRename(rel, isDir) {
    var nn = (S.renameVal || '').trim(), old = rel.split('/').pop();
    if (!nn || nn === old) { cancelRename(); return; }
    var bad = null;
    if (/[\\/]/.test(nn)) bad = 'A name cannot contain slashes.'; else if (nn === '.' || nn === '..') bad = 'That name is not allowed.';
    else if (affectedTabs(rel).some(function (t) { return t.dirty; })) bad = 'Save or close the unsaved files in it first.';
    if (bad) { S.renameErr = bad; renderTreeOnly(); return; }
    var parent = rel.indexOf('/') >= 0 ? rel.slice(0, rel.lastIndexOf('/') + 1) : '';
    S.renameBusy = true;
    try { await api('rename', { body: { path: rel, to: nn } }); }
    catch (e) { S.renameBusy = false; S.renameErr = e.message; renderTreeOnly(); return; }
    S.renameBusy = false; S.renaming = null; S.renameErr = '';
    await applyMove(rel, parent + nn); toast('Renamed to ' + nn);
  }
  async function applyMove(from, to) {
    var map = function (p) { return p === from ? to : to + p.slice(from.length); }, hit = function (p) { return p === from || p.indexOf(from + '/') === 0; };
    var keep = cur(), aff = affectedTabs(from), reopen = aff.filter(function (t) { return t.kind === 'file'; }).map(function (t) { return map(t.path); }), keepPath = keep && hit(keep.path) && keep.kind === 'file' ? map(keep.path) : null;
    aff.forEach(dropTab);
    S.expanded = new Set(Array.from(S.expanded).map(function (x) { return hit(x) ? map(x) : x; }));
    if (S.sub && hit(S.sub)) { S.sub = map(S.sub); store('sub', S.sub); if (P) P.postMessage({ type: 'ws-root', project: S.project, wt: S.wt, sub: S.sub, path: rootPath() }, location.origin); renderSide(); }
    S.tree = {}; await loadTree(S.sub); S.expanded.forEach(loadTree); loadStatus(); S.graph = null; if (S.panelTab === 'graph') loadGraph();
    for (var i = 0; i < reopen.length; i++) await openFile(reopen[i]);
    var k = keepPath ? S.tabs.findIndex(function (t) { return t.path === keepPath; }) : (keep ? S.tabs.indexOf(keep) : -1); if (k >= 0) activate(k);
  }
  async function deleteEntry(rel, isDir) {
    closePop(); var name = rel.split('/').pop(), info = { files: 1, dirs: 0 };
    if (isDir) { try { info = await api('delinfo', { params: { path: rel } }); } catch (e) { fail(e); return; } }
    var big = isDir && info.files > 0, tabs = affectedTabs(rel), dt = tabs.filter(function (t) { return t.dirty; }), lines = [];
    if (!isDir) lines.push('\u201c' + name + '\u201d will be permanently deleted.');
    else if (big) lines.push('\u201c' + name + '\u201d and everything inside it will be permanently deleted: ' + plural(info.files, 'file') + (info.dirs ? ' in ' + plural(info.dirs, 'folder') : '') + '.');
    else lines.push('\u201c' + name + '\u201d is an empty folder and will be deleted.');
    lines.push('This cannot be undone and nothing goes to the Recycle Bin. Files that are committed in git can still be restored from git.');
    if (dt.length) lines.push('Unsaved changes in ' + dt.map(function (t) { return t.label; }).join(', ') + ' will be lost.');
    var ok = await ask({ title: !isDir ? 'Delete file?' : big ? 'Delete folder with ' + plural(info.files, 'file') + '?' : 'Delete empty folder?', lines: lines, danger: true, confirm: big ? 'Delete ' + plural(info.files, 'file') : 'Delete', check: big ? 'I understand that ' + plural(info.files, 'file') + ' will be deleted for good' : null });
    if (!ok) return;
    try { await api('delete', { body: { path: rel, confirm: true, confirmFiles: big } }); } catch (e) { fail(e); return; }
    var hit = function (p) { return p === rel || p.indexOf(rel + '/') === 0; };
    tabs.forEach(dropTab); S.expanded = new Set(Array.from(S.expanded).filter(function (x) { return !hit(x); }));
    if (S.sub && hit(S.sub)) { toast('Deleted ' + name); setRoot(S.project, S.wt, false, ''); return; }
    S.tree = {}; loadTree(S.sub); S.expanded.forEach(loadTree); loadStatus(); S.graph = null; if (S.panelTab === 'graph') loadGraph(); toast('Deleted ' + name);
  }
  // files changed on disk by a branch switch or a discard: clean tabs follow the disk, tabs of files that are gone close
  async function reloadCleanTabs() {
    var list = S.tabs.slice();
    for (var i = 0; i < list.length; i++) {
      var t = list[i]; if (t.kind !== 'file' || t.dirty || !t.model) continue;
      try { var r = await api('file', { params: { path: t.path } }); if (r.content != null && r.content !== t.model.getValue()) { t.model.setValue(r.content); t.ver = t.model.getAlternativeVersionId(); t.dirty = false; } t.mtime = r.mtime; }
      catch (e) { if (e.status === 404) dropTab(t); }
    }
    renderTabs(); refreshDecos();
  }
  // New file: an inline name box above the tree (prompt() does not exist in the desktop app, so it never opened)
  function newFile() {
    var side = $('#side'), old = $('#newin'); if (old) { old.querySelector('input').focus(); return; }
    var sc = side.querySelector('.scroll'); if (!sc) return;
    var f = el('form', 'newin', null, null); f.id = 'newin'; f.setAttribute('novalidate', '');
    var inp = el('input', '', null, f); inp.type = 'text'; inp.placeholder = 'New file path' + (S.sub ? ' in ' + S.sub : '') + ', e.g. src/new.js'; inp.setAttribute('aria-label', 'New file path'); inp.autocomplete = 'off'; inp.spellcheck = false;
    var er = el('div', 'newin-err', '', f); er.setAttribute('role', 'alert');
    side.insertBefore(f, sc); inp.focus();
    function close() { f.remove(); }
    function bad(m) { er.textContent = m; inp.setAttribute('aria-invalid', 'true'); inp.focus(); }
    inp.addEventListener('input', function () { er.textContent = ''; inp.removeAttribute('aria-invalid'); });
    inp.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.preventDefault(); close(); } });
    f.addEventListener('submit', async function (e) {
      e.preventDefault(); var name = inp.value.trim().replace(/\\/g, '/').replace(/^\.?\/+/, '');
      if (!name) { bad('Type a file name.'); return; }
      if (/\/$/.test(name)) { bad('Name a file, not a folder (no trailing slash).'); return; }
      if (/^[a-zA-Z]:|(^|\/)\.\.(\/|$)/.test(name)) { bad('The path must stay inside the project folder.'); return; }
      if (S.sub) name = S.sub + '/' + name;
      inp.disabled = true;
      try {
        var exists = true; try { await api('file', { params: { path: name } }); } catch (x) { exists = x.status !== 404 ? (x.status === 400 || x.status === 403 ? 'err:' + x.message : false) : false; }
        if (typeof exists === 'string') { inp.disabled = false; bad(exists.slice(4)); return; }
        if (exists) { inp.disabled = false; bad('"' + name + '" already exists.'); return; }
        await api('file', { body: { path: name, content: '', create: true, create_new: true } });
        close(); S.tree = {}; var d = name.split('/'); d.pop(); var acc = ''; d.forEach(function (s) { acc = acc ? acc + '/' + s : s; S.expanded.add(acc); });
        await loadTree(S.sub); S.expanded.forEach(loadTree); loadStatus(); openFile(name); toast('Created ' + name);
      } catch (x) { inp.disabled = false; bad(/exist/i.test(x.message || '') ? '"' + name + '" already exists.' : (x.message || 'Could not create the file.')); }
    });
  }

  // ---------------------------------------------------------------- search
  function paneSearch(side) {
    el('div', 'side-h', 'Search', side);
    var f = el('form', 'search-in', null, side), q = el('input', '', null, f); q.type = 'search'; q.placeholder = 'Find in files'; q.setAttribute('aria-label', 'Search in files'); q.value = S.lastQ || '';
    var go = btn('btn', 'Search', 'search', '', null); go.type = 'submit'; f.append(go);
    var out = el('div', 'scroll', null, side);
    function run(ev) {
      if (ev) ev.preventDefault(); S.lastQ = q.value.trim(); if (!S.lastQ) return; out.replaceChildren(); el('div', 'note', 'Searching…', out);
      api('search', { params: { q: S.lastQ, scope: S.sub } }).then(function (r) {
        out.replaceChildren(); if (!r.results.length) { el('div', 'note', 'No matches in tracked files.', out); return; }
        r.results.forEach(function (h) { var b = el('button', 'hit', null, out); b.type = 'button'; el('span', 'p', h.path + ':' + h.line, b); el('span', 't', h.text.trim(), b); b.addEventListener('click', function () { openFile(h.path, { line: h.line }); }); });
        if (r.truncated) el('div', 'note', 'Showing the first ' + r.results.length + ' matches.', out);
      }).catch(function (e) { out.replaceChildren(); el('div', 'err', e.message, out); });
    }
    f.addEventListener('submit', run); q.focus(); if (S.lastQ) run();
  }

  // ---------------------------------------------------------------- tickets
  var tix = { rows: null, err: '', loading: false, q: '', f: 'all', at: 0, project: '' };
  var TZ = { run: ['Building', 'run'], rev: ['In review', 'rev'], ready: ['Ready', 'ready'], wait: ['Waiting', 'wait'], plan: ['Planning', 'plan'], draft: ['Draft', 'draft'], pause: ['Paused', 'pause'], done: ['Done', 'done'], fail: ['Failed', 'fail'], budget: ['Over budget', 'budget'], att: ['Needs you', 'att'] };
  function tzState(t) {   // same mapping as the Board (zState), from the fields /api/wv/projects carries
    var s = t.status; if (s === 'done') return 'done'; if (t.paused) return 'pause'; if (s === 'budget-exceeded') return 'budget'; if (s === 'failed') return 'fail';
    if (t.needsYou || s === 'blocked') return 'att'; if (s === 'in-progress') return 'run'; if (s === 'in-review' || s === 'delivering') return 'rev';
    if (s === 'ready' || s === 'todo') return t.deps && t.deps.length && t.waits ? 'wait' : 'ready'; if (s === 'specifying' || s === 'designing') return 'plan'; return 'draft';
  }
  function loadTickets(force) {
    if (tix.loading || (!force && (tix.rows || tix.err) && tix.project === S.project && Date.now() - tix.at < 15000)) return;
    tix.loading = true; tix.err = ''; if (tix.project !== S.project) tix.rows = null; tix.project = S.project;
    fetch('/api/wv/projects', { headers: tok() ? { Authorization: 'Bearer ' + tok() } : {} }).then(function (r) { if (r.status === 401) throw new Error('Sign in with your dashboard token first.'); if (!r.ok) throw new Error('The dashboard could not list tickets (error ' + r.status + ').'); return r.json(); }).then(function (j) {
      var pr = (j.projects || []).filter(function (x) { return x.name === S.project; })[0]; tix.rows = pr ? (pr.tickets || []) : []; tix.at = Date.now();
    }).catch(function (e) { tix.err = e.message || 'Could not load tickets.'; tix.rows = null; tix.at = Date.now(); }).then(function () { tix.loading = false; if (S.pane === 'tix') renderSide(); });
  }
  function paneTickets(side) {
    var h = el('div', 'side-h', 'Tickets', side); el('span', 'sp', null, h); h.append(btn('', 'Refresh tickets', 'sync', '', function () { loadTickets(true); renderSide(); }));
    loadTickets(false);
    if (tix.loading && !tix.rows) { var sk = el('div', 'tk-skel', null, side); sk.setAttribute('aria-busy', 'true'); for (var i = 0; i < 5; i++) { var r = el('div', 'tk-sk', null, sk); el('i', '', null, r); el('b', '', null, r); } return; }
    if (tix.err) { el('div', 'err', tix.err, side); var rt = btn('btn sm', 'Try again', '', 'Try again', function () { loadTickets(true); renderSide(); }); rt.style.margin = '4px 14px'; side.append(rt); return; }
    var rows = tix.rows || [];
    if (!rows.length) { el('div', 'note', 'This project has no tickets yet. Plan one on the Board and it shows up here.', side); return; }
    var bar = el('div', 'tk-bar', null, side), q = el('input', 'psearch', null, bar); q.type = 'search'; q.placeholder = 'Search tickets…'; q.value = tix.q; q.setAttribute('aria-label', 'Search tickets');
    var fl = el('div', 'tk-fl', null, bar), list = el('div', 'scroll', null, side);
    var counts = {}; rows.forEach(function (t) { var s = tzState(t); counts[s] = (counts[s] || 0) + 1; });
    [['all', 'All'], ['active', 'Active'], ['done', 'Done']].forEach(function (f) { var b = el('button', 'tk-f' + (tix.f === f[0] ? ' on' : ''), f[1], fl); b.type = 'button'; b.addEventListener('click', function () { tix.f = f[0]; renderSide(); }); });
    function draw() {
      list.replaceChildren(); var qq = q.value.trim().toLowerCase(); tix.q = q.value; var n = 0, p = curProject();
      rows.forEach(function (t) {
        var s = tzState(t); if (tix.f === 'done' && s !== 'done') return; if (tix.f === 'active' && (s === 'done' || s === 'draft')) return;
        if (qq && String(t.id).toLowerCase().indexOf(qq) < 0 && String(t.title || '').toLowerCase().indexOf(qq) < 0) return; n++;
        var num = (String(t.id).match(/\d+/) || [''])[0], wt = p && num ? (p.worktrees.filter(function (w) { return w.indexOf(num) === 0; })[0] || '') : '';
        var row = el('div', 'tk-row' + (wt && S.wt === wt ? ' cur' : ''), null, list); row.tabIndex = 0; row.setAttribute('role', 'button'); row.title = wt ? 'Open the worktree of this ticket' : 'This ticket has no worktree yet';
        var top = el('div', 'tk-top', null, row); el('span', 'tk-id mono', String(t.id), top); var z = TZ[s], c = el('span', 'tk-sc s-' + z[1], null, top); c.append(el('i', '', null), document.createTextNode(z[0]));
        el('div', 'tk-t', t.title || t.id, row);
        var acts = el('div', 'tk-a', null, row);
        var ob = el('button', 'tk-b', null, acts); ob.type = 'button'; ob.append(ic('ticket'), document.createTextNode('Open in Board')); ob.addEventListener('click', function (e) { e.stopPropagation(); if (P) P.postMessage({ type: 'ws-open-ticket', project: S.project, id: String(t.id) }, location.origin); });
        function go() { if (wt) setRoot(S.project, wt); else { row.classList.add('nowt'); var m = row.querySelector('.tk-m') || el('div', 'tk-m', 'No worktree yet. It is created when a worker starts this ticket.', row); } }
        row.addEventListener('click', go); row.addEventListener('keydown', function (e) { if (e.key === 'Enter' && e.target === row) go(); });
      });
      if (!n) el('div', 'note', 'No ticket matches.', list);
    }
    q.addEventListener('input', draw); draw();
  }

  // ---------------------------------------------------------------- source control
  function loadStatus() {
    return api('status').then(function (s) { var sig = JSON.stringify(s), same = sig === S.statusSig && !S.statusErr; S.statusSig = sig; S.status = s; S.statusErr = ''; return same; }).catch(function (e) { S.status = null; S.statusSig = ''; S.statusErr = e.message; return false; }).then(function (same) { if (same) return;   // the 8 s poll found nothing new: draw nothing (no rail, footer or tree rebuild)
      renderRail(); renderStatus(); if (S.pane === 'scm') renderSide(); else if (S.pane === 'exp') renderTreeOnly(); });
  }
  function loadWtInfo() { api('wtinfo', { params: {} }).then(function (r) { S.wtinfo = r; renderStatus(); if (S.pane === 'exp' || S.pane === 'tix') renderSide(); }).catch(function () { /* optional */ }); }
  var commitMsg = '';
  function paneScm(side) {
    var h = el('div', 'side-h', 'Source control', side); el('span', 'sp', null, h);
    h.append(btn('', 'Refresh', 'sync', '', function () { loadStatus(); }));
    if (!S.status) { el('div', 'note', S.statusErr || 'Loading…', side); return; }
    var ta = (function () { var m = el('div', 'scm-msg', null, side); var t = el('textarea', '', null, m); t.setAttribute('aria-label', 'Commit message'); t.placeholder = 'Message (Ctrl+Enter to commit)'; t.value = commitMsg; t.addEventListener('input', function () { commitMsg = t.value; }); t.addEventListener('keydown', function (e) { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); doCommit(); } }); return t; })();
    var bt = el('div', 'scm-btns', null, side);
    var staged = S.status.entries.filter(function (e) { return e.x !== '.' && e.x !== '?' && !e.conflict; });
    var changes = S.status.entries.filter(function (e) { return e.y !== '.' || e.x === '?' || e.conflict; });
    var cb = btn('btn pri', '', 'check', 'Commit' + (staged.length ? ' (' + staged.length + ')' : ''), doCommit); cb.disabled = !staged.length; bt.append(cb);
    var sb = btn('btn', 'Stash all changes', '', 'Stash', function () { ask({ title: 'Stash all changes?', lines: ['Saves every change, including new files, and cleans the working tree. You can apply it again from the Stashes list.'], input: { placeholder: 'Message (optional)', label: 'Stash message' }, confirm: 'Stash' }).then(function (m) { if (m === null) return; api('stash', { body: { op: 'push', message: m, untracked: true } }).then(function () { toast('Stashed'); afterGit(); }).catch(fail); }); }); sb.disabled = !S.status.entries.length; bt.append(sb);
    var sc = el('div', 'scroll', null, side);
    function section(title, rows, acts) {
      var hd = el('div', 'sec-h', title, sc); var ac = el('span', 'acts', null, hd); acts.forEach(function (a) { var b = btn('', a[0], a[1], '', function (e) { e.stopPropagation(); a[2](); }); ac.append(b); }); el('span', 'ct', String(rows.length), hd);
      return el('ul', 'tree', null, sc);
    }
    var ul = section('Staged changes', staged, [['Unstage all', 'x', function () { api('stage', { body: { op: 'unstage', all: true } }).then(afterGit).catch(fail); }]]);
    staged.forEach(function (e) { scmRow(ul, e, true); });
    ul = section('Changes', changes, [['Discard all changes', 'undo', function () { discardFiles(changes.filter(function (x) { return !x.conflict; }), true); }], ['Stage all', 'plus', function () { api('stage', { body: { op: 'stage', all: true } }).then(afterGit).catch(fail); }]]);
    changes.forEach(function (e) { scmRow(ul, e, false); });
    if (!staged.length && !changes.length) el('div', 'note', 'No changes. The working tree matches HEAD.', sc);
    var st = el('div', 'sec-h', 'Stashes', sc); el('span', 'ct', String(S.status.stashes.length), st);
    S.status.stashes.forEach(function (s, i) {
      var r = el('div', 'tr', null, sc); r.append(ic('git')); el('span', 'nm', s.message || s.ref, r); r.title = s.ref;
      [['Apply', 'check', 'apply'], ['Pop', 'open', 'pop'], ['Drop', 'x', 'drop']].forEach(function (a) { r.append(btn('act', a[0] + ' stash', a[1], '', function (e) { e.stopPropagation(); var run = function () { api('stash', { body: { op: a[2], index: i } }).then(function () { afterGit(); }).catch(fail); }; if (a[2] === 'drop') ask({ title: 'Delete this stash?', lines: ['\u201c' + (s.message || s.ref) + '\u201d will be removed for good.'], danger: true, confirm: 'Delete stash' }).then(function (v) { if (v) run(); }); else run(); })); });
    });
  }
  function scmRow(ul, e, isStaged) {
    var li = el('li', '', null, ul), L = isStaged ? e.x : (e.x === '?' ? 'U' : e.y), name = e.path.split('/').pop(), dir = e.path.indexOf('/') >= 0 ? e.path.slice(0, e.path.lastIndexOf('/')) : '';
    var row = el('div', 'tr' + (L === 'D' ? ' del' : letterClass(L) === 'u' ? ' new' : ' mod'), null, li); row.style.paddingLeft = '14px'; row.tabIndex = 0; row.title = e.path;
    row.append(ic('file')); el('span', 'nm', name, row); if (dir) el('span', 'dir', dir, row);
    var acts = isStaged ? [['Unstage', 'x', function () { return api('stage', { body: { op: 'unstage', paths: [e.path] } }); }]] : [['Stage', 'plus', function () { return api('stage', { body: { op: 'stage', paths: [e.path] } }); }]];
    if (!isStaged && !e.conflict) acts.unshift([e.x === '?' ? 'Delete untracked file' : 'Discard changes', e.x === '?' ? 'trash' : 'undo', function () { discardFiles([e], false); return null; }]);
    acts.forEach(function (a) { row.append(btn('act', a[0], a[1], '', function (ev) { ev.stopPropagation(); var p = a[2](); if (p) p.then(afterGit).catch(fail); })); });
    el('span', 'st ' + letterClass(L === 'U' ? 'U' : L), L === '?' ? 'U' : L, row);
    var go = function () { if (L === 'D' && !isStaged) { openDiff(e.path, isStaged ? 'staged' : 'unstaged'); } else openDiff(e.path, isStaged ? 'staged' : (e.x === '?' ? 'untracked' : 'unstaged')); };
    row.addEventListener('click', go); row.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') go(); });
  }
  async function discardFiles(list, all) {
    var tr = list.filter(function (e) { return e.x !== '?' && !e.conflict; }), un = list.filter(function (e) { return e.x === '?'; }), lines = [];
    if (!tr.length && !un.length) { toast('Nothing to discard'); return; }
    if (tr.length) lines.push(plural(tr.length, 'changed file') + ' will go back to the last staged or committed version. Your edits to ' + (tr.length === 1 ? 'it' : 'them') + ' are lost.');
    if (un.length) lines.push(plural(un.length, 'new (untracked) file') + ' will be PERMANENTLY DELETED. ' + (un.length === 1 ? 'It is' : 'They are') + ' not in git, so ' + (un.length === 1 ? 'it' : 'they') + ' cannot be restored.');
    lines.push('Staged changes are not touched.');
    var onlyNew = !tr.length;
    var ok = await ask({ title: all ? 'Discard all changes?' : onlyNew ? 'Delete untracked file?' : 'Discard changes?', lines: lines, list: tr.concat(un).map(function (e) { return (e.x === '?' ? 'new  ' : 'edit ') + e.path; }), danger: true, confirm: onlyNew ? 'Delete ' + (un.length === 1 ? 'file' : plural(un.length, 'file')) : all ? 'Discard all' : 'Discard', check: un.length ? 'I understand that ' + plural(un.length, 'untracked file') + ' will be deleted for good' : null });
    if (!ok) return;
    var body = all ? { all: true, confirm: true, deleteUntracked: un.length > 0 } : { paths: tr.concat(un).map(function (e) { return e.path; }), confirm: true, deleteUntracked: un.length > 0 };
    try { var r = await api('discard', { body: body }); toast('Discarded ' + (r.restored || 0) + ' change' + (r.restored === 1 ? '' : 's') + (r.deleted ? ', deleted ' + plural(r.deleted, 'new file') : '')); } catch (x) { fail(x); }
    S.tree = {}; loadTree(S.sub); S.expanded.forEach(loadTree); afterGit(); reloadCleanTabs();
  }
  function afterGit() { loadStatus(); S.graph = null; if (S.panelTab === 'graph') loadGraph(); refreshDecos(); S.tabs.forEach(function (t) { if (t.kind === 'diff') refreshDiffTab(t); }); }
  function doCommit() {
    var msg = (commitMsg || '').trim(); if (!msg) { toast('Write a commit message first', true); return; }
    api('commit', { body: { message: msg } }).then(function (r) { commitMsg = ''; toast('Committed ' + r.head); afterGit(); }).catch(fail);
  }

  // ---------------------------------------------------------------- monaco
  var monacoReady = null;
  function loadMonaco() {
    if (monacoReady) return monacoReady;
    monacoReady = new Promise(function (res, rej) {
      window.MonacoEnvironment = { getWorkerUrl: function () { return BASE + 'monaco/worker.js'; } };
      require.config({ paths: { vs: BASE + 'monaco/vs' } });
      require(['vs/editor/editor.main'], function () { applyMonacoTheme(); try { registerImportNav(); } catch (e) { /* editor still works without import links */ } res(); }, rej);
    });
    return monacoReady;
  }

  // ---------------------------------------------------------------- import paths: Ctrl+click opens the file, hover shows what it is (like VS Code)
  var IMP_RE = /(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*|@import\s+(?:url\()?\s*|\bimport\s+type\s+[^'"]*\bfrom\s*|\bexport\s+(?:\*|\{[^}]*\})\s*from\s*|\burl\(\s*|\bjest\.mock\(\s*|\bvi\.mock\(\s*)(['"])([^'"\n]+)\1/g;
  var impCache = {};
  function impIsPath(s) { return /^(\.{1,2}(\/|$)|[@~#]\/)/.test(s); }
  function impTab(model) { for (var i = 0; i < S.tabs.length; i++) if (S.tabs[i].model === model) return S.tabs[i]; return null; }
  function impFind(model, line) {
    var txt = model.getLineContent(line), out = [], m; IMP_RE.lastIndex = 0;
    while ((m = IMP_RE.exec(txt))) { if (!impIsPath(m[2])) continue; var end = m.index + m[0].length - 1, start = end - m[2].length; out.push({ spec: m[2], from: start + 1, to: end + 1 }); }
    return out;
  }
  function impResolve(from, spec) {
    var key = S.project + '|' + S.wt + '|' + from + '|' + spec, c = impCache[key];
    if (c && Date.now() - c.at < 15000) return c.p;
    var p = api('resolve', { params: { from: from, spec: spec } }).catch(function () { return { found: false }; });
    impCache[key] = { at: Date.now(), p: p }; return p;
  }
  function impKb(n) { return n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(1) + ' MB'; }
  function impMd(s) { return String(s).replace(/[\\`*_{}\[\]()#+!<>|~]/g, '\\$&'); }
  function registerImportNav() {
    // The editor sees one file at a time, so "cannot find module" and type errors would all be false alarms: keep the syntax errors only.
    try {
      var tsl = monaco.languages.typescript || (monaco.typescript || {});
      [tsl.typescriptDefaults, tsl.javascriptDefaults].forEach(function (d) {
        if (!d) return;
        d.setDiagnosticsOptions({ noSemanticValidation: true, noSyntaxValidation: false, noSuggestionDiagnostics: true });
        d.setCompilerOptions({ target: tsl.ScriptTarget.ES2020, module: tsl.ModuleKind.ESNext, moduleResolution: tsl.ModuleResolutionKind.NodeJs, jsx: tsl.JsxEmit.Preserve, allowJs: true, allowNonTsExtensions: true });
      });
    } catch (e) { /* the editor keeps its defaults */ }
    var sel =['typescript', 'javascript', 'scss', 'css', 'less', 'html', 'json', 'vue', 'svelte', 'markdown', 'plaintext'];
    monaco.languages.registerLinkProvider(sel, {
      provideLinks: function (model) {
        var t = impTab(model); if (!t) return { links: [] };
        var links = [];
        for (var ln = 1, n = model.getLineCount(); ln <= n && ln < 4000; ln++) {
          if (model.getLineLength(ln) > 600) continue;
          impFind(model, ln).forEach(function (f) {
            links.push({ range: new monaco.Range(ln, f.from, ln, f.to), url: monaco.Uri.from({ scheme: 'wvopen', path: '/', query: JSON.stringify({ from: t.path, spec: f.spec }) }), tooltip: 'Open ' + f.spec + ' (Ctrl+click)' });
          });
        }
        return { links: links };
      }
    });
    monaco.editor.registerLinkOpener({
      open: function (uri) {
        if (uri.scheme !== 'wvopen') return false;
        var q; try { q = JSON.parse(uri.query); } catch (e) { return true; }
        impResolve(q.from, q.spec).then(function (r) { if (r.found) openFile(r.path); else toast('Cannot find a file for ' + q.spec, true); });
        return true;
      }
    });
    monaco.languages.registerHoverProvider(sel, {
      provideHover: function (model, pos) {
        var t = impTab(model); if (!t) return null;
        var hit = impFind(model, pos.lineNumber).filter(function (f) { return pos.column >= f.from && pos.column <= f.to; })[0]; if (!hit) return null;
        return impResolve(t.path, hit.spec).then(function (r) {
          var range = new monaco.Range(pos.lineNumber, hit.from, pos.lineNumber, hit.to);
          if (!r.found) return { range: range, contents: [{ value: '**' + impMd(hit.spec) + '**  \nNo file found for this path.' }] };
          var bits = [r.lang, impKb(r.size)]; if (r.lines) bits.push(plural(r.lines, 'line')); bits.push('changed ' + ago(r.mtime));
          var md = ['**' + impMd(r.path.split('/').pop()) + '**  \n`' + r.path + '`  \n' + bits.join(' · ')];
          if (r.default) md.push('Default export: `' + r.default + '`');
          if (r.exports && r.exports.length) md.push('Exports: ' + r.exports.map(function (x) { return '`' + x.replace(/`/g, '') + '`'; }).join(', ') + (r.moreExports ? ' and ' + r.moreExports + ' more' : ''));
          if (r.head) md.push('```\n' + r.head.replace(/```/g, "'''") + '\n```');
          md.push('Ctrl+click to open');
          return { range: range, contents: md.map(function (v) { return { value: v }; }) };
        });
      }
    });
  }

  // ---------------------------------------------------------------- Quick open (Ctrl+P): type part of a file name, Enter opens it
  var qoFiles = null, qoKey = '';
  function qoScore(path, q) {
    var name = path.slice(path.lastIndexOf('/') + 1).toLowerCase(), p = path.toLowerCase(), i = 0, sc = 0, last = -2;
    if (!q) return 1;
    if (name.indexOf(q) === 0) return 1000 - name.length; if (name.indexOf(q) > 0) return 800 - name.length; if (p.indexOf(q) >= 0) return 600 - p.length;
    var hay = q.indexOf('/') >= 0 ? p : name;
    for (var k = 0; k < hay.length && i < q.length; k++) if (hay[k] === q[i]) { sc += k === last + 1 ? 3 : 1; last = k; i++; }
    return i === q.length ? sc : 0;
  }
  async function quickOpen() {
    if (!S.project || document.querySelector('.qo-back')) return;
    var key = S.project + '|' + S.wt;
    var back = el('div', 'dlg-back qo-back', null, document.body), box = el('div', 'dlg qo', null, back), prev = document.activeElement;
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-label', 'Quick open');
    var inp = el('input', 'dlg-in', null, box); inp.type = 'text'; inp.placeholder = 'Go to file...'; inp.setAttribute('aria-label', 'File name'); inp.autocomplete = 'off'; inp.spellcheck = false;
    var list = el('div', 'qo-list', null, box); list.setAttribute('role', 'listbox'); var sel = 0, shown = [];
    function done() { document.removeEventListener('keydown', onKey, true); back.remove(); try { if (prev && prev.focus) prev.focus(); } catch (e) { /* gone */ } }
    function paint() {
      var q = inp.value.trim().toLowerCase(); list.replaceChildren();
      if (!qoFiles) { el('div', 'qo-none', 'Loading files...', list); return; }
      shown = qoFiles.map(function (f) { return [qoScore(f, q), f]; }).filter(function (x) { return x[0] > 0; }).sort(function (a, b) { return b[0] - a[0] || a[1].length - b[1].length; }).slice(0, 60).map(function (x) { return x[1]; });
      if (sel >= shown.length) sel = Math.max(0, shown.length - 1);
      if (!shown.length) el('div', 'qo-none', 'No matching file', list);
      shown.forEach(function (f, i) {
        var r = el('div', 'qo-row' + (i === sel ? ' on' : ''), null, list); r.setAttribute('role', 'option'); r.setAttribute('aria-selected', i === sel ? 'true' : 'false');
        el('span', 'qo-n', f.slice(f.lastIndexOf('/') + 1), r); el('span', 'qo-p', f.indexOf('/') >= 0 ? f.slice(0, f.lastIndexOf('/')) : '', r);
        r.addEventListener('mousedown', function (e) { e.preventDefault(); pick(i); });
      });
      var on = list.querySelector('.on'); if (on) on.scrollIntoView({ block: 'nearest' });
    }
    function pick(i) { var f = shown[i]; if (f) { done(); openFile(f); } }
    function onKey(e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); done(); }
      else if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(sel + 1, shown.length - 1); paint(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(sel - 1, 0); paint(); }
      else if (e.key === 'Enter') { e.preventDefault(); pick(sel); }
    }
    document.addEventListener('keydown', onKey, true);
    back.addEventListener('mousedown', function (e) { if (e.target === back) done(); });
    inp.addEventListener('input', function () { sel = 0; paint(); });
    inp.focus(); paint();
    if (!qoFiles || qoKey !== key) {
      try { var r = await api('files'); qoFiles = r.files || []; qoKey = key; if (r.truncated) toast('Only the first 20,000 files are listed.'); } catch (e) { done(); fail(e); return; }
      paint();
    }
  }
  document.addEventListener('keydown', function (e) { if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'p') { e.preventDefault(); quickOpen(); } });
  function edOpts() { return { automaticLayout: true, fontFamily: getComputedStyle(document.documentElement).getPropertyValue('--font-mono') || 'monospace', fontSize: 13, lineHeight: 20, minimap: { enabled: true }, scrollBeyondLastLine: false, renderWhitespace: 'selection', glyphMargin: false, lineDecorationsWidth: 12, smoothScrolling: true, bracketPairColorization: { enabled: true }, stickyScroll: { enabled: true } }; }
  function cur() { return S.tabs[S.active] || null; }
  function renderTabs() {
    var host = $('#tabs'); host.replaceChildren();
    S.tabs.forEach(function (t, i) {
      var d = el('div', 'tab' + (i === S.active ? ' on' : ''), null, host); d.setAttribute('role', 'tab'); d.setAttribute('aria-selected', i === S.active ? 'true' : 'false'); d.tabIndex = 0; d.title = t.path;
      d.append(ic(t.kind === 'diff' ? 'git' : 'file')); el('span', 'lbl', t.label, d); if (t.dirty) el('span', 'dot', null, d).title = 'unsaved';
      var x = btn('x', 'Close ' + t.label, 'x', '', function (e) { e.stopPropagation(); closeTab(i); }); x.querySelector('.i').style.cssText = 'width:11px;height:11px'; d.append(x);
      d.addEventListener('click', function () { activate(i); }); d.addEventListener('keydown', function (e) { if (e.key === 'Enter') activate(i); });
      d.addEventListener('auxclick', function (e) { if (e.button === 1) closeTab(i); });
    });
    renderCrumbs(); renderEmpty(); renderCl();
  }
  function renderEmpty() {
    var e = $('#empty'); e.hidden = !!cur(); e.replaceChildren();
    if (!cur()) { el('h2', '', S.project ? 'Open a file from the explorer' : 'Choose a project', e); el('div', '', 'Ctrl+S saves. The blame strip on the left shows who last changed each line.', e); }
  }
  function renderCrumbs() {
    var c = $('#crumbs'); c.replaceChildren(); var t = cur(); if (!t) return;
    var parts = [S.project + (S.wt ? ' / ' + S.wt.slice(0, 18) : '')].concat(t.path.split('/'));
    parts.forEach(function (p, i) { if (i) c.append(ic('chev')); el('span', i === parts.length - 1 ? 'now' : '', p, c); });
    el('span', 'sp', null, c);
    if (t.kind === 'file') el('span', '', (t.lang || 'text') + ' · ' + (t.enc || 'utf-8').toUpperCase() + ' · ' + (t.eol === 'crlf' ? 'CRLF' : 'LF'), c);
  }
  function renderCl() {
    var c = $('#cl'); c.replaceChildren(); var t = cur(); if (!t || t.kind !== 'file') return;
    c.append(btn('btn sm', 'Split editor', 'split', '', toggleSplit));
    c.append(btn('btn sm', 'Compare with HEAD', 'git', 'Compare with HEAD', function () { openDiff(t.path, 'unstaged'); }));
  }
  function showSurface(kind) {
    $('#mon').hidden = kind !== 'file'; $('#mon2').hidden = !(kind === 'file' && S.split); $('#dif').hidden = kind !== 'diff';
  }
  function activate(i) {
    S.active = i; var t = cur(); renderTabs();
    if (!t) { showSurface('none'); renderStatus(); return; }
    if (t.kind === 'file') {
      showSurface('file');
      if (!editor) { editor = monaco.editor.create($('#mon'), Object.assign(edOpts(), { model: t.model })); hookEditor(editor); }
      else editor.setModel(t.model);
      if (t.view) editor.restoreViewState(t.view);
      if (editor2) editor2.setModel(t.model);
      editor.focus(); refreshDecos();
    } else if (t.kind === 'info') { showSurface('none'); var e = $('#empty'); e.hidden = false; e.replaceChildren(); el('h2', '', t.label, e); el('div', '', t.msg, e); }
    else if (t.kind === 'diff') { showSurface('diff'); mountDiff(t); }
    renderStatus(); if (S.pane === 'exp') renderTreeOnly();
    if (P && t.kind === 'file') postContext();
  }
  function disposeTab(t) { if (t.model) t.model.dispose(); if (t.dm) { if (diffEd) { try { diffEd.setModel(null); } catch (e) { /* none */ } } t.dm.original.dispose(); t.dm.modified.dispose(); } }
  function closeTab(i) {
    var t = S.tabs[i]; if (t.dirty && !confirm(t.label + ' has unsaved changes. Close without saving?')) return;
    if (t.kind === 'file' && cur() === t && editor) { t.view = editor.saveViewState(); }
    disposeTab(t); S.tabs.splice(i, 1);
    if (S.active >= S.tabs.length) S.active = S.tabs.length - 1; else if (i < S.active) S.active--;
    if (S.active >= 0) activate(S.active); else { if (editor) editor.setModel(null); showSurface('none'); renderTabs(); renderStatus(); postContext(); }
  }
  function hookEditor(ed) {
    ed.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, saveCurrent);
    ed.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyP, quickOpen);
    ed.onDidChangeCursorPosition(function () { renderStatusPos(); inlineBlame(); });
    ed.onDidChangeCursorSelection(function () { clearTimeout(hookEditor.t); hookEditor.t = setTimeout(postContext, 400); });
    ed.onMouseDown(function (e) { if (e.target.type === monaco.editor.MouseTargetType.GUTTER_LINE_DECORATIONS && S.blame) blamePopover(e.target.position.lineNumber, e.event.browserEvent); });
  }
  async function openFile(path, o) {
    o = o || {}; await loadMonaco(); if (innerWidth <= 760) $('#side').classList.add('off');
    var i = S.tabs.findIndex(function (t) { return t.kind === 'file' && t.path === path; });
    if (i < 0) {
      var r; try { r = await api('file', { params: { path: path } }); } catch (e) { fail(e); return; }
      var t = { kind: 'file', path: path, label: path.split('/').pop(), dirty: false };
      if (r.binary || r.tooBig) { t.kind = 'info'; t.msg = r.binary ? 'This is a binary file (' + r.size + ' bytes). Use "Open in VS Code" to view it.' : 'This file is larger than the 2 MB limit of the editor here.'; }
      else {
        t.mtime = r.mtime; t.enc = r.encoding; t.eol = r.eol;
        t.model = monaco.editor.createModel(r.content, undefined, monaco.Uri.from({ scheme: 'wv', path: '/' + (S.wt ? S.wt + '/' : '') + path }));
        if (r.eol === 'crlf') t.model.setEOL(monaco.editor.EndOfLineSequence.CRLF);
        t.lang = t.model.getLanguageId(); t.ver = t.model.getAlternativeVersionId();
        t.model.onDidChangeContent(function () { var d = t.model.getAlternativeVersionId() !== t.ver; if (d !== t.dirty) { t.dirty = d; renderTabs(); } t.stale = true; clearTimeout(t.dt); t.dt = setTimeout(function () { if (cur() === t) refreshDecos(true); }, 700); });
      }
      S.tabs.push(t); i = S.tabs.length - 1;
    }
    if (cur() && cur().kind === 'file' && editor) cur().view = editor.saveViewState();
    activate(i);
    if (o.line && editor) { editor.revealLineInCenter(o.line); editor.setPosition({ lineNumber: o.line, column: 1 }); }
  }
  async function saveCurrent(overwrite) {
    var t = cur(); if (!t || t.kind !== 'file') return;
    try {
      var r = await api('file', { body: { path: t.path, content: t.model.getValue(), encoding: t.enc, mtime: overwrite === true ? '' : t.mtime } });
      t.mtime = r.mtime; t.ver = t.model.getAlternativeVersionId(); t.dirty = false; renderTabs(); toast('Saved ' + t.label); loadStatus(); S.graph = null; refreshDecos();
    } catch (e) {
      if (e.status === 409 && confirm(e.message + '\n\nOverwrite the file on disk with your version?')) return saveCurrent(true);
      fail(e);
    }
  }
  function toggleSplit() {
    S.split = !S.split; var t = cur();
    if (S.split) { $('#mon2').hidden = false; if (!editor2) editor2 = monaco.editor.create($('#mon2'), Object.assign(edOpts(), { minimap: { enabled: false }, model: t && t.model })); else if (t) editor2.setModel(t.model); }
    else { $('#mon2').hidden = true; }
    if (editor) editor.layout(); if (editor2) editor2.layout();
  }

  // ---------------------------------------------------------------- blame and change decorations
  var decoIds = [], inlineIds = [], blameData = null, hunks = [];
  function ago(sec) { var d = Math.max(0, Date.now() / 1000 - sec), u = [[31536000, 'year'], [2592000, 'month'], [604800, 'week'], [86400, 'day'], [3600, 'hour'], [60, 'minute']]; for (var i = 0; i < u.length; i++) if (d >= u[i][0]) { var n = Math.floor(d / u[i][0]); return n + ' ' + u[i][1] + (n > 1 ? 's' : '') + ' ago'; } return 'just now'; }
  async function refreshDecos(light) {
    var t = cur(); if (!t || t.kind !== 'file' || !editor) return;
    try {
      if (!light) {
        var d = await api('diff', { params: { path: t.path, vs: 'head' } }); hunks = [];
        d.diff.split('\n').forEach(function (ln) { var m = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/.exec(ln); if (m) hunks.push([+m[1], m[2] === undefined ? 1 : +m[2]]); });
        blameData = S.blame ? await api('blame', { params: { path: t.path } }) : null; t.blame = blameData;
      }
    } catch (e) { blameData = null; }
    if (cur() !== t) return;
    var decos = [], total = t.model.getLineCount();
    hunks.forEach(function (h) { var s = h[0], n = h[1]; if (n === 0) return; decos.push({ range: new monaco.Range(s, 1, Math.min(total, s + n - 1), 1), options: { isWholeLine: true, className: 'ws-chg' } }); });
    if (S.blame && blameData && blameData.tracked && !t.dirty) {
      var times = Object.keys(blameData.commits).map(function (k) { return blameData.commits[k].time; }).sort(function (a, b) { return a - b; });
      blameData.lines.forEach(function (sha, i) {
        if (i >= total) return; var c = blameData.commits[sha], newc = /^0+$/.test(sha), rank = times.length > 1 ? times.indexOf(c.time) / (times.length - 1) : 1, cls = newc ? 'bhx' : 'bh' + Math.min(4, Math.floor((1 - rank) * 5));
        decos.push({ range: new monaco.Range(i + 1, 1, i + 1, 1), options: { linesDecorationsClassName: 'bh ' + cls, hoverMessage: { value: newc ? '**Not committed yet**' : '`' + sha.slice(0, 8) + '` ' + c.author + ' · ' + ago(c.time) + '  \n' + c.summary.replace(/[\\`*_{}\[\]()#+!<>-]/g, '\\$&') } } });
      });
    }
    decoIds = editor.deltaDecorations(decoIds, decos); inlineBlame();
  }
  function inlineBlame() {
    if (!editor) return; var t = cur(), ln = editor.getPosition() && editor.getPosition().lineNumber, opts = [];
    if (S.blame && t && t.blame && t.blame.tracked && !t.dirty && ln) { var sha = t.blame.lines[ln - 1], c = sha && t.blame.commits[sha]; if (c) { var txt = /^0+$/.test(sha) ? 'You · uncommitted' : c.author + ' · ' + ago(c.time) + ' · ' + c.summary; opts.push({ range: new monaco.Range(ln, 1, ln, 1), options: { after: { content: txt, inlineClassName: 'ibl' } } }); } }
    inlineIds = editor.deltaDecorations(inlineIds, opts);
  }
  function blamePopover(line, ev) {
    var t = cur(); if (!t || !t.blame || !t.blame.tracked) return; var sha = t.blame.lines[line - 1], c = sha && t.blame.commits[sha]; if (!c) return;
    var anchor = { getBoundingClientRect: function () { return { left: ev.clientX, bottom: ev.clientY + 8, top: ev.clientY - 8 }; } };
    openPop(anchor, function (pop) {
      var b = el('div', 'bl', null, pop);
      if (/^0+$/.test(sha)) { el('b', '', 'Not committed yet', b); el('span', 'muted', 'This line has changes that are not in any commit.', b); return; }
      el('b', '', c.author, b); el('span', 'muted', ago(c.time) + ' · ' + sha.slice(0, 8), b); el('span', '', c.summary, b);
      var row = el('div', 'row', null, b); row.append(btn('btn sm', '', '', 'Open commit', function () { closePop(); showCommit(sha); }), btn('btn sm', '', '', 'File history', function () { closePop(); loadHistory({ path: t.path }); }), btn('btn sm', '', '', 'Line history', function () { closePop(); loadHistory({ path: t.path, line: line + ',' + line }); }));
    });
  }

  // ---------------------------------------------------------------- diff
  function dmKey(path, mode) { return mode + ':' + path; }
  async function openDiff(path, mode, extra) {
    await loadMonaco(); extra = extra || {};
    var key = extra.sha ? 'c:' + extra.sha + ':' + path : dmKey(path, mode), i = S.tabs.findIndex(function (t) { return t.key === key; });
    if (i < 0) { var t = { kind: 'diff', key: key, path: path, mode: mode, sha: extra.sha, label: path.split('/').pop() + (extra.sha ? ' @ ' + extra.sha.slice(0, 7) : mode === 'staged' ? ' (staged)' : ' (diff)'), dirty: false }; if (!(await loadDiffModels(t))) return; S.tabs.push(t); i = S.tabs.length - 1; }
    activate(i);
  }
  async function loadDiffModels(t) {
    try {
      var o, m;
      if (t.sha) { o = (await api('blob', { params: { ref: t.sha + '^', path: t.path } })).content; m = (await api('blob', { params: { ref: t.sha, path: t.path } })).content; }
      else if (t.mode === 'staged') { o = (await api('blob', { params: { ref: 'HEAD', path: t.path } })).content; m = (await api('blob', { params: { ref: ':', path: t.path } })).content; }
      else { o = t.mode === 'untracked' ? '' : (await api('blob', { params: { ref: ':', path: t.path } })).content; var f = await api('file', { params: { path: t.path } }).catch(function () { return { content: '' }; }); m = f.content || ''; }
      var uri = function (k) { return monaco.Uri.from({ scheme: 'wvd', path: '/' + k + '/' + Math.random().toString(36).slice(2) + '/' + t.path }); };
      t.oldDm = t.dm;
      t.dm = { original: monaco.editor.createModel(o, undefined, uri('a')), modified: monaco.editor.createModel(m, undefined, uri('b')) };
      return true;
    } catch (e) { fail(e); return false; }
  }
  async function refreshDiffTab(t) { if (!t.dm || t.sha) return; if (await loadDiffModels(t)) { if (cur() === t && diffEd) diffEd.setModel(t.dm); if (t.oldDm) { t.oldDm.original.dispose(); t.oldDm.modified.dispose(); t.oldDm = null; } } }
  var hunkIdx = 0;
  function mountDiff(t) {
    var host = $('#dif'); host.replaceChildren(); var wrap = el('div', 'dhost', null, host);
    var hd = el('div', 'dhead', null, wrap); hd.append(ic('file')); el('strong', 'mono', t.path, hd).style.fontWeight = '500';
    el('span', 'chip', t.sha ? t.sha.slice(0, 7) + '^ ↔ ' + t.sha.slice(0, 7) : t.mode === 'staged' ? 'HEAD ↔ Index' : t.mode === 'untracked' ? 'New file' : 'Index ↔ Working tree', hd); el('span', 'sp', null, hd);
    hd.append(btn('btn sm', 'Previous change', '', 'Prev', function () { stepHunk(-1); }), btn('btn sm', 'Next change', '', 'Next', function () { stepHunk(1); }));
    if (!t.sha) {
      if (t.mode === 'staged') hd.append(btn('btn sm', 'Unstage this hunk', 'x', 'Unstage hunk', function () { hunkOp(t, 'unstage'); }));
      else { hd.append(btn('btn sm pri', 'Stage this hunk', 'plus', 'Stage hunk', function () { hunkOp(t, 'stage'); }), btn('btn sm', 'Revert this hunk', 'sync', 'Revert hunk', function () { hunkOp(t, 'revert'); })); }
    }
    var dm = el('div', 'dmon', null, wrap);
    if (diffEd) { diffEd.dispose(); diffEd = null; }
    diffEd = monaco.editor.createDiffEditor(dm, Object.assign(edOpts(), { renderSideBySide: true, originalEditable: false, readOnly: t.mode !== 'unstaged' && t.mode !== 'untracked' || !!t.sha, renderIndicators: true, ignoreTrimWhitespace: false, renderOverviewRuler: true, enableSplitViewResizing: true }));
    diffEd.setModel(t.dm); hunkIdx = 0;
    var mo = diffEd.getModifiedEditor(); mo.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, function () { saveDiffSide(t); });
    t.dm.modified.onDidChangeContent(function () { if (!t.sha && t.mode === 'unstaged') { var d = true; if (d !== t.dirty) { t.dirty = d; renderTabs(); } } });
  }
  async function saveDiffSide(t) {
    if (t.sha || t.mode !== 'unstaged' && t.mode !== 'untracked') return;
    try { var f = await api('file', { body: { path: t.path, content: t.dm.modified.getValue() } }); t.dirty = false; renderTabs(); toast('Saved ' + t.label); afterGit(); } catch (e) { fail(e); }
  }
  function changes() { return (diffEd && diffEd.getLineChanges()) || []; }
  function stepHunk(d) { var c = changes(); if (!c.length) return; hunkIdx = (hunkIdx + d + c.length) % c.length; var ln = c[hunkIdx].modifiedStartLineNumber || 1; var mo = diffEd.getModifiedEditor(); mo.revealLineInCenter(ln); mo.setPosition({ lineNumber: ln, column: 1 }); }
  function hunkAtCursor() {
    var c = changes(), mo = diffEd.getModifiedEditor(), ln = mo.getPosition().lineNumber; if (!c.length) return null;
    var hit = c.findIndex(function (x) { return x.modifiedEndLineNumber ? ln >= x.modifiedStartLineNumber && ln <= x.modifiedEndLineNumber : ln === x.modifiedStartLineNumber || ln === x.modifiedStartLineNumber + 1; });
    if (hit < 0) hit = Math.min(hunkIdx, c.length - 1); return c[hit];
  }
  function buildPatch(path, oText, mText, c) {
    function lines(s) { var a = s.split('\n'); if (a.length && a[a.length - 1] === '') a.pop(); return a; }
    var o = lines(oText), m = lines(mText);
    var delStart = c.originalEndLineNumber === 0 ? c.originalStartLineNumber + 1 : c.originalStartLineNumber, delCount = c.originalEndLineNumber === 0 ? 0 : c.originalEndLineNumber - c.originalStartLineNumber + 1;
    var addStart = c.modifiedEndLineNumber === 0 ? c.modifiedStartLineNumber + 1 : c.modifiedStartLineNumber, addCount = c.modifiedEndLineNumber === 0 ? 0 : c.modifiedEndLineNumber - c.modifiedStartLineNumber + 1;
    var cb = Math.min(3, delStart - 1), ca = Math.min(3, Math.max(0, o.length - (delStart - 1 + delCount)));
    var body = [];
    for (var i = delStart - 1 - cb; i < delStart - 1; i++) body.push(' ' + o[i]);
    for (i = 0; i < delCount; i++) body.push('-' + o[delStart - 1 + i]);
    for (i = 0; i < addCount; i++) body.push('+' + m[addStart - 1 + i]);
    for (i = 0; i < ca; i++) body.push(' ' + o[delStart - 1 + delCount + i]);
    var oldLen = cb + delCount + ca, newLen = cb + addCount + ca;
    return 'diff --git a/' + path + ' b/' + path + '\n--- a/' + path + '\n+++ b/' + path + '\n@@ -' + (delStart - cb) + ',' + oldLen + ' +' + (addStart - cb) + ',' + newLen + ' @@\n' + body.join('\n') + '\n';
  }
  function hunkOp(t, op) {
    var c = hunkAtCursor(); if (!c) { toast('No change to act on', true); return; }
    if (t.dirty && t.mode === 'unstaged') { toast('Save the file first (Ctrl+S): the hunk is taken from what is on disk', true); return; }
    var patch = buildPatch(t.path, t.dm.original.getValue(), t.dm.modified.getValue(), c);
    if (op === 'revert' && !confirm('Discard this change in ' + t.path + '? This cannot be undone.')) return;
    api('hunk', { body: { path: t.path, op: op, patch: patch, confirm: op === 'revert' ? true : undefined } }).then(function () { toast(op === 'stage' ? 'Hunk staged' : op === 'unstage' ? 'Hunk unstaged' : 'Hunk reverted'); afterGit(); S.tabs.forEach(function (x) { if (x.kind === 'file' && x.path === t.path && op === 'revert') reloadFile(x); }); }).catch(fail);
  }
  async function reloadFile(t) { try { var r = await api('file', { params: { path: t.path } }); t.model.setValue(r.content); t.ver = t.model.getAlternativeVersionId(); t.dirty = false; t.mtime = r.mtime; renderTabs(); } catch (e) { /* ignore */ } }

  // ---------------------------------------------------------------- panel: terminal, graph, history
  var PT = [['term', 'Terminal'], ['graph', 'Commit graph'], ['hist', 'History']];
  function renderPanelTabs() {
    var h = $('#ptabs'); h.replaceChildren();
    PT.forEach(function (p) { var b = el('button', '', p[1], h); b.type = 'button'; b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', S.panelTab === p[0] ? 'true' : 'false'); b.addEventListener('click', function () { showPanel(p[0]); }); });
    el('span', 'sp', null, h); var tb = el('span', 'tb', null, h);
    if (S.panelTab === 'term') { tb.append(btn('btn ghost sm', 'New terminal', '', 'New', function () { newTerminal(); }), btn('btn ghost sm', 'Restart this terminal', 'sync', 'Restart', function () { resetTerminal(); }), btn('btn ghost sm', 'Kill this terminal', '', 'Kill', function () { if (T.cur) killRec(T.cur); }), btn('btn ghost sm', 'Clear the screen and scrollback', '', 'Clear', function () { if (T.cur) { T.cur.term.clear(); T.cur.term.focus(); } })); }
    tb.append(btn('btn ghost sm', 'Hide panel', 'chev', '', function () { togglePanel(false); }));
  }
  function togglePanel(on) { $('#ws').classList.toggle('no-panel', !on); store('panel', on ? '1' : '0'); renderStatus(); }
  function showPanel(name) {
    S.panelTab = name; store('ptab', name); togglePanel(true); renderPanelTabs();
    ['term', 'graph', 'hist'].forEach(function (n) { var v = $('#pv-' + n); if (v) v.classList.toggle('on', n === name); });
    if (name === 'term') startTerminal(); if (name === 'graph') loadGraph(); if (name === 'hist' && !S.hist) loadHistory({});
  }
  // ---- side bar width: a thin drag handle on the right edge of the side bar (same idea as the panel's handle above)
  // 200-600 px, never so wide that the editor drops under 360 px; saved in localStorage ('sw'); the saved width is also set before first paint by a tiny script in index.html.
  var SIDE = { min: 200, max: 600, def: 288, editorMin: 360, rail: 44 };
  function sideLimit() { var w = document.documentElement.clientWidth || innerWidth; return Math.max(SIDE.min, Math.min(SIDE.max, w - SIDE.rail - SIDE.editorMin)); }
  function sidePref() { var v = parseInt(store('sw'), 10); return v >= SIDE.min && v <= SIDE.max ? v : SIDE.def; }
  function relayout() {
    if (relayout.q) return; relayout.q = true;
    requestAnimationFrame(function () { relayout.q = false; try { if (editor) editor.layout(); if (editor2) editor2.layout(); } catch (e) { /* editor not ready */ } fitTerm(); });
  }
  function applySide(px, save) {
    var w = Math.round(Math.max(SIDE.min, Math.min(sideLimit(), px)));
    document.documentElement.style.setProperty('--sidew', w + 'px');
    var g = $('#vgrip'); if (g) { g.setAttribute('aria-valuenow', String(w)); g.setAttribute('aria-valuemax', String(sideLimit())); g.setAttribute('aria-valuetext', w + ' pixels'); }
    if (save) store('sw', w === SIDE.def ? null : String(w));
    relayout(); return w;
  }
  function curSide() { var v = parseInt(getComputedStyle(document.documentElement).getPropertyValue('--sidew'), 10); return v > 0 ? v : SIDE.def; }
  function initGrips() {
    var g = $('#vgrip'), sh = $('#dshield'); if (!g) return;
    g.setAttribute('aria-valuemin', String(SIDE.min)); applySide(sidePref(), false);
    var drag = null, pend = null;
    function end(e) {
      if (!drag) return; var id = drag.id; if (drag.raf) cancelAnimationFrame(drag.raf); if (pend != null) applySide(pend - $('#ws').getBoundingClientRect().left - SIDE.rail, false); drag = null; pend = null;
      g.classList.remove('drag'); sh.hidden = true; document.documentElement.classList.remove('dragging'); if (P) P.postMessage({ type: 'ws-drag', on: false }, location.origin);
      try { if (g.hasPointerCapture(id)) g.releasePointerCapture(id); } catch (x) { /* gone */ }
      store('sw', curSide() === SIDE.def ? null : String(curSide())); relayout();
    }
    g.addEventListener('pointerdown', function (e) {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      e.preventDefault(); drag = { id: e.pointerId }; try { g.setPointerCapture(e.pointerId); } catch (x) { /* not capturable */ }
      g.classList.add('drag'); sh.hidden = false; document.documentElement.classList.add('dragging'); g.focus({ preventScroll: true });
      if (P) P.postMessage({ type: 'ws-drag', on: true }, location.origin);   // the dashboard puts its own shield over the chat webview, which would swallow the pointer
    });
    // moves arrive through pointer capture, or through the shield above the editor and terminal when capture is not granted
    function move(e) {
      if (!drag) return; pend = e.clientX;
      if (drag.raf) return; drag.raf = requestAnimationFrame(function () { if (!drag) return; drag.raf = 0; if (pend != null) applySide(pend - $('#ws').getBoundingClientRect().left - SIDE.rail, true); });
    }
    g.addEventListener('pointermove', move); sh.addEventListener('pointermove', move);
    ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(function (k) { g.addEventListener(k, end); });
    sh.addEventListener('pointerup', end); sh.addEventListener('pointercancel', end);
    window.addEventListener('blur', end);
    window.addEventListener('message', function (e) { if (!drag || e.origin !== location.origin || !e.data) return; if (e.data.type === 'ws-drag-move') move({ clientX: +e.data.x || 0 }); else if (e.data.type === 'ws-drag-end') end(); });
    g.addEventListener('dblclick', function () { applySide(SIDE.def, true); });
    g.addEventListener('keydown', function (e) {
      var c = curSide();
      if (e.key === 'ArrowRight') c += 16; else if (e.key === 'ArrowLeft') c -= 16; else if (e.key === 'Home' || e.key === 'End' || e.key === 'Enter') c = SIDE.def; else return;
      e.preventDefault(); applySide(c, true);
    });
    window.addEventListener('resize', function () { applySide(sidePref(), false); relayout(); });
  }
  function initPanel() {
    var pb = $('#pbody'); ['term', 'graph', 'hist'].forEach(function (n) { var v = el('div', 'pv' + (n === 'term' ? ' term' : '') + (n === 'hist' ? ' hist' : ''), null, pb); v.id = 'pv-' + n; });
    var ph = parseInt(store('ph') || (innerWidth <= 760 ? '150' : '220'), 10); $('#ws').style.setProperty('--panelh', Math.max(120, Math.min(ph, innerHeight - 200)) + 'px');
    var sp = $('#hsplit'), drag = false;
    sp.addEventListener('pointerdown', function (e) { drag = true; sp.setPointerCapture(e.pointerId); });
    sp.addEventListener('pointermove', function (e) { if (!drag) return; var h = Math.max(100, Math.min(innerHeight - 220, innerHeight - e.clientY - 26)); $('#ws').style.setProperty('--panelh', h + 'px'); store('ph', String(Math.round(h))); fitTerm(); });
    sp.addEventListener('pointerup', function () { drag = false; fitTerm(); });
    sp.addEventListener('keydown', function (e) { var h = parseInt(getComputedStyle($('#ws')).getPropertyValue('--panelh'), 10) || 200; if (e.key === 'ArrowUp') h += 20; else if (e.key === 'ArrowDown') h -= 20; else return; e.preventDefault(); $('#ws').style.setProperty('--panelh', Math.max(100, h) + 'px'); fitTerm(); });
    $('#ws').classList.toggle('no-panel', store('panel') === '0');
    S.panelTab = store('ptab') || 'term'; if (!PT.some(function (p) { return p[0] === S.panelTab; })) S.panelTab = 'term';
    renderPanelTabs(); showPanel(S.panelTab); if (store('panel') === '0') togglePanel(false);
  }
  // ---- terminal: a real pseudo console (ConPTY) behind /api/ws/pty/*, see wv_workspace.py and wv_pty.py.
  // The shell does its own line editing, history, Tab completion and Ctrl+C; this page only forwards raw keystrokes (xterm onData),
  // resize events, and renders the byte stream. Several terminals (tabs) per project; a reload reattaches by id (sessionStorage)
  // and replays the server's ring buffer as scrollback.
  var T = { list: [], cur: null, key: '', loading: null };
  var term = null; // kept for the theme hook below
  function tkey() { return S.project + '|' + S.wt; }
  function savedIds() { try { return JSON.parse(sessionStorage.getItem('wvws.terms.' + T.key) || '[]'); } catch (e) { return []; } }
  function saveIds() { try { sessionStorage.setItem('wvws.terms.' + T.key, JSON.stringify(T.list.map(function (r) { return r.id; }))); } catch (e) { /* private mode */ } }
  function monoStack() { var v = getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim(); return '"Cascadia Mono","Cascadia Code",Consolas,' + (v ? v + ',' : '') + '"Courier New",monospace'; }
  function applyTermTheme() { T.list.forEach(function (r) { if (r.term) r.term.options.theme = termTheme(); }); }
  function curTerm() { return T.cur && T.cur.term; }
  function fitTerm() {
    var r = T.cur; if (!r || !r.term || !$('#pv-term').classList.contains('on')) return;
    try { var host = r.host; if (!host.clientWidth || !host.clientHeight) return; r.fit.fit(); } catch (e) { /* hidden */ }
  }
  var fitQueued = false;
  function fitSoon() { if (fitQueued) return; fitQueued = true; requestAnimationFrame(function () { fitQueued = false; fitTerm(); }); }
  // copy: Clipboard API, then a hidden textarea + execCommand (the page is an iframe inside Electron and may lack clipboard-write),
  // then the parent page / Electron bridge. Resolves to true when one of them worked.
  function legacyCopy(s) { try { var a = document.createElement('textarea'); a.value = s; a.setAttribute('readonly', ''); a.style.cssText = 'position:fixed;top:0;left:0;opacity:0'; document.body.append(a); a.select(); var ok = document.execCommand('copy'); a.remove(); return !!ok; } catch (e) { return false; } }
  function copyText(s, quiet) {
    if (!s) return Promise.resolve(false);
    var done = function (ok) {
      if (!ok && P) { try { P.postMessage({ type: 'ws-clipboard', text: s }, location.origin); ok = true; } catch (e) { /* none */ } }
      if (!quiet || !ok) termToast(ok ? s.length + (s.length === 1 ? ' character' : ' characters') + ' copied to clipboard' : 'Copy failed', !ok);
      return ok;
    };
    var fb = function () { var ok = legacyCopy(s); if (T.cur && T.cur.term) { try { T.cur.term.focus(); } catch (e) { /* ok */ } } return done(ok); };
    try { return navigator.clipboard.writeText(s).then(function () { return done(true); }, fb); } catch (e) { return Promise.resolve(fb()); }
  }
  var toastTimer = 0;
  function termToast(msg, bad) {
    var host = $('#pv-term .tt-toast'); if (!host) return;
    host.textContent = msg; host.classList.toggle('bad', !!bad); host.classList.add('on'); clearTimeout(toastTimer); toastTimer = setTimeout(function () { host.classList.remove('on'); }, 1500);
  }
  function copyOnSelect() { return store('copysel') !== '0'; }
  function pasteInto(r) {
    try { navigator.clipboard.readText().then(function (x) { if (x) r.term.paste(x); }).catch(function () { toast('Press Ctrl+V to paste (the browser blocked reading the clipboard)', true); }); } catch (e) { /* none */ }
  }
  function b64bytes(s) { var b = atob(s), n = b.length, u = new Uint8Array(n); for (var i = 0; i < n; i++) u[i] = b.charCodeAt(i); return u; }
  function sleep(ms) { return new Promise(function (res) { setTimeout(res, ms); }); }
  function authH() { var t = tok(); return t ? { Authorization: 'Bearer ' + t } : {}; }

  function makeRec(info) {
    var body = $('#pv-term .tt-body');
    var r = { id: info.id, title: info.title || 'terminal', shell: info.shell, cwd: info.cwd, alive: true, pos: 0, q: '', flight: false, pending: 0, gone: false, host: el('div', 'tt-host', null, body), abort: null, key: T.key };
    var t = new Terminal({ fontFamily: monoStack(), fontSize: 13, lineHeight: 1.1, cursorBlink: true, scrollback: 10000, allowProposedApi: true, macOptionIsMeta: true, minimumContrastRatio: 3, theme: termTheme(), cols: info.cols || 120, rows: info.rows || 30 });
    r.term = t; r.fit = new FitAddon.FitAddon(); t.loadAddon(r.fit);
    try { t.loadAddon(new WebLinksAddon.WebLinksAddon(function (e, uri) { window.open(uri, '_blank', 'noopener'); })); } catch (e) { /* addon missing */ }
    try { var u = new Unicode11Addon.Unicode11Addon(); t.loadAddon(u); t.unicode.activeVersion = '11'; } catch (e) { /* addon missing */ }
    r.host.classList.add('on'); t.open(r.host);
    try { var gl = new WebglAddon.WebglAddon(); gl.onContextLoss(function () { gl.dispose(); }); t.loadAddon(gl); } catch (e) { /* software renderer */ }
    t.onData(function (d) { if (!r.alive) { if (d === '\r') restartRec(r); return; } sendIn(r, d); });
    t.onResize(function () { sendSize(r); });
    var selTimer = 0; r.lastCopied = ''; t.onSelectionChange(function () { clearTimeout(selTimer); if (!t.hasSelection()) { r.lastCopied = ''; return; } selTimer = setTimeout(function () { var s = t.getSelection(); if (!s || !copyOnSelect() || s === r.lastCopied) return; r.lastCopied = s; copyText(s); }, 150); });
    t.attachCustomKeyEventHandler(function (e) {
      if (e.type !== 'keydown') return true;
      var k = (e.key || '').toLowerCase(), mod = e.ctrlKey || e.metaKey;
      if (mod && k === 'c' && (e.shiftKey || t.hasSelection())) { e.preventDefault(); copyText(t.getSelection()); return false; }
      if (mod && k === 'v') return false; // the browser's own paste event reaches xterm (bracketed paste when the shell asks for it)
      return true;
    });
    r.host.addEventListener('contextmenu', function (e) { e.preventDefault(); if (t.hasSelection()) { copyText(t.getSelection()); } else pasteInto(r); });
    r.host.addEventListener('mousedown', function () { setTimeout(function () { t.focus(); }, 0); });
    return r;
  }
  function showRec(r) {
    T.cur = r; term = r.term;
    T.list.forEach(function (x) { x.host.classList.toggle('on', x === r); });
    renderTermBar();
    requestAnimationFrame(function () { fitTerm(); try { r.term.focus(); } catch (e) { /* hidden */ } sendSize(r, true); });
  }
  function renderTermBar() {
    var bar = $('#pv-term .tt-bar'); if (!bar) return; bar.replaceChildren();
    T.list.forEach(function (r) {
      var b = el('span', 'tt-tab' + (r === T.cur ? ' on' : '') + (r.alive ? '' : ' dead'), null, bar); b.setAttribute('role', 'tab'); b.title = r.shell + ' · ' + r.cwd;
      var l = el('button', 'tt-name', r.title, b); l.type = 'button'; l.addEventListener('click', function () { showRec(r); });
      var x = el('button', 'tt-x', '\u00d7', b); x.type = 'button'; x.setAttribute('aria-label', 'Close ' + r.title); x.addEventListener('click', function () { killRec(r); });
    });
    var n = el('button', 'tt-new', '+', bar); n.type = 'button'; n.title = 'New terminal'; n.setAttribute('aria-label', 'New terminal'); n.addEventListener('click', function () { newTerminal(); });
    var g = el('button', 'tt-gear', '\u2699', bar); g.type = 'button'; g.title = 'Terminal settings'; g.setAttribute('aria-label', 'Terminal settings'); g.setAttribute('aria-haspopup', 'true');
    g.addEventListener('click', function (e) { e.stopPropagation(); toggleGear(g); });
    var empty = $('#pv-term .tt-empty'); if (empty) empty.hidden = T.list.length > 0;
  }
  function toggleGear(anchor) {
    var old = $('#pv-term .tt-menu'); if (old) { old.remove(); return; }
    var m = el('div', 'tt-menu', null, $('#pv-term')); m.setAttribute('role', 'menu');
    var lab = el('label', '', null, m); var cb = el('input', '', null, lab); cb.type = 'checkbox'; cb.checked = copyOnSelect(); lab.append(document.createTextNode(' Copy on select'));
    cb.addEventListener('change', function () { store('copysel', cb.checked ? '1' : '0'); });
    var close = function (e) { if (!m.contains(e.target)) { m.remove(); document.removeEventListener('mousedown', close, true); } };
    setTimeout(function () { document.addEventListener('mousedown', close, true); }, 0);
  }
  // ---- input (ordered, one request in flight, big pastes cut in pieces), resize
  function sendIn(r, d) { r.q += d; if (!r.flight) flushIn(r); }
  async function flushIn(r) {
    r.flight = true;
    while (r.q && !r.gone) {
      var n = Math.min(r.q.length, 8000); if (n < r.q.length && /[\ud800-\udbff]/.test(r.q[n - 1])) n--;
      var chunk = r.q.slice(0, n); r.q = r.q.slice(n);
      try { await api('pty/write', { body: { id: r.id, data: chunk } }); } catch (e) { if (e.status === 404 || e.status === 410) { markDead(r, e.message); r.q = ''; } else { r.term.write('\r\n\x1b[31m[' + e.message + ']\x1b[0m\r\n'); } }
    }
    r.flight = false;
  }
  var sizeTimers = new WeakMap();
  function sendSize(r, force) {
    if (!r.alive || r.gone) return;
    clearTimeout(sizeTimers.get(r));
    sizeTimers.set(r, setTimeout(function () {
      var c = r.term.cols, ro = r.term.rows; if (!force && r.sent === c + 'x' + ro) return; r.sent = c + 'x' + ro;
      api('pty/resize', { body: { id: r.id, cols: c, rows: ro } }).catch(function () { /* gone */ });
    }, force ? 0 : 90));
  }
  function markDead(r, msg) {
    if (!r.alive) return; r.alive = false;
    r.term.write('\r\n\x1b[2m[' + (msg || 'process ended') + ' \u2014 press Enter to start a new shell]\x1b[0m\r\n'); renderTermBar();
  }
  // ---- output stream: fetch + text/event-stream frames (the token is a header, never in a URL); reconnects from the last offset
  async function attach(r) {
    r.abort = new AbortController(); var sig = r.abort.signal, tries = 0, dec = new TextDecoder();
    while (!sig.aborted && !r.gone) {
      try {
        var resp = await fetch('/api/ws/pty/stream?' + new URLSearchParams({ id: r.id, since: String(r.pos) }), { headers: authH(), signal: sig });
        if (!resp.ok) { if (resp.status === 404 || resp.status === 401 || resp.status === 403) { r.gone = true; markDead(r, resp.status === 404 ? 'terminal closed' : 'not signed in'); return; } throw new Error('stream ' + resp.status); }
        tries = 0; var rd = resp.body.getReader(), buf = '';
        for (;;) {
          var x = await rd.read(); if (x.done) break;
          buf += dec.decode(x.value, { stream: true });
          var cut; while ((cut = buf.indexOf('\n\n')) >= 0) { var fr = buf.slice(0, cut); buf = buf.slice(cut + 2); if (frame(r, fr)) return; }
          while (r.pending > 3000000 && !sig.aborted) await sleep(15); // let xterm catch up with a flood
        }
      } catch (e) { if (sig.aborted) return; }
      if (sig.aborted || r.gone) return;
      await sleep(Math.min(5000, 600 * (++tries)));
    }
  }
  function frame(r, fr) {
    var ev = 'message', data = '', id = null;
    fr.split('\n').forEach(function (ln) { if (ln.startsWith('event: ')) ev = ln.slice(7); else if (ln.startsWith('data: ')) data += ln.slice(6); else if (ln.startsWith('id: ')) id = +ln.slice(4); });
    if (ev === 'o' && data) { var u = b64bytes(data); r.pending += u.length; r.term.write(u, function () { r.pending -= u.length; }); if (id != null) r.pos = id; }
    else if (ev === 'reset') r.term.write('\x1b[2m[older output was dropped]\x1b[0m\r\n');
    else if (ev === 'exit') { markDead(r, 'process exited (code ' + data + ')'); r.gone = false; r.ended = true; return true; }
    return false;
  }
  // ---- lifecycle
  async function newTerminal(title) {
    if (!S.project) return;
    var key = T.key;
    try {
      var tmp = $('#pv-term .tt-body'); var probe = T.cur ? { cols: T.cur.term.cols, rows: T.cur.term.rows } : { cols: 120, rows: 28 };
      var info = await api('pty/open', { body: { sub: S.sub, cols: probe.cols, rows: probe.rows, title: title } });
      if (key !== T.key) { api('pty/close', { body: { id: info.id } }).catch(function () { /* ignore */ }); return; }
      var r = makeRec(info); T.list.push(r); saveIds(); showRec(r); attach(r);
    } catch (e) { toast(e.message, true); var b = $('#pv-term .tt-empty'); if (b) { b.hidden = false; b.querySelector('.tt-msg').textContent = e.message; } }
  }
  function disposeRec(r) {
    r.gone = true; if (r.abort) r.abort.abort(); try { r.term.dispose(); } catch (e) { /* ok */ } r.host.remove();
  }
  function killRec(r) {
    api('pty/close', { body: { id: r.id } }).catch(function () { /* already gone */ });
    var i = T.list.indexOf(r); disposeRec(r); if (i >= 0) T.list.splice(i, 1); saveIds();
    if (T.cur === r) { T.cur = T.list[Math.max(0, i - 1)] || null; term = T.cur && T.cur.term; if (T.cur) showRec(T.cur); }
    renderTermBar();
  }
  function restartRec(r) { var t = r.title; killRec(r); newTerminal(t); }
  function detachAll() { T.list.forEach(disposeRec); T.list = []; T.cur = null; term = null; }
  function startTerminal() {
    var host = $('#pv-term');
    if (!host.querySelector('.tt-bar')) {
      el('div', 'tt-bar', null, host); el('div', 'tt-body', null, host);
      var tst = el('div', 'tt-toast', null, $('.tt-body', host)); tst.setAttribute('role', 'status'); tst.setAttribute('aria-live', 'polite');
      var em = el('div', 'tt-empty', null, host); em.hidden = true; el('div', 'tt-msg', 'No terminal is open.', em); var nb = el('button', 'btn sm', 'New terminal', em); nb.type = 'button'; nb.addEventListener('click', function () { newTerminal(); });
      new ResizeObserver(fitSoon).observe($('.tt-body', host));
    }
    if (!S.project) return;
    if (T.key === tkey() && !T.loading) { if (T.cur) { fitSoon(); try { T.cur.term.focus(); } catch (e) { /* hidden */ } } else if (!T.list.length && !T.opening) { T.opening = true; newTerminal().then(function () { T.opening = false; }, function () { T.opening = false; }); } return; }
    if (T.loading) return;
    detachAll(); T.key = tkey(); var key = T.key;
    T.loading = (async function () {
      var keep = savedIds(), live = [];
      try { var l = await api('pty/list'); live = l.terminals.filter(function (x) { return x.alive && keep.indexOf(x.id) >= 0; }); } catch (e) { /* none */ }
      if (key !== T.key) return;
      live.sort(function (a, b) { return keep.indexOf(a.id) - keep.indexOf(b.id); });
      live.forEach(function (info) { var r = makeRec(info); T.list.push(r); });
      if (T.list.length) { saveIds(); showRec(T.list[0]); T.list.forEach(attach); }
      else await newTerminal();
    })().then(function () { T.loading = null; }, function () { T.loading = null; });
  }
  function switchTerminals() { if (S.panelTab === 'term') startTerminal(); else { detachAll(); T.key = ''; } }
  function resetTerminal() { if (T.cur) restartRec(T.cur); else newTerminal(); }
  window.addEventListener('focus', function () { if (T.cur && $('#pv-term').classList.contains('on') && document.activeElement === document.body) { try { T.cur.term.focus(); } catch (e) { /* ok */ } } });
  // ---- commit graph
  async function loadGraph() {
    if (!S.project) return;
    var v = $('#pv-graph'); v.replaceChildren(); el('div', 'note', 'Loading the commit graph…', v);
    try { var r = await api('log', { params: { n: '300' } }); S.graph = r.commits; drawGraph(); } catch (e) { v.replaceChildren(); el('div', 'err', e.message, v); }
  }
  var LANE_COLORS = ['var(--btn-primary-bg)', 'var(--purple)', 'var(--lamp-run)', 'var(--lamp-info)', 'var(--lamp-attn)', 'var(--lamp-stop)'];
  function layoutGraph(commits) {
    var lanes = [], pos = {}, idx = {}; commits.forEach(function (c, i) { idx[c.sha] = i; });
    commits.forEach(function (c, row) {
      var lane = lanes.indexOf(c.sha); if (lane < 0) { lane = lanes.indexOf(null); if (lane < 0) { lane = lanes.length; lanes.push(null); } }
      pos[c.sha] = { row: row, lane: lane }; lanes[lane] = null;
      c.parents.forEach(function (p, k) {
        if (!(p in idx)) return; var ex = lanes.indexOf(p);
        if (ex >= 0) return;
        if (k === 0) lanes[lane] = p; else { var f = lanes.indexOf(null); if (f < 0) { f = lanes.length; lanes.push(null); } lanes[f] = p; }
      });
    });
    return pos;
  }
  function drawGraph() {
    var v = $('#pv-graph'); v.replaceChildren(); var commits = S.graph || [];
    var wip = S.status && S.status.entries.length ? { sha: 'WIP', parents: [], author: 'You', time: Date.now() / 1000, subject: 'Uncommitted changes · ' + S.status.entries.length + ' files', refs: ['WIP'] } : null;
    var rows = commits.slice(); var pos = layoutGraph(rows), nl = 1; Object.keys(pos).forEach(function (k) { nl = Math.max(nl, pos[k].lane + 1); });
    var RH = 28, LW = 16, W = nl * LW + 14;
    var wrap = el('div', 'g-wrap nodet', null, v), list = el('div', 'g-list', null, wrap), inner = el('div', 'g-inner', null, list);
    var svg = svgEl('svg', { class: 'g-svg', width: W, height: (rows.length + (wip ? 1 : 0)) * RH, 'aria-hidden': 'true' }, inner); var off = wip ? RH : 0;
    var X = function (l) { return 10 + l * LW; }, Y = function (r) { return off + r * RH + RH / 2; };
    if (wip) { svgEl('circle', { cx: X(0), cy: RH / 2, r: 4, fill: 'var(--bg)', stroke: LANE_COLORS[0], 'stroke-width': 2, 'stroke-dasharray': '2 2' }, svg); }
    rows.forEach(function (c) {
      var a = pos[c.sha];
      c.parents.forEach(function (p, k) {
        var b = pos[p]; if (!b) return; var col = LANE_COLORS[(k === 0 ? a.lane : b.lane) % LANE_COLORS.length], x1 = X(a.lane), y1 = Y(a.row), x2 = X(b.lane), y2 = Y(b.row), d;
        if (x1 === x2) d = 'M' + x1 + ' ' + y1 + 'V' + y2;
        else if (k === 0) d = 'M' + x1 + ' ' + y1 + 'V' + (y2 - RH * 0.6) + 'C' + x1 + ' ' + (y2 - RH * 0.2) + ' ' + x2 + ' ' + (y2 - RH * 0.4) + ' ' + x2 + ' ' + y2;
        else d = 'M' + x1 + ' ' + y1 + 'C' + x1 + ' ' + (y1 + RH * 0.5) + ' ' + x2 + ' ' + (y1 + RH * 0.4) + ' ' + x2 + ' ' + (y1 + RH) + 'V' + y2;
        svgEl('path', { d: d, stroke: col, 'stroke-width': 2, fill: 'none' }, svg);
      });
    });
    rows.forEach(function (c) { var a = pos[c.sha]; svgEl('circle', { cx: X(a.lane), cy: Y(a.row), r: c.parents.length > 1 ? 5 : 4, fill: c.parents.length > 1 ? 'var(--bg)' : LANE_COLORS[a.lane % LANE_COLORS.length], stroke: LANE_COLORS[a.lane % LANE_COLORS.length], 'stroke-width': 2 }, svg); });
    var det = null;
    function row(c, isWip) {
      var r = el('div', 'g-row', null, inner); r.style.paddingLeft = W + 'px'; r.tabIndex = 0; r.dataset.sha = c.sha;
      var m = el('span', 'msg', null, r);
      c.refs.forEach(function (x) { var cls = 'ref', t = x; if (x === 'WIP') cls += ' h'; else if (x.indexOf('HEAD -> ') === 0) { cls += ' h'; t = x.slice(8); } else if (x.indexOf('tag: ') === 0) { cls += ' t'; t = x.slice(5); } else if (x.indexOf('/') >= 0) cls += ' r'; else cls += ' b'; el('span', cls, t, m); });
      el('span', 't', c.subject, m).title = c.subject; el('span', 'who', c.author, r); el('span', 'when', isWip ? 'now' : ago(c.time), r); el('span', 'sha', isWip ? '—' : c.sha.slice(0, 7), r);
      var go = function () { inner.querySelectorAll('.g-row.sel').forEach(function (x) { x.classList.remove('sel'); }); r.classList.add('sel'); if (isWip) { S.pane = 'scm'; renderRail(); renderSide(); } else showCommit(c.sha, wrap); };
      r.addEventListener('click', go); r.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); });
      return r;
    }
    if (wip) row(wip, true);
    rows.forEach(function (c) { row(c, false); });
    if (!rows.length) el('div', 'note', 'No commits yet.', v);
    $('#pv-graph').dataset.n = String(rows.length);
  }
  async function showCommit(sha, wrap) {
    showPanel('graph'); wrap = wrap || $('#pv-graph .g-wrap'); if (!wrap) return;
    wrap.classList.remove('nodet'); var old = $('.g-det', wrap); if (old) old.remove(); var d = el('div', 'g-det', null, wrap); el('div', 'note', 'Loading…', d);
    try {
      var r = await api('show', { params: { sha: sha } }); d.replaceChildren();
      el('h3', '', r.message.split('\n')[0], d); el('div', 'muted', r.author + ' · ' + ago(r.time) + ' · ' + r.sha.slice(0, 8), d);
      var rest = r.message.split('\n').slice(1).join('\n').trim(); if (rest) el('pre', '', rest, d);
      el('div', 'muted', r.files.length + ' file' + (r.files.length === 1 ? '' : 's') + ' changed', d).style.margin = '8px 0 4px';
      r.files.forEach(function (f) { var b = el('button', 'hit', null, d); b.type = 'button'; b.style.minHeight = '32px'; el('span', 'p', f.status + '  ' + f.path, b); b.addEventListener('click', function () { openDiff(f.path, 'commit', { sha: r.sha }); }); });
      d.append(btn('btn sm', 'Close details', 'x', 'Close', function () { d.remove(); wrap.classList.add('nodet'); }));
    } catch (e) { d.replaceChildren(); el('div', 'err', e.message, d); }
  }
  async function loadHistory(o) {
    S.hist = o; showPanel('hist'); var v = $('#pv-hist'); v.replaceChildren();
    if (!o.path) { el('div', 'note', 'Right-click is not needed: use the blame strip of a line and pick "File history" or "Line history".', v); return; }
    el('div', 'note', 'Loading history of ' + o.path + (o.line ? ' lines ' + o.line : '') + '…', v);
    try {
      var r = await api('log', { params: Object.assign({ path: o.path, n: '200' }, o.line ? { line: o.line } : {}) }); v.replaceChildren();
      var h = el('div', 'note', (o.line ? 'Line history' : 'File history') + ' · ' + o.path + ' · ' + r.commits.length + ' commits', v);
      r.commits.forEach(function (c) { var rr = el('div', 'g-row', null, v); rr.tabIndex = 0; el('span', 't', c.subject, rr); el('span', 'who', c.author, rr); el('span', 'when', ago(c.time), rr); el('span', 'sha', c.sha.slice(0, 7), rr); var go = function () { openDiff(o.path, 'commit', { sha: c.sha }); }; rr.addEventListener('click', go); rr.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); }); });
    } catch (e) { v.replaceChildren(); el('div', 'err', e.message, v); }
  }

  // ---------------------------------------------------------------- status bar
  function renderStatus() {
    var s = $('#status'); s.replaceChildren(); var info = S.status && S.status.info;
    var b = el('span', '', null, s); b.append(ic('branch'), document.createTextNode(info ? (info.branch || '(detached)') : (S.project ? 'no git' : '')));
    if (info && (info.ahead || info.behind)) { var sy = el('span', '', null, s); sy.append(ic('sync'), document.createTextNode(info.behind + '↓ ' + info.ahead + '↑')); }
    if (S.project) el('span', '', S.project + (S.wt ? ' / ' + S.wt.slice(0, 24) : ''), s);
    el('span', 'sp', null, s);
    var pos = el('span', '', '', s); pos.id = 'st-pos'; renderStatusPos();
    if (S.status) el('span', '', S.status.entries.length + ' change' + (S.status.entries.length === 1 ? '' : 's'), s);
    var bl = el('button', '', 'Blame: ' + (S.blame ? 'on' : 'off'), s); bl.type = 'button'; bl.addEventListener('click', function () { S.blame = !S.blame; store('blame', S.blame ? '1' : '0'); refreshDecos(); renderStatus(); });
    var pn = el('button', '', null, s); pn.type = 'button'; pn.append(ic('term'), document.createTextNode('Panel')); pn.addEventListener('click', function () { var off = $('#ws').classList.contains('no-panel'); if (off) showPanel(S.panelTab); else togglePanel(false); });
    var ed = el('button', '', null, s); ed.type = 'button'; ed.append(ic('code'), document.createTextNode('Open in VS Code')); ed.addEventListener('click', openInEditor);
    if (P) { var ch = el('button', '', null, s); ch.type = 'button'; ch.append(ic('chat'), document.createTextNode('Chat')); ch.addEventListener('click', function () { P.postMessage({ type: 'ws-chat-toggle' }, location.origin); }); }
  }
  function renderStatusPos() { var p = $('#st-pos'), t = cur(); if (!p) return; if (t && t.kind === 'file' && editor) { var c = editor.getPosition(); p.textContent = c ? 'Ln ' + c.lineNumber + ', Col ' + c.column : ''; } else p.textContent = ''; }
  function postContext() {
    if (!P) return; var t = cur(), msg = { type: 'ws-context', project: S.project, wt: S.wt, path: rootPath(), file: '', line: 0, selection: '', changed: S.status ? S.status.entries.length : 0 };
    if (t && t.kind === 'file' && editor) { msg.file = t.path; var p = editor.getPosition(); msg.line = p ? p.lineNumber : 0; var sel = editor.getSelection(); if (sel && !sel.isEmpty()) msg.selection = t.model.getValueInRange(sel).slice(0, 3000); }
    P.postMessage(msg, location.origin);
  }

  // ---------------------------------------------------------------- boot
  function renderAll() { renderRail(); renderSide(); renderTabs(); renderStatus(); }
  window.addEventListener('message', function (e) {
    if (e.origin !== location.origin || !e.data) return; var d = e.data;
    if (d.type === 'ws-open') { var go = function () { if (d.file) openFile(d.file, { line: d.line }); }; if (d.project && (d.project !== S.project || (d.wt || '') !== S.wt)) { if (setRoot(d.project, d.wt || '', false) && d.file) setTimeout(go, 300); } else go(); }
    else if (d.type === 'ws-theme') syncTheme();
    else if (d.type === 'ws-save') saveCurrent();
    else if (d.type === 'ws-dirty') { if (P) P.postMessage({ type: 'ws-dirty', dirty: S.tabs.some(function (t) { return t.dirty; }) }, location.origin); }
  });
  window.addEventListener('beforeunload', function (e) { if (S.tabs.some(function (t) { return t.dirty; })) { e.preventDefault(); e.returnValue = ''; } });
  // a terminal lives only while a page is attached to it: the output stream and a 10 s heartbeat keep it; pagehide tells the hub at once
  // (it then waits ~20 s, enough for a reload to reattach); closing the app or crashing stops both and the hub kills the shell after ~25 s.
  setInterval(function () { if (T.list.length) api('pty/keepalive', { body: { ids: T.list.filter(function (r) { return r.alive; }).map(function (r) { return r.id; }) } }).catch(function () { /* hub busy or gone */ }); }, 10000);
  window.addEventListener('pagehide', function () {
    T.list.forEach(function (r) { if (r.abort) r.abort.abort(); });
    if (!T.list.length) return;
    try { fetch('/api/ws/pty/detach', { method: 'POST', keepalive: true, headers: Object.assign({ 'Content-Type': 'application/json' }, authH()), body: JSON.stringify({ ids: T.list.map(function (r) { return r.id; }) }) }); } catch (e) { /* page is going away */ }
  });
  setInterval(function () { if (!document.hidden && S.project && !S.busy) loadStatus(); }, 8000);
  setInterval(function () { if (P) { try { var m = P.document.documentElement; } catch (e) { return; } } syncTheme(); }, 4000);

  (async function boot() {
    syncTheme(); initPanel(); initGrips(); S.pane = store('pane') || 'exp'; if (innerWidth <= 760) $('#side').classList.add('off');
    var q = new URLSearchParams(location.search);
    try { var r = await api('projects'); applyProjects(r.projects); } catch (e) { renderAll(); fail(e); return; }
    var want = q.get('project') || store('project'), wt = q.get('wt') !== null ? q.get('wt') : (store('wt') || '');
    var p = S.projects.find(function (x) { return x.name === want; }) || S.projects[0];
    if (p) { if (wt && p.worktrees.indexOf(wt) < 0) wt = ''; S.project = p.name; S.wt = wt; S.sub = wt || q.get('project') ? '' : (store('sub') || ''); if (!/^[^<>:"|?*\\]*$/.test(S.sub) || S.sub.indexOf('..') >= 0) S.sub = ''; store('project', S.project); }
    renderAll(); if (S.project && S.panelTab === 'term') startTerminal(); if (S.project && S.panelTab === 'graph') loadGraph(); if (S.project) { loadTree(S.sub); loadStatus(); loadWtInfo(); if (P) P.postMessage({ type: 'ws-root', project: S.project, wt: S.wt, sub: S.sub, path: rootPath() }, location.origin); }
    loadMonaco().then(function () { var f = q.get('file'); if (f && S.project) openFile(f, { line: +q.get('line') || 0 }); });
    if (P) P.postMessage({ type: 'ws-ready' }, location.origin);
    document.addEventListener('keydown', function (e) { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); if (cur() && cur().kind === 'diff') saveDiffSide(cur()); else saveCurrent(); } });
  })();
  window.__ws = { T: T, S: S, save: saveCurrent, openFile: openFile, openDiff: openDiff, setRoot: setRoot };
})();
