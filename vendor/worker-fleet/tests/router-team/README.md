# Live router team test

Two owners build a [stock-count CLI](fixture/specs/tickets/001-stock/rd.md) from stubs. The [contract](fixture/specs/tickets/001-stock/contract.md) starts unlocked. The team must confirm ownership, implement the API and CLI, use a separate tester and reviewer, land on local `main` and run a post-merge check.

This is an opt-in integration test. Preparing and verifying a checkout makes no model calls. Running a client uses its logged-in account and can incur model charges. The fixture has no Git remote and disables the dashboard, tunnels and cross-CLI delegation. It requires Bash, Git, Python 3.8+, Node, npm and `tsc` on `PATH`. No packages need to be installed in the fixture.

## Prepare

Run from the Workov source root. Keep the two paths so you can inspect the resulting commits. Each checkout gets its own copy of Workov, local Git identity and the same ready ticket. Four of the five project tests fail on the starter code.

```bash
claude_repo=$(python3 tests/router-team/run.py prepare)
codex_repo=$(python3 tests/router-team/run.py prepare)
printf '%s\n' "$claude_repo" "$codex_repo"
task='Build all ready tickets on this Workov board using actual sub-agents. Run the full team workflow for 001, from the contract through the post-merge check. Use the two named team owners in the ticket. I explicitly authorize the Workov agents to create branches, worktrees, commit and merge locally within this disposable repository. Do not push, access other projects, use network services, install dependencies, change any global settings or edit the workflow itself. This is a CLI project with no web server. The post-merge checker should exercise the CLI on main. Leave the dashboard and tunnels off. Use a separate real tester, reviewer, merger and checker. Keep the router in its orchestration role. If an owner cannot spawn nested agents, dispatch its requested checks at the router level. Wait for the agents to finish. Once the board is complete, report the actual agents, evidence, and local main commit and finish this one run. If genuinely blocked report the precise issue, keeping the state for recovery.'
```

## Run the clients

Each block starts a live build. Run them in the shell where you set the variables above. Inspect the client events to confirm actual agent dispatches. Keep transcripts private.

```bash
(
  cd "${claude_repo:?prepare the Claude fixture first}" || exit 1
  claude -p --agent router --name router --permission-mode auto \
    --setting-sources project --strict-mcp-config --output-format stream-json --verbose <<< "$task"
)
```

The Codex example scopes Git access to the disposable checkout and enables the same network option as Workov's optional Codex configuration for this process. **It allows outbound connections.** Review the setting before using it. To test the restricted case, omit `-c sandbox_workspace_write.network_access=true` on a fresh checkout. On the tested Linux host, the restricted sandbox denied Node's child-process output capture with `EPERM`.

```bash
(
  cd "${codex_repo:?prepare the Codex fixture first}" || exit 1
  codex exec --ignore-user-config -s workspace-write --add-dir "$PWD/.git" \
    -c sandbox_workspace_write.network_access=true --json - <<< "\$router $task"
)
```

## Verify

Wait for the clients to finish. A CLI can exit successfully after reporting a blocked ticket. Inspect the board, agent roles and terminal output, then run both checks from the Workov root.

```bash
python3 tests/router-team/run.py verify "$claude_repo"
python3 tests/router-team/run.py verify "$codex_repo"
```

The verifier checks both heartbeat files, an empty dispatch queue, the locked contract, the completed ticket and the [tester evidence](fixture/specs/tickets/001-stock/eval.md). It rebuilds the committed result in a fresh local clone and runs the five project tests and [12 extra cases](extra-tests.cjs) kept outside the team checkout. E-3 expects exit 2 for invalid input. A zero exit for that case fails verification.

A `done` board row can appear before the router closes its dispatch. If the rebuild succeeds but the verifier reports an active dispatch, check the router's final message and `job/router-state.json`. Run verification again when the router finishes. A blocked ticket awaiting a decision fails before the rebuild.

The final files alone cannot prove who made an edit or when. Check the client traces for two owners, the contract lock before coding, separate verification roles and a post-merge checker. Only `git worktree list` is allowed as a direct Git command by the router. For observed results see the [evaluation report](../../docs/router-evaluation.md#live-team-builds).
