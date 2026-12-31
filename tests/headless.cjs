// Workov on a machine without a screen: install the hub with the installer, start the dashboard, ask it something, stop it. Everything happens in a
// throwaway home folder. Run: node tests/headless.cjs
const assert = require('assert'), fs = require('fs'), os = require('os'), path = require('path'), { spawnSync } = require('child_process');
const P = require('../app/platform'), sl = (p) => p.replace(/\\/g, '/');
const home = sl(fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'wv-headless-')))), data = home + '/Workov', hub = data + '/hub', port = 3990 + (process.pid % 900);
const env = { ...process.env, HOME: home, USERPROFILE: home, WORKOV_HOME: data, WV_HUB_PORT: String(port) };
const sh = (args, cwd) => { const r = spawnSync(P.bash(), args, { cwd, env, encoding: 'utf8', timeout: 240000 }); if (r.status) { console.error(r.stdout + r.stderr); throw new Error(args.join(' ') + ' ended with ' + (r.status ?? r.signal)); } return r.stdout; };
(async () => {
  sh([sl(path.join(__dirname, '..', 'install.sh')), '--hub', hub]); const cfg = hub + '/specs/worker-fleet.config.json', c = JSON.parse(fs.readFileSync(cfg, 'utf8'));
  c.dashboard = { ...(c.dashboard || {}), port, tunnel: { ...((c.dashboard || {}).tunnel || {}), provider: 'local' } };
  // A Windows editor can add a UTF-8 byte order mark. The launcher must still use the configured port.
  fs.writeFileSync(cfg, '\uFEFF' + JSON.stringify(c, null, 2));
  try {
    sh(['.claude/scripts/start-dashboard.sh'], hub); let r = null;
    for (let i = 0; i < 40 && !r; i++) { r = await fetch(`http://127.0.0.1:${port}/`).catch(() => null); if (!r) await new Promise((k) => setTimeout(k, 500)); }
    assert(r && r.status === 200, 'the dashboard answers');
    const html = await r.text();
    assert(/<html/i.test(html));
    assert(/<button\b[^>]*\bid="wv-guide-open"/.test(html), 'quick tour entry point');
    const nonce = r.headers.get('content-security-policy')?.match(/script-src 'nonce-([a-f0-9]+)'/)?.[1];
    const script = html.match(/<script\b[^>]*\bsrc="\/vendor\/workov-guide-v1\.js"[^>]*>/)?.[0];
    assert(nonce && script?.includes('nonce="' + nonce + '"'), 'quick tour script matches the page CSP');
    const style = html.match(/<link\b[^>]*\bhref="\/vendor\/workov-guide-v1\.css"[^>]*>/)?.[0];
    assert(style?.includes('rel="stylesheet"'), 'quick tour stylesheet linked');
    for (const [ext, mime] of [['js', 'text/javascript'], ['css', 'text/css']]) {
      const file = '/vendor/workov-guide-v1.' + ext;
      const asset = await fetch(new URL(file, r.url));
      assert.strictEqual(asset.status, 200, file);
      assert.strictEqual(asset.headers.get('content-type')?.split(';')[0], mime, file);
      const body = await asset.text();
      assert(body.trim() && body === fs.readFileSync(hub + '/.claude/dashboard' + file, 'utf8'), file + ' serves installed content');
    }
    if (process.env.WORKOV_TEST_GUIDE === '1') await require('./guide_browser.cjs')(r.url);
    const act = await fetch(`http://127.0.0.1:${port}/api/action`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{"action":"pause"}' }); assert(act.status >= 400, 'an action without the token is refused, got ' + act.status);
    const smoke = spawnSync(process.execPath, [path.join(__dirname, 'smoke_dashboard.cjs'), hub], { env, encoding: 'utf8' }); console.log(smoke.stdout); assert.strictEqual(smoke.status, 0, 'smoke test');
  } catch (e) { try { console.error(fs.readFileSync(hub + '/job/dashboard-server.log', 'utf8').slice(-3000)); } catch { /* no log */ } throw e;
  } finally { try { sh(['.claude/scripts/start-dashboard.sh', '--stop'], hub); } catch (e) { console.error(String(e.message)); } }
  await new Promise((k) => setTimeout(k, 1500)); assert.strictEqual(await fetch(`http://127.0.0.1:${port}/`).then(() => 'up', () => 'down'), 'down', 'the dashboard stopped');
  console.log('headless: ok (' + process.platform + ')');
})().catch((e) => { console.error(e); process.exitCode = 1; }).finally(() => { try { fs.rmSync(home, { recursive: true, force: true, maxRetries: 5 }); } catch { /* temp folder */ } });
