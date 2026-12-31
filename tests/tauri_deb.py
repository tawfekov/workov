"""Verify a native Workov .deb, then exercise the unpacked app and kit under Xvfb."""
import argparse
import configparser
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


MODULES = """
import { createRequire } from 'node:module';
import { accessSync, constants } from 'node:fs';
import assert from 'node:assert/strict';
const load = createRequire(import.meta.url);
assert.equal(typeof (await import('@anthropic-ai/claude-agent-sdk')).query, 'function');
assert.equal(typeof load('@napi-rs/keyring').Entry, 'function');
assert.equal(typeof load('sherpa-onnx-node').OnlineRecognizer, 'function');
assert.equal(typeof load('zod').z.object, 'function');
accessSync(load.resolve('@anthropic-ai/claude-agent-sdk-linux-' + process.arch + '/claude'), constants.X_OK);
console.log('PASS packaged chat, keyring and speech dependencies on Node', process.version);
"""


def verify(deb, root, *, sandbox):
    def field(name):
        return subprocess.check_output(["dpkg-deb", "--field", deb, name], text=True).strip()

    subprocess.run(["dpkg-deb", "--extract", deb, root], check=True)
    usr = root / "usr"
    binary = usr / "bin/workov"
    kit, = (usr / "lib").glob("*/runtime")
    app = kit / "app"
    if field("Package") != "workov" or field("Version") != json.loads((app / "package.json").read_text())["version"]:
        raise AssertionError("Package name or version does not match Workov")
    if "nodejs" not in field("Depends"):
        raise AssertionError("Missing Debian dependency on Node.js")
    for path in (binary, kit / "install.sh"):
        if not path.is_file() or not os.access(path, os.X_OK):
            raise AssertionError(f"Missing executable {path}")
    if not (app / "src-tauri/node/host.cjs").is_file() or (app / "node_modules/electron").exists():
        raise AssertionError("Expected the Tauri helper and no Electron runtime")
    entry, = (usr / "share/applications").glob("*.desktop")
    desktop = configparser.ConfigParser(interpolation=None)
    desktop.read(entry)
    launcher = desktop["Desktop Entry"]
    if launcher["Exec"].split()[0] not in ("workov", "/usr/bin/workov") or launcher["Name"] != "Workov":
        raise AssertionError("Incorrect desktop launcher")
    if not list((usr / "share/icons/hicolor").glob(f"*/apps/{launcher['Icon']}.png")):
        raise AssertionError("Desktop icon missing")
    print("PASS Debian metadata, launcher and runtime files", flush=True)

    # runtime_fixture.py resolves its kit relative to itself. Bring only the two
    # test drivers into the extracted kit so gaps cannot be masked by the checkout.
    drivers = kit / "tests"
    drivers.mkdir()
    for name in ("runtime_fixture.py", "tauri_smoke.py"):
        shutil.copyfile(Path(__file__).with_name(name), drivers / name)
    home = root / "home"
    home.mkdir()
    env = dict(HOME=str(home), PATH="/usr/bin:/bin", LANG="C.UTF-8", PYTHONDONTWRITEBYTECODE="1")
    prefix = []
    if sandbox:
        prefix = [
            "bwrap", "--die-with-parent", "--unshare-pid", "--unshare-net",
            "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--ro-bind", "/sys", "/sys",
            "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/var/tmp",
            "--tmpfs", "/var/cache/fontconfig", "--tmpfs", str(home),
            "--ro-bind", str(usr), str(usr), "--chdir", str(app),
        ]
    else:
        # CI runners with restricted user namespaces use actions/setup-node.
        node = subprocess.check_output(["node", "-p", "process.execPath"], text=True).strip()
        env["PATH"] = str(Path(node).parent) + ":" + env["PATH"]
    subprocess.run(prefix + ["node", "--no-global-search-paths", "--input-type=module", "-e", MODULES],
                   env=env, cwd=app, check=True, timeout=30)
    subprocess.run(prefix + ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24 -extension GLX -nolisten tcp",
                             "python3", "-u", drivers / "tauri_smoke.py", binary],
                   env=env, cwd=app, check=True, timeout=600)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deb", type=Path)
    parser.add_argument("--no-bwrap", action="store_true", help="Run on an isolated CI host without Bubblewrap")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="workov-deb-") as directory:
        verify(args.deb.resolve(strict=True), Path(directory), sandbox=not args.no_bwrap)
