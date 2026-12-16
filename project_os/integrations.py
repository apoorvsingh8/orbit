"""Workspace-local integration catalog, pin validation and advisory selection."""

from hashlib import sha256
import os
import stat

from workstreams.OS03.integration_contract import (
    MAX_SOURCE, PROVIDERS, fields, hash_value, identifiers, manifest,
)

from .mission_artifact import target_dir
from .model import identifier, require, utc_now
from .service_store import ServiceJournal, read, replace, safe_path


WORKSPACE_PROVIDER = {"codex-subscription": "codex", "claude-subscription": "claude"}
CATALOG = {
    "local-mcp-stdio": {"kind": "mcp", "description": "Review and pin one local MCP stdio tool.",
                       "requires": ["independently reviewed Python source", "closed schemas", "OS sandbox"]},
    "local-json-plugin": {"kind": "plugin", "description": "Review and pin one local JSON plugin operation.",
                          "requires": ["independently reviewed Python source", "closed schemas", "OS sandbox"]},
    "local-markdown-skill": {"kind": "skill", "description": "Review and pin project-local Markdown guidance.",
                            "requires": ["independently reviewed UTF-8 Markdown"]},
}

MARKETPLACE_REFERENCES = (
    {"id": "mcp-registry", "name": "MCP Registry",
     "url": "https://modelcontextprotocol.io/registry/about"},
    {"id": "codex-plugins", "name": "Codex plugins",
     "url": "https://learn.chatgpt.com/docs/plugins"},
    {"id": "claude-plugins", "name": "Claude Code plugins",
     "url": "https://code.claude.com/docs/en/plugins/install"},
)


def _workspace(root):
    journal = ServiceJournal(root)
    journal.store.prepare(creating=False)
    project = journal.store.replay()[1]["project"]
    require(project is not None, "Integration requires an initialized workspace")
    return journal, project["id"]


def _path(journal):
    return safe_path(journal.path / "integration-catalog.json")


def _load(journal):
    record = read(_path(journal), {"schema_version": 1, "items": {}})
    require(record.get("schema_version") == 1 and isinstance(record.get("items"), dict),
            "Invalid integration catalog")
    return record


def source_bytes(root, spec):
    require(hasattr(os, "O_NOFOLLOW"), "Source validation requires POSIX file protection")
    with target_dir(root, spec["path"], create=False) as (directory, name):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Integration source must be a regular file")
            content = stream.read(MAX_SOURCE + 1)
    require(0 < len(content) <= MAX_SOURCE and sha256(content).hexdigest() == spec["sha256"],
            "Integration source differs from the reviewed SHA-256")
    content.decode("utf-8")
    return content


def _entry(journal, identity):
    identifier(identity)
    row = _load(journal)["items"].get(identity)
    require(row is not None and isinstance(row.get("manifest"), dict) and row["manifest"].get("id") == identity,
            "Unknown workspace integration")
    return row


def pinned(root, identity):
    """Read an active integration and the exact bytes before authorization."""
    journal, project = _workspace(root)
    row = _entry(journal, identity)
    require(row["state"] == "pinned", "Integration is revoked")
    spec = manifest(row["manifest"])
    require(type(row.get("generation")) is int and row["generation"] > 0
            and row.get("manifest_sha256") == hash_value(spec), "Integration registration differs from its pin")
    return project, {**row, "manifest": spec}, source_bytes(journal.store.root, spec)


def _projection(journal, row):
    spec = row["manifest"]
    reading = "revoked"
    if row["state"] == "pinned":
        try:
            checked = manifest(spec)
            require(type(row.get("generation")) is int and row["generation"] > 0
                    and row.get("manifest_sha256") == hash_value(checked),
                    "Integration registration differs from its pin")
            source_bytes(journal.store.root, checked)
            reading = "source_verified"
        except (OSError, ValueError):
            reading = "source_unverified"
    guard = "not_applicable"
    execution = "unavailable"
    if reading == "source_verified" and spec["kind"] != "skill":
        from .tools_runtime import external_platform
        guard = external_platform()
        if guard != "unavailable":
            execution = "exact_grant_and_guard_required"
    return {**spec, "state": row["state"], "validation": reading,
            "execution": execution, "guard": guard, "generation": row["generation"]}


def _discover(root):
    from .capabilities import inventory

    return [{"id": item["id"], "kind": item["kind"], "provider": provider,
             "tier": item["evidence"], "execution": "unavailable",
             **({"server": item["server"]} if "server" in item else {})}
            for provider, group in inventory(root)["providers"].items() for item in group["items"]
            if item["kind"] in {"skill", "plugin", "mcp", "mcp_tool", "app"}]


def _catalog():
    return [{"id": identity, **record, "installation": "operator_staged"}
            for identity, record in CATALOG.items()]


def skill_context(root, identity, expected_sha256, provider):
    """Read immutable skill guidance for an already authorized trusted controller."""
    _project, row, content = pinned(root, identity)
    spec = row["manifest"]
    provider = WORKSPACE_PROVIDER.get(provider, provider)
    require(spec["kind"] == "skill" and provider in spec["providers"]
            and expected_sha256 == spec["sha256"] and len(content) <= 8192,
            "Skill pin, provider, or size differs from the approved reference")
    return content.decode("utf-8")


def _workflow(journal, action, payload):
    from . import governance, tools_runtime

    root = journal.store.root
    if action == "integrations.receipt":
        fields(payload, ("run_id",))
        result = tools_runtime.handle(root, "tools.status", payload)
        require("integration_generation" in result or result["status"] == "unrecorded",
                "Run is outside the workspace integration catalog")
        return result
    if action == "integrations.approve":
        fields(payload, ("id", "fingerprint", "expires"))
        grant = next((item for item in governance.handle(root, "governance.inbox", {})["approvals"]
                      if item["id"] == payload["id"]), None)
        require(grant is not None and grant["scope"]["provider"] == "local-tool"
                and grant["scope"]["target"].startswith("tools/integrations/"),
                "Unknown integration execution grant")
        _project, _row, _source = pinned(root, grant["scope"]["target"].removeprefix("tools/integrations/"))
        return governance.handle(root, "governance.approve", payload)
    required = {
        "integrations.preview": ("tool_id", "arguments"),
        "integrations.request": ("id", "tool_id", "arguments"),
        "integrations.execute": ("tool_id", "arguments", "grant_id", "run_id"),
    }
    fields(payload, required[action])
    _entry(journal, payload["tool_id"])
    if action == "integrations.execute":
        return tools_runtime.handle(root, "tools.execute", payload)
    preview = tools_runtime.handle(root, "tools.preview", {
        "tool_id": payload["tool_id"], "arguments": payload["arguments"],
    })
    if action == "integrations.preview":
        return preview
    return governance.handle(root, "governance.request", {"id": payload["id"], "scope": preview["scope"],
                             "estimate": preview["estimate"], "max_runs": preview["max_runs"]})



def handle(root, action, payload):
    journal, project = _workspace(root)
    if action in {"integrations.preview", "integrations.request", "integrations.approve",
                  "integrations.execute", "integrations.receipt"}:
        return _workflow(journal, action, payload)
    if action == "integrations.list":
        fields(payload, ())
        return {"items": [_projection(journal, row) for _, row in sorted(_load(journal)["items"].items())],
                "discovered": _discover(journal.store.root), "project": project}
    if action == "integrations.catalog":
        fields(payload, ())
        return {"items": _catalog(), "source": "bundled_catalog",
                "marketplaces": [dict(entry, execution="unavailable") for entry in MARKETPLACE_REFERENCES]}
    if action == "integrations.recommend":
        fields(payload, ("id",))
        identity = payload["id"]
        identifier(identity)
        item = next((item for item in _catalog() if item["id"] == identity), None)
        require(item is not None, "Unknown catalog entry")
        return {"item": item, "steps": ["Review the publisher and source independently.",
                "Stage one source file under integrations/<id>/.",
                "Compute and compare its SHA-256 with the reviewed copy.",
                "Register and validate the closed contract before requesting an exact grant."],
                "execution": "unavailable_until_approved"}
    if action == "integrations.validate":
        fields(payload, ("id",))
        return {"item": _projection(journal, _entry(journal, payload["id"]))}
    if action == "integrations.select":
        fields(payload, ("task_id", "provider"), ("capabilities",))
        task, provider = payload["task_id"], payload["provider"]
        identifier(task)
        require(isinstance(provider, str), "Invalid integration provider")
        provider = WORKSPACE_PROVIDER.get(provider, provider)
        require(provider in PROVIDERS, "Unsupported integration provider")
        task_record = journal.store.replay()[1]["tasks"].get(task, {})
        needs = sorted(set(identifiers(payload.get("capabilities", []))) | set(task_record.get("capabilities", [])))
        require(needs, "Specify task capabilities")
        rows = [_projection(journal, row) for row in _load(journal)["items"].values()]
        available = sorted((row for row in rows if provider in row["providers"]
                            and row["validation"] == "source_verified"
                            and (row["kind"] == "skill" or row["execution"] == "exact_grant_and_guard_required")
                            and set(needs) <= set(row["capabilities"])),
                           key=lambda row: (row["kind"] == "skill", len(row["capabilities"]) - len(needs), row["id"]))
        return {"task_id": task, "provider": provider, "items": available,
                "selected": available[0]["id"] if available else None, "authority": "recommendation_only"}
    if action == "integrations.register":
        fields(payload, ("manifest",))
        spec = manifest(payload["manifest"])
        source_bytes(journal.store.root, spec)
        from .tools_runtime import CATALOG as bundled
        require(spec["id"] not in bundled, "Integration ID belongs to a bundled tool")
    elif action == "integrations.revoke":
        fields(payload, ("id",))
        identifier(payload["id"])
    else:
        raise ValueError("Unknown integration command")

    journal.prepare()

    def apply(_state):
        record = _load(journal)
        if action == "integrations.register":
            previous = record["items"].get(spec["id"])
            if previous and previous["state"] == "pinned":
                require(previous["manifest"] == spec, "Revoke the existing integration before replacing its pin")
                return _projection(journal, previous)
            require(len(record["items"]) < 200 or previous is not None, "Integration catalog is full")
            source_bytes(journal.store.root, spec)
            generation = 1 if previous is None else previous["generation"] + 1
            row = {"manifest": spec, "generation": generation, "state": "pinned",
                   "manifest_sha256": hash_value(spec), "registered_at": utc_now()}
            record["items"][spec["id"]] = row
        else:
            row = _entry(journal, payload["id"])
            if row["state"] == "revoked":
                return _projection(journal, row)
            row.update(state="revoked", revoked_at=utc_now())
            record["items"][payload["id"]] = row
        replace(_path(journal), record)
        return _projection(journal, row)

    return {"item": journal.store.transact(inspect=apply)[1]}
