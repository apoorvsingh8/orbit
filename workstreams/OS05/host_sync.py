"""Observe registered Codex Desktop threads through a metadata-only host bridge."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from time import sleep

from project_os.store import Store
from project_os.service_store import replace


SOURCE = "codex_desktop"
APP_SERVER_SOURCE = "codex_app_server"
SOURCES = (SOURCE, APP_SERVER_SOURCE)
STATUSES = {"notLoaded", "idle", "systemError", "active"}
FLAGS = {"waitingOnApproval", "waitingOnUserInput"}
THREAD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z")


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _time(value):
    if not isinstance(value, str) or not TIMESTAMP.fullmatch(value):
        raise ValueError("host observations require a UTC ISO 8601 timestamp with Z")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise ValueError("invalid host observation timestamp") from None


def _read(path, default):
    if path.is_symlink():
        raise ValueError("host sync paths cannot be symlinks")
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError):
        raise ValueError("invalid host sync JSON") from None


def _id(value):
    return isinstance(value, str) and bool(THREAD_ID.fullmatch(value))


def _registry(root):
    store = Store(root)
    store.prepare(creating=False)
    _, state = store.replay()
    if not state["project"]:
        raise ValueError("host sync requires an initialized workspace")
    directory = store.root / "registry"
    if directory.is_symlink():
        raise ValueError("host sync registry cannot be a symlink")
    authored = _read(directory / "workstreams.yaml", {"workstreams": []})
    rows = {row.get("thread_ref") for row in authored["workstreams"] if _id(row.get("thread_ref"))}
    rows.update(agent["session_ref"] for agent in state["agents"].values()
                if agent.get("provider") == "codex" and _id(agent.get("session_ref")))
    return state["project"]["id"], rows, directory


def targets(root):
    """Return the exact registered IDs a Desktop host may poll for this workspace."""
    project_id, registered, _ = _registry(root)
    return {"schema_version": 1, "project_id": project_id, "source": SOURCE,
            "thread_ids": sorted(registered)}


def _signals(status, flags):
    if not isinstance(status, str) or status not in STATUSES or not isinstance(flags, list):
        raise ValueError("invalid host thread status or flags")
    filtered = sorted({flag for flag in flags if isinstance(flag, str) and flag in FLAGS})
    return status, filtered if status == "active" else []


def _point(observation):
    return {key.removeprefix("thread_"): observation[key]
            for key in ("thread_status", "thread_flags", "thread_observed_at")}


def _transition(value, latest):
    if not isinstance(value, dict):
        return None
    points = []
    for key in ("before", "after"):
        point = value.get(key)
        if not isinstance(point, dict):
            return None
        observed_at = point.get("observed_at")
        _time(observed_at)
        status, flags = _signals(point.get("status"), point.get("flags"))
        points.append({"observed_at": observed_at, "status": status, "flags": flags})
    before, after = points
    if (_time(before["observed_at"]) < _time(after["observed_at"]) <= _time(latest["observed_at"])
            and (before["status"], before["flags"]) != (after["status"], after["flags"])
            and (after["status"], after["flags"]) == (latest["status"], latest["flags"])):
        return {"before": before, "after": after}
    return None


def _cache(path, project_id, registered):
    result = {}
    raw = _read(path, {})
    if not isinstance(raw, dict):
        raise ValueError("invalid host cache")
    for thread_id in registered & raw.keys():
        item = raw[thread_id]
        if (not isinstance(item, dict) or item.get("thread_source") not in (None, *SOURCES)
                or item.get("thread_project_id") not in (None, project_id)
                or (item.get("thread_source") in SOURCES and item.get("thread_project_id") != project_id)):
            continue
        try:
            at = item.get("thread_observed_at")
            _time(at)
            status, flags = _signals(item.get("thread_status"), item.get("thread_flags"))
        except ValueError:
            continue
        row = {"thread_status": status, "thread_flags": flags, "thread_observed_at": at}
        if item.get("thread_source") in SOURCES:
            row.update(thread_source=item["thread_source"], thread_project_id=project_id)
            try:
                previous_transition = _transition(item.get("thread_transition"), _point(row))
            except ValueError:
                previous_transition = None
            if previous_transition:
                row["thread_transition"] = previous_transition
        result[thread_id] = row
    return result


def _samples(payload, project_id, registered, current):
    if (not isinstance(payload, dict) or type(payload.get("schema_version")) is not int
            or payload["schema_version"] != 1 or payload.get("project_id") != project_id
            or payload.get("source") not in SOURCES or not isinstance(payload.get("samples"), list)):
        raise ValueError("invalid host observation envelope or project mismatch")
    entries = {}
    for sample in payload["samples"]:
        if not isinstance(sample, dict):
            raise ValueError("invalid host observation sample")
        thread_id = sample.get("thread_id")
        if not _id(thread_id) or thread_id not in registered:
            raise ValueError("host observation references an unregistered thread")
        if thread_id in entries:
            raise ValueError("duplicate host observation thread")
        at = sample.get("observed_at")
        if _time(at) > current:
            raise ValueError("host observation time is in the future")
        status, flags = _signals(sample.get("status"), sample.get("flags", []))
        entries[thread_id] = {"thread_project_id": project_id, "thread_source": payload["source"],
                              "thread_observed_at": at, "thread_status": status, "thread_flags": flags}
    return entries


def ingest(root, payload, *, now=None):
    """Persist only fresh-in-order, registered, allowlisted Desktop metadata."""
    if os.name != "posix":
        raise ValueError("Recording Desktop observations requires a POSIX host")
    import fcntl

    current = _time(now or _now())
    project_id, registered, directory = _registry(root)
    entries = _samples(payload, project_id, registered, current)
    if not entries:
        return {"project_id": project_id, "accepted": 0, "ignored": 0}

    directory.mkdir(exist_ok=True)
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        actual_project, registered, directory = _registry(root)
        entries = _samples(payload, actual_project, registered, current)
        path = directory / "observations.local.yaml"
        merged = _cache(path, project_id, registered)
        accepted = 0
        for thread_id, item in entries.items():
            previous = merged.get(thread_id)
            if previous and previous.get("thread_source") in SOURCES:
                previous_source = previous["thread_source"]
                if previous_source == SOURCE and item["thread_source"] != SOURCE:
                    continue
                if previous_source == item["thread_source"]:
                    if _time(item["thread_observed_at"]) <= _time(previous["thread_observed_at"]):
                        continue
                    before, after = _point(previous), _point(item)
                    if (before["status"], before["flags"]) != (after["status"], after["flags"]):
                        item["thread_transition"] = {"before": before, "after": after}
                    elif "thread_transition" in previous:
                        item["thread_transition"] = previous["thread_transition"]
            merged[thread_id] = item
            accepted += 1
        if accepted:
            replace(path, merged)
    finally:
        os.close(descriptor)
    return {"project_id": project_id, "accepted": accepted, "ignored": len(entries) - accepted}


def _coverage(threads):
    fresh = sum(thread["state"] == "current" for thread in threads)
    stale = sum(thread["state"] == "stale" for thread in threads)
    unobserved = len(threads) - fresh - stale
    state = "current" if fresh and not (stale or unobserved) else "partial" if fresh else (
        "stale" if stale else "unobserved"
    )
    return {"state": state, "registered": len(threads), "fresh": fresh, "stale": stale,
            "unobserved": unobserved}


def host_status(root, *, now, max_age_seconds):
    """Evaluate read freshness without writing observations or polling the host."""
    if type(max_age_seconds) is not int or max_age_seconds <= 0:
        raise ValueError("host observation max age must be a positive integer")
    current = _time(now)
    store = Store(root)
    if not store.events.exists() and not (store.directory.is_symlink() or store.events.is_symlink()):
        project_id, registered, rows = None, set(), {}
    else:
        project_id, registered, directory = _registry(store.root)
        rows = _cache(directory / "observations.local.yaml", project_id, registered)
    latest = None
    threads = []
    sources = set()
    for thread_id in sorted(registered):
        entry = rows.get(thread_id, {})
        if entry.get("thread_source") not in SOURCES or _time(entry["thread_observed_at"]) > current:
            threads.append({"thread_id": thread_id, "state": "unobserved"})
            continue
        sources.add(entry["thread_source"])
        at = _time(entry["thread_observed_at"])
        age = (current - at).total_seconds()
        latest = max(latest, at) if latest is not None else at
        state = "stale" if age > max_age_seconds else "current"
        threads.append({"thread_id": thread_id, "state": state, "age_seconds": age,
                        "status": entry["thread_status"], "observed_at": entry["thread_observed_at"],
                        "source": entry["thread_source"],
                        "flags": entry["thread_flags"], "needs_attention": bool(entry["thread_flags"]),
                        "last_transition": entry.get("thread_transition")})
    desktop = [row if row.get("source") == SOURCE else {"state": "unobserved"}
               for row in threads]
    desktop_times = [_time(row["observed_at"]) for row in desktop if "observed_at" in row]
    desktop_latest = max(desktop_times, default=None)
    source = next(iter(sources)) if len(sources) == 1 else "mixed" if sources else None
    return {"project_id": project_id, "source": source, **_coverage(threads),
            "last_observed_at": latest.isoformat().replace("+00:00", "Z") if latest else None,
            "age_seconds": (current - latest).total_seconds() if latest else None,
            "max_age_seconds": max_age_seconds, "threads": threads,
            "desktop": {
                **_coverage(desktop),
                "last_observed_at": desktop_latest.isoformat().replace("+00:00", "Z")
                if desktop_latest else None,
                "age_seconds": (current - desktop_latest).total_seconds() if desktop_latest else None,
            }}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("targets")
    commands.add_parser("ingest")
    status = commands.add_parser("status")
    status.add_argument("--max-age", type=int, default=900)
    for name in ("poll", "watch"):
        poll = commands.add_parser(name)
        poll.add_argument("--socket", type=Path)
        poll.add_argument("--timeout", type=int, default=8)
        if name == "watch":
            poll.add_argument("--interval", type=int, default=60)
    args = parser.parse_args(argv)
    try:
        if args.command == "targets":
            result = targets(args.root)
        elif args.command == "ingest":
            result = ingest(args.root, json.load(sys.stdin))
        elif args.command == "status":
            result = host_status(args.root, now=_now(), max_age_seconds=args.max_age)
        else:
            from .host_poll import poll

            if args.command == "watch":
                if not 1 <= args.interval <= 3600:
                    raise ValueError("invalid host poll interval")
                while True:
                    print(json.dumps(poll(args.root, socket=args.socket, timeout=args.timeout),
                                     sort_keys=True), flush=True)
                    sleep(args.interval)
            result = poll(args.root, socket=args.socket, timeout=args.timeout)
    except KeyboardInterrupt:
        return
    except (ValueError, OSError, KeyError, TypeError):
        parser.exit(2, "host-sync: invalid workspace or observation input\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
