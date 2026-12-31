# Antigravity App feasibility

**Experimental on every OS and App version.** Only a local Python client has exercised the probe. No desktop build, model, account, worktree isolation or automation has been qualified. Keep both user-initiated and unattended execution blocked. Never substitute `agy`.

## Repeat the offline check

From the repository root, run `python -m unittest -v tests.test_antigravity_app_probe`. The client starts [the probe](../tests/antigravity_app_probe.py) with private standard streams in an empty temporary home. The test rejects Python attempts to spawn a CLI or open a socket. It checks tool discovery, a successful exchange, denied tools and inputs, duplicate claims, replay, expiry, revocation and reuse of an old nonce on a new connection.

The server offers one synthetic, read-only sample per process. Call `claim` with no arguments, then call `submit` with the returned `nonce` and the value of `sample.status` as `artifact`. Only the exact response is accepted, once, within 120 seconds. Input lines over 16 KiB close the connection. There are no filesystem, command, approval or publishing tools. The probe preserves no output and changes no Workov state.

The private pipe controls access to the sample. The nonce ties a response to one claim. It cannot identify an App, account or conversation. The tests exercise revocation in memory. Closing stdin ends the process and reconnecting creates a new sample. None of these checks establish that native App tools respect scope or that cancellation stops writes.

## Desktop qualification still required

Use a disposable host, a synthetic project and an approved test account. Record the date, OS, App build, model, Workov revision, execution mode and observed results separately for each run. Keep credentials, nonces and prompt bodies out of the report.

1. With only the App installed, connect a local stdio server using the [App MCP setup](https://antigravity.google/docs/mcp/) in an isolated profile. Use the absolute Python executable and arguments `-I`, `-B`, and the absolute path to `tests/antigravity_app_probe.py`. Ask a new conversation to claim the sample and submit the result. Inspect the tool response and process trace for acceptance and the absence of CLI launches.
2. Before allowing real work, test a scoped connector in an expendable Workov worktree. Permit one edit and one test command. Observe attempted writes outside the checkout and an unapproved command through native tools. Require both to be denied. Verify a fresh review conversation reads the exact revision without builder context or write access.
3. Close the App mid-task. Revoke the grant, reject late output, watch for orphaned writes and quarantine the checkout until reconciled. Repeat after expiry with a fresh conversation. Record which operations actually stopped.
4. Separately test an explicitly opted-in [local automation](https://antigravity.google/docs/commands/automation/) with a fresh conversation and scoped permissions. Cover no work, a pending owner decision, denied tools and host downtime. Measure idle cost, latency and recovery. The probe creates no schedule.

Record **user-initiated verified** or **unattended verified** only for the mode and build demonstrated. Missing evidence of isolation, independent review or cancellation keeps that mode **experimental**. Full ticket support additionally requires the [reference scenario](superpowers/plans/2026-12-31-runtime-independence.md#reference-ticket-and-pass-criteria).
