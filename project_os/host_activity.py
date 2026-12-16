"""Sanitized persisted activity with freshness independent of chat status."""

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
from uuid import uuid4

from workstreams.OS05.host_sync import targets

from .model import require, utc_now
from .service_store import read, replace, safe_path, timestamp


SOURCE = "codex_app_server_stdio"
STATE_FILE = "host-activity.json"
RUN_FILE = "host-activity-run.lock"


def settings(journal):
    configuration = read(journal.path / "config.json", {"schema_version": 1})
    selected = configuration.get("host_activity")
    if selected is None:
        return None
    require(isinstance(selected, dict) and set(selected) <= {
        "executable", "interval_seconds", "timeout_seconds", "transport"
    }, "Invalid host activity configuration")
    executable = selected.get("executable")
    interval = selected.get("interval_seconds", 30)
    timeout = selected.get("timeout_seconds", 10)
    require(isinstance(executable, str) and Path(executable).is_absolute() and ".." not in Path(executable).parts,
            "Host activity executable must be an absolute path")
    require(type(interval) is int and 15 <= interval <= 3600
            and type(timeout) is int and 1 <= timeout <= 30, "Invalid host activity timing")
    require(selected.get("transport", "stdio") == "stdio", "Invalid host activity transport")
    return {"executable": executable, "interval_seconds": interval, "timeout_seconds": timeout}


def _registration(journal):
    if not journal.store.events.is_dir():
        return None, set()
    project = targets(journal.store.root)
    return project["project_id"], set(project["thread_ids"])


def _cached(journal, project):
    state = read(journal.path / STATE_FILE, {})
    if not state:
        return {}
    require(state.get("schema_version") == 1 and state.get("source") == SOURCE
            and state.get("project_id") == project and isinstance(state.get("threads"), dict),
            "Host activity cache identity differs")
    return state


def source_time(value):
    if type(value) is int:
        require(0 < value < 253402300799, "Invalid activity source timestamp")
        return datetime.fromtimestamp(value, timezone.utc)
    return timestamp(value)


def canonical(value):
    return value.isoformat().replace("+00:00", "Z")


def historical_turn(value, observed):
    if not isinstance(value, dict) or value.get("status") not in {"inProgress", "interrupted", "failed", "completed"}:
        return None
    try:
        seen = timestamp(value["observed_at"])
        started = timestamp(value["started_at"]) if value.get("started_at") else None
        ended = timestamp(value["completed_at"]) if value.get("completed_at") else None
        require(seen <= observed and (started is None or started <= seen)
                and (ended is None or ended <= seen) and (not started or not ended or started <= ended),
                "Invalid historical turn time")
    except (TypeError, ValueError, KeyError):
        return None
    return {"status": value["status"], "observed_at": canonical(seen),
            "started_at": canonical(started) if started else None,
            "completed_at": canonical(ended) if ended else None}


def _merge(previous, samples, registered, sampled_at):
    now = timestamp(sampled_at)
    rows = {key: item for key, item in previous.get("threads", {}).items() if key in registered}
    accepted = 0
    seen = set()
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        key = sample.get("thread_id")
        if not isinstance(key, str) or key not in registered or key in seen:
            continue
        seen.add(key)
        try:
            observed = timestamp(sample.get("observed_at", sampled_at))
            updated = source_time(sample.get("updated_at"))
            require(updated <= observed <= now, "Activity timestamps are out of order")
            old = rows.get(key)
            if old:
                require(timestamp(old["observed_at"]) < observed and timestamp(old["updated_at"]) <= updated,
                        "Activity observation regressed")
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        entry = {"observed_at": canonical(observed), "updated_at": canonical(updated)}
        if old and timestamp(old["updated_at"]) < updated:
            entry["previous_update"] = {key: old[key] for key in ("observed_at", "updated_at")}
        elif old and "previous_update" in old:
            entry["previous_update"] = old["previous_update"]
        turn = historical_turn(sample.get("last_turn"), now)
        if turn:
            entry["last_turn"] = turn
        rows[key] = entry
        accepted += 1
    return rows, accepted


@contextmanager
def _writer(journal):
    require(os.name == "posix", "Host activity polling requires a POSIX host")
    import fcntl

    journal.prepare()
    path = safe_path(journal.path / "host-activity.lock")
    with path.open("a", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


@contextmanager
def running(journal):
    require(os.name == "posix", "Background monitoring requires a POSIX host")
    import fcntl

    run_id = uuid4().hex
    with safe_path(journal.path / RUN_FILE).open("a+", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        stream.truncate()
        stream.write(run_id)
        stream.flush()
        yield run_id


def _run_active(journal, run_id):
    if run_id is None or os.name != "posix":
        return False
    import fcntl

    path = safe_path(journal.path / RUN_FILE)
    try:
        with path.open(encoding="utf-8") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return stream.read() == run_id
    except FileNotFoundError:
        pass
    return False


def poll_activity(journal, *, force=False, sampler=None, clock=utc_now, run_id=None):
    options = settings(journal)
    if options is None:
        return False
    project, registered = _registration(journal)
    require(project is not None, "Host activity requires an initialized project")
    with _writer(journal):
        previous = _cached(journal, project)
        attempted = clock()
        last = previous.get("attempted_at")
        if (not force and last and run_id == previous.get("run_id")
                and (timestamp(attempted) - timestamp(last)).total_seconds() < options["interval_seconds"]):
            return False
        if sampler is None:
            from .activity_source import observe as sampler
        try:
            samples = sampler(journal.store.root, sorted(registered), executable=options["executable"],
                              timeout=options["timeout_seconds"]) if registered else []
        except (OSError, ValueError, TimeoutError):
            samples = []
        finished = clock()
        current_project, current_registered = _registration(journal)
        require(current_project == project, "Host activity project changed during polling")
        eligible = registered & current_registered
        rows, accepted = _merge(previous, samples, eligible, finished)
        if not current_registered:
            outcome = "no_targets"
        elif accepted == len(current_registered):
            outcome = "current"
        elif accepted:
            outcome = "partial"
        else:
            outcome = "unavailable"
        state = {"schema_version": 1, "source": SOURCE, "project_id": project,
                 "attempted_at": attempted, "completed_at": finished, "poll_outcome": outcome,
                 "last_success_at": finished if accepted else previous.get("last_success_at"),
                 "accepted": accepted, "threads": rows, "sample_mode": "manual" if force else "scheduled",
                 "run_id": run_id,
                 "consecutive_unattended_polls": (
                     1 + (previous.get("consecutive_unattended_polls", 0) if run_id == previous.get("run_id") else 0)
                     if outcome == "current" and run_id and not force else 0
                 )}
        if bool(accepted) != bool(previous.get("accepted")) and previous.get("attempted_at"):
            state["last_availability_change"] = {
                "from": previous["poll_outcome"], "to": outcome, "observed_at": finished,
            }
        elif "last_availability_change" in previous:
            state["last_availability_change"] = previous["last_availability_change"]
        replace(journal.path / STATE_FILE, state)
    return True


def summary(journal, now, maximum_age, *, registration=None):
    project, registered = registration if registration is not None else _registration(journal)
    state = _cached(journal, project)
    current = timestamp(now)
    threads = []
    timestamps = []
    updates = []
    for key in sorted(registered):
        row = state.get("threads", {}).get(key)
        if row is None:
            threads.append({"thread_id": key, "state": "unobserved"})
            continue
        observed = timestamp(row["observed_at"])
        updated = timestamp(row["updated_at"])
        timestamps.append(observed)
        updates.append(updated)
        age = (current - observed).total_seconds()
        freshness = "current" if 0 <= age < maximum_age else "stale"
        threads.append({"thread_id": key, "state": freshness, "observed_at": row["observed_at"],
                        "updated_at": row["updated_at"], "age_seconds": age,
                        "updated_age_seconds": (current - updated).total_seconds(),
                        **{key: row[key] for key in ("previous_update", "last_turn") if key in row}})
    counts = {name: sum(row["state"] == name for row in threads) for name in ("current", "stale", "unobserved")}
    coverage = ("current" if counts["current"] == len(threads) and threads else
                "partial" if counts["current"] else "stale" if counts["stale"] else "unobserved")
    options = settings(journal)
    return {"project_id": project, "source": SOURCE, "enabled": options is not None, "state": coverage,
            "poll_outcome": state.get("poll_outcome", "unobserved"), "last_poll_at": state.get("attempted_at"),
            "last_success_at": state.get("last_success_at"), "last_availability_change": state.get("last_availability_change"),
            "sample_mode": state.get("sample_mode"), "method": "thread/read",
            "continuous": bool(options and coverage == "current" and state.get("consecutive_unattended_polls", 0) >= 2
                               and _run_active(journal, state.get("run_id"))),
            "consecutive_unattended_polls": state.get("consecutive_unattended_polls", 0),
            "interval_seconds": options["interval_seconds"] if options else None, "max_age_seconds": maximum_age,
            "last_observed_at": canonical(max(timestamps)) if timestamps else None,
            "last_updated_at": canonical(max(updates)) if updates else None,
            "registered": len(threads), "fresh": counts["current"], "stale": counts["stale"],
            "unobserved": counts["unobserved"], "threads": threads}
