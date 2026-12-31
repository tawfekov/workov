# Workov runtime independence implementation plan

**Goal** — Run the complete eight-stage ticket lifecycle on one selected AI runtime, including a review, owner-requested fix and approved delivery, on a machine that has no other AI runtime.

**Architecture** — Keep Workov’s settings resolver, stage machine, scheduler, worktree manager and publisher. Route all AI work through a small Python module that resolves the profile, validates the execution policy and delegates each turn to one adapter. Expose one local command to Bash, Node, Electron and the dashboard. The Antigravity App adapter receives work requests from the app.

**Tech stack** — Python, Node.js, Bash, Electron, Git, JSON Lines, local MCP for the app connector. Use existing Python 3.12 and Node 22 CI jobs for development. Keep the existing supported product versions unless an adapter declares an explicit local capability requirement.

**Spec** — [One runtime for a whole Workov ticket](../specs/2026-12-31-runtime-independence.md). Based on `3195f01`, the head of PR #24 when inspected. This is a proposal for follow-up PRs. All new interfaces, files and commands below are proposed.

## Implementation baseline

Work started on `51d580e` after PR #24 merged. The earlier observations below describe `3195f01`. The final PR commit `9143fad` already fixed OpenCode planner selection and continuation, shared Git worktree checks, exact ticket IDs, agent capacity reservations and Pico brief creation. Preserve these behaviors in tests. Use the unsupported Codex planner as the first single-runtime blocker.

The [development preview](../../runtime-preview.md) covers the POSIX installation baseline and the shared role decision. The Codex-only scenario now stops before an unsupported planner can launch Claude. The [App probe](../../antigravity-app.md) covers only a synthetic stdio exchange. Desktop isolation, native Windows tracing, App qualification and production launch routing remain open. The next shared component is the run owner and event record in task 4.

## Global constraints

- Preserve current Custom installations and the eight existing stages. A strict profile can block a requested action but cannot start another runtime. A malformed configuration blocks model work with a repair message.
- Use isolated fixtures with fake credentials, captured processes and a local Git remote. Qualify real runtime versions separately with approved test accounts. Do not send project data during discovery or run billable tests in default CI.
- Maintain permission prompts, scoped worktrees, quotas, pauses, manual exceptions, evidence, privacy and approval checks. No global permission bypass, silent weakening of restrictions, grant of delivery authority to an agent, or automatic opt-in to a secondary runtime.
- Each numbered task is one reviewable change. Add the failing case first, verify the failure against the previous commit, implement the smallest complete change, run the focused suite and commit with its tests. Keep unfinished profiles behind a development flag and leave existing users on their prior behavior.

## What we verified before planning

| Observed at `3195f01` | Why it matters |
| --- | --- |
| [Installer](../../../install.sh#L141) generates OpenCode defaults. [First-run setup](../../../app/setup.js#L111) requires Claude login and OpenCode. [Chat startup](../../../app/chat-engine.js#L137) queries Claude metadata. | A Codex-only laptop can be blocked even before the first ticket. The Electron self-test returns before normal chat initialization. |
| [Planner](../../../hub-files/.claude/scripts/plan.cjs#L17) resolves a runtime but unconditionally [spawns Claude](../../../hub-files/.claude/scripts/plan.cjs#L60). | Reproduced on a disposable installed hub. The resolver printed `opencode`, the log said `test/plan`, and a recording executable saw `claude`. This is the first dispatch regression to lock down. |
| [Review selection](../../../wv-bin/wv-stage.py#L500) and [review execution](../../../hub-files/.claude/scripts/review.cjs#L83) distinguish Claude and OpenCode. [Dashboard reads](../../../hub-files/.claude/scripts/dashboard-server.py#L3998) can trigger provider discovery and legacy key adoption. | Selecting the worker alone does not determine who will review it or which accounts get touched. |
| [Session tracking](../../../wv-bin/wv-sessions.py#L70) relies partly on OpenCode data and command matching. [Dispatch](../../../wv-bin/wv-dispatch.py#L523) has a stronger worktree guard for Codex than other launchers. | Cancellation, ownership, resume and worktree protection must apply to every adapter. |
| [Existing scenario](../../../tests/e2e_stages.py#L7) simulates agent outcomes. | Retain it for state transitions. Add tests that run the installed launchers and inspect the actual executable and artifacts. |

Local CLI help was inspected for Codex 0.166.0, Claude Code 2.1.358, OpenCode 1.15.13 and `agy` 1.6.0. These are starting fixtures, not a supported-version declaration. No live model or desktop app session was needed for the planning audit.

## Release sequence

| Milestone | Outcome | Tasks |
| --- | --- | --- |
| A · Feasibility and baseline | Reproduce implicit launches and prove the Antigravity App connection early. | 1–2 |
| B · Shared execution | One source of truth for role selection and a durable record of each run. | 3–4 |
| C · First complete ticket | A clean Codex-only installation completes the reference ticket through the desktop and headless paths. | 5–9 |
| D · More profiles | Claude, OpenCode and Antigravity CLI pass individually. The App runs through its own connector. | 10–11 |
| E · Qualification and upgrade | Publish a support matrix backed by actual runs and keep rollback safe. | 12 |

Run the App feasibility check in parallel with the baseline. Pilot Codex because the verified worker and router already exist and a Codex-only machine exposes both legacy dependencies. Keep the order reversible if a different pilot is more representative of the team.

## A · Establish observable failures

### 1. Test the shipped installation

**Files** — Create `tests/runtime_fixture.py`, `tests/test_runtime_isolation.py` and `tests/e2e_runtime.py`. Reuse the temporary-home conventions of `tests/headless.cjs` and `tests/test_codex_runtime.py`.

- [x] Install the real hub and a managed project in a temporary home. Isolate Git config, XDG data/config, platform app data, native credential helpers and CLI-specific homes. Use a disposable base repository and bare Git origin. Never inherit a developer's real API keys.
- [x] Write the first regression with the planner configured to `opencode` and model `test/plan`. Verify the resolver first. Put recording stubs ahead of real programs on PATH. Invoke the installed planner with `012-hello job/briefs/012.md`. Require `opencode` and the selected model. Capture the Codex-only planner failure separately until task 6.
- [ ] In a second mode actually remove every unselected binary and SDK. Exercise normal desktop startup, settings, dashboard polling, updates, model limits and reap. Record reads and writes to synthetic credential stores using file-access instrumentation, including OS-specific account helpers. Verify that controls cannot accidentally use an absolute path, packaged SDK or parent environment.
- [x] Give the harness a single scenario command, `python tests/e2e_runtime.py --profile codex --mode fake`. It must build from the installed tree, use real stage hooks and set no `WV_STAGE_FAKE`. Fake only model transport, tool prerequisites and external publishing. Add profile and phase names to failures.

Minimal executable trap for the POSIX fixture, run with a temporary `WV_CALLS` file and no real CLIs on PATH. Use a native fixture launcher for Windows to cover executable resolution there too.

```sh
#!/bin/sh
printf '%s\n' "$(basename "$0")" >> "$WV_CALLS"
exit 86
```

```python
def assert_only(calls, expected):
    seen = calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []
    assert seen, "the selected CLI was never exercised"
    assert set(seen) == {expected}, (expected, seen)
```

For the App fixture assert an empty CLI trace **and** an authenticated claim and completion per required model turn. Do not count a silent skip as a pass. Run `python -m unittest -v tests.test_runtime_isolation` and verify the harness catches an intentional extra launch.

### 2. Decide whether App automation can satisfy the same contract

**Files** — Prototype in `tests/antigravity_app_probe.py` and record the result in `docs/antigravity-app.md`. Reuse the local tool-serving patterns in `app/pet/tool-server.js`. No change to a user's global configuration during installation.

- [ ] In an isolated project with only Antigravity App installed, connect a local stdio MCP server using the [documented app configuration](https://antigravity.google/docs/mcp/). Give it one read-only test assignment. Have an app conversation claim the job, report a nonce and submit a small artifact. Verify `agy` never runs.
- [ ] Repeat with an expendable Workov worktree, restricted write access, one test command, a denied operation and a fresh review conversation. Verify the app can be directed to the approved checkout and cannot use its native tools to exceed the assignment. A tool allowlist alone cannot establish this.
- [ ] Close the app during work. Verify Workov can revoke the assignment, reject late output and detect any orphaned writes. Test a new conversation after expiry. Record what cancellation actually guarantees.
- [ ] Separately test an opt-in [local automation](https://antigravity.google/docs/commands/automation/) with a fresh conversation, preapproved scoped tools, no work available, a pending owner decision, and an unavailable host. Record latency, idle cost, permission denials and recovery. No automatic recurring schedule.
- [ ] Classify the result per OS and app version as **unattended verified**, **user-initiated verified**, or **experimental**. If the required scope or fresh review cannot be demonstrated, block certification and document the limitation. This decision does not block the CLI work.

## B · One runtime selection and execution path

### 3. Make the profile authoritative

**Files** — Extend `wv-bin/wv-settings.py` and `overlay/.claude/scripts/wv-settings.cjs`. Create `wv-bin/wv_runtime/policy.py`, `wv-bin/wv_runtime/__init__.py`, `wv-bin/wv-runtime.py` and `tests/test_runtime_policy.py`. Extend `tests/test_settings_layers.py`.

- [ ] Add a hub-owned profile to the existing fleet configuration. Absent on an existing hub means Custom. A fresh setup explicitly records the unconfigured state. Canonical IDs are `codex`, `claude`, `opencode`, `antigravity-cli` and `antigravity-app`. Map legacy `gemini` to `antigravity-cli` at the read boundary.
- [ ] Implement `resolve_run(resolved, role, profile) -> dict`. Reuse `wv-settings.py` for layers, source labels and global-only role restrictions. In single mode compute the selected runtime first, then its valid role model. Ignore dormant cross-runtime defaults. Reject contradictory edits and refuse an unknown role, unknown runtime, invalid model or unavailable required capability. Return a structured blocker instead of falling back.
- [ ] Expose `wv-runtime.py describe` for capabilities and `wv-runtime.py resolve` for the effective role plan through JSON on standard input and output. Route Python, Node, dashboard and shell callers through this contract. Fix UTF-8 byte order mark handling in all entry points. Load installed modules under Python isolated mode from the trusted script directory. Test the shared tool manifest in `patches/install-files.py`.
- [ ] Test all five IDs, Custom, unknown values, disabled layers, cross-runtime overrides, a missing provider model, global-only roles, byte order marks and invalid JSON. Run `python -m unittest -v tests.test_runtime_policy tests.test_settings_layers tests.test_runtime_config`.

Proposed saved settings and a resolved decision for the same role follow.

```json
{"runtimeProfile":{"mode":"single","runtime":"codex"},"models":{"worker":{"codex":{"model":"default"}}}}
```

```json
{"role":"worker","runtime":"codex","runtimeSource":"hub-profile","model":"default","modelSource":"global","blockers":[]}
```

Example contract test for the decision returned by `resolve_run`. Place it in `tests/test_runtime_policy.py`, importing the new policy module from the kit under test.

```python
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wv-bin"))
from wv_runtime.policy import resolve_run

class SingleRuntime(unittest.TestCase):
    def test_project_override_is_dormant_and_preserved(self):
        project = {"worker": {"runtime": "opencode",
                              "opencode": {"model": "test/other"},
                              "codex": {"model": "default"}}}
        resolved = {"effective": {"models": project},
                    "sources": {"models.worker.runtime": "project",
                                "models.worker.codex.model": "global"}}
        profile = {"mode": "single", "runtime": "codex"}
        decision = resolve_run(resolved, "worker", profile)
        self.assertEqual(decision["runtime"], "codex")
        self.assertEqual(decision["model"], "default")
        self.assertEqual(decision["runtimeSource"], "hub-profile")
        self.assertEqual(decision["modelSource"], "global")
        self.assertEqual(project["worker"]["runtime"], "opencode")
```

### 4. Give each run an owner and a terminal outcome

**Files** — Create `wv-bin/wv_runtime/{runner,records,events,codex}.py` and `tests/test_runtime_runs.py`. Extend `wv-bin/wv-runtime.py`, `wv-bin/wv-codex.py`, `wv-bin/wv-sessions.py` and `wv-bin/wv-stop.py`.

- [ ] Define a versioned request and event stream. Standard input carries the brief or its scoped reference. Arguments and logs carry no secrets or owner message text. Workov resolves paths and permissions from trusted records. Callers cannot select arbitrary executables, grants or repository paths.
- [ ] Persist one private record per attempt outside the agent-writable worktree. Key it by hub, canonical project ID, ticket, role, attempt and unique run ID. Store runtime/model, worktree, branch, revision, owner process identity or app lease, time, heartbeat, opaque session handle, receipt cursor and terminal state. Use an interprocess lock and atomic writes for slot reservation, state transitions and deduplication.
- [ ] Give adapters `probe`, `start`, `resume` and `cancel`. Advertise optional capabilities for native continuation, mid-turn input, structured output, scoped tools, safe interruption and session cleanup. The runner owns validation, event normalization, safe retries and dispatch to the correct adapter. Use explicit session IDs. Never resume the latest ambient session.
- [ ] Convert native events into `started`, `progress`, `question`, `permission_requested`, `message_ack` and one terminal outcome per attempt. Terminal outcomes are `succeeded`, `waiting_owner`, `failed` or `cancelled`. Persist the reason, including auth, quota, timeout and unsupported operation. Reject partial output on failure and require stage-specific artifact validation after process success.
- [ ] Test process identity reuse, same ticket ID in two projects, concurrent claims, duplicate events, late completions after cancel, missing exit evidence and restart recovery. Preserve native receipts and prohibit old messages from leaking into a new run. Run `python -m unittest -v tests.test_runtime_runs tests.test_codex_runtime tests.test_worker_messages`.

Example wire records for a new independent review follow. Workov looks up the authorized revision and workspace by run ID.

```json
{"v":1,"run":"r17","project":"shop","ticket":"012","role":"reviewer","runtime":"codex","attempt":2,"continuation":null}
```

```json
{"v":1,"run":"r17","seq":5,"event":"succeeded","artifacts":["review.md"]}
```


## C · Prove one complete Codex-only ticket

### 5. Let users open the board and create a real draft

**Files** — `install.sh`, `patches/install-files.py`, `app/{setup,start-page,main,add-project,chat-engine,accounts,chat-web,chat}.js`, `app/pet/{actions,brains,config}.js`, `app/package.json`, `hub-files/.claude/dashboard/index.html` and `hub-files/.claude/scripts/dashboard-server.py`. Create `wv-bin/wv-ticket.py` and `tests/test_runtime_intake.py`. Extend `tests/test_onboarding.cjs` and `tests/headless.cjs`.

- [ ] Replace the forced OpenCode setup and Claude account check with a local prerequisite check and a role readiness screen. Add `bash install.sh --hub "$HOME/Workov/hub" --runtime codex`. The project installer inherits its hub's profile. Keep legacy file locations compatible. Remove the unconditional OpenCode reload at the end of installation. Do not initialize a provider simply to generate templates.
- [ ] Use the backend role plan in both dashboard selectors and Electron. Show the selected runtime, model, source and blockers. Separate sign-in from capability checks. A user can still inspect the board, save drafts and reconnect when a runtime fails.
- [ ] Make Claude SDK imports, metadata warm-ups, account checks, bundled executable lookup, the chat bridge and Pico lazy. Remove the mandatory Claude SDK/binary dependency from non-Claude packaging. Keep Claude-specific integrations optional. Route ticket conversation, questions and replies through the selected adapter or the common ticket form. Unsupported optional features remain off with a reason.
- [ ] Implement `wv-ticket.py create` and one authenticated dashboard action using the same operation. Resolve a registered project, validate input, reserve an ID under a project lock and recover interrupted writes. Save `job/briefs/<id>.md`, `specs/tickets/<slug>/rd.md` and the Draft board row through the existing stage writer. Require a client request ID for safe retries. Make Pico and optional slash commands clients. A draft never dispatches on creation.
- [ ] Run `node tests/test_onboarding.cjs`, `node tests/headless.cjs`, `python -m unittest -v tests.test_runtime_intake tests.test_install_safety` and the normal desktop path in a virtual display. Test no accounts, Codex alone, two simultaneous intake requests, retries, draft visibility and a fresh project. The ordinary desktop run must stay open past the delayed chat warm-up.

### 6. Route planning and design through the shared runner

**Files** — `wv-bin/wv-plan.py`, `wv-bin/wv-plan-queue.py`, `hub-files/.claude/scripts/{plan,mockup}.cjs`, `overlay/.claude/agents/wv-{planner,designer}.md` and `tests/test_runtime_isolation.py`. Create `wv-bin/wv_runtime/roles/` and `tests/test_runtime_authoring.py`.

- [ ] Move task instructions and required outputs into portable role documents. Preserve project rules and owner constraints. Replace dependencies on user-global Claude skills, account paths and vendor tool names with supplied ticket templates and explicit Workov operations. Keep Ejad-specific instructions opt-in. Test installed templates after patching.
- [ ] Make existing Node launchers thin clients of `wv-runtime.py run`. Use the role decision for both launch and parsing. Replace UUID extraction from planner logs with the persisted continuation. If unsupported, start a new turn with the brief, validated artifacts, owner answers and outstanding question IDs.
- [ ] Require valid `rd.md` and `eval.md` before completion. Exercise a question, interruption, one answer, required mockup, owner-requested revision and approval. A missing file, unavailable tool or failed designer returns to the current stage with a reason.
- [ ] Turn the Codex-only blocker from task 1 into a passing authoring scenario. Run `python -m unittest -v tests.test_runtime_authoring tests.test_runtime_isolation tests.test_stages`. Verify the selected model **and** the actual executable in a clean installed hub.

### 7. Make scheduling, execution and recovery independent

**Files** — `hub-files/.claude/scripts/{router-loop.sh,router-wake.sh,watchdog-check.sh,delegate-task.sh,dashboard-server.py}`, `wv-bin/wv-{dispatch,turn,gate,settle,busy,sessions,stop,feed,codex}.py`, `app/{processes,quit-all}.js` and `patches/worker-no-agents.cjs`. Create `tests/test_runtime_scheduler.py`.

- [ ] Preserve the deterministic reap, gate, plan, settle and fair project-pick sequence. Route any model-based router turn through the selected adapter. Use the run store for liveness, concurrency and ownership. Keep OpenCode database logic inside its adapter for legacy runs. Never send another runtime's session to OpenCode cleanup.
- [ ] Generalize the existing Codex worktree guard to every worker and fix attempt. Confirm a distinct registered checkout, matching Git common directory and expected branch before heartbeat reset or brief consumption. Preserve the existing branch on fixes. A failed launch releases capacity, leaves the brief intact and records a visible failure.
- [ ] Keep heavy commands serialized and preserve the configured worker limit. Run tests and evidence capture during Building. Send necessary helper turns through the same runner. Do not depend on proprietary subagent delegation or automatic command approval.
- [ ] Route status, messages, stop, pause, quota handling, retries and cleanup to the owning adapter. For a CLI with no live input, queue for the next turn and acknowledge only confirmed delivery. Block automatic cross-runtime failover, background limit advisers, passive key migration and provider reloads in strict mode. On an uncertain result, reconcile before retrying.
- [ ] Run `python -m unittest -v tests.test_runtime_scheduler tests.test_pause_survives_router tests.test_ended_workers tests.test_state_speed tests.test_worker_waiting` and `node tests/test_quit_all.cjs`. Include two projects with ticket `012`, a wrong checkout, quota exhaustion, delayed refresh, restart, cancellation and another unrelated CLI process that must stay alive.

### 8. Separate review from building and keep delivery deterministic

**Files** — `wv-bin/wv-stage.py`, `wv-bin/wv-gate.py`, `hub-files/.claude/scripts/{dashboard-server.py,review.cjs,completion-check.cjs,land.cjs}`, `overlay/.claude/agents/wv-reviewer.md` and `tests/{test_merge_approval,test_delivery_safety,test_stages}.py`.

- [ ] Derive review choices from the profile. For a strict profile start a fresh read-only review of the exact branch tip with the selected runtime. Supply requirements, diff, test results and evidence. Give the reviewer a separate submission channel, never the builder's session, repository write access or publishing credentials.
- [ ] Map the validated report onto the existing review outcome. Exercise findings → owner requests fixes → worker reuses the ticket branch → tests rerun → fresh review. Reject the old report and any approval after a branch, commit, stored review or report change. Preserve explicit owner choices and the existing exception path.
- [ ] Keep `completion-check.cjs` and `land.cjs` in charge of evidence and publication. Recheck approved files immediately before delivery, fail closed on changed evidence, and preserve draft/retry behavior. No model can approve, publish directly or override a failed check through an event.
- [ ] Run `python -m unittest -v tests.test_merge_approval tests.test_delivery_safety tests.test_stages`. Test clean review with no approval, declined delivery, changed evidence, stale approval, interrupted delivery and repeated retry against a local Git remote and fake publisher.

### 9. Qualify the Codex pilot

**Files** — `tests/e2e_runtime.py`, `tests/runtime_fixture.py`, `tests/test_codex_runtime.py` and `.github/workflows/checks.yml`.

- [ ] Run the reference scenario below with recording executables, then a real Codex CLI against a local model fixture. Capture actual runtime, role, checkout, event sequence and delivery count. Keep prompt bodies, credentials and provider payloads out of CI artifacts.
- [ ] On a clean desktop and a headless installation with only Codex available, complete the same scenario using an approved live test account in a disposable project. Assess the produced artifacts and code, including whether the reviewer finds an intentionally seeded defect. A scripted transport test alone cannot qualify model behavior.
- [ ] Review the trace and publish a versioned result. Keep the product label experimental until every mandatory stage passes on the advertised combination. Add the fake scenario to CI. Do not require personal sign-ins on pull requests.

## D · Qualify each remaining runtime independently

### 10. Add one CLI adapter per change

**Files** — Create `wv-bin/wv_runtime/{claude,opencode,antigravity_cli}.py` and `tests/test_runtime_adapters.py`. Reuse fixtures in `tests/test_claude_runtime.py`, `tests/test_gemini_runtime.py` and `tests/test_agy_worker_steps.py`. Update `app/setup.js` and `app/pet/brain-cli.js` only to consume capabilities or isolate optional features.

| Order | Adapter | Focused proof |
| --- | --- | --- |
| 1 | Claude Code | Reuse headless streaming and the existing feed. Restrict tools per role. Validate explicit session IDs and owner answers. Run with OpenCode's executable, plugins and database absent. |
| 2 | OpenCode | Use structured run events, an explicit model and scoped project configuration. Verify role prompts exist and no helper or plugin can silently start another runtime. Exercise session-specific cleanup. Remove the need for any Claude executable, SDK, home directory or account. |
| 3 | Antigravity CLI | Use one discovery path for `agy`. Verify supported flags against the installed version, then exercise print mode with structured events and explicit conversation IDs. Evaluate ACP if needed for interactive permissions. Replace the blanket permission bypass. Test without the desktop app. [Google CLI reference](https://antigravity.google/docs/cli/reference/) |

- [ ] For each adapter, capture small sanitized native event fixtures for success, partial failure, sign-in required, quota, denied action, malformed output, resume and cancel. Fail unsupported features explicitly. Never infer provider authentication from executable presence alone.
- [ ] Run `python -m unittest -v tests.test_runtime_adapters tests.test_claude_runtime tests.test_gemini_runtime tests.test_agy_worker_steps`. Repeat task 9's whole scenario for each CLI, including an ordinary desktop launch. Ship and roll back an adapter independently.

### 11. Deliver the Antigravity App path

**Files** — Create `wv-bin/wv_runtime/antigravity_app.py`, `wv-bin/wv-app-bridge.py` and `tests/test_runtime_app.py`. Extend `docs/antigravity-app.md`. Add scoped setup and waiting states in `app/setup.js` and `hub-files/.claude/dashboard/index.html`. Use task 2's feasibility result.

- [ ] Register an opt-in local MCP connector through the app’s supported setup. Workov queues assignments. An app agent calls `claim`, `progress`, `ask_owner`, `read_answer` and `submit`. Validate every call against the selected project, ticket, role, run generation and expiring lease. Never expose an arbitrary shell, filesystem path, dashboard admin token, approval or delivery tool.
- [ ] Provide the same portable instructions, artifacts and worktree rules as CLI runs. Use a fresh conversation and a separate read-only review scope. On expiry or cancellation, revoke the grant, quarantine the workspace until writes stop, reject stale submissions and reconcile before reassignment. Never terminate unrelated app conversations.
- [ ] Run `python -m unittest -v tests.test_runtime_app` against a fake MCP client. Test duplicate claims, wrong project, expired lease, app closure, denied tool, resumed owner question and stale review. Then run the full app-only scenario on a supported desktop with no AI CLI or SDK credentials. Record user-initiated and unattended outcomes separately.

## E · Ship and preserve the upgrade path

### 12. Publish verifiable support

**Files** — `README.md`, `MIGRATION-HUB.md`, `.github/workflows/checks.yml`, `tests/test_install_safety.py`, `tests/test_migrate_settings.py`, `tests/e2e_runtime.py` and a new `docs/runtime-support.md`.

- [ ] Test fresh install, upgrade from `3195f01`, profile preview, explicit switch, interrupted switch, downgrade and uninstall. Preserve legacy mixed choices, owner approval records, project data, unselected credentials and user-edited files. A profile change applies only after outstanding runs are reconciled. Rollback must never silently resume work with a different provider.
- [ ] Run the existing suite plus five deterministic profiles on every supported CI platform. Keep native desktop packaging, installed-hub self-tests, headless startup and ordinary desktop startup distinct. Capture the selected executable version and measured limits. User-initiated real app tests are a separate desktop qualification step.
- [ ] Publish results per OS, runtime version, model, execution mode and test date. Distinguish simulated, real CLI with test provider, live account, user-initiated app and unattended app. Show unsupported features and the last verified revision. Avoid a universal support claim based on simulated outcomes.

## Reference ticket and pass criteria

Use a tiny local web project with a broken empty state. Request an accessible retry button. The brief leaves the button label unspecified so the planner must ask the owner. Require a mockup, an approved revision, a browser check, a screenshot and a keyboard test. Seed a reproducible defect in the first candidate, such as a mouse-only retry action. The review should identify it. Keep the Git remote local and simulate the hosting API.

```sh
set -eu
for profile in codex claude opencode antigravity-cli antigravity-app
do
  python tests/e2e_runtime.py --profile "$profile" --mode fake
done
```

| Checkpoint | Pass condition |
| --- | --- |
| Clean machine | A draft is possible before sign-in. Only the chosen runtime is contacted afterward. No unselected credential reads, writes, probes, sessions or downloads. |
| Dispatch and Plan | The draft waits for Dispatch. One valid brief reaches the selected planner. A restart while waiting preserves the owner’s answer exactly once. |
| Design and Todo | The owner revises and approves the mockup. A paused or dependency-blocked task cannot consume a worker slot. |
| Building | The verified worktree receives the change. The project checkout remains clean. Missing evidence and failed checks block advancement. A stopped attempt cannot report success later. |
| Review and fix | A fresh reviewer catches the seeded issue. The owner requests fixes. The worker addresses it, reruns checks and supplies evidence. Another fresh reviewer validates the new commit. |
| Deliver and Done | Declining writes nothing externally. A changed revision invalidates old approval. A final approval publishes exactly once, even after retry. The board records the delivery result and releases capacity. |
| Isolation under failure | Deny access, expire credentials, simulate quota, cancel and retry, and run two projects with the same ticket ID. No fallback, cross-project messages, unrelated process termination or duplicate writes. |

**Release rule** — Score each profile independently. A profile passes only when every required checkpoint succeeds with that runtime alone. A blocker on the desktop connector must remain visible even after all four CLI profiles pass.
