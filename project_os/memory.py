"""Project-local memory, bounded source retrieval and portable checkpoints."""

from contextlib import ExitStack, contextmanager
from datetime import timedelta
from hashlib import sha256
import json
import os
from pathlib import PurePosixPath
import re
import stat

from workstreams.OS05 import knowledge

from .model import identifier, require, utc_now
from .service_store import ServiceJournal, read, replace, timestamp

VERSION = 1
MEMORY_FILE = "memory.json"
TEXT_LIMIT = 8000
SOURCE_LIMIT = 256 * 1024
MAX_RECORDS = 1000
MAX_RESULTS = 20
TEXT_KINDS = {"knowledge", "preference", "decision", "summary"}
FILE_TYPES = {
    "document": {".md", ".txt", ".rst", ".adoc"},
    "code": {".py", ".js", ".mjs", ".ts", ".tsx", ".css", ".html", ".go", ".rs",
             ".swift", ".kt", ".java", ".rb", ".c", ".h", ".cpp", ".sql", ".sh"},
}
BANNED_PATH = re.compile(r"(?:secret|credential|transcript|private[_-]?key|api[_-]?key)", re.I)
SECRET_TEXT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk-[\w-]{16,}|gh[pousr]_[\w]{16,}|AKIA[A-Z0-9]{16})\b"
    r"|\b(?:password|api[_-]?key|access[_-]?token)\s*[:=]\s*['\"]?[^\s'\"]{8,}", re.I
)
MUTATIONS = {"add", "approve", "access", "revoke", "delete", "checkpoint", "delete-checkpoint", "purge"}
READ_ACTIONS = {"status", "list", "search", "context", "resume", "export-preview", "export", "workflow-preview"}


def _shape(value, required=(), optional=()):
    require(isinstance(value, dict) and set(required) <= value.keys()
            and value.keys() <= set(required) | set(optional), "Invalid memory fields")


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def _text(value, limit=TEXT_LIMIT):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit and len(value) <= limit
            and "\x00" not in value, "Invalid memory text")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError("Invalid memory text") from None
    require(not SECRET_TEXT.search(value), "Potential credentials are ineligible for project memory")
    return value


def _choice(value, allowed):
    require(isinstance(value, str) and value in allowed, "Unsupported memory option")
    return value


def _ids(values):
    require(isinstance(values, list) and len(values) <= MAX_RESULTS, "Invalid memory ID list")
    for value in values:
        identifier(value)
    require(len(set(values)) == len(values), "Duplicate memory IDs")
    return values


def _scope(value, ledger):
    _shape(value, optional=("workstream_id", "task_id"))
    for name in value.values():
        identifier(name)
    if "task_id" in value:
        require("workstream_id" in value and value["task_id"] in ledger["tasks"],
                "Memory task scope requires an existing task and a workstream")
    return dict(value)


def _inside(candidate, requested):
    return all(requested.get(name) == value for name, value in candidate.items())


def _path(value):
    require(isinstance(value, str), "Invalid memory source path")
    knowledge._path(value)
    path = PurePosixPath(value)
    require(not any(BANNED_PATH.search(part) for part in path.parts), "Restricted memory source path")
    return path


def _source(root, path):
    """Read one approved relative path without following symlinks or special files."""
    with ExitStack() as stack:
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        descriptor = os.open(root, directory_flags)
        stack.callback(os.close, descriptor)
        for part in path.parts[:-1]:
            descriptor = os.open(part, directory_flags, dir_fd=descriptor)
            stack.callback(os.close, descriptor)
        file_descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                  dir_fd=descriptor)
        with os.fdopen(file_descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_size <= SOURCE_LIMIT,
                    "Memory source must be a bounded regular file")
            data = stream.read(SOURCE_LIMIT + 1)
    require(len(data) <= SOURCE_LIMIT, "Memory source exceeds size limit")
    try:
        content = data.decode("utf-8")
    except UnicodeError:
        raise ValueError("Memory source must be UTF-8") from None
    require("\x00" not in content and not SECRET_TEXT.search(content), "Restricted memory source")
    return content, sha256(data).hexdigest()


def _pin(root, value, file_kind=None):
    path = _path(value)
    allowed = FILE_TYPES.get(file_kind, FILE_TYPES["document"] | FILE_TYPES["code"])
    require(path.suffix.casefold() in allowed, "Unsupported memory source type")
    try:
        _, digest = _source(root, path)
    except OSError:
        raise ValueError("Memory source is unavailable") from None
    return {"path": value, "sha256": digest}


def _matches(root, pin):
    try:
        return _source(root, _path(pin["path"]))[1] == pin["sha256"]
    except (OSError, ValueError):
        return False


@contextmanager
def _writer(journal):
    require(os.name == "posix", "Memory writes require a POSIX host")
    import fcntl

    journal.prepare()
    directory = os.open(journal.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        yield
    finally:
        os.close(directory)


def _load(journal, project):
    empty = {"schema_version": VERSION, "project_id": project, "records": {}, "checkpoints": {}}
    state = read(journal.path / MEMORY_FILE, empty)
    require(isinstance(state, dict) and state.get("schema_version") == VERSION
            and state.get("project_id") == project and isinstance(state.get("records"), dict)
            and isinstance(state.get("checkpoints"), dict), "Invalid project memory store identity")
    return state


def _fresh(record, now):
    return record.get("expires_at") is None or timestamp(record["expires_at"]) > timestamp(now)


def _metadata(record):
    return {field: record[field] for field in ("id", "key", "kind", "scope", "status", "revision")
            if field in record}


def _receipt(record):
    return {"record": {field: record[field] for field in ("id", "status", "revision")}}


def _visible(record, scope, now, *, active=True, reader=None):
    permitted = {"active"} if active else {"active", "proposed"}
    if (record.get("visibility") != "project" or record.get("status") not in permitted
            or not _inside(record["scope"], scope) or not _fresh(record, now)):
        return False
    readers = record.get("readers", [])
    if readers:
        return reader in readers
    return reader is None or not record["scope"] or "task_id" in record["scope"]


def _add(root, state, ledger, payload, now):
    _shape(payload, ("id", "kind"), ("key", "scope", "visibility", "text", "path",
                                     "consent", "evidence", "supersedes", "retention_days", "readers"))
    identifier(payload["id"])
    record_id = payload["id"]
    require(record_id not in state["records"] and len(state["records"]) < MAX_RECORDS,
            "Memory record already exists or capacity reached")
    key = _text(payload.get("key", record_id), limit=80).strip()
    require(key.isprintable(), "Invalid memory topic")
    kind = _choice(payload["kind"], TEXT_KINDS | FILE_TYPES.keys())
    visibility = _choice(payload.get("visibility", "local" if kind == "summary" else "project"),
                         {"project", "local"})
    scope = _scope(payload.get("scope", {}), ledger)
    days = payload.get("retention_days", 365)
    require(type(days) is int and 1 <= days <= 3650, "Memory retention must be 1 to 3650 days")
    evidence = payload.get("evidence", [])
    require(isinstance(evidence, list) and len(evidence) <= MAX_RESULTS, "Invalid evidence paths")
    readers = _ids(payload.get("readers", []))
    require(all(reader in ledger["agents"] for reader in readers), "Unknown memory reader")
    require(not readers or visibility == "project", "Local memory cannot grant worker access")
    supersedes = _ids(payload.get("supersedes", []))
    require(kind == "decision" or not supersedes, "Only reviewed decisions can supersede records")
    if kind == "summary":
        require(payload.get("consent") is True, "Conversation summaries require explicit consent")
    else:
        require("consent" not in payload, "Consent is specific to conversation summaries")
    record = {"id": record_id, "revision": 1, "kind": kind, "key": key, "scope": scope,
              "visibility": visibility, "status": "proposed" if kind == "decision" else "active",
              "created_at": now, "expires_at": (timestamp(now) + timedelta(days=days)).isoformat().replace("+00:00", "Z"),
              "evidence": [_pin(root, item) for item in evidence], "supersedes": supersedes,
              "readers": sorted(readers)}
    if kind in FILE_TYPES:
        require("text" not in payload, "Source records accept only a workspace-relative path")
        record["source"] = _pin(root, payload.get("path"), kind)
    else:
        require("path" not in payload, "Text records accept authored text")
        record["text"] = _text(payload.get("text"))
    state["records"][record_id] = record
    return _receipt(record)


def _record(state, payload, fields=()):
    _shape(payload, ("id", "expected_revision", *fields))
    identifier(payload["id"])
    record = state["records"].get(payload["id"])
    require(record is not None and type(payload["expected_revision"]) is int
            and payload["expected_revision"] == record["revision"], "Memory record or revision differs")
    return record


def _access(state, ledger, payload, now):
    record = _record(state, payload, ("readers", "visibility"))
    require(record["status"] in {"active", "proposed"} and _fresh(record, now),
            "A current memory record is required")
    visibility = _choice(payload["visibility"], {"project", "local"})
    readers = _ids(payload["readers"])
    require(all(reader in ledger["agents"] for reader in readers), "Unknown memory reader")
    require(not readers or visibility == "project", "Local memory cannot grant worker access")
    require(record.get("kind") != "decision" or record["status"] == "proposed"
            or visibility == record["visibility"], "Changing approved decision visibility requires a new review")
    record.update(readers=sorted(readers), visibility=visibility, revision=record["revision"] + 1)
    return _receipt(record)


def _approve(root, state, payload, now):
    record = _record(state, payload)
    require(record.get("kind") == "decision" and record["status"] == "proposed" and _fresh(record, now),
            "A current proposed decision is required")
    require(record["evidence"] and all(_matches(root, pin) for pin in record["evidence"]),
            "Decision requires current pinned evidence")
    for older_id in record["supersedes"]:
        old = state["records"].get(older_id, {})
        require(old.get("kind") in {"preference", "decision"} and old.get("status") == "active"
                and all(old.get(field) == record[field] for field in ("scope", "visibility", "key", "readers")),
                "Decision supersession must reference active guidance in the same scope and visibility")
    record.update(status="active", revision=record["revision"] + 1, reviewed_at=now)
    # Retire the superseded revisions permanently, even if this decision later expires.
    for older_id in record["supersedes"]:
        old = state["records"][older_id]
        old.update(status="retired", revision=old["revision"] + 1)
    return _receipt(record)


def _tombstone(record, status):
    return {"id": record["id"], "revision": record["revision"] + 1, "status": status}


def _exclude(state, payload, action):
    record = _record(state, payload)
    require(record["status"] in ({"active", "proposed", "retired"} if action == "revoke"
                                 else {"active", "proposed", "retired", "revoked"}),
            "Memory record is already excluded")
    state["records"][record["id"]] = _tombstone(record, "revoked" if action == "revoke" else "deleted")
    return _receipt(state["records"][record["id"]])


def _effective(state, scope, now, reader=None):
    groups = {}
    for record in state["records"].values():
        if _visible(record, scope, now, reader=reader):
            family = ("guidance" if record["kind"] in {"decision", "preference"} else record["kind"])
            groups.setdefault((family, record["key"]), []).append(record)
    for (family, key), rows in sorted(groups.items()):
        best = max((row["kind"] == "decision", len(row["scope"])) for row in rows)
        winners = sorted((row for row in rows if (row["kind"] == "decision", len(row["scope"])) == best),
                         key=lambda row: row["id"])
        values = {row.get("text", row.get("source", {}).get("sha256")) for row in winners}
        yield family, key, winners, len(values) > 1


def handoff_decisions(journal, project, accepted, reader, now):
    """Return active decisions whose exact task and evidence are eligible for handoff."""
    if not accepted:
        return []
    state = _load(journal, project)
    decisions = {}
    for row in state["records"].values():
        scope = row["scope"]
        task = scope.get("task_id")
        if (row["kind"] == "decision" and task in accepted and _visible(row, scope, now, reader=reader)
                and row["evidence"] and not SECRET_TEXT.search(row["text"])
                and all(accepted[task].get(pin["path"]) == pin["sha256"] for pin in row["evidence"])):
            decisions.setdefault((task, row["key"]), []).append(row)
    result = []
    for (task, _), rows in sorted(decisions.items()):
        if len({row["text"] for row in rows}) == 1:
            row = min(rows, key=lambda item: item["id"])
            result.append({"task": task, "decision": row["text"], "id": row["id"], "revision": row["revision"]})
    return result


def _snippet(content, query):
    for number, line in enumerate(content.splitlines(), 1):
        if query in line.casefold():
            offset = max(0, line.casefold().find(query) - 60)
            return number, line[offset:offset + 240]
    return None


def _project(root, record, query=None):
    row = _metadata(record)
    row["evidence"] = [{**pin, "verified": _matches(root, pin)} for pin in record["evidence"]]
    if "source" in record:
        if query is None:
            row["source"] = {**record["source"], "verified": _matches(root, record["source"])}
            return row
        try:
            content, digest = _source(root, _path(record["source"]["path"]))
        except (OSError, ValueError):
            return None
        if digest != record["source"]["sha256"]:
            return None
        match = _snippet(content, query)
        if match is None:
            return None
        number, excerpt = match
        row.update(excerpt=excerpt, citation={**record["source"], "line": number})
    else:
        if query is not None and query not in (record["text"] + " " + record["key"]).casefold():
            return None
        row["text"] = record["text"]
        row["record_ref"] = {"id": record["id"], "revision": record["revision"]}
    return row


def _context(root, state, scope, now, query=None, reader=None):
    groups = []
    count = 0
    for family, key, winners, conflict in _effective(state, scope, now, reader):
        found = []
        for record in winners:
            candidate = _project(root, record, query)
            if candidate is not None:
                found.append(candidate)
                count += 1
            if count >= MAX_RESULTS:
                break
        if found:
            groups.append({"family": family, "key": key, "status": "conflict" if conflict else "resolved",
                           "records": found})
        if count >= MAX_RESULTS:
            return {"groups": groups, "truncated": True}
    return {"groups": groups, "truncated": False}


def _snapshot(root, state, scope, now, reader=None):
    result = _context(root, state, scope, now, reader=reader)
    conflicts = any(group["status"] == "conflict" for group in result["groups"])
    outdated = any(
        any(not pin["verified"] for pin in row["evidence"])
        or ("source" in row and not row["source"]["verified"])
        for group in result["groups"] for row in group["records"]
    )
    return result, conflicts or outdated or result["truncated"]


def _checkpoint(root, state, ledger, payload, now):
    _shape(payload, ("id", "scope"), ("completed", "next_steps", "blocked", "artifacts", "retention_days", "reader"))
    key = payload["id"]
    identifier(key)
    require(key not in state["checkpoints"] and len(state["checkpoints"]) < MAX_RECORDS,
            "Checkpoint already exists or capacity reached")
    scope = _scope(payload["scope"], ledger)
    reader = payload.get("reader")
    if reader is not None:
        identifier(reader)
        require(reader in ledger["agents"], "Unknown checkpoint reader")
    require("task_id" in scope or ("workstream_id" in scope and reader is not None),
            "Checkpoint requires a task or a workstream with an explicit reader")
    markers = {field: _ids(payload.get(field, [])) for field in ("completed", "next_steps", "blocked")}
    for marker in (item for values in markers.values() for item in values):
        row = state["records"].get(marker)
        require(row is not None and _visible(row, scope, now, reader=reader), "Checkpoint references unavailable memory")
    artifacts = payload.get("artifacts", [])
    require(isinstance(artifacts, list) and len(artifacts) <= MAX_RESULTS, "Invalid checkpoint artifacts")
    days = payload.get("retention_days", 90)
    require(type(days) is int and 1 <= days <= 3650, "Checkpoint retention must be 1 to 3650 days")
    snapshot, review = _snapshot(root, state, scope, now, reader=reader)
    expiry = (timestamp(now) + timedelta(days=days)).isoformat().replace("+00:00", "Z")
    state["checkpoints"][key] = {"id": key, "scope": scope, "at": now, "digest": _digest(snapshot),
                                 "expires_at": expiry, "reader": reader,
                                 "artifacts": [_pin(root, path) for path in artifacts], **markers}
    return {"id": key, "status": "review_required" if review or markers["blocked"] else "ready"}


def _resume(root, state, ledger, payload, now, reader=None):
    _shape(payload, ("id",))
    identifier(payload["id"])
    checkpoint = state["checkpoints"].get(payload["id"])
    require(checkpoint is not None and _fresh(checkpoint, now)
            and checkpoint.get("reader") in (None, reader), "Unknown or expired checkpoint")
    scope = _scope(checkpoint["scope"], ledger)
    snapshot, review = _snapshot(root, state, scope, now, reader=reader)
    public = {"id": checkpoint["id"], "scope": scope, "at": checkpoint["at"]}
    for field in ("completed", "next_steps", "blocked"):
        items = [item for item in checkpoint[field] if item in state["records"]
                 and _visible(state["records"][item], scope, now, reader=reader)]
        public[field] = items
        review = review or len(items) != len(checkpoint[field])
    # Worker context cannot disclose independently ungranted artifact references.
    public["artifacts"] = ([pin for pin in checkpoint["artifacts"] if _matches(root, pin)]
                           if reader is None else [])
    review = (review or _digest(snapshot) != checkpoint["digest"] or bool(checkpoint["blocked"])
              or len(public["artifacts"]) != len(checkpoint["artifacts"]))
    return {"schema_version": VERSION, "project_id": state["project_id"], "checkpoint": public,
            "status": "review_required" if review else "ready",
            "context": snapshot if not review else {"groups": [], "truncated": snapshot["truncated"]}}


def _export(state, ledger, payload, now, preview):
    _shape(payload, ("ids",) if preview else ("ids", "digest"), ("scope",))
    ids = _ids(payload["ids"])
    require(bool(ids), "Select at least one memory record")
    scope = _scope(payload.get("scope", {}), ledger)
    records = []
    for key in sorted(ids):
        row = state["records"].get(key, {})
        require(_visible(row, scope, now), "Export selection includes unavailable memory")
        records.append({field: row[field] for field in ("id", "kind", "revision")})
    manifest = {"schema_version": VERSION, "project_id": state["project_id"], "records": records}
    digest = _digest(manifest)
    if not preview:
        require(payload["digest"] == digest, "Memory export preview digest differs")
    return {"digest": digest, "manifest": manifest, "mode": "metadata_only"}


def _purge(state, now):
    count = 0
    for key, record in state["records"].items():
        if not _fresh(record, now):
            state["records"][key] = _tombstone(record, "deleted")
            count += 1
    checkpoints = state["checkpoints"]
    expired = [key for key, checkpoint in checkpoints.items() if not _fresh(checkpoint, now)]
    for key in expired:
        del checkpoints[key]
    return {"purged": count, "checkpoints_purged": len(expired)}


def handle(root, action, payload):
    """Run a validated local-operator command against one initialized workspace."""
    require(isinstance(action, str) and action.startswith("memory."), "Unknown memory action")
    name = action.removeprefix("memory.")
    require(name in MUTATIONS | READ_ACTIONS, "Unknown memory action")
    require(isinstance(payload, dict), "Invalid memory payload")
    if name == "workflow-preview":
        from workstreams.OS05.worker_context import preview_workflow_request

        return preview_workflow_request(root, payload)
    journal = ServiceJournal(root)
    store = journal.store
    store.prepare(creating=False)
    _, ledger = store.replay()
    require(ledger["project"] is not None, "Memory requires an initialized project")
    project = ledger["project"]["id"]
    if name in MUTATIONS:
        with _writer(journal):
            now = utc_now()
            state = _load(journal, project)
            if name == "add":
                result = _add(store.root, state, ledger, payload, now)
            elif name == "approve":
                result = _approve(store.root, state, payload, now)
            elif name == "access":
                result = _access(state, ledger, payload, now)
            elif name in {"revoke", "delete"}:
                result = _exclude(state, payload, name)
            elif name == "checkpoint":
                result = _checkpoint(store.root, state, ledger, payload, now)
            elif name == "delete-checkpoint":
                _shape(payload, ("id",))
                identifier(payload["id"])
                require(payload["id"] in state["checkpoints"], "Unknown checkpoint")
                del state["checkpoints"][payload["id"]]
                result = {"id": payload["id"], "status": "deleted"}
            else:
                _shape(payload)
                result = _purge(state, now)
            replace(journal.path / MEMORY_FILE, state)
            return result

    state = _load(journal, project)
    now = utc_now()
    if name == "status":
        _shape(payload)
        now_time = timestamp(now)
        rows = [row for row in state["records"].values() if row.get("visibility") == "project"
                and not row.get("readers") and row.get("status") in ("active", "proposed")
                and (row.get("expires_at") is None or timestamp(row["expires_at"]) > now_time)]
        return {"available": True, "workflow_preview": True,
                "active": sum(row["status"] == "active" for row in rows),
                "proposed": sum(row["status"] == "proposed" for row in rows)}
    if name == "resume":
        return _resume(store.root, state, ledger, payload, now)
    if name in {"export-preview", "export"}:
        return _export(state, ledger, payload, now, name == "export-preview")
    _shape(payload, ("query",) if name == "search" else (), ("scope",))
    scope = _scope(payload.get("scope", {}), ledger)
    if name == "list":
        rows = [_metadata(row) for row in sorted(state["records"].values(), key=lambda row: row["id"])
                if _visible(row, scope, now, active=False)]
        return {"available": True, "active": sum(row["status"] == "active" for row in rows),
                "proposed": sum(row["status"] == "proposed" for row in rows),
                "records": rows[:MAX_RESULTS], "truncated": len(rows) > MAX_RESULTS}
    if name == "context":
        snapshot, review = _snapshot(store.root, state, scope, now)
        return {**snapshot, "status": "review_required" if review else "ready"}
    return _context(store.root, state, scope, now, _text(payload["query"], limit=240).casefold())


def _check_claim(ledger, scope, agent_id, claim):
    identifier(agent_id)
    identifier(claim)
    task = ledger["tasks"].get(scope.get("task_id"), {})
    assignment = task.get("assignment") or {}
    require(task.get("status") == "assigned" and assignment.get("agent") == agent_id
            and assignment.get("claim") == claim and agent_id in ledger["agents"],
            "Current task claim and registered agent are required")


def _worker_state(root):
    journal = ServiceJournal(root)
    journal.store.prepare(creating=False)
    _, ledger = journal.store.replay()
    require(ledger["project"] is not None, "Memory requires an initialized project")
    return journal.store.root, ledger, _load(journal, ledger["project"]["id"])


def context_for(root, *, scope, agent_id, claim, query=None):
    """Build worker context only for a current registered task claim."""
    root, ledger, state = _worker_state(root)
    scope = _scope(scope, ledger)
    _check_claim(ledger, scope, agent_id, claim)
    now = utc_now()
    context, review = _snapshot(root, state, scope, now, reader=agent_id)
    if review:
        return {"status": "review_required", "groups": [], "truncated": context["truncated"]}
    if query is not None:
        context = _context(root, state, scope, now, _text(query, limit=240).casefold(), reader=agent_id)
    return {"status": "ready", **context}


def resume_for(root, *, checkpoint_id, agent_id, claim):
    """Recheck a provider-neutral checkpoint under the current agent claim."""
    root, ledger, state = _worker_state(root)
    identifier(checkpoint_id)
    checkpoint = state["checkpoints"].get(checkpoint_id)
    require(checkpoint is not None, "Unknown checkpoint")
    scope = _scope(checkpoint["scope"], ledger)
    _check_claim(ledger, scope, agent_id, claim)
    return _resume(root, state, ledger, {"id": checkpoint_id}, utc_now(), reader=agent_id)


def workflow_checkpoint(root, *, checkpoint_id, agent_id, task=None):
    """Resolve a reader-bound workflow snapshot after the caller verifies execution authority."""
    root, ledger, state = _worker_state(root)
    identifier(checkpoint_id)
    identifier(agent_id)
    agent = ledger["agents"].get(agent_id, {})
    checkpoint = state["checkpoints"].get(checkpoint_id, {})
    scope = checkpoint.get("scope", {})
    require(agent and agent.get("enabled", True) is True
            and checkpoint.get("reader") == agent_id
            and (scope.get("task_id") is None or scope["task_id"] == task),
            "Workflow checkpoint or reader is unavailable")
    return _resume(root, state, ledger, {"id": checkpoint_id}, utc_now(), reader=agent_id)
