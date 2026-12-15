"""Validate and inspect a Project OS requirements and task graph."""

import argparse
from collections import defaultdict
from datetime import datetime
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import re


TEXT_FIELDS = {
    "requirements": ("id", "statement"),
    "acceptance": ("id", "requirement_id", "statement"),
    "tasks": ("id", "title", "status"),
    "evidence": ("id", "task_id", "acceptance_id", "outcome", "ref", "observed_at"),
}
NEXT_STATUS = {"pending": "assigned", "assigned": "completed", "completed": None}
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")


class InvalidGraph(ValueError):
    def __init__(self, diagnostics):
        self.diagnostics = diagnostics
        super().__init__(diagnostics[0]["message"])


def diagnostic(code, path, message):
    return {"code": code, "path": path, "message": message}


def _unique_object(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"Duplicate JSON key: {key}")
        record[key] = value
    return record


def _invalid_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def load_graph(path):
    """Read JSON-compatible YAML, preserving errors for the caller."""
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)


def _text(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _utc(value):
    if not TIMESTAMP.fullmatch(value):
        raise ValueError(value)
    whole, separator, fraction = value[:-1].partition(".")
    # Older Python versions accept only three or six fractional digits.
    if separator:
        whole += "." + fraction.ljust(6, "0")
    return datetime.fromisoformat(whole + "+00:00")


def _relative_path(value):
    return (
        "\\" not in value
        and ":" not in value
        and not any(ord(char) < 32 for char in value)
        and all(part not in {"", ".", ".."} for part in value.split("/"))
    )


def _shape_errors(graph):
    if not isinstance(graph, dict):
        return [diagnostic("invalid_type", "/", "Expected a graph object.")]
    errors = []
    version = graph.get("schema_version")
    if type(version) is not int or version != 1:
        errors.append(diagnostic("unsupported_version", "/schema_version", "Expected integer 1."))
    for collection, fields in TEXT_FIELDS.items():
        records = graph.get(collection)
        if not isinstance(records, list):
            errors.append(diagnostic("invalid_type", f"/{collection}", "Expected a list."))
            continue
        seen = set()
        for index, record in enumerate(records):
            path = f"/{collection}/{index}"
            if not isinstance(record, dict):
                errors.append(diagnostic("invalid_type", path, "Expected an object."))
                continue
            for field in fields:
                if not _text(record.get(field)):
                    errors.append(diagnostic("invalid_field", f"{path}/{field}", "Expected a nonblank trimmed string."))
            identifier = record.get("id")
            if _text(identifier):
                if identifier in seen:
                    errors.append(diagnostic("duplicate_id", f"{path}/id", f"Repeated ID {identifier!r}."))
                seen.add(identifier)
            if collection == "tasks":
                errors.extend(_task_shape_errors(record, path))
            if collection == "evidence":
                errors.extend(_evidence_shape_errors(record, path))
    return errors


def _task_shape_errors(task, path):
    errors = []
    if task.get("status") not in tuple(NEXT_STATUS):
        errors.append(diagnostic("invalid_status", f"{path}/status", "Expected pending, assigned, or completed."))
    for field in ("dependencies", "acceptance_ids", "capabilities", "scopes"):
        values = task.get(field, [] if field in {"capabilities", "scopes"} else None)
        field_path = f"{path}/{field}"
        if not isinstance(values, list) or not all(_text(value) for value in values):
            errors.append(diagnostic("invalid_field", field_path, "Expected a list of nonblank trimmed strings."))
        elif len(set(values)) != len(values):
            errors.append(diagnostic("duplicate_value", field_path, "List entries must be unique."))
        elif field == "acceptance_ids" and not values:
            errors.append(diagnostic("unlinked_task", field_path, "A task requires at least one criterion."))
        elif field == "scopes" and any(value != "." and not _relative_path(value) for value in values):
            errors.append(diagnostic("invalid_path", field_path, "Expected workspace-relative POSIX paths."))
    return errors


def _evidence_shape_errors(record, path):
    errors = []
    if record.get("outcome") not in ("pass", "fail"):
        errors.append(diagnostic("invalid_outcome", f"{path}/outcome", "Expected pass or fail."))
    if type(record.get("verified")) is not bool:
        errors.append(diagnostic("invalid_field", f"{path}/verified", "Expected a boolean."))
    if _text(record.get("ref")) and not _relative_path(record["ref"]):
        errors.append(diagnostic("invalid_path", f"{path}/ref", "Expected a workspace-relative POSIX artifact path."))
    if _text(record.get("observed_at")):
        try:
            _utc(record["observed_at"])
        except ValueError:
            errors.append(diagnostic("invalid_timestamp", f"{path}/observed_at", "Expected an ISO 8601 UTC timestamp ending in Z."))
    return errors


def _indexed(graph, collection):
    return {record["id"]: record for record in graph[collection]}


def _reference_errors(graph, tasks):
    errors = []
    requirements = _indexed(graph, "requirements")
    criteria = _indexed(graph, "acceptance")
    covered_requirements = set()
    covered_criteria = set()
    for index, criterion in enumerate(graph["acceptance"]):
        requirement_id = criterion["requirement_id"]
        covered_requirements.add(requirement_id)
        if requirement_id not in requirements:
            errors.append(diagnostic("unknown_requirement", f"/acceptance/{index}/requirement_id", f"Unknown requirement {requirement_id!r}."))
    for index, requirement in enumerate(graph["requirements"]):
        if requirement["id"] not in covered_requirements:
            errors.append(diagnostic("missing_criterion", f"/requirements/{index}", "Requirement has no acceptance criterion."))
    for index, task in enumerate(graph["tasks"]):
        covered_criteria.update(task["acceptance_ids"])
        for field, records, code in (
            ("dependencies", tasks, "unknown_dependency"),
            ("acceptance_ids", criteria, "unknown_criterion"),
        ):
            for offset, identifier in enumerate(task[field]):
                if identifier not in records:
                    errors.append(diagnostic(code, f"/tasks/{index}/{field}/{offset}", f"Unknown ID {identifier!r}."))
    for index, criterion in enumerate(graph["acceptance"]):
        if criterion["id"] not in covered_criteria:
            errors.append(diagnostic("missing_task", f"/acceptance/{index}", "Criterion has no task."))
    for index, record in enumerate(graph["evidence"]):
        task = tasks.get(record["task_id"])
        if task is None:
            errors.append(diagnostic("unknown_task", f"/evidence/{index}/task_id", f"Unknown task {record['task_id']!r}."))
        elif record["acceptance_id"] not in task["acceptance_ids"]:
            errors.append(diagnostic("unlinked_evidence", f"/evidence/{index}/acceptance_id", "Task does not cover this criterion."))
    return errors


def _evidence_index(graph):
    grouped = defaultdict(list)
    for record in graph["evidence"]:
        grouped[record["task_id"], record["acceptance_id"]].append((_utc(record["observed_at"]), record))
    return grouped


def _outcome(observations):
    if not observations:
        return "missing"
    latest = max(at for at, _ in observations)
    results = {(record["verified"], record["outcome"]) for at, record in observations if at == latest}
    if len(results) > 1:
        return "indeterminate"
    verified, outcome = results.pop()
    return outcome if verified else "unverified"


def _unmet_dependencies(task, tasks):
    return [dependency for dependency in task["dependencies"]
            if dependency in tasks and tasks[dependency]["status"] != "completed"]


def validate(graph):
    """Return shape diagnostics, or graph diagnostics when shape is valid."""
    errors = _shape_errors(graph)
    if errors:
        return errors

    tasks = _indexed(graph, "tasks")
    errors = _reference_errors(graph, tasks)
    edges = {key: [dep for dep in task["dependencies"] if dep in tasks]
             for key, task in tasks.items()}
    try:
        TopologicalSorter(edges).prepare()
    except CycleError as error:
        cycle = error.args[1]
        errors.append(diagnostic("cycle", "/tasks", f"Dependency cycle: {' -> '.join(cycle)}."))

    evidence = _evidence_index(graph)
    for index, task in enumerate(graph["tasks"]):
        path = f"/tasks/{index}/status"
        if task["status"] != "pending":
            unmet = _unmet_dependencies(task, tasks)
            if unmet:
                errors.append(diagnostic("unmet_dependencies", path, f"Dependencies must be completed: {', '.join(unmet)}."))
        if task["status"] != "completed":
            continue
        for criterion_id in task["acceptance_ids"]:
            outcome = _outcome(evidence.get((task["id"], criterion_id), ()))
            if outcome != "pass":
                errors.append(diagnostic("missing_passing_evidence", path, f"Criterion {criterion_id!r} needs verified passing evidence. Current outcome: {outcome}."))
    return errors


def _require_valid(graph):
    errors = validate(graph)
    if errors:
        raise InvalidGraph(errors)


def ready_tasks(graph):
    """Return pending tasks with all prerequisites completed."""
    _require_valid(graph)
    tasks = _indexed(graph, "tasks")
    return sorted(key for key, task in tasks.items()
                  if task["status"] == "pending" and not _unmet_dependencies(task, tasks))


def traceability(graph):
    """Return one row per requirement, criterion, and task link."""
    _require_valid(graph)
    criteria = _indexed(graph, "acceptance")
    evidence = _evidence_index(graph)
    rows = []
    for task in graph["tasks"]:
        for acceptance_id in task["acceptance_ids"]:
            observations = evidence.get((task["id"], acceptance_id), ())
            rows.append({
                "requirement_id": criteria[acceptance_id]["requirement_id"],
                "acceptance_id": acceptance_id,
                "task_id": task["id"],
                "task_status": task["status"],
                "evidence_ids": sorted(record["id"] for _, record in observations),
                "outcome": _outcome(observations),
            })
    return sorted(rows, key=lambda row: (row["requirement_id"], row["acceptance_id"], row["task_id"]))


def check_promotion(graph, task_id, status):
    """Validate a legal next status and its proposed snapshot."""
    errors = validate(graph)
    if errors:
        return errors
    for index, task in enumerate(graph["tasks"]):
        if task["id"] != task_id:
            continue
        current = task["status"]
        if status == current:
            return []
        if status not in tuple(NEXT_STATUS) or NEXT_STATUS[current] != status:
            return [diagnostic("invalid_transition", f"/tasks/{index}/status", f"Cannot move {current!r} to {status!r}.")]
        tasks = list(graph["tasks"])
        tasks[index] = {**task, "status": status}
        return validate({**graph, "tasks": tasks})
    return [diagnostic("unknown_task", "/tasks", f"Unknown task {task_id!r}.")]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("validate", "ready", "trace"):
        commands.add_parser(command)
    promote = commands.add_parser("promote")
    promote.add_argument("task_id")
    promote.add_argument("status")
    args = parser.parse_args(argv)

    try:
        graph = load_graph(args.path)
    except (ValueError, OSError) as error:
        diagnostics = [diagnostic("unreadable_graph", "/", str(error))]
    else:
        try:
            if args.command == "ready":
                print(json.dumps({"ready_tasks": ready_tasks(graph)}))
                return 0
            if args.command == "trace":
                print(json.dumps({"traceability": traceability(graph)}))
                return 0
            if args.command == "promote":
                diagnostics = check_promotion(graph, args.task_id, args.status)
            else:
                diagnostics = validate(graph)
        except InvalidGraph as error:
            diagnostics = error.diagnostics

    print(json.dumps({"diagnostics": diagnostics}))
    return int(bool(diagnostics))


if __name__ == "__main__":
    raise SystemExit(main())
