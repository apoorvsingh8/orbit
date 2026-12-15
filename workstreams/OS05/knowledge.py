"""Scope-aware knowledge and decision projection for Project OS."""

import argparse
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3


KINDS = {"knowledge", "preference", "decision"}
AUTHORITIES = {"inferred": 0, "operator": 1, "founder": 2}
STATUSES = {"proposed", "active", "retired"}
VISIBILITIES = {"project", "local"}
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")
UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object member")
        result[key] = value
    return result


def _read(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_object)
        _json(value).encode("utf-8")
        return value
    except (UnicodeError, ValueError):
        raise ValueError("input must use the JSON subset of YAML with unique keys") from None


def _shape(value, fields, optional=()):
    if not isinstance(value, dict) or set(fields) - value.keys() or value.keys() - set(fields) - set(optional):
        raise ValueError("unexpected or missing fields")


def _id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("expected a string ID")
    return value


def _timestamp(value):
    if not isinstance(value, str) or not UTC.fullmatch(value):
        raise ValueError("expected a UTC ISO 8601 timestamp with Z")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise ValueError("invalid UTC ISO 8601 timestamp") from None


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected nonempty text")


def _one_of(value, options, field):
    if not isinstance(value, str) or value not in options:
        raise ValueError(f"invalid {field}")


def _list(value, validate):
    if not isinstance(value, list):
        raise ValueError("expected a list")
    for item in value:
        validate(item)


def _path(value):
    _text(value)
    path = PurePosixPath(value)
    if (path.is_absolute() or not path.parts or ".." in path.parts
            or path.as_posix() != value or re.search(r"[\\:\x00-\x1f\x7f]", value)
            or any(part.startswith(".") for part in path.parts)):
        raise ValueError("expected a canonical, visible workspace-relative POSIX path")


def _scope(value):
    _shape(value, (), ("workstream_id", "task_id"))
    if "task_id" in value and "workstream_id" not in value:
        raise ValueError("task scope requires a workstream")
    for item in value.values():
        _id(item)


def _evidence(value):
    _shape(value, ("path", "kind"), ("locator",))
    _path(value["path"])
    _one_of(value["kind"], {"observed", "inferred"}, "evidence kind")
    if "locator" in value:
        _text(value["locator"])


def _record(record):
    fields = ("id", "kind", "key", "scope", "status", "authority", "visibility",
              "at", "value", "rationale", "evidence", "affected_paths", "supersedes")
    _shape(record, fields)
    for field in ("id", "key"):
        _id(record[field])
    for field, choices in (("kind", KINDS), ("status", STATUSES),
                           ("authority", AUTHORITIES), ("visibility", VISIBILITIES)):
        _one_of(record[field], choices, field)
    _scope(record["scope"])
    _timestamp(record["at"])
    _text(record["rationale"])
    _list(record["evidence"], _evidence)
    _list(record["affected_paths"], _path)
    _list(record["supersedes"], _id)
    if len(set(record["supersedes"])) != len(record["supersedes"]):
        raise ValueError("duplicate supersession reference")
    approval = record["kind"] == "decision" and record["status"] != "proposed"
    observed = any(item["kind"] == "observed" for item in record["evidence"])
    if approval and (record["authority"] == "inferred" or not observed):
        raise ValueError("approved decisions require explicit authority and observed provenance")
    _json(record["value"])


def _supersession(record, older):
    if (
        any(record[field] != older[field] for field in ("kind", "key", "scope"))
        or _timestamp(record["at"]) <= _timestamp(older["at"])
        or AUTHORITIES[record["authority"]] < AUTHORITIES[older["authority"]]
        or record["visibility"] != older["visibility"]
        or older["status"] == "proposed"
    ):
        raise ValueError("invalid supersession: check scope, kind, key, time, authority, visibility and status")


def _records(bundle, visibility):
    _shape(bundle, ("schema_version", "project_id", "records"))
    if type(bundle["schema_version"]) is not int or bundle["schema_version"] != 1:
        raise ValueError("unsupported knowledge schema version")
    _id(bundle["project_id"])
    _list(bundle["records"], _record)
    if any(record["visibility"] != visibility for record in bundle["records"]):
        raise ValueError("record belongs in a different visibility bundle")
    return bundle["records"]


def rebuild(project_file, local_file=None):
    """Return the project ID and a rebuildable in-memory SQLite index."""
    bundle = _read(project_file)
    records = list(_records(bundle, "project"))
    if local_file is not None:
        local = _read(local_file)
        records.extend(_records(local, "local"))
        if local["project_id"] != bundle["project_id"]:
            raise ValueError("knowledge bundles must belong to the same project")
    by_id = {record["id"]: record for record in records}
    if len(by_id) != len(records):
        raise ValueError("duplicate record ID")
    superseded = set()
    for record in records:
        for older_id in record["supersedes"]:
            if older_id not in by_id:
                raise ValueError("missing supersession target")
            _supersession(record, by_id[older_id])
            if record["status"] in {"active", "retired"}:
                superseded.add(older_id)

    db = sqlite3.connect(":memory:")
    try:
        db.execute("PRAGMA temp_store = MEMORY")
        db.execute("""
            CREATE TABLE records (
                id TEXT PRIMARY KEY, workstream_id TEXT, task_id TEXT,
                record TEXT NOT NULL
            )
        """)
        db.execute("CREATE INDEX records_scope ON records (workstream_id, task_id)")
        db.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?)",
            ((record["id"], record["scope"].get("workstream_id"),
              record["scope"].get("task_id"), _json(record))
             for record in records
             if record["status"] == "active" and record["id"] not in superseded),
        )
        db.commit()
    except BaseException:
        db.close()
        raise
    return bundle["project_id"], db


def _rank(record):
    return (int(record["kind"] == "decision"), AUTHORITIES[record["authority"]],
            len(record["scope"]))


def resolve(db, scope, *, portable=True):
    """Resolve each key with deterministic precedence and explicit conflicts."""
    _scope(scope)
    rows = db.execute(
        """SELECT record FROM records
           WHERE (workstream_id IS NULL OR workstream_id = ?)
             AND (task_id IS NULL OR task_id = ?)
           ORDER BY id""",
        (scope.get("workstream_id"), scope.get("task_id")),
    )
    groups = {}
    for (raw,) in rows:
        record = json.loads(raw)
        family = "knowledge" if record["kind"] == "knowledge" else "guidance"
        groups.setdefault((family, record["key"]), []).append(record)

    results = []
    for (family, key), candidates in sorted(groups.items()):
        highest = max(map(_rank, candidates))
        winners = [record for record in candidates if _rank(record) == highest]
        if portable and any(record["visibility"] == "local" for record in winners):
            continue
        conflict = len({_json(record["value"]) for record in winners}) > 1
        results.append({
            "family": family, "key": key,
            "status": "conflict" if conflict else "resolved",
            "records": winners,
        })
    return results


def search(db, scope, query, *, portable=True):
    """Search the effective view, including conflict candidates."""
    _text(query)
    needle = query.casefold()
    matches = []
    for result in resolve(db, scope, portable=portable):
        fields = [result["key"]]
        for record in result["records"]:
            fields.extend((record["id"], record["rationale"], _json(record["value"])))
            fields.extend(record["affected_paths"])
            for evidence in record["evidence"]:
                fields.extend((evidence["path"], evidence.get("locator", "")))
        if any(needle in field.casefold() for field in fields):
            matches.append(result)
    return matches


def _key(result):
    return f'{result["family"]}:{result["key"]}'


def impact(before, after):
    """Compare effective views for one scope and report declared affected paths."""
    previous = {_key(row): row for row in before}
    current = {_key(row): row for row in after}
    changes = []
    for key in sorted(previous.keys() | current.keys()):
        old, new = previous.get(key), current.get(key)
        if _json(old) == _json(new):
            continue
        records = [record for result in (old, new) if result for record in result["records"]]
        changes.append({
            "key": key,
            "status_before": old["status"] if old else "absent",
            "status_after": new["status"] if new else "absent",
            "record_ids_before": [record["id"] for record in old["records"]] if old else [],
            "record_ids_after": [record["id"] for record in new["records"]] if new else [],
            "affected_paths": sorted({path for record in records for path in record["affected_paths"]}),
        })
    return changes


def _fingerprints(results):
    return {_key(result): sha256(_json(result).encode("utf-8")).hexdigest() for result in results}


def _checkpoint(value):
    _shape(value, ("schema_version", "project_id", "scope", "at", "completed",
                   "next_steps", "blocked", "artifacts"))
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("unsupported checkpoint schema version")
    _id(value["project_id"])
    _scope(value["scope"])
    if "task_id" not in value["scope"]:
        raise ValueError("checkpoint requires task scope")
    _timestamp(value["at"])
    for field in ("completed", "next_steps", "blocked"):
        _list(value[field], _text)
    _list(value["artifacts"], _path)


def _checkpoint_context(project_id, db, checkpoint):
    _checkpoint(checkpoint)
    if checkpoint["project_id"] != project_id:
        raise ValueError("checkpoint project mismatch")
    results = resolve(db, checkpoint["scope"])
    complete = len(results) == len(resolve(db, checkpoint["scope"], portable=False))
    return results, complete


def handoff(project_id, db, checkpoint):
    """Create a portable resume envelope from an authored checkpoint."""
    results, complete = _checkpoint_context(project_id, db, checkpoint)
    return {"checkpoint": checkpoint, "context": _fingerprints(results), "context_complete": complete}


def resume(project_id, db, envelope):
    """Load the checkpoint and flag changes in the task's portable context."""
    _shape(envelope, ("checkpoint", "context", "context_complete"))
    checkpoint = envelope["checkpoint"]
    old = envelope["context"]
    if not isinstance(old, dict) or type(envelope["context_complete"]) is not bool:
        raise ValueError("invalid handoff context")
    for key, digest in old.items():
        _id(key)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("invalid handoff fingerprint")
    results, complete = _checkpoint_context(project_id, db, checkpoint)
    current = _fingerprints(results)
    context_complete = envelope["context_complete"] and complete
    changed = sorted(key for key in old.keys() | current.keys() if old.get(key) != current.get(key))
    conflicts = sorted(_key(result) for result in results if result["status"] == "conflict")
    needs_review = changed or conflicts or checkpoint["blocked"] or not context_complete
    return {
        "checkpoint": checkpoint,
        "status": "review_required" if needs_review else "ready",
        "context_complete": context_complete,
        "changed_keys": changed, "conflict_keys": conflicts,
        "effective_context": results,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", required=True, type=Path)
    parser.add_argument("--local-records", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("resolve", "search", "impact"):
        command = commands.add_parser(name)
        command.add_argument("--workstream-id")
        command.add_argument("--task-id")
        command.add_argument("--local-view", action="store_true")
        if name == "search":
            command.add_argument("query")
        if name == "impact":
            command.add_argument("--previous", required=True, type=Path)
            command.add_argument("--previous-local", type=Path)
    commands.add_parser("handoff").add_argument("checkpoint", type=Path)
    commands.add_parser("resume").add_argument("envelope", type=Path)
    args = parser.parse_args(argv)
    try:
        project_id, database = rebuild(args.records, args.local_records)
        with closing(database) as db:
            if args.command == "handoff":
                result = handoff(project_id, db, _read(args.checkpoint))
            elif args.command == "resume":
                result = resume(project_id, db, _read(args.envelope))
            else:
                scope = {key: getattr(args, key) for key in ("workstream_id", "task_id")
                         if getattr(args, key) is not None}
                portable = not args.local_view
                if args.command == "search":
                    rows = search(db, scope, args.query, portable=portable)
                else:
                    rows = resolve(db, scope, portable=portable)
                if args.command == "impact":
                    prior_project, previous = rebuild(args.previous, args.previous_local)
                    with closing(previous):
                        if prior_project != project_id:
                            raise ValueError("impact requires two versions of the same project")
                        rows = impact(resolve(previous, scope, portable=portable), rows)
                result = {"project_id": project_id, "scope": scope, "results": rows}
        print(_json(result))
    except (ValueError, OSError) as error:
        parser.exit(2, f"knowledge: {error}\n" if isinstance(error, ValueError)
                    else "knowledge: unable to read an input file\n")


if __name__ == "__main__":
    main()
