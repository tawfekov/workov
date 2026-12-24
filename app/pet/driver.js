'use strict';
// Runs inside a Workov page (executeJavaScript): lists what can be pressed or filled there, and presses or fills one of them.
// It works on what the owner could see and click themselves, so it covers every page without a command for each button.
function page(op, n, value, expect) {
  const docs = [document]; for (const f of document.querySelectorAll('iframe')) { try { if (f.contentDocument && f.getClientRects().length) docs.push(f.contentDocument); } catch { /* another origin */ } }
  const clean = (s, m) => String(s || '').replace(/\s+/g, ' ').trim().slice(0, m || 70);
  const shown = (e) => { const r = e.getBoundingClientRect(), s = e.ownerDocument.defaultView.getComputedStyle(e); return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' && !e.closest('[aria-hidden=true],[inert]'); };
  const label = (e) => { const d = e.ownerDocument, by = e.getAttribute('aria-labelledby'); return clean(e.getAttribute('aria-label') || (by && by.split(' ').map((i) => (d.getElementById(i) || {}).textContent).join(' ')) || (e.labels && e.labels[0] && e.labels[0].textContent) || (/^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName) ? e.placeholder || e.name : e.innerText) || e.title || e.placeholder); };
  const secret = (e) => e.type === 'password' || /token|password|pin\b|secret|api.?key/i.test([e.id, e.name, e.placeholder, label(e)].join(' '));
  const kind = (e) => { const t = e.tagName, r = e.getAttribute('role'); if (t === 'SELECT') return 'choice'; if (t === 'TEXTAREA' || (t === 'INPUT' && !/^(checkbox|radio|button|submit|range|file)$/.test(e.type)) || e.isContentEditable) return 'text'; if (e.type === 'checkbox' || r === 'switch' || e.type === 'radio') return 'switch'; return t === 'A' ? 'link' : r === 'tab' || e.classList.contains('tab-btn') ? 'tab' : 'button'; };
  // things that only change what is shown
  const harmless = (e) => kind(e) === 'tab' || e.tagName === 'SUMMARY' || e.hasAttribute('aria-expanded') || /^(close|back|cancel|hide|refresh|details|show|show (more|less|all|details)|(expand|collapse|filters?)( .*)?)$/i.test(label(e)) || (kind(e) === 'text' && /search|filter|find/i.test(e.type + ' ' + label(e))) || (e.tagName === 'TEXTAREA');
  if (op === 'see') {
    let list = []; const MENU = '[role=menu],[role=listbox],[popover],.menu,.z-picker', live = (e) => { if (!shown(e)) return false; const r = e.getBoundingClientRect(), w = e.ownerDocument.defaultView; return r.bottom > 0 && r.right > 0 && r.top < w.innerHeight && r.left < w.innerWidth; };
    const open = docs.flatMap((d) => [...d.querySelectorAll('dialog[open],[role=dialog],[aria-modal=true],#ticket-drawer')]).filter(shown).pop();
    // an open menu comes first: its items are often plain boxes, not buttons
    const menus = docs.flatMap((d) => [...d.querySelectorAll(MENU)]).filter((m) => live(m) && !(open && m.contains(open))), ITEM = 'button,a[href],input,select,textarea,summary,[role=button],[role=tab],[role^=menuitem],[role=option],[role=radio],[role=checkbox],[role=treeitem],[role=switch],[contenteditable=true]';
    for (const m of menus) list.push(...m.querySelectorAll(ITEM + ',[tabindex],[onclick],.it'));
    for (const d of open ? [open] : docs) list.push(...d.querySelectorAll(ITEM));
    list = [...new Set(list)].filter((e) => shown(e) && !e.disabled && e.getAttribute('aria-disabled') !== 'true' && !secret(e) && label(e)); list = list.filter((e) => !(menus.some((m) => m.contains(e)) && list.some((o) => o !== e && e.contains(o) && !o.matches('input')))).slice(0, 110); window.__petList = list;
    const root = open || document.querySelector('main') || document.body;
    return { page: clean((document.querySelector('.tab-btn[aria-current=page],.tab-btn.active') || {}).textContent, 30), menu: menus.length ? menus.map((m) => clean(m.getAttribute('aria-label') || 'menu', 40)).join(', ') + ' is open: its items are the first controls' : undefined, dialog: open ? clean(open.getAttribute('aria-label') || (open.querySelector('h1,h2,h3') || {}).textContent) : undefined, text: clean(root.innerText, 1500), controls: list.map((e, i) => `${i} ${kind(e)}: ${label(e)}${kind(e) === 'text' && e.value ? ' = ' + clean(e.value, 40) : ''}${kind(e) === 'choice' ? ' = ' + clean((e.selectedOptions[0] || {}).textContent, 40) + ' of ' + [...e.options].slice(0, 12).map((o) => clean(o.textContent, 24)).join(' / ') : ''}${kind(e) === 'switch' ? ' = ' + (e.checked || e.getAttribute('aria-checked') === 'true' ? 'on' : 'off') : ''}`) };
  }
  const e = (window.__petList || [])[n]; if (!e || !e.isConnected || !shown(e)) return { error: 'That control is not on the page any more. Use see_page again.' };
  if (secret(e)) return { error: 'Passwords, tokens and keys are for the owner only.' };
  const info = { label: label(e), kind: kind(e), harmless: harmless(e) }; if (op === 'ask') return info;
  if (expect !== undefined && info.label !== expect) return { error: 'The page changed in the meantime. Use see_page again.' };
  e.scrollIntoView({ block: 'center' });
  if (op === 'press') { e.focus(); const w = e.ownerDocument.defaultView, r = e.getBoundingClientRect(), at = { bubbles: true, cancelable: true, composed: true, view: w, button: 0, clientX: r.x + r.width / 2, clientY: r.y + r.height / 2 }; for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup']) e.dispatchEvent(new (t[0] === 'p' ? w.PointerEvent : w.MouseEvent)(t, { ...at, buttons: /down/.test(t) ? 1 : 0 })); if (e.isConnected) e.click(); return { pressed: info.label }; }
  if (info.kind === 'choice') { const o = [...e.options].find((x) => clean(x.textContent).toLowerCase() === String(value).toLowerCase()) || [...e.options].find((x) => clean(x.textContent).toLowerCase().includes(String(value).toLowerCase())); if (!o) return { error: 'No such choice.' }; e.value = o.value; } else if (info.kind === 'text') {
    if (e.isContentEditable) e.textContent = value; else { const p = e.tagName === 'TEXTAREA' ? e.ownerDocument.defaultView.HTMLTextAreaElement : e.ownerDocument.defaultView.HTMLInputElement; Object.getOwnPropertyDescriptor(p.prototype, 'value').set.call(e, value); }
  } else return { error: 'Press this one instead of filling it.' };
  e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); return { filled: info.label };
}
const code = (...a) => `(${page.toString()})(${a.map((x) => (x === undefined ? 'undefined' : JSON.stringify(x))).join(',')})`;
module.exports = { code, page };
