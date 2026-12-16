"""Durable, explicitly enabled periodic wake for authorized orchestration runs.

State lives in ``.project-os/goal-wake.json`` for exactly one project. A wake only
advances runs that already hold a current, unexpired operator approval and are in
``ready`` state; it never creates, approves, releases or renews anything.
"""

from datetime import timedelta
import signal
from threading import Event

from . import orchestrator
from .model import identifier, require, utc_now
from .portability import file_lock, sync_directory
from .service_store import read, replace, safe_path, timestamp
from .store import Store

VERSION = 1
MIN_INTERVAL, MAX_INTERVAL = 15, 86400
MAX_HOURS = 168
MAX_WAKES = 100000
MIN_AGE_TOLERANCE = timedelta(seconds=1)


def paths(store):
    store.prepare(creating=False)
    base = safe_path(store.directory / "goal-wake.json")
    return base, base.with_suffix(".lock"), base.with_suffix(".runner")


def load(store):
    path = paths(store)[0]
    state = read(path, None)
    require(state is None or state.get("schema_version") == VERSION, "Unknown goal wake state")
    return state


def save(store, state):
    path = paths(store)[0]
    replace(path, state)
    sync_directory(path.parent)


def mutate(store, change):
    with file_lock(paths(store)[1]):
        state = change(load(store))
        save(store, state)
        return state


def running(store):
    try:
        with file_lock(paths(store)[2], blocking=False):
            return False
    except BlockingIOError:
        return True


def public(store, state, now=None):
    now = now or utc_now()
    if state is None:
        return {"enabled": False, "state": "never_enabled", "runner_active": running(store)}
    live = state["enabled"] and timestamp(state["expires_at"]) > timestamp(now)
    label = ("expired" if state["enabled"] and not live
             else "paused" if state["enabled"] and state["paused"]
             else "enabled" if state["enabled"] else "stopped")
    view = {key: state.get(key) for key in ("enabled", "paused", "interval_seconds", "max_runs_per_wake",
                                            "max_wakes", "wakes", "runs", "after", "enabled_at", "expires_at",
                                            "last_wake_at", "last_result", "stop_reason")}
    view.update(scope=list(state.get("scope") or []), state=label, runner_active=running(store))
    return view


def int_in(value, low, high, name):
    require(type(value) is int and low <= value <= high, f"{name} must be {low} to {high}")
    return value


def start(store, *, confirm, interval=60, max_runs=None, max_wakes=1000, hours=12, runs=(), after=()):
    """``max_runs`` is only an optional lower operator cap; None serves every eligible run each wake."""
    require(confirm is True, "Starting a goal wake requires explicit user enablement (--confirm-user-enabled)")
    int_in(interval, MIN_INTERVAL, MAX_INTERVAL, "Interval")
    if max_runs is not None:
        require(type(max_runs) is int and max_runs >= 1, "Runs per wake must be a positive integer")
    int_in(max_wakes, 1, MAX_WAKES, "Wake limit")
    int_in(hours, 1, MAX_HOURS, "Duration hours")
    for item in runs:
        identifier(item)
    scoped = sorted(set(runs))
    graph = {}
    for item in after:
        require(isinstance(item, str) and item.count(":") == 1, "Dependency must be RUN:DEPENDENCY")
        run_id, dependency = item.split(":")
        identifier(run_id), identifier(dependency)
        require(run_id != dependency, "A run cannot depend on itself")
        graph.setdefault(run_id, set()).add(dependency)
    for run_id in graph:
        stack, seen = list(graph[run_id]), set()
        while stack:
            node = stack.pop()
            require(node != run_id, "Run dependencies cannot be cyclic")
            if node not in seen:
                seen.add(node)
                stack.extend(graph.get(node, ()))
    now = utc_now()
    expires = (timestamp(now) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    def create(previous):
        runs_seen = previous["runs"] if previous else {}
        return {"schema_version": VERSION, "enabled": True, "paused": False, "interval_seconds": interval,
                "max_runs_per_wake": max_runs, "max_wakes": max_wakes, "wakes": 0, "scope": scoped,
                "runs": {key: value for key, value in runs_seen.items()},
                "after": {key: sorted(value) for key, value in graph.items()},
                "enabled_at": now, "expires_at": expires, "last_wake_at": None, "last_result": None,
                "stop_reason": None}

    return public(store, mutate(store, create))


def stop(store):
    def change(state):
        require(state is not None, "Goal wake was never enabled")
        state.update(enabled=False, stop_reason="operator_stopped")
        return state
    return public(store, mutate(store, change))


def pause(store, paused):
    def change(state):
        require(state is not None and state["enabled"], "Goal wake is not enabled")
        state["paused"] = paused
        return state
    return public(store, mutate(store, change))


def eligible(store, state, now):
    """Authorized, unexpired, ready runs whose declared dependencies are completed."""
    rows = {row["id"]: row for row in orchestrator.list_runs(store)}
    chosen, skipped = [], {}
    for identity, row in rows.items():
        if state["scope"] and identity not in state["scope"]:
            continue
        approval = row.get("approval")
        if row["status"] != "ready" or not approval:
            continue
        if timestamp(approval["expires"]) <= timestamp(now):
            skipped[identity] = "approval_expired"
        elif row.get("pending"):
            skipped[identity] = "operation_pending"
        elif any(rows.get(dep, {}).get("status") != "completed" for dep in state["after"].get(identity, ())):
            skipped[identity] = "dependency_incomplete"
        else:
            chosen.append(identity)
    # Fair rotation: least recently woken first, never-woken runs before all.
    chosen.sort(key=lambda identity: (state["runs"].get(identity, ""), identity))
    return chosen, skipped


def validate(state):
    """Fail closed on a malformed state file instead of guessing."""
    cap = state.get("max_runs_per_wake")
    require(type(state["enabled"]) is bool and type(state["paused"]) is bool
            and type(state["wakes"]) is int and type(state["max_wakes"]) is int
            and type(state["interval_seconds"]) is int and state["interval_seconds"] >= 1
            and (cap is None or (type(cap) is int and cap >= 1))
            and isinstance(state["scope"], list) and isinstance(state["after"], dict)
            and isinstance(state["runs"], dict), "Invalid goal wake state")
    timestamp(state["expires_at"])
    timestamp(state["enabled_at"])
    if state["last_wake_at"] is not None:
        timestamp(state["last_wake_at"])
    return state


def wake(store, *, force=False, now=None, limit=None):
    """One bounded wake. Returns a result dict; ordinary skips and invalid state never raise.

    ``limit`` is an optional per-call cap that can only lower the configured one.
    """
    now = now or utc_now()
    try:
        # Exclusive wake lease; the short state lock stays free so stop/pause never wait on a tick.
        guard = file_lock(paths(store)[0].with_suffix(".wake"), blocking=False)
        guard.__enter__()
    except BlockingIOError:
        return {"woke": False, "reason": "wake_in_progress"}
    except (ValueError, OSError):
        return {"woke": False, "reason": "invalid_state"}
    try:
        try:
            state = load(store)
            if state is not None:
                validate(state)
            now_at = timestamp(now)
            expired = bool(state) and timestamp(state["expires_at"]) <= now_at
            last = state and state["last_wake_at"]
            interval = state and timedelta(seconds=state["interval_seconds"]) - MIN_AGE_TOLERANCE
            require(limit is None or (type(limit) is int and limit >= 0), "Invalid run limit")
        except (ValueError, OSError, KeyError, TypeError):
            return {"woke": False, "reason": "invalid_state"}
        if state is None or not state["enabled"]:
            return {"woke": False, "reason": "not_enabled"}
        if expired or state["wakes"] >= state["max_wakes"]:
            reason = "expired" if expired else "wake_limit_reached"
            generation = state["enabled_at"]
            mutate(store, lambda current: {**current, "enabled": False, "stop_reason": reason}
                   if current["enabled"] and current["enabled_at"] == generation else current)
            return {"woke": False, "reason": reason}
        if state["paused"]:
            return {"woke": False, "reason": "paused"}
        if not force and last and now_at - timestamp(last) < interval:
            return {"woke": False, "reason": "not_due",
                    "retry_after": max(1, int((timestamp(last) + interval - now_at).total_seconds()) + 1)}
        chosen, skipped = eligible(store, state, now)
        caps = [value for value in (state.get("max_runs_per_wake"), limit) if value is not None]
        selected = chosen[:min(caps)] if caps else chosen
        advanced, errors = [], {}
        generation = state["enabled_at"]
        # Record the attempt before dispatching so a crash cannot cause an immediate repeat.
        outcome = {"recorded": False}

        def record(current):
            # A stop, pause, restart or replaced configuration between the check and now wins.
            if not (current and current["enabled"] and not current["paused"]
                    and current["enabled_at"] == generation and current["wakes"] < current["max_wakes"]):
                return current
            current["last_wake_at"] = now
            current["wakes"] += 1
            for position, identity in enumerate(selected):
                # Monotonic rotation token (wake number, position) keeps ties in dispatch order.
                current["runs"][identity] = f"{current['wakes']:09d}.{position:02d}"
            outcome["recorded"] = True
            return current

        mutate(store, record)
        if not outcome["recorded"]:
            return {"woke": False, "reason": "state_changed"}
        for identity in selected:
            try:
                latest = validate(load(store))
            except (ValueError, OSError, KeyError, TypeError):
                break
            if (not latest["enabled"] or latest["paused"] or latest["enabled_at"] != generation
                    or timestamp(latest["expires_at"]) <= timestamp(utc_now())):
                break  # stop/pause/expiry takes effect before the next run is dispatched
            before = orchestrator.lookup(store, identity)
            try:
                after = orchestrator.tick(store, identity, scheduled=True)
            except (ValueError, OSError, KeyError, TypeError):
                errors[identity] = "tick_failed"
                continue
            if len(after["events"]) != len(before["events"]):
                advanced.append(identity)
        result = {"woke": True, "at": now, "considered": len(chosen), "selected": selected,
                  "advanced": advanced, "skipped": skipped, "errors": errors}
        summary = {key: result[key] for key in ("at", "selected", "advanced", "skipped", "errors")}
        mutate(store, lambda current: {**current, "last_result": summary}
               if current["enabled_at"] == generation else current)
        return result
    finally:
        guard.__exit__(None, None, None)


def service_wake(store, *, limit=None):
    """Service gate for ``orchestrator.tick_due``.

    Returns None when a wake was never configured (caller keeps legacy behavior). Otherwise runs one
    guarded, interval-checked wake and returns the number of runs advanced; stopped, paused, expired,
    not-yet-due or unreadable configuration all yield 0.
    """
    try:
        configured = paths(store)[0].exists()
    except (ValueError, OSError):
        return 0
    if not configured:
        return None
    return len(wake(store, limit=limit).get("advanced", ()))


def paused(root):
    """True when the wake is paused, or its state cannot be trusted (fail safe)."""
    try:
        state = load(Store(root))
        if state is not None:
            validate(state)
        return bool(state and state["enabled"] and state["paused"])
    except (OSError, ValueError, KeyError, TypeError):
        return True


def loop(store, stop_event, *, sleep=None):
    try:
        runner = file_lock(paths(store)[2], blocking=False)
        runner.__enter__()
    except BlockingIOError:
        raise ValueError("A goal wake runner is already active for this project") from None
    try:
        cycles = 0
        while not stop_event.is_set():
            result = wake(store)
            cycles += 1
            if not result["woke"] and result["reason"] in {"not_enabled", "expired", "wake_limit_reached",
                                                           "invalid_state"}:
                break
            try:
                state = load(store)
                delay = result.get("retry_after") or (state["interval_seconds"] if state else MIN_INTERVAL)
            except (ValueError, OSError, KeyError, TypeError):
                break
            (sleep or stop_event.wait)(delay)
        return {"cycles": cycles}
    finally:
        runner.__exit__(None, None, None)


def manage(root, args):
    store = Store(root)
    action = args.goal_action
    if action == "status":
        return public(store, load(store))
    if action == "start":
        return start(store, confirm=args.confirm_user_enabled, interval=args.interval,
                     max_runs=args.max_runs, max_wakes=args.max_wakes, hours=args.hours,
                     runs=args.run, after=args.after)
    if action == "stop":
        return stop(store)
    if action in {"pause", "resume"}:
        return pause(store, action == "pause")
    if action == "tick":
        return wake(store)
    stop_event = Event()
    previous = {name: signal.signal(name, lambda *_: stop_event.set()) for name in (signal.SIGINT, signal.SIGTERM)}
    try:
        return loop(store, stop_event)
    finally:
        for name, handler in previous.items():
            signal.signal(name, handler)
