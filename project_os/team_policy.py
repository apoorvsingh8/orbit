"""Local opt-in for agent-directed candidate work. No credentials or project text."""
from pathlib import Path
import os
import sys

from workstreams.OS04 import claude_adapter, cli_adapter
from workstreams.OS07.ledger import spec_digest
from . import governance, plan_settings
from .model import require
from .service_store import ServiceJournal, read, replace, safe_path

DEFAULT_TURNS = 100


def host_slots():
    return max(1, os.cpu_count() or 1)


def validate(routes):
    """Flat keys preserve existing provider defaults. Each role can pin one selected provider."""
    from .team import SPECIALTIES
    require(isinstance(routes, dict) and routes, "Choose codex or claude")
    overrides = set()
    for key, model in routes.items():
        require(isinstance(key, str), "Invalid route")
        role, marker, provider = key.rpartition("@")
        require(provider in ("codex", "claude") and provider in routes,
                "Provide a codex or claude default for every worker plan")
        if marker:
            require(role in SPECIALTIES and role not in overrides, "Specify one override per known role")
            overrides.add(role)
        check = claude_adapter._valid_route if provider == "claude" else cli_adapter._configuration
        require(isinstance(model, str) and check(provider + "-subscription", model)
                and model.lower() not in ("auto", "default", "latest") and not model.lower().endswith("-latest"),
                "Specify an exact model")


def parse_routes(items, selected, claude):
    require(sys.platform == "darwin", "Automatic subscription workers require macOS")
    routes = {}
    for item in items:
        key, _, model = item.partition("=")
        require(key.rpartition("@")[2] in selected and key not in routes,
                "Select each worker plan and specify each route once before authorization")
        routes[key] = model
    validate(routes)
    require(claude == ("claude" in routes), "Confirm disabled Claude Usage credits only for an enabled Claude route")
    return routes


def receipt(authority):
    # A checkout cannot opt itself into using the operator's subscriptions.
    base = safe_path(Path.home() / ".orbit-team")
    return safe_path(base / (authority["workspace"] + ".json"))


def binding(authority, settings, routes=None):
    fields = {"workspace": authority["workspace"], "project": authority["project"],
              "policy": authority["policy"], "settings": settings}
    if routes is not None:
        fields["routes"] = routes
    return spec_digest(fields)


def status(root):
    state = governance._read(root)
    saved = read(receipt(state), None)
    if not saved:
        return {"enabled": False}
    routes = saved["routes"]
    validate(routes)
    config = ServiceJournal(root).config()
    settings = plan_settings.load(root)
    # Original receipts predate model binding and can authorize only provider defaults.
    legacy = not any("@" in key for key in routes) and binding(state, settings) == saved["binding"]
    if ((not legacy and binding(state, settings, routes) != saved["binding"])
            or not (routes.keys() & {"codex", "claude"}) <= set(settings["plans"])
            or not config["allow_subscription"]
            or ("claude" in routes and not config["claude_usage_credits_disabled"])):
        return {"enabled": False, "reason": "Workspace permissions or plans changed. Review setup."}
    return {"enabled": True, "routes": routes, "policy": state["policy"]}


def authorize(root, routes, turns):
    from .team import initialize
    settings = plan_settings.load(root)
    validate(routes)
    providers = routes.keys() & {"codex", "claude"}
    require(providers <= set(settings["plans"]), "Choose selected plans only")
    require(type(turns) is int and 1 <= turns <= 10000, "Choose 1–10000 total authorized turns")
    authority = governance._read(root)
    path = receipt(authority)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if authority["policy"]["revision"] == 0:
        initialize(root, "claude" in routes, turns)
        authority = governance._read(root)
    policy = authority["policy"]
    require(policy["mode"] in {"approved", "unattended"} and "session-turn" in policy["tools"]
            and policy["max_dispatches"] == turns,
            "Existing policy preserved. Review its session permissions and match the dispatch budget.")
    for provider in sorted(providers):
        governance._check_execution_route(root, {"effect": "execute", "provider": provider + "-subscription"})
    replace(path, {"routes": routes, "binding": binding(authority, settings, routes)})
    return status(root)


def disable(root):
    path = receipt(governance._read(root))
    path.unlink(missing_ok=True)
    return {"enabled": False}
