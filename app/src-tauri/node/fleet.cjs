'use strict';
// A single local client for the tray, pet and service monitor. Never follow a
// redirect or send a bearer token before checking the running dashboard.
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const offline = { status: 0, json: null };

function request(port, route, body, token) {
  return new Promise(resolve => {
    const data = body == null ? null : JSON.stringify(body);
    const headers = data ? {
      origin: 'http://127.0.0.1:' + port, authorization: 'Bearer ' + token,
      'content-type': 'application/json', 'content-length': Buffer.byteLength(data)
    } : {};
    const req = http.request({ host: '127.0.0.1', port, agent: false, path: route,
      method: data ? 'POST' : 'GET', headers }, res => {
      let raw = '';
      res.setEncoding('utf8');
      res.on('data', chunk => {
        raw += chunk;
        if (raw.length > 16 * 1024 * 1024) req.destroy();
      });
      res.on('error', () => resolve(offline));
      res.on('end', () => {
        try { resolve({status: res.statusCode, json: JSON.parse(raw)}); }
        catch { resolve({status: res.statusCode, json: null}); }
      });
    });
    req.on('error', () => resolve(offline));
    req.setTimeout(8000, () => req.destroy());
    req.end(data);
  });
}

async function verified(ctx, write) {
  const {port, hub} = ctx;
  if (!port || ctx.stopping) return false;
  const {status, json} = await request(port, '/api/identity');
  if (ctx.port !== port || ctx.hub !== hub || status !== 200 || json?.app !== 'worker-fleet'
      || json.port !== port || typeof json.root !== 'string' || !path.isAbsolute(json.root)
      || path.relative(json.root, hub) !== '' || !(json.pid > 0)) return false;
  if (write) {
    try { return Number(fs.readFileSync(path.join(hub, 'job/dashboard-server.pid'), 'utf8')) === json.pid; }
    catch { return false; }
  }
  return true;
}

function changes(last, router, overview, pending, notify) {
  const working = Array.isArray(overview?.working) ? overview.working : [];
  const issue = String(overview?.issue?.message || '').slice(0, 160);
  const warning = issue || (router.state === 'stuck' ? 'stuck' : '');
  if (warning && warning !== last.warning) {
    if (issue) notify('Provider problem', issue);
    else notify('Router looks stuck', 'Open the dashboard to check the router.');
  }
  if (overview) {
    for (const id of last.working || []) {
      if (!working.includes(id)) notify('Ticket ' + id + ' stopped building', 'Check the board for the result.');
    }
    last.working = working;
    last.warning = warning;
  }
  const key = pending ? JSON.stringify(pending) : '';
  if (key && key !== last.pending) notify('Model switch waiting for you', 'Review the suggestion in Providers.');
  last.pending = key;
  return ('Router ' + router.state + (working.length ? ' · building ' + working.join(', ') : '')).slice(0, 120);
}
function attach(ctx) {
  let last = {}, polling = false, retryAfter = 0;
  ctx.get = async route => await verified(ctx) ? request(ctx.port, route) : offline;
  ctx.post = async (route, body) => {
    if (!await verified(ctx, true)) return offline;
    let token;
    try { token = JSON.parse(fs.readFileSync(path.join(ctx.hub, 'job/dashboard-auth.json'), 'utf8')).authToken; }
    catch { return offline; }
    return token ? request(ctx.port, route, body, token) : offline;
  };
  ctx.act = (action, extra) => ctx.post('/api/action', {...extra, action});
  const notify = (title, body) => ctx.native('notify', {title, body}).catch(() => {});
  async function poll() {
    if (polling || ctx.quitting || !ctx.port || ctx.stopping) return;
    polling = true;
    const hub = ctx.hub, port = ctx.port;
    try {
      const result = await ctx.get('/api/wv/router');
      const router = result.status === 200 && result.json;
      if (hub !== ctx.hub || port !== ctx.port || ctx.quitting) return;
      if (!router) {
        await ctx.native('status', 'Dashboard unavailable');
        if (Date.now() > retryAfter) {
          retryAfter = Date.now() + 45000;
          await ctx.native('reconnect', {hub});
        }
        return;
      }
      if (ctx.prefs.resumeFleet && ctx.prefs.resumeHub === hub && (await ctx.act('wv_fleet_start')).status === 200) {
        delete ctx.prefs.resumeFleet;
        delete ctx.prefs.resumeHub;
        ctx.save();
      }
      const [overview, failover] = await Promise.all([ctx.get('/api/wv/overview'), ctx.get('/api/wv/failover')]);
      if (hub === ctx.hub && port === ctx.port && !ctx.quitting) {
        await ctx.native('status', changes(last, router, overview.json, failover.json?.pending, notify));
      }
    } finally { polling = false; }
  }
  const interval = setInterval(() => poll().catch(() => {}), 15000);
  interval.unref();
  return {
    reset() { last = {}; retryAfter = 0; poll().catch(() => {}); },
    stop() { clearInterval(interval); },
    async action(method) {
      const action = {pause: 'wv_pause_all', start: 'wv_fleet_start', restart: 'wv_router_restart'}[method];
      const result = action && await ctx.act(action);
      if (result?.status !== 200 || result.json?.ok === false) {
        throw Error('Could not update the fleet. Verify that this hub is running and unlocked.');
      }
      await poll();
    }
  };
}

module.exports = {attach, changes, verified};
