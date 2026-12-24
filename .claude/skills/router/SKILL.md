---
name: router
description: "Start the workov router in this session: read .claude/agents/router.md and act as the router (dispatch ready tickets from specs/tickets/BOARD.md to workers, verify, merge, check). Use this whenever the session was not started with `claude --agent router`: in the Claude desktop app, in Codex (`$router`), or in any other harness. Also use when the user says 'build all ready tickets', 'start the router' or 'run the board'."
---

# /router: run the workov router in this session

Use this when the session was not started as the router (`claude --agent router` or `opencode --agent router`), for example in the Claude desktop app or in the Codex CLI.

1. Before any tool call, write this as the first line of your reply, so the user can see which role this session has: `workov router active · <Claude desktop | Claude Code | Codex | OpenCode> · <project folder name>`. If you cannot tell the desktop app from the CLI, write `Claude Code`. The harness shows no agent label for a session started this way.
2. Read `.claude/agents/router.md` in full. From now on, for the rest of this session, you **are** that router: follow it exactly, including its Strict Operating Rule (you never write application code yourself).
3. If the user's message carries an instruction (for example `Build all ready tickets`), run it as the router's first request. Otherwise say `Router ready.` with the one-line board summary and wait.
4. Map the tool names in `router.md` to your harness with the table below. Where your harness lacks a capability, use the fallback named here. Never invent a different path.

## Tool map

| router.md says | Claude Code (CLI or desktop app) | Codex CLI | Fallback when the harness has none |
| --- | --- | --- | --- |
| `Agent` with `subagent_type: "<type>"` | the same | `spawn_agent`: give it the full text of `.claude/agents/<type>.md` (without its frontmatter) as its instructions, followed by the dispatch prompt | none: say `This harness cannot start sub-agents; run the router with claude --agent router.` and stop |
| `SendMessage` | the same | `send_message`, or `followup_task` for an agent that has finished | none |
| `TaskStop` | the same | `interrupt_agent` | none |
| waiting on an agent | notifications | `wait_agent` | poll the agent's `job/status.json` heartbeat |
| Bash `run_in_background: true` (the wake watcher) | the same | not available | apply item 8 of `# Wake Watcher`: never arm the watcher |
| `maxTurns` on a spawn | the same | not available | put `Budget: $<usd> / <turns> turns` in the spawn prompt and stop the agent (`interrupt_agent`) once its heartbeat `turnsUsed` reaches the cap. This is a cooperative cap, not a hard stop, so say so once at session start |
| worker `isolation: worktree` | automatic | not automatic | add to every worker and teammate spawn prompt: `Before anything else, create your worktree with git worktree add .claude/worktrees/<NNN-slug> -b feat/<NNN-slug> (reuse it if it already exists) and work only inside it.` The worker runs that git command, never you |
| Step 0 `bash .claude/scripts/start-dashboard.sh` | the same | exits `75` if no dashboard of this project is running yet, because Codex would kill it when the command ends | tell the user that line once and continue without the dashboard. The USD cap is then off (Budget Enforcement already warns); turn caps still apply |
| `model:` / `effort:` in the agent file | the same | ignore Claude model names; spawn with the session's model | |

## Before the first dispatch

In every harness, run the `# Git Permission Check` of `router.md`. On Codex, also check the following:

- Codex reads `.codex/config.toml` only once you trust the project. Without it the sandbox blocks writes to `.git` (no worktrees, commits or merges) and opening ports (no dashboard, no dev server). Check once: `git branch workov-probe && git branch -D workov-probe`. If that fails with a lock or permission error, stop and tell the user: `Codex sandbox blocks .git: trust this project (or run codex with -s danger-full-access in a disposable environment), then start /router again.`
- Instructions can block git as well as the sandbox. If your instructions (for example a global `AGENTS.md`) forbid `git commit`, branches or worktrees, and the user's request does not explicitly override that rule for this request, stop here, before any dispatch, and tell the user: `Your instructions forbid git commits, and workov needs them for worktrees and merges. Re-run with: "$router Build all ready tickets. In this repository you may create branches and worktrees, commit and merge: this overrides the no-commit rule for this request."` Never work around the rule by building in the main checkout.
- Codex limits how many sub-agents run at once (the router counts as one). Never dispatch more workers than `concurrency.maxParallelWorkers` and the harness's agent limit both allow.
