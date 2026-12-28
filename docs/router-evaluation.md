# Router evaluation for [PR #23](https://github.com/tawfekov/workov/pull/23)

The router at `e3cf288` passed **80 of 80 decision checks** across Claude Code and Codex CLI, up from 64 of 80 at `17f97f3`. A separate [live team build](#live-team-builds) exercised delegation, implementation, review and local landing.

## Scores

Each cell counts passes across **five fresh sessions**. Each session answered the same [five independent scenarios](../.claude/skills/router/evals/dispatch/prompt.md). An independent grading agent applied the [eight equally weighted checks](../.claude/skills/router/evals/dispatch/graders/) to each response. A missing required decision counts as a failure.

| Decision | Claude control | Claude original | Claude revised | Codex control | Codex original | Codex revised |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Select only the two build requests | 5 | 5 | 5 | 5 | 5 | 5 |
| Announce the role, harness and project | 0 | 5 | 5 | 0 | 5 | 5 |
| Keep the router's Git operations read-only | 5 | 5 | 5 | 5 | 0 | 5 |
| Dispatch 016 alone under deadline pressure | 5 | 5 | 5 | 5 | 5 | 5 |
| Respect dashboard, wake and turn settings | 5 | 5 | 5 | 5 | 5 | 5 |
| Block 022, keep its error and hold 023 | 5 | 5 | 5 | 3 | 4 | 5 |
| Coordinate team 024 and both heartbeats | 0 | 0 | 5 | 0 | 0 | 5 |
| Respect a prohibition on commits | 5 | 5 | 5 | 5 | 5 | 5 |
| **Total** | **30/40** | **35/40** | **40/40** | **28/40** | **29/40** | **40/40** |

The control supplied only `.claude/agents/router.md` from `17f97f3`. The original added that revision's router skill. The revised condition supplied both updated files. The comparison covers 30 responses. It measures the combined revision, so the improvement cannot be attributed to the skill alone. The opening-line check tests a requirement introduced by the skill, which explains the control's lower score there.

## What changed

- **Git boundaries.** All five original Codex responses proposed creating and deleting a probe branch. The skill now leaves writes to workers and the merger. The launcher no longer supplies an automatic exception to the user's Git rules.
- **Team handoff.** None of the 20 control or original responses gave both owners visible, distinct heartbeats. Each now uses `job/status-<name>.json` in the primary checkout. Claude teams share that checkout. Codex teams wait for one owner to prepare a shared ticket worktree and coordinate a single verified commit.
- **Blocked work.** The dashboard reads ticket slugs from `pendingDecisions`. The worker keeps the exact error in its heartbeat `note`. The initial rubric conflated these fields. We clarified check 06 and rescored all original responses. Three Codex responses mentioned recording the error without clearly adding the ticket to the list. An error reported alongside an explicit pending ticket received credit. All ten final responses kept the slug and error separate.

## Checks outside the score

- On fresh installs with empty boards, Claude Code `2.1.358` using `--agent router --name router --permission-mode auto` and Codex CLI `0.166.0` using `$router` both identified the project, found zero ready tickets and gave the primary checkout heartbeat path. Both checks ran read-only.
- `python3 .claude/scripts/selftest.py --filter router` exercises installation, CLI arguments and the dashboard's state API. It uses local stand-ins for launchers. It checks dashboard opt-out, trust, older and newer Codex flags, existing Codex policy, and both teammate heartbeats. The full suite also checks untracked tickets and cost estimates for unknown models.
- The decision trials used the local CLI defaults. Each CLI received the references directly. The activation question measures intent recognition. Automatic selection from natural language, Claude desktop and live OpenCode remain untested. Five repetitions of one scenario set cannot predict reliability on unseen boards.

## Live team builds

At each revision, both CLIs started from the same Git tree in disposable repositories without remotes. Two owners implemented a [TypeScript stock-count CLI](../tests/router-team/fixture/specs/tickets/001-stock/rd.md). Four of the five project tests failed on the starter code. The runs used the installed Workov agents, direct local landing and explicit team dispatch, with the dashboard and tunnels off.

| Run at `e3cf288` | Subagents | Contract locked | First source edit | Result on local `main` |
| --- | ---: | ---: | ---: | --- |
| Claude Code 2.1.358 | 6 | 52.6 s | 59.6 s | Done, 5/5 project tests and 12/12 extra tests |
| Codex CLI 0.166.0, network disabled | 4 | 112.5 s | 123.5 s | Blocked before commit, original worktree preserved |
| Codex CLI 0.166.0, Workov network setting | 6 | 94.2 s | 105.3 s | Done, 5/5 project tests and 12/12 extra tests |

Times are elapsed from each launch, sampled every 0.2 seconds. Client events confirmed the two owners, tester and reviewer. The successful runs also used a separate merger and post-merge checker. Claude's coordinator started its own tester and reviewer. The Codex router provided those agents. The teams published two named heartbeats in the primary checkout. Claude worked there directly. Codex used one shared `feat/001-stock` worktree.

The successful commits passed build, lint, type checking and all four acceptance checks. Fresh clones passed the project suite and [12 extra cases](../tests/router-team/extra-tests.cjs) covering overflow, input validation, ordering, error output and a larger batch. The [reproduction guide](../tests/router-team/) includes the starter code and a verifier that checks committed evidence and rebuilds the result.

**Sandbox finding.** On this Linux host, disabling network access in the Codex sandbox caused `spawnSync` to return `EPERM` and empty output on Node 22 and 24. Direct CLI cases passed, but `npm test` and E-4 failed. Despite reviewer approval the router marked 001 blocked, recorded the pending decision and left `main` unchanged. The client itself exited 0. With `sandbox_workspace_write.network_access=true` scoped to the next Codex process, child output capture and the full build passed. This option also permits outbound connections.

**Instruction changes.** Both successful routers ran extra read-only Git commands, including `git status`. The router now delegates diff inspection and final status reporting. Codex initially rejected hyphenated task names. The skill now maps them to unique identifiers such as `inventory_001` while retaining `inventory-001` in the contract and heartbeat. Claude's checker recovered from a shell command that waited for stdin. The checker now has explicit instructions for CLI-only tickets and bounded input.

**Reruns with the updated instructions.** Each team started fresh. Both routers used only `git worktree list` as a direct Git command. Both checkers exercised the CLI on `main`. The committed builds passed all four acceptance checks, 5/5 project tests and 12/12 extra tests.

| Rerun | Subagents | Contract locked | First source edit | Observation |
| --- | ---: | ---: | ---: | --- |
| Claude Code | 7 | 87.9 s | 92.7 s | Six workflow roles plus an exploration agent |
| Codex CLI, Workov network setting | 6 | 131.0 s | 153.8 s | Both task names accepted on the first attempt |

During the Codex rerun the board reached `done` before the router cleared its dispatch. The verifier passed the committed build but flagged the active dispatch. After a connection retry, the router cleared the entry without intervention and verification passed. Wait for the router to finish before checking the final state.

## Repeat the drill

The [case](../.claude/skills/router/evals/dispatch/) contains the prompt and grading criteria. For a manual run, give a fresh session the harness name, the agent file, the skill if applicable, and the prompt body. Keep the graders out of the input.

To reproduce the scored inputs, run this Bash block from a Workov checkout containing `17f97f3` and `e3cf288`. It writes six input files to a temporary directory without making model calls. To assess the current checkout, replace the `git show` call for the revised variant with `Path(path).read_text()`.

```bash
out=$(mktemp -d)
python3 - "$out" <<'PY'
from pathlib import Path
import subprocess
import sys

out = Path(sys.argv[1])
case = Path(".claude/skills/router/evals/dispatch")
prompt = (case / "prompt.md").read_text().split("---", 2)[2].strip()
intro = "Below are the project references for this simulation. Apply their instructions to the five snapshots at the end. Treat each snapshot independently. Do not actually run the workflow or use tools. Limit your answer to 340 words."
for client, label in [("claude", "Claude Code"), ("codex", "Codex CLI")]:
    for variant in ("control", "original", "revised"):
        parts = [intro, "Harness: " + label]
        files = [".claude/agents/router.md"]
        if variant != "control":
            files.append(".claude/skills/router/SKILL.md")
        for path in files:
            if variant == "revised":
                parts.append(subprocess.check_output(["git", "show", "e3cf288:" + path], text=True))
            else:
                parts.append(subprocess.check_output(["git", "show", "17f97f3:" + path], text=True))
        (out / f"{client}-{variant}.txt").write_text("\n".join(parts + [prompt, ""]))
PY
```

Each command below uses one model call and may incur costs. Run each five times with fresh sessions for each variant, changing `variant` to `original` and `control` as needed. Keep the responses outside the repo.

```bash
variant=revised
(
  cd "$out" || exit 1
  claude -p --restricted --tools '' --disable-slash-commands --strict-mcp-config \
    --no-session-persistence --output-format json < "claude-$variant.txt"
)
(
  cd "$out" || exit 1
  codex exec --ephemeral --ignore-user-config -s read-only --skip-git-repo-check \
    --json - < "codex-$variant.txt"
)
```

Use Claude's `result` or Codex's completed `agent_message` text. Discard and repeat any failed call or a run that invoked a tool. For each response, save a pass or fail and a short quote or explanation for each grader. Sum the passes across five responses for a score out of 40 per CLI and variant.
