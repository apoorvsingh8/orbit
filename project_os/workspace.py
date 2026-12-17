"""Project-scoped activity and durable organizer preferences."""

from collections import defaultdict
from datetime import timedelta

from workstreams.OS03.project_registry import _identity
from workstreams.OS07.ledger import spec_digest

from . import governance, orchestrator, sessions
from .model import identifier, require, utc_now
from .portability import file_lock, sync_directory
from .service_store import read, replace, safe_path, timestamp
from .store import Store


KINDS = {"orchestrator", "session", "task", "inbox"}
FILTERS = {"all", "active", "attention", "pinned", "snoozed", "settled"}
OPERATIONS = {"pin", "unpin", "snooze", "settle", "reactivate", "rename"}
TITLE_LIMIT = 80
ACTIVE = {"starting", "running", "steering", "cancelling", "active"}
ATTENTION = {"blocked", "held", "uncertain", "unconfirmed", "clarifying", "awaiting_review", "systemError"}
TERMINAL = {"cancelled", "completed", "closed"}
SOURCE_EVENTS = {
    "created", "authorized", "completed", "attention", "question_opened", "receipt_recorded",
    "repair_scheduled", "release_authorized", "release_policy_applied", "replanned", "pause", "resume", "cancel",
    "continuity_waiting", "continuity_ready", "continuity_deferred", "continuity_switched",
}
PROVIDERS = {"codex-subscription", "claude-subscription", "local-tool", "local-quality"}
OBSERVATION_SOURCES = {"codex_desktop", "codex_app_server", "claude_code_hooks"}
HOST_SIGNALS = {"notLoaded", "idle", "systemError", "active", "session_start_observed", "prompt_submitted",
                "stop_observed", "session_ended", "permission_prompt_observed", "idle_prompt_observed"}


def _fields(payload, required=(), optional=()):
    require(isinstance(payload, dict) and set(required) <= payload.keys() <= set(required) | set(optional),
            "Invalid workspace fields")


def _key(anchor, kind, *parts):
    return f"{kind}-{spec_digest([anchor, kind, *parts])[:48]}"


def _time(value):
    try:
        return timestamp(value).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except ValueError:
        return None


def _provider(value):
    return value if value in PROVIDERS else None


def _row(identity, source_id, kind, title, status, *, parent=None, provider=None, at=None,
         freshness="recorded", active=False, attention=False, metadata_only=False):
    return {"id": identity, "source_id": source_id, "kind": kind, "title": title, "status": status,
            "parent_id": parent, "provider": provider, "providers": [provider] if provider else [],
            "activity_at": _time(at), "activity_source": kind, "freshness": freshness,
            "active": active, "attention": attention,
            "metadata_only": metadata_only}


def _event(kind, at, status=None):
    event = {"type": kind, "at": _time(at)}
    if status is not None:
        event["status"] = status
    return event


def _read_source(callback):
    try:
        return callback(), "available"
    except (OSError, ValueError, KeyError, TypeError):
        return None, "unavailable"


def _runs(values, project, anchor, rows, timelines, session_links):
    for run in values:
        if run["project"] != project:
            continue
        source = run["id"]
        identifier(source)
        run_id = _key(anchor, "orchestrator", source)
        state = run["status"]
        run_row = _row(run_id, source, "orchestrator", f"Run {source}", state, at=run["updated_at"],
                       attention=state in ATTENTION or bool(run["attention"]))
        run_row.update(phase=run["phase"], open_action="orchestrator.show")
        rows[run_id] = run_row
        events = run["events"]
        if (run.get("policy") or {}).get("continuity"):
            switched = any(item.get("continuity") for item in run["receipts"] if item["type"] == "session")
            run_row["continuity_status"] = "waiting" if run.get("continuity_wait") else "switched" if switched else "enabled"
        timelines[run_id] = [_event(event["kind"], event["at"]) for event in events[-60:]
                             if event["kind"] in SOURCE_EVENTS]
        event_times = {event["reference"]: event["at"] for event in events
                       if event["kind"] == "receipt_recorded" and event["receipt_type"] in {"session", "candidate"}}
        question_times = {event["question"]: event["at"] for event in events if event["kind"] == "question_opened"}
        _run_children(anchor, run, run_row, rows, timelines, session_links, event_times, question_times)


def _run_children(anchor, run, run_row, rows, timelines, session_links, event_times, question_times):
    run_id, source = run_row["id"], run_row["source_id"]
    tasks = {}
    for task in run["tasks"].values():
        task_source = task["id"]
        identifier(task_source)
        identity = _key(anchor, "task", source, task_source)
        tasks[task_source] = identity
        provider = _provider((task.get("route") or {}).get("provider"))
        row = _row(identity, task_source, "task", f"Task {task_source}", task["status"], parent=run_id,
                   provider=provider, attention=task["status"] in ATTENTION)
        row.update(role=task["role"], run_id=source)
        rows[identity] = row
        if task.get("session"):
            session_links[task["session"]].add(identity)

    if run.get("planner_session"):
        session_links[run["planner_session"]].add(run_id)
    for receipt in run["receipts"]:
        if receipt["type"] not in {"session", "candidate"}:
            continue
        task = receipt.get("task")
        if task is not None and task not in tasks:
            continue
        parent = tasks[task] if task is not None else run_id
        session_id = receipt.get("session") if receipt["type"] == "candidate" else receipt["id"]
        if session_id:
            session_links[session_id].add(parent)
        if task is not None:
            kind = "candidate_recorded" if receipt["type"] == "candidate" else "session_started"
            timeline = timelines.setdefault(parent, [])
            timeline.append(_event(kind, event_times.get(receipt["id"])))
            rows[parent]["activity_at"] = timeline[-1]["at"]
    for question in run["questions"]:
        identity = _key(anchor, "inbox", source, question["id"])
        row = _row(identity, question["id"], "inbox", "Workflow question", question["status"],
                   parent=run_id, at=question_times.get(question["id"]), attention=question["status"] == "open")
        row.update(inbox_kind="workflow_question", run_id=source, open_action="orchestrator.show")
        rows[identity] = row
        timelines[identity] = [_event("question_opened", row["activity_at"], question["status"])]


def _session_rows(anchor, values, rows, timelines, session_links):
    session_ids = {}
    for source in values:
        alias = source["id"]
        identifier(alias)
        identity = _key(anchor, "session", alias)
        session_ids[alias] = identity
        parents = session_links.get(alias, ())
        parent = next(iter(parents)) if len(parents) == 1 else None
        imported = source["source"] == "adopted"
        status = source["status"]
        provider = _provider(source["provider"])
        observed = _time(source.get("observed_at"))
        freshness = source.get("freshness", "unknown")
        fresh = freshness in {"fresh", "current"} and observed is not None
        host = source.get("host_status")
        host = host if host in HOST_SIGNALS else "unknown"
        row = _row(identity, alias, "session", f"Session {alias}", status, parent=parent, provider=provider,
                   at=observed if imported else source["updated_at"], freshness=freshness,
                   active=fresh and (host == "active" if imported else status in ACTIVE),
                   attention=(fresh and source.get("host_attention") is True) if imported else status in ATTENTION,
                   metadata_only=imported)
        if source.get("session_type"):
            row["session_type"] = source["session_type"]
        observation_source = source.get("observation_source")
        if imported:
            row["activity_source"] = observation_source if observation_source in OBSERVATION_SOURCES else None
        else:
            row["activity_source"] = "native_session"
        row.update(observed_at=observed, host_status=host if imported else None, open_action="sessions.status")
        if imported:
            row["capabilities"] = ["observe"]
            timelines[identity] = [_event("host_observation", observed, host)] if observed else []
        else:
            row["capabilities"] = list(source.get("capabilities", ())) if fresh else []
            timelines[identity] = [_event("native_state", row["activity_at"], status)]
            turns = source.get("turns", [])[-12:]
            timelines[identity].extend(_event("native_turn", turn.get("updated_at"), turn["status"]) for turn in turns)
            if turns and turns[-1]["status"] in ATTENTION:
                row["attention"] = True
        rows[identity] = row
    return session_ids


def _inbox(anchor, inbox, rows, timelines, session_ids):
    for grant in inbox["approvals"]:
        identity = _key(anchor, "inbox", "approval", grant["id"])
        scope = grant["scope"]
        target = scope.get("target", "")
        parent = None
        if scope.get("tool") == "session-turn" and target.startswith("sessions/"):
            parent = session_ids.get(target.removeprefix("sessions/"))
        at = grant.get("revoked_at") or grant.get("approved_at") or grant.get("requested_at")
        row = _row(identity, grant["id"], "inbox", "Approval request", grant["status"], parent=parent,
                   provider=_provider(scope.get("provider")), at=at, attention=grant["status"] == "pending")
        row.update(inbox_kind="approval", open_action="governance.inbox")
        rows[identity] = row
        timelines[identity] = [_event("approval_state", at, grant["status"])]
    for question in inbox["questions"]:
        identity = _key(anchor, "inbox", "question", question["id"])
        pending = question["answer"] is None
        at = question.get("answered_at") or question.get("asked_at")
        row = _row(identity, question["id"], "inbox", "Operator question", "open" if pending else "answered",
                   at=at, attention=pending)
        row.update(inbox_kind="question", open_action="governance.inbox")
        rows[identity] = row
        timelines[identity] = [_event("question_state", at, row["status"])]


def _snapshot(store, project, anchor):
    rows, timelines, session_ids = {}, {}, {}
    session_links = defaultdict(set)
    runs, runs_status = _read_source(lambda: orchestrator.list_runs(store))
    if runs:
        _runs(runs, project, anchor, rows, timelines, session_links)
    native, sessions_status = _read_source(lambda: sessions.handle(store.root, "sessions.list", {}))
    if native:
        session_ids = _session_rows(anchor, native["items"], rows, timelines, session_links)
    inbox, inbox_status = _read_source(lambda: governance.handle(store.root, "governance.inbox", {}))
    if inbox:
        _inbox(anchor, inbox, rows, timelines, session_ids)
    children = defaultdict(list)
    for row in rows.values():
        children[row["parent_id"]].append(row["id"])
    for row in rows.values():
        row["child_count"] = len(children[row["id"]])
    # Only source activity rolls up. Inbox state and organizer preferences cannot mark a worker active.
    for row in sorted(rows.values(), key=lambda item: {"session": 0, "task": 1}.get(item["kind"], 2)):
        parent = rows.get(row["parent_id"])
        if not parent:
            continue
        parent["attention"] = parent["attention"] or row["attention"]
        parent["providers"] = sorted(set(parent["providers"]) | set(row["providers"]))
        if row["kind"] in {"task", "session"} and parent["kind"] in {"task", "orchestrator"}:
            parent["active"] = parent["active"] or (row["active"] and parent["status"] not in TERMINAL)
            if (row["activity_at"] or "") > (parent["activity_at"] or ""):
                parent.update(activity_at=row["activity_at"], activity_source=row["activity_source"])
    return rows, timelines, children, {"orchestrator": runs_status, "sessions": sessions_status, "inbox": inbox_status}


def _organizer_path(store):
    return safe_path(store.directory / "workspace-organizer.json")


def _organizer(path, anchor):
    state = read(path, {"schema_version": 1, "workspace": anchor, "preferences": {}})
    require(isinstance(state, dict) and state.get("schema_version") == 1 and state.get("workspace") == anchor
            and isinstance(state.get("preferences"), dict), "Workspace organizer identity differs")
    return state


def _decorate(row, preferences, now):
    saved = preferences.get(row["id"], {})
    until = saved.get("snoozed_until")
    custom_title = saved.get("title")
    return {**row, "title": custom_title or row["title"], "custom_title": custom_title,
            "pinned": saved.get("pinned", False),
            "snoozed_until": until if until and timestamp(until) > now else None,
            "settled": saved.get("settled", False), "revision": saved.get("revision", 0)}


def _order(rows):
    # Stable ID tie-breaker, newest activity first, with pins before the remaining rows.
    return sorted(sorted(rows, key=lambda row: row["id"]),
                  key=lambda row: (row["pinned"], row["activity_at"] or ""), reverse=True)


def _list(project, as_of, sources, rows, payload):
    _fields(payload, optional=("kind", "status", "provider", "filter", "query", "include_children", "limit", "offset"))
    kind, status, provider = (payload.get(key) for key in ("kind", "status", "provider"))
    mode, query = payload.get("filter", "all"), payload.get("query", "")
    limit, offset = payload.get("limit", 50), payload.get("offset", 0)
    include_children = payload.get("include_children", True)
    for key in ("kind", "status", "provider"):
        if key in payload:
            identifier(payload[key])
    require(kind is None or kind in KINDS, "Unknown workspace kind")
    require(isinstance(mode, str) and mode in FILTERS, "Unknown workspace filter")
    require(isinstance(query, str) and len(query) <= 120 and (not query or query.isprintable()), "Invalid workspace query")
    require(type(include_children) is bool and type(limit) is int and 1 <= limit <= 100
            and type(offset) is int and offset >= 0, "Invalid workspace pagination")
    matching = []
    terms = query.casefold().split()
    for row in rows:
        visible = not row["settled"] and row["snoozed_until"] is None
        filters = {"all": True, "active": visible, "attention": visible and row["attention"],
                   "snoozed": row["snoozed_until"] is not None, "settled": row["settled"], "pinned": row["pinned"]}
        if ((kind is not None and row["kind"] != kind) or (status is not None and row["status"] != status)
                or (provider is not None and provider not in row["providers"])
                or (not include_children and row["parent_id"]) or not filters[mode]):
            continue
        haystack = " ".join([row["title"], row["source_id"], row["kind"], row["status"], *row["providers"]]).casefold()
        if all(term in haystack for term in terms):
            matching.append(row)
    ordered = _order(matching)
    return {"items": ordered[offset:offset + limit], "next_offset": offset + limit if offset + limit < len(ordered) else None,
            "project_id": project, "as_of": as_of, "sources": sources}


def _update(store, anchor, row, payload, now):
    _fields(payload, ("id", "operation"), ("expected_revision", "until", "title"))
    operation = payload["operation"]
    require(isinstance(operation, str) and operation in OPERATIONS, "Unknown workspace operation")
    require(("until" in payload) == (operation == "snooze"), "Snooze needs an explicit UTC end time")
    require(("title" in payload) == (operation == "rename"), "Rename needs a title or an explicit null reset")
    title = payload.get("title")
    if title is not None:
        require(isinstance(title, str) and title.isprintable() and 1 <= len(title.strip()) <= TITLE_LIMIT,
                "Display title must contain 1–80 printable characters")
        title = title.strip()
    if operation == "snooze":
        until = timestamp(payload["until"])
        require(now < until <= now + timedelta(days=365), "Snooze must expire within one year")
    path = _organizer_path(store)
    with file_lock(safe_path(path.with_suffix(".lock"))):
        state = _organizer(path, anchor)
        preferences = state["preferences"]
        previous = preferences.get(row["id"], {"pinned": False, "snoozed_until": None, "settled": False, "revision": 0})
        if "expected_revision" in payload:
            require(type(payload["expected_revision"]) is int and previous["revision"] == payload["expected_revision"],
                    "Workspace organizer revision changed")
        selected = dict(previous)
        if operation in {"pin", "unpin"}:
            selected["pinned"] = operation == "pin"
        elif operation == "snooze":
            selected.update(snoozed_until=payload["until"], settled=False)
        elif operation == "rename":
            if title is None:
                selected.pop("title", None)
            else:
                selected["title"] = title
        else:
            selected.update(snoozed_until=None, settled=operation == "settle")
        if selected != previous:
            selected["revision"] += 1
            preferences[row["id"]] = selected
            replace(path, state)
            sync_directory(path.parent)
        return {"thread": _decorate(row, preferences, now)}


def handle(root, action, payload):
    """Read or organize activity inside the selected initialized project."""
    require(isinstance(action, str) and action in {"workspace.list", "workspace.show", "workspace.update"},
            "Unknown workspace action")
    store = Store(root)
    store.prepare(creating=False)
    project = store.replay()[1]["project"]["id"]
    anchor = spec_digest(_identity(store.root, project))
    as_of = utc_now()
    now = timestamp(as_of)
    rows, timelines, children, sources = _snapshot(store, project, anchor)
    if action == "workspace.update":
        _fields(payload, ("id", "operation"), ("expected_revision", "until", "title"))
        identifier(payload["id"])
        require(payload["id"] in rows, "Unknown workspace thread")
        return _update(store, anchor, rows[payload["id"]], payload, now)
    preferences = _organizer(_organizer_path(store), anchor)["preferences"]
    visible = {identity: _decorate(row, preferences, now) for identity, row in rows.items()}
    if action == "workspace.list":
        return _list(project, as_of, sources, visible.values(), payload)
    _fields(payload, ("id",))
    identity = payload["id"]
    identifier(identity)
    require(identity in visible, "Unknown workspace thread")
    thread = visible[identity]
    return {"thread": thread, "parent": visible.get(thread["parent_id"]),
            "children": _order(visible[key] for key in children[identity]),
            "timeline": timelines.get(identity, [])[-24:], "project_id": project, "as_of": as_of}
