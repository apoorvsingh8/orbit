"""v0.3 plan authorization for a single trusted workspace projection."""

from collections import deque
import hashlib
import json
import math
import re

from .ledger import (
    PROVIDERS, LedgerRejected, _id, _model_name, _resources, admit, check_capacity,
    committed_totals, ledger_from_queue, spec_digest, worker_provider,
)
from .policy import Resources, _utc


PLAN_FIELDS = frozenset({"schema_version", "id", "project", "jobs"})
QUEUE_JOB_FIELDS = ("instruction", "provider", "model", "timeout_seconds", "estimate")
JOB_FIELDS = frozenset({"id", "task", "agent", "dependencies", *QUEUE_JOB_FIELDS})
RESULT_RULES = frozenset({"expected_sha256", "acceptance"})
MAX_RESULT_BYTES = 1024 * 1024
MAX_INPUT_BYTES = 32 * 1024
SHA256 = re.compile(r"[a-f0-9]{64}")
JSON_TYPES = {
    "string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,),
    "null": (type(None),), "object": (dict,), "array": (list,),
}


def _hash(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def _matches_type(value, kind):
    return type(value) in JSON_TYPES[kind] and (type(value) is not float or math.isfinite(value))


def acceptance_rule(job):
    """Normalize the exact-hash strategy and validate structured acceptance."""
    if len(RESULT_RULES & job.keys()) != 1:
        raise LedgerRejected("invalid_result_acceptance")
    if "expected_sha256" in job:
        if not _hash(job["expected_sha256"]):
            raise LedgerRejected("invalid_result_acceptance")
        return {"kind": "sha256", "expected": job["expected_sha256"]}
    rule = job["acceptance"]
    if not isinstance(rule, dict) or set(rule) != {"type", "required", "outcome"} or rule["type"] != "json":
        raise LedgerRejected("invalid_result_acceptance")
    required, outcome = rule["required"], rule["outcome"]
    if (
        not isinstance(required, dict)
        or not 1 <= len(required) <= 64
        or any(not _id(key) or not isinstance(kind, str) or kind not in JSON_TYPES
               for key, kind in required.items())
        or not isinstance(outcome, dict)
        or set(outcome) != {"field", "equals"}
        or not _id(outcome["field"])
        or outcome["field"] not in required
        or type(outcome["equals"]) in (dict, list)
        or not _matches_type(outcome["equals"], required[outcome["field"]])
    ):
        raise LedgerRejected("invalid_result_acceptance")
    return rule


def _inputs(job):
    inputs = job.get("inputs", {})
    if not isinstance(inputs, dict) or not inputs.keys() <= set(job["dependencies"]):
        raise LedgerRejected("invalid_dependency_inputs")
    for fields in inputs.values():
        if (
            not isinstance(fields, list)
            or not 1 <= len(fields) <= 64
            or not all(_id(field) for field in fields)
            or fields != sorted(set(fields))
        ):
            raise LedgerRejected("invalid_dependency_inputs")
    return inputs


def plan_digest(plan: dict) -> str:
    """Hash the complete plan in the same deterministic UTF-8 JSON format as v2."""
    return spec_digest(plan)


def _jobs(plan):
    if (
        not isinstance(plan, dict)
        or set(plan) != PLAN_FIELDS
        or type(plan["schema_version"]) is not int
        or plan["schema_version"] != 1
        or not _id(plan["id"])
        or not _id(plan["project"])
        or not isinstance(plan["jobs"], list)
        or not 1 <= len(plan["jobs"]) <= 100
    ):
        raise LedgerRejected("invalid_plan")
    jobs = {}
    tasks = set()
    for job in plan["jobs"]:
        if (
            not isinstance(job, dict)
            or set(job) - RESULT_RULES - {"inputs"} != JOB_FIELDS
            or not all(_id(job[key]) for key in ("id", "task", "agent"))
            or not isinstance(job["dependencies"], list)
            or not all(_id(dependency) for dependency in job["dependencies"])
            or job["dependencies"] != sorted(set(job["dependencies"]))
        ):
            raise LedgerRejected("invalid_plan_job")
        acceptance_rule(job)
        _inputs(job)
        if job["id"] in jobs or job["task"] in tasks:
            raise LedgerRejected("duplicate_plan_job_or_task")
        provider = job["provider"]
        timeout = job["timeout_seconds"]
        instruction = job["instruction"]
        if (
            not isinstance(provider, str)
            or provider not in PROVIDERS
            or not _model_name(job["model"], provider)
            or not isinstance(instruction, str)
            or not 1 <= len(instruction.strip()) <= 8000
            or "\x00" in instruction
            or type(timeout) is not int
            or not 1 <= timeout <= 600
            or not isinstance(job["estimate"], dict)
        ):
            raise LedgerRejected("invalid_plan_job")
        estimate = _resources(job["estimate"])
        if estimate.cost_microusd or estimate.slots != 1 or not estimate.tokens or estimate.wall_seconds < timeout:
            raise LedgerRejected("invalid_plan_estimate")
        jobs[job["id"]] = job
        tasks.add(job["task"])
    return jobs


def validate_plan(plan: dict, state: dict) -> dict:
    """Return jobs keyed by job ID after checking the exact workspace and DAG."""
    jobs = _jobs(plan)
    if not isinstance(state.get("project"), dict) or state["project"].get("id") != plan["project"]:
        raise LedgerRejected("plan_project_mismatch")
    by_task = {job["task"]: job for job in jobs.values()}
    dependents = {task_id: [] for task_id in by_task}
    remaining = {}
    for task_id, job in by_task.items():
        task = state["tasks"].get(task_id)
        if not task or task.get("id") != task_id or task.get("scopes") != []:
            raise LedgerRejected("plan_read_only_task_required")
        agent = state["agents"].get(job["agent"])
        if agent is None:
            raise LedgerRejected("plan_worker_unknown")
        if agent.get("provider", "codex") != worker_provider(job["provider"]):
            raise LedgerRejected("plan_worker_provider_mismatch")
        live = task.get("dependencies")
        if not isinstance(live, list) or not all(_id(item) for item in live) or sorted(live) != job["dependencies"]:
            raise LedgerRejected("plan_dependencies_changed")
        remaining[task_id] = len(live)
        for parent in live:
            if parent not in by_task:
                raise LedgerRejected("plan_dependency_out_of_scope")
            dependents[parent].append(task_id)
    ready = deque(task_id for task_id, count in remaining.items() if count == 0)
    visited = 0
    while ready:
        visited += 1
        for child in dependents[ready.popleft()]:
            remaining[child] -= 1
            if remaining[child] == 0:
                ready.append(child)
    if visited != len(by_task):
        raise LedgerRejected("plan_dependency_cycle")
    return jobs


def _job(jobs, job_id):
    if not _id(job_id) or job_id not in jobs:
        raise LedgerRejected("job_out_of_scope")
    return jobs[job_id]


def _queue_id(plan, job_id):
    material = f"{plan_digest(plan)}:{job_id}".encode("ascii")
    return "v3-" + hashlib.sha256(material).hexdigest()[:56]


def job_queue_id(plan: dict, job_id: str) -> str:
    _job(_jobs(plan), job_id)
    return _queue_id(plan, job_id)


def _spec(plan, job, claim):
    if not _id(claim):
        raise LedgerRejected("active_claim_mismatch")
    return {
        "schema_version": 1, "id": _queue_id(plan, job["id"]),
        "task": job["task"], "claim": claim, **{key: job[key] for key in QUEUE_JOB_FIELDS},
        "estimate": dict(job["estimate"]),
    }


def job_queue_spec(plan: dict, job_id: str, claim: str) -> dict:
    return _spec(plan, _job(_jobs(plan), job_id), claim)


def _binding(plan, job):
    return {
        "plan": plan["id"], "digest": plan_digest(plan), "job": job["id"],
        "acceptance_sha256": spec_digest(acceptance_rule(job)),
    }


def job_binding(plan: dict, job_id: str) -> dict:
    return _binding(plan, _job(_jobs(plan), job_id))


def _approval(plan, approved_digest):
    try:
        expected = plan_digest(plan)
    except (ValueError, TypeError):
        raise LedgerRejected("invalid_plan") from None
    if not _hash(approved_digest) or approved_digest != expected:
        raise LedgerRejected("plan_approval_digest_mismatch")


def _claim(task, job):
    assignment = task.get("assignment")
    if (
        not isinstance(assignment, dict)
        or assignment.get("agent") != job["agent"]
        or not _id(assignment.get("claim"))
    ):
        raise LedgerRejected("plan_worker_or_claim_mismatch")
    return assignment["claim"]


def _check_verified(plan, job, task, verified_jobs):
    receipt = verified_jobs.get(job["id"])
    expected = {
        **_binding(plan, job), "claim": _claim(task, job),
        "project": plan["project"], "task": job["task"], "agent": job["agent"],
        "queue_id": _queue_id(plan, job["id"]),
    }
    if (
        not isinstance(receipt, dict)
        or any(receipt.get(key) != value for key, value in expected.items())
        or not _id(receipt.get("run_id"))
        or not _hash(receipt.get("sha256"))
        or ("expected_sha256" in job and receipt["sha256"] != job["expected_sha256"])
    ):
        raise LedgerRejected("dependency_result_unverified")


def authorize_job(
    plan: dict, job_id: str, state: dict, *,
    approved_digest: str, approval_expires: str, now: str, mode: str, verified_jobs: dict,
) -> dict:
    """Check an approved plan before claiming a task and again before dispatch."""
    if mode != "execute":
        raise LedgerRejected("execution_mode_required")
    jobs = validate_plan(plan, state)
    job = _job(jobs, job_id)
    _approval(plan, approved_digest)
    try:
        expires, current = _utc(approval_expires), _utc(now)
    except (TypeError, ValueError):
        raise LedgerRejected("invalid_plan_approval_expiry") from None
    if expires <= current:
        raise LedgerRejected("plan_approval_expired")
    task = state["tasks"][job["task"]]
    if task.get("status") == "assigned":
        _claim(task, job)
        if task["assignment"].get("automation") != _binding(plan, job):
            raise LedgerRejected("plan_claim_ownership_mismatch")
    elif task.get("status") != "pending":
        raise LedgerRejected("plan_task_not_runnable")
    if job_id in verified_jobs:
        raise LedgerRejected("plan_job_already_verified")
    by_task = {item["task"]: item for item in jobs.values()}
    ancestors = list(job["dependencies"])
    seen = set()
    while ancestors:
        task_id = ancestors.pop()
        if task_id in seen:
            continue
        seen.add(task_id)
        parent = by_task[task_id]
        upstream = state["tasks"][task_id]
        if upstream.get("status") != "completed":
            raise LedgerRejected("dependency_incomplete")
        _check_verified(plan, parent, upstream, verified_jobs)
        ancestors.extend(parent["dependencies"])
    return job


def _queue_binding(plan, job, row, claim):
    expected = _spec(plan, job, claim)
    if (
        not isinstance(row, dict)
        or row.get("id") != expected["id"]
        or row.get("spec") != expected
        or row.get("automation") != _binding(plan, job)
        or row.get("digest") != spec_digest(expected)
    ):
        raise LedgerRejected("plan_queue_binding_mismatch")
    return expected


def check_plan_capacity(plan: dict, items: dict, limits) -> None:
    """Require capacity for all undispatched jobs plus the workspace ledger."""
    ledger = ledger_from_queue(items)
    _check_plan_capacity(plan, ledger, limits)


def _check_plan_capacity(plan, ledger, limits):
    estimates = [
        _resources(job["estimate"]) for job in _jobs(plan).values()
        if _queue_id(plan, job["id"]) not in ledger
    ]
    pending = Resources(
        sum(item.cost_microusd for item in estimates),
        sum(item.tokens for item in estimates),
        sum(item.wall_seconds for item in estimates),
        max((item.slots for item in estimates), default=0),
    )
    check_capacity(limits, committed_totals(ledger), pending)


def admit_job(
    plan: dict, job_id: str, state: dict, items: dict, limits, *,
    approved_digest: str, approval_expires: str, now: str, mode: str, verified_jobs: dict,
    verified_backend: tuple[str, str] | None, run_id: str, allow_subscription: bool = False,
    predecessor_results: dict | None = None,
) -> dict:
    """Reserve one exact authorized job against the whole workspace ledger."""
    job = authorize_job(
        plan, job_id, state, approved_digest=approved_digest, approval_expires=approval_expires,
        now=now, mode=mode, verified_jobs=verified_jobs,
    )
    task = state["tasks"][job["task"]]
    if task.get("status") != "assigned":
        raise LedgerRejected("active_claim_mismatch")
    claim = _claim(task, job)
    row = items.get(_queue_id(plan, job_id))
    expected = _queue_binding(plan, job, row, claim)
    if row.get("status") != "approved":
        raise LedgerRejected("plan_dispatch_replayed")
    if row.get("expires") != approval_expires:
        raise LedgerRejected("plan_queue_approval_mismatch")
    ledger = ledger_from_queue(items)
    if any(item["task"] == job["task"] and item["actual"] is None for item in ledger.values()):
        raise LedgerRejected("plan_task_run_unresolved")
    _check_plan_capacity(plan, ledger, limits)
    proposal = admit(
        ledger, limits, mode=mode, spec=expected, approved_digest=row["digest"],
        approval_expires=approval_expires, now=now, task=task,
        verified_backend=verified_backend, run_id=run_id, allow_subscription=allow_subscription,
    )
    if _inputs(job):
        payload = build_job_inputs(plan, job_id, verified_jobs, predecessor_results or {})
        proposal[expected["id"]]["inputs_sha256"] = hashlib.sha256(payload).hexdigest()
    return proposal


def verify_job_result(
    plan: dict, job_id: str, state: dict, row: dict, *,
    approved_digest: str, content: bytes,
) -> dict:
    """Build a receipt from a completed run whose private bytes the caller verified."""
    job = _job(validate_plan(plan, state), job_id)
    _approval(plan, approved_digest)
    task = state["tasks"][job["task"]]
    if task.get("status") not in {"assigned", "completed"}:
        raise LedgerRejected("active_claim_mismatch")
    claim = _claim(task, job)
    expected = _queue_binding(plan, job, row, claim)
    if (
        row.get("status") != "completed"
        or row.get("reconciliation") is not None
        or not _id(row.get("run_id"))
        or task["assignment"].get("automation") != _binding(plan, job)
    ):
        raise LedgerRejected("plan_result_unverified")
    ledger_from_queue({expected["id"]: row})
    result_sha256 = verify_result(job, content)
    if not isinstance(row.get("result"), dict) or row["result"].get("sha256") != result_sha256:
        raise LedgerRejected("plan_result_digest_mismatch")
    return {
        **_binding(plan, job), "queue_id": expected["id"], "claim": claim,
        "project": plan["project"], "task": job["task"], "agent": job["agent"],
        "run_id": row["run_id"], "sha256": result_sha256,
    }


def _object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate result key")
    return data


def _constant(_value):
    raise ValueError("nonfinite result number")


def _result_object(content):
    try:
        result = json.loads(content.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
        if not isinstance(result, dict):
            raise ValueError
        # Reject invalid Unicode and nonfinite numbers even in unselected nested values.
        json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError, OverflowError):
        raise LedgerRejected("invalid_result_json") from None
    return result


def verify_result(job: dict, content: bytes) -> str:
    """Verify exact output bytes against one plan-covered acceptance rule."""
    rule = acceptance_rule(job)
    if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_RESULT_BYTES:
        raise LedgerRejected("result_bytes_required")
    actual = hashlib.sha256(content).hexdigest()
    if "expected_sha256" in job:
        if actual != job["expected_sha256"]:
            raise LedgerRejected("plan_result_digest_mismatch")
        return actual
    result = _result_object(content)
    if any(key not in result or not _matches_type(result[key], kind)
           for key, kind in rule["required"].items()):
        raise LedgerRejected("result_fields_mismatch")
    field, expected = rule["outcome"]["field"], rule["outcome"]["equals"]
    if type(result[field]) is not type(expected) or result[field] != expected:
        raise LedgerRejected("result_outcome_mismatch")
    return actual


def build_job_inputs(plan: dict, job_id: str, verified_jobs: dict, results: dict) -> bytes:
    """Package only approved tasks’ reverified private predecessor data."""
    jobs = _jobs(plan)
    job = _job(jobs, job_id)
    inputs = _inputs(job)
    if not isinstance(results, dict) or results.keys() != set(inputs):
        raise LedgerRejected("dependency_input_scope_mismatch")
    by_task = {item["task"]: item for item in jobs.values()}
    data = {}
    for task_id, fields in inputs.items():
        source = by_task.get(task_id)
        if source is None:
            raise LedgerRejected("plan_dependency_out_of_scope")
        receipt = verified_jobs.get(source["id"])
        expected = {
            **_binding(plan, source), "project": plan["project"], "task": source["task"],
            "agent": source["agent"], "queue_id": _queue_id(plan, source["id"]),
        }
        if (
            not isinstance(receipt, dict)
            or any(receipt.get(key) != value for key, value in expected.items())
            or not _id(receipt.get("claim"))
            or not _id(receipt.get("run_id"))
        ):
            raise LedgerRejected("dependency_result_unverified")
        content = results[task_id]
        if verify_result(source, content) != receipt.get("sha256"):
            raise LedgerRejected("dependency_input_digest_mismatch")
        doc = _result_object(content)
        if any(field not in doc for field in fields):
            raise LedgerRejected("dependency_input_field_missing")
        data[task_id] = {field: doc[field] for field in fields}
    encoded = (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if len(encoded) > MAX_INPUT_BYTES:
        raise LedgerRejected("dependency_inputs_too_large")
    return encoded
