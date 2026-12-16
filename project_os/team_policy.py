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
    require(isinstance(routes, dict) and routes and set(routes) <= {"codex", "claude"}, "Choose codex or claude")
    for provider, model in routes.items():
        check = claude_adapter._valid_route if provider == "claude" else cli_adapter._configuration
        require(isinstance(model, str) and check(provider + "-subscription", model), "Specify an exact model")


def parse_routes(items, selected, claude):
    require(sys.platform == "darwin", "Automatic subscription workers require macOS")
    routes = {}
    for item in items:
        provider, _, model = item.partition("=")
        require(provider in selected and provider not in routes, "Select each worker plan once before authorization")
        routes[provider] = model
    validate(routes)
    require(claude == ("claude" in routes), "Confirm disabled Claude Usage credits only for an enabled Claude route")
    return routes


def receipt(authority):
    # A checkout cannot opt itself into using the operator's subscriptions.
    base = safe_path(Path.home() / ".orbit-team")
    return safe_path(base / (authority["workspace"] + ".json"))


def binding(authority, settings):
    return spec_digest({"workspace": authority["workspace"], "project": authority["project"],
                        "policy": authority["policy"], "settings": settings})


def status(root):
    state = governance._read(root)
    saved = read(receipt(state), None)
    if not saved:
        return {"enabled": False}
    routes = saved["routes"]
    validate(routes)
    config = ServiceJournal(root).config()
    if (binding(state, plan_settings.load(root)) != saved["binding"] or not config["allow_subscription"]
            or ("claude" in routes and not config["claude_usage_credits_disabled"])):
        return {"enabled": False, "reason": "Workspace permissions or plans changed. Review setup."}
    return {"enabled": True, "routes": routes, "policy": state["policy"]}


def authorize(root, routes, turns):
    from .team import initialize
    settings = plan_settings.load(root)
    validate(routes)
    require(set(routes) <= set(settings["plans"]), "Choose selected plans only")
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
    for provider in routes:
        governance._check_execution_route(root, {"effect": "execute", "provider": provider + "-subscription"})
    replace(path, {"routes": routes, "binding": binding(authority, settings)})
    return status(root)


def disable(root):
    path = receipt(governance._read(root))
    path.unlink(missing_ok=True)
    return {"enabled": False}
