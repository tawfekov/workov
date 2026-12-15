// Workov: "Gemini (your Google plan)" as a selectable PROVIDER for the worker (the implementing agent), next to Claude and OpenCode:
//   Providers > Agents: the provider list of the worker row gains `gemini`, with its models, Apply and Test
//   Settings layers (Agents tab): a Gemini choice in the worker's runtime select and a Gemini model column (global, project, ticket)
// Server (dashboard-server.py): wv_set_gemini / wv_test_gemini / wv_gemini_rows; /api/wv/providers returns geminiModels and geminiInfo.
// Whitespace tolerant anchors; a missing anchor is reported and skipped. Idempotent. Run from the fleet folder, after claude-runtime
// and dashboard-settings-layers.
const fs = require('fs');
const path = require('path');
const S = '.claude/scripts/dashboard-server.py';
const I = '.claude/dashboard/index.html';
const MARK = 'wv-gemini-runtime';
const frag = (n) => fs.readFileSync(path.join(__dirname, n), 'utf8').replace(/\r\n/g, '\n');
const load = (file) => { const s = fs.readFileSync(file, 'utf8'); return { s: s.replace(/\r\n/g, '\n'), crlf: s.includes('\r\n') }; };
const save = (file, o, s) => fs.writeFileSync(file, o.crlf ? s.replace(/\n/g, '\r\n') : s);
const lit = (t) => new RegExp(t.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => l.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s*'));
function rep(s, re, to, what, miss) {
  if (!re.test(s)) { miss.push(what); return s; }
  return s.replace(re, () => to);
}

function patchServer() {
  if (!fs.existsSync(S)) { console.log('gemini-runtime: no server, skipped'); return; }
  const o = load(S);
  let s = o.s;
  if (s.includes(MARK)) { console.log('gemini-runtime: server already applied'); return; }
  const miss = [];
  s = rep(s, lit('return "claude" if r == "claude" else "opencode"'), 'return r if r in ("claude", "gemini") else "opencode"', 'wv_role_runtime', miss);
  s = rep(s, /def wv_set_model\(role, model, reload=True\):/, frag('gemini-runtime.server.py.txt') + 'def wv_set_model(role, model, reload=True):', 'def wv_set_model', miss);
  s = rep(s, lit('return {"claudeModels": WV_CLAUDE_MODELS,'), 'return {**wv_gemini_rows(cfg, roles), "claudeModels": WV_CLAUDE_MODELS,', 'wv_claude_extra return', miss);
  s = rep(s, lit('if str(req.get("runtime", "")) == "claude":\n return wv_set_claude('),
    'if str(req.get("runtime", "")) == "gemini":\n            return wv_set_gemini(req.get("role"), req.get("model"))\n        if str(req.get("runtime", "")) == "claude":\n            return wv_set_claude(', 'action routing', miss);
  s = rep(s, lit('if action == "wv_claude_fleet":'), 'if action == "wv_gemini_login":\n        return wv_gemini_login(bool(req.get("switch")))\n    if action == "wv_gemini_logout":\n        return wv_gemini_logout()\n    if action == "wv_test_gemini":\n        return wv_test_gemini(str(req.get("model") or ""))\n    if action == "wv_claude_fleet":', 'test action', miss);
  s = rep(s, /"wv_set_model", "wv_claude_fleet",/, '"wv_set_model", "wv_test_gemini", "wv_gemini_login", "wv_gemini_logout", "wv_claude_fleet",', 'WV_ACTIONS', miss);
  if (miss.length) { console.log('gemini-runtime: anchors not found, skipped: ' + miss.join('; ')); return; }
  save(S, o, s);
  console.log('gemini-runtime: server patched');
}

function patchUi() {
  if (!fs.existsSync(I)) { console.log('gemini-runtime: no dashboard page, skipped'); return; }
  const o = load(I);
  let s = o.s;
  if (s.includes(MARK)) { console.log('gemini-runtime: page already applied'); return; }
  const miss = [];
  s = rep(s, lit("usable = ['claude'].concat(usable);"), "usable = ['claude', 'gemini'].concat(usable);\n          /* " + MARK + " */\n          var gmList = d.geminiModels || ['gemini-3.8-flash-high', 'gemini-3.8-flash-medium', 'gemini-3.8-flash-low'];", 'usable', miss);
  s = rep(s, lit('var provs = usable.slice();'), "var provs = usable.slice();\n            if (r.role !== 'worker')\n              provs = provs.filter(function (p) {\n                return p !== 'gemini';\n              });", 'worker only', miss);
  s = rep(s, lit("var p = r.runtime === 'claude' ? 'claude' : provOf(r.model);"), "var p = r.runtime === 'claude' || r.runtime === 'gemini' ? r.runtime : provOf(r.model);", 'mix counts', miss);
  s = rep(s, lit("var isCl = r.runtime === 'claude';\n var cur = isCl ? r.claude : r.model,\n curProv = isCl ? 'claude' : provOf(cur);"),
    "var isCl = r.runtime === 'claude',\n              isGm = r.runtime === 'gemini';\n            var cur = isGm ? r.gemini : isCl ? r.claude : r.model,\n              curProv = isGm ? 'gemini' : isCl ? 'claude' : provOf(cur);", 'current provider', miss);
  s = rep(s, lit("p === 'claude' ? 'claude (your plan)' : p +"), "p === 'claude' ? 'claude (your plan)' : p === 'gemini' ? 'gemini (Antigravity, your Google plan)' : p +", 'provider option', miss);
  s = rep(s, lit("if (ps.value === 'claude') {\n var cl = clList.slice();"),
    "if (ps.value === 'gemini') {\n                var gl = gmList.slice();\n                if (curProv === 'gemini' && gl.indexOf(cur) < 0) gl.unshift(cur);\n                gl.forEach(function (m) {\n                  var og = el('option', '', m);\n                  og.value = m;\n                  ms.append(og);\n                });\n                ms.value = curProv === 'gemini' && gl.indexOf(cur) >= 0 ? cur : gl[0];\n                return;\n              }\n              if (ps.value === 'claude') {\n                var cl = clList.slice();", 'model list', miss);
  s = rep(s, lit("ps.value === 'claude'\n ? { action: 'wv_set_model', role: r.role, model: ms.value, runtime: 'claude' }"),
    "ps.value === 'gemini'\n                  ? { action: 'wv_set_model', role: r.role, model: ms.value, runtime: 'gemini' }\n                  : ps.value === 'claude'\n                  ? { action: 'wv_set_model', role: r.role, model: ms.value, runtime: 'claude' }", 'apply', miss);
  s = rep(s, lit("ps.value === 'claude'\n ? { action: 'wv_test_claude', model: ms.value }"),
    "ps.value === 'gemini'\n                  ? { action: 'wv_test_gemini', model: ms.value }\n                  : ps.value === 'claude'\n                  ? { action: 'wv_test_claude', model: ms.value }", 'test', miss);
  s = rep(s, lit('body.append(sw);\n })();'), 'body.append(sw);\n          })();\n' + frag('gemini-runtime.ui.js.txt'), 'gemini status card', miss);
  // Settings layers
  s = rep(s, lit("['Agent', 'Runs with now', 'OpenCode model', 'Claude model', 'Effort']"), "['Agent', 'Runs with now', 'OpenCode model', 'Claude model', 'Effort', 'Gemini model (worker)']", 'layers header', miss);
  s = rep(s, lit("var effTd = el('td'), effTxt = el('span', rt === 'claude' ?"), "var effTd = el('td'), effTxt = el('span', rt === 'gemini' ? 'Gemini ' + (get(eff, ['gemini', 'model']) || 'gemini-3.8-flash-high') : rt === 'claude' ?", 'layers effective', miss);
  s = rep(s, lit("var key = rt === 'claude' ? 'models.' + r.name + '.claude.model'"), "var key = rt === 'gemini' ? 'models.' + r.name + '.gemini.model' : rt === 'claude' ? 'models.' + r.name + '.claude.model'", 'layers key', miss);
  s = rep(s, lit("field(['claude', 'effort'], 'effort');\n table.append(tr);"), "field(['claude', 'effort'], 'effort');\n        if (r.name === 'worker') field(['gemini', 'model'], 'text', get(eff, ['gemini', 'model']) || 'gemini-3.8-flash-high'); else tr.append(el('td'));\n        table.append(tr);", 'layers field', miss);
  s = rep(s, lit("[['', 'inherit'], ['opencode', 'OpenCode'], ['claude', 'Claude']].forEach("), "[['', 'inherit'], ['opencode', 'OpenCode'], ['claude', 'Claude']].concat(r.name === 'worker' ? [['gemini', 'Gemini']] : []).forEach(", 'layers runtime', miss);
  if (miss.length) { console.log('gemini-runtime: anchors not found, skipped: ' + miss.join('; ')); return; }
  save(I, o, s);
  console.log('gemini-runtime: page patched');
}

patchServer();
patchUi();
