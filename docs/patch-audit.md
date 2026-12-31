# Which Workov patches still run?

**48 scripts remain after removing 91 historical patches.** The current repository uses 21 of them. The other 27 are manual tools kept for legacy users pending confirmation of external use. None is needed for a fresh installation of this revision.

The [inventory](patch-inventory.csv) has one row per remaining script. The pre-cleanup audit in commit `bece9ab` recorded all 139 scripts. The cleanup removed only its `Historical` entries, totaling 8,081 lines and 514,444 bytes.

| Use | Files | Current role |
| --- | ---: | --- |
| Install | 15 | Required in order to generate the agent instructions |
| Migration | 1 | Supports older project-hosted hubs |
| Test | 5 | Required by tests that still apply patches to fixtures |
| CLI | 21 | Manual commands taking an installation folder or a specific file |
| Folder | 6 | Manual commands that run from a fleet or hub folder |

## Verification of the 27 manual tools

**Avoid applying these tools as a batch.** On a current installation three of them restore older code that removes features or privacy protections. Use the [installer](../install.sh) for an upgrade.

Each tool ran separately on fresh copies of both a neutral hub and a managed project. I supplied the documented working directory or explicit path, including file arguments for HTML and delivery scripts. I compared file contents, permissions and symlink targets before and after each run. Both installations produced the same results across all 54 trials. A second run of each of the 25 successful commands on each target produced no further changes.

| Result on each target | Scripts | Finding |
| --- | ---: | --- |
| No change | 21 | The shipped files already contain the behavior or a newer implementation. The inventory lists the corresponding source location for each tool. |
| Moved existing CSS | 1 | `dashboard-topbar` changes the position of the navigation stylesheet. Its contents and the rest of the document match. |
| Removed features | 2 | `board-operations` removes the nested ticket checkbox. `dashboard-views` removes delivery grouping and parts of nested ticket rendering. |
| Regressed privacy checks | 1 | `workspace` overwrites the current Workspace API with an older template. Three privacy tests failed on each patched copy. |
| Exited with an error | 2 | `fast-state` expects old process lookup decorators. `review-branch` expects inline branch resolution that now lives in the stage engine. Neither wrote changes. |

On both targets, the dashboard smoke test passed after each of the four tools that changed files. It missed all three regressions. Comparing the [board controls](../hub-files/.claude/dashboard/index.html#L4945), [delivery grouping](../hub-files/.claude/dashboard/index.html#L7874-L7887) and [nesting logic](../hub-files/.claude/dashboard/index.html#L8265-L8266) exposed the UI changes. The [Workspace tests](../tests/test_workspace_secrets.py) passed on both unmodified targets with one Windows-only skip. The [manual Workspace patch](../patches/workspace.cjs#L40-L49) replaced the module containing the [current filters](../hub-files/.claude/scripts/wv_workspace.py#L1000-L1032).

No code in the current repository calls these 27 tools. The original audit found no exact mentions of their former filenames in GitHub issues, pull request descriptions or comments in the upstream repository and contributing fork. The old installer listed 26 of them. It supplied no arguments, so `review-branch` had no target. `land-skip-push` was never listed. Both were tested with explicit targets here. Older deployments and private automation may still call these tools.

The names here and in the inventory reflect the Workov theme rename. To map an older manual command to its current filename, run `git diff --name-status -M40% e1acafc HEAD -- patches/` and look for the file in the rename list.

## Why the number fell

The [previous installer](https://github.com/tawfekov/workov/blob/a88453fcedb16353a3ce6edf5553949b80b5345e/install.sh) listed 136 names. [Commit bb27442](https://github.com/tawfekov/workov/commit/bb27442f43412a38c26fcd4e2e59bc68d1c44830) switched to shipping the finished hub. The current loop retains 13 old names and adds two extracted agent rules, `agent-implementer` and `agent-stages`. Of the 123 names dropped from the loop, six still have migration or test callers. Only `land-skip-push.cjs` appears in neither installer list.

The [desktop launcher](../app/add-project.js#L23-L50) calls the same [installer](../install.sh#L158-L169) for the hub and projects. It copies `overlay/` and `hub-files/` before applying the 15 patches to the generated agent instructions. [Electron packaging](../app/package.json#L92-L107) still selects the entire patches directory. [Syntax checking](../scripts/check-syntax.sh) also enumerates the scripts. Neither proves that an installed workflow executes a patch.

## The 15 installation steps

Each name below is a file in [patches/](../patches/) with the `.cjs` extension. The last column shows what happened when that single step was omitted from the ordered sequence. The results matched with and without setup.

| Order | Script | Purpose | Effect of omission |
| ---: | --- | --- | --- |
| 1 | `agents` | Router, worker and merger instructions | 6 agent files differ |
| 2 | `worker` | Implementer and mockup instructions | `designer` fails |
| 3 | `agent-implementer` | Configured default implementer | 2 files differ |
| 4 | `resource-rules` | Package manager and resource limits | 18 files differ |
| 5 | `ask-before-skip` | Owner decision before skipping checks | 7 files differ |
| 6 | `never-discard` | Preserve uncommitted work | 16 files differ |
| 7 | `router-no-heavy` | Keep heavy checks out of the router | 2 files differ |
| 8 | `designer` | Designer handoff and approved mockups | 2 files differ |
| 9 | `worker-worktree` | Confine edits to the worker worktree | 2 files differ |
| 10 | `router-drafts-wait` | Wait for dispatch on draft tickets | 2 files differ |
| 11 | `router-projects` | Scope router actions to the selected project | 2 files differ |
| 12 | `router-gate-skips` | Check pending decisions and reap workers | 2 files differ |
| 13 | `agent-stages` | Stage ownership and planner behavior | 3 files differ |
| 14 | `worker-no-agents` | Worker and teammate self-review rules | `evidence-sheets` fails |
| 15 | `evidence-sheets` | One evidence file per check | 4 files differ |

Two sections can be reviewed separately if these rules are consolidated. The [designer runner generator](../patches/designer.cjs#L13-L32) skipped an existing `mockup.cjs`. The [delivery rewrite](../patches/evidence-sheets.cjs#L20-L42) skipped an existing evidence integration. Both scripts still changed agent instructions. Replaying `worker.cjs` on its own after `designer.cjs` reintroduced earlier instructions into both worker files.

## Six additional callers

| Patch | Repository path |
| --- | --- |
| `neutral-hub.cjs` | [Migration](../wv-bin/wv-migrate-hub.py#L375-L385) looks for it when applying a migration to a hub without the neutral marker. Keep it available for [older installations](../MIGRATION-HUB.md). |
| `agy-worker-steps.cjs` | [Antigravity worker timeline test](../tests/test_agy_worker_steps.py#L62) |
| `claude-runtime.cjs` | [Claude runtime fixture](../tests/test_claude_runtime.py#L199) |
| `gemini-runtime.cjs` | [Gemini runtime fixture](../tests/test_gemini_runtime.py#L342) |
| `stages-v2.cjs` | [Dashboard stage test](../tests/e2e_stages.py#L60-L65) applies it twice. |
| `quick-actions.cjs` | [Dashboard smoke test](../tests/smoke_dashboard.cjs#L48) runs through [the headless test](../tests/headless.cjs). |

The [evidence test](../tests/test_evidence.py#L65) also calls `evidence-sheets.cjs`, already counted in the 15. Keep the 12 companion fragments and stylesheets listed in the inventory for the five test scripts. Preserve `patches/install-files.py`, `patches/office/` and `patches/workspace.vendor/`. Installation uses them directly.

## Verification of the cleanup before the theme rename

The checks ran in disposable Linux environments using Python 3.12 and Node 22. The 27 manual tools were tested only on throwaway copies. The following results are for the unmodified installation after cleanup.

| Check | Result |
| --- | --- |
| Fresh hub and managed project with optional global commands | All 475 non-Git files and links matched the pre-cleanup installation after normalizing two generated dashboard tokens, a migration timestamp and key order in the runtime manifest. The same comparison passed with the 27 manual tools omitted. |
| Python tests | 175 passed, 1 Windows-only test skipped |
| Node test scripts | 5 of 5 passed |
| Vendored hooks | 30 passed |
| Vendored workflow self-test | 83 passed, 1 LAN check skipped |
| Installed hub self-test | 82 passed, 2 skipped for LAN and the source-only install check |
| Dashboard | 66 stage checks passed with simulated agents and publishing. Headless startup, smoke checks and shutdown passed. |
| Syntax | 274 files passed |

The original installer audit also tested the ordered sequence with each step omitted in turn. In both default and `--no-setup` modes, 13 omissions changed the final agent instructions and two failed in later steps. The [installation table](#the-15-installation-steps) records the results. Those transformations are the scope to consider for a Python port.

The checks did not cover a real pre-neutral hub migration, alternative worker-fleet sources, desktop packaging, Windows or macOS.
