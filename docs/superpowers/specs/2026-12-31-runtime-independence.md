# One runtime for a whole Workov ticket

**Product decision for review** · Based on [Workov PR #24](https://github.com/tawfekov/workov/pull/24) at `3195f01`. See the [implementation plan](../plans/2026-12-31-runtime-independence.md).

A user with one working AI runtime can go from a brief to a delivered change without installing, authenticating, configuring or paying for a second AI runtime. Workov owns ticket state, queueing, Git operations, evidence checks, permissions, approvals and publishing. The selected runtime supplies every agent turn.

## What the user sees

1. **Open the board first.** A clean installation allows browsing, adding a project and writing a draft before any AI sign-in. Only check local Workov prerequisites at startup. Headless users have equivalent commands.
2. **Choose one runtime.** Offer Codex, Claude Code, OpenCode, Antigravity CLI, Antigravity App and an advanced Custom option. Show the difference between installed, authenticated, usable for a role and tested end to end. For OpenCode, also choose a configured provider and model. Existing mixed installations keep their assignments.
3. **Preview an example ticket.** Show the runtime and model for planning, design, routing, building, review and any other agent work. Explain where each choice came from. Display Git hosting, browser/test tools and project secrets separately. A missing publishing credential blocks publishing, not drafting.
4. **Run with confidence.** The active card shows the role, selected runtime, model, attempt, last progress, action needed and recovery options. If the selected account is unavailable or over quota, preserve the work and offer retry, reconnect or an explicit profile change. An unselected runtime must never be invoked automatically.
5. **Keep the last word.** Answer questions, approve a mockup, request fixes, inspect evidence and approve the exact reviewed revision before delivery. The same owner controls apply to all profiles.

### Example preview before Dispatch

| Workov will use | Selection | Source |
| --- | --- | --- |
| AI runtime | Codex only | Hub profile |
| Plan, design, route, build and fix | Codex with the account default model | Hub |
| Review | Codex in a fresh read-only session | Hub |
| Existing OpenCode worker override | Inactive while Codex only is selected | Project |
| Checks and evidence | Project test commands and browser | Ticket |
| Publish | GitHub after owner approval | Project |

If the Codex account expires after planning, the user sees “Design paused. Reconnect Codex to continue. Your plan and answers are saved.” Reconnecting retries Design from the saved plan. The user can also return to the board without losing work.

## Five ways to run

| Profile | How work starts | Proof required before advertising full support |
| --- | --- | --- |
| Codex only | Workov launches Codex CLI | A full ticket, including a real planning question, design and independent review, with only Codex available. First pilot. |
| Claude only | Workov launches Claude Code | Complete the same ticket without OpenCode installed, its database or its plugins. No second Claude integration required for headless use. |
| OpenCode only | Workov launches OpenCode with the user’s selected provider/model | Prove planning, design and reviewer execution without Claude installed or logged in. Any external model provider is the user's explicit OpenCode choice. |
| Antigravity CLI only | Workov launches `agy` | Validate scoped permissions, noninteractive turns, output, interruption and recovery. No desktop app, other CLI or separate Gemini API key required by Workov. |
| Antigravity App only | An agent in the app claims a Workov assignment through a local MCP tool | Complete the whole ticket with `agy` absent. First verify user-initiated runs. Independently qualify app automation for unattended operation. |

The programmatic dependency for a local headless host is one selected CLI. The app-only profile requires the desktop app to run somewhere on the same machine as its local connector. A headless Workov server can wait for that agent. An app that is offline cannot execute a turn. Ordinary Git, Bash, Node, Python, the project's toolchain and the target host's publishing credentials still apply. The plan makes no promise that an arbitrary model can perform every tool operation.

## Lifecycle contract

Keep the eight stages in [wv-stage.py](../../../wv-bin/wv-stage.py). All ticket transitions continue to go through its existing owner actions and completion events. A model's answer alone cannot mark work done.

| Stage | Agent work | Workov’s responsibility |
| --- | --- | --- |
| Draft | Optional help turning a request into a brief | One intake operation reserves an ID, saves the brief, ticket stub and board row, and waits for Dispatch. A plain form and CLI always work. |
| Plan | Produce `rd.md` and `eval.md`. Ask for missing information. | Validate the actual files. Persist owner answers. Resume the assigned planner or start a fresh turn with an explicit handoff. |
| Design | Produce or revise a mockup when required | Enforce the ticket's design policy and owner decision. No automatic skip because a runtime lacks a native image tool. Allow a reviewable HTML mockup where the ticket permits it. |
| Todo | A router may reason about the next eligible action | Check dependencies, pause, quota, available slots, fairness and required tools deterministically. Reserve once. |
| Building | The worker implements, tests, collects evidence and fixes findings | Prepare a verified ticket worktree. Check actual results and evidence. Keep tests inside Building. Collect any helper roles under the same runtime policy. |
| Review | A fresh reviewer inspects the exact diff, requirements and evidence | Use a separate context with no builder session or write access to the code. Bind the report to the revision. Findings return through the existing owner decision and fix loop. |
| Deliver | Optional drafting of the change summary | Revalidate branch, commit, stored review and report against owner approval. Validate checks and attachments again. Use deterministic delivery code and retry without duplicate publication. |
| Done | None | Record the actual delivery result, release capacity and retain private audit history. Preserve the existing definition of delivery for each target. |

A deterministic router tick, verifier or Git command needs no model. Any AI-assisted router, planner, designer, teammate, worker, tester, reproducer, reviewer, checker, merger, watchdog, fix, background helper or delegate is subject to the same selection. Independent review means a new isolated session, even on the same model. Keep existing explicit skip and exception policies. The qualification ticket must exercise design, checks, review and delivery without skips.

## Selection and recovery

- **One runtime** is a hub-wide constraint in the first release. A new hub stays unconfigured until the owner chooses. In a strict profile only models within the selected runtime can vary by allowed role and layer. Keep the existing kit → hub → project → ticket precedence and global-only roles. A stored per-role choice from another runtime stays dormant with its source visible. Reject new conflicting overrides with a clear message.
- **Custom** preserves current mixed settings and explicit fallbacks. Read legacy `gemini` as Antigravity CLI. Keep the old value readable on rollback. Distinguish the app and CLI even if both share a login. Preserve existing settings, sessions and approvals during upgrades. Never rewrite a provider's credential store on a status read.
- **A change is explicit.** Preview the roles affected, drain or cancel active runs before switching strict profiles, then recheck queued work. Old sessions are private to their original runtime, project, ticket and role. Continue from approved artifacts and outstanding questions when a session cannot resume. A pending owner answer, a receipt and a delivery attempt must each be applied once.
- **Optional features** such as chat, slash commands, the pet and voice cannot block the board. Ticket creation, owner messaging and replies work independently of embedded Claude chat. For unsupported chat or pet modes, offer the ticket form or show the feature as unavailable. No hidden warm-up. Full feature parity for every vendor-specific UI is a separate decision.
- **Enforcement** applies to startup, installer hooks, settings, discovery, model refresh, polling, rate limits, retries, tools, background processes and cleanup. The unselected executables, SDKs, accounts, databases and authorization files stay untouched. Run a selected runtime with only its authorized integrations. If a necessary restriction cannot be enforced, stop at the current stage with a reason.

## Antigravity App feasibility

The proposed direction of control matters. Google documents the [Antigravity App as an MCP client](https://antigravity.google/docs/mcp/). Workov would provide a local, opt-in tool server for a user-started app conversation. A short-lived assignment would authorize one role in one project. The tool can return an approved brief, accept progress, relay a question or receive proposed artifacts. Workov validates the submission. A new app conversation performs review.

An optional [local automation](https://antigravity.google/docs/commands/automation/) could periodically request an eligible assignment. It needs a running app, an awake host and permission to use the tools. Confirm that the automation actually reaches the connector and uses the expected worktree and a fresh review context. Show “Waiting for Antigravity App” between runs. Measure idle model use and ask before enabling a schedule.

The [documented CLI](https://antigravity.google/docs/cli/reference/) provides a separate launch path. Neither shared sign-in nor MCP proves that Workov can launch an arbitrary desktop conversation. Do not silently use `agy`, a separate SDK key, private app protocols or simulated clicks. Withhold an unattended support claim until demonstrated. If a fresh app context cannot be enforced or reviewed output cannot be isolated, keep that mode experimental and surface the exact missing capability.
