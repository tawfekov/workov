// A small, safe Markdown renderer for Claude's replies. It builds DOM nodes with textContent, never innerHTML,
// so nothing in a reply can inject markup. Covers what Claude writes: paragraphs, headings, lists, quotes, code
// fences (with a copy button), inline code, bold, italic and links.
'use strict';
window.renderMarkdown = function (text, into) {
  into.replaceChildren();
  var lines = String(text).replace(/\r\n/g, '\n').split('\n'), i = 0;
  function inline(parent, s) {
    var re = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*\s][^*]*\*)|(\[[^\]]+\]\(https?:\/\/[^)\s]+\))|(https?:\/\/[^\s<)]+)/g, last = 0, m;
    while ((m = re.exec(s))) {
      if (m.index > last) parent.append(s.slice(last, m.index));
      var t = m[0], n;
      if (m[1]) { n = document.createElement('code'); n.textContent = t.slice(1, -1); }
      else if (m[2]) { n = document.createElement('strong'); n.textContent = t.slice(2, -2); }
      else if (m[3]) { n = document.createElement('em'); n.textContent = t.slice(1, -1); }
      else if (m[4]) { var p = /\[([^\]]+)\]\((.+)\)/.exec(t); n = document.createElement('a'); n.textContent = p[1]; n.href = p[2]; n.target = '_blank'; n.rel = 'noreferrer'; }
      else { n = document.createElement('a'); n.textContent = t; n.href = t; n.target = '_blank'; n.rel = 'noreferrer'; }
      parent.append(n); last = m.index + t.length;
    }
    if (last < s.length) parent.append(s.slice(last));
  }
  function el(tag, parent) { var n = document.createElement(tag); parent.append(n); return n; }
  // every block takes its own direction from its first strong character, so Arabic and English text each align and flow correctly
  function blk(tag, parent) { var n = el(tag, parent); n.dir = 'auto'; return n; }
  // a table row's cells: split on pipes, but not on an escaped pipe or one inside inline code
  function cells(row) {
    var s = row.trim(), out = [], cur = '', code = false;
    if (s.charAt(0) === '|') s = s.slice(1);
    for (var k = 0; k < s.length; k++) {
      var c = s.charAt(k);
      if (c === '\\' && s.charAt(k + 1) === '|') { cur += '|'; k++; }
      else if (c === '`') { code = !code; cur += c; }
      else if (c === '|' && !code) { out.push(cur.trim()); cur = ''; }
      else cur += c;
    }
    if (cur.trim() !== '' || !/\|\s*$/.test(row)) out.push(cur.trim());
    return out;
  }
  // dir="auto" does not order a table's columns, so its direction comes from the first strong letter of its header
  var RTL_CH = /[֐-ࣿיִ-﷿ﹰ-﻿]/, LTR_CH = /[A-Za-zÀ-ɏ]/;
  function dirOf(s) {
    for (var k = 0; k < s.length; k++) { var ch = s.charAt(k); if (RTL_CH.test(ch)) return 'rtl'; if (LTR_CH.test(ch)) return 'ltr'; }
    return 'ltr';
  }
  var SEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
  // a header row with pipes, then a separator row of dashes, with the same number of columns
  function tableAt(k) {
    return k + 1 < lines.length && lines[k].indexOf('|') >= 0 && SEP.test(lines[k + 1]) && cells(lines[k]).length === cells(lines[k + 1]).length;
  }
  while (i < lines.length) {
    var ln = lines[i], m;
    if ((m = /^```(\S*)/.exec(ln))) {
      var buf = []; i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      var box = el('div', into); box.className = 'code'; box.dir = 'ltr';
      var head = el('div', box); head.className = 'lang';
      var lang = el('span', head); lang.textContent = m[1] || 'text';
      var btn = el('button', head); btn.type = 'button'; btn.textContent = 'Copy';
      var code = buf.join('\n');
      btn.onclick = function () { navigator.clipboard.writeText(code).then(function () { btn.textContent = 'Copied'; setTimeout(function () { btn.textContent = 'Copy'; }, 1200); }); };
      var pre = el('pre', box); pre.textContent = code;
    } else if ((m = /^(#{1,4})\s+(.*)/.exec(ln))) { inline(blk('h' + m[1].length, into), m[2]); i++; }
    else if (tableAt(i)) {
      var head = cells(lines[i]), aligns = cells(lines[i + 1]).map(function (x) {
        var l = x.charAt(0) === ':', r = x.charAt(x.length - 1) === ':';
        return l && r ? 'center' : r ? 'right' : l ? 'left' : '';
      });
      i += 2;
      var tdir = dirOf(head.join(' ')), wrap = el('div', into); wrap.className = 'tbl'; wrap.dir = tdir;
      var tbl = el('table', wrap); tbl.dir = tdir; var htr = el('tr', el('thead', tbl)), tbody = el('tbody', tbl);
      head.forEach(function (t, c) { var th = blk('th', htr); if (aligns[c]) th.style.textAlign = aligns[c]; inline(th, t); });
      while (i < lines.length && lines[i].trim() && lines[i].indexOf('|') >= 0) {
        var row = cells(lines[i++]), tr = el('tr', tbody);
        for (var c = 0; c < head.length; c++) { var td = blk('td', tr); if (aligns[c]) td.style.textAlign = aligns[c]; inline(td, row[c] || ''); }
      }
    }
    else if (/^\s*[-*]\s+/.test(ln) || /^\s*\d+[.)]\s+/.test(ln)) {
      var ordered = /^\s*\d+[.)]/.test(ln), list = blk(ordered ? 'ol' : 'ul', into);
      while (i < lines.length && (/^\s*[-*]\s+/.test(lines[i]) || /^\s*\d+[.)]\s+/.test(lines[i]))) { inline(el('li', list), lines[i].replace(/^\s*([-*]|\d+[.)])\s+/, '')); i++; }
    } else if (/^>\s?/.test(ln)) {
      var q = blk('blockquote', into), qb = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) qb.push(lines[i++].replace(/^>\s?/, ''));
      inline(q, qb.join(' '));
    } else if (!ln.trim()) { i++; }
    else {
      var para = [];
      while (i < lines.length && lines[i].trim() && !/^(```|#{1,4}\s|>\s?|\s*[-*]\s+|\s*\d+[.)]\s+)/.test(lines[i]) && !(para.length && tableAt(i))) para.push(lines[i++]);
      inline(blk('p', into), para.join(' '));
    }
  }
};
