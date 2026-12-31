# Workov desktop controls

[Build, install or test the Tauri app](../README.md). The commands here use the
installed Linux executable. For development, run `npm start -- --setup` from `app/`
or replace `--setup` with another launch option.

## Use your own project

Open Workov from the applications menu or run `workov --setup`.

1. Check the prerequisites and sign in to the providers you use. You can open the
   board before setting up an agent. Choose your worker model in dashboard Settings.
2. Select **Add project** to create a neutral hub and a managed clone of a local Git
   repository. Confirm the paths before installing. Use **Choose hub** for an
   existing installation.
3. Use **PIN required** or **System → Access** to unlock dashboard actions. The
   private dashboard WebView does not receive a login token from the launcher.
   Expect to unlock again after quitting. Tickets live in the hub.
4. Use the tray for **Pause all**, **Start fleet**, **Restart router**, **Background
   processes**, **Setup & checks**, **Pet settings** and startup at sign-in. Closing the
   dashboard hides it when a tray is available. Launching again shows the existing window.
5. **Quit Workov** leaves an installed dashboard and its agents running.
   **Quit and stop this fleet** asks for confirmation before stopping the dashboard,
   terminals and work in registered projects. Shared OpenCode services stay running.
   If the fleet was running, Workov requests a restart on the next connection.

### Other launch options

```sh
workov                           # Attach if running, otherwise open Setup
workov --hub "$HOME/Workov/hub"  # Allow startup from this trusted installation
workov --chat                    # Open standalone chat
workov --hidden                  # Start in the tray with an available dashboard
workov --selftest                # Check a running dashboard and print JSON
```

- Discovery checks `WV_HUB_DIR`, `WORKOV_HOME/hub`, the hub or root in
  `~/.workov/location.json`, the registered hub in `~/.workov/hub.json`, then
  `~/Workov/hub`. A registered port for the same hub takes precedence over its configured port.
- Only pass a trusted absolute path to `--hub`. This authorizes Workov to run
  `.claude/scripts/start-dashboard.sh --tunnel local --port PORT` and restart the
  dashboard if disconnected. This requests no public tunnel. The Python server
  can still listen on LAN interfaces. Opening Workov without `--hub` requires
  confirmation in Setup before starting a stopped installation.
- Workov verifies the app, resolved root, port and PID from the local
  `/api/identity` response. This catches accidental mismatches and cannot
  authenticate a malicious local process. The active loopback dashboard can only
  call a limited set of shell actions. Account, chat, pet and process commands are
  restricted to the appropriate bundled WebViews.

## How it works

Rust owns the windows, tray, dialogs, notifications and a private Node.js helper
connected over standard input and output. The helper reuses the app's existing
services. `build.rs` assembles the shared renderers and Tauri adapters in the
ignored `ui/pages` directory. Edit the original pages in `app/` and rebuild.
During development the helper reads files from the checkout. Before bundling,
`app/build/stage-runtime.cjs` collects tracked installer files, the helper, shared
modules and installed production dependencies under `runtime/`. Release builds
resolve that directory from the application resources. The Debian package installs
the executable at `/usr/bin/workov` and resources under `/usr/lib/Workov/`.
The application stores its own preferences in `desktop.json` in the
`app.workov.desktop` configuration directory. The old preview and Electron profiles
stay separate. The hub and ticket data are shared.

Desktop chat still uses the Claude Agent SDK independently of the worker runtime.
The Chat tab, Workspace pane and standalone window share the engine. Saving Claude
accounts needs an unlocked OS keyring. Electron's saved accounts are not imported.
**Chat from the phone link** is opt-in and requires a verified hub and full access.
The pet uses a transparent overlay on X11 and Windows and a smaller companion window
on Wayland and macOS. Speech needs the optional voice models.

## Check the development build

After `npm ci` in `app/`, run these checks from the repository root. The automated
Linux smoke test also requires Xvfb and xauth.

```sh
cargo fmt --manifest-path app/src-tauri/Cargo.toml --all -- --check
cargo clippy --locked --manifest-path app/src-tauri/Cargo.toml --all-targets -- -D warnings
cargo test --locked --manifest-path app/src-tauri/Cargo.toml
cargo build --locked --manifest-path app/src-tauri/Cargo.toml
node --test tests/tauri_*.cjs tests/test_*.cjs
xvfb-run -a python3 tests/tauri_smoke.py app/src-tauri/target/debug/workov
```

The smoke test checks wrong-hub rejection, cold start, server survival, PID and
port reuse, all six practice steps, desktop command isolation, setup, all three chat
views, processes, About and pet windows in real WebKit. It stops its disposable
dashboard on exit. The tests use simulated provider responses. They do not verify
live sign-in, model calls, phone access, microphone input or Windows and macOS behavior.
Use the [Debian package test](../README.md#test-a-local-debian-build-without-installing)
to check the files in a release build.
