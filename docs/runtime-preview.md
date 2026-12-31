# Preview a runtime choice

The preview shows which runtime and model a role would use, where each choice came from and what would block it. It reads installed Workov settings without contacting a provider or launching a model. **A successful preview does not qualify a runtime for ticket execution.** The current launchers still use their existing role settings.

## Try it

With the shared tools from this branch installed, list the roles, runtime IDs, defaults and verified capabilities.

```sh
python3 -I "$HOME/.wv-bin/wv-runtime.py" describe
```

Preview a Codex worker on the registered hub without changing any saved settings.

```sh
WORKOV_RUNTIME_PREVIEW=1 python3 -I "$HOME/.wv-bin/wv-runtime.py" resolve <<'JSON'
{"role":"worker","profile":{"mode":"single","runtime":"codex"},"required":["preview"]}
JSON
```

Omit `profile` to test the saved choice. To include project and ticket overrides, supply a registered project name or absolute fleet folder and a numeric ticket ID of at least three digits.

```json
{"role":"worker","project":"Shop","ticket":"1000"}
```

The command reads one JSON object. Exit code 0 means the decision has no blockers. Exit code 1 includes a `blockers` list with a code and a repair message. Only `preview` is available. For example, requesting `"required":["unattended"]` blocks every runtime. Invalid JSON, an ambiguous project or an unknown selection also blocks the request.

The installed Node helper exposes `runtimeDecision("worker", { ticket: "1000" })` from the managed project directory. A dashboard started with the same flag accepts authenticated requests to `GET /api/wv/runtime?role=worker&project=Shop&ticket=1000&runtime=codex&required=preview`. Repeat `required` for more capabilities. The endpoint returns 404 when disabled.

## What the flag changes

- The canonical runtime IDs are `codex`, `claude`, `opencode`, `antigravity-cli` and `antigravity-app`. Legacy `gemini` selects the CLI. The App has a separate [offline feasibility probe](antigravity-app.md).
- The hub owns `runtimeProfile` in `specs/worker-fleet.config.json`. An existing hub without a profile keeps Custom behavior. A fresh hub installed with `WORKOV_RUNTIME_PREVIEW=1` starts with `{"mode":"unconfigured"}`. Reinstallation preserves existing settings.
- In `{"mode":"custom"}`, role choices come from the usual layers. In `{"mode":"single","runtime":"codex"}`, the preview uses only the chosen runtime's model. Conflicting stored role choices remain visible under `dormant`. The layered settings editor rejects conflicting new choices with the flag enabled.
- The saved profile limits automatic discovery in the dashboard's settings, providers, catalog and review options. Unconfigured and invalid profiles skip these probes. A hypothetical profile passed to `resolve` never changes dashboard polling.

Use the flag for development in an isolated hub. It does not isolate desktop startup, manual provider actions, background tasks or live ticket launches. An explicit unsupported planner selection now stops and records a waiting state before starting any model. Codex planning and design still need the shared runner.

## Verify offline

From the repository root, run the focused regression tests.

```sh
python3 -m unittest -v tests.test_runtime_policy tests.test_runtime_cli tests.test_runtime_http \
  tests.test_settings_layers tests.test_runtime_config tests.test_runtime_isolation tests.test_antigravity_app_probe
```

On POSIX, the separate command below installs a disposable hub and project with only a fake Codex executable, polls the dashboard, reaps sessions, dispatches a ticket and tries the installed planner. It deliberately exits nonzero while any required stage is missing. The current expected stop is `BLOCKED [codex/planner]` with no planner CLI launched.

```sh
python3 tests/e2e_runtime.py --profile codex --mode fake
```

See the [implementation plan](superpowers/plans/2026-12-31-runtime-independence.md) for the remaining launch, recovery and qualification work.
