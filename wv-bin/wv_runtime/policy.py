"""Resolve one role from a layered settings snapshot without probing any runtime."""
import re


ROLES = ("planner", "designer", "router", "worker", "teammate", "tester", "reproducer",
         "reviewer", "checker", "merger", "watchdog", "fix", "helper", "delegate")
_DEFAULTS = {
    "codex": "default",
    "claude": "sonnet",
    "opencode": None,  # The owner must choose a provider and a model.
    "antigravity-cli": "gemini-3.8-flash-high",
    "antigravity-app": "default",
}
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_PROVIDER_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._:-]*)+")
_LAYER_PRIORITY = {"kit": 1, "global": 2, "project": 3, "ticket": 4}


def describe():
    """Only policy previews are available. Adapter and host qualification come later."""
    return {
        "roles": list(ROLES),
        "runtimes": {
            runtime: {"qualified": False, "capabilities": ["preview"], "defaultModel": model,
                      "requiresProviderModel": runtime == "opencode"}
            for runtime, model in _DEFAULTS.items()
        },
    }


class _Blocker(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _runtime(value):
    if value == "gemini":
        return "antigravity-cli"
    if not isinstance(value, str) or value not in _DEFAULTS:
        raise _Blocker("unknown_runtime", "Choose a runtime from " + ", ".join(_DEFAULTS) + ".")
    return value


def validate_profile(profile):
    """Validate an explicit hub profile. Only an absent profile implies Custom."""
    if isinstance(profile, dict):
        if profile.get("mode") == "single" and set(profile) <= {"mode", "runtime"}:
            _runtime(profile.get("runtime"))
            return
        if profile.get("mode") in ("custom", "unconfigured") and set(profile) == {"mode"}:
            return
    raise _Blocker("invalid_profile", "Set runtimeProfile to custom, unconfigured, or single with a runtime.")


def discovery_scope(profile, candidates):
    """Which providers may be queried during automatic dashboard polling?"""
    validate_profile(profile)
    if profile["mode"] == "custom":
        return candidates
    if profile["mode"] == "unconfigured":
        return set()
    return candidates.intersection({_runtime(profile["runtime"])})


def _validate_model(runtime, model):
    if runtime == "opencode":
        if not isinstance(model, str) or len(model) > 121 or not _PROVIDER_MODEL.fullmatch(model):
            raise _Blocker("invalid_model", "Set an OpenCode model in provider/model form.")
    elif not isinstance(model, str) or not _MODEL.fullmatch(model):
        raise _Blocker("invalid_model", f"Set a valid model ID for {runtime}.")


def _validate_fallbacks(runtime, models):
    if runtime != "opencode" or not isinstance(models, list):
        raise _Blocker("invalid_model", "Use a list of OpenCode provider/model IDs for fallbacks.")
    for model in models:
        _validate_model(runtime, model)


def validate_edit(models, profile):
    """Check only the supplied models patch, leaving stored dormant choices alone."""
    if profile is not None:
        validate_profile(profile)
    if not isinstance(models, dict):
        raise ValueError("The models must be an object.")
    selected = _runtime(profile["runtime"]) if profile and profile["mode"] == "single" else None
    for role, changes in models.items():
        if role not in ROLES or not isinstance(changes, dict):
            raise ValueError("Choose a known role and provide its model settings.")
        for field, value in changes.items():
            if value is None or (field == "delegateCli" and value == "none"):
                continue
            if field in ("runtime", "delegateCli"):
                runtime = _runtime(value)
            else:
                runtime = _runtime(field)
                if not isinstance(value, dict):
                    raise ValueError(f"Provide an object for {role}.{field}.")
                if all(v is None for v in value.values()):
                    continue
                if value.get("model") is not None:
                    _validate_model(runtime, value["model"])
                if value.get("fallbacks") is not None:
                    _validate_fallbacks(runtime, value["fallbacks"])
            if selected and runtime != selected:
                raise ValueError(f"The hub uses only {selected}. Remove the {runtime} override for {role}.")


def _model_key(runtime, spec, sources, prefix):
    """The two names for the CLI can occur at different layers during an upgrade."""
    if runtime != "antigravity-cli" or "gemini" not in spec:
        return runtime

    def priority(key):
        if isinstance(spec.get(key), dict) and "model" not in spec[key]:
            return -1
        source = sources.get(prefix + key + (".model" if isinstance(spec.get(key), dict) else ""))
        return _LAYER_PRIORITY.get(source, 0) if isinstance(source, str) else 0

    if runtime not in spec or priority("gemini") > priority(runtime):
        return "gemini"
    return runtime


def resolve_run(resolved, role, profile, *, required=()):
    """Preview a role from wv-settings.resolve. None means the hub has no profile."""
    decision = {"role": role, "runtime": None, "runtimeSource": None,
                "model": None, "modelSource": None, "blockers": []}
    try:
        if role not in ROLES:
            raise _Blocker("unknown_role", "Choose a known fleet role.")
        if profile is None:
            profile = {"mode": "custom"}
        validate_profile(profile)
        if profile["mode"] == "unconfigured":
            raise _Blocker("unconfigured", "Choose a hub runtime before starting model work.")

        effective = resolved.get("effective") if isinstance(resolved, dict) else None
        if not isinstance(effective, dict) or not isinstance(resolved.get("sources", {}), dict):
            raise _Blocker("invalid_settings", "Resolve the fleet settings before choosing a runtime.")
        models = effective.get("models", {})
        if not isinstance(models, dict) or not isinstance(models.get(role, {}), dict):
            raise _Blocker("invalid_settings", f"Provide model settings for {role} as an object.")
        spec = models.get(role, {})
        sources = resolved.get("sources", {})
        prefix = f"models.{role}."
        source = sources.get(prefix + "runtime")
        if profile["mode"] == "single":
            runtime = _runtime(profile["runtime"])
            decision.update(runtime=runtime, runtimeSource="hub-profile")
            if "runtime" in spec:
                stored = _runtime(spec["runtime"])
                if stored != runtime:
                    decision["dormant"] = [{"runtime": stored, "runtimeSource": source}]
        else:
            # Match the existing dashboard defaults only for omitted role choices.
            default = "claude" if role in ("planner", "designer") else "opencode"
            runtime = _runtime(spec.get("runtime", default))
            decision.update(runtime=runtime, runtimeSource=source if "runtime" in spec else "legacy-default")

        key = _model_key(runtime, spec, sources, prefix)
        settings = spec.get(key, {})
        if not isinstance(settings, dict):
            raise _Blocker("invalid_model", f"Provide {prefix}{key} as an object with a model ID.")
        if "model" in settings:
            model = settings["model"]
            decision["modelSource"] = sources.get(prefix + key + ".model")
            _validate_model(runtime, model)
        else:
            model = _DEFAULTS[runtime]
            if model is None:
                raise _Blocker("missing_model", f"Choose an OpenCode provider/model for {role}.")
            decision["modelSource"] = "runtime-default"
        decision["model"] = model
        if profile["mode"] == "custom" and "fallbacks" in settings:
            _validate_fallbacks(runtime, settings["fallbacks"])
            decision["fallbacks"] = list(settings["fallbacks"])
            decision["fallbacksSource"] = sources.get(prefix + key + ".fallbacks")

        if not isinstance(required, (list, tuple)) or not all(isinstance(cap, str) for cap in required):
            raise _Blocker("invalid_capabilities", "Provide a list of required capability names.")
        available = describe()["runtimes"][runtime]["capabilities"]
        for capability in required:
            if capability not in available:
                raise _Blocker("missing_capability", f"{runtime} has no verified {capability} capability for {role}.")
    except _Blocker as error:
        decision["blockers"].append({"code": error.code, "message": str(error)})
    return decision
