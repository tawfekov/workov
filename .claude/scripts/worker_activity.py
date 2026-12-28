"""Shared worker liveness rules for the dashboard, alerts and worktree reaper."""

import json
from datetime import datetime, timezone


def read_hook(status_path, ticket):
    # Named teammates and ticket writers share a job directory. A session's
    # hook must never keep another owner's heartbeat alive.
    if status_path.name != "status.json":
        return None
    try:
        hook = json.loads(status_path.with_name("hook-status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(hook, dict):
        return None
    if str(hook.get("ticket", "")).split("-", 1)[0] != str(ticket).split("-", 1)[0]:
        return None
    return hook


def hook_age_seconds(hook, now):
    if not hook:
        return None
    for field in ("lastActivityAt", "updatedAt"):
        try:
            when = datetime.strptime(hook.get(field), "%Y-%m-%dT%H:%M:%SZ")
            return max(0, int(now - when.replace(tzinfo=timezone.utc).timestamp()))
        except (ValueError, TypeError):
            continue
    return None


def stall_window(hook, now, heartbeat_age, threshold):
    """Return idle seconds and allowed seconds. Terminal workers use file mtime."""
    if hook and hook.get("state") == "active":
        age = hook_age_seconds(hook, now)
        if age is not None:
            running = hook.get("toolRunning")
            return age, threshold * (4 if isinstance(running, str) and running else 1)
    return heartbeat_age, threshold
