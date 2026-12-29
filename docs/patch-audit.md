# Which Workov patches still run?

**Keep 21 of the 139 CommonJS patch scripts for current repository workflows.** Fresh installations require 15. Migration needs one more, and five support tests. The other 118 have no execution caller identified in this checkout. This audit leaves all of them in place.

Audited [PR #24 at da94410](https://github.com/tawfekov/workov/pull/24/commits/da94410bf4ed2abc80bf10d73249dd4f445cbc3a). The [per-script inventory](patch-inventory.csv) records the consumer, old and current installation order, omission result, and behavior on a fresh hub for every file.

| Use | Files | Recommendation |
| --- | ---: | --- |
| Install | 15 | Keep in order. All 15 affect the final output or a later step. |
| Migration | 1 | Keep `neutral-hub.cjs` while upgrades from project-hosted hubs are supported. |
| Test | 5 | Keep in the repository until the tests are changed to exercise shipped files directly. |
| CLI | 21 | Check external usage. Each script documents a standalone Node command. |
| Folder | 6 | Check external usage. Each script describes running from a fleet or hub folder. |
| Historical | 91 | First archive candidates. The old installer listed these files. I found no current caller or explicit command or working-directory instructions. |

## Why the number fell

The [previous installer](https://github.com/tawfekov/workov/blob/a88453fcedb16353a3ce6edf5553949b80b5345e/install.sh) listed 136 names. [Commit bb27442](https://github.com/tawfekov/workov/commit/bb27442f43412a38c26fcd4e2e59bc68d1c44830) switched to shipping the finished hub. The current loop retains 13 old names and adds two extracted agent rules, `agent-implementer` and `agent-stages`. Of the 123 names dropped from the loop, six still have migration or test callers. Only `tmzm-land-skip-push.cjs` appears in neither installer list.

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
| `tmzm-quick.cjs` | [Dashboard smoke test](../tests/smoke_dashboard.cjs#L48) runs through [the headless test](../tests/headless.cjs). |

The [evidence test](../tests/test_evidence.py#L65) also calls `evidence-sheets.cjs`, already counted in the 15. Keep the 12 companion fragments and stylesheets listed in the inventory for the five test scripts. Preserve `patches/install-files.py`, `patches/office/` and `patches/tmzm-workspace.vendor/`. Installation uses them directly.

## What the tests established

I used disposable Linux checkouts, isolated home directories, local Git repositories, Python 3.12 and Node 22. All omissions and individual patch runs happened on copies.

- **Installer comparison.** I captured the staging tree immediately before and after the patch loop. Replaying the complete loop reproduced the output. I then ran 15 single omissions in each of two modes, default and `--no-setup`. In each mode 13 omissions changed final agent files and two caused the later failures shown above.
- **Fresh installs with only 15 scripts.** I installed a hub and a managed project with optional global commands, then repeated the installs at the same paths with the other 124 scripts absent. All 475 non-Git files and links matched in path, mode, content or link target after normalizing two generated dashboard tokens and one migration timestamp. This comparison included the shared tools and configuration.
- **Regression tests with 21 scripts.** With the other 118 files absent, 175 Python tests passed and one Windows-only test skipped. All five Node test scripts passed with app dependencies installed. The installed hub reported 82 passes and two skips for the LAN and source-only checks. The dashboard passed all 66 stage checks and the headless smoke test.
- **Individual replay.** I ran each patch against its own copy of an already installed hub. For the 118 without repository callers, 110 exited successfully without changing file contents, four wrote changes and four failed. An unchanged result can mean a feature was already present or a script skipped its target. The need for a patch during installation is determined by the omission tests.

### Risks before cleanup

**Do not replay the historical scripts as a batch on a live hub.** [The old Workspace installer](../patches/tmzm-workspace.cjs#L40-L49) overwrote `wv_workspace.py` with its older template during replay. That template lacks the [filtering added to the shipped module](../hub-files/.claude/scripts/wv_workspace.py#L1000-L1032). Three more scripts rewrote the current dashboard HTML, `tmzm-boardops`, `tmzm-nav` and `tmzm-rebuild2`. Four could no longer find expected source text, `dashboard-connect`, `delegate`, `tmzm-fast-state` and `tmzm-review-branch`.

Start any cleanup with the 91 historical candidates. Check the 27 documented manual tools against team runbooks and automation before retiring them. If reducing the desktop package is the goal, test a package containing the 15 install scripts and the migration script alongside the required assets. Keep the five test dependencies in the source checkout. A future Python migration can focus on the 15 ordered transformations and compare generated agent files against the existing output.

This audit did not exercise a real pre-neutral hub migration, external scripts, alternate worker-fleet sources, desktop packaging, Windows or macOS. No repository search can establish whether a team still runs a patch manually.
