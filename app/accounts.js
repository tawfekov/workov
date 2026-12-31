// Saved Claude accounts (main process only): keep the sign-in of each account so switching is one click, no browser.
// Claude Code reads its sign-in from ~/.claude/.credentials.json (tokens) and ~/.claude.json (`oauthAccount`, the profile).
// A saved account is a copy of those two pieces, encrypted with the operating system's key store (Electron safeStorage:
// Windows DPAPI, so only this Windows user on this computer can read it). Tokens never reach a page or the phone link.
'use strict';
const fs = require('node:fs');
const path = require('node:path');

function create({ home, file, safeStorage }) {
  const credFile = path.join(home, '.claude', '.credentials.json');
  const profFile = path.join(home, '.claude.json');
  const readJson = (f) => JSON.parse(fs.readFileSync(f, 'utf8'));
  const writeJson = (f, o) => { const t = f + '.wv-tmp'; fs.writeFileSync(t, JSON.stringify(o), { mode: 0o600 }); fs.renameSync(t, f); };
  const enc = () => { if (!safeStorage.isEncryptionAvailable()) throw new Error('This computer cannot encrypt saved accounts.'); };
  const load = () => { try { const a = readJson(file); return Array.isArray(a) ? a : []; } catch { return []; } };
  const store = (list) => { fs.mkdirSync(path.dirname(file), { recursive: true }); writeJson(file, list); };
  const pack = (snap) => safeStorage.encryptString(JSON.stringify(snap)).toString('base64');
  const unpack = (blob) => JSON.parse(safeStorage.decryptString(Buffer.from(blob, 'base64')));

  // what is signed in right now, or null
  function live() {
    try {
      const oauth = readJson(credFile).claudeAiOauth, profile = readJson(profFile).oauthAccount;
      if (!oauth || !oauth.refreshToken || !profile || !profile.emailAddress) return null;
      return { oauth, profile };
    } catch { return null; }
  }
  const idOf = (profile) => String(profile.accountUuid || profile.emailAddress).toLowerCase();

  function list() {
    const cur = live(), curId = cur ? idOf(cur.profile) : '';
    return load().map((a) => ({ id: a.id, email: a.email, org: a.org, plan: a.plan, current: a.id === curId }));
  }

  // save (or refresh) the signed-in account. Refresh tokens rotate, so this also keeps a saved copy usable.
  function saveCurrent() {
    enc(); const cur = live(); if (!cur) return null;
    const id = idOf(cur.profile), list = load(), i = list.findIndex((a) => a.id === id);
    const entry = { id, email: cur.profile.emailAddress, org: cur.profile.organizationName || '', plan: cur.oauth.subscriptionType || '', savedAt: Date.now(), blob: pack(cur) };
    if (i >= 0) list[i] = entry; else list.push(entry);
    store(list); return id;
  }
  // after a refresh the live tokens differ from the saved ones: keep the saved copy current without ever adding an account
  function refreshIfSaved() {
    try { const cur = live(); if (cur && load().some((a) => a.id === idOf(cur.profile))) saveCurrent(); } catch { /* not encryptable: leave as is */ }
  }

  function switchTo(id) {
    enc();
    const target = load().find((a) => a.id === String(id)); if (!target) return false;
    refreshIfSaved(); // park the account being left with its newest tokens
    const snap = unpack(target.blob);
    const creds = (() => { try { return readJson(credFile); } catch { return {}; } })(); creds.claudeAiOauth = snap.oauth; // keep mcpOAuth
    const prof = readJson(profFile); prof.oauthAccount = snap.profile;
    writeJson(credFile, creds); writeJson(profFile, prof);
    return true;
  }

  function remove(id) { const list = load(), n = list.filter((a) => a.id !== String(id)); store(n); return n.length !== list.length; }

  return { list, saveCurrent, refreshIfSaved, switchTo, remove, live };
}

module.exports = { create };
