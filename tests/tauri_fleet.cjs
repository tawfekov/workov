'use strict';
// Exercise the real HTTP client without starting or stopping a real agent.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { attach, changes } = require('../app/src-tauri/node/fleet.cjs');

test('alerts fire on changes only and rearm after recovery', () => {
  const events = [], last = {}, send = title => events.push(title);
  const poll = (working, problem) => changes(last, {state: 'idle'},
    {working, issue: problem && {message: 'Check the provider'}}, problem && {model: 'next'}, send);
  poll(['WEB-001'], false);
  poll([], true);
  poll([], true);
  assert.deepEqual(events, ['Provider problem', 'Ticket WEB-001 stopped building', 'Model switch waiting for you']);
  poll([], false);
  changes(last, {state:'stuck'}, {}, null, send);
  changes(last, {state:'stuck'}, {}, null, send);
  assert.equal(events.filter(text => text === 'Router looks stuck').length, 1);
});

test('fleet controls send authenticated actions only to the same running hub', async t => {
  const hub = fs.mkdtempSync(path.join(os.tmpdir(), 'workov-monitor-'));
  const actions = [], unexpected = [];
  let pid = process.pid, root = hub;
  const server = http.createServer((req, res) => {
    let raw = '';
    req.setEncoding('utf8');
    req.on('data', chunk => {raw += chunk;});
    req.on('end', () => {
      const port = server.address().port;
      if (req.method === 'POST') {
        if (req.url !== '/api/action' || req.headers.authorization !== 'Bearer fixture'
            || req.headers.origin !== 'http://127.0.0.1:' + port) unexpected.push(req.url);
        actions.push(JSON.parse(raw).action);
      } else if (req.headers.authorization) unexpected.push(req.url);
      res.end(JSON.stringify(req.url === '/api/identity' ? {app:'worker-fleet',pid,port,root} : {ok:true,state:'idle'}));
    });
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const ctx = {hub, port:server.address().port, prefs:{}, native:async()=>{}};
  const fleet = attach(ctx);
  t.after(() => {fleet.stop(); server.close(); fs.rmSync(hub, {recursive:true,force:true});});
  fs.mkdirSync(path.join(hub, 'job'));
  fs.writeFileSync(path.join(hub, 'job/dashboard-server.pid'), String(pid));
  fs.writeFileSync(path.join(hub, 'job/dashboard-auth.json'), JSON.stringify({authToken:'fixture'}));
  for (const action of ['pause','start','restart']) await fleet.action(action);
  root = path.dirname(hub);
  await assert.rejects(fleet.action('pause'));
  root = hub;
  pid++;
  await assert.rejects(fleet.action('start'));
  assert.deepEqual(actions,['wv_pause_all','wv_fleet_start','wv_router_restart']);
  assert.deepEqual(unexpected,[]);
});
