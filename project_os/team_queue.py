"""Durable per-project FIFO of approved worker briefs plus a detached POSIX consumer.

The chat orchestrator only enqueues, steers or wakes; it never executes task work. Queue
metadata lives in ``.project-os/team-queue/queue.json`` (private, short-lock read/modify/write).
Public status never contains brief text. All dispatch goes through ``team.preview``/``team.launch``
with ``automatic=True`` so workspace route authorization, grants and budgets still apply.

Dispatch is write-ahead: an item is marked ``dispatching`` before ``team.launch``. Session IDs are
deterministic per task, so after a crash the consumer either finds the session (``dispatched``) or
safely retries; a task is never launched twice. Steering never reaches an already dispatched worker:
it queues an explicit follow-up task with the same scopes instead.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Event
import time

from . import team, team_host, team_policy
from .model import get_task, identifier, require, utc_now
from .portability import file_lock
from .service_store import read, replace, safe_path
from .store import Store

MAX_ITEMS = 500
MAX_ATTEMPTS = 3
MAX_BRIEF = 11500
LIVE_TURNS = ("queued", "dispatching", "uncertain")
INTERVAL = 2.0
IDLE_LIMIT = 600.0  # queued-but-unlaunchable work (dependencies, scopes, capacity) is retried this long
STARTUP_WAIT = 3.0


def directory(root):
    store = Store(root)
    store.prepare(creating=False)
    path = safe_path(store.directory / "team-queue")
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def _empty():
    return {"schema_version": 1, "paused": False, "armed": False, "seq": 0, "error": None, "items": []}


def snapshot(root):
    return read(directory(root) / "queue.json", _empty())


@contextmanager
def locked(root):
    """Short critical section: nothing slow (launch, polling) happens while held."""
    path = directory(root)
    with file_lock(path / "queue.lock"):
        queue = read(path / "queue.json", _empty())
        yield queue
        replace(path / "queue.json", queue)


def digest(brief, role):
    return sha256(json.dumps([brief, role]).encode()).hexdigest()[:16]


def find(queue, task):
    return next((item for item in queue["items"] if item["id"] == task), None)


def _item(queue, task, brief, role, root_task, follows=None):
    require(len(queue["items"]) < MAX_ITEMS, "Queue is full")
    queue["seq"] += 1
    now = utc_now()
    item = {"id": task, "seq": queue["seq"], "root": root_task, "brief": brief, "role": role,
            "digest": digest(brief, role), "state": "queued", "attempts": 0, "session": None,
            "note": "", "follows": follows, "steers": [], "queued_at": now, "updated_at": now}
    queue["items"].append(item)
    return item


def _set(item, state, note=None, **extra):
    item.update(state=state, updated_at=utc_now(), **extra)
    if note is not None:
        item["note"] = note


def _brief(value):
    require(isinstance(value, str) and value.strip() and len(value.encode()) <= MAX_BRIEF and "\0" not in value,
            f"Each brief must be non-empty text up to {MAX_BRIEF} bytes")


def public(item):
    keys = ("id", "seq", "root", "state", "role", "digest", "session", "attempts", "note", "follows",
            "steers", "queued_at", "updated_at")
    return {key: item[key] for key in keys}


def running(root):
    try:
        with file_lock(directory(root) / "runner.lock", blocking=False):
            return False
    except BlockingIOError:
        return True


def status(root):
    queue = snapshot(root)
    counts = {}
    for item in queue["items"]:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    return {"paused": queue["paused"], "armed": bool(queue.get("armed")), "consumer": "running" if running(root) else "idle", "counts": counts,
            "error": queue["error"], "items": [public(item) for item in queue["items"]]}


def enqueue(root, request):
    require(isinstance(request, dict) and set(request) in ({"tasks"}, {"tasks", "roles"}),
            "Provide tasks and optional roles, the same shape as team --auto")
    tasks, roles = request["tasks"], request.get("roles", {})
    require(isinstance(tasks, dict) and 1 <= len(tasks) <= 64, "Supply 1 to 64 task briefs")
    require(isinstance(roles, dict) and roles.keys() <= tasks.keys()
            and all(isinstance(r, str) and r in team.SPECIALTIES for r in roles.values()), "Unknown task or role")
    state, _ = Store(root).transact()
    for key, brief in tasks.items():
        identifier(key)
        _brief(brief)
        require(get_task(state, key)["status"] == "pending", f"Task {key!r} is already claimed or settled")
    result = {"queued": [], "duplicate": [], "conflict": [], "requeued": []}
    with locked(root) as queue:
        for key, brief in tasks.items():
            role = roles.get(key)
            existing = find(queue, key)
            if existing is None:
                _item(queue, key, brief, role, key)
                result["queued"].append(key)
            elif existing["digest"] != digest(brief, role):
                result["conflict"].append(key)  # different brief for a known task: use --steer
            elif existing["state"] == "failed":
                _set(existing, "queued", "Requeued", attempts=0)
                result["requeued"].append(key)
            else:
                result["duplicate"].append(key)
        result["position"] = {item["id"]: item["seq"] for item in queue["items"] if item["id"] in tasks}
        result["paused"] = queue["paused"]
    return result


def steer(root, task, brief, *, headless_confirmation=None):
    """Replace a not-yet-dispatched brief in place, otherwise queue an explicit follow-up task."""
    identifier(task)
    _brief(brief)
    state, _ = Store(root).transact()
    with locked(root) as queue:
        named = find(queue, task)
        require(named is not None, f"Task {task!r} is not in the queue")
        chain = [i for i in queue["items"] if i["root"] == named["root"]]
        latest = max(chain, key=lambda i: i["seq"])
        new = digest(brief, latest["role"])
        if latest["state"] == "queued":
            if latest["digest"] == new:
                return {"task": latest["id"], "action": "unchanged", "delivered": False}
            latest.update(brief=brief, digest=new)
            latest["steers"].append({"status": "replaced_before_dispatch", "at": utc_now(), "digest": new})
            _set(latest, "queued")
            return {"task": latest["id"], "action": "replaced_queued", "delivered": False,
                    "note": "Replacement applies when the worker is dispatched; queue position is unchanged."}
        if headless_confirmation is not None:
            team_host.headless(root, headless_confirmation)
        state, _ = Store(root).transact()  # fresh view: unrelated tasks may have appeared
        base = get_task(state, named["root"])
        number = len(chain)
        while (f"{named['root'][:60]}-s{number}" in state["tasks"]
               or find(queue, f"{named['root'][:60]}-s{number}") is not None):
            number += 1  # never reuse an ID that belongs to an unrelated task
        follow = f"{named['root'][:60]}-s{number}"
        Store(root).transact(lambda _: ("task.added", {
            "id": follow, "title": ("Follow-up: " + base["title"])[:200],
            "dependencies": list(base["dependencies"]), "scopes": list(base["scopes"]),
            "capabilities": list(base["capabilities"])}))
        item = _item(queue, follow, brief, latest["role"], named["root"], follows=latest["id"])
        latest["steers"].append({"status": "followup_queued", "at": utc_now(), "digest": new, "followup": follow})
        return {"task": latest["id"], "action": "followup_queued", "followup": follow, "position": item["seq"],
                "delivered": False,
                "note": f"{latest['id']} is {latest['state']}; its worker is not changed and no candidate is applied. "
                        "The follow-up uses the same scopes and waits for them to be free."}


def pause(root, paused):
    with locked(root) as queue:
        queue["paused"] = paused
    return status(root)


def actionable(root):
    queue = snapshot(root)
    return any(i["state"] in ("dispatching", "dispatched") or (i["state"] == "queued" and not queue["paused"])
               for i in queue["items"])


def tick(root):
    """One non-blocking pass: reconcile started sessions, then launch whatever is safe now."""
    state, _ = Store(root).transact()
    rows = team.activity(root, state)
    changed = launched = 0
    with locked(root) as queue:
        for item in queue["items"]:
            row = rows.get(item["id"])
            before = item["state"]
            if item["state"] in ("queued", "dispatching", "dispatched") and row:
                if row["turn"] == "completed":
                    _set(item, "completed", "", session=row["session"])
                elif row["turn"] in LIVE_TURNS:
                    _set(item, "dispatched", "", session=row["session"])
                else:
                    _set(item, "failed", "Worker turn ended: " + str(row["turn"])[:40], session=row["session"])
            elif item["state"] == "dispatching":
                _set(item, "queued", "Retrying after interrupted dispatch")  # launch is idempotent per task
            elif item["state"] == "dispatched":
                _set(item, "failed", "Worker session not found")
            changed += item["state"] != before
        paused = queue["paused"]
        pending = [dict(i) for i in queue["items"] if i["state"] == "queued"]
        by_id = {i["id"]: i["state"] for i in queue["items"]}
        # A follow-up never starts while the session it follows is still alive, even with identical scopes.
        held = {i["id"]: f"Waiting for {i['follows']} to finish" for i in pending
                if i["follows"] and by_id.get(i["follows"]) not in (None, "completed", "failed")}
    if pending and not paused:
        launched = _launch(root, state, pending, held)
    queue = snapshot(root)
    states = {i["state"] for i in queue["items"]}
    return {"launched": launched, "changed": bool(changed), "paused": queue["paused"],
            "active": bool(states & {"dispatching", "dispatched"}), "queued": "queued" in states}


def _launch(root, state, pending, held=None):
    def note(text=None, error=None):
        with locked(root) as queue:
            queue["error"] = error
            for item in queue["items"]:
                if item["id"] in notes and item["state"] == "queued":
                    _set(item, "queued", text or notes[item["id"]])

    notes = dict(held or {})
    ready = []
    for item in pending:
        task = state["tasks"].get(item["id"])
        if item["id"] in notes:
            continue
        if task is None or task["status"] != "pending":
            notes[item["id"]] = "Task is claimed, settled or missing"
        else:
            ready.append(item)
    notes.update({i["id"]: "Waiting" for i in ready})
    permission = team_policy.status(root)
    if not permission["enabled"]:
        note("Automatic workers are not authorized for this workspace", "unauthorized")
        return 0
    if not ready:
        note()
        return 0
    # Preview accepts 64 tasks. Walk FIFO windows so a blocked head cannot starve later work.
    plan = request = None
    error = None
    for start in range(0, len(ready), 64):
        window = ready[start:start + 64]
        request = {"tasks": {i["id"]: i["brief"] for i in window}}
        if any(i["role"] for i in window):
            request["roles"] = {i["id"]: i["role"] for i in window if i["role"]}
        request["routes"] = permission["routes"]
        try:
            plan = team.preview(root, request)
        except Exception as exc:
            error = type(exc).__name__
            plan = None
            break
        notes.update({k: v for k, v in plan["skipped"].items() if k in notes})
        if plan["jobs"]:
            break
    if plan is None:
        note("Waiting for a valid plan", error)
        return 0
    jobs = {job["task"]: job for job in plan["jobs"]}
    if not jobs:
        note(None)
        return 0
    claimed = {i["id"]: i["digest"] for i in ready}
    with locked(root) as queue:
        # Atomic claim: pause or a steer after preview invalidates the plan; retry on the next tick.
        stale = queue["paused"] or any(
            (cur := find(queue, key)) is None or cur["state"] != "queued" or cur["digest"] != claimed[key]
            for key in jobs)
        if stale:
            return 0
        queue["error"] = None
        for item in queue["items"]:
            if item["id"] in jobs:
                _set(item, "dispatching", "", attempts=item["attempts"] + 1)
            elif item["id"] in notes and item["state"] == "queued":
                _set(item, "queued", notes[item["id"]])
    try:
        team.launch(root, request, plan["digest"], automatic=True)
    except Exception as exc:
        with locked(root) as queue:
            queue["error"] = type(exc).__name__
            for item in queue["items"]:
                if item["id"] in jobs and item["state"] == "dispatching":
                    if item["attempts"] >= MAX_ATTEMPTS:
                        _set(item, "failed", "Launch failed: " + type(exc).__name__)
                    else:
                        _set(item, "queued", "Launch deferred: " + type(exc).__name__)
        return 0
    with locked(root) as queue:
        for item in queue["items"]:
            if item["id"] in jobs and item["state"] == "dispatching":
                _set(item, "dispatched", "", session=jobs[item["id"]]["id"])
    return len(jobs)


def drain(root, sleep=time.sleep, clock=time.monotonic, interval=INTERVAL, idle_limit=IDLE_LIMIT,
          stop=None, max_ticks=None):
    """Run until nothing is active and nothing is launchable. Returns the reason."""
    last, ticks = clock(), 0
    while True:
        result = tick(root)
        ticks += 1
        if result["launched"] or result["changed"]:
            last = clock()
        if not result["active"] and (not result["queued"] or result["paused"]):
            return "paused" if result["queued"] else "empty"
        if not result["active"] and clock() - last > idle_limit:
            return "idle"
        if (stop and stop.is_set()) or (max_ticks and ticks >= max_ticks):
            return "stopped"
        sleep(interval)


def _bootstrap():
    return ("import sys; sys.path.insert(0, sys.argv.pop(1));"
            "from project_os.team_queue import child_main; sys.exit(child_main(sys.argv[1]))")


def spawn(root):
    parent = Path(__file__).resolve().parent.parent
    fd = os.open(safe_path(directory(root) / "consumer.log"),
                 os.O_CREAT | os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as log:
        subprocess.Popen([sys.executable, "-I", "-B", "-c", _bootstrap(), str(parent), str(Path(root).resolve())],
                         cwd=parent, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True, close_fds=True)


def ensure_consumer(root):
    """Start a detached consumer unless one holds the runner lock. Does not wait for work to finish."""
    require(os.name == "posix", "Background queue consumer requires a POSIX host")
    with file_lock(directory(root) / "launch.lock"):
        if running(root):
            return "already_active"
        spawn(root)
    deadline = time.monotonic() + STARTUP_WAIT
    while time.monotonic() < deadline:
        if running(root):
            return "started"
        time.sleep(0.05)
    return "starting"


def wake(root):
    if not actionable(root):
        return "idle"
    return ensure_consumer(root)


def set_armed(root, armed, only_if_idle=False):
    """Record whether an explicit start/resume authorizes completion wakes for waiting work."""
    with locked(root) as queue:
        if only_if_idle and any(i["state"] in ("queued", "dispatching", "dispatched") for i in queue["items"]):
            return
        queue["armed"] = armed


def notify_completed(root):
    """Called after the normal CLI completion path. Wakes a consumer only for explicitly started work.

    A staged ``--enqueue`` or a paused queue is never started here; the operator must use
    ``--start-now`` or ``--resume``.
    """
    if os.name != "posix":
        return "skipped"
    queue = snapshot(root)
    if not queue.get("armed") or queue["paused"] or not any(i["state"] == "queued" for i in queue["items"]):
        return "skipped"
    if not team_policy.status(root)["enabled"]:
        return "unauthorized"
    return ensure_consumer(root)


def child_main(root):
    stop = Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    deadline = time.monotonic() + 10
    while not stop.is_set():
        try:
            with file_lock(directory(root) / "runner.lock", blocking=False):
                reason = drain(root, sleep=lambda s: stop.wait(s), stop=stop)
        except BlockingIOError:  # a previous consumer is exiting; wait briefly for its lock
            if time.monotonic() > deadline:
                return 1
            time.sleep(0.2)
            continue
        if reason == "idle":
            return 0  # bounded: dependency waiters stay armed and are re-woken by notify_completed
        if reason == "empty":
            set_armed(root, False, only_if_idle=True)
        if reason == "stopped" or not actionable(root):  # else work enqueued while we were exiting
            return 0
    return 0


def read_json():
    from .commands import _constant, _object
    raw = sys.stdin.buffer.read(1000001)
    require(len(raw) <= 1000000, "Queue request too large")
    return json.loads(raw, object_pairs_hook=_object, parse_constant=_constant)


def handles(args):
    return any(getattr(args, name, None) for name in
               ("enqueue", "start_now", "steer", "queue_status", "queue_pause", "queue_resume"))


def run(args):
    root = args.root
    if args.queue_status:
        return status(root)
    if args.queue_pause:
        set_armed(root, False)
        return pause(root, True)
    if args.queue_resume:
        result = pause(root, False)
        set_armed(root, True)
        try:
            result["consumer"] = wake(root) if team_policy.status(root)["enabled"] else "unauthorized"
        except (ValueError, OSError) as exc:
            result["consumer"] = "not_started: " + str(exc)[:120]
        return result
    request = read_json()
    if args.steer:
        require(isinstance(request, dict) and set(request) == {"brief"}, 'Provide {"brief": "replacement text"}')
        return steer(root, args.steer, request["brief"], headless_confirmation=args.confirm_user_approved_headless)
    if args.start_now:
        require(sys.platform == "darwin", "Native team sessions require macOS")
        require(team_policy.status(root)["enabled"], "Choose automatic workers during setup before using --start-now")
    result = enqueue(root, request)
    if args.start_now:
        if not result["paused"]:
            set_armed(root, True)
        result["consumer"] = "paused" if result["paused"] else wake(root)
    elif not running(root):
        set_armed(root, False)  # staged work stays dormant until --start-now or --resume
    return result
