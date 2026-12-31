#!/usr/bin/env python3
"""Read-only runtime policy preview. Call with python -I wv-runtime.py describe|resolve."""
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

# -I deliberately excludes cwd and the script directory. Only add the installed tools.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from wv_runtime import policy

_spec = importlib.util.spec_from_file_location("wv_settings", HERE / "wv-settings.py")
settings = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(settings)


def blocked(code, message):
    return {"blockers": [{"code": code, "message": message}]}


def registered_project(home, project):
    """Node identifies its cwd. Other clients can use the registered name."""
    rows = json.loads((home / "fleets.json").read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid project registry")
    found = []
    for row in rows:
        root = row.get("root")
        if not isinstance(root, str) or not Path(root).is_absolute():
            raise ValueError("Invalid registered project")
        name = row.get("name") or Path(root).name
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Invalid project name")
        if project == name or (Path(project).is_absolute() and Path(project).resolve() == Path(root).resolve()):
            found.append((name, Path(root)))
    return found[0] if len(found) == 1 else None


def resolve(request):
    allowed = {"role", "project", "ticket", "profile", "required"}
    if not isinstance(request, dict) or set(request) - allowed or not isinstance(request.get("role"), str):
        return blocked("invalid_request", "Provide a role and optional project, ticket, profile and required capabilities.")
    project, ticket = request.get("project"), request.get("ticket")
    if "project" in request and (not isinstance(project, str) or not project.strip()):
        return blocked("invalid_request", "Provide a registered project name.")
    if "ticket" in request and (not project or not isinstance(ticket, str) or not re.fullmatch(r"[0-9]{3,}", ticket)):
        return blocked("invalid_request", "A ticket needs a project and an ID of at least three digits.")

    home = Path.home() / ".workov"
    hub = settings.read_json(home / "hub.json", strict=True).get("root")
    if not isinstance(hub, str) or not Path(hub).is_absolute():
        return blocked("invalid_settings", "Set an absolute hub root in hub.json.")
    base = None
    if project:
        entry = registered_project(home, project)
        if not entry:
            return blocked("unknown_project", "Choose one registered project with a unique name.")
        project, base = entry
    snapshot = settings.load(hub, project, base, ticket, strict=True)
    saved = snapshot["effective"]
    if "runtimeProfile" in saved:
        policy.validate_profile(saved["runtimeProfile"])
    # A hypothetical profile affects only this preview. It is never persisted.
    if "profile" in request:
        try:
            policy.validate_profile(request["profile"])
        except ValueError as exc:
            return blocked("invalid_profile", str(exc))
    profile = request.get("profile", saved.get("runtimeProfile"))
    return policy.resolve_run(snapshot, request["role"], profile, required=request.get("required", []))


def main(args):
    if args == ["describe"]:
        return policy.describe()
    if args != ["resolve"]:
        return blocked("invalid_request", "Choose describe or resolve.")
    if os.environ.get("WORKOV_RUNTIME_PREVIEW") != "1":
        return blocked("preview_disabled", "Set WORKOV_RUNTIME_PREVIEW=1 to preview the runtime policy.")
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return blocked("invalid_request", "Send one UTF-8 JSON object on standard input.")
    try:
        return resolve(request)
    except (ValueError, OSError, RuntimeError):
        return blocked("invalid_settings", "Check hub.json, fleets.json and the hub, project and ticket settings.")


if __name__ == "__main__":
    result = main(sys.argv[1:])
    print(json.dumps({"preview": True, **result}))
    sys.exit(1 if result.get("blockers") else 0)
