# Workov

[![MIT License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A desktop app and a fleet of AI agents that plans, builds, reviews and delivers software tickets with little supervision.
Claude plans and reviews; cheaper models build. You watch one board, answer a few questions, and every ticket ends as a
merge request.

- **One app, one dashboard, one board, one router** for every project on the computer.
- **One worker at a time** across all projects, and **one router turn at a time**, so a normal laptop is enough.
- **Managed clones by default.** Each new project's fleet works in its own folder and opens a draft merge request.

## Install

Download the [latest Workov release](https://github.com/tawfekov/workov/releases/latest).
Choose the `.deb` for Debian or Ubuntu on amd64, or run the `-setup.exe` installer on Windows x64.
Both installers are unsigned. Each release includes a `SHA256SUMS` file.

On Debian or Ubuntu, open a terminal in the download folder and use the exact filename you downloaded.
For example, to install version 0.1.2, run

```sh
sudo apt install ./Workov_0.1.2_amd64.deb
workov
```

See the [desktop build and test guide](app/README.md) to build locally or try the app without installing.
The desktop app needs Git, Bash, Python 3 and Node.js. Install and sign in to the
agent providers you use. On Windows, install Git for Windows with Git Bash.

On first launch, **Setup & checks** checks your tools. Use **Add project** to select a
local Git repository or **Choose hub** to connect to an existing installation. Add more
projects from the tray menu or the **Projects** tab.

On the Board, choose **Take the tour** to practice setting up a project, picking a worker model, dispatching a draft,
pausing and resuming workers, reviewing a change and saving a file. The examples use sample data and never start agents.
**Save tour & exit** remembers your place in this browser or desktop profile. Use **?** or **System** in the top bar to
resume or replay the walkthrough.

The app bundles the fleet kit (`install.sh`, the patches and the vendored worker-fleet).
Without the app, run `bash install.sh <repository>` from a checkout of this repository.

The installer adds shared runtime tools in `~/.wv-bin`. Use `--install-commands` to also install the global Claude
`/task` command, Ejad profile template and OpenCode plugin. Existing personal files stay in place. Use `--no-command`
to skip all shared tools when provisioning a checkout with a runtime already installed.

`--in-place` installs directly into the specified repository. The installer also treats an existing
`specs/worker-fleet.config.json` there as an in-place installation. It preserves tracked files, local changes,
and existing boards. A malformed project registry must be repaired before adding or removing a project.

## How it fits together

| Piece | What it is |
|---|---|
| **Workov app** (`app/`) | The window, tray, chat, notifications, the **Background processes** window and **Add project…**. It remembers where its window was. |
| **Dashboard** (port 3080) | The only dashboard. The Board shows the tickets of every project with a project filter; **All projects** adds Dispatch/Pause per ticket and shows whose router turn it is. Tickets of any project open in the same drawer with the same buttons. |
| **Fleet home** (`~/Workov/fleets/<project>`) | A clone of the project's repository with the fleet installed in it: agents, scripts, `specs/tickets`, `job/`. The dashboard serves every project from its own fleet home, one request at a time, in that project's folder. |
| **Router** | One router session for every project. `router-loop.sh` runs from the hub only; each cycle `wv-turn.py --pick` chooses the project (a project with a live worker, a ticket in progress or an answered question is always served; ready tickets start in fair turns, and only when no worker runs anywhere) and the cycle message names it. The router runs from a neutral folder (`~/Workov/router`) that belongs to no project, so a path it gets wrong never touches a project. Idle or switched-off projects cost nothing. |
| **Machine limits** | `heavy-run` shims put install/test/lint/build in one machine-wide queue, even when an agent runs them in PowerShell or Git Bash. |
| **Registry** | `~/.workov/fleets.json` lists the projects (written by `install.sh`). |

## The ticket flow

The fleet asks you at three points, in every project:

1. **Before skipping anything.** A screenshot or check that cannot run (no test account, credential or tool) is never skipped
   by an agent. The ticket blocks with a question and two options.
2. **Draft MR ready:** you choose the review: fleet reviewer, Claude, both, or skip.
3. **After the review** you choose whether to deliver the reviewed revision. Approval applies to that branch, commit and
   review. Changes require a fresh decision. Declining leaves the draft and trackers untouched.

A **Draft** ticket waits for you: only **Dispatch** starts work. MR descriptions are capped (Summary 3 bullets, Implementation
5, Notes 4, one line each) and delivery refuses one that is longer.

For the Ejad workflow, `/task ejad` (rules in `commands/task-modes/ejad.md`) takes tasks from Ejad HR first, keeps the Plane
mirror in line with it, writes the plan as a fleet ticket, and delivers (GitLab MR, Ejad HR, Plane). Per-person settings are
in `~/.claude/ejadtask.json` (see `profile.example.json`); credentials are read from the environment only (`HR_EMAIL`,
`HR_PASS`, `PLANE_API_KEY`) and never written anywhere.

## Runtimes and accounts

Each role runs on one runtime, chosen on the dashboard under **Providers > Agents & planner**:

- **OpenCode**: any provider you connect with an API key. Those keys are used only by OpenCode.
- **Claude Code**: your Claude plan.
- **Codex** (worker and router): your ChatGPT plan, after `npm install -g @openai/codex` and `codex login`.
- **Antigravity** (worker): your Google AI plan.

The desktop pet has its own choice in its settings, under **Brain**: Claude, OpenCode or Codex, and the model.

Developers can [preview one runtime for all roles](docs/runtime-preview.md) without starting a model. Full ticket execution on a single runtime is still in development.

## Layered settings

Which model and runtime a ticket runs with is resolved in one place, `wv-bin/wv-settings.py`, from four layers, lowest to highest:
kit defaults (`wv-settings-defaults.json`), global (the hub's `specs/worker-fleet.config.json`), project (its entry in the hub's
`specs/projects.json`, `fleet.settings`) and ticket (`settings` in the project's `job/stage/<NNN>.json`). A layer has an `enabled` flag
(a missing flag means on; `false` skips the whole layer) and only overrides the keys it lists. Dicts merge key by key; values and lists
are replaced whole. `dashboard.port` and secrets are never layered.

- Read: `python wv-bin/wv-settings.py resolve --hub HUB --project NAME --base PROJECT --ticket 012 [--key models.worker.runtime]`
  prints the effective settings and which layer set each key. Node scripts use `.claude/scripts/wv-settings.cjs`.
- Write: `... set --scope project|ticket ... --values '{"models":{"worker":{"runtime":"claude"}}}' --enabled true`, or the
  "Settings layers" section on the dashboard's Agents tab: every agent (router, worker, teammate, reviewer, reproducer, tester, merger,
  checker, watchdog, planner, designer) in the Global, Project and Ticket scope, with the layer each value comes from. The router, watchdog and
  designer run once for the whole fleet, so they can only be set globally. A change applies from the next agent start, never mid-run.
- Old headers: `python wv-bin/wv-migrate-settings.py` (dry run; `--apply` writes) moves a project config that differs from the hub into
  a disabled project layer and a not-done ticket's `**Worker harness:**` / `**Worker model:**` header into its ticket layer. After that
  a header in `rd.md` overrides nothing.

## Safety

- Remote access (a Cloudflare tunnel) is **off** by default. `bash .claude/scripts/tunnel.sh on | off | status` is the one
  switch; the dashboard listens on this computer.
- Agents never run `git clean`, hard resets or force removals on work that is not committed: it is salvaged first.
- A permission policy (`overlay/.opencode/plugins/approvals.js`) allows safe commands, denies dangerous ones and asks you
  for the rest on the dashboard.
- The **Background processes** window lists what the fleet runs and stops a process only after a warning.

## Update and remove

- **Update the app:** run the new installer over the old one; settings and projects are kept.
- **Remove the app on Windows:** the uninstaller asks whether to keep your files. Either answer leaves the hub, projects and
  tickets in place; "No" also removes the app's settings and opens the data folder so you can clean it yourself.
- **Update a fleet** with `bash install.sh <repository>`. A clean managed clone can fast-forward. Local commits and
  customizations are preserved. Resolve diverged branches in the managed clone before retrying.
- **Remove an in-place fleet** with `bash uninstall.sh <repository>` after stopping it. This archives tickets and
  removes unchanged files recorded in the Git directory's `workov-install.json`. Older installations without that
  manifest require manual cleanup. Review files the installer reports as existing before relying on an upgrade.

## Layout of this repository

```
app/                desktop build scripts, pages and shared Node services
app/src-tauri/      Tauri desktop app, native commands and bundle settings
commands/           the /task command and its modes
overlay/            agents, scripts and the permission plugin copied into every fleet
hub-files/          finished dashboard and fleet scripts copied into each installation
patches/            installer rules, migration and test fixtures, manual tools and dashboard assets
wv-bin/             the pnpm/ng shims, the heavy-run lock and wv-turn.py / wv-busy.py (installed to ~/.wv-bin)
vendor/worker-fleet the upstream fleet this builds on (see below)
install.sh          creates or upgrades a project's fleet
uninstall.sh        removes an in-place install
```

## worker-fleet

The installer uses the MIT-licensed copy of worker-fleet in `vendor/worker-fleet` and runs 15 agent patches in order.
Use `install.sh` to install or upgrade. Some older manual patches can overwrite newer dashboard features and
Workspace privacy checks. See the [patch audit](docs/patch-audit.md) before running a patch directly.

## License

Workov is available under the [MIT License](LICENSE). Keep the copyright and permission notice with copies or substantial
portions of Workov.
