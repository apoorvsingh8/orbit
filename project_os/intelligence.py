"""Workspace-local, consent-scoped retrieval and grounded context packs."""

from collections import defaultdict
from datetime import timedelta
import os

from workstreams.OS03.project_registry import ProjectRegistry, _identity
from workstreams.OS05 import semantic_index

from . import memory
from .model import identifier, require, utc_now
from .portability import sync_directory
from .service_store import ServiceJournal, read, replace, timestamp


VERSION = 1
STATE = "intelligence.json"
MAX_RECORDS = 128
MAX_RESULTS = 12
WRITES = {"index", "record", "revoke", "share", "revoke-share"}
LIVE_READS = {"list", "status", "search", "advise", "context-pack", "resolve-pack",
              "impact", "performance", "reuse"}


def _ids(values, *, maximum=MAX_RESULTS):
    require(isinstance(values, list) and 0 < len(values) <= maximum, "Select bounded intelligence IDs")
    for value in values:
        identifier(value)
    require(len(set(values)) == len(values), "Intelligence IDs must be unique")
    return values


def _open(root):
    journal = ServiceJournal(root)
    journal.store.prepare(creating=False)
    _, ledger = journal.store.replay()
    require(ledger["project"] is not None, "Intelligence requires an initialized workspace")
    return journal, ledger


def _load(journal, project):
    value = read(journal.path / STATE, {"schema_version": VERSION, "project_id": project,
                                        "records": {}, "grants": {}})
    require(isinstance(value, dict) and value.get("schema_version") == VERSION
            and value.get("project_id") == project and isinstance(value.get("records"), dict)
            and isinstance(value.get("grants"), dict), "Intelligence store identity differs")
    return value


def _metadata(row):
    return {field: row[field] for field in ("id", "kind", "revision", "status", "shareable") if field in row}


def _current(row):
    return row is not None and row["status"] == "active"


def _fingerprint(root, project):
    return memory._digest(_identity(root, project))


def _pinned_text(root, pin):
    if os.name != "posix":
        return None
    try:
        content, digest = memory._source(root, memory._path(pin["path"]))
    except (ValueError, OSError):
        return None
    return content if digest == pin["sha256"] else None


def _material(root, state, row):
    if not _current(row):
        return None
    if row["kind"] == "source":
        text = _pinned_text(root, row["pin"])
        if text is None:
            return None
        return text, {**row["pin"], "id": row["id"], "revision": row["revision"]}, []
    citations = []
    for reference in row["evidence"]:
        source = state["records"].get(reference["id"])
        if (not _current(source) or source.get("kind") != "source"
                or source["revision"] != reference["revision"]
                or _pinned_text(root, source["pin"]) is None):
            return None
        citations.append({**source["pin"], **reference})
    return row["text"], {"id": row["id"], "revision": row["revision"], "sha256": memory._digest(row)}, citations


def _allow_share(payload):
    value = payload.get("shareable", False)
    require(type(value) is bool, "Shareable must be a boolean")
    return value


def _index(root, state, payload):
    memory._shape(payload, ("sources",), ("consent",))
    require(os.name == "posix", "Safe file indexing requires a POSIX host")
    entries = payload["sources"]
    require(isinstance(entries, list) and 0 < len(entries) <= MAX_RECORDS, "Select bounded source files")
    changes = []
    seen = set()
    for entry in entries:
        memory._shape(entry, ("id", "path"), ("expected_revision", "shareable"))
        key = entry["id"]
        identifier(key)
        require(key not in seen, "Duplicate source ID")
        seen.add(key)
        prior = state["records"].get(key)
        expected = entry.get("expected_revision")
        require((prior is None and expected is None)
                or (_current(prior) and prior["kind"] == "source"
                    and type(expected) is int and prior["revision"] == expected),
                "Source revision changed")
        shareable = _allow_share(entry)
        require(not shareable or payload.get("consent") is True, "Shareable indexing requires explicit consent")
        row = {"id": key, "kind": "source", "status": "active",
               "revision": prior["revision"] + 1 if prior else 1,
               "shareable": shareable, "pin": memory._pin(root, entry["path"])}
        changes.append(row)
    require(len(state["records"].keys() | seen) <= MAX_RECORDS, "Intelligence source limit reached")
    for row in changes:
        state["records"][row["id"]] = row
    return {"items": [_metadata(row) for row in changes]}


def _record(root, state, payload):
    memory._shape(payload, ("id", "kind", "topic", "text", "evidence", "consent"), ("shareable", "supersedes"))
    key = payload["id"]
    identifier(key)
    require(key not in state["records"] and len(state["records"]) < MAX_RECORDS, "Record ID is unavailable")
    require(payload["consent"] is True, "Authored decisions and lessons require consent")
    kind = memory._choice(payload["kind"], {"decision", "lesson"})
    topic = memory._text(payload["topic"], limit=80).strip()
    require(topic.isprintable(), "Invalid intelligence topic")
    evidence = []
    for source_id in _ids(payload["evidence"]):
        source = state["records"].get(source_id)
        require(_current(source) and source["kind"] == "source" and _material(root, state, source) is not None,
                "Evidence source is unavailable or changed")
        evidence.append({"id": source_id, "revision": source["revision"]})
    supersedes = payload.get("supersedes", [])
    require(isinstance(supersedes, list), "Invalid intelligence supersession list")
    retired = []
    if supersedes:
        for reference in _ids(supersedes):
            earlier = state["records"].get(reference)
            require(_current(earlier) and (earlier["kind"], earlier.get("topic")) == (kind, topic),
                    "Supersession must name current records of the same topic and kind")
            retired.append(earlier)
    row = {"id": key, "kind": kind, "topic": topic, "text": memory._text(payload["text"]),
           "revision": 1, "status": "active", "shareable": _allow_share(payload),
           "evidence": evidence, "supersedes": [item["id"] for item in retired]}
    for earlier in retired:
        earlier.update(status="superseded", revision=earlier["revision"] + 1)
    state["records"][key] = row
    return {"item": _metadata(row)}


def _revoke(state, payload):
    memory._shape(payload, ("id", "expected_revision"))
    key = payload["id"]
    identifier(key)
    row = state["records"].get(key)
    require(row is not None and row["status"] in {"active", "superseded"}
            and type(payload["expected_revision"]) is int
            and row["revision"] == payload["expected_revision"], "Intelligence record revision changed")
    state["records"][key] = item = {"id": key, "kind": row["kind"], "status": "revoked",
                                    "revision": row["revision"] + 1}
    return {"item": item}


def _shareable(root, state, row):
    if not _current(row) or row["shareable"] is not True or _material(root, state, row) is None:
        return False
    return all(state["records"][pin["id"]]["shareable"] is True for pin in row.get("evidence", []))


def _share(root, state, payload):
    memory._shape(payload, ("id", "project", "ids", "expires", "consent"))
    key, receiver = payload["id"], payload["project"]
    identifier(key)
    identifier(receiver)
    require(key not in state["grants"] and len(state["grants"]) < MAX_RECORDS, "Share ID is unavailable")
    require(payload["consent"] is True, "Cross-project sharing requires explicit consent")
    target = ProjectRegistry(root).select(receiver)
    require(target != root and receiver != state["project_id"], "Sharing needs a separate project")
    expires, now = timestamp(payload["expires"]), timestamp(utc_now())
    require(now < expires <= now + timedelta(days=30), "Share must expire within 30 days")
    revisions = {}
    for selected in sorted(_ids(payload["ids"])):
        row = state["records"].get(selected)
        require(_shareable(root, state, row), "Only current, shareable, source-grounded records may be shared")
        revisions[selected] = row["revision"]
    grant = {"id": key, "source": _fingerprint(root, state["project_id"]),
             "target_project": receiver, "target": _fingerprint(target, receiver),
             "expires": payload["expires"], "revisions": revisions, "status": "approved"}
    state["grants"][key] = grant
    return {"id": key, "status": "approved", "expires": payload["expires"], "count": len(revisions)}


def _revoke_share(state, payload):
    memory._shape(payload, ("id",))
    key = payload["id"]
    identifier(key)
    require(key in state["grants"], "Unknown intelligence share")
    state["grants"][key] = {"id": key, "status": "revoked"}
    return {"id": key, "status": "revoked"}


def _ranked(root, state, query, limit, rows, *, redacted=False):
    tokens = semantic_index.terms(memory._text(query, limit=240))
    require(bool(tokens), "Intelligence query has no searchable terms")
    ranked = []
    for row in rows:
        material = _material(root, state, row)
        if material is None:
            continue
        text, citation, evidence = material
        title = "" if redacted else row.get("topic", row.get("pin", {}).get("path", ""))
        score, matched = semantic_index.score(tokens, title + "\n" + text)
        if score:
            ranked.append((score, row["id"], row, text, citation, evidence, matched))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    output = []
    for score, _, row, text, citation, evidence, matched in ranked[:limit]:
        line, excerpt = semantic_index.excerpt(tokens, text)
        if row["kind"] == "source":
            citation = {**citation, "line": line}
        output.append({**_metadata(row), "excerpt": excerpt, "citation": citation,
                       "evidence": evidence, "score": score, "concepts": matched})
    return output


def _limit(payload):
    limit = payload.get("limit", MAX_RESULTS)
    require(type(limit) is int and 1 <= limit <= MAX_RESULTS, "Intelligence result limit is out of range")
    return limit


def _reuse(root, project, payload):
    memory._shape(payload, ("source_project", "grant_id", "query"), ("limit",))
    source_id, grant_id = payload["source_project"], payload["grant_id"]
    identifier(source_id)
    identifier(grant_id)
    require(source_id != project, "Reuse requires a separate project")
    source_root = ProjectRegistry(root).select(source_id)
    journal, ledger = _open(source_root)
    state = _load(journal, ledger["project"]["id"])
    grant = state["grants"].get(grant_id, {})
    require(grant.get("status") == "approved" and grant["target_project"] == project
            and grant["source"] == _fingerprint(source_root, source_id)
            and grant["target"] == _fingerprint(root, project)
            and ProjectRegistry(source_root).select(project) == root
            and timestamp(grant["expires"]) > timestamp(utc_now()), "Intelligence share is unavailable")
    rows = []
    for key, revision in grant["revisions"].items():
        row = state["records"].get(key)
        if _shareable(source_root, state, row) and row["revision"] == revision:
            rows.append(row)
    output = _ranked(source_root, state, payload["query"], _limit(payload), rows, redacted=True)
    for item in output:
        item["citation"].pop("path", None)
        item["evidence"] = []
    return {"source_project": source_id, "items": output, "reference_only": True}


def _context_pack(root, project, state, ids):
    ids = _ids(ids)
    items = []
    for key in ids:
        row = state["records"].get(key)
        result = _material(root, state, row)
        require(result is not None, "Context selection is unavailable or changed")
        text, citation, evidence = result
        items.append({**_metadata(row), "excerpt": text[:720], "citation": citation, "evidence": evidence})
    require(not _decision_conflicts(root, state, [state["records"][key] for key in ids]),
            "Context contains an unresolved decision conflict")
    workspace = _fingerprint(root, project)
    digest = memory._digest({"schema_version": VERSION, "workspace": workspace, "items": items})
    return {"descriptor": {"ids": list(ids), "workspace": workspace, "sha256": digest},
            "items": items, "reference_only": True}


def resolve_pack(root, descriptor):
    """Rebuild an exact approved reference pack without executing or granting anything."""
    return handle(root, "intelligence.resolve-pack", {"descriptor": descriptor})


def _impact(root, state, payload):
    memory._shape(payload, ("id",))
    identifier(payload["id"])
    selected = state["records"].get(payload["id"])
    require(_current(selected) and selected["kind"] == "source", "Unknown architecture source")
    require(selected["pin"]["path"].endswith(".py"), "Static import impact currently supports Python sources")
    require(_material(root, state, selected) is not None, "Architecture source changed")
    documents = []
    unavailable = []
    for key, item in sorted(state["records"].items()):
        if not _current(item) or item["kind"] != "source":
            continue
        material = _material(root, state, item)
        if material is None:
            unavailable.append(key)
        else:
            documents.append((key, item["pin"]["path"], material[0]))
    result = semantic_index.impact(documents, payload["id"])
    for row in result["dependents"]:
        item = state["records"][row["id"]]
        row["citation"] = {**item["pin"], "revision": item["revision"]}
    result["incomplete"] = sorted(set(result["incomplete"]) | set(unavailable))
    return {"id": payload["id"], "analysis": "indexed_python_imports", **result}


def _performance(journal, ledger):
    from . import governance, missions, parallel

    root = journal.store.root
    authority = governance._read(root)
    items = journal.replay()[1]
    rates = defaultdict(lambda: {"verified_runs": 0, "measured_runs": 0, "measured_tokens": 0})
    counted = set()

    def include(agent, run, actual, usage_basis):
        if agent not in ledger["agents"] or not isinstance(run, str) or run in counted:
            return
        counted.add(run)
        row = rates[agent]
        row["verified_runs"] += 1
        if usage_basis == "measured" and isinstance(actual, dict) and type(actual.get("tokens")) is int:
            row["measured_runs"] += 1
            row["measured_tokens"] += actual["tokens"]

    for record in parallel.records(journal)[-MAX_RECORDS:]:
        for job in parallel.public(record, root)["jobs"]:
            receipt = job.get("artifact", {})
            run = authority["runs"].get(job.get("run_id"), {})
            scope = run.get("scope", {})
            if (job["status"] == "completed" and run.get("status") == "completed"
                    and scope.get("tool") == "provider" and scope.get("digest") == record["digest"]
                    and scope.get("target") == receipt.get("path")
                    and run.get("artifact_sha256") == receipt.get("sha256")):
                include(scope.get("worker"), job["run_id"], run.get("actual"), run.get("usage_basis"))
    for mission in missions.public(journal, items)[-MAX_RECORDS:]:
        for job in mission["jobs"]:
            if job["status"] != "completed" or not job["publication"]:
                continue
            publication = job["publication"]
            row = items.get(publication["attempt_id"], {})
            if (row.get("status") == "completed" and row.get("run_id") == publication["run_id"]
                    and (row.get("result") or {}).get("sha256") == publication["result_sha256"]):
                include(job["agent"], row["run_id"], (row.get("reservation") or {}).get("actual"),
                        row.get("usage_basis"))
    return {"items": [{"agent_id": agent, **data} for agent, data in sorted(rates.items())],
            "basis": "verified_local_publications", "reference_only": True}


def _decision_conflicts(root, state, selected):
    topics = {row["topic"] for row in selected if row["kind"] == "decision"}
    groups = defaultdict(list)
    for row in state["records"].values():
        if _current(row) and row["kind"] == "decision" and row["topic"] in topics:
            material = _material(root, state, row)
            if material is not None:
                groups[row["topic"]].append((row, material[1]))
    return {topic: sorted(group, key=lambda item: item[0]["id"])
            for topic, group in groups.items() if len({row["text"] for row, _ in group}) > 1}


def _advise(root, state, items):
    conflicts = _decision_conflicts(root, state, [state["records"][item["id"]] for item in items])
    conflicted = {row["id"] for group in conflicts.values() for row, _ in group}
    recommendations = [{"kind": "review_conflict", "sources": [citation for _, citation in group[:MAX_RESULTS]],
                        "truncated": len(group) > MAX_RESULTS}
                       for _, group in sorted(conflicts.items())]
    recommendations.extend({"kind": "review_evidence", "sources": [item["citation"], *item["evidence"]]}
                           for item in items if item["id"] not in conflicted)
    return recommendations


def handle(root, action, payload):
    """Run one bounded intelligence operation against the selected workspace."""
    require(isinstance(action, str) and action.startswith("intelligence."), "Unknown intelligence action")
    name = action.removeprefix("intelligence.")
    require(name in WRITES | LIVE_READS, "Unknown intelligence action")
    journal, ledger = _open(root)
    project = ledger["project"]["id"]
    root = journal.store.root
    if name in WRITES:
        with memory._writer(journal):
            state = _load(journal, project)
            if name == "index":
                result = _index(root, state, payload)
            elif name == "record":
                result = _record(root, state, payload)
            elif name == "revoke":
                result = _revoke(state, payload)
            elif name == "share":
                result = _share(root, state, payload)
            else:
                result = _revoke_share(state, payload)
            replace(journal.path / STATE, state)
            sync_directory(journal.path)
            return result
    if name == "performance":
        memory._shape(payload)
        return _performance(journal, ledger)
    if name == "reuse":
        return _reuse(root, project, payload)
    state = _load(journal, project)
    if name in {"status", "list"}:
        memory._shape(payload)
        return {"items": [_metadata(row) for _, row in sorted(state["records"].items()) if _current(row)],
                "reference_only": True, "source_index_available": os.name == "posix"}
    if name == "context-pack":
        memory._shape(payload, ("ids",))
        return _context_pack(root, project, state, payload["ids"])
    if name == "resolve-pack":
        memory._shape(payload, ("descriptor",))
        descriptor = payload["descriptor"]
        memory._shape(descriptor, ("ids", "workspace", "sha256"))
        require(descriptor["workspace"] == _fingerprint(root, project), "Context pack workspace differs")
        result = _context_pack(root, project, state, descriptor["ids"])
        require(result["descriptor"] == descriptor, "Context pack digest changed")
        return result
    if name == "impact":
        return _impact(root, state, payload)
    memory._shape(payload, ("query",), ("limit",))
    items = _ranked(root, state, payload["query"], _limit(payload), state["records"].values())
    result = {"items": items, "reference_only": True}
    if name == "advise":
        result["recommendations"] = _advise(root, state, items)
    return result
