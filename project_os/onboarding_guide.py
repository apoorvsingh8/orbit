"""Durable, project-scoped setup guidance. This path only creates goal drafts."""

from secrets import token_hex

from . import onboard_workspace, orchestrator, plan_settings
from .model import require
from .portability import file_lock, sync_directory
from .service_store import read, replace, safe_path
from .store import Store


HREF = "#onboarding"
STEPS = ("project", "tools", "check", "goal", "finish")
FIELDS = {"operation", "revision", "plans", "preferred_worker", "goal", "walkthrough"}


def _context(root):
    store = Store(root)
    store.prepare(creating=False)
    _, ledger = store.replay()
    require(ledger["project"] is not None, "Choose an initialized project")
    return store, ledger, safe_path(store.directory / "onboarding-guide.json")


def _load(path, settings):
    default = {"schema_version": 1, "revision": 0, "step": "project", "status": "new",
               "plans": settings["plans"], "preferred_worker": settings["preferred_worker"],
               "walkthrough": False, "goal": None, "goal_id": None, "baseline": settings}
    record = read(path, default)
    require(isinstance(record, dict) and record.get("schema_version") == 1 and record.get("step") in STEPS
            and set(default) <= record.keys(), "Invalid guide checkpoint")
    return record


def _public(root, ledger, record):
    settings = plan_settings.public(root)
    routes = settings["routes"]
    return {"schema_version": 1, "project_id": ledger["project"]["id"],
            "recommended": record["status"] in {"in_progress", "finishing"} or
                (record["status"] == "new" and not ledger["tasks"] and
                 not any(orchestrator.directory(Store(root)).glob("*.json")) and settings["plans"] == ["none"]),
            **{name: record[name] for name in ("revision", "status", "step", "plans", "preferred_worker",
                                               "walkthrough", "goal", "goal_id")},
            "capabilities": routes, "skills": record.get("skills", {}), "settings_changed": _preferences(settings) != record["baseline"],
            "links": {"guide": HREF, "workspace": "#workspace", "settings": "#settings",
                      "approval": "#inbox", "goal": f'#orchestrator/{record["goal_id"]}' if record["goal_id"] else None}}


def _preferences(settings):
    return {key: settings[key] for key in ("schema_version", "plans", "preferred_worker")}


def status(root):
    store, ledger, path = _context(root)
    return _public(store.root, ledger, _load(path, plan_settings.load(store.root)))


def _persist(path, row):
    replace(path, row)
    sync_directory(path.parent)


def _finish(root, path, row):
    # A retry observes the same persisted identity even if setup was interrupted.
    if not row.get("preferences_applied"):
        saved = plan_settings.save(root, plans=row["plans"], preferred_worker=row["preferred_worker"],
                                   expected=row["baseline"])
        row.update(preferences_applied=True, baseline=_preferences(saved))
        _persist(path, row)
    if not row.get("skills_checked"):
        outcomes = onboard_workspace.install_project_skills(root, plans=row["plans"])
        row.update(skills={key: result["status"] for key, result in outcomes.items()}, skills_checked=True)
        _persist(path, row)
    if row["goal_id"]:
        identity = row["goal_id"]
        store = Store(root)
        previous = read(orchestrator.record_path(store, identity), None)
        if previous is None:
            orchestrator.handle(root, "orchestrator.plan", {"id": identity, "goal": row["goal"],
                                                           "repository_id": "root"})
        else:
            require(previous["project"] == orchestrator.project_id(store) and previous["goal"] == row["goal"],
                    "The existing draft differs from this setup")
    row.update(status="completed", step="finish", revision=row["revision"] + 1)
    row.pop("preferences_applied", None)
    row.pop("skills_checked", None)
    _persist(path, row)


def _edit_step(row, request, fields):
    if row["step"] == "tools":
        require(fields <= {"plans", "preferred_worker"}, "Review the chosen coding tools")
        if fields:
            require("plans" in fields, "Review the chosen coding tools")
            preferences = plan_settings._preferences(request["plans"], request.get("preferred_worker"))
            row.update(plans=preferences["plans"], preferred_worker=preferences["preferred_worker"])
    elif row["step"] == "goal":
        require(fields <= {"goal", "walkthrough"}, "Review the optional first goal")
        if "walkthrough" in fields:
            require(type(request["walkthrough"]) is bool, "Invalid walkthrough choice")
            row["walkthrough"] = request["walkthrough"]
        if "goal" in fields:
            goal = request["goal"]
            require(goal is None or isinstance(goal, str) and 0 < len(goal.encode("utf-8")) <= 1600
                    and goal.strip() and "\x00" not in goal, "Enter a goal of up to 1,600 UTF-8 bytes")
            goal = goal.strip() if goal else None
            require(row["goal_id"] is None or row["goal"] == goal, "Edit an existing goal in Orchestrator")
            row["goal"] = goal
    else:
        require(not fields, "Unexpected setup fields")


def update(root, request):
    require(isinstance(request, dict) and {"operation", "revision"} <= request.keys() <= FIELDS,
            "Unexpected guide input")
    operation, revision = request["operation"], request["revision"]
    require(operation in {"next", "back", "skip", "reopen"} and type(revision) is int and revision >= 0,
            "Invalid guide operation")
    need = request.keys() - {"operation", "revision"}
    store, ledger, path = _context(root)
    with file_lock(safe_path(path.with_suffix(".lock"))):
        settings = plan_settings.load(store.root)
        row = _load(path, settings)
        require(row["revision"] == revision, "The guide changed. Reload it before continuing")
        if row["status"] == "finishing":
            require(operation == "next" and not need, "Resume the recorded finish")
            _finish(store.root, path, row)
            return _public(store.root, ledger, row)

        if operation == "reopen":
            require(not need and row["status"] in {"completed", "skipped", "in_progress"},
                    "There is no setup to reopen")
            if row["status"] == "completed" or row["baseline"] != settings:
                row.update(step="tools", plans=settings["plans"], preferred_worker=settings["preferred_worker"])
            row.update(status="in_progress", baseline=settings)
        elif operation == "skip":
            require(not need and row["status"] in {"new", "in_progress"}, "This setup cannot be skipped")
            row["status"] = "skipped"
        elif operation == "back":
            require(row["status"] == "in_progress" and row["step"] in STEPS[1:-1],
                    "This step has no previous step")
            _edit_step(row, request, need)
            row["step"] = STEPS[STEPS.index(row["step"]) - 1]
        else:
            require(row["status"] in {"new", "in_progress"}, "Reopen setup before editing it")
            step = row["step"]
            row["status"] = "in_progress"
            _edit_step(row, request, need)
            if step == "goal":
                require(settings == row["baseline"], "Saved plans changed. Reopen setup to review them")
                if row["goal"] and not row["goal_id"]:
                    row["goal_id"] = "onboarding-" + token_hex(12)
                row.update(status="finishing", revision=revision + 1)
                _persist(path, row)
                _finish(store.root, path, row)
                return _public(store.root, ledger, row)
            row["step"] = STEPS[STEPS.index(step) + 1]
        row["revision"] += 1
        _persist(path, row)
        return _public(store.root, ledger, row)


def handle(root, action, payload):
    if action == "lifecycle.guide.status":
        require(payload == {}, "Unexpected guide query")
        return status(root)
    require(action == "lifecycle.guide.update", "Unknown guide action")
    return update(root, payload)
