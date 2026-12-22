#!/usr/bin/env node
// tmzm-nav: redesigned main top bar of the dashboard (runs after tmzm-rebuild, tmzm-workspace and tmzm-rebuild2).
// Replaces the <header id="z-top"> markup (brand, tabs with icons, More menu, status chips, Pause all, theme menu, System) and
// keeps its own <style id="tmzm-nav-css"> and <script id="tmzm-nav-js"> as the last blocks of the page. Every id and handler other
// code uses is kept (views, more-btn, views-more, board-count, tab-chat-btn, appbar-*, live-badge, auth-status, wv-pause-btn, system-btn).
// Idempotent: a second run, or a run on an already patched file, rewrites the three blocks and changes nothing when they are equal.
// usage: node tmzm-nav.cjs <path to dashboard/index.html>
const fs = require('fs');
const path = require('path');
const file = process.argv[2] || path.join(process.cwd(), '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('tmzm-nav: no dashboard file at ' + file); process.exit(2); }
const rd = (n) => fs.readFileSync(path.join(__dirname, n), 'utf8').replace(/\r\n/g, '\n');
let h = fs.readFileSync(file, 'utf8');
const NL = h.includes('\r\n') ? '\r\n' : '\n';
if (NL === '\r\n') h = h.replace(/\r+\n/g, '\n');
const die = (m) => { console.error('tmzm-nav: ANCHOR MISSING: ' + m); process.exit(1); };
if (!h.includes('id="tmzm-rb-css"')) { console.error('tmzm-nav: tmzm-rebuild has not been applied to this dashboard yet'); process.exit(1); }
const before = h;

// 1. markup
const hre = /    <header class="z-top[^"]*" id="z-top">[\s\S]*?<\/header>\n/;
if (!hre.test(h)) die('<header id="z-top">');
h = h.replace(hre, () => rd('tmzm-nav.shell.html.txt'));

// 2. css + script: the last blocks before the end of the page (after tmzm-rb2-css, so they have the final word)
const css = '<style id="tmzm-nav-css">\n' + rd('tmzm-nav.css') + '</style>\n';
const js = '<script id="tmzm-nav-js">\n' + rd('tmzm-nav.js.txt') + '</script>\n';
h = h.replace(/<style id="tmzm-nav-css">[\s\S]*?<\/style>\n/, '').replace(/<script id="tmzm-nav-js">[\s\S]*?<\/script>\n/, '');
const gate = h.indexOf('<script id="tmzm-gate-end">');
const end = gate >= 0 ? gate : h.lastIndexOf('</body>');
if (end < 0) die('</body>');
h = h.slice(0, end) + css + js + h.slice(end);

if (h === before) { console.log('tmzm-nav: already applied'); process.exit(0); }
if (NL === '\r\n') h = h.replace(/\n/g, '\r\n');
fs.writeFileSync(file, h);
console.log('tmzm-nav: applied');
