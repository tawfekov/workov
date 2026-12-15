// Workov: an on/off switch on every project card of the Projects page. A project that is switched off (job/fleet-off in its
// folder, written by the stage migration or by hand) is skipped by the router however many times the fleet is resumed: "Resume all" only
// clears the hub's own marker, so the router loop stopped with "every project is switched off". The button writes or removes that marker
// for one project. It never touches another project and it never starts anything itself. Builds on dashboard-run.cjs and projects-board.cjs.
const fs = require('fs');
const S = '.claude/scripts/dashboard-server.py';
let s = fs.readFileSync(S, 'utf8');
const must = (a) => { if (!s.includes(a)) throw new Error('anchor missing: ' + a.slice(0, 70)); };

const FN = String.raw`
def wv_project_fleet(req):
    """Switch one project's fleet on (remove its job/fleet-off) or off (write it). Only projects the app knows."""
    try:
        rows = json.loads((Path.home() / ".workov" / "fleets.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    name = str(req.get("project") or "")
    proj = next((r for r in rows if isinstance(r, dict) and r.get("name") == name and r.get("root")), None) if isinstance(rows, list) else None
    if not proj or not (Path(proj["root"]) / "specs").is_dir():
        return 404, {"error": "Unknown project."}
    marker = Path(proj["root"]) / "job" / "fleet-off"
    if req.get("on"):
        marker.unlink(missing_ok=True)
    else:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("switched off from the dashboard\n", encoding="utf-8")
    return 200, {"ok": True, "project": name, "off": marker.exists()}

`;
if (!s.includes('def wv_project_fleet')) {
  must('\ndef wv_mockup_path(tdir):');
  s = s.replace('\ndef wv_mockup_path(tdir):', () => `${FN}\ndef wv_mockup_path(tdir):`);
  const a = 'WV_ACTIONS = ("';
  must(a);
  s = s.replace(a, () => 'WV_ACTIONS = ("wv_project_fleet", "');
  const r = '    if action == "wv_fleet_start":';
  must(r);
  s = s.replace(r, () => '    if action == "wv_project_fleet":\n        return wv_project_fleet(req)\n' + r);
  fs.writeFileSync(S, s);
}
console.log('dashboard-server.py: wv_project_fleet');

const H = '.claude/dashboard/index.html';
let h = fs.readFileSync(H, 'utf8');
const SWITCH = "              // fleet switch: a real on/off switch (role=switch), updates at once, reverts and says why if the dashboard refuses\n              var wvSw = el('label', 'wv-switch', ''); wvSw.title = p.off ? 'Off: the router skips this project' : 'On: the router may start work in this project';\n              var wvSwIn = el('input', '', ''); wvSwIn.type = 'checkbox'; wvSwIn.setAttribute('role', 'switch'); wvSwIn.checked = !p.off;\n              wvSwIn.setAttribute('aria-label', 'Fleet on for ' + p.name);\n              var wvSwTrack = el('span', 'wv-switch-track', ''); var wvSwTxt = el('span', 'wv-switch-txt', p.off ? 'Off' : 'On');\n              wvSw.append(wvSwIn, wvSwTrack, wvSwTxt);\n              wvSwIn.addEventListener('change', function () {\n                var want = wvSwIn.checked; var msg = document.getElementById('projects-msg');\n                wvSwIn.disabled = true; wvSwTxt.textContent = want ? 'On' : 'Off';\n                var hh = { 'Content-Type': 'application/json' }; var tk = token(); if (tk) hh.Authorization = 'Bearer ' + tk;\n                fetch('/api/action', { method: 'POST', headers: hh, body: JSON.stringify({ action: 'wv_project_fleet', project: p.name, on: want }) })\n                  .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, status: r.status, j: j }; }); })\n                  .then(function (x) {\n                    if (x.ok) { if (msg) msg.textContent = p.name + (want ? ' is switched on. The router picks up its planning and ready tickets.' : ' is switched off. Nothing new starts there.'); }\n                    else { wvSwIn.checked = !want; wvSwTxt.textContent = want ? 'Off' : 'On'; if (msg) msg.textContent = (x.j && x.j.error) || 'Could not change the switch.'; if (x.status === 401) { try { if (typeof openAuthModal === 'function') openAuthModal(); else if (window.openAuthModal) window.openAuthModal(); } catch (e) { /* none */ } } }\n                    wvSwIn.disabled = false; load();\n                  })\n                  .catch(function () { wvSwIn.checked = !want; wvSwTxt.textContent = want ? 'Off' : 'On'; wvSwIn.disabled = false; if (msg) msg.textContent = 'Could not reach the dashboard.'; });\n              });\n              head.append(wvSw);\n";
const SWITCH_CSS = "<style id=\"wv-switch-css\">.wv-switch{display:inline-flex;align-items:center;gap:8px;cursor:pointer;user-select:none;font-size:12px}.wv-switch input{position:absolute;opacity:0;width:1px;height:1px}.wv-switch-track{position:relative;width:38px;height:22px;border-radius:99px;background:#8885;border:1px solid #8886;transition:background .18s,border-color .18s;flex:none}.wv-switch-track:after{content:\"\";position:absolute;top:2px;left:2px;width:16px;height:16px;border-radius:50%;background:#fff;transition:transform .18s}.wv-switch input:checked+.wv-switch-track{background:var(--accent,#7B2DE9);border-color:var(--accent,#7B2DE9)}.wv-switch input:checked+.wv-switch-track:after{transform:translateX(16px)}.wv-switch input:focus-visible+.wv-switch-track{outline:2px solid var(--accent,#7B2DE9);outline-offset:2px}.wv-switch input:disabled+.wv-switch-track{opacity:.55}.wv-switch-txt{min-width:1.8em}</style>";
if (!h.includes('wvSwIn')) {
  const old = /[ \t]*var wvProjectFleetBtn = [\s\S]*?head\.append\(wvProjectFleetBtn\);\r?\n/.exec(h);
  if (old) h = h.replace(old[0], () => SWITCH);
  else {
    const m = /(head\.append\(el\('span', 'badge' \+ \(p\.router === 'run'[^\n]*\n)(\s*)((?:if \(window\.wvOpenModelsDialog\)[^\n]*\n\s*)?card\.append\(head\);)/.exec(h);
    if (!m) throw new Error('anchor missing: project card head (apply projects-board.cjs first)');
    h = h.replace(m[0], () => m[1] + SWITCH + m[2] + m[3]);
  }
  if (!h.includes('wv-switch-css')) {
    const anchor = "var box = document.getElementById('projects-board');";
    const k = h.lastIndexOf('<script>', h.indexOf(anchor));
    if (k < 0) throw new Error('anchor missing: projects script');
    h = h.slice(0, k) + SWITCH_CSS + String.fromCharCode(10) + h.slice(k);
  }
  fs.writeFileSync(H, h);
}
console.log('index.html: project fleet switch (on/off toggle)');
