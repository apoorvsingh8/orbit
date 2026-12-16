"""Workspace plan preferences and local executable discovery for onboarding."""

from contextlib import ExitStack
import os
import shutil
import stat

from .portability import WINDOWS, file_lock, is_link, sync_directory
from .model import require
from .providers import CLAUDE_SUBSCRIPTION, CODEX_SUBSCRIPTION
from .service_store import read, replace, safe_path
from .store import Store


_SCHEMA_VERSION = 1
_PLAN_ROUTES = {
    "codex": ("subscription", ((CODEX_SUBSCRIPTION, "codex", "codex", ("allow_subscription",)),)),
    "claude": ("subscription", ((CLAUDE_SUBSCRIPTION, "claude", "claude", (
        "allow_subscription", "claude_usage_credits_disabled",
    )),)),
    "local": ("local", (("ollama", "codex", "ollama", ()), ("lmstudio", "codex", "lms", ()))),
    "manual": ("manual", ()),
    "none": ("none", ()),
}
PLANS = tuple(_PLAN_ROUTES)
_SKILL_HOST_DIRS = {"codex": ".agents", "claude": ".claude"}


def _preferences(plans, preferred_worker):
    require(isinstance(plans, (list, tuple)) and plans, "Select at least one plan")
    require(all(isinstance(plan, str) and plan in _PLAN_ROUTES for plan in plans),
            "Unsupported plan selection")
    require(len(set(plans)) == len(plans), "Plan selections must be unique")
    require("none" not in plans or len(plans) == 1, "Choose none by itself")
    require(preferred_worker != "none", "None cannot be a preferred worker")
    require(preferred_worker is None or (
        isinstance(preferred_worker, str) and preferred_worker in plans
    ), "Preferred worker must be a selected plan")
    return {"schema_version": _SCHEMA_VERSION, "plans": list(plans),
            "preferred_worker": preferred_worker}


def _load(path):
    default = _preferences(["none"], None)
    if path.exists():
        require(path.is_file(), "Plan settings must be a regular file")
    record = read(path, default)
    require(isinstance(record, dict) and set(record) == set(default)
            and type(record["schema_version"]) is int
            and record["schema_version"] == _SCHEMA_VERSION,
            "Invalid plan settings record")
    return _preferences(record["plans"], record["preferred_worker"])


def _settings_path(store):
    store.prepare(creating=False)
    return safe_path(store.directory / "plan-settings.json")


def load(root):
    """Return saved preferences from the workspace, defaulting to none."""
    return _load(_settings_path(Store(root)))


def _skill_status(root, plan):
    if WINDOWS:
        entry = root
        for part in (_SKILL_HOST_DIRS[plan], "skills", "project-orchestrator", "SKILL.md"):
            entry /= part
            if is_link(entry):
                return "unknown"
            if not entry.exists():
                return "missing"
        return "present" if entry.is_file() else "unknown"
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        with ExitStack() as opened:
            directory = os.open(root, flags)
            opened.callback(os.close, directory)
            for part in (_SKILL_HOST_DIRS[plan], "skills", "project-orchestrator"):
                directory = os.open(part, flags, dir_fd=directory)
                opened.callback(os.close, directory)
            entry = os.stat("SKILL.md", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unknown"
    return "present" if stat.S_ISREG(entry.st_mode) else "unknown"


def _public(settings, root):
    routes = []
    for plan, (kind, backends) in _PLAN_ROUTES.items():
        workers = []
        for provider, agent_provider, executable, required_settings in backends:
            workers.append({
                "provider": provider,
                "agent_provider": agent_provider,
                "executable": executable,
                "installation": "detected" if shutil.which(executable) else "not_detected",
                "readiness": "unverified",
                "required_settings": list(required_settings),
            })
        route = {"plan": plan, "kind": kind, "selected": plan in settings["plans"],
                 "preferred": plan == settings["preferred_worker"], "workers": workers}
        if plan in _SKILL_HOST_DIRS:
            route["skill_status"] = _skill_status(root, plan)
        routes.append(route)
    return {**settings, "routes": routes}


def public(root):
    """Return preferences and executable presence without invoking a provider."""
    store = Store(root)
    return _public(_load(_settings_path(store)), store.root)


def save(root, *, plans, preferred_worker=None, expected=None):
    """Atomically replace the complete preference selection for a workspace."""
    store = Store(root)
    path = _settings_path(store)
    _, state = store.replay()
    require(state["project"] is not None, "Workspace is incomplete")
    with file_lock(safe_path(path.with_suffix(".lock"))):
        previous = _load(path)
        if plans is None:
            plans = previous["plans"]
            if preferred_worker is None:
                preferred_worker = previous["preferred_worker"]
        elif isinstance(plans, str):
            plans = [plan.strip() for plan in plans.split(",")]
        settings = _preferences(plans, preferred_worker)
        require(expected is None or previous == expected or previous == settings, "Saved coding plans changed")
        if not path.exists() or settings != previous:
            replace(path, settings)
            sync_directory(path.parent)
    return _public(settings, store.root)
