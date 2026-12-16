"""Workspace lifecycle commands shared by the CLI and local dashboard."""

from collections import Counter
import json
import os
from pathlib import Path
import shutil
import sys

from workstreams.OS03.project_registry import ProjectRegistry

from . import __version__, lifecycle_archive
from .model import identifier
from .portability import is_link
from .store import Store


TEMPLATES = {
    "general": "# Project brief\n\n## Goal\n\n## Scope\n\n## Deliverables\n\n## Acceptance checks\n",
    "software": "# Software project brief\n\n## User outcome\n\n## Existing behavior\n\n"
                "## Constraints\n\n## Acceptance tests\n\n## Rollback\n",
    "research": "# Research brief\n\n## Question\n\n## Evidence boundaries\n\n"
                "## Deliverable\n\n## Acceptance checks\n",
}
ACTIONS = {
    "lifecycle.diagnostics": (),
    "lifecycle.templates.list": (),
    "lifecycle.templates.apply": ("template",),
    "lifecycle.projects.list": (),
    "lifecycle.projects.select": ("project_id",),
    "lifecycle.backup.create": ("name",),
    "lifecycle.backup.restore": ("name", "destination"),
    "lifecycle.handoff.export": ("name",),
}


def directories(root, *parts):
    target = root
    for part in parts:
        target /= part
        if is_link(target) or (target.exists() and not target.is_dir()):
            raise ValueError("Unsafe lifecycle directory")
        target.mkdir(mode=0o700, exist_ok=True)
    return target


def archived(root, name, suffix):
    identifier(name)
    return directories(root, ".project-os", "lifecycle") / (name + suffix)


def project_summary(root):
    store = Store(root)
    store.prepare(creating=False)
    _, state = store.replay()
    return dict(sorted(Counter(task["status"] for task in state["tasks"].values()).items()))


def handle(root, action, payload):
    """Dispatch a strongly named action to an initialized local workspace."""
    if action not in ACTIONS:
        raise ValueError("Unknown lifecycle action")
    if not isinstance(payload, dict) or set(payload) != set(ACTIONS[action]):
        raise ValueError("Unexpected lifecycle payload fields")
    root = Path(root).resolve(strict=True)
    if action == "lifecycle.diagnostics":
        return {"version": __version__, "platform": sys.platform, "python": sys.version.split()[0],
                "workspace": "initialized", "task_counts": project_summary(root),
                "executables": {name: shutil.which(name) is not None
                                for name in ("codex", "claude", "ollama", "lms")},
                "provider_readiness": "unverified", "foreground_setup": sys.platform.startswith(("darwin", "linux", "win32")),
                "login_monitor": sys.platform == "darwin"}
    if action == "lifecycle.templates.list":
        return {"templates": list(TEMPLATES)}
    if action == "lifecycle.templates.apply":
        template = payload["template"]
        if not isinstance(template, str) or template not in TEMPLATES:
            raise ValueError("Unknown workspace template")
        brief = directories(root, "stages", "01_frame") / "brief.md"
        try:
            lifecycle_archive.publish(brief, TEMPLATES[template].encode("utf-8"))
        except FileExistsError:
            return {"path": "stages/01_frame/brief.md", "status": "preserved"}
        return {"path": "stages/01_frame/brief.md", "status": "created", "template": template}
    if action == "lifecycle.projects.list":
        return {"projects": ProjectRegistry(root).public_projects()}
    if action == "lifecycle.projects.select":
        project_id = payload["project_id"]
        identifier(project_id)
        registry = ProjectRegistry(root)
        registry.select(project_id)
        return next(row for row in registry.public_projects() if row["id"] == project_id)
    if action == "lifecycle.backup.create":
        output = archived(root, payload["name"], ".backup.zip")
        digest = lifecycle_archive.backup(root, output)
        return {"path": output.relative_to(root).as_posix(), "sha256": digest, "private": True}
    if action == "lifecycle.backup.restore":
        identifier(payload["destination"])
        package = archived(root, payload["name"], ".backup.zip")
        target = directories(root, ".project-os", "lifecycle", "restored") / payload["destination"]
        project = lifecycle_archive.restore(package, target)
        return {"path": target.relative_to(root).as_posix(), "project_id": project, "status": "restored"}

    output = archived(root, payload["name"], ".handoff.json")
    summary = {"schema_version": 1, "task_counts": project_summary(root),
               "resume_steps": ["Select the authorized workspace", "Read its AGENTS.md and CONTEXT.md",
                                "Run resume and monitor", "Review unfinished tasks and approval gates"]}
    lifecycle_archive.publish(output, (json.dumps(summary, indent=2) + "\n").encode("utf-8"))
    return {"path": output.relative_to(root).as_posix(), "redacted": True}
