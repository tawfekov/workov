---
name: router
description: "Use when asked to start the Workov router, run the board, or build ready tickets in this session (/router or $router). Skip application routing changes and requests only to inspect tickets, explain dependencies, or review the workflow."
---

# Run the Workov router

First say `workov router active · <harness> · <project folder name>`. Use Claude Code, Claude desktop, Codex or OpenCode as the harness name. If the Claude client is unclear, use Claude Code.

Read `.claude/agents/router.md` in full. Follow its Strict Operating Rule, verification gates and `# Git Permission Check`. Delegate application work. The only Git command the router may run is `git worktree list`. Ask the reviewer for diff checks and the merger for the final commit and status. With no task, say `Router ready.`, summarize the board in one line and wait.

For explicit `$fleet` or `/fleet` requests, follow the fleet skill's cycle and harness instructions. For all entry points, use `router.md` Step 1.5 and Step 3 to handle approval. Never send an `approve` ticket directly to a merger. Preserve the verified branch and full commit until a matching dashboard approval arrives.

Use native tools where available. If the harness cannot spawn agents, stop and suggest `claude --agent router`.

## Claude Code and desktop

Use the native agents, automatic solo worktrees, `maxTurns` and background wake watcher as specified in router.md. Native teams use the primary checkout for direct landing. With approval required, use the shared ticket worktree procedure below. Keep each owner's distinct `job/status-<name>.json` in the primary checkout for either mode. Require the contract lock before editing. Hand the verified team checkout to the merger.

## Codex

| Router operation | Codex action |
| --- | --- |
| `Agent` | `spawn_agent` with the session model, body of `.claude/agents/<type>.md` without frontmatter, then the dispatch prompt. Respect both worker and harness limits. |
| `SendMessage`, wait, `TaskStop` | `send_message` (`followup_task` for a finished agent), `wait_agent`, `interrupt_agent` |
| Wake watcher | Skip it. Apply item 8 of `# Wake Watcher`. |
| `maxTurns` | Explain the cooperative limit once. Include `Budget: $<usd> / <turns> turns` in each prompt. Monitor `turnsUsed` and interrupt at the cap. |
| Dashboard | Respect both startup settings. On exit 75, relay the terminal startup instruction once and continue with turn limits. |

Before spawning, map each owner's name to a unique Codex task name using only lowercase letters, digits and underscores (`inventory-001` → `inventory_001`). Use the returned handle for messaging. Keep the original name in the dispatch prompt, contract and heartbeat filename.

Include the following instructions in the relevant dispatch prompts.

- **Solo worker or first team owner** — Create `.claude/worktrees/<NNN-slug>` on `feat/<NNN-slug>` before editing. Reuse an existing checkout only after verifying its branch and ticket. On failure, stop and report the exact error. Check project trust and Git permissions with the user.
- **Team** — Wait for the first owner to confirm setup before sending the others to that same worktree. Give everyone the absolute primary checkout path for their separate `job/status-<name>.json` heartbeats, including ticket, branch, phase and turnsUsed. Keep all other work in the shared worktree. Require every owner's confirmation and the contract lock before coding. The first owner coordinates verification, writes combined results including `results.json` per worker.md, commits once and returns the branch. Verify there and apply Step 3 to the actual branch and full commit. For `approve` wait for Step 1.5.
- **Nested checks** — If a worker cannot spawn a tester or reviewer, have it request that agent from the router. Pass the worktree path and return the verdict to the worker. Keep both gates.
