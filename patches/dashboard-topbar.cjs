#!/usr/bin/env node
// dashboard-topbar: redesigned main top bar of the dashboard (runs after dashboard-layout, workspace and dashboard-views).
// Replaces the <header id="z-top"> markup (brand, tabs with icons, More menu, status chips, Pause all, theme menu, System) and
// keeps its own <style id="wv-topbar-css"> and <script id="wv-topbar-js"> as the last blocks of the page. Every id and handler other
// code uses is kept (views, more-btn, views-more, board-count, tab-chat-btn, appbar-*, live-badge, auth-status, wv-pause-btn, system-btn).
// Idempotent: a second run, or a run on an already patched file, rewrites the three blocks and changes nothing when they are equal.
// usage: node dashboard-topbar.cjs <path to dashboard/index.html>
const fs = require('fs');
const path = require('path');
const file = process.argv[2] || path.join(process.cwd(), '.claude', 'dashboard', 'index.html');
if (!fs.existsSync(file)) { console.error('dashboard-topbar: no dashboard file at ' + file); process.exit(2); }
const rd = (n) => fs.readFileSync(path.join(__dirname, n), 'utf8').replace(/\r\n/g, '\n');
let h = fs.readFileSync(file, 'utf8');
const NL = h.includes('\r\n') ? '\r\n' : '\n';
if (NL === '\r\n') h = h.replace(/\r+\n/g, '\n');
const die = (m) => { console.error('dashboard-topbar: ANCHOR MISSING: ' + m); process.exit(1); };
if (!h.includes('id="wv-layout-css"')) { console.error('dashboard-topbar: dashboard-layout has not been applied to this dashboard yet'); process.exit(1); }
const before = h;

// 1. markup
const hre = /    <header class="z-top[^"]*" id="z-top">[\s\S]*?<\/header>\n/;
if (!hre.test(h)) die('<header id="z-top">');
h = h.replace(hre, () => rd('dashboard-topbar.shell.html.txt'));

// 2. css + script: the last blocks before the end of the page (after wv-views-css, so they have the final word)
const css = '<style id="wv-topbar-css">\n' + rd('dashboard-topbar.css') + '</style>\n';
const js = '<script id="wv-topbar-js">\n' + rd('dashboard-topbar.js.txt') + '</script>\n';
h = h.replace(/<style id="wv-topbar-css">[\s\S]*?<\/style>\n/, '').replace(/<script id="wv-topbar-js">[\s\S]*?<\/script>\n/, '');
const gate = h.indexOf('<script id="wv-paint-gate-end">');
const end = gate >= 0 ? gate : h.lastIndexOf('</body>');
if (end < 0) die('</body>');
h = h.slice(0, end) + css + js + h.slice(end);

if (h === before) { console.log('dashboard-topbar: already applied'); process.exit(0); }
if (NL === '\r\n') h = h.replace(/\n/g, '\r\n');
fs.writeFileSync(file, h);
console.log('dashboard-topbar: applied');
