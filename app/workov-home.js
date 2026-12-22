'use strict';
// Where Workov keeps its DATA (the hub, the projects, the router, the archive, the plan queue). The program itself lives in the install folder.
// Order: env WORKOV_HOME, else "root" in ~/.workov/location.json, else <home>/Workov (the default on every machine).
// location.json may also hold "hub" and/or "fleets" to put just those two folders elsewhere:  {"root":"...","hub":"...","fleets":"..."}
// WV_HUB_DIR / WV_FLEETS_DIR / WV_ROUTER_HOME override a single folder. All results use forward slashes.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const slash = (p) => String(p).replace(/\\/g, '/').replace(/\/+$/, '');

function resolve({ env = process.env, home = os.homedir() } = {}) {
  let cfg = {};
  try { const j = JSON.parse(fs.readFileSync(path.join(home, '.workov', 'location.json'), 'utf8').replace(/^\uFEFF/, '')); if (j && typeof j === 'object') cfg = j; } catch { /* no setting: the default */ }
  const root = slash(env.WORKOV_HOME || cfg.root || path.join(home, 'Workov'));
  const pick = (envName, key) => slash(env[envName] || (key && !env.WORKOV_HOME && cfg[key]) || root + '/' + (key || 'router'));
  return {
    root,
    hub: pick('WV_HUB_DIR', 'hub'),
    fleets: pick('WV_FLEETS_DIR', 'fleets'),
    router: slash(env.WV_ROUTER_HOME || root + '/router'),
    legacyHub: slash(path.join(home, 'Workov', 'hub')),
  };
}

// Resolve once and export to the environment so every child process (bash, python, node) agrees.
function apply(env = process.env, home = os.homedir()) {
  const r = resolve({ env, home });
  env.WORKOV_HOME = r.root; env.WV_HUB_DIR = r.hub; env.WV_FLEETS_DIR = r.fleets; env.WV_ROUTER_HOME = r.router;
  return r;
}

module.exports = { resolve, apply, slash };
