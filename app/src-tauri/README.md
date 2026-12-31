# Workov desktop preview

This Tauri 2 prototype displays the existing Workov dashboard in a native window.
It reuses the installed Python server and its dashboard assets, including the quick tour.
Electron still handles the production app, installers, first-run setup, project creation,
native chat, notifications, background process management and the desktop pet.

## Try it on Linux

Install Rust and the [Tauri system prerequisites](https://v2.tauri.app/start/prerequisites/).
The disposable demo uses Git, Bash, Node.js, Python 3, X11 or XWayland and
`dbus-run-session`. Run these commands from the repository root with Cargo's default target directory.

```sh
cargo build --locked --manifest-path app/src-tauri/Cargo.toml
python3 tests/tauri_smoke.py app/src-tauri/target/debug/workov-preview --interactive
```

Select **Take the tour** on the board to try the six steps on a sample ticket.
The demo installs a temporary hub with its own home directory and no configured agent CLI.
Close the preview to let the test harness stop this server and delete the temporary data.
Do not enter real credentials or connect a repository in the demo.

## Connect to an installed hub

```sh
# Attach only. Start the dashboard separately first.
cargo run --locked --manifest-path app/src-tauri/Cargo.toml

# Permit startup from a trusted installation if the dashboard is stopped.
cargo run --locked --manifest-path app/src-tauri/Cargo.toml -- --hub "$HOME/Workov/hub"
```

- Without `--hub`, discovery checks `WV_HUB_DIR`, `WORKOV_HOME/hub`, the hub or root
  in `~/.workov/location.json`, the registered hub in `~/.workov/hub.json`, then `~/Workov/hub`.
- Only pass an absolute path you trust to `--hub`. It allows the launcher to run that
  installation's `.claude/scripts/start-dashboard.sh --tunnel local --port PORT`.
  This requests no public tunnel. The existing server can still listen on LAN interfaces.
  If startup is blocked inside Codex, start the dashboard from a regular terminal and retry.
- The launcher checks the local `/api/identity` response for the expected app, resolved
  root, port and a positive PID. It checks a registered port override for the same hub
  before the configured port. This detects a mismatched service but cannot authenticate
  a malicious local process.
- The dashboard window allows navigation only within the verified `http://127.0.0.1:PORT`
  origin. Pop-up windows are disabled. The dashboard has no Tauri command permissions.
  The launcher passes no token. Use **PIN required** or **System → Access** to unlock actions.
- The dashboard uses a private WebView. Tour progress can be resumed within a session.
  Expect to unlock again after closing the preview. Tickets and other server-side data
  remain in the hub.
- The tray menu provides **Show Workov** and **Quit preview** where the desktop supports it.
  Closing the window or quitting the preview leaves an installed hub and its agents running.

## Verify the prototype

```sh
cd app/src-tauri
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --locked
cd ../..
xvfb-run -a python3 tests/tauri_smoke.py app/src-tauri/target/debug/workov-preview
```

The Linux smoke test launches the built binary against a disposable installation.
It checks wrong-hub rejection, cold start, server survival, PID reuse with and without
a port override, and all six practice steps in WebKit. It stops its own dashboard on exit.
The smoke flag is for the test harness. It requires an explicit hub path and closes the
window after the checks. Windows and macOS builds and packaging remain unverified.
