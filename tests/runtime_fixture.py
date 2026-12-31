"""Disposable installation for POSIX runtime tests. Only approved build tools and stubs are on PATH."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

KIT = Path(__file__).resolve().parents[1]
CLIS = ("opencode", "claude", "codex", "agy", "gemini", "copilot", "kilo")
TOOLS = """bash basename cat chmod cmp cp date dirname find git head ln ls mkdir mktemp mv
           readlink rm sed sort tail tr""".split()

# Block absolute CLI paths and inherited search paths in the installed Node launchers.
# This guards the launch APIs used here. It is not a general-purpose OS sandbox.
NODE_GUARD = """
const cp = require('node:child_process')
const path = require('node:path')
const bin = process.env.PATH
for (const name of ['spawn', 'spawnSync', 'execFile', 'execFileSync']) {
  const launch = cp[name]
  cp[name] = function (file, ...args) {
    const options = args.find(arg => arg && typeof arg === 'object' && !Array.isArray(arg))
    if ((file.includes('/') && path.dirname(path.resolve(file)) !== bin) ||
        (options?.env && options.env.PATH !== bin) || options?.shell) {
      throw new Error('launch outside fixture')
    }
    return launch.call(this, file, ...args)
  }
}
"""

# Never log argv or provider configuration. Capture only the executable and routing fields.
STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
cli = Path(sys.argv[0]).name
args = sys.argv[1:]
def option(key):
    return args[args.index(key)+1] if key in args[:-1] else ""
agent = option("--agent")
model = option("-m") or option("--model")
verb = args[0] if args and args[0] in ("reload", "models", "auth", "run", "exec", "login") else ""
with open(os.environ["WV_CALLS"], "a", encoding="utf-8") as log:
    log.write(json.dumps(dict(cli=cli, verb=verb, agent=agent, model=model)) + "\n")
if cli == "opencode" and verb == "models":
    print("test/plan")
elif cli == "opencode" and verb == "run":
    if agent == "wv-designer":
        Path("specs/tickets/013-retry/mockup.html").write_text("<button>Retry</button>")
        Path("job/status-designer-013.json").write_text(json.dumps({"phase": "done"}))
    print(json.dumps(dict(type="text", sessionID="ses_fixture", part=dict(text="Fixture response"))))
else:
    sys.exit(86)
'''


def assert_only(calls, expected):
    seen = [entry["cli"] for entry in calls]
    if not seen or set(seen) != {expected}:
        raise AssertionError(f"expected only {expected}, saw {seen}")


def executable(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(0o700)


class RuntimeFixture:
    def __init__(self, home, *, only=None):
        self.home = home.resolve()
        self.hub = self.home / "Workov/hub"
        self.project = self.home / "Workov/fleets/shop"
        self.source = self.home / "shop"
        self.origin = self.home / "origin.git"
        self.trace = self.home / "calls.jsonl"
        self.bin = self.home / "bin"
        self.bin.mkdir()
        # Node may be a version-manager shim. Resolve the real interpreter before changing HOME.
        node = subprocess.check_output(["node", "-p", "process.execPath"], cwd=self.home, text=True,
                                       env={"HOME": str(Path.home()), "PATH": os.environ["PATH"]}, timeout=15).strip()
        (self.bin / "node").symlink_to(node)
        (self.bin / "python3").symlink_to(sys.executable)
        for tool in TOOLS:
            path = shutil.which(tool)
            if not path:
                raise RuntimeError(f"missing installer prerequisite {tool}")
            (self.bin / tool).symlink_to(path)
        for cli in CLIS:
            if only is None or cli == only:
                executable(self.bin / cli, STUB)
        for helper in ("security", "secret-tool", "git-credential-manager"):
            executable(self.bin / helper, STUB)
        executable(self.bin / "ps", "#!/bin/sh\nexit 0\n")
        # Never pass through provider keys, Git overrides, access to a keyring via
        # D-Bus, SSH agents, SDK search paths or stage simulation flags.
        dirs = dict(HOME=".", USERPROFILE=".", WORKOV_HOME="Workov", XDG_CONFIG_HOME=".config",
                    XDG_DATA_HOME=".local/share", XDG_STATE_HOME=".local/state", XDG_CACHE_HOME=".cache",
                    APPDATA="AppData/Roaming", LOCALAPPDATA="AppData/Local", CODEX_HOME=".codex",
                    CLAUDE_CONFIG_DIR=".claude", GEMINI_CLI_HOME=".gemini", TMPDIR="tmp", TEMP="tmp", TMP="tmp")
        self.env = {key: str(self.home / value) for key, value in dirs.items()}
        (self.home / "tmp").mkdir()
        self.env.update(PATH=str(self.bin), WV_CALLS=str(self.trace), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="file",
                        NODE_OPTIONS="--no-global-search-paths", PYTHONNOUSERSITE="1", PYTHONUTF8="1")
        guard = self.home / "guard.cjs"
        guard.write_text(NODE_GUARD, encoding="utf-8")
        self.env["NODE_OPTIONS"] += " --require " + json.dumps(str(guard), ensure_ascii=False)

    def calls(self):
        if not self.trace.exists():
            return []
        return [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]

    def run(self, *args, cwd=None, timeout=30, check=True):
        result = subprocess.run(args, cwd=cwd or self.project, env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=timeout)
        if check and result.returncode:
            raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr[-800:]}")
        return result

    def install(self):
        self.run("git", "init", "-b", "main", self.source, cwd=self.home)
        (self.source / "index.html").write_text("<p>No results</p>\n", encoding="utf-8")
        self.run("git", "add", "index.html", cwd=self.source)
        self.run("git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                 "commit", "-m", "Empty state", cwd=self.source)
        self.run("git", "clone", "--bare", self.source, self.origin, cwd=self.home)
        self.run("git", "remote", "add", "origin", self.origin, cwd=self.source)
        self.run("bash", "install.sh", "--hub", self.hub, cwd=KIT, timeout=240)
        self.run("bash", "install.sh", self.source, cwd=KIT, timeout=240)

    def dashboard(self, code):
        # Load the installed hub in a child, including its real stage hooks. Avoid binding a port.
        startup = """
import json, os, runpy, sys, time
from pathlib import Path
assert "WV_STAGE_FAKE" not in os.environ
access = []
attempts = []
def audit(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise PermissionError("offline fixture")
    if event == "subprocess.Popen":
        command = Path(args[0])
        attempts.append(command.name)
        if command.is_absolute() and command.parent != Path(os.environ["PATH"]):
            raise PermissionError("absolute executable outside fixture")
    if event == "open" and isinstance(args[0], str):
        path, mode, flags = args
        if path.endswith(("/opencode/auth.json", "/opencode/opencode.jsonc", "/.codex/models_cache.json")):
            access.append(["write" if flags & (os.O_WRONLY | os.O_RDWR) else "read", Path(path).name])
    if event == "os.rename" and str(args[1]).endswith(("/opencode/auth.json", "/opencode/opencode.jsonc")):
        access.append(["write", Path(args[1]).name])
sys.addaudithook(audit)
server = runpy.run_path(".claude/scripts/dashboard-server.py")
"""
        output = self.run("python3", "-I", "-c", startup + code, cwd=self.hub)
        return json.loads(output.stdout.splitlines()[-1])

    def poll(self):
        return self.dashboard("""
settings = server["wv_settings_view"]("project", "shop")
providers = server["wv_providers"]()
server["wv_planners_state"]()
server["wv_workers_state"]()
server["wv_stage_annotate"]([{"id": "012", "status": "in-review"}])
print(json.dumps(dict(access=access, attempts=attempts, project=settings["project"], connected=providers["connected"])))
""")

    def configure(self, runtime, model):
        cfg = self.hub / "specs/worker-fleet.config.json"
        data = json.loads(cfg.read_text(encoding="utf-8"))
        for role in ("planner", "designer"):
            data["models"][role] = {"runtime": runtime, runtime: {"model": model}}
        if runtime == "codex":
            data["runtimeProfile"] = {"mode": "single", "runtime": runtime}
        cfg.write_text(json.dumps(data), encoding="utf-8")
        resolved = self.run("python3", "-I", self.home / ".wv-bin/wv-settings.py", "resolve",
                            "--hub", self.hub, "--project", "shop", "--base", self.project, "--ticket", "012")
        selected = json.loads(resolved.stdout)["effective"]["models"]["planner"]
        if selected["runtime"] != runtime or selected[runtime]["model"] != model:
            raise AssertionError(f"installed settings did not resolve {runtime} / {model}")

    def dispatch(self):
        tickets = self.project / "specs/tickets"
        ticket = tickets / "012-hello"
        ticket.mkdir()
        (ticket / "rd.md").write_text("# 012 Hello\n\n**Mockup:** required\n", encoding="utf-8")
        with (tickets / "BOARD.md").open("a", encoding="utf-8") as board:
            board.write("\n| 012 | Hello | draft | solo | alongside |\n")
        briefs = self.project / "job/briefs"
        briefs.mkdir(parents=True, exist_ok=True)
        (briefs / "012.md").write_text("Add an accessible retry button to the empty state.", encoding="utf-8")
        code, result = self.dashboard("""
print(json.dumps(server["wv_stage_action"]("012", {"op":"dispatch", "project":"shop"})))
""")
        if code != 200 or result.get("status") != "specifying":
            raise AssertionError(f"Dispatch failed ({code}) {result}")

    def plan(self, *args):
        return self.run("node", ".claude/scripts/plan.cjs", "012-hello", "job/briefs/012.md", *args, check=False)
