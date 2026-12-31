"""Run the installed Codex-only baseline offline. A partial scenario always exits nonzero."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from .runtime_fixture import CLIS, RuntimeFixture, assert_only
else:
    from runtime_fixture import CLIS, RuntimeFixture, assert_only


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=["codex"], required=True)
    parser.add_argument("--mode", choices=["fake"], required=True)
    args = parser.parse_args()
    profile = args.profile
    phase = "install"
    try:
        if os.name != "posix":
            raise RuntimeError("the baseline requires POSIX executable stubs")
        with tempfile.TemporaryDirectory(prefix="wv-runtime-") as home:
            fx = RuntimeFixture(Path(home), only=profile)
            fx.env["WORKOV_RUNTIME_PREVIEW"] = "1"
            available = [cli for cli in CLIS if shutil.which(cli, path=fx.env["PATH"])]
            if available != [profile]:
                raise AssertionError(f"unexpected runtime set {available}")
            fx.install()
            if fx.calls():
                raise AssertionError(f"unexpected installation launches {fx.calls()}")
            phase = "settings"
            fx.configure(profile, "default")
            phase = "dashboard"
            poll = fx.poll()
            probes = sorted(set(poll["attempts"]).intersection(CLIS) - {profile})
            if probes:
                raise AssertionError(f"attempted unselected CLIs: {', '.join(probes)}")
            phase = "reap"
            fx.run("python3", "-I", fx.home / ".wv-bin/wv-sessions.py", "reap", cwd=fx.hub)
            phase = "dispatch"
            fx.dispatch()
            start = len(fx.calls())
            phase = "planner"
            result = fx.plan()
            if result.returncode:
                if f"Unsupported planner runtime: {profile}" in result.stderr:
                    if fx.calls()[start:]:
                        raise AssertionError("an unsupported planner started a runtime")
                    raise RuntimeError(f"Unsupported planner runtime: {profile}. No planner CLI launched.")
                raise RuntimeError(f"installed plan.cjs exited {result.returncode}")
            assert_only(fx.calls()[start:], profile)
            phase = "qualification"
            raise RuntimeError("only the planner baseline ran. Full ticket qualification is pending.")
    except (OSError, ValueError, RuntimeError, AssertionError, subprocess.SubprocessError) as exc:
        print(f"BLOCKED [{profile}/{phase}] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
