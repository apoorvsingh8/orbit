"""Integrate supported host observations with the local monitor."""

import os
from pathlib import Path
import time

from workstreams.OS05.host_sync import host_status, targets

from . import claude_events, host_activity
from .model import require, utc_now
from .service_store import ServiceJournal, read, replace, timestamp


def summary(root, now=None):
    journal = ServiceJournal(root)
    current = now or utc_now()
    max_age = journal.config()["observation_max_age_seconds"]
    status = host_status(root, now=current, max_age_seconds=max_age)
    activity = host_activity.summary(journal, current, max_age)
    try:
        claude = claude_events.summary(journal.store.root, now=current, max_age_seconds=max_age)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        claude = {"source": claude_events.SOURCE, "project_id": status["project_id"],
                  "state": "unavailable", "sessions": [], "max_age_seconds": max_age}
    last_poll = read(journal.path / "host-poll.json", {})
    app_server_fresh = any(thread.get("source") == "codex_app_server" and thread["state"] == "current"
                           for thread in status["threads"])
    continuous = last_poll.get("consecutive_successes", 0) >= 2 and app_server_fresh
    outcome = last_poll.get("host", "unobserved")
    source_status = "continuous" if continuous else "unavailable" if outcome == "unavailable" else "unconfirmed"
    return {**status, "activity": activity, "claude": claude,
            "last_poll_at": last_poll.get("attempted_at"), "poll_outcome": outcome,
            "source_status": source_status, "continuous": continuous,
            "continuous_source": "codex_app_server" if continuous else None}


def observed_poll(root, *, socket=None, timeout=8, command=None, transport=None):
    require(os.name == "posix", "Polling Desktop observations requires a POSIX host")
    from workstreams.OS05.host_poll import poll

    return poll(root, socket=socket, timeout=timeout, command=command, transport=transport)


def poll_settings(journal):
    config = read(journal.path / "config.json", {"schema_version": 1})
    selected = config.get("host_sync")
    if selected is None:
        return None
    require(isinstance(selected, dict) and set(selected) <= {"socket", "executable", "interval_seconds", "timeout_seconds", "transport"},
            "Invalid host sync configuration")
    interval = selected.get("interval_seconds", 60)
    timeout = selected.get("timeout_seconds", 8)
    require(type(interval) is int and 15 <= interval <= 3600
            and type(timeout) is int and 1 <= timeout <= 10, "Invalid host sync timing")
    executable = selected.get("executable")
    socket = selected.get("socket")
    require(executable is None or isinstance(executable, str) and Path(executable).is_absolute(),
            "Host sync executable must be an absolute path")
    require(socket is None or isinstance(socket, str) and Path(socket).is_absolute(),
            "Host sync socket must be an absolute path")
    transport = selected.get("transport")
    require(transport in {None, "proxy", "unix_websocket"} and (transport != "unix_websocket" or socket),
            "Invalid host sync transport")
    command = None if executable is None else [executable, "app-server", "proxy"]
    if command is not None and socket:
        command.extend(("--sock", socket))
    return interval, {"socket": socket, "timeout": timeout, "command": command, "transport": transport}


def refresh_status(journal):
    settings = poll_settings(journal)
    if settings is None:
        return
    interval, options = settings
    previous = read(journal.path / "host-poll.json", {})
    now = utc_now()
    if previous and (timestamp(now) - timestamp(previous["attempted_at"])).total_seconds() < interval:
        return
    try:
        result = observed_poll(journal.store.root, **options)
    except (OSError, ValueError, TimeoutError):
        result = {"host": "unavailable"}
    successes = previous.get("consecutive_successes", 0) + 1 if result.get("accepted", 0) else 0
    replace(journal.path / "host-poll.json", {"attempted_at": now, "host": result["host"],
                                              "consecutive_successes": successes})


def refresh(journal, activity=None, *, run_id=None):
    refresh_status(journal)
    sampled = host_activity.poll_activity(journal, sampler=activity.observe if activity else None, run_id=run_id)
    if not sampled and activity and host_activity.settings(journal) is None:
        activity.close()


def manage(root, args):
    if args.action == "targets":
        return targets(root)
    if args.action == "status":
        return summary(root)
    if args.action == "claude":
        journal = ServiceJournal(root)
        max_age = journal.config()["observation_max_age_seconds"]
        return claude_events.summary(journal.store.root, max_age_seconds=max_age)
    if args.action == "activity":
        journal = ServiceJournal(root)
        if not args.cached:
            host_activity.poll_activity(journal, force=True)
        return host_activity.summary(journal, utc_now(), journal.config()["observation_max_age_seconds"])
    if args.action == "poll":
        return observed_poll(root, socket=args.socket, timeout=args.timeout)

    from .store import encode

    require(15 <= args.interval <= 3600, "Watch interval must be 15 to 3600 seconds")
    while True:
        try:
            print(encode(observed_poll(root, socket=args.socket, timeout=args.timeout)), end="", flush=True)
            time.sleep(args.interval)
        except KeyboardInterrupt:
            return summary(root)
