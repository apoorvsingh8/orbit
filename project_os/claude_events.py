"""Read and record project-local Claude Code hook observations."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys

from .model import require, utc_now
from .providers import CLAUDE_SUBSCRIPTION
from .service_store import ServiceJournal, read, replace, timestamp


SESSION_PROVIDERS = {"claude", CLAUDE_SUBSCRIPTION}
SOURCE = "claude_code_hooks"
CACHE = "claude-observations.json"
MAX_INPUT_BYTES = 1024 * 1024
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
EVENTS = {
    "SessionStart": "session_start_observed",
    "UserPromptSubmit": "prompt_submitted",
    "Stop": "stop_observed",
    "SessionEnd": "session_ended",
}
NOTIFICATIONS = {
    "permission_prompt": "permission_prompt_observed",
    "idle_prompt": "idle_prompt_observed",
}
SIGNALS = frozenset((*EVENTS.values(), *NOTIFICATIONS.values()))


def _session_id(value):
    return isinstance(value, str) and SESSION_ID.fullmatch(value) is not None


def _journal(root):
    root = Path(root)
    require(root.is_absolute() and ".." not in root.parts, "Claude workspace must be an absolute path")
    return ServiceJournal(root)


def _registration(journal, *, required=False):
    store = journal.store
    if (not required and not store.events.exists()
            and not store.directory.is_symlink() and not store.events.is_symlink()):
        return None, {}
    store.prepare(creating=False)
    _, state = store.replay()
    project = state["project"]
    require(project is not None, "Claude monitoring requires an initialized workspace")
    bindings = defaultdict(list)
    for identifier, agent in state["agents"].items():
        if agent.get("provider") in SESSION_PROVIDERS and _session_id(agent.get("session_ref")):
            bindings[agent["session_ref"]].append(identifier)
    # The ledger distinguishes provider labels. Refuse cross-label duplicate claims.
    return project["id"], {session: owners[0] for session, owners in bindings.items() if len(owners) == 1}


def _signal(payload, root):
    if (not isinstance(payload, dict) or not _session_id(payload.get("session_id"))
            or payload.get("agent_id") is not None):
        return None
    event = payload.get("hook_event_name")
    if not isinstance(event, str):
        return None
    if event == "Notification":
        notification = payload.get("notification_type")
        signal = NOTIFICATIONS.get(notification) if isinstance(notification, str) else None
    else:
        signal = EVENTS.get(event)
    cwd = payload.get("cwd")
    if signal is None or not isinstance(cwd, str):
        return None
    try:
        path = Path(cwd)
        if not path.is_absolute() or ".." in path.parts or not path.is_relative_to(root):
            return None
        if not path.resolve(strict=True).is_relative_to(root):
            return None
        if not path.is_dir():
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return payload["session_id"], signal


def _cached(journal, project, sessions):
    payload = read(journal.path / CACHE, None)
    if payload is None:
        return {}
    require(isinstance(payload, dict) and type(payload.get("schema_version")) is int
            and payload["schema_version"] == 1 and payload.get("project_id") == project
            and isinstance(payload.get("sessions"), dict), "Invalid Claude observation cache")
    rows = {}
    for session_id in sessions.keys() & payload["sessions"].keys():
        item = payload["sessions"][session_id]
        if not isinstance(item, dict) or item.get("agent_id") != sessions[session_id]:
            continue
        signal = item.get("last_event")
        if not isinstance(signal, str) or signal not in SIGNALS:
            continue
        observed_at = item.get("observed_at")
        try:
            timestamp(observed_at)
        except (ValueError, TypeError):
            continue
        rows[session_id] = {"agent_id": sessions[session_id],
                            "last_event": signal, "observed_at": observed_at}
    return rows


@contextmanager
def _writer(journal):
    import fcntl

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(journal.path, flags)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def record(root, payload, *, now=None):
    """Save one validated signal with local receipt time. Never acts on hook content."""
    require(os.name == "posix", "Recording Claude observations requires a POSIX host")
    observed_at = now if now is not None else utc_now()
    current = timestamp(observed_at)
    journal = _journal(root)
    observation = _signal(payload, journal.store.root)
    if observation is None:
        return False
    session_id, signal = observation
    project, sessions = _registration(journal, required=True)
    if session_id not in sessions:
        return False
    journal.prepare()
    with _writer(journal):
        actual_project, actual_sessions = _registration(journal, required=True)
        if actual_project != project or actual_sessions.get(session_id) != sessions[session_id]:
            return False
        rows = _cached(journal, project, actual_sessions)
        previous = rows.get(session_id)
        if previous is not None and timestamp(previous["observed_at"]) >= current:
            return False
        rows[session_id] = {"agent_id": actual_sessions[session_id],
                            "last_event": signal, "observed_at": observed_at}
        replace(journal.path / CACHE, {"schema_version": 1, "project_id": project, "sessions": rows})
    return True


def summary(root, *, now=None, max_age_seconds=900):
    """Project registered Claude signals without writing runtime state."""
    require(type(max_age_seconds) is int and max_age_seconds > 0, "Positive freshness limit required")
    current = timestamp(now if now is not None else utc_now())
    journal = _journal(root)
    project, sessions = _registration(journal)
    cached = _cached(journal, project, sessions) if project is not None else {}
    rows = []
    last_observed = None
    for session_id, agent_id in sorted(sessions.items()):
        record = cached.get(session_id)
        item = {"session_id": session_id, "agent_id": agent_id, "state": "unobserved",
                "observed_at": None, "age_seconds": None, "last_event": None, "attention": None}
        if record:
            observed = timestamp(record["observed_at"])
            age = (current - observed).total_seconds()
            if age >= 0:
                state = "current" if age < max_age_seconds else "stale"
                signal = record["last_event"]
                item.update(state=state, observed_at=record["observed_at"], age_seconds=age,
                            last_event=signal)
                if state == "current" and signal == "permission_prompt_observed":
                    item["attention"] = signal
                last_observed = max(last_observed, observed) if last_observed is not None else observed
        rows.append(item)
    fresh = sum(row["state"] == "current" for row in rows)
    stale = sum(row["state"] == "stale" for row in rows)
    unobserved = len(rows) - fresh - stale
    state = ("current" if fresh and fresh == len(rows) else "partial" if fresh else
             "stale" if stale else "unobserved")
    return {"source": SOURCE, "project_id": project, "state": state, "registered": len(rows),
            "fresh": fresh, "stale": stale, "unobserved": unobserved,
            "last_observed_at": last_observed.isoformat().replace("+00:00", "Z") if last_observed else None,
            "max_age_seconds": max_age_seconds, "sessions": rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("record")
    status = commands.add_parser("status")
    status.add_argument("--max-age", type=int, default=900)
    args = parser.parse_args(argv)
    if args.command == "record":
        try:
            body = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
            if len(body) <= MAX_INPUT_BYTES:
                record(args.root, json.loads(body))
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError):
            # Telemetry never blocks, steers, or emits hook diagnostics into Claude.
            pass
        return 0
    try:
        print(json.dumps(summary(args.root, max_age_seconds=args.max_age), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        parser.exit(2, "Claude monitoring status unavailable\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
