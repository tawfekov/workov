# Workov desktop

Tauri 2 is the default desktop app. The Debian package contains the native executable,
the dashboard installer, the shared Workov services and their Node modules. The installed
app uses system Node.js 22.12 or newer. It runs without a checkout, npm, Rust or Electron.

## Install on Debian or Ubuntu

From the repository root after building, run

```sh
sudo apt install ./app/src-tauri/target/release/bundle/deb/Workov_0.1.2_amd64.deb
workov
```

If you received a different version or architecture, use that package's filename.
APT resolves Git, Bash, Node.js, Python 3, procps, WebKitGTK and the other desktop
libraries. The launcher appears as **Workov** in the applications menu.
Run the application as your normal user. On first launch, choose **Add project** or
**Choose hub**. See [desktop controls and hub permissions](src-tauri/README.md).

## Develop and build

Use a Git checkout, stable Rust, Node.js with npm and the
[Tauri build prerequisites](https://v2.tauri.app/start/prerequisites/).
The Linux build needs the development packages for WebKitGTK 4.1, Ayatana
AppIndicator, D-Bus and librsvg. From the repository root, run

```sh
cd app
npm ci
npm start
```

| Command in `app/` | Result |
| --- | --- |
| `npm start -- --setup` | Opens Setup & checks in the development build |
| `npm run selftest` | Checks the running dashboard and prints JSON |
| `npm run pack` | Builds the release executable and stages runtime files |
| `npm run dist` | Builds the native package for the current host |
| `npm run dist:linux` | Builds a Debian package on Linux |
| `npm run dist:win` | Builds an NSIS installer on Windows |
| `npm run dist:mac` | Builds a macOS app bundle on macOS |

Build on the target OS and CPU. Keep npm optional dependencies enabled for the
native chat, keyring and speech modules. Packages go under
`app/src-tauri/target/release/bundle/` by default, or
`$CARGO_TARGET_DIR/release/bundle/` if set. The bare release executable needs its
adjacent `runtime/` directory. Distribute the complete package.

## Automatic releases

Each pull request merged into `main` queues a release. The checks workflow confirms the merge
commit with GitHub, builds on all three platforms and publishes only after all checks pass.
Pull request builds keep the installers as workflow artifacts for seven days. Direct pushes,
unmerged pull requests and reruns of already released commits do not publish a release.

The first release is `v0.1.2`. Each subsequent merge increments the patch number from the
highest stable `vMAJOR.MINOR.PATCH` tag. To start a new minor or major version, raise the
version in the npm and Cargo manifests and lockfiles together. CI uses that version as
a minimum and updates only its build checkout. It never pushes version commits to `main`.

The [release page](https://github.com/tawfekov/workov/releases) includes generated notes, an
unsigned Debian amd64 package, an unsigned Windows x64 NSIS installer and `SHA256SUMS`.
macOS builds and runs tests without publishing a DMG.

## Test a local Debian build without installing

Run from the repository root after `npm run dist` on Linux. The package check uses
Xvfb, xauth, Bubblewrap, D-Bus and the system Node.js executable.

```sh
deb=app/src-tauri/target/release/bundle/deb/Workov_0.1.2_amd64.deb
apt-get -s install "./$deb"
python3 tests/tauri_deb.py "$deb"
```

The check extracts the package into a temporary directory, verifies its launcher
and native modules, then starts the packaged app and installer with a disposable
home and no network access outside the test. On a dedicated CI runner that prohibits
user namespaces, `--no-bwrap` skips the mount and network isolation.

For an interactive demo with temporary data, use a terminal in a graphical session.

```sh
demo=$(mktemp -d)
dpkg-deb -x "$deb" "$demo"
python3 tests/tauri_smoke.py "$demo/usr/bin/workov" --interactive
```

Closing the demo removes its temporary hub. The extracted files remain in `$demo`.

## Where the data lives

By default, the hub and projects live in `~/Workov`. To choose another location
before setup, set `WORKOV_HOME` or create `~/.workov/location.json` with
`{"root":"/path/to/Workov"}`. The file also supports separate `hub` and `fleets`
paths. Changing a setting does not move existing data. The registries
`~/.workov/fleets.json` and `~/.workov/hub.json` retain their recorded paths.
See [hub migration](../MIGRATION-HUB.md) for older projects.
