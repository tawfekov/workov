// Workov: project groups. Every project can belong to a group (Ejad, Meliving, Personal, ...); a project with no group is listed under "Other".
//  - ~/.workov/fleets.json: an optional "group" next to "name" and "root" (the only place it is stored; other writers keep unknown keys).
//  - dashboard-server.py: wv_fleets() and GET /api/wv/projects carry the group; the action wv_project_group sets or clears it for one project.
//  - dashboard page: the All projects tab lists the projects under a heading per group ("Other" last) and every card has a group picker.
// Idempotent. Apply after projects-board.cjs and dashboard-project-fleet.cjs.
const fs = require('fs');

// ---- server ----
{
  const F = '.claude/scripts/dashboard-server.py';
  let s = fs.readFileSync(F, 'utf8');
  const crlf = s.includes('\r\n');
  s = s.replace(/\r\n/g, '\n');
  const must = (a) => { if (!s.includes(a)) throw new Error('anchor missing: ' + a.slice(0, 70)); };
  if (!s.includes('def wv_project_group')) {
    const FN = String.raw`
def wv_project_group(req):
    """Put one project in a group, or back in "Other" (no group). Only projects the app knows; nothing else in fleets.json changes."""
    name = str(req.get("project") or "")
    group = re.sub(r"\s+", " ", str(req.get("group") or "")).strip()[:40]
    if group.lower() == "other":
        group = ""
    try:
        rows = json.loads(WV_FLEETS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    hit = False
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("name") == name and r.get("root"):
            hit = True
            if group:
                r["group"] = group
            else:
                r.pop("group", None)
    if not hit:
        return 404, {"error": "Unknown project."}
    tmp = WV_FLEETS_FILE.with_name(WV_FLEETS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    os.replace(tmp, WV_FLEETS_FILE)
    return 200, {"ok": True, "project": name, "group": group or "Other"}

`;
    must('\ndef wv_mockup_path(tdir):');
    s = s.replace('\ndef wv_mockup_path(tdir):', () => `${FN}\ndef wv_mockup_path(tdir):`);
    const a = 'WV_ACTIONS = ("';
    must(a);
    s = s.replace(a, () => 'WV_ACTIONS = ("wv_project_group", "');
    const r = '    if action == "wv_project_fleet":';
    must(r);
    s = s.replace(r, () => '    if action == "wv_project_group":\n        return wv_project_group(req)\n' + r);
  }
  const f1 = 'out.append({"name": str(it.get("name") or Path(root).name), "root": root})';
  if (s.includes(f1)) s = s.replace(f1, () => 'out.append({"name": str(it.get("name") or Path(root).name), "root": root, "group": str(it.get("group") or "")})');
  const f2 = '"name": f["name"], "root": root, "port": port,';
  if (s.includes(f2) && !s.includes('"group": f.get("group")')) s = s.replace(f2, () => '"name": f["name"], "group": f.get("group") or "Other", "root": root, "port": port,');
  if (!s.includes('"group": str(it.get("group") or "")') || !s.includes('"group": f.get("group") or "Other"')) throw new Error('groups: fleet list or projects payload anchor missing');
  fs.writeFileSync(F, crlf ? s.replace(/\n/g, '\r\n') : s);
  console.log('dashboard-server.py: project groups');
}

// ---- dashboard page ----
{
  const H = '.claude/dashboard/index.html';
  let h = fs.readFileSync(H, 'utf8');
  const crlf = h.includes('\r\n');
  h = h.replace(/\r\n/g, '\n');
  if (!h.includes('wvGroupPicker')) {
    // 1. the picker, defined inside the projects script, right before render()
    const rd = /(function render\(d\) \{\n\s*box\.textContent = '';)/.exec(h);
    if (!rd) throw new Error('anchor missing: projects render()');
    const PICKER = `function wvGroupPicker(p) {
            var sel = el('select', 'btn btn-sm', ''); sel.title = 'Group of ' + p.name; sel.setAttribute('aria-label', 'Group of ' + p.name);
            var cur = p.group && p.group !== 'Other' ? p.group : '';
            var names = (window.wvProjectGroups || []).slice(); if (cur && names.indexOf(cur) < 0) names.push(cur);
            [['', 'Other (no group)']].concat(names.map(function (g) { return [g, g]; })).concat([['__new', '+ New group\\u2026']]).forEach(function (o) {
              var op = el('option', '', o[1]); op.value = o[0]; if (o[0] === cur) op.selected = true; sel.append(op);
            });
            sel.addEventListener('change', function () {
              var v = sel.value, msg = document.getElementById('projects-msg');
              if (v === '__new') { v = (window.prompt('Name of the new group') || '').trim(); if (!v) { load(); return; } }
              var hh = { 'Content-Type': 'application/json' }; var tk = token(); if (tk) hh.Authorization = 'Bearer ' + tk;
              sel.disabled = true;
              fetch('/api/action', { method: 'POST', headers: hh, body: JSON.stringify({ action: 'wv_project_group', project: p.name, group: v }) })
                .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
                .then(function (x) { if (msg) msg.textContent = x.ok ? p.name + ' is in ' + (x.j.group || 'Other') + '.' : (x.j && x.j.error) || 'Could not change the group.'; sel.disabled = false; load(); })
                .catch(function () { if (msg) msg.textContent = 'Could not reach the dashboard.'; sel.disabled = false; });
            });
            return sel;
          }
          `;
    h = h.replace(rd[1], () => PICKER + rd[1]);
    // 2. render: one heading per group ("Other" last), the projects of a group right under it
    const loop = /\(d\.projects \|\| \[\]\)\.forEach\(function \(p\) \{(\n\s*var card = el\('div', '', ''\);\n\s*card\.style\.cssText = 'border:1px solid var\(--line, #8884\))/.exec(h);
    if (!loop) throw new Error('anchor missing: projects card loop');
    const GROUPED = `var wvGroups = {};
            (d.projects || []).forEach(function (p) { var g = String(p.group || 'Other'); (wvGroups[g] = wvGroups[g] || []).push(p); });
            var wvGroupNames = Object.keys(wvGroups).sort(function (a, b) { return a === 'Other' ? 1 : b === 'Other' ? -1 : a.localeCompare(b); });
            window.wvProjectGroups = wvGroupNames.filter(function (g) { return g !== 'Other'; });
            var wvOrdered = [];
            wvGroupNames.forEach(function (g) { wvOrdered.push({ wvGroupHeading: g, count: wvGroups[g].length }); wvGroups[g].forEach(function (p) { wvOrdered.push(p); }); });
            wvOrdered.forEach(function (p) {
              if (p.wvGroupHeading) {
                var gh = el('h3', '', p.wvGroupHeading + ' \\u00b7 ' + p.count);
                gh.style.cssText = 'margin:20px 0 8px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;opacity:.7';
                box.append(gh); return;
              }`;
    h = h.replace(loop[0], () => GROUPED + loop[1]);
    // 3. the picker on every card, next to the Git button
    const g = 'head.append(wvGitBtn);';
    if (!h.includes(g)) throw new Error('anchor missing: ' + g);
    h = h.replace(g, () => g + '\n              head.append(wvGroupPicker(p));');
    fs.writeFileSync(H, crlf ? h.replace(/\n/g, '\r\n') : h);
    console.log('dashboard page: project groups');
  }
}
