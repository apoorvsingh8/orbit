"""Metadata-only capability discovery. Declarations carry no execution authority."""

from datetime import timedelta
import json
from pathlib import Path
import re
import stat

from .model import require, utc_now
from .portability import file_lock
from .plan_settings import public
from .providers import CLAUDE_SUBSCRIPTION, CODEX_SUBSCRIPTION, EXECUTION_PROVIDERS
from .service_store import ServiceJournal, read, replace, safe_path, timestamp


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,119}\Z")
_TOOL_NAMES = {"Bash", "Edit", "Glob", "Grep", "Read", "Write", "WebFetch", "WebSearch", "Agent"}

_HOST_PROVIDERS = ("codex", "claude")
_SOURCE_FIELDS = {"user": "user_discovery", "host": "host_metadata"}
_TTL = {"user": timedelta(days=1), "host": timedelta(minutes=15)}
_AUTH = {"authenticated", "unauthenticated", "not_required", "unknown"}


def _valid_id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value)) and ".." not in value


def _entry(root, relative):
    current = root
    try:
        for part in Path(relative).parts:
            current /= part
            mode = current.lstat().st_mode
            if stat.S_ISLNK(mode) or (current != root / relative and not stat.S_ISDIR(mode)):
                return None
    except OSError:
        return None
    return current


def _json(root, relative):
    path = _entry(root, relative)
    if path is None or not path.is_file():
        return {}
    try:
        with path.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) <= 256 * 1024:
            parsed = json.loads(data)
            if isinstance(parsed, dict):
                return parsed
    except (OSError, ValueError):
        pass
    return {}


def _ids(values):
    return sorted({value for value in values if _valid_id(value)})[:100]


def _tree(root, folder, manifest):
    parent = _entry(root, folder)
    if parent is None or not parent.is_dir():
        return []
    found = []
    try:
        for name in _ids(entry.name for entry in parent.iterdir()):
            source = _entry(root, Path(folder) / name / manifest)
            if source is not None and source.is_file():
                found.append(name)
    except OSError:
        pass
    return found


def _records(kind, values, tier):
    return [{"kind": kind, "id": name, "evidence": tier, "execution": "unapproved"}
            for name in _ids(values)]


def _codex_mcp(root):
    path = _entry(root, ".codex/config.toml")
    if path is None or not path.is_file():
        return []
    try:
        with path.open(encoding="utf-8") as stream:
            lines = stream.read(256 * 1024 + 1)
    except (OSError, UnicodeError):
        return []
    if len(lines) > 256 * 1024:
        return []
    return re.findall(r'^\s*\[mcp_servers\.([a-zA-Z0-9_-]+)\]\s*(?:#.*)?$', lines, re.MULTILINE)


def _read_discovery(path):
    state = read(path, {"version": 1, "user": {}, "host": {}})
    require(state["version"] == 1, "Unsupported capability discovery version")
    return state


def _snapshot(state, source, provider, now):
    record = state[source].get(provider)
    if record is None:
        return {"status": "disabled"}, []
    if not record:
        return {"status": "not_collected"}, []
    observed = timestamp(record["observed_at"])
    expires = observed + _TTL[source]
    fresh = observed <= now < expires
    return {
        "status": "fresh" if fresh else "stale",
        "observed_at": record["observed_at"],
        "expires_at": expires.isoformat().replace("+00:00", "Z"),
    }, record["items"] if fresh else []


def _project(journal):
    journal.store.prepare(creating=False)
    return journal.store.replay()[1]["project"]["id"]


def _host_items(items):
    require(isinstance(items, list) and len(items) <= 200, "Expected at most 200 host metadata items")
    rows, servers = {}, {}
    for item in items:
        require(isinstance(item, dict) and _valid_id(item.get("id")), "Invalid host capability ID")
        kind, identity = item.get("kind"), item["id"]
        if kind == "mcp_tool":
            require(item.keys() == {"kind", "id", "server"} and _valid_id(item["server"]), "Invalid MCP tool metadata")
            key = (kind, item["server"], identity)
        else:
            require(kind in ("app", "mcp") and item.keys() == {"kind", "id", "auth"}
                    and isinstance(item["auth"], str) and item["auth"] in _AUTH, "Invalid host auth metadata")
            if kind == "mcp":
                servers[identity] = item["auth"]
            key = (kind, "", identity)
        require(key not in rows, "Duplicate host capability ID")
        rows[key] = dict(item, evidence="host_reported", execution="unapproved")
    for item in rows.values():
        if item["kind"] == "mcp_tool":
            require(item["server"] in servers, "MCP tool must reference an imported server")
            item["auth"] = servers[item["server"]]
    return [rows[key] for key in sorted(rows)]


def _change_discovery(root, operation, payload):
    fields = {
        "configure": {"source", "provider", "enabled"},
        "refresh": {"provider"},
        "import": {"project_id", "provider", "observed_at", "items"},
    }
    provider = payload.get("provider")
    require(payload.keys() == fields[operation] and provider in _HOST_PROVIDERS, "Invalid capability discovery payload")
    source = payload.get("source") if operation == "configure" else ("user" if operation == "refresh" else "host")
    require(isinstance(source, str) and source in _SOURCE_FIELDS, "Invalid capability discovery source")
    journal = ServiceJournal(root)
    project = _project(journal)
    if operation == "import":
        require(payload["project_id"] == project, "Host snapshot does not match this workspace")
        observed = timestamp(payload["observed_at"])
        items = _host_items(payload["items"])
    journal.prepare()
    lock = safe_path(journal.path / "capability-discovery.lock")
    storage = safe_path(journal.path / "capability-discovery.json")
    with file_lock(lock):
        state = _read_discovery(storage)
        entries = state[source]
        now = timestamp(utc_now())
        if operation == "configure":
            require(type(payload["enabled"]) is bool, "Discovery opt-in must be a boolean")
            if payload["enabled"]:
                entries.setdefault(provider, {})
            else:
                entries.pop(provider, None)
        else:
            require(provider in entries, "Enable capability discovery for this source and provider first")
            if operation == "refresh":
                from workstreams.OS04.capability_discovery import scan
                items = [{"kind": kind, "id": identity, "evidence": "user_present", "execution": "unapproved"}
                         for kind, identity in scan(provider, _valid_id)]
                observed_at = utc_now()
                now = timestamp(observed_at)
            else:
                previous = entries[provider].get("observed_at")
                require(observed <= now < observed + _TTL[source], "Host observation is stale or in the future")
                require(previous is None or observed > timestamp(previous), "Host observation is not newer")
                observed_at = payload["observed_at"]
            entries[provider] = {"observed_at": observed_at, "items": items}
        replace(storage, state)
        return {"provider": provider, "source": source, **_snapshot(state, source, provider, now)[0]}


def inventory(root):
    root = Path(root).resolve(strict=True)
    settings = _json(root, ".claude/settings.json")
    plugins = settings.get("enabledPlugins")
    enabled = [name for name, active in plugins.items() if active is True] if isinstance(plugins, dict) else []
    declared = _json(root, ".mcp.json").get("mcpServers")
    permissions = settings.get("permissions")
    allowed = permissions.get("allow") if isinstance(permissions, dict) else None
    names = [rule.split("(", 1)[0] for rule in allowed if isinstance(rule, str)] if isinstance(allowed, list) else []
    codex_skills = _tree(root, ".agents/skills", "SKILL.md") + _tree(root, ".codex/skills", "SKILL.md")
    result = {
        "routes": public(root)["routes"],
        "providers": {
            "codex": {
                "items": _records("skill", codex_skills, "workspace_present")
                + _records("plugin", _tree(root, ".codex/plugins", ".codex-plugin/plugin.json"), "workspace_present")
                + _records("mcp", _codex_mcp(root), "workspace_declared"),
                "effective_tools": "unknown", "connected_apps": "unknown",
            },
            "claude": {
                "items": _records("skill", _tree(root, ".claude/skills", "SKILL.md"), "workspace_present")
                + _records("plugin", enabled, "workspace_declared")
                + _records("plugin", _tree(root, ".claude/plugins", ".claude-plugin/plugin.json"),
                           "workspace_present")
                + _records("mcp", declared if isinstance(declared, dict) else (), "workspace_declared")
                + _records("tool", _TOOL_NAMES.intersection(names), "workspace_declared"),
                "effective_tools": "unknown", "connected_apps": "unknown",
            },
        },
    }

    journal = ServiceJournal(root)
    state = _read_discovery(journal.path / "capability-discovery.json")
    now = timestamp(utc_now())
    result["discovery"] = {"project_id": _project(journal)}
    for provider, catalog in result["providers"].items():
        for source, field in _SOURCE_FIELDS.items():
            status, items = _snapshot(state, source, provider, now)
            catalog[field] = status
            catalog["items"].extend(items)
            if source == "host":
                kinds = {item["kind"] for item in items}
                if "app" in kinds:
                    catalog["connected_apps"] = "host_reported"
                if "mcp_tool" in kinds:
                    catalog["effective_tools"] = "host_reported"
    return result


def usage(root):
    """Summarize the workspace ledger without assuming account-level usage."""
    totals = {}
    _, rows = ServiceJournal(root).replay()
    for row in rows.values():
        provider = row["spec"]["provider"]
        reservation = row.get("reservation")
        if reservation is None:
            continue
        summary = totals.setdefault(provider, {"provider": provider, "measured_tokens": 0,
                                               "estimated_tokens": 0, "reserved_tokens": 0})
        actual = reservation.get("actual")
        if actual is None:
            summary["reserved_tokens"] += reservation["estimate"]["tokens"]
        elif row.get("usage_basis") == "measured":
            summary["measured_tokens"] += actual["tokens"]
        else:
            summary["estimated_tokens"] += actual["tokens"]
    return {"scope": "workspace_ledger", "account_usage": "unknown",
            "providers": [totals[key] for key in sorted(totals)]}


def handle(root, action, payload):
    require(isinstance(payload, dict), "Capability payload must be an object")
    if action in ("capabilities.list", "capabilities.status"):
        require(not payload, "Capability inventory takes no payload")
        return inventory(root)
    if action == "capabilities.usage":
        require(not payload, "Capability usage takes no payload")
        return usage(root)
    if action in {"capabilities.configure", "capabilities.refresh", "capabilities.import"}:
        return _change_discovery(root, action.split(".")[1], payload)
    if action != "capabilities.probe":
        raise ValueError("Unknown capabilities action")
    require(set(payload) == {"provider", "model"}, "Probe requires provider and model")
    provider, model = payload["provider"], payload["model"]
    require(isinstance(provider, str) and provider in EXECUTION_PROVIDERS and isinstance(model, str)
            and 0 < len(model) <= 150, "Unsupported provider or model")
    config = ServiceJournal(root).config()
    if provider in (CODEX_SUBSCRIPTION, CLAUDE_SUBSCRIPTION) and not config["allow_subscription"]:
        return {"provider": provider, "available": False, "reason": "subscription_disabled",
                "evidence": "policy_blocked"}
    if provider == CLAUDE_SUBSCRIPTION:
        from workstreams.OS04 import claude_adapter
        report = claude_adapter.probe(provider, model, usage_credits_disabled=config["claude_usage_credits_disabled"])
    elif provider == CODEX_SUBSCRIPTION:
        from workstreams.OS04 import cli_adapter
        report = cli_adapter.probe(provider, model)
    else:
        from workstreams.OS04 import local_adapter
        report = local_adapter.probe(provider, model)
    result = {key: report[key] for key in ("provider", "available", "reason", "plan", "cli_version")
              if key in report}
    result["evidence"] = "metadata_verified" if result["available"] else "unverified"
    result["model_evidence"] = (
        "local_inventory" if provider not in (CODEX_SUBSCRIPTION, CLAUDE_SUBSCRIPTION)
        and result["available"] else "unverified"
    )
    result["inference_verified"] = False
    return result
