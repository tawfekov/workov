# Plan: answer the upstream review, and make models and other settings layered (global, project, ticket)

Status: proposal; step 0 (the hotfix) is done, the rest is not built. Written for the Workeve owner.

## Why one plan
The review of PR #1 asks for three things: fix real bugs, stop being opinionated by default (fixed models, a $3 budget, port 4200,
Windows, Angular, auto approvals), and decide what belongs in core workov. The second one and the custom agent models you asked for
are the same feature: every opinionated default becomes a **setting with layers** (global, project, ticket), and the kit ships its
choices as defaults you can override. So the review's biggest complaint is answered by the feature you wanted anyway.

## What I checked in this repo (not only the review text)
| # | Review point | Verdict | Evidence |
|---|---|---|---|
| 1 | `approvals.js` does not parse; `land.cjs` lost a `\` | **True, and worse here** | As an ES module (how OpenCode loads it) `overlay/.opencode/plugins/approvals.js` fails at line 101 (`'\n'` became a line break inside a string). The installed copies in `~/.config/opencode/plugins`, the hub and the Ejad HR fleet are all broken the same way, so the approvals policy and the one-worker check may not be loading at all. `land.cjs:263` is `/^(draft:s*)+/i`. `node --check` on the `.js` file passes by mistake; it must run as a module. The committed HEAD copy of `approvals.js` parses: the break is in the uncommitted work. |
| 2 | `install.sh` can delete uncommitted work | **True** | `install.sh:98` and `:157` run `git checkout --` on everything `git diff --name-only` lists, after the base installer, including edits made before it. |
| 3 | Clone mode resets the fleet branch | **True** | `install.sh:73`: `checkout -B "$BR" "origin/$BR"`. |
| 4 | `tunnel.sh off` fails | **Updated** | [The shipped dashboard launcher](../hub-files/.claude/scripts/start-dashboard.sh#L565) defines `win_tunnels` directly. [The tunnel helper](../overlay/.claude/scripts/tunnel.sh#L34-L35) loads it from there. |
| 5 | Allow/deny rules only check how a command starts | **True** | `policy()` matches prefixes; chaining, `git -C x push` and look-alike hosts get through. |
| 6 | Approvals default to auto | **True** | `router-loop.sh:39` and `wv-dispatch.py:301` set `WV_APPROVALS=auto`. |
| 7 | Installer changes `~` without asking | **True** | `install.sh:168-174` overwrites `~/.claude/commands/task.md` and installs a global plugin, no backup. |
| 8 | `--base` is undocumented | **True** | No README mention. |
| 9 | PR #1 is not standalone | **Cannot verify here** (this checkout has no remote); the cause is real: `router-loop.sh` needs `~/.wv-bin/*.py`, `install.sh` lists patches that other PRs add. |
| 10 | Windows and Angular assumed | **True** | The router prompt hard-codes PowerShell 5.1; `overlay` assumes `src/app`, `ng test`. |

## Does it conflict with your work or your standards?
- **History rules.** Squashing dependent PRs would bundle unrelated features into one commit, against "one commit per feature". Instead
  make **each PR self-contained** (rebased stack, every commit builds and passes tests). No merge commits; any force-push is left to you.
- **Unattended running.** Default `ask` would stall the fleet, which exists to run with little supervision. So the *default of the kit
  installer* becomes `ask`, while **your machine keeps `auto-safe`** through your global config layer (below). Nothing changes for you.
- **Your models.** NVIDIA workers, Claude planner and designer stay exactly as they are: they move from hard-coded to your global layer.
- **Safety of the stricter command matcher.** It could deny commands the agents use today. Roll it out in `warn` mode first, test it
  against your real `job/audit.jsonl`, then enforce.
- **Scope split.** Moving the Windows-first layer into a separate kit does not break your setup: the app and `install.sh` already
  install on top of a base. Decision needed from you: do you want a separate repo for the kit, or one repo with a `core/` and `kit/` split?
  Recommendation: one repo first (`core/`, `kit/`), because the app and the patches change together; split later if the maintainer insists.

## Part A: fixes (in this order, one commit each)
0. **Hotfix now (small, urgent).** Fix the broken escapes in `approvals.js` and `land.cjs`; add `scripts/check-syntax.sh` that runs
   `node --check` for every `.cjs` and `node --input-type=module --check` for every ESM `.js`, plus `bash -n` for `.sh` and a Python
   compile for `.py`, and run it in `tests/`. Then redeploy the plugin (global, hub, fleets) and confirm it loads. Because this changes
   how running agents are governed, do it with the fleet stopped.
1. **Installer safety.** Record `git diff --name-only` before the base installer, restore only files that changed after it; refuse a
   dirty repo unless `--force`. Clone mode: fast-forward the existing branch, stop with a clear message if it diverged. `tunnel.sh`
   carries its own `win_tunnels` (or says clearly what is missing) and `off` stops the connector.
2. **Home folder consent.** Anything outside the project (`~/.claude/commands/task.md`, the global OpenCode plugin, `~/.wv-bin`) needs
   `--with-home` or an interactive yes; every overwritten file is backed up to `~/.workov/backups/<date>/`. The desktop app passes consent.
3. **Command policy.** Replace prefix checks with a small tokenizer: split the command, reject `; && || | \` $(` `>` unless a rule
   allows it explicitly, normalise global flags (`git -C x push` is `push`), and parse URLs for the host (`curl evil?localhost`).
   Rules live in one JSON file (`policy.json`) with tests built from a list of allow and bypass cases. `warn` mode first.
4. **Approvals mode as a setting**: `ask`, `auto-safe` (allow only the allow-list, ask the rest, deny the deny-list), `auto`.
   Kit default `ask`; installer asks once and writes the choice. `router-loop.sh` and `wv-dispatch.py` read it instead of forcing `auto`.
5. **Docs**: `--base <git-url>` warning (it runs that repo's `install.sh`), the new flags, the approvals modes.
6. **Portability.** The router prompt names the shell from the platform; test/build/lint commands come from a `stack` setting
   (default: detect from `package.json`; Angular is one profile, not the assumption).
7. **Self-contained PRs.** For each PR in the stack: list the files its scripts call, make sure they ship in it, drop unrelated lines
   (`app/dist-installer/` in `.gitignore` goes to its own PR), add a check that installs it alone in a temp repo.

## Part B: layered settings, with custom agent models
**Layers (most specific wins):** ticket, then project, then global. Each layer has `enabled`; a layer only overrides what it lists.

| Layer | Where it lives | Edited from |
|---|---|---|
| Global | hub `specs/worker-fleet.config.json` (as today) | Agents tab, scope "Global" |
| Project | `specs/projects.json` entry, `fleet.settings` (the file the projects plan already defines), **not** the copy the dashboard syncs | Agents tab, scope "Project"; Projects tab form |
| Ticket | `job/stage/<NNN>.json`, key `settings` | ticket drawer, "Custom settings" |

**What can be layered:** `models` (planner, designer, worker, teammate, reviewer, router, tester, merger...), `approvals` mode,
`budget` (usd, turns), `port base`, `landing` (pr/mr), `stack` commands. Today's fixed values become the kit defaults.

**Resolver.** One module, `wv-settings.py`: `resolve(project, ticket)` returns the effective settings and, for every key, which layer
set it. The router, the dispatcher, the planner and designer launchers all call it, so no script reads a model from a file directly.
The result is written to the ledger entry when an agent starts, so what ran is on record (this would have prevented the
`claude/sonnet` entry that slipped in last night).

**Dashboard.** Agents tab gets a scope switch and a "use custom settings" toggle per scope; the ticket card and drawer show the
effective model of each role and a small badge for its source (global, project, ticket). A change applies from the next agent start,
never mid-run, and the UI says so.

**Merge, never overwrite.** The hub-to-project sync that copied the hub config over every project (and left Claude settings behind
after the switch back) is replaced by the resolver: the project folder only holds the project layer.

**Remove the `**Worker harness:**` header.** Today a ticket's `rd.md` header (`**Worker harness:** claude`, `**Worker model:** sonnet`) silently overrides every
setting: it is read by `ticket_harness()` in `wv-dispatch.py`, and it is why ADM-001 kept launching on Claude after the config was back on NVIDIA.
When the layers ship, the ticket layer replaces it: a migration moves any existing header into the ticket's layer (ADM-001 is already set to `opencode`),
then `ticket_harness()` and the `Worker harness` / `Worker model` lines in the planner and ticket-writer prompts are deleted, so no header can override
the settings again. A ticket's effective model is only ever shown and edited in the dashboard.

**Migration.** The current per-project `specs/worker-fleet.config.json` becomes the project layer if it differs from the hub, and is
ignored if it is identical. No project is switched on automatically; every layer starts disabled except global.

## Order, size and checks
| Step | Size | Check |
|---|---|---|
| 0 hotfix + syntax check | 0.5 day | plugin loads in OpenCode; the check script fails on the old files |
| 1, 2 installer | 1 day | tests on a temp repo with uncommitted edits, a diverged branch, `--with-home` off and on |
| 3, 4 policy and approvals mode | 2 days | bypass corpus (chaining, `-C`, look-alike hosts) all denied; replay of `audit.jsonl` shows no new denies in `warn` |
| 5, 6 docs and portability | 1 day | Linux CI run of the check script; router prompt snapshot per platform |
| 7 self-contained stack | 1-2 days | each PR installs alone |
| B resolver + storage + header removal | 2 days | unit tests for precedence, `enabled`, partial override, ledger record |
| B dashboard + router wiring | 2-3 days | ticket with custom worker model runs on it while the project uses another |

Work on a branch per step from the latest main, rebased (never merged), one conventional single-line commit each, no attribution.

## Decisions
1. **Decided: one repo with `core/` and `kit/` folders.** Core holds the generic engine (heavy-command lock, approvals engine, layered settings);
   kit holds the opinionated layer (NVIDIA models, $3 budget, port 4200, Windows, PR landing, desktop app, hub). Split into a separate repo
   later only if the maintainer insists.
2. **Decided: yes.** The kit installer defaults approvals to `ask`; your machine stays on `auto-safe` through your global layer.
3. **Open:** start with step 0 (done: escapes fixed, `scripts/check-syntax.sh` added, plugin redeployed), then Part A in order, then Part B?
