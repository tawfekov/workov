'use strict';
// A single private stdin/stdout channel. Only the opt-in phone bridge listens on a port.
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const appDir = path.resolve(__dirname, '../..');
const home = require('node:os').homedir();
const write = process.stdout.write.bind(process.stdout);
process.stdout.write = process.stderr.write.bind(process.stderr);
const send = msg => write(JSON.stringify(msg) + '\n');
const pending = new Map();
let serial = 0, ctx, fleet;
function native(action, args = null) {
  const request = ++serial;
  return new Promise((resolve, reject) => {
    pending.set(request, {resolve, reject});
    send({request, action, args});
  });
}
function flags() {
  return {pet: ctx.prefs.pet?.enabled === true, phone: ctx.prefs.remoteChat === true};
}
function init({dataDir, hub}) {
  if (ctx) return flags();
  require('../../platform').fixPath();
  require('../../workov-home').apply();
  fs.mkdirSync(dataDir, {recursive: true, mode: 0o700});
  const file = path.join(dataDir, 'desktop.json');
  const prefs = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : {};
  if (!prefs || typeof prefs !== 'object' || Array.isArray(prefs)) throw Error('Invalid desktop settings.');
  ctx = {hub, port: 0, appDir, kit: path.dirname(appDir), home, dataDir, prefs, native,
    emit(target, event, payload) { send({target, event, payload}); },
    save() {
      const tmp = file + '.' + process.pid + '.tmp';
      fs.writeFileSync(tmp, JSON.stringify(prefs, null, 2), {mode: 0o600});
      fs.renameSync(tmp, file);
      send({flags: flags()});
    }
  };
  fleet = require('./fleet.cjs').attach(ctx);
  ctx.setup = require('./setup.cjs')(ctx);
  return flags();
}
async function call(method, args) {
  if (method === 'host:init') return init(args);
  if (!ctx || ctx.stopping) throw Error('Desktop services are unavailable.');
  if (method === 'host:bind') {
    if (ctx.hub !== args.hub) {
      await ctx.chat?.stop();
      ctx.chat = null;
    }
    ctx.port = args.port;
    ctx.hub = args.hub;
    process.env.WV_HUB_DIR = ctx.hub;
    if (!ctx.chat && (ctx.pet || ctx.prefs.remoteChat === true)) ctx.chat = require('./chat.cjs')(ctx);
    if (ctx.prefs.remoteChat === true) await ctx.chat.bind();
    fleet.reset();
    return flags();
  }
  if (method.startsWith('fleet:')) return fleet.action(method.slice(6));
  if (method === 'pet:mainHidden' || method === 'pet:mainShown' || method === 'pet:settingsClosed') {
    return ctx.pet?.call(method, args);
  }
  if (method.startsWith('chat:') || method.startsWith('pet:')) {
    if (!ctx.chat) ctx.chat = require('./chat.cjs')(ctx);
    if (method.startsWith('chat:')) return ctx.chat.call(method, args);
    if (!ctx.pet) ctx.pet = require('./pet.cjs')(ctx);
    return ctx.pet.call(method, args);
  }
  return ctx.setup.call(method, args);
}
async function stop() {
  if (!ctx || ctx.stopping) return;
  ctx.stopping = true;
  fleet?.stop();
  await Promise.allSettled([ctx.chat, ctx.setup, ctx.pet].map(service => service?.stop?.()));
}

const input = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
input.on('line', async line => {
  const msg = JSON.parse(line);
  if (msg.reply) {
    const task = pending.get(msg.reply);
    pending.delete(msg.reply);
    if (msg.error) task?.reject(Error(msg.error));
    else task?.resolve(msg.value);
    return;
  }
  try {
    const value = await call(msg.method, msg.args);
    send({id: msg.id, value: value ?? null});
  } catch (e) {
    send({id: msg.id, error: String(e.message || 'Desktop operation failed.').slice(0, 500)});
  }
});
input.once('close', () => {
  setTimeout(() => process.exit(1), 1800).unref();
  stop().finally(() => process.exit(0));
});
