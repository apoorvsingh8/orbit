"""Bounded resumable notifications for the local command console."""

from contextlib import closing
from hashlib import sha256
import os
import re
import sqlite3

from .service_store import safe_path


RETENTION = 512
PAGE = 64
CURSOR = re.compile(r"([a-f0-9]{24})\.([0-9]{1,19})")
DATABASE = "event-feed.sqlite3"


def _database(store):
    parent = safe_path(store.directory / "commands")
    path = safe_path(parent / DATABASE)
    for suffix in ("-journal", "-wal", "-shm"):
        safe_path(path.with_name(path.name + suffix))
    return path


def append(store, action, state, status):
    """Record an invalidation after the durable command reply is saved."""
    path = _database(store)
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS events
                      (id INTEGER PRIMARY KEY AUTOINCREMENT,
                       action TEXT NOT NULL, state TEXT NOT NULL, status INTEGER NOT NULL)""")
        inserted = db.execute(
            "INSERT INTO events(action, state, status) VALUES (?, ?, ?)", (action, state, status)
        )
        db.execute("DELETE FROM events WHERE id <= ?", (inserted.lastrowid - RETENTION,))


def notify(store, action, state, status):
    try:
        append(store, action, state, status)
    except (OSError, ValueError, sqlite3.Error):
        # The command or service record is authoritative if the optional feed cannot write.
        return False
    return True


def _window(store, after):
    path = _database(store)
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.execute("BEGIN")
            first, last = db.execute("SELECT min(id), max(id) FROM events").fetchone()
            if first is None or after is None or not first - 1 <= after <= last:
                return first, last or 0, []
            rows = db.execute(
                "SELECT id, action, state, status FROM events WHERE id > ? ORDER BY id LIMIT ?",
                (after, PAGE),
            ).fetchall()
            return first, last, rows
    except sqlite3.OperationalError:
        if not path.exists():
            return None, 0, []
        raise


def read_events(store, project_id, previous=None):
    """Return an initial cursor, a reset, or a bounded page of scoped metadata."""
    prefix = sha256(os.fsencode(store.root)).hexdigest()[:24]
    match = CURSOR.fullmatch(previous) if previous else None
    after = int(match[2]) if match and match[1] == prefix else None
    first, last, rows = _window(store, after)

    def event(name, number, **details):
        cursor = f"{prefix}.{number}"
        return name, {"schema_version": 1, "project_id": project_id, "cursor": cursor, **details}

    if previous is None:
        return [event("ready", last)]
    if after is None or after > last or (first is not None and after < first - 1):
        return [event("reset", last)]
    return [event("update", number, action=action, state=state, status=status)
            for number, action, state, status in rows]
