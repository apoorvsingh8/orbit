"""Local registry for explicit Orbit enrollment and ID-based selection."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from urllib.parse import quote

from project_os.model import identifier, require, utc_now
from project_os.service_store import ServiceJournal, replace, safe_path


REGISTRY_NAME = "projects.json"
LOCK_NAME = "projects-writer.sqlite3"
CREATION_EVENT = "000000000001.json"


def _regular_file(path):
    safe_path(path)
    if path.exists():
        require(stat.S_ISREG(path.lstat().st_mode), f"Expected a regular file: {path.name}")
    return path


def _identity(root, project_id=None):
    """Check the workspace's immutable creation event without building a cache."""
    require(root.resolve(strict=True) == root, "Workspace root is no longer canonical")
    metadata = root.stat()
    require(stat.S_ISDIR(metadata.st_mode), "Workspace root must be a directory")
    if hasattr(os, "geteuid"):
        require(metadata.st_uid == os.geteuid(), "Workspace must be owned by the current user")
    else:
        require(os.access(root, os.R_OK | os.W_OK), "Workspace must be accessible to the current user")

    storage = safe_path(root / ".project-os")
    events = safe_path(storage / "events")
    require(events.is_dir(), "Workspace has no Orbit event directory")
    marker = _regular_file(events / CREATION_EVENT)
    require(marker.is_file(), "Workspace has no Orbit creation event")
    body = marker.read_bytes()
    event = json.loads(body.decode("utf-8"))
    require(isinstance(event, dict) and type(event.get("schema_version")) is int
            and event["schema_version"] == 1 and type(event.get("sequence")) is int
            and event["sequence"] == 1 and event.get("kind") == "project.created"
            and isinstance(event.get("data"), dict), "Invalid Orbit creation event")
    marker_id = event["data"].get("id")
    identifier(marker_id)
    require(project_id is None or marker_id == project_id, "Workspace project ID does not match enrollment")
    return {
        "device": metadata.st_dev,
        "inode": metadata.st_ino,
        "creation_sha256": hashlib.sha256(body).hexdigest(),
    }


def _load_records(path):
    path = _regular_file(path)
    if not path.exists():
        return {}
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(snapshot, dict) and type(snapshot.get("schema_version")) is int
            and snapshot["schema_version"] == 1 and isinstance(snapshot.get("projects"), list),
            "Invalid project registry")
    records = {}
    roots = set()
    for row in snapshot["projects"]:
        require(isinstance(row, dict) and set(row) == {"id", "root", "enrolled_at", "identity"},
                "Invalid project enrollment")
        identifier(row["id"])
        require(isinstance(row["root"], str) and Path(row["root"]).is_absolute()
                and isinstance(row["enrolled_at"], str), "Invalid project address")
        identity = row["identity"]
        require(isinstance(identity, dict) and set(identity) == {"device", "inode", "creation_sha256"}
                and all(type(identity[key]) is int and identity[key] >= 0 for key in ("device", "inode"))
                and isinstance(identity["creation_sha256"], str)
                and re.fullmatch(r"[0-9a-f]{64}", identity["creation_sha256"]),
                "Invalid workspace identity")
        require(row["id"] not in records and row["root"] not in roots, "Duplicate project enrollment")
        records[row["id"]] = row
        roots.add(row["root"])
    return records


def _local_record(row):
    return {key: row[key] for key in ("id", "root", "enrolled_at")}


CATALOG = "workspace-catalog.json"


def record_setup(installation, workspace, key, *, standalone=False):
    """Called only under the installation setup lock. Never scan for project folders."""
    path = installation / CATALOG
    rows = _load_records(path)
    preference = installation / ("standalone-" + hashlib.sha256(os.fsencode(workspace)).hexdigest())
    _regular_file(preference)
    if standalone is True:
        replace(preference, {"standalone": True})
    elif standalone is False:
        preference.unlink(missing_ok=True)
    standalone = preference.exists()
    existing = rows.get(key)
    if existing and Path(existing["root"]) != workspace:
        return {"status": "conflict", "id": key, "reason": "Another workspace uses this project ID"}
    if standalone:
        if existing:
            del rows[key]
            ProjectRegistry._save(path, rows)
        return {"status": "standalone"}
    identity = _identity(workspace, key)
    if existing and existing["identity"] != identity:
        return {"status": "conflict", "id": key, "reason": "Workspace identity changed"}
    if not existing:
        if any(Path(row["root"]) == workspace for row in rows.values()):
            return {"status": "conflict", "id": key, "reason": "Workspace already listed under another ID"}
        rows[key] = {"id": key, "root": str(workspace), "enrolled_at": utc_now(), "identity": identity}
        ProjectRegistry._save(path, rows)
    return {"status": "listed", "id": key, "count": len(rows)}


class ProjectRegistry:
    """Manage independent project enrollments under an explicit local host."""

    def __init__(self, host_root):
        self.journal = ServiceJournal(host_root)
        self._host_identity = _identity(self.journal.store.root)

    @property
    def _file(self):
        require(_identity(self.journal.store.root) == self._host_identity, "Registry host workspace changed")
        return safe_path(self.journal.path) / REGISTRY_NAME

    @contextmanager
    def _writer(self):
        path = self._file
        self.journal.prepare()
        lock = _regular_file(path.parent / LOCK_NAME)
        for sidecar in path.parent.glob(f"{LOCK_NAME}-*"):
            _regular_file(sidecar)
        with closing(sqlite3.connect(lock, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield path, _load_records(path)

    @staticmethod
    def _save(path, records):
        rows = [records[key] for key in sorted(records)]
        replace(path, {"schema_version": 1, "projects": rows})
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)

    def enroll(self, project_id, path):
        """Enroll an initialized workspace via an explicit local path."""
        identifier(project_id)
        root = Path(path).resolve(strict=True)
        with self._writer() as (registry_path, records):
            require(project_id not in records, f"Project {project_id!r} is already registered")
            for row in records.values():
                other = Path(row["root"])
                require(not root.is_relative_to(other) and not other.is_relative_to(root),
                        "Registered workspace roots cannot overlap")
            identity = _identity(root, project_id)
            require(not any((row["identity"]["device"], row["identity"]["inode"])
                            == (identity["device"], identity["inode"]) for row in records.values()),
                    "Workspace directory is already registered")
            row = {"id": project_id, "root": str(root), "enrolled_at": utc_now(), "identity": identity}
            records[project_id] = row
            self._save(registry_path, records)
            return _local_record(row)

    def _discovered(self):
        # Only installed code can resolve this index. A checkout cannot nominate an index.
        release = Path(__file__).resolve().parents[2]
        if release.parent.name != "releases" or not re.fullmatch(r"[0-9a-f]{64}", release.name):
            return {}
        installation = release.parent.parent
        if not (installation / "installation.json").is_file():
            return {}
        rows = _load_records(installation / CATALOG)
        root = self.journal.store.root
        if not any(r["root"] == str(root) and r["identity"] == self._host_identity for r in rows.values()):
            return {}
        hidden = _load_records(self._file.with_name("hidden-projects.json"))
        return {key: row for key, row in rows.items()
                if not Path(row["root"]).is_relative_to(root) and not root.is_relative_to(Path(row["root"]))
                and row != hidden.get(key)}

    def list(self, *, explicit_only=False):
        records = _load_records(self._file)
        if not explicit_only:
            records = {**self._discovered(), **records}
        return [_local_record(records[key]) for key in sorted(records)]

    def public_projects(self):
        return [{"id": row["id"], "status_url": f"/api/v1/projects/{quote(row['id'], safe='')}/status"}
                for row in self.list()]

    @staticmethod
    def _select(records, project_id):
        require(project_id in records, f"Project {project_id!r} is not registered")
        row = records[project_id]
        root = Path(row["root"])
        try:
            identity = _identity(root, project_id)
        except (OSError, ValueError, RuntimeError) as error:
            raise ValueError(f"Cannot confirm enrolled workspace for project {project_id!r}") from error
        require(identity == row["identity"], f"Workspace identity changed for project {project_id!r}")
        return root

    def select(self, project_id):
        """Resolve a confirmed enrollment by ID."""
        identifier(project_id)
        records = _load_records(self._file)
        if project_id not in records:
            records = self._discovered()
        return self._select(records, project_id)

    def remove(self, project_id):
        identifier(project_id)
        with self._writer() as (registry_path, records):
            discovered = self._discovered().get(project_id)
            require(project_id in records or discovered, f"Project {project_id!r} is not registered")
            if discovered:
                path = registry_path.with_name("hidden-projects.json")
                hidden = _load_records(path)
                hidden[project_id] = discovered
                self._save(path, hidden)
            removed = records.pop(project_id, discovered)
            self._save(registry_path, records)
            return _local_record(removed)

    def tick(self, project_id, *, interval=15):
        """Take one monitor sample. Queue execution and recovery are excluded."""
        from project_os.service import tick, validate_interval

        identifier(project_id)
        interval = validate_interval(interval)
        with self._writer() as (_, records):
            root = self._select(records, project_id)
            journal = ServiceJournal(root)
            journal.prepare()
            with journal.runner():
                self._select(records, project_id)
                return tick(journal, "monitor", interval)
