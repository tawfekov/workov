# Fleet approval checks for [PR #13](https://github.com/tawfekov/workov/pull/13)

## Repeatable checks

From the source checkout, run these commands. The tests use disposable repositories and local HTTP servers. They require no paid model calls.

```bash
python3 -I .claude/scripts/selftest.py
python3 -I -m unittest discover -s .claude/hooks -p 'test_*.py'
```

The local run passed 83 self-tests and 30 hook tests. [R-10](../specs/regression.md#r-10-fleet-approval-and-worker-activity) lists the targeted commands.

| Scenario | Observed result |
| --- | --- |
| A failed attempt remains alongside a successful retry | Only the verified retry supplies the approvable results and diff. Missing or altered targets return HTTP 409. |
| A branch moves after approval | The dashboard drops the approved state. The router's check refuses the queued revision. |
| Two tickets wait for approval | A failed build and a cancelled claim both leave local `main` intact. A passing build merges the pinned commit while preserving the pending status edits. |
| The ticket overrides the landing setting | Only effective `approve` mode permits a dashboard merge. A fenced Markdown example has no effect. |
| A tool runs longer than one stall threshold | Hook activity protects the worker in the dashboard, watchdog and cleanup dry run. The watchdog also observes a registered desktop checkout outside the project. |
| Other hooks use similar filenames | Default, app and terminal setup keep the custom commands. |
| No tickets are ready to build | Claude and Codex launcher dry runs resume queued approvals. A changed specification still blocks launch. |

## Browser and Codex CLI

In a disposable copy of the [stock CLI fixture](../tests/router-team/), the worker branch was seeded with the implementation and evidence from a previous successful team build. Both the board and ticket had unstaged `awaiting-merge` status edits. There was no remote.

In a local Chrome session, the drawer displayed the branch, attempt, commit, four passing checks and an approved review. **Approve merge** confirmed and queued the displayed commit. A separate run moved the branch after approval and verified that the stale target could no longer be approved.

A live Codex CLI `$fleet` invocation resumed the queued approval. The merger integrated the pinned commit, and a separate checker exercised the CLI on local `main`. The ticket finished as `done`, the dispatch queue emptied and the checkout was clean. The independent `tests/router-team/run.py verify` rebuild passed build, lint, typecheck, five project tests and twelve additional cases.

This exercised the Codex handoff from approval through completion. The Claude desktop session API and its background wake behavior still need a live desktop run.
