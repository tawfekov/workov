"""Linux integration test. Run xvfb-run -a python3 tests/tauri_smoke.py /path/to/workov-preview."""
import argparse
from contextlib import contextmanager
import http.client
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import tempfile
import threading
import time

if __package__:
    from .runtime_fixture import KIT, RuntimeFixture
else:
    from runtime_fixture import KIT, RuntimeFixture


class WrongHub(http.server.BaseHTTPRequestHandler):
    """A different project on the configured port must not receive access or navigation."""

    def parse_request(self):
        if not super().parse_request():
            return False
        if (self.command != "GET" or self.path != "/api/identity"
                or self.headers.get("Authorization") or self.headers.get("Cookie")):
            self.server.unexpected_request = True
        return True

    def do_GET(self):
        self.server.probed = True
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"app": "worker-fleet", "pid": os.getpid(),
                                     "root": "/", "port": self.server.server_port}).encode())

    def log_message(self, *args):
        pass


@contextmanager
def unrelated_dashboard():
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), WrongHub) as server:
        server.probed = server.unexpected_request = False
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


def dashboard_pid(fx, port):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", "/api/identity")
        info = json.loads(conn.getresponse().read(65536))
    finally:
        conn.close()
    if (info["app"] != "worker-fleet" or Path(info["root"]).resolve() != fx.hub
            or info["port"] != port or info["pid"] != int((fx.hub / "job/dashboard-server.pid").read_text())):
        raise AssertionError("Wrong dashboard identity after exiting the shell")
    return info["pid"]


def launch(fx, binary, *, reject=False):
    result = fx.run("dbus-run-session", "--", binary, "--hub", fx.hub, "--smoke-test",
                    cwd=fx.home, check=False, timeout=75)
    ok = "WORKOV_SMOKE_OK" in result.stdout.splitlines()
    if reject and result.returncode == 1 and not ok and "The port is occupied" in result.stderr:
        return
    if not reject and result.returncode == 0 and ok:
        return
    # Never print dashboard URLs or tokens, even if an app startup fails.
    log = (result.stdout + result.stderr).splitlines()
    auth = fx.hub / "job/dashboard-auth.json"
    credentials = json.loads(auth.read_text()).values() if auth.exists() else []
    secrets = [v for v in credentials if isinstance(v, str) and v]
    safe = [line for line in log if not line.startswith("Xlib:") and "token" not in line.lower() and "://" not in line and not any(s in line for s in secrets)]
    raise AssertionError(f"Unexpected shell result (exit {result.returncode}, expected rejection={reject})\n"
                         + "\n".join(safe)[-1400:])


def smoke(binary, home, *, interactive=False):
    fx = RuntimeFixture(home, only="none")
    fx.run("bash", "install.sh", "--hub", fx.hub, cwd=KIT, timeout=240)
    for tool in ("grep", "nohup", "sleep", "dbus-run-session", "dbus-daemon", "bwrap", "xdg-dbus-proxy"):
        if path := shutil.which(tool):
            (fx.bin / tool).symlink_to(path)
    for key in ("DISPLAY", "XAUTHORITY", "LD_LIBRARY_PATH", "WEBKIT_DISABLE_DMABUF_RENDERER"):
        if key in os.environ:
            fx.env[key] = os.environ[key]
    (fx.home / "run").mkdir(mode=0o700)
    fx.env.update(XDG_RUNTIME_DIR=str(fx.home / "run"), GDK_BACKEND="x11", LIBGL_ALWAYS_SOFTWARE="1",
                  LANG="C.UTF-8", WORKOV_RUNTIME_PREVIEW="1", WORKOV_TAURI_FIXTURE="1", WV_NO_AUTOSTART="1")
    config = fx.hub / "specs/worker-fleet.config.json"
    cfg = json.loads(config.read_text(encoding="utf-8-sig"))
    cfg["runtimeProfile"] = {"mode": "unconfigured"}
    try:
        with unrelated_dashboard() as other:
            port = other.server_port
            cfg.setdefault("dashboard", {}).update(port=port, tunnel={"provider": "local"})
            config.write_text(json.dumps(cfg))
            (fx.home / ".workov/hub.json").write_text(json.dumps({"root": str(fx.hub), "port": port}))
            if not interactive:
                launch(fx, binary, reject=True)
                if not other.probed or other.unexpected_request or (fx.hub / "job/dashboard-server.pid").exists():
                    raise AssertionError("The shell did not safely reject the other project")
        if interactive:
            print("Opening a temporary hub. Close the preview to stop it and remove its data.", flush=True)
            fx.run("dbus-run-session", "--", binary, "--hub", fx.hub, cwd=fx.home, timeout=None)
            return
        print("PASS unrelated dashboard refused")
        fx.env["WORKOV_TAURI_FULL_SMOKE"] = "1"
        launch(fx, binary)
        del fx.env["WORKOV_TAURI_FULL_SMOKE"]
        print("PASS native setup, chat, permissions, processes, about and pet windows")
        pid = dashboard_pid(fx, port)
        status = fx.run(binary, "--hub", fx.hub, "--selftest", cwd=fx.home)
        if json.loads(status.stdout).get("port") != port:
            raise AssertionError("The headless self-test reported a different port")
        print("PASS installed dashboard started and kept running after exit")
        launch(fx, binary)
        if dashboard_pid(fx, port) != pid:
            raise AssertionError("Reopening the shell replaced the dashboard")
        print("PASS same dashboard reused")
        # A dashboard launched with --port records its actual port in hub.json.
        # Hold a different port open so the test cannot launch a second server.
        with unrelated_dashboard() as unused:
            cfg["dashboard"]["port"] = unused.server_port
            config.write_text(json.dumps(cfg))
            launch(fx, binary)
            if unused.probed or unused.unexpected_request or dashboard_pid(fx, port) != pid:
                raise AssertionError("The shell ignored the running hub's port override")
        print("PASS registered port override reused and all six tour steps completed")
    finally:
        # --stop checks the exact process command before signalling it. The fixture stubs ps.
        if (fx.hub / "job/dashboard-server.pid").exists():
            (fx.bin / "ps").unlink()
            (fx.bin / "ps").symlink_to(shutil.which("ps"))
            fx.run("bash", ".claude/scripts/start-dashboard.sh", "--stop", cwd=fx.hub)
            for _ in range(50):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.5):
                        pass
                except ConnectionRefusedError:
                    break
                time.sleep(.1)
            else:
                raise AssertionError("The disposable dashboard did not stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--interactive", action="store_true", help="Open the disposable hub for manual testing")
    args = parser.parse_args()
    if not os.environ.get("DISPLAY"):
        parser.error("Use xvfb-run -a on a headless Linux machine")
    with tempfile.TemporaryDirectory(prefix="workov-tauri-") as root:
        smoke(args.binary.resolve(strict=True), Path(root), interactive=args.interactive)
