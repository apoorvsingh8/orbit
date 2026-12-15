"""Pure service evaluation and local supervised runner primitives."""

from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import sqlite3

from .monitor import identifier, integer, iso, recovery_proposals, require, timestamp


DEFAULT_INTERVAL_SECONDS = 15
MIN_INTERVAL_SECONDS = 1
MAX_INTERVAL_SECONDS = 300
DEFAULT_STALE_AFTER_SECONDS = 900
DEFAULT_OBSERVATION_MAX_AGE_SECONDS = 300


class RunnerBusy(RuntimeError):
    """A live process already owns the workspace runner lock."""


def validate_interval(value):
    integer(value, MIN_INTERVAL_SECONDS)
    require(value <= MAX_INTERVAL_SECONDS, f"interval must be <= {MAX_INTERVAL_SECONDS} seconds")
    return value


def fresh_thread_rows(rows, *, now, observation_max_age_seconds):
    """Copy host observations and annotate the age of the actual source samples."""
    current = timestamp(now)
    max_age = integer(observation_max_age_seconds, 1)
    annotated = []
    for row in rows:
        recorded = row.get("thread_observed_at")
        if recorded is None:
            freshness = "unobserved"
        else:
            age = (current - timestamp(recorded)).total_seconds()
            freshness = "current" if 0 <= age < max_age else "stale"
        annotated.append({**row, "observation_freshness": freshness})
    return annotated


def evaluate_tick(report, *, now, config=None, checkpoint=None):
    """Return a candidate checkpoint for the caller to persist atomically.

    The monitor report contains a project ID and task rows. An optional workstreams
    array uses the dashboard registry shape for actual host observations.
    """
    options = config if config is not None else {}
    project = identifier(report["project"])
    current = timestamp(now)
    mode = options.get("mode", "monitor")
    require(mode in ("monitor", "execute"), "mode must be monitor or execute")
    interval = validate_interval(options.get("interval_seconds", DEFAULT_INTERVAL_SECONDS))
    stale_after = integer(options.get("stale_after_seconds", DEFAULT_STALE_AFTER_SECONDS), 1)
    observation_max_age = options.get("observation_max_age_seconds", DEFAULT_OBSERVATION_MAX_AGE_SECONDS)
    threads = fresh_thread_rows(report.get("workstreams", []), now=now,
                                observation_max_age_seconds=observation_max_age)
    pending = {}
    seen = set()
    if checkpoint is not None:
        require(checkpoint["schema_version"] == 1 and checkpoint["project"] == project,
                "service checkpoint belongs to a different project or schema")
        require(timestamp(checkpoint["last_tick_at"]) <= current, "service clock precedes checkpoint")
        pending = checkpoint["pending_actions"]
        seen = set(checkpoint["seen_proposal_ids"])

    tasks = []
    task_ids = set()
    for task in report["tasks"]:
        task_id = identifier(task["id"])
        require(task_id not in task_ids, f"duplicate monitor task {task_id}")
        task_ids.add(task_id)
        stale = False
        if task["status"] == "assigned":
            age = (current - timestamp(task["heartbeat_at"])).total_seconds()
            stale = age >= stale_after
        tasks.append({**task, "stale": stale})

    proposals = recovery_proposals({"project": project, "tasks": tasks})
    new_ids = []
    actions = {}
    for proposal in proposals:
        key = proposal["id"]
        first_seen_at = pending.get(key, {}).get("first_seen_at", iso(current))
        actions[key] = {**proposal, "first_seen_at": first_seen_at}
        if key not in seen:
            new_ids.append(key)
    withdrawn = sorted(pending.keys() - actions.keys())
    status = {"mode": mode, "status": "current", "observed_at": iso(current),
              "last_tick_at": iso(current), "interval_seconds": interval,
              "stale_after_seconds": stale_after, "proposals": proposals}
    return {
        "checkpoint": {"schema_version": 1, "project": project, "last_tick_at": iso(current),
                       "pending_actions": actions, "seen_proposal_ids": sorted(seen | actions.keys())},
        "status": status,
        "proposals": proposals,
        "new_proposal_ids": new_ids,
        "withdrawn_proposal_ids": withdrawn,
        "workstreams": threads,
    }


def status_at(status, *, now):
    """Return the service read view at a new time without advancing a tick."""
    current = timestamp(now)
    if status is None:
        return {"status": "not_started", "observed_at": iso(current), "last_tick_at": None,
                "proposals": []}
    view = deepcopy(status)
    view["observed_at"] = iso(current)
    if status["status"] in ("current", "stale"):
        interval = validate_interval(status["interval_seconds"])
        age = current - timestamp(status["last_tick_at"])
        limit = timedelta(seconds=max(30, 3 * interval))
        view["status"] = "current" if timedelta(0) <= age < limit else "stale"
    return view


@contextmanager
def runner_lock(path):
    """Hold a process-lifetime writer lock in a dedicated SQLite runner DB."""
    path = Path(path)
    lock_files = [path, *(path.with_name(path.name + suffix) for suffix in ("-journal", "-wal", "-shm"))]
    require(all(not file.is_symlink() for file in lock_files), "runner lock cannot be a symlink")
    with closing(sqlite3.connect(path, timeout=0)) as db:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if str(error) == "database is locked":
                raise RunnerBusy("Another service runner holds this workspace") from None
            raise
        yield


def run_loop(tick, *, stop, interval_seconds=DEFAULT_INTERVAL_SECONDS):
    """Run an immediate tick, then wait the interval after each committed tick.

    The caller owns process signals, the runner lock, and persistence. An Event
    with set(), is_set() and wait(timeout) can interrupt the interval promptly.
    Propagate a tick error to the supervisor rather than spinning or retrying.
    """
    interval = validate_interval(interval_seconds)
    while not stop.is_set():
        tick()
        if stop.wait(interval):
            return
