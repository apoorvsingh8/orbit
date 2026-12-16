"""Reusable workspace briefs and advisory team roles."""

import json
import re

from . import lifecycle_archive
from .local_updates import regular
from .model import identifier
from .portability import is_link


TEAM_ROLES = [
    {"id": "owner", "responsibilities": "Define the outcome, scope and approvals.", "capabilities": []},
    {"id": "builder", "responsibilities": "Implement the reviewed work and record evidence.", "capabilities": []},
    {"id": "reviewer", "responsibilities": "Evaluate evidence against the acceptance checks independently.",
     "capabilities": []},
]
BUILT_INS = {
    "general": ("General project", "# Project brief\n\n## Goal\n\n## Scope\n\n## Deliverables\n\n## Acceptance checks\n", []),
    "software": ("Software project", "# Software project brief\n\n## User outcome\n\n## Existing behavior\n\n"
                 "## Constraints\n\n## Acceptance tests\n\n## Rollback\n", []),
    "research": ("Research project", "# Research brief\n\n## Question\n\n## Evidence boundaries\n\n"
                 "## Deliverable\n\n## Acceptance checks\n", []),
    "team": ("Team project", "# Team project brief\n\n## Outcome and scope\n\n## Ownership and review\n\n"
             "## Deliverables\n\n## Acceptance checks\n\n## Handoff\n", TEAM_ROLES),
}
MAX_RECORD = 48 * 1024


def template_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value):
        raise ValueError("Use a lowercase portable template ID")
    return lifecycle_archive.member(value + ".json").name


def text(value, limit):
    if not isinstance(value, str) or not value.strip() or "\x00" in value or len(value.encode("utf-8")) > limit:
        raise ValueError("Invalid template text")
    return value


def record(payload):
    if not isinstance(payload, dict) or set(payload) != {"template", "title", "brief", "roles"}:
        raise ValueError("Invalid template fields")
    template_id(payload["template"])
    text(payload["title"], 160)
    text(payload["brief"], 24 * 1024)
    roles = payload["roles"]
    if not isinstance(roles, list) or len(roles) > 16:
        raise ValueError("Invalid template roles")
    role_ids = set()
    for role in roles:
        if not isinstance(role, dict) or set(role) != {"id", "responsibilities", "capabilities"}:
            raise ValueError("Invalid template role fields")
        identifier(role["id"])
        text(role["responsibilities"], 512)
        capabilities = role["capabilities"]
        if role["id"] in role_ids or not isinstance(capabilities, list) or len(capabilities) > 8:
            raise ValueError("Invalid or duplicate role")
        role_ids.add(role["id"])
        for capability in capabilities:
            identifier(capability)
    return payload


def folder(root):
    state = root / ".project-os"
    directory = state / "templates"
    if any(is_link(part) or (part.exists() and not part.is_dir()) for part in (state, directory)):
        raise ValueError("Unsafe template store")
    return directory


def load(root, name):
    filename = template_id(name)
    if name in BUILT_INS:
        title, brief, roles = BUILT_INS[name]
        return {"template": name, "title": title, "brief": brief, "roles": roles}
    path = folder(root) / filename
    item = record(json.loads(regular(path, MAX_RECORD)))
    if item["template"] != name:
        raise ValueError("Template ID differs from its filename")
    return item


def list_templates(root):
    directory = folder(root)
    names = [*BUILT_INS, *(path.stem for path in sorted(directory.glob("*.json")) if path.stem not in BUILT_INS)]
    items = []
    for name in names:
        item = load(root, name)
        items.append({"template": name, "title": item["title"], "role_count": len(item["roles"]),
                      "built_in": name in BUILT_INS})
    return {"templates": names, "items": items}


def save(root, payload):
    item = record(payload)
    name = item["template"]
    if name in BUILT_INS:
        raise ValueError("Built-in templates cannot be replaced")
    directory = folder(root)
    directory.mkdir(mode=0o700, exist_ok=True)
    data = (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(data) > MAX_RECORD:
        raise ValueError("Template exceeds its storage limit")
    try:
        lifecycle_archive.publish(directory / template_id(name), data)
    except FileExistsError:
        if load(root, name) != item:
            raise ValueError("Template already exists with different content") from None
        return {"template": name, "status": "preserved"}
    return {"template": name, "status": "saved"}


def apply(root, frame, item):
    name = item["template"]
    brief = frame / "brief.md"
    data = item["brief"].encode("utf-8")
    result = {"path": brief.relative_to(root).as_posix()}
    try:
        lifecycle_archive.publish(brief, data)
    except FileExistsError:
        result["status"] = "preserved"
        if not item["roles"] or is_link(brief) or not brief.is_file() or brief.stat().st_size != len(data):
            return result
        if regular(brief, len(data)) != data:
            return result
    else:
        result.update(status="created", template=name)
    if item["roles"]:
        role_path = frame / "team-template.json"
        roles = {"schema_version": 1, "template": name, "roles": item["roles"]}
        try:
            lifecycle_archive.publish(role_path, (json.dumps(roles, indent=2) + "\n").encode("utf-8"))
        except FileExistsError:
            result["roles"] = {"status": "preserved"}
        else:
            result["roles"] = {"status": "created", "path": role_path.relative_to(root).as_posix()}
    return result
