"""Atomic canonical events and a rebuildable SQLite projection."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from .portability import is_link
from .model import apply_event, new_state, relative_path, require, utc_now


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        require(self.root.is_dir(), "Workspace must be a directory")
        self.directory = self.root / ".project-os"
        self.events = self.directory / "events"

    def workspace_path(self, path):
        normalized = relative_path(path)
        target = (self.root / normalized).resolve()
        resolved = target.relative_to(self.root).as_posix() if target.is_relative_to(self.root) else ".."
        relative_path(resolved)
        return target

    def prepare(self, creating):
        require(not is_link(self.directory) and not is_link(self.events),
                "Project storage cannot be a symlink")
        if creating:
            if self.directory.exists() and not self.events.is_dir():
                require(not any(self.directory.iterdir()), "Existing project storage has unknown contents")
            self.events.mkdir(parents=True, exist_ok=True)
        require(self.events.is_dir(), "No Project OS workspace at this path")

    def replay(self):
        state = new_state()
        sequence = 0
        for file in sorted(self.events.glob("*.json")):
            sequence += 1
            require(file.name == f"{sequence:012d}.json" and not is_link(file),
                    f"Unexpected event file {file.name}")
            record = json.loads(file.read_text(encoding="utf-8"))
            require(record["schema_version"] == 1 and record["sequence"] == sequence,
                    f"Unsupported version or sequence in {file.name}")
            apply_event(state, record)
        return sequence, state

    def transact(self, mutation=None, creating=False, inspect=None):
        self.prepare(creating)
        cache = self.directory / "cache.sqlite3"
        require(all(not is_link(path) for path in self.directory.glob("cache.sqlite3*")),
                "Project cache cannot be a symlink")
        with closing(sqlite3.connect(cache, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            sequence, state = self.replay()
            require(creating or state["project"] is not None, "Workspace is incomplete")
            result = inspect(state) if inspect else None
            record = None
            if mutation:
                kind, data = mutation(state)
                sequence += 1
                record = {"schema_version": 1, "sequence": sequence, "at": utc_now(),
                          "kind": kind, "data": data}
                apply_event(state, record)
                result = record
            db.execute("CREATE TABLE IF NOT EXISTS projection "
                       "(id INTEGER PRIMARY KEY, sequence INTEGER NOT NULL, data TEXT NOT NULL)")
            db.execute("INSERT OR REPLACE INTO projection VALUES (1, ?, ?)", (sequence, encode(state)))
            if record:
                self.write_event(sequence, record)
        return state, result

    def write_event(self, sequence, record):
        target = self.events / f"{sequence:012d}.json"
        with NamedTemporaryFile(dir=self.events, prefix=".event-", delete=False,
                                mode="w", encoding="utf-8", newline="\n") as staged:
            temporary = Path(staged.name)
            try:
                staged.write(encode(record))
                staged.flush()
                os.fsync(staged.fileno())
                staged.close()
                os.link(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        if os.name == "posix":
            descriptor = os.open(self.events, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
