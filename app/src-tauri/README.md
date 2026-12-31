# Workov desktop preview

This Tauri 2 desktop app runs the Workov dashboard, setup, project onboarding,
chat, background process controls, notifications and desktop pet. It runs from
this checkout. The release installers still use Electron.

## Try it on Linux

Install Rust and the [Tauri system prerequisites](https://v2.tauri.app/start/prerequisites/).
The app also needs Git, Bash, Node.js on PATH, npm and Python 3. The disposable demo
uses X11 or XWayland and `dbus-run-session`. Run these commands from the repository root
with Cargo's default target directory.

```sh
npm ci --prefix app/src-tauri --ignore-scripts --no-audit --no-fund
cargo build --locked --manifest-path app/src-tauri/Cargo.toml
python3 tests/tauri_smoke.py app/src-tauri/target/debug/workov-preview --interactive
```

Select **Take the tour** on the board to try the six steps on a sample ticket.
Explore **Chat**, the chat pane in **Workspace** and the desktop actions under
**System**. The demo installs a temporary hub with its own home directory and no
configured agent CLI. Close the preview to stop this server and delete the temporary
data. Keep real credentials and repositories out of the demo.

## Use your own project

```sh
preview=app/src-tauri/target/debug/workov-preview
"$preview" --setup
```

1. Check the prerequisites and sign in to the providers you use. You can open the
   board before setting up an agent. Choose your worker runtime in dashboard Settings.
2. Select **Add project** to create a neutral hub and a managed clone of a local Git
   repository. Confirm the paths before installing. Use **Choose hub** for an
   existing installation.
3. Use **PIN required** or **System → Access** to unlock dashboard actions. The
   private dashboard WebView does not receive a login token from the launcher.
   Expect to unlock again after quitting. Tickets live in the hub.
4. Use the tray for **Pause all**, **Start fleet**, **Restart router**, **Background
   processes**, **Setup & checks**, **Pet settings** and startup at sign-in. Closing the
   dashboard hides it when a tray is available. Launching again shows the existing window.
5. **Quit preview** leaves an installed dashboard and its agents running.
   **Quit and stop this fleet** asks for confirmation before stopping the dashboard,
   terminals and work in registered projects. Shared OpenCode services stay running.
   If the fleet was running, the preview requests a restart on the next connection.

### Other launch options

```sh
"$preview"                         # Attach if running, otherwise open Setup
"$preview" --hub "$HOME/Workov/hub" # Allow startup from this trusted installation
"$preview" --chat                  # Open standalone chat
"$preview" --hidden                # Start in the tray with an available dashboard
"$preview" --selftest              # Check a running dashboard and print JSON
```

- Discovery checks `WV_HUB_DIR`, `WORKOV_HOME/hub`, the hub or root in
  `~/.workov/location.json`, the registered hub in `~/.workov/hub.json`, then
  `~/Workov/hub`. A registered port for the same hub takes precedence over its configured port.
- Only pass a trusted absolute path to `--hub`. This authorizes Workov to run
  `.claude/scripts/start-dashboard.sh --tunnel local --port PORT` and restart the
  dashboard if disconnected. This requests no public tunnel. The Python server
  can still listen on LAN interfaces. Opening the preview without `--hub` requires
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
Keep this checkout and `app/src-tauri/node_modules` available when running the binary.
The preview has its own `app.workov.preview` configuration directory and stores
preferences in `desktop.json`.

Desktop chat still uses the Claude Agent SDK independently of the worker runtime.
The Chat tab, Workspace pane and standalone window share the engine. Saving Claude
accounts needs an unlocked OS keyring. Electron's saved accounts are not imported.
**Chat from the phone link** is opt-in and requires a verified hub and full access.
The pet uses a transparent overlay on X11 and Windows and a smaller companion window
on Wayland and macOS. Speech needs the optional voice models.

## Verify the preview

After the build above, run these checks from the repository root. The automated
Linux smoke test also requires Xvfb and xauth.

```sh
cargo fmt --manifest-path app/src-tauri/Cargo.toml --all -- --check
cargo clippy --locked --manifest-path app/src-tauri/Cargo.toml --all-targets -- -D warnings
cargo test --locked --manifest-path app/src-tauri/Cargo.toml
NODE_PATH="$PWD/app/src-tauri/node_modules" node --test tests/tauri_*.cjs tests/test_*.cjs
xvfb-run -a python3 tests/tauri_smoke.py app/src-tauri/target/debug/workov-preview
```

The smoke test checks wrong-hub rejection, cold start, server survival, PID and
port reuse, all six practice steps, desktop command isolation, setup, all three chat
views, processes, About and pet windows in real WebKit. It stops its disposable
dashboard on exit. The tests use simulated provider responses. They do not verify
live sign-in, model calls, phone access, microphone input, platform installers or
Windows and macOS behavior.
