"""Workspace lifecycle commands shared by the CLI and local dashboard."""

from collections import Counter
import json
import os
from pathlib import Path
import shutil
import sys

from workstreams.OS03.project_registry import ProjectRegistry

from . import __version__, lifecycle_archive, lifecycle_templates, plan_settings
from .model import identifier
from .portability import is_link
from .store import Store


ACTIONS = {
    "lifecycle.diagnostics": (),
    "lifecycle.onboarding.status": (),
    "lifecycle.templates.list": (),
    "lifecycle.templates.show": ("template",),
    "lifecycle.templates.save": ("template", "title", "brief", "roles"),
    "lifecycle.templates.apply": ("template",),
    "lifecycle.projects.list": (),
    "lifecycle.projects.select": ("project_id",),
    "lifecycle.backup.create": ("name",),
    "lifecycle.backup.restore": ("name", "destination"),
    "lifecycle.handoff.export": ("name",),
}
FIRST_WORKFLOW = {"draft_action": "planning.draft", "guide": "docs/first-workflow.md",
                  "execution_authority": "separate_approval_required"}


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


def onboarding_status(root):
    store = Store(root)
    store.prepare(creating=False)
    project = store.replay()[1]["project"]
    if project is None:
        raise ValueError("Workspace is not initialized")
    routing = store.root / "PROJECT-OS.md"
    return {"project_id": project["id"], "settings": plan_settings.public(store.root),
            "routing": "PROJECT-OS.md" if not is_link(routing) and routing.is_file() else None,
            "platform": {"foreground_dashboard": True, "managed_dashboard": os.name == "posix",
                         "isolated_execution": os.name == "posix", "login_monitor": sys.platform == "darwin"},
            "first_workflow": dict(FIRST_WORKFLOW)}


def handle(root, action, payload):
    """Dispatch a strongly named action to an initialized local workspace."""
    if action.startswith("lifecycle.guide."):
        from .onboarding_guide import handle as guide

        return guide(root, action, payload)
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
    if action == "lifecycle.onboarding.status":
        return onboarding_status(root)
    if action == "lifecycle.templates.list":
        return lifecycle_templates.list_templates(root)
    if action == "lifecycle.templates.show":
        return lifecycle_templates.load(root, payload["template"])
    if action == "lifecycle.templates.save":
        return lifecycle_templates.save(root, payload)
    if action == "lifecycle.templates.apply":
        item = lifecycle_templates.load(root, payload["template"])
        return lifecycle_templates.apply(root, directories(root, "stages", "01_frame"), item)
    if action == "lifecycle.projects.list":
        projects = ProjectRegistry(root).public_projects()
        return {"projects": projects, "items": projects}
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
