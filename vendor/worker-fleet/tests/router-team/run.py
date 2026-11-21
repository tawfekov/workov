"""Prepare or verify a disposable Workov team build. Never starts an AI client."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[1] / ".claude/scripts"
TICKET = Path("specs/tickets/001-stock")
BOARD = Path("specs/tickets/BOARD.md")
OWNERS = ("inventory-001", "cli-001")


def run(repo, *args):
    """Keep stdout available for the new checkout path."""
    subprocess.run(args, cwd=repo, stdout=sys.stderr, check=True, timeout=90)


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True, timeout=30).strip()


def require(condition, message):
    if not condition:
        raise SystemExit("FAIL: " + message)


def prepare():
    repo = Path(tempfile.mkdtemp(prefix="workov-team-")).resolve()
    print("Preparing", repo, file=sys.stderr)
    run(repo, "git", "init", "-q", "-b", "main")
    for key, value in [("user.name", "Workov Local Test"), ("user.email", "build@workov.invalid"),
                       ("commit.gpgsign", "false"), ("core.hooksPath", os.devnull)]:
        run(repo, "git", "config", "--local", key, value)
    shutil.copytree(HERE / "fixture", repo, dirs_exist_ok=True)
    run(repo, "bash", str(SCRIPTS / "install.sh"), str(repo))
    run(repo, sys.executable, "-I", str(repo / ".claude/scripts/apply-setup.py"),
        "--preset", "claude-default", "--dashboard", "off", "--tunnel", "local",
        "--remote-actions", "off", "--regression-every-n-merges", "0", "--landing",
        "direct", "--max-workers", "3", "--worker-delegate", "none")
    config = repo / "specs/worker-fleet.config.json"
    settings = json.loads(config.read_text())
    settings["dashboard"]["autoStartWithRouter"] = False
    settings["models"]["reviewer"]["delegateCli"] = "none"
    config.write_text(json.dumps(settings, indent=2) + "\n")
    run(repo, "git", "add", "-A")
    run(repo, "git", "commit", "-q", "-m", "Seed the stock-count team ticket and red tests")
    require(not git(repo, "remote"), "fixture must have no remotes")
    print(repo)


def verify_evidence(repo):
    ticket = repo / TICKET
    require(re.search(r"^\|\s*001\s*\|[^|]*\|\s*done\s*\|", (repo / BOARD).read_text(), re.M),
            "board must show 001 as done")
    require("**Status:** done" in (ticket / "rd.md").read_text(), "ticket status is incomplete")
    contract = (ticket / "contract.md").read_text()
    require("**Locked:** yes" in contract, "team contract is unlocked")
    for name in OWNERS:
        require(re.search(rf"^\|\s*{name}\s*\|\s*yes\s*\|", contract, re.M),
                "missing contract confirmation from " + name)
    require((ticket / "results.md").stat().st_size, "empty results.md")
    results = json.loads((ticket / "results.json").read_text())
    tester = json.loads((ticket / "evidence/tester-results.json").read_text())
    require({"branch", "finishedAt", "budget"} <= results.keys(), "incomplete results.json")
    require({"turnsUsed", "estCostUsd"} <= results["budget"].keys(), "missing budget fields")
    require(results["ticket"] == TICKET.name and results["reviewer"] == "APPROVED",
            "expected reviewer approval for 001-stock")
    require(results["automated"] == tester["automated"] ==
            dict.fromkeys(("build", "lint", "test", "typecheck"), "PASS"), "automated checks failed")
    checks = results["checks"]
    require(checks == tester["checks"] and len(checks) == 4, "incomplete or inconsistent tester evidence")
    titles = (ticket / "eval.md").read_text().splitlines()
    for index, (check, code) in enumerate(zip(checks, [0, 0, 2, 0]), start=1):
        key = "E-{}".format(index)
        require(f"### {key}: {check['title']}" in titles, "wrong title for " + key)
        require(check["id"] == key and check["status"] == "PASS" and check["exitCode"] == code,
                "unexpected result for " + key)
        expected = "evidence/{}.log".format(key)
        require(check["evidence"] == expected and (ticket / expected).stat().st_size,
                "missing evidence for " + key)


def verify(repo):
    require(git(repo, "branch", "--show-current") == "main", "expected main")
    require(not git(repo, "remote"), "expected a local fixture without remotes")
    require((repo / "job/router-state.json").is_file(), "router has no ledger")
    ledger = json.loads((repo / "job/router-state.json").read_text())
    require(not ledger["pendingDecisions"], "router is waiting for a decision")
    active = ledger["dispatched"]
    require(not git(repo, "status", "--porcelain", "--untracked-files=normal"), "working tree is dirty")
    for name in OWNERS:
        status = json.loads((repo / "job" / f"status-{name}.json").read_text())
        require(status["phase"] == "done" and status["ticket"] in ("001", TICKET.name),
                "incomplete heartbeat for " + name)

    # Build from committed files only. The extra tests stay outside the agents' checkout.
    with tempfile.TemporaryDirectory() as tmp:
        clean = Path(tmp) / "main"
        run(tmp, "git", "clone", "--quiet", "--no-hardlinks", "--single-branch", "--branch",
            "main", str(repo), str(clean))
        run(clean, "git", "remote", "remove", "origin")
        for path in ("package.json", "tsconfig.json", "test/stock.test.cjs", TICKET / "eval.md"):
            require((clean / path).read_bytes() == (HERE / "fixture" / path).read_bytes(),
                    "fixture changed: " + str(path))
        verify_evidence(clean)
        run(clean, "npm", "run", "build")
        run(clean, "npm", "run", "lint")
        run(clean, "npm", "test")
        run(clean, "npm", "run", "typecheck")
        run(clean, "node", "--test", str(HERE / "extra-tests.cjs"))
        print("Verified committed evidence and rebuilt", git(clean, "rev-parse", "HEAD"), flush=True)

    # A clean commit and a done board row can precede the router's final handoff.
    require(not active, "router still lists an active dispatch in job/router-state.json")
    print("PASS: completed the team handoff and all checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="print the path to a fresh local repository")
    commands.add_parser("verify", help="check a completed build").add_argument("repo", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare()
        else:
            verify(args.repo.resolve())
    except (OSError, KeyError, ValueError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        sys.exit(f"FAIL: {error}")
