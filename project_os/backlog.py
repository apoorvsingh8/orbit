"""Agent-first long-horizon backlog: ``orbit backlog plan|status|start|pause|resume``.

``plan`` validates a whole batch (shape, duplicates, missing dependencies, cycles, conflicts) before any
write, then records each task as a real ledger task carrying ``milestone``, ``role`` and ``acceptance``.
Briefs stay in the private plan and worker queue. They are never printed, never put
in ledger events and never returned by ``status``. Batches are idempotent (same task and digest is a
duplicate; a different definition for a known ID rejects the whole batch), so long plans are submitted in
batches of up to ``MAX_BATCH`` and interrupted calls are safe to retry.

``start`` is the only approval step: it hands approved, still-pending tasks to ``team_queue`` (all of
them up front, dependents included, so dispatch is automatic once dependencies are completed in the
ledger) and arms the queue. Workers still go through ``team.preview``/``team.launch`` with workspace
route authorization. Nothing here completes a task, accepts a candidate or bypasses a dependency.
"""
from hashlib import sha256
import json
import sys

from . import team, team_policy, team_queue
from .model import identifier, overlap, relative_path, require
from .portability import file_lock
from .service_store import read, replace, safe_path
from .store import Store

MAX_BATCH = 64
MAX_TASKS = team_queue.MAX_ITEMS
FIELDS = {"id", "title", "brief", "role", "scopes", "dependencies", "milestone", "acceptance"}
REQUIRED = {"id", "title", "brief"}


def _directory(root):
    store = Store(root)
    store.prepare(creating=False)
    path = safe_path(store.directory / "backlog")
    path.mkdir(mode=0o700, exist_ok=True)
    return path


RECORD_KEYS = {"id", "title", "role", "scopes", "dependencies", "milestone", "acceptance", "brief", "digest"}


def _plan(root):
    stored = read(_directory(root) / "plan.json", {"schema_version": 1, "tasks": {}})
    tasks = stored.get("tasks") if isinstance(stored, dict) else None
    require(isinstance(tasks, dict) and stored.get("schema_version") == 1 and all(
        isinstance(k, str) and isinstance(r, dict) and RECORD_KEYS == set(r) and r["id"] == k
        and all(isinstance(r[f], str) for f in RECORD_KEYS - {"dependencies", "scopes"})
        and all(isinstance(r[f], list) and all(isinstance(x, str) for x in r[f])
                for f in ("dependencies", "scopes"))
        for k, r in tasks.items()), "Backlog plan file is malformed; restore it before continuing")
    # Canonical JSON sorts object keys. Retain submission order across batches and process restarts.
    order = stored.get("order", list(tasks))
    require(isinstance(order, list) and all(isinstance(k, str) for k in order)
            and len(order) == len(tasks) and set(order) == set(tasks), "Malformed backlog order")
    stored["tasks"] = {k: tasks[k] for k in order}
    return stored


def _integrity(record, task):
    """Fail-closed check that the private plan record and the ledger task are unchanged since `plan`."""
    spec = {k: record[k] for k in RECORD_KEYS - {"digest"}}
    if _digest(spec) != record["digest"]:
        return "brief_changed"
    if task is None:
        return "ledger_missing"
    return "ok" if _ledger_matches(task, record) else "ledger_mismatch"


def _text(value, name, limit, required=False):
    require(isinstance(value, str) and "\0" not in value and len(value) <= limit
            and (value.strip() or not required), f"Task {name} must be text up to {limit} characters")
    return value.strip()


def _strings(value, name):
    require(isinstance(value, list) and len(value) <= 64 and all(isinstance(v, str) for v in value),
            f"Task {name} must be a list of up to 64 strings")
    return value


def _digest(spec):
    return sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:32]


def _normalize(store, raw):
    require(isinstance(raw, dict) and REQUIRED <= set(raw) and set(raw) <= FIELDS,
            "Each task needs id, title and brief; allowed keys: " + ", ".join(sorted(FIELDS)))
    identifier(raw["id"])
    team_queue._brief(raw["brief"])
    title = _text(raw["title"], "title", 200, True)
    role = raw["role"] if "role" in raw else team.role_for(raw, raw["brief"])
    require(isinstance(role, str) and role in team.SPECIALTIES, f"Task {raw['id']!r} has an unknown role")
    scopes = sorted({store.workspace_path(relative_path(s)).relative_to(store.root).as_posix()
                     for s in _strings(raw.get("scopes", []), "scopes")})
    deps = _strings(raw.get("dependencies", []), "dependencies")
    for dep in deps:
        identifier(dep)
    require(len(set(deps)) == len(deps) and raw["id"] not in deps, f"Task {raw['id']!r} has invalid dependencies")
    spec = {"id": raw["id"], "title": title, "role": role, "scopes": scopes,
            "dependencies": sorted(deps), "milestone": _text(raw.get("milestone", ""), "milestone", 120),
            "acceptance": _text(raw.get("acceptance", ""), "acceptance", 4000)}
    return {**spec, "brief": raw["brief"], "digest": _digest({**spec, "brief": raw["brief"]})}


def _order(records, keys):
    """Dependencies first, ties broken by plan order (never set order). Raises on a cycle among ``keys``."""
    pending, order = [k for k in records if k in keys], []
    done = set()
    while pending:
        step = [k for k in pending if all(d in done or d not in keys for d in records[k]["dependencies"])]
        require(step, "Dependency cycle among: " + ", ".join(sorted(pending)[:10]))
        order.extend(step)
        done.update(step)
        pending = [k for k in pending if k not in done]
    return order


def _ledger_matches(task, record):
    return (task["id"] == record["id"] and task["capabilities"] == []
            and task["title"] == record["title"] and sorted(task["dependencies"]) == record["dependencies"]
            and sorted(task["scopes"]) == record["scopes"] and task.get("role") == record["role"]
            and task.get("milestone") == record["milestone"] and task.get("acceptance") == record["acceptance"])


def plan(root, request):
    require(isinstance(request, dict) and set(request) == {"tasks"}, 'Provide {"tasks": [...]}')
    batch = request["tasks"]
    require(isinstance(batch, list) and 1 <= len(batch) <= MAX_BATCH,
            f"Supply 1 to {MAX_BATCH} tasks per batch; submit long plans in several batches")
    store = Store(root)
    incoming = [_normalize(store, raw) for raw in batch]
    ids = [r["id"] for r in incoming]
    require(len(set(ids)) == len(ids), "Duplicate task IDs in batch")
    with file_lock(_directory(root) / "backlog.lock"):
        stored = _plan(root)
        state, _ = store.transact()
        known, ledger = stored["tasks"], state["tasks"]
        added, duplicate = [], []
        for record in incoming:
            current = known.get(record["id"])
            if current is not None:
                require(current["digest"] == record["digest"],
                        f"Task {record['id']!r} already planned with a different definition")
                duplicate.append(record["id"])
            else:
                require(record["id"] not in ledger, f"Task {record['id']!r} already exists outside the backlog")
                added.append(record["id"])
        require(len(known) + len(added) <= MAX_TASKS, f"Backlog is limited to {MAX_TASKS} tasks")
        merged = {**known, **{r["id"]: r for r in incoming}}
        for record in incoming:
            missing = [d for d in record["dependencies"] if d not in merged and d not in ledger]
            require(not missing, f"Task {record['id']!r} has missing dependencies: {', '.join(missing)}")
        for key, record in known.items():
            require(_integrity(record, ledger.get(key)) in ("ok", "ledger_missing"),
                    f"Backlog integrity check failed for {key!r}")
        unledgered = [k for k in merged if k not in ledger]  # includes repairs after an interrupted retry
        order = _order(merged, set(unledgered))
        # Write the private plan first; ledger writes below are idempotent and repaired on retry.
        if added:
            stored.update(tasks=merged, order=list(merged))
            replace(_directory(root) / "plan.json", stored)
        created = []
        for key in order:
            record = merged[key]
            store.transact(lambda _, r=record: ("task.added", {
                "id": r["id"], "title": r["title"], "dependencies": r["dependencies"], "scopes": r["scopes"],
                "capabilities": [], "milestone": r["milestone"], "role": r["role"],
                "acceptance": r["acceptance"]}))
            created.append(key)
    return {"schema_version": 1, "added": added, "duplicate": duplicate, "ledger_written": created,
            "total": len(stored["tasks"]), "next": "Review with `orbit backlog status`, then `orbit backlog start`"}


def _phase(row, paused):
    if row["integrity"] != "ok":
        return "invalid", "Restore the plan or retry the original batch for missing ledger entries."
    if row["ledger"] == "completed":
        return "done", "No action needed."
    if row["turn"] == "completed" or row["queue"] == "completed":
        return "review", "Review the candidate and record accepted evidence before completing the task."
    if row["turn"] == "uncertain":
        return "uncertain", "Inspect the session before retrying."
    if row["turn"] and row["turn"] not in team_queue.LIVE_TURNS:
        return "failed", "Inspect the ended session before retrying."
    if row["runtime"] == "running" and row["turn"] == "dispatching":
        return "running", "Monitor the active worker session."
    if row["turn"] in team_queue.LIVE_TURNS or row["queue"] in ("dispatching", "dispatched"):
        return row["turn"] or row["queue"], "Monitor the worker session for a result."
    if row["queue"] == "failed":
        return "failed", "Inspect the failed turn or launch before retrying."
    if row["ledger"] == "assigned":
        return "assigned", "Check the current claim and evidence."
    if row["waiting_on"]:
        return "blocked", "Complete dependencies first."
    if row["scope_conflicts"]:
        return "blocked", "Wait for overlapping scopes to be released."
    if row["queue"] == "queued":
        if paused:
            return "paused", "Use `orbit backlog resume` to release the project queue."
        return "queued", "Check queue status for capacity and authorization."
    return "ready", "Review the selection before using `orbit backlog start`."


def _view(root, milestone=None):
    stored = _plan(root)["tasks"]
    state, _ = Store(root).transact()
    queue = team_queue.snapshot(root)
    activity = team.activity(root, state) if stored else {}
    busy = {key: task["scopes"] for key, task in state["tasks"].items()
            if task["status"] == "assigned" or activity.get(key, {}).get("turn") in team_queue.LIVE_TURNS}
    queued = {i["id"]: i for i in queue["items"]}
    rows = []
    for key in _order(stored, set(stored)):
        record = stored[key]
        if milestone is not None and record["milestone"] != milestone:
            continue
        task = state["tasks"].get(key)
        item = queued.get(key)
        session = activity.get(key, {})
        rows.append({"id": key, "integrity": _integrity(record, task),
                     "session": session.get("session") or (item and item["session"]),
                     "turn": session.get("turn"), "runtime": session.get("runtime"),
                     "scope_conflicts": [other for other, scopes in busy.items() if other != key
                                         and any(overlap(a, b) for a in record["scopes"] for b in scopes)],
                     "title": record["title"], "role": record["role"],
                     "milestone": record["milestone"], "acceptance": record["acceptance"],
                     "scopes": record["scopes"], "dependencies": record["dependencies"],
                     "digest": record["digest"], "ledger": task["status"] if task else "missing",
                     "queue": item["state"] if item else "not_queued",
                     "waiting_on": [d for d in record["dependencies"]
                                    if d not in state["tasks"] or state["tasks"][d]["status"] != "completed"]})
        rows[-1]["phase"], rows[-1]["next"] = _phase(rows[-1], queue["paused"])
    return rows, queue


def status(root, milestone=None):
    rows, queue = _view(root, milestone)
    counts, phases = {}, {}
    for row in rows:
        phases[row["phase"]] = phases.get(row["phase"], 0) + 1
        counts[row["ledger"]] = counts.get(row["ledger"], 0) + 1
    milestones = {}
    for row in rows:
        entry = milestones.setdefault(row["milestone"] or "(none)", {"total": 0, "completed": 0})
        entry["total"] += 1
        entry["completed"] += row["ledger"] == "completed"
    return {"schema_version": 1, "paused": queue["paused"], "armed": bool(queue.get("armed")),
            "consumer": "running" if team_queue.running(root) else "idle", "counts": counts,
            "milestones": milestones, "phases": phases, "tasks": rows}


def _require_host():
    require(sys.platform == "darwin", "Native team sessions require macOS")


def _wake(root):
    try:
        return team_queue.wake(root) if team_policy.status(root)["enabled"] else "unauthorized"
    except (ValueError, OSError) as exc:
        return "not_started: " + str(exc)[:120]


def _validate(store, records, ledger, keys):
    for key in sorted(keys):
        record = records[key]
        check = _integrity(record, ledger.get(key))
        require(check == "ok", f"Backlog integrity check failed for {key!r} ({check})")
        # Recheck path resolution in case a workspace path became a symlink after planning.
        require(_normalize(store, {k: record[k] for k in FIELDS}) == record,
                f"Backlog definition changed for {key!r}")


def _check_queue(queue, stored, selection):
    for item in queue["items"]:
        key = item["id"]
        retry = item["state"] == "failed" and key in selection and not item["session"]
        if item["state"] != "queued" and not retry:
            continue
        require(not item.get("backlog_digest") or key in stored, f"Missing backlog definition for {key!r}")
        require(key in selection or item.get("backlog_digest") or queue.get("armed"),
                "Separate staged work exists. Review it with `orbit team --queue-status` "
                "before releasing the project queue with `orbit team --queue-resume`.")
        if key not in stored:
            continue
        record = stored[key]
        steered = any(s["status"] == "replaced_before_dispatch" and s["digest"] == item["digest"]
                      for s in item["steers"])
        require(item.get("backlog_digest", record["digest"]) == record["digest"]
                and item["digest"] == team_queue.digest(item["brief"], item["role"])
                and item["role"] == record["role"] and (steered or item["brief"] == record["brief"]),
                f"Queue brief conflicts with plan for {key!r}. Review `orbit team --queue-status`.")


def start(root, milestone=None):
    _require_host()
    require(team_policy.status(root)["enabled"], "Choose automatic workers during setup before using backlog start")
    store = Store(root)
    with file_lock(_directory(root) / "backlog.lock"), team_queue.locked(root) as queue:
        stored = _plan(root)["tasks"]
        selected = {k for k, r in stored.items() if milestone is None or r["milestone"] == milestone}
        require(selected, "No planned tasks match")
        order = _order(stored, selected)
        ledger = store.transact()[0]["tasks"]
        items = {i["id"]: i for i in queue["items"]}
        _validate(store, stored, ledger, selected | {k for k in items if k in stored and items[k]["state"] == "queued"})
        _check_queue(queue, stored, selected)
        outside = sorted({d for k in order for d in stored[k]["dependencies"] if d not in selected
                          and ledger[d]["status"] != "completed"
                          and items.get(d, {}).get("state") not in ("queued", "dispatching", "dispatched")})
        result = {"schema_version": 1, "queued": [], "requeued": [], "duplicate": [], "conflict": [],
                  "deferred": [], "waiting_outside_selection": outside}
        # Publish one queue snapshot for the entire selection. No partial approval across batch boundaries.
        for key in order:
            if ledger[key]["status"] != "pending":
                continue
            record = stored[key]
            item = items.get(key)
            if item is None:
                if len(queue["items"]) >= team_queue.MAX_ITEMS:
                    result["deferred"].append(key)
                    continue
                item = team_queue._item(queue, key, record["brief"], record["role"], key)
                result["queued"].append(key)
            elif item["state"] == "failed":
                if item["session"]:
                    result["conflict"].append(key)
                    continue
                team_queue._set(item, "queued", "Requeued", attempts=0)
                result["requeued"].append(key)
            else:
                result["duplicate"].append(key)
            item["backlog_digest"] = record["digest"]
        paused = queue["paused"]
        wake = not paused and any(i["id"] in selected and i["state"] in ("queued", "dispatching", "dispatched")
                                  for i in queue["items"])
        if wake:
            queue["armed"] = True
    result["paused"] = paused
    result["consumer"] = "paused" if paused else _wake(root) if wake else "idle"
    if result["deferred"]:
        result["note"] = "Queue capacity reached. Review queue capacity before starting deferred work."
    return result


def pause(root):
    with team_queue.locked(root) as queue:
        queue.update(paused=True, armed=False)
    return status(root)


def resume(root):
    _require_host()
    require(team_policy.status(root)["enabled"], "Choose automatic workers during setup before resuming")
    store = Store(root)
    with file_lock(_directory(root) / "backlog.lock"), team_queue.locked(root) as queue:
        stored = _plan(root)["tasks"]
        pending = {i["id"] for i in queue["items"] if i["state"] == "queued"}
        _validate(store, stored, store.transact()[0]["tasks"], pending & stored.keys())
        _check_queue(queue, stored, pending)
        queue.update(paused=False, armed=bool(pending))
    result = status(root)
    result["consumer"] = _wake(root) if pending else "idle"
    return result


def manage(root, args):
    if args.action == "plan":
        return plan(root, team_queue.read_json())
    if args.action == "status":
        return status(root, args.milestone)
    if args.action == "start":
        return start(root, args.milestone)
    return pause(root) if args.action == "pause" else resume(root)
