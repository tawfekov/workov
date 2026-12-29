# Changelog

All notable changes to workov are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The version is the `version` field in `specs/workov.config.json`.

## [Unreleased]

- Workov now uses the [MIT License](LICENSE). The installer copies the notice to `.claude/workov.LICENSE` and leaves the host project's license untouched.
- Codex CLI and the Claude desktop app can run the router through the new `router` skill (`$router` in Codex, `/router` in the desktop app). The skill maps the router's tools to the harness and names its fallbacks.
- `install.sh --codex` creates `.codex/config.toml` only when absent. These optional settings allow Git writes and outbound networking in trusted workspace-write sessions.
- Fixed: `delegate-task.sh codex exec` used `--full-auto`, which Codex 0.179 removed, so every delegated task failed. It now uses `-s workspace-write`.
- Fixed: `delegate-task.sh codex review` reran without the read-only sandbox when the first run failed, and hid Codex's errors.
- Fixed: `start-dashboard.sh` reported a sandbox that forbids sockets as "port in use by a process that is not this project's dashboard". It now says the session may not open network ports.
- Fixed: `.codex/config.toml` pointed `writable_roots` at `.codex/.git`, because Codex resolves it relative to the `.codex/` folder. It is now `../.git`.
- Fixed: under Codex the router improvised when git was blocked: it built in the main checkout, marked tickets `in-review` and dispatched dependent tickets. The router, the worker and the `router` skill now stop and ask, and the skill catches instructions that forbid commits before the first dispatch.
- Fixed: `delegate-task.sh codex` called from inside Codex now skips cleanly (exit 75) instead of failing with `Read-only file system`.
- Unknown models now use the highest configured price in each token category, including cached input.

- `workov-run.sh <codex|claude|opencode>` checks tickets and CLI support, respects dashboard startup settings and warns about unpriced models. Codex checks project trust and requests a Git exception only with `--allow-commits`.
- The router leaves Git writes to agents. Codex teams share a worktree and publish named heartbeats in the primary checkout. See the [router evaluation](docs/router-evaluation.md) for scores and repeatable scenarios.
- Codex uses compatible task names while preserving the original ticket owner names. The checker can verify a CLI-only ticket without a web server. A [live team test](tests/router-team/) covers local builds with Claude Code and Codex.
- Added: `apply-setup.py --rate MODEL=IN/OUT[/CACHE]` sets a model's price in `telemetry.rates`.
- Fixed: inside Codex, `start-dashboard.sh` started a server that Codex killed as soon as the command ended. It now refuses with exit 75 and says how to start the dashboard so it stays up.

- Added: the router checks for instructions that forbid commits before the first dispatch in every harness, not only Codex, and shows the exception to add. Before, a no-commit rule in `~/.claude/CLAUDE.md` stopped each ticket only after it was built.
- Added: a router started through the skill announces itself with `workov router active · <harness> · <project>`, because the desktop app and Codex show no agent label.

### Fleet approvals in Claude desktop and Codex

- Codex now supports `$fleet`. Invoke it again after dashboard approval. The launcher can resume both queued and claimed approvals even with no ready tickets. It recognizes an already merged revision during recovery.
- Concurrent approval builds can run together. Workov serializes the final check and update of local `main` so a stale candidate cannot leave its changes staged.
- The dashboard and merger agree on the verified branch, attempt, commit and effective landing mode. Integration checks run in a temporary worktree to protect other pending tickets on failure.
- The dashboard, watchdog and cleanup use the same activity timestamps and grace period for running tools. Setup preserves unrelated hooks with similar names.

- `/fleet` skill: runs the router in a Claude desktop app session. Workers start as app sessions when the app allows it and as subagents when it refuses; the ledger records `kind`, and for sessions `sessionId` and `link`.
- Merge gate: landing mode `approve`, board status `awaiting-merge`, dashboard action `approve_merge` and notify event `awaiting_merge`. The merger accepts a ticket in `awaiting-merge`.
- Hooks: `.claude/hooks/fleet-hook.py` writes `job/hook-status.json` for each worker (identified by its `job/ticket.json` marker). The dashboard shows last activity, tester and reviewer completion, a stall flag from the hook heartbeat (a running tool call gets four times the threshold), the worker kind and an `Open in Claude` link.
- Setup: `apply-setup.py --runtime app|terminal` merges the seven hook events into `.claude/settings.json` without replacing it, and records `runtime` in the config. Switching to `app` sets landing to `approve` only when it was `direct` or not set; `pr` is kept.
- Workers write the `job/ticket.json` marker as their first step when the router's brief gives them marker values. Terminal-mode workers skip it.
- `/api/state` worker entries carry `link` from the router ledger when it is an `https://` or `claude://` URL.
- Dashboard: a card shows `merge approved` and `merging` after **Approve merge**; a second approval during a merge is refused; `awaiting-merge` cannot be set by hand; Review opens the first draft; only fleet workers are listed under Agents.

## [0.1]

First release of workov.

- Ticket-driven workflow for Claude Code, OpenCode and the Codex CLI: `/write-tickets` turns feature requests into `rd.md` + `eval.md`, and the `router` dispatches ready tickets to workers in isolated git worktrees or to an agent team.
- Agents: `router`, `worker`, `teammate`, `tester`, `reviewer`, `merger`, `checker`, `reproducer` and `watchdog`.
- Fleet Control Dashboard with a board, live worker cards, dependency chains, approvals, telemetry and budgets, reachable locally or through a Cloudflare Tunnel or ngrok.
- Token-based dashboard auth, push notifications (ntfy, Telegram, Slack), a script-scheduled watchdog, and direct or PR landing.
- `install.sh` to install the workflow into an existing git repository, `/setup` (`apply-setup.py`) to configure it, and `selftest.py` to check it.
