---
name: fleet
description: "Run or resume Workov's fleet with /fleet in Claude desktop or $fleet in Codex. Dispatch ready tickets, verify worker evidence and process queued dashboard merge approvals. Use for explicit fleet requests, not code reviews or read-only board questions."
---

# Run the Workov fleet

Read `.claude/agents/router.md` in full. Follow its Git Permission Check, ledger, dispatch guard, budgets, retry policy and verification steps. You orchestrate. Delegate application changes, testing, Git writes and landing. Use `git worktree list` to confirm this project folder is the primary checkout. Stop if it is a linked worktree. Respect both `dashboard.enabled` and `dashboard.autoStartWithRouter`.

Read `specs/worker-fleet.config.json`. Announce the harness and landing default. Resolve each ticket's effective mode with `python3 -I .claude/scripts/landing.py mode NNN`. Only `approve` tickets wait for dashboard approval. Never infer permission to merge from a request to start the fleet. On restart, follow Step 1.5 for claimed approvals even if the queue is empty. Finish one merger and its status commit before starting another.

## Codex — `$fleet`

Use `.claude/skills/router/SKILL.md` for its Codex tool map, worktree setup and named team heartbeats. A bare `$fleet` requests a full cycle, including outstanding approvals. Run Step 1 and Step 1.5 even when no ticket is ready. For an approvals-only request do not dispatch new work. Follow the shared merge gate in `router.md`. Use separate tester, reviewer, merger and checker agents. Give every worker its budget and monitor the cooperative turn limit.

Use Codex native subagents and their returned handles. Never call Claude session tools, install Claude hooks, or wait on `router-wake.sh`. On a new turn recover verified attempts from the ledger and committed results, even if the original worker is gone. For a refused merge or failed build follow the router's retry and re-verification rules.

The dashboard runs outside Codex. If startup exits 75, give the terminal command once. When only tickets waiting for owner approval remain, report the waiting tickets and end the turn. Tell the owner to press **Approve merge** and invoke `$fleet` again (or run `bash .claude/scripts/workov-run.sh codex`). Do not poll, auto-approve, or dispatch a replacement for a verified ticket. The rest of this file applies only to Claude desktop.

## Claude desktop — `/fleet`

Require `runtime: "app"`. If missing, explain `python3 -I .claude/scripts/apply-setup.py --runtime app` and stop. Follow the normal router cycle. Replace solo worker startup and waiting as below. Keep the shared team and merge instructions from `router.md`.

## Starting a worker

Try a session first. Call `start_session` with:

- `initiation: "user_asked"`
- `context: "fresh"`
- `use_worktree: true`
- `source_branch: "main"`
- `branch_name: "feat-NNN-slug"` (a request: see below)
- `model`: the value of `models.worker.claude.model` in the config
- the worker brief below as the prompt, including `Budget: $<usd> / <turns> turns`

If the result is an error whose text contains `Start sessions only on the user's own words`, the app refused because this turn was not started by the owner. Start the ticket as a subagent instead: the Agent tool with `subagent_type: "worker"` and `isolation: "worktree"`, and the same worker brief as the prompt. Any other error is reported to the owner in one line, and the ticket stays `ready`.

The app may rewrite the requested `branch_name` (it can add the owner's branch prefix and a suffix). The real branch is the one in the worker's `job/status.json` `branch` field. Use that for verification and when you call the merger, never the requested name.

Record `kind: "session"` or `kind: "subagent"` in the ticket's `dispatched` ledger entry either way, with the real `branch` (from the worker's `job/status.json`, once its first heartbeat appears) and `worktree`, the worker's worktree path, taken from `git worktree list` by matching the worker's branch (also once the first heartbeat appears). For a session, also record `sessionId` from the `start_session` result, and `link` only if that result or the session-listing tool gives an app link for it (it must start with `claude://` or `https://`). Do not invent a link. The dashboard shows an Open in Claude link only when the ledger has one.

### Worker brief

Use this text, with `NNN`, `<slug>`, `<kind>` and `<main path>` (the absolute path of this main checkout) filled in:

> You are the worker for ticket NNN in this repository. First, before anything else, create `job/ticket.json` in your working folder with exactly: `{"ticket": "NNN", "slug": "<slug>", "kind": "<kind>", "main": "<main path>"}` and exclude `job/` if needed using the path returned by `git rev-parse --git-path info/exclude`. Then read `.claude/agents/worker.md` and follow it for ticket NNN. Run the tester and reviewer as subagents. The board in the main checkout is the source of truth for the ticket's status: the `**Status:**` line in your own copy of `rd.md` may still say `draft` because the owner's approval is not committed, so treat the ticket as approved and never refuse or pause because of that line. Do not merge or push. Finish with your branch, full commit SHA, PASS or FAIL, and a one-line summary.

Add the ticket folder, port, test account, attempt and budget from `router.md` Step 2. Require the worker to return the full committed SHA with the actual branch. Pass `maxTurns` to the fallback agent and to the session tool if supported. When a hard limit is unavailable, state that once, track `turnsUsed` in the heartbeat and stop the session at the cap.

## Merge gate

Use `router.md` Step 3 for verification and Step 1.5 for consuming `approve_merge`. Save each worker's actual branch, attempt and full verified commit. Never substitute a branch name for the approved commit. If `main` advanced during verification, recheck the same claim per Step 1.5. For conflicts or failed builds, use the session steering instructions below and require fresh verification and approval.

## After a ticket lands

When the merger and the checker are both done for a ticket that had a session worker, tell the owner in one line that the worker's session can be archived, and name it (the session title, or the branch from the ledger entry), for example: `Ticket NNN landed. Its worker session "<name>" can be archived.` Worktree cleanup follows the reap rules in `router.md`, unchanged.

## Waiting

End every turn by starting `bash .claude/scripts/router-wake.sh` with the shell tool's background mode, then stop. When it exits, you are woken. Read its `ROUTER_WAKE` line and run one cycle.

While any `kind: "session"` ticket is dispatched and not yet verified, arm `bash .claude/scripts/router-wake.sh --timeout <watchdog.intervalMinutes × 60>` instead of the default, so a session that finishes without the app's note is still noticed. On a `timeout` wake, run a normal cycle: its reconcile reads each session worker's `job/status.json`.

A wake turn was not started by the owner, so `start_session` is likely to be refused on it. That is expected: the fallback in "Starting a worker" covers it.

## How you learn a worker finished

- **Session worker.** When a session you started ends its turn, the app delivers a note to you quoting the start of that session's last message. Treat the note as a hint, never as proof.
- Verify from files in the worker's worktree: `job/status.json` (`phase` of `done` or `blocked`, and `branch`) and `specs/tickets/NNN-slug/results.json`. The worktree path is in the ledger entry or in `git worktree list`. Then verify as `router.md` Step 3 says.
- If no note arrives, the next wake cycle's reconcile reads the same files, so nothing is lost. While a session ticket is unverified the watcher has a timeout (see "Waiting"), so that cycle comes within `watchdog.intervalMinutes` even when nothing else wakes you.
- **Subagent worker.** It returns its result directly to you, as in terminal mode.

## Sessions that ask questions

A session worker asks in its own session. When its `job/status.json` says `phase: "blocked"` (or the note says it is blocked), confirm from that file, set the ticket `blocked` (as `router.md` Step 3 item 4 says) and tell the owner which session to open. A subagent worker returns its question to you, and you handle it as `router.md` Step 3 says.

## Steering a session worker

For a ticket whose ledger entry has `kind: "session"`, the worker is an app session, not a subagent, so `router.md`'s `SendMessage`-to-subagent and `TaskStop` instructions are replaced by these:

- Send findings or a decision (failed verification, a failed merge, an owner's answer) with `SendMessage` to the ledger's `sessionId`.
- Stop it (`stop_worker`, `pause_ticket`, a budget cap) with the app's stop-session tool (`stop_session`) by `sessionId`.
- **A refused `SendMessage` that carries findings or a decision** (failed verification, failed merge): mark the attempt failed per the retry policy and re-dispatch the ticket as a subagent, carrying the findings under `## Previous attempt findings`. First try to stop the old session with `stop_session`; if that is refused too, tell the owner in one line which session to stop by hand, naming its `sessionId`.
- **A refused `stop_session` for `stop_worker`, `pause_ticket` or a budget cap**: do not re-dispatch and do not consume a retry. Apply the ledger and board effects exactly as `router.md` says for that action (for `stop_worker` the ticket goes back to `ready`; for `pause_ticket` it stays paused), and tell the owner in one line which session to stop by hand, naming its `sessionId`. Never start a second worker for a ticket whose session may still be running.

Subagent tickets keep the `router.md` instructions unchanged.
