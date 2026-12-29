# workov

[![MIT License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

workov is a ticket workflow for coding agents. You describe a feature, a ticket writer turns it into a specification with pass/fail checks, and after you approve it a router agent hands the ticket to a worker that builds it in its own git worktree. A tester runs the checks, a reviewer reads the diff against the requirements, a merger lands the result on `main` (or opens a pull request), and a checker walks the merged app in a real browser. You follow all of it, and step in when asked, from a dashboard called Fleet Control that also works on a phone.

Workov installs into an existing Git repository as agent definitions, three skills, Bash and Python scripts, and a web dashboard. Claude Code, OpenCode and the Codex CLI can all run the router.

This is version 0.1, the first release.

![Fleet Control board on a desktop: four stage columns (Plan, Queue, Building, Done), a ticket waiting for a decision, a failed ticket, running tickets with their spend against the budget, and a "Needs you" list on the right](docs/images/board-desktop-dark.png)

*The Board view of Fleet Control. All screenshots in this README show the real dashboard on a demo project with invented tickets.*

## Contents

- [What it does for you](#what-it-does-for-you)
- [Requirements](#requirements)
- [Install](#install)
- [Quick start: your first merged ticket](#quick-start-your-first-merged-ticket)
- [How a ticket flows](#how-a-ticket-flows)
- [Agents and skills](#agents-and-skills)
- [App mode](#app-mode)
- [Fleet Control dashboard](#fleet-control-dashboard)
- [Phone access](#phone-access)
- [Configuration](#configuration)
- [Safety limits](#safety-limits)
- [Repository layout](#repository-layout)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)
- [License](#license)

## What it does for you

- **Tickets instead of prompts.** Every feature is a folder, `specs/tickets/NNN-slug/`, with requirements (`rd.md`) and a verification spec (`eval.md`) whose checks are run exactly as written. Nothing is built from a ticket until you approve it.
- **Parallel work without collisions.** Each worker builds in its own git worktree, on its own dev-server port, with its own test account name. Tickets declare what they wait for, and the router dispatches only what can start.
- **Two gates before a commit.** The tester runs every check in `eval.md` and saves the evidence. The reviewer rejects a diff that misses a requirement, builds something out of scope, or touches a file the ticket lists under `Do not touch`.
- **A router that keeps going.** It keeps its state in a ledger file, adopts or reaps workers after a crash, retries a failed ticket a bounded number of times, stops a ticket that reaches its budget, and asks you only for product decisions.
- **A dashboard you can act from.** Approve drafts, set priorities, answer a blocked worker, pause or stop work, and see what each ticket has cost, from the desk or from a phone.

## Requirements

- A **git repository** to install into, with **bash** and **Python 3** available. The scripts use only the standard library.
- At least one of **Claude Code** (`claude`), **OpenCode** (`opencode`) or **Codex CLI** (`codex`). The launcher's non-interactive Codex trust check requires Python 3.11 or newer.
- **agent-browser** for browser checks, the checker and the reproducer:

  ```bash
  npm install -g agent-browser
  ```

  Agents call it through `bash .claude/scripts/browser.sh <args>`, which picks the first working binary (`$AGENT_BROWSER_BIN`, then `agent-browser` on `PATH`, then known install locations). `bash .claude/scripts/browser.sh --resolve` prints the choice.
- Optional: **`gh`** and an `origin` remote for pull-request landing; **`cloudflared`** or **`ngrok`** to reach the dashboard from a phone; **`qrencode`** to print the phone link as a QR code in the terminal.

## Install

Clone workov anywhere, then run the installer against your repository:

```bash
git clone https://github.com/tawfekov/workov.git
bash workov/.claude/scripts/install.sh /path/to/your-repo
```

The target must be an existing git repository. The installer copies `.claude/agents/`, `.claude/skills/`, `.claude/scripts/`, `.claude/dashboard/`, `.claude/settings.json`, `.opencode/agents/`, `opencode.json` and the `.agents/skills` symlink, creates `specs/workov.config.json` and an empty `specs/tickets/BOARD.md` only if they are absent, and writes the installed version to `.claude/workov.version`.

It is safe to run again: files that are already identical are left alone and a second run prints `already up to date`. A file it would overwrite is first moved to `<your-repo>/.workov-backup/<timestamp>/`. That includes an existing `.claude/settings.json` or `opencode.json`, so merge your own settings back by hand if you had any. It refuses to write through a symlink in the target and never copies runtime state.

**Codex permissions are optional.** The default install includes `$router` and leaves your Codex policy alone. Review [Workov's Codex settings](.codex/config.toml) before using `bash workov/.claude/scripts/install.sh --codex /path/to/your-repo`. That option creates `.codex/config.toml` only when absent. In a trusted project these settings allow Git writes, local ports and outbound networking for all Codex workspace-write sessions. If you have an existing file, choose which settings to incorporate yourself.

The installer does not edit your `.gitignore`. Add the entries it prints, because `job/` holds the dashboard access token:

```gitignore
job/
.claude/worktrees/
__pycache__/
.workov-backup/
```

`bash workov/.claude/scripts/install.sh --help` prints the usage. From inside an agent session in a workov checkout, `/setup install_into=/path/to/your-repo` runs the same installer.

## Quick start: your first merged ticket

Run these inside your repository.

**1. Configure.**

```bash
python3 .claude/scripts/apply-setup.py --tunnel local
```

This writes `specs/workov.config.json`, sets the model of every agent, generates the OpenCode agent files, and creates the dashboard access token in `job/dashboard-auth.json`. `--tunnel local` opens no tunnel (the dashboard is still reachable on your local network, behind the sign-in page: see [Dashboard access](#dashboard-access)); without it the default provider is `cloudflared`, which opens a public (token-protected) URL when the dashboard starts. For Claude Code alone, add `--preset claude-default --harness claude`. In an agent session, `/setup` asks the same questions one at a time. See [Configuration](#configuration) for every option.

**2. Write a ticket.** Use `$write-tickets` in Codex. In Claude Code or OpenCode, use the slash command below.

```text
/write-tickets Add an Export CSV button to the orders page
```

The skill reads your codebase, asks you questions one at a time until nothing is left to guess, and writes `specs/tickets/001-.../rd.md` and `eval.md` plus a row in `specs/tickets/BOARD.md` with status `draft`.

**3. Start the dashboard.**

```bash
bash .claude/scripts/start-dashboard.sh
```

It prints the local URL (`http://127.0.0.1:3080/` by default) and the access token masked to its last four characters. Reading the dashboard on the same machine needs no token. Acting from it does: print the token with `python3 .claude/scripts/apply-setup.py --show-token` and enter it through the access button in the page header.

**4. Approve the draft.** Open the ticket and press **Approve & mark ready**, or tell your agent "Mark ticket 001 ready on the board". A ticket stays `draft` until you do.

<img src="docs/images/ticket-draft-approve-light.png" width="520" alt="Ticket drawer of a draft ticket in the light theme: the requirements rendered from rd.md and an 'Approve & mark ready' button in the action bar">

**5. Run the router.** Commit your approved tickets first (workers build in git worktrees, which contain only committed files), then:

```bash
bash .claude/scripts/workov-run.sh claude     # or: codex, opencode
```

`workov-run.sh` checks for uncommitted tickets, checks the CLI, warns about unpriced models and launches the router. It starts the dashboard from your shell only when both `dashboard.enabled` and `dashboard.autoStartWithRouter` are on. Add `--dry-run` to preview the command without launching the router or dashboard.

For Codex, review project trust in an interactive terminal first. The launcher checks `codex exec --help` for support for `--subagents` and `--trust`. If trust is unknown and the CLI lacks `--trust`, it opens interactive Codex and leaves dashboard startup to you. A headless run stops if trust cannot be verified. The launcher respects your Git rules. If those rules allow an explicit exception and you want to authorize local Git writes for one run, use `bash .claude/scripts/workov-run.sh codex --allow-commits`.

To start manually, run `claude --agent router --name router --permission-mode auto` or `opencode --agent router`, then say `Build all ready tickets on the board.` In the Claude desktop app, type `/router Build all ready tickets on the board.` In Codex, run `codex '$router Build all ready tickets on the board.'`. Start the dashboard from a separate terminal if you want it to outlive the Codex session.

`claude --agent router` shows `router` as the session's agent. The desktop app and Codex have no such label, so there the router's first line is `workov router active · <harness> · <project>`.

See the [router evaluation](docs/router-evaluation.md) for scores and live build results. The [team test](tests/router-team/) runs the same ticket in disposable repositories and verifies each committed result.

**If your global `~/.claude/CLAUDE.md` forbids commits,** add an exception for workov projects before you start. Workers and the merger follow that file and cannot see permission you give in chat. The text to add is in [Worker or merger refuses to commit](TROUBLESHOOTING.md#worker-or-merger-refuses-to-commit).

**6. Watch it land.** The router dispatches the ticket to a worker. The worker builds, has the tester and the reviewer check the work, writes `results.md`, `results.json` and `evidence/`, and commits on its branch. The router verifies `results.json` against `eval.md`, the merger merges the branch into `main`, keeps the merge only if your project's lint and build pass, and marks the ticket `done`. The checker then walks the merged feature on `main`.

Stop the dashboard with `bash .claude/scripts/start-dashboard.sh --stop`.

## How a ticket flows

```mermaid
flowchart TD
    you(["You: /write-tickets"]) --> writer["Ticket writer<br/>rd.md + eval.md"]
    writer --> draft["draft"]
    draft -->|"you approve"| ready["ready"]
    ready --> router{"router"}
    router -->|"own worktree, port, test account"| worker["worker builds"]
    worker --> tester["tester runs eval.md"]
    tester -->|"FAIL"| worker
    tester -->|"PASS"| reviewer["reviewer checks the diff against rd.md"]
    reviewer -->|"CHANGES_REQUIRED"| worker
    reviewer -->|"APPROVED"| verify["router verifies results.json"]
    verify -->|"missing or failed check"| worker
    verify --> merger["merger"]
    merger -->|"direct"| done["done on main"]
    merger -->|"pr"| inreview["in-review: pull request"]
    inreview -->|"merged by a human"| done
    done --> checker["checker walks main in a browser"]
    checker -->|"break confirmed twice"| reproducer["reproducer: fix branch or report"]
    reproducer -->|"small fix"| merger
    worker -.->|"product question"| blocked["blocked: you answer"]
    blocked -.-> worker
```

1. **Write.** `/write-tickets` reserves a number and shows the ticket as `specifying` while it is written. The finished ticket is `draft`. It holds `rd.md` (summary, numbered functional requirements `FR-N`, out of scope, affected areas, `Do not touch`, dependencies) and `eval.md` (checks `E-N` of type `Browser`, `HTTP`, `CLI` or `Test`, each with steps and pass criteria). Every `FR-N` maps to at least one `E-N`.
2. **Approve.** You set the ticket to `ready`.
3. **Dispatch.** The router starts every `ready` ticket whose dependencies are done, `P0` before `P1` before `P2`, then in board order, up to the worker limit. A `solo` ticket goes to one worker; a `team` ticket goes to two or three teammates who first agree on a `contract.md` (file ownership and shared interfaces).
4. **Build and check.** The worker implements the ticket, starts its dev server, and spawns the tester and the reviewer, fixing what they find until every check passes and the review says `APPROVED`. It records the outcome in `results.json`.
5. **Verify and land.** The router checks that `results.json` has a passing entry and an evidence file for every `E-N`. A missing or corrupt file sends the ticket back to the same worker. The merger then lands it: a merge into `main` with lint and build, undone if either fails, or a pushed branch and a pull request in [PR landing mode](#landing-mode).
6. **After the merge.** The checker walks the merged feature and its neighbours on `main`, and after every N merges every flow in `specs/regression.md`. A break it reproduced twice goes to the reproducer, which either fixes it on a branch (small, local fixes) or reports the root cause.

When a worker meets a contradiction that needs a product choice, it stops and the ticket becomes `blocked`. The question shows on the dashboard and, if you configured [notifications](#notifications), arrives as a push. Your answer is written to `specs/tickets/NNN-slug/user-decision.md` and the router forwards it to the worker.

<img src="docs/images/ticket-decision-pending-light.png" width="520" alt="Ticket drawer of a blocked ticket in the light theme: a callout titled 'The worker is waiting for you' with the worker's question, a text box for the decision and a 'Send decision' button">

### Ticket statuses

`specs/tickets/BOARD.md` is the single source of truth, one table row per ticket:

```text
| # | Title | Status | Mode | Prio | Runs |
| 002 | Export orders as CSV | ready | solo | P1 | after: 001 — needs the orders API |
```

| Status | Meaning | Set by |
| --- | --- | --- |
| `specifying` | A ticket writer is writing it | `/write-tickets` |
| `draft` | Written, waiting for your approval | `/write-tickets` |
| `ready` | Approved for dispatch | you |
| `in-progress` | A worker is building it | router |
| `blocked` | Waiting for your decision | router |
| `awaiting-merge` | Verified, waiting for your approval to merge (landing `approve`) | router |
| `in-review` | Pull request open, waiting for a human (PR landing) | merger |
| `done` | Landed on `main` | merger |
| `failed` | Retries used up | router |
| `budget-exceeded` | Reached its cost or turn cap | router |

`Mode` is `solo` or `team`, `Prio` is `P0`, `P1` (default) or `P2`, and `Runs` is `alongside` or `after: 003, 005 — reason`. [CONTRIBUTING.md](CONTRIBUTING.md) has the full ticket and board grammar.

## Agents and skills

Agents are Markdown files in `.claude/agents/`, mirrored for OpenCode in `.opencode/agents/` by `apply-setup.py`.

| Agent | What it does |
| --- | --- |
| `router` | The session you talk to. Reads the board, dispatches tickets, verifies results, starts the merger, checker and reproducer, and enforces retries and budgets. Never writes application code. |
| `worker` | Builds one `solo` ticket in its own worktree, runs the tester and the reviewer, writes results and evidence, commits on its branch. |
| `teammate` | One member of an agent team on a `team` ticket. Agrees on `contract.md`, then edits only the files it owns. |
| `tester` | Runs every check in `eval.md` as written and returns PASS or FAIL per check with evidence. Never fixes anything. |
| `reviewer` | Reads the diff against `rd.md`: requirements complete, nothing out of scope, no `Do not touch` file changed. Read-only. |
| `merger` | Lands a finished branch on `main` or opens a pull request, and marks the ticket `done` or `in-review`. |
| `checker` | Walks the merged feature on `main` in a browser. In full mode walks every flow in `specs/regression.md`. Reports only breaks it reproduced twice. Read-only. |
| `reproducer` | Reproduces a reported bug twice in its own worktree, then fixes it on a branch if the fix is small, or reports. |
| `watchdog` | An analyst the router calls for one anomaly it cannot classify. The routine checks are a script, not an agent. |

Skills live in `.claude/skills/` (`.agents/skills` is a symlink to the same folder for harnesses that look there):

| Skill | What it does |
| --- | --- |
| `/write-tickets` | Turns feature requests into tickets: `rd.md`, `eval.md`, a board row, and `contract.md` for team tickets. Seeds `specs/regression.md` when the repository has none. |
| `/router` | Makes the current session the router when it was not started with `--agent router`: the Claude desktop app, Codex (`$router`) or another harness. It maps the router's tool names to the harness and names the fallbacks where one is missing. |
| `/fleet` in Claude desktop, `$fleet` in Codex | Starts the router or resumes queued merge approvals. See [App mode](#app-mode). |
| `/setup` | Configures the workflow by interview or by flags (`/setup harness=both preset=hybrid-bridge max_workers=4 dashboard=on tunnel=local`), and installs it into another repository with `install_into=<path>`. |

## App mode

The fleet skill uses the same approval process in Codex and Claude desktop. Terminal mode is the default.

### Codex

To require approval before local merges, run this once in your primary checkout and commit the configuration with your tickets.

```bash
python3 -I .claude/scripts/apply-setup.py --landing approve
```

Type `$fleet` in Codex or run `codex '$fleet'`. It uses Codex subagents. To start the dashboard from your shell and launch Codex together, run `bash .claude/scripts/workov-run.sh codex`. The launcher selects `$fleet` for app mode, approval mode or a queued or interrupted merge. Dashboard startup follows your project settings.

After pressing **Approve merge**, invoke `$fleet` again. Codex has no background wake watcher. Even with no ready tickets, the launcher can resume queued approvals and merges the router claimed before an interruption. It accepts unstaged status changes for waiting tickets and still stops for changes to ticket content.

### Claude desktop

**What differs from terminal mode**

- Type `/fleet` in the app session.
- Workers are app sessions with their own worktree when the app allows it, and subagents otherwise. The dashboard tags each worker `Session` or `Subagent`, and a session worker gets an `Open in Claude` link when the app reported one.
- Hooks (`.claude/hooks/fleet-hook.py`) report each worker's activity to the dashboard: last tool, tester and reviewer completion, and a request for attention. A worker with a hook heartbeat older than `watchdog.stallThresholdMinutes` shows as stalled; while one tool call is still running, only after four times that long.
- Landing is `approve` by default (a project already on `pr` keeps `pr`): a verified ticket waits in `awaiting-merge` until you approve the merge.

**Set up**

```bash
python3 .claude/scripts/apply-setup.py --runtime app
```

This registers the seven hook events in `.claude/settings.json` (it merges into an existing file and keeps your other entries), records `runtime: "app"` in the config, and, when you switch from terminal mode, sets `landing: "approve"` if landing was `direct` or not set. A project on `pr` keeps `pr`, and the command says so; pass `--landing approve` to switch. `--runtime terminal` removes the hook entries again. Commit the workov files, including `.claude/settings.json` and `.claude/hooks/`, on `main` first. A worker's worktree is cut from `main` and holds only committed files, and its hooks load from its own copy of the settings.

**Run**

Open the primary checkout in Claude desktop and type `/fleet`. The router starts the dashboard when enabled, dispatches workers up to `concurrency.maxParallelWorkers`, and verifies their work against `eval.md`. It runs `router-wake.sh` in the background to pick up dashboard actions. The app can also notify the router when a worker ends its turn.

**Sessions and subagents**

The router first tries to start each worker as an app session. The app only allows that on a turn you started. When the app refuses (the error says `Start sessions only on the user's own words`), the router starts the ticket as a subagent with its own worktree instead. Both kinds follow `.claude/agents/worker.md`. The ledger entry in `job/router-state.json` records `kind`, and for a session its `sessionId` and `link`.

- A ticket approved from the dashboard while you are away starts as a subagent, because no turn of yours started it.
- Whether a worker-finish wake can start the next app session is not yet verified. The subagent fallback covers it either way.
- A session worker that gets blocked asks in its own session, and the router tells you which one to open.

### Approving a local merge

For a ticket using `approve`, verification changes its status to `awaiting-merge` and sends the `awaiting_merge` notification. Fleet Control shows the branch, attempt, commit, test results and diff size. **Approve merge** queues those exact revision details in `job/control/NNN.json`. A changed branch tip, attempt or landing mode invalidates the approval.

The merger combines that commit with local `main` in a temporary worktree. Only a passing integrated build advances `main`. Builds can overlap. Workov locks the final check and fast-forward so a competing candidate must rebuild against the new `main`. A conflict or failed check leaves your checkout and other pending tickets intact. The worker must fix the issue and the router must verify the new result before you approve again. This path never pushes. See the [fleet validation results](docs/fleet-validation.md) for the retry, rollback and live Codex tests.

If the router stops after claiming approval while the ticket is still `awaiting-merge`, rerun the launcher. It checks the saved target even after the queue file is gone. If the exact merge already landed, the merger returns its original commit and finishes the outstanding status updates. The router then runs the checker.

With `landing: "approve"`, a regression fix the reproducer produces is not merged for you: you get a `needs_human` notification naming the branch, and the router merges it only when you say so in the router chat. `direct` and `pr` landing are unchanged.

## Fleet Control dashboard

`bash .claude/scripts/start-dashboard.sh` starts a Python server (`.claude/scripts/dashboard-server.py`) that serves one self-contained page (`.claude/dashboard/index.html`, no build step and no external assets). Everything on the page is read from files the agents write: the board, worker heartbeats (`job/status.json` in each worktree), the router ledger (`job/router-state.json`) and the harness session logs. Changes are pushed to the page over Server-Sent Events, with a 3-second poll as the fallback.

The header names the project and each project gets its own dashboard on its own port, so several repositories can run side by side. The script flags are `--port`, `--tunnel`, `--stop` and `--help`.

There are six views. The URL hash keeps the view and the open ticket (`#board`, `#ring`, `#graph`, `#telemetry`, `#ports`, `#audit`, `#ticket/005`).

### Board

The view in the screenshot at the top. A strip of stations counts the tickets per stage, and a **Needs you** list collects everything that waits for you: a worker's question, a failed or over-budget ticket, a stalled or dead worker, drafts to approve. The four columns are Plan, Queue, Building and Done. A card in Building shows its pipeline step (Build, Review, Merge), `Attempt N of M`, and what it has spent against its cap. A ticket that waits for another ticket in the same column stands indented under it. Done is grouped into Today, Yesterday and Earlier. **Dispatch now** tells the router to start the ready tickets at once, and on a wide screen with a mouse a draft can be dragged onto Queue to approve it.

Below the columns, the Agents section shows each live worker with its phase, latest note, commit, and meters for turns and estimated cost:

![Agents section: two worker cards with phase, note, turns used and cost counted against the ticket budget, and one ticket-writer card](docs/images/agents-heartbeats-dark.png)

### Ring

The same fleet as one picture: a core with one segment per worker slot, the waiting tickets around it, and a tick on the rim for each done ticket, with the Needs you list and a count per status underneath.

![Ring view: a core reading '2 of 4 running' with one green and one amber worker slot, waiting tickets around it, done tickets as ticks on the rim, and the Needs you list below](docs/images/ring-desktop-dark.png)

### Ticket drawer

Opening a ticket shows its Requirements, Evaluation and Contract as rendered Markdown, Results as a grid of checks from `results.json`, the Evidence files, and the tail of the worker's Logs. The action bar sets the priority, pauses the ticket, re-runs the checker or stops the worker.

![Ticket drawer on the Results tab: build, lint, test and reviewer outcomes, then one PASS row per eval check with a link to its evidence file](docs/images/ticket-drawer-results-dark.png)

### Graph

Open work laid out by its `Runs` dependencies: rows by state (Stopped, In flight, Ready, Draft), columns by how many levels of open work stand ahead, with a line naming what can start now.

![Graph view in the light theme: tickets grouped into Stopped, In flight, Ready and Draft rows, two dispatch-ready tickets outlined, and dependency lines to the tickets that wait on them](docs/images/graph-desktop-light.png)

### Telemetry

Token use and estimated cost come from the Claude Code session logs (`~/.claude/projects/`), the OpenCode database (`~/.local/share/opencode/opencode.db`) and the Codex session logs (`~/.codex/sessions/`), priced with `telemetry.rates`. Unknown models use the highest configured input, output and cache prices independently. `workov-run.sh` lists those models before each run. Set a price with `python3 .claude/scripts/apply-setup.py --rate MODEL=IN/OUT[/CACHE]`. Every figure is an estimate. The window can be this run, today or all time.

![Telemetry view: total tokens, estimated cost, cache savings and sessions, an hourly cost trend, cost by agent role, and a per-ticket table with the spend counted against each budget](docs/images/telemetry-desktop-dark.png)

### Ports and Audit

**Ports** shows whether the main, reproducer and worker dev-server ports are listening, and the latest watchdog report. The server runs `watchdog-check.sh --json` on startup and every `watchdog.intervalSeconds` and writes `job/watchdog-report.json`. **Audit** lists every action taken from the dashboard, successful or not, from `job/audit.jsonl`.

The same checks run by hand:

```bash
bash .claude/scripts/watchdog-check.sh                   # health report
bash .claude/scripts/watchdog-check.sh --json            # the same, as JSON
bash .claude/scripts/watchdog-check.sh --reap            # dry run: stale worker worktrees
bash .claude/scripts/watchdog-check.sh --reap --apply    # salvage evidence, then remove them
```

### Themes

The page follows the system light or dark setting. The System panel can force Auto, Dark or Light, or switch to a second style called Cyberpunk. The choice is stored in the browser.

## Phone access

Set the tunnel provider to `cloudflared` or `ngrok` (`python3 .claude/scripts/apply-setup.py --tunnel cloudflared`) and start the dashboard in a terminal. It prints the public URL and, when `qrencode` is installed, a QR code that signs the phone in. The QR code carries the access token, so never share a picture of it. The **Phone link** button in the page header copies the same link.

Below 768 px the page changes shape: the views move to a bottom bar, the header becomes a one-line status, the stage columns stack, and a ticket opens full screen with its actions pinned to the bottom.

<p>
  <img src="docs/images/board-phone-dark.png" width="250" alt="Board on a phone: the Needs you list with a decision, a failed ticket and a draft, above the bottom navigation bar">
  <img src="docs/images/ring-phone-dark.png" width="250" alt="Ring on a phone: the fleet ring above the Needs you list and the status counts">
  <img src="docs/images/ticket-phone-dark.png" width="250" alt="A blocked ticket full screen on a phone: the worker's question with a decision box, and priority, Pause, Re-run checker and Stop worker pinned to the bottom">
</p>

A visitor who is not on the machine itself and has no token sees only a sign-in page. See [Dashboard access](#dashboard-access) for the rules.

## Configuration

`specs/workov.config.json` is the one config file. `/setup` and `python3 .claude/scripts/apply-setup.py` write it, running `apply-setup.py` again with no flags changes nothing, and you can edit it by hand. Secrets never live in it: the dashboard token is in `job/dashboard-auth.json` and notification secrets are in `job/notify-secrets.json`, both under the gitignored `job/`.

| Block | Default | Meaning |
| --- | --- | --- |
| `version` | `0.1` | Config version. `apply-setup.py` exits `3` without writing if the file is from a newer workov. |
| `harness` | `both` | `claude`, `opencode` or `both`. |
| `preset`, `models.<agent>` | `hybrid-bridge` | Model and effort of each agent, per harness. |
| `concurrency` | 4 workers; ports 3000, 3090, 3101 | `maxParallelWorkers`, `mainPort`, `reproducerPort`, `workerBasePort`. |
| `dashboard` | on, port 3080, `cloudflared` | `enabled`, `autoStartWithRouter`, `port`, `allowRemoteActions`, `tunnel.provider`. |
| `budget.defaults` | `usd: 10.0`, `turns: 300` | Per-ticket caps. |
| `landing` | `direct` | `direct`, `pr` or `approve`. |
| `runtime` | `terminal` | `terminal` or `app`. See [App mode](#app-mode). |
| `regression.everyNMerges` | `1` | Full regression sweep after every N merges; `0` turns it off. |
| `watchdog` | `script`, 60 s, 15 min | `mode`, `intervalSeconds`, `stallThresholdMinutes`. |
| `notifications.providers` | `[]` | Push providers. |
| `telemetry.rates` | built-in table | USD per million tokens (`in`, `out`, `cache`) by model name. |
| `project.name` | directory name | Optional name shown in the dashboard and in push titles. |
| `dispatch.autoOnApprove` | `true` | Whether an Approve wakes an idle router at once. |

`python3 .claude/scripts/apply-setup.py -h` lists every flag:

| Flag | Effect |
| --- | --- |
| `--preset NAME`, `--harness claude\|opencode\|both` | Model preset and target harness |
| `--max-workers N` | Maximum parallel workers |
| `--budget-usd FLOAT`, `--budget-turns INT` | Default per-ticket caps |
| `--landing direct\|pr\|approve` | Landing mode |
| `--runtime terminal\|app` | Where the router runs. `app` registers the fleet hook in `.claude/settings.json` |
| `--dashboard on\|off`, `--port N` | Dashboard on or off, and its port |
| `--tunnel cloudflared\|ngrok\|local` | Tunnel provider |
| `--main-port N`, `--reproducer-port N`, `--worker-base-port N` | Dev-server ports |
| `--remote-actions on\|off` | Allow dashboard actions, or refuse all of them |
| `--auto-dispatch-on-approve on\|off` | Whether an Approve wakes the router by itself |
| `--watchdog-mode script\|agent`, `--watchdog-interval SECONDS` | Watchdog mode and cadence |
| `--regression-every-n-merges N` | Regression sweep cadence |
| `--worker-delegate none\|codex\|opencode` | Let workers delegate listed subtasks |
| `--notify-ntfy TOPIC` | Add or update an ntfy provider |
| `--rate MODEL=IN/OUT[/CACHE]` | Set a model's price in `telemetry.rates`, USD per 1M tokens (repeatable; cache defaults to 10% of IN) |
| `--regenerate-token`, `--show-token` | Rotate the dashboard token; print it in full |

### Presets and models

| Preset | Claude Code | OpenCode |
| --- | --- | --- |
| `hybrid-bridge` (default) | `opus` router, `sonnet` for every other agent | `openai/gpt-5` router, `anthropic/claude-sonnet-4-5` workers, `openai/o3` reviewer and reproducer, `openai/gpt-4.1` merger, `openai/gpt-4.1-mini` tester, checker and watchdog |
| `claude-default` | `opus` router, `sonnet` for every other agent | `anthropic/claude-opus-4` router, `anthropic/claude-sonnet-4-5` for every other agent |
| `deepseek-lean` | `sonnet` router, workers, reviewer and reproducer; `haiku` for the small roles | `deepseek/deepseek-chat` router and small roles, `deepseek/deepseek-reasoner` workers, reviewer and reproducer |
| `budget` | `sonnet` at medium effort for router and workers, `sonnet` at high effort for reviewer and reproducer, `haiku` for the small roles | `openai/gpt-4.1` router and reproducer, `anthropic/claude-sonnet-4-5` workers at medium effort, `openai/o3` reviewer, `openai/gpt-4.1-mini` for the small roles |
| `opencode-openai` | `opus` router, `sonnet` workers, reviewer, reproducer and merger; `haiku` tester, checker and watchdog | `openai/gpt-5` router and workers, `openai/o3` reviewer and reproducer, `openai/gpt-4.1` merger, `openai/gpt-4.1-mini` tester, checker and watchdog |

To change one agent, edit `models.<agent>` in the config and run `apply-setup.py` again. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to add a preset.

### Budgets and retries

- **Budget.** Every ticket is capped at an estimated **$10.00** and **300 worker turns** by default. Change the defaults with `--budget-usd` and `--budget-turns`, or one ticket with a `## Budget` section in its `rd.md` (`- USD: 20`, `- Turns: 400`). The turn cap is a hard stop set when the worker is spawned. The cost cap is checked by the router once per cycle from the telemetry of the running dashboard, counting only spend since the ticket's first dispatch. While the dashboard is not running the cost cap is not enforced; the turn cap still is. A ticket that reaches a cap becomes `budget-exceeded` and is never retried automatically.
- **Retries.** A stalled or failed worker is dispatched again up to `maxRetries` times, **2** by default, so a ticket gets at most three attempts. Each retry receives the findings of the previous attempt. Override it per ticket with a `## Retries` section (`- maxRetries: 3`). A ticket that uses up its retries becomes `failed`.

### Concurrency and ports

| Role | Config key | Default |
| --- | --- | --- |
| Main checkout (checker) | `concurrency.mainPort` | 3000 |
| Dashboard | `dashboard.port` | 3080 |
| Reproducer | `concurrency.reproducerPort` | 3090 |
| Worker slot N | `concurrency.workerBasePort + N - 1` | 3101, 3102, ... |

Each worker slot also gets a test account name (`t001`, `t002`, ...); the checker uses `t000` and the reproducer `t090`. `concurrency.maxParallelWorkers` (default 4) is the number of slots.

Two projects on one machine need different ports. `apply-setup.py` refuses ports that clash inside one project, records each project in `~/.workov/projects.json`, and prints `WARNING: port overlap` when another registered project uses the same ports. It never changes a port by itself. `start-dashboard.sh` is the exception for the dashboard port: if another process holds it and you did not pass `--port`, it starts on the next free port and saves that to the config.

### Landing mode

An explicit `- Mode: direct`, `- Mode: approve` or `- Mode: pr` in a ticket's `## Landing` section overrides the project default. Omit the section to inherit the project setting. Check a ticket with `python3 -I .claude/scripts/landing.py mode NNN`.

- **`direct`** (default): the merger merges a verified ticket into `main`.
- **`pr`**: the merger pushes the branch and opens a GitHub pull request, the ticket waits as `in-review`, and the router polls the pull request until a human merges it. Set it for the project with `--landing pr`, or for one ticket with a `## Landing` section (`- Mode: pr`) in its `rd.md`. It needs `gh` and an `origin` remote.
- **`approve`** requires [approval for the verified commit](#approving-a-local-merge) before the merger can advance local `main`. Set it with `--landing approve` (the default after `--runtime app`, unless landing was already `pr`), or for one ticket with `- Mode: approve` in its `## Landing` section.

### Notifications

`bash .claude/scripts/notify.sh <event> "<message>" [ticket-id] [--dry-run]` pushes a message to every provider subscribed to the event. With no provider configured it does nothing and exits `0`, and a failed delivery is logged to `job/logs/notify.log` without failing the caller. `--dry-run` prints what would be sent, with secrets masked, and makes no network call.

Three providers ship: **ntfy**, **Telegram** and **Slack**.

- **ntfy.** Pick a hard-to-guess topic, subscribe to it in the ntfy app, and register it:

  ```bash
  python3 .claude/scripts/apply-setup.py --notify-ntfy my-topic-k3x9q2
  ```

  A bare topic posts to `https://ntfy.sh/<topic>`; a target that starts with `http://` or `https://` is used as it is. On the public server the topic name is the only access control, and it is stored in the config.
- **Telegram.** Create a bot with `@BotFather`, send the bot a message, read your chat id from `https://api.telegram.org/bot<TOKEN>/getUpdates`, and add:

  ```json
  { "type": "telegram", "botToken": { "secretRef": "telegram-1" }, "chatId": "<chat id>", "events": ["needs_human", "budget_exceeded"] }
  ```

- **Slack.** Create an incoming webhook and add:

  ```json
  { "type": "slack", "webhook": { "secretRef": "slack-1" }, "events": "all" }
  ```

Entries go in `notifications.providers` in the config. A secret field (`botToken`, `webhook`, or `auth` for a protected ntfy topic) is a reference, never the value: `{"secretRef": "<id>"}` resolves from `job/notify-secrets.json`, and `{"env": "WORKOV_<NAME>"}` reads an environment variable.

```json
{ "version": 1, "secrets": { "telegram-1": "<bot token>", "slack-1": "<webhook URL>" } }
```

If you paste a secret inline, the next `apply-setup.py` run moves it into `job/notify-secrets.json` (mode `0600`) and leaves a reference behind. An unknown provider type or event name is a config error: `apply-setup.py` refuses to write and `notify.sh` exits `3`.

`events` is `"all"` or a list of:

| Event | Sent when |
| --- | --- |
| `worker_blocked` | A worker needs a decision. The message carries the question and a link that opens the ticket on the dashboard. |
| `budget_exceeded` | A ticket reached its budget cap. |
| `retries_exhausted` | A ticket used up its retries. |
| `ticket_done` | A ticket was merged. |
| `regression_confirmed` | A regression sweep confirmed a break. |
| `needs_human` | The router needs you: a decision, an escalation, or a degraded swarm to resume. |
| `watchdog_stall` | A worker's heartbeat is older than `watchdog.stallThresholdMinutes`. |
| `awaiting_merge` | A ticket reached the merge gate (status `awaiting-merge`) and waits for your approval. |

### Supported harnesses

| Harness | Role |
| --- | --- |
| **Claude Code** | Runs the router and every agent. Team tickets use agent teams, which `.claude/settings.json` switches on. The router arms `.claude/scripts/router-wake.sh` in the background, so an approval, a dashboard action or a decision wakes an idle router within seconds without a chat message and without spending tokens while it waits. |
| **OpenCode** | Runs the router (`opencode --agent router`) from the generated `.opencode/agents/` and `opencode.json`. The wake watcher is not available, so dashboard changes are picked up when you next message the router. |
| **Claude desktop app** | Use `/router` or [`/fleet` in app mode](#app-mode). It follows the same `router.md` and starts the same agents as Claude Code. Differences: no `router` label (the first line of the reply says `workov router active`), and the router runs on the model and effort picked in the app, not the ones configured for the router. |
| **Codex CLI** | Runs `$router` or [`$fleet`](#codex) with Codex subagents. Workers set up their own worktrees. Team owners share one ticket worktree and publish distinct heartbeats in the primary checkout. Turn limits are cooperative. Dashboard approvals are picked up on the next message because there is no wake watcher. A nested `delegate-task.sh codex` call skips with exit 75. |

With `--worker-delegate codex` a worker can hand off tasks listed under `## Delegatable subtasks` to `delegate-task.sh codex exec`. A reviewer can request a second opinion with `delegate-task.sh codex review`. The worker reviews every delegated diff and the tester and reviewer gates stay the same. `--worker-delegate opencode` does the same through OpenCode.

## Safety limits

### On the work

- A ticket is never dispatched before you approve it.
- Each worker works in its own worktree and branch, and the reviewer checks the diff against the ticket's `Do not touch` list and its scope.
- Per-ticket budget (cost and turns) and a bounded number of retries, as [above](#budgets-and-retries). The cost cap needs the dashboard running; with it off, only the turn cap applies.
- When three tickets fail in one run, the router stops dispatching and asks you whether to continue or stop.
- When workers of three or more tickets die of the same provider-wide cause within five minutes, the swarm is marked degraded and nothing is dispatched until it recovers or you resume it.
- A stale worktree is never removed before its evidence and results are copied to the main checkout, and worktrees of merged tickets are removed only when you ask.
- A merge that fails lint or build is undone. In PR mode the merger never force-pushes and never merges the pull request itself.
- The router keeps its state in `job/router-state.json`, so a crashed or restarted router adopts live workers instead of building a ticket twice.

### Dashboard access

The server listens on all network interfaces, so who may see what is decided per request:

- **Local** means a request from the machine itself (a loopback address, a `Host` of `localhost` or an IP address, and no proxy headers). Local requests may read without a token. Tunnel traffic also arrives from loopback but carries proxy headers, so it is never local. A `Host` with any other name is treated as remote, which stops DNS rebinding.
- **Everyone else**, on the LAN or through a tunnel, gets a sign-in page for `/` and `401` from every API route until they present the token.
- **Actions always need the token**, even locally, and only in a header (`Authorization: Bearer` or `X-Auth-Token`), never in a query string or from the cookie alone. An action from another origin is refused with `403`, and one that is not `application/json` with `415`. Every action is written to the audit trail. `--remote-actions off` turns dashboard actions off: every action is then refused with `403`, also on the machine itself.
- The first visit through a tunnel with `/?token=...` sets an HttpOnly `workov_session` cookie for 30 days and the page removes the token from the URL. A local visit sets no cookie.
- **Five wrong tokens lock that visitor out for 10 minutes.** The count is kept per visitor, so someone else's failures do not lock out your phone, and the machine itself is never locked out by LAN or tunnel traffic. Keep `dashboard.tunnel.provider` set to the tunnel you run, because that decides which header identifies a visitor.
- Responses never carry a secret: the dashboard token and notification secrets are masked in every JSON response and text evidence file. Evidence is served inert (images as images, everything else as plain text), and the page runs under a strict Content-Security-Policy and cannot be framed.
- The token is stored on disk only in `job/dashboard-auth.json`; a browser you signed in with also keeps it. Rotate it with `python3 .claude/scripts/apply-setup.py --regenerate-token`.

[TROUBLESHOOTING.md](TROUBLESHOOTING.md) covers token rotation, lockouts and `401`, `403` and `415` answers.

## Repository layout

```text
.
├── .claude/
│   ├── agents/                  # router, worker, teammate, tester, reviewer, merger, checker, reproducer, watchdog
│   ├── skills/
│   │   ├── router/SKILL.md      # /router or $router
│   │   ├── setup/SKILL.md       # /setup
│   │   ├── write-tickets/SKILL.md   # /write-tickets
│   │   └── fleet/SKILL.md       # /fleet in Claude desktop or $fleet in Codex
│   ├── hooks/
│   │   └── fleet-hook.py        # reports worker activity to the dashboard in app mode
│   ├── scripts/
│   │   ├── install.sh           # install workov into an existing repository
│   │   ├── workov-run.sh        # run ready tickets or resume approvals
│   │   ├── landing.py           # resolve landing mode and integrate approved commits
│   │   ├── worker_activity.py   # shared heartbeat and stall rules
│   │   ├── apply-setup.py       # write the config, set agent models, generate the OpenCode files
│   │   ├── start-dashboard.sh   # start or stop the dashboard and its tunnel
│   │   ├── dashboard-server.py  # dashboard API and page server
│   │   ├── telemetry.py         # token and cost attribution
│   │   ├── watchdog-check.sh    # stall, port and worktree checks; reaping
│   │   ├── router-wake.sh       # wakes an idle router on approvals, actions and decisions
│   │   ├── notify.sh            # push notifications
│   │   ├── browser.sh           # finds a working agent-browser and names browser sessions
│   │   ├── delegate-task.sh     # hands a task to the Codex or OpenCode CLI
│   │   ├── log.sh               # bounded log files for job/logs/
│   │   └── selftest.py          # self-test suite
│   ├── dashboard/
│   │   ├── index.html           # the Fleet Control page
│   │   └── signin.html          # the sign-in page for remote visitors
│   └── settings.json            # switches on agent teams for Claude Code; holds the fleet hook in app mode
├── .opencode/agents/            # generated OpenCode agent files
├── .agents/skills               # symlink to .claude/skills
├── .codex/config.toml           # optional sandbox settings (install.sh --codex)
├── opencode.json                # generated OpenCode project config
├── specs/
│   ├── workov.config.json       # the config
│   ├── regression.md            # flows the checker walks in full mode
│   └── tickets/
│       ├── BOARD.md             # the board
│       └── NNN-slug/            # rd.md, eval.md, contract.md (team), results.md, results.json, evidence/
├── docs/images/                 # screenshots used in this README
├── LICENSE                      # Workov's MIT license
├── README.md, CONTRIBUTING.md, TROUBLESHOOTING.md, CHANGELOG.md
├── PRODUCT.md, DESIGN.md        # what the dashboard is for, and its design system
└── workov-guide.html            # a visual guide to the workflow, as one HTML page
```

At run time a gitignored `job/` folder appears in the main checkout: the router ledger (`router-state.json`), the dashboard token (`dashboard-auth.json`), the watchdog report, the audit trail (`audit.jsonl`), swarm health (`swarm-state.json`), dashboard action requests (`control/`) and worker logs (`logs/`). Worker worktrees live under `.claude/worktrees/`, each with its own `job/status.json` heartbeat.

The `specs/regression.md` in this repository lists the flows of workov's own dashboard. It is not installed; `/write-tickets` creates one for your project.

## Troubleshooting

[TROUBLESHOOTING.md](TROUBLESHOOTING.md) is a runbook of symptom, cause and fix. The entries most people need first:

- [Port conflicts](TROUBLESHOOTING.md#port-conflicts)
- [Stale worktrees](TROUBLESHOOTING.md#stale-worktrees)
- [The phone shows a Sign in page](TROUBLESHOOTING.md#the-phone-shows-a-sign-in-page)
- [Dashboard lockout](TROUBLESHOOTING.md#dashboard-lockout)
- [Tunnel failures](TROUBLESHOOTING.md#tunnel-failures-cloudflared--ngrok)
- [Failed tickets and retries](TROUBLESHOOTING.md#failed-tickets-and-retries)
- [Budget-exceeded recovery](TROUBLESHOOTING.md#budget-exceeded-recovery)
- [Approved tickets wait until I message the router](TROUBLESHOOTING.md#approved-tickets-wait-until-i-message-the-router)
- [agent-browser not working](TROUBLESHOOTING.md#agent-browser-not-working)

## Contributing

Changes to workov are made the way workov works: as tickets, built in a worktree, checked by the tester and the reviewer. [CONTRIBUTING.md](CONTRIBUTING.md) covers the rules, the ticket and board grammar, and how to add a preset, a notification provider or an agent. [CHANGELOG.md](CHANGELOG.md) lists what each version contains.

The self-test suite must pass before any change to the workflow merges:

```bash
python3 .claude/scripts/selftest.py                # full suite
python3 .claude/scripts/selftest.py --list         # check names
python3 .claude/scripts/selftest.py --filter auth  # a subset
```

It builds a throwaway repository, starts the real dashboard server on a spare port against it, and checks the access rules, action validation, board parsing, evidence safety, the audit trail, that `apply-setup.py` changes nothing on a second run, and that no secret sits in a file git would commit.

## License

Workov is available under the [MIT License](LICENSE). Keep the copyright and permission notice with copies or substantial portions of Workov. The installer saves the notice in `.claude/workov.LICENSE` and leaves your project's root `LICENSE` untouched.
