"""Policy gates for bounded autonomous missions and their artifact receipts."""

from dataclasses import asdict
from hashlib import sha256
from pathlib import PurePosixPath
import re
import unicodedata

from .ledger import (
    LedgerRejected, _id, _resources, admit, check_capacity, committed_totals,
    ledger_from_queue, spec_digest, worker_provider,
)
from .policy import Resources, _path, _utc


_DIGEST = re.compile(r"[a-f0-9]{64}")
_CONTROL_PATHS = frozenset({".git", ".project-os"})


def _sha256(value):
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def mission_digest(plan: dict) -> str:
    """Hash the frozen plan, including its instructions, grant, and repair policy."""
    try:
        return spec_digest(plan)
    except (TypeError, ValueError, UnicodeError):
        raise LedgerRejected("invalid_mission_plan") from None


def artifact_path(value: str) -> str:
    """Check a lexical path before the publisher's no-follow filesystem checks."""
    try:
        normalized = _path(value)
    except ValueError:
        raise LedgerRejected("invalid_mission_artifact_path") from None
    if (
        ":" in value or any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value)
    ):
        raise LedgerRejected("invalid_mission_artifact_path")
    if any(
        part.casefold() in _CONTROL_PATHS for part in PurePosixPath(normalized).parts
    ):
        raise LedgerRejected("protected_mission_artifact_path")
    return normalized


def check_approval(plan: dict, approval: dict, *, project_id: str, mode: str, now: str) -> None:
    """Validate the current execution authority for a single trusted project."""
    if mode != "execute":
        raise LedgerRejected("execution_mode_required")
    if not _id(project_id) or plan.get("project") != project_id:
        raise LedgerRejected("mission_project_mismatch")
    if not isinstance(approval, dict) or approval.get("digest") != mission_digest(plan):
        raise LedgerRejected("mission_approval_digest_mismatch")
    try:
        expires, current = _utc(approval.get("expires")), _utc(now)
    except (TypeError, ValueError):
        raise LedgerRejected("invalid_mission_approval_expiry") from None
    if expires <= current:
        raise LedgerRejected("mission_approval_expired")


def repair_ceiling(max_repairs: int) -> int:
    """Return the number of turns authorized over the life of a mission."""
    if type(max_repairs) is not int or max_repairs < 0:
        raise LedgerRejected("invalid_mission_repair_ceiling")
    return 1 + max_repairs


def _scale(estimate: Resources, turns: int) -> Resources:
    return Resources(
        estimate.cost_microusd * turns, estimate.tokens * turns,
        estimate.wall_seconds * turns, estimate.slots if turns else 0,
    )


def _check_approved_capacity(approved, history, outstanding):
    try:
        check_capacity(approved, committed_totals(history), outstanding)
    except LedgerRejected as error:
        raise LedgerRejected("mission_budget_exceeded", error.dimensions) from None


def verdict_digest(
    verification: dict, parent: dict, required_check_ids, *, require_failure: bool,
) -> str:
    """Bind an observed candidate verdict to its settled adapter run."""
    if (
        not isinstance(verification, dict)
        or parent.get("status") != "completed"
        or not _id(parent.get("id"))
        or not _id(parent.get("run_id"))
        or not _sha256(parent.get("result_sha256"))
        or verification.get("attempt_id") != parent["id"]
        or verification.get("run_id") != parent["run_id"]
        or verification.get("result_sha256") != parent["result_sha256"]
    ):
        raise LedgerRejected("mission_verdict_binding_mismatch")
    from workstreams.OS06.remediation import verify_binding

    expected = tuple(required_check_ids)
    if not expected or not all(_id(key) for key in expected) or len(set(expected)) != len(expected):
        raise LedgerRejected("invalid_mission_check_coverage")
    try:
        normalized = verify_binding(parent, verification, set(expected))
    except (TypeError, ValueError, KeyError):
        raise LedgerRejected("invalid_mission_check_coverage") from None
    failed = any(item["status"] == "fail" for item in normalized["checks"])
    if failed != require_failure:
        raise LedgerRejected("mission_confirmed_failure_required" if require_failure else "mission_checks_failed")
    return spec_digest(normalized)


def mission_job(plan: dict, job_id: str) -> dict:
    jobs = plan.get("jobs", ())
    matches = [job for job in jobs if job.get("id") == job_id]
    if not _id(job_id) or len(matches) != 1:
        raise LedgerRejected("mission_job_out_of_scope")
    job = matches[0]
    artifact_path(job.get("artifact"))
    return job


def authorize_worker(plan: dict, job_id: str, state: dict, worker_id: str) -> dict:
    """Check the selected worker against the frozen choice and current registry."""
    job = mission_job(plan, job_id)
    if (state.get("project") or {}).get("id") != plan.get("project"):
        raise LedgerRejected("mission_project_mismatch")
    pinned, eligible = plan.get("agent"), plan.get("eligible_agents")
    if (pinned is None) == (eligible is None):
        raise LedgerRejected("invalid_mission_worker_grant")
    choices = [pinned] if pinned is not None else eligible
    if (
        not isinstance(choices, list)
        or not choices
        or not all(_id(key) for key in choices)
        or len(set(choices)) != len(choices)
    ):
        raise LedgerRejected("invalid_mission_worker_grant")
    if not _id(worker_id) or worker_id not in choices or job.get("agent", worker_id) != worker_id:
        raise LedgerRejected("mission_worker_out_of_scope")
    worker = state.get("agents", {}).get(worker_id)
    if (
        not isinstance(worker, dict)
        or worker.get("id") != worker_id
        or worker.get("enabled", True) is not True
        or worker.get("provider", "codex") != worker_provider(plan["provider"])
    ):
        raise LedgerRejected("mission_worker_unavailable")
    required = plan.get("capabilities", [])
    advertised = worker.get("capabilities", [])
    if not isinstance(required, list) or not all(_id(name) for name in required):
        raise LedgerRejected("invalid_mission_worker_grant")
    if not isinstance(advertised, list) or not all(_id(name) for name in advertised) or not set(required) <= set(advertised):
        raise LedgerRejected("mission_worker_capability_missing")
    scopes = worker.get("scopes", worker.get("write_scopes", []))
    target = PurePosixPath(job["artifact"])
    if not isinstance(scopes, list):
        raise LedgerRejected("mission_worker_artifact_out_of_scope")
    if not any(scope == "." or target.is_relative_to(artifact_path(scope)) for scope in scopes):
        raise LedgerRejected("mission_worker_artifact_out_of_scope")
    return worker


def attempt_binding(plan: dict, job_id: str, number: int, worker_id: str, *,
                    parent_verdict_digest: str | None = None) -> dict:
    """Create nonsensitive immutable metadata for the queue row."""
    from workstreams.OS06.remediation import attempt_id

    job = mission_job(plan, job_id)
    if type(number) is not int or not 1 <= number <= repair_ceiling(plan.get("max_repairs")):
        raise LedgerRejected("mission_dispatch_limit")
    if not _id(worker_id) or (number == 1 and parent_verdict_digest is not None) or (
        number > 1 and not _sha256(parent_verdict_digest)
    ):
        raise LedgerRejected("invalid_mission_attempt_binding")
    return {
        "project": plan["project"], "mission": plan["id"], "plan_digest": mission_digest(plan),
        "job": job_id, "attempt_id": attempt_id(plan, number, job_id=job_id), "number": number,
        "worker": worker_id, "artifact": job["artifact"], "parent_verdict_digest": parent_verdict_digest,
    }


def authorize_attempt(plan: dict, job_id: str, state: dict, attempts: list, *,
                      approval: dict, now: str, mode: str, worker_id: str, number: int,
                      parent_verdict_digest: str | None = None) -> dict:
    """Recheck one exact proposed dispatch against replayed, trusted job history."""
    from workstreams.OS06.remediation import evaluate_remediation

    check_approval(plan, approval, project_id=(state.get("project") or {}).get("id"), mode=mode, now=now)
    authorize_worker(plan, job_id, state, worker_id)
    job = mission_job(plan, job_id)
    binding = attempt_binding(plan, job_id, number, worker_id, parent_verdict_digest=parent_verdict_digest)
    try:
        decision = evaluate_remediation(
            plan, attempts, approval=approval, required_check_ids=job["check_ids"],
            now=now, budget_available=True, job_id=job_id, artifact=job["artifact"],
        )
    except (TypeError, ValueError, KeyError):
        raise LedgerRejected("mission_attempt_history_invalid") from None
    operation = decision.get("operation") or {}
    if (
        operation.get("kind") not in {"start", "resume_dispatch", "repair"}
        or operation.get("attempt_id") != binding["attempt_id"]
        or operation.get("parent_verdict_digest") != parent_verdict_digest
    ):
        raise LedgerRejected("mission_attempt_not_authorized")
    return binding


def verify_mission_result(rule: dict, content: bytes) -> str:
    """Verify the exact bytes eligible for publication under the approved check."""
    from .automation import verify_result

    if not isinstance(content, bytes) or not content:
        raise LedgerRejected("result_bytes_required")
    try:
        content.decode("utf-8")
    except UnicodeError:
        raise LedgerRejected("invalid_result_utf8") from None
    if isinstance(rule, dict) and set(rule) == {"type", "expected"} and rule["type"] == "sha256":
        return verify_result({"expected_sha256": rule["expected"]}, content)
    return verify_result({"acceptance": rule}, content)


def publication_receipt(
    plan: dict, job_id: str, attempt: dict, verification: dict, content: bytes, *,
    approval: dict, project_id: str, mode: str, now: str, target: str,
) -> dict:
    """Prove a current, exact-path write from a settled run and passing checks."""
    from workstreams.OS06.remediation import attempt_id

    check_approval(plan, approval, project_id=project_id, mode=mode, now=now)
    job = mission_job(plan, job_id)
    path = artifact_path(target)
    if path != job["artifact"]:
        raise LedgerRejected("mission_publication_path_mismatch")
    number = attempt.get("number")
    if (
        type(number) is not int or not 1 <= number <= repair_ceiling(plan.get("max_repairs"))
        or attempt.get("id") != attempt_id(plan, number, job_id=job_id)
        or attempt.get("reconciliation") is not None
    ):
        raise LedgerRejected("mission_publication_attempt_mismatch")
    passed = verdict_digest(verification, attempt, job["check_ids"], require_failure=False)
    actual_sha256 = verify_mission_result(job["acceptance"], content)
    if actual_sha256 != attempt["result_sha256"]:
        raise LedgerRejected("mission_publication_result_mismatch")
    return {
        "project": project_id, "mission": plan["id"], "plan_digest": approval["digest"], "job": job_id,
        "attempt_id": attempt["id"], "run_id": attempt["run_id"], "number": number,
        "path": path, "result_sha256": actual_sha256, "verdict_digest": passed,
    }


def _attempt_ledger(plan, job, ledger, items):
    from workstreams.OS06.remediation import attempt_id

    prefix = {"project": plan["project"], "mission": plan["id"], "job": job["id"],
              "plan_digest": mission_digest(plan), "artifact": job["artifact"]}
    found = {}
    ceiling = repair_ceiling(plan["max_repairs"])
    for key, record in items.items():
        metadata = record.get("mission")
        if not isinstance(metadata, dict) or any(
            metadata.get(field) != prefix[field] for field in ("project", "mission", "job")
        ):
            continue
        number = metadata.get("number")
        if (
            any(metadata.get(field) != value for field, value in prefix.items())
            or type(number) is not int
            or not 1 <= number <= ceiling
            or metadata.get("attempt_id") != key
            or key != attempt_id(plan, number, job_id=job["id"])
        ):
            raise LedgerRejected("mission_budget_history_mismatch")
        if key in ledger:
            if ledger[key]["estimate"] != asdict(_resources(plan["estimate"])):
                raise LedgerRejected("mission_budget_history_mismatch")
            found[key] = ledger[key]
    return found


def check_workspace_capacity(plan: dict, items: dict, limits, *, published: dict | None = None) -> None:
    """Cover all remaining approved turns plus the shared workspace ledger."""
    ledger = ledger_from_queue(items)
    estimate = _resources(plan["estimate"])
    if estimate.cost_microusd or estimate.slots != 1 or not estimate.tokens or not estimate.wall_seconds:
        raise LedgerRejected("invalid_mission_turn_estimate")
    ceiling = repair_ceiling(plan["max_repairs"])
    remaining = 0
    mission_history = {}
    for job in plan["jobs"]:
        history = _attempt_ledger(plan, job, ledger, items)
        mission_history.update(history)
        if job["id"] in (published or {}):
            continue
        turns = ceiling - len(history)
        remaining += turns
        if turns:
            _check_approved_capacity(_scale(estimate, ceiling), history, _scale(estimate, turns))
    outstanding = _scale(estimate, remaining)
    _check_approved_capacity(_scale(estimate, ceiling * len(plan["jobs"])), mission_history, outstanding)
    check_capacity(limits, committed_totals(ledger), outstanding)


def dependency_payload(
    plan: dict, job_id: str, publications: dict, contents: dict,
) -> tuple[dict, str | None]:
    """Authorize only the verified bytes of direct approved predecessors."""
    from workstreams.OS06.remediation import attempt_id

    job = mission_job(plan, job_id)
    expected = set(job["dependencies"])
    if not isinstance(contents, dict) or contents.keys() != expected:
        raise LedgerRejected("mission_dependency_scope_mismatch")
    data = {}
    for key in sorted(expected):
        predecessor = mission_job(plan, key)
        receipt = publications.get(key)
        if not isinstance(receipt, dict):
            raise LedgerRejected("mission_dependency_unverified")
        number = receipt.get("number")
        if (
            receipt.get("project") != plan["project"] or receipt.get("mission") != plan["id"]
            or receipt.get("plan_digest") != mission_digest(plan) or receipt.get("job") != key
            or receipt.get("path") != predecessor["artifact"] or not _id(receipt.get("run_id"))
            or not _sha256(receipt.get("verdict_digest"))
            or type(number) is not int or not 1 <= number <= repair_ceiling(plan["max_repairs"])
            or receipt.get("attempt_id") != attempt_id(plan, number, job_id=key)
        ):
            raise LedgerRejected("mission_dependency_unverified")
        content = contents[key]
        result_digest = verify_mission_result(predecessor["acceptance"], content)
        if receipt.get("result_sha256") != result_digest:
            raise LedgerRejected("mission_dependency_result_mismatch")
        data[key] = content.decode("utf-8")
    if not data:
        return {}, None
    return data, spec_digest(data)


def admit_attempt(
    plan: dict, job_id: str, state: dict, attempts: list, items: dict, limits, *,
    approval: dict, now: str, mode: str, worker_id: str, number: int, run_id: str,
    verified_backend: tuple[str, str] | None, allow_subscription: bool = False,
    parent_verdict_digest: str | None = None,
    publications: dict | None = None, predecessor_results: dict | None = None,
) -> dict:
    """Reserve the current exact mission turn through the normal queue gate."""
    binding = authorize_attempt(
        plan, job_id, state, attempts, approval=approval, now=now, mode=mode, worker_id=worker_id,
        number=number, parent_verdict_digest=parent_verdict_digest,
    )
    job = mission_job(plan, job_id)
    if job_id in (publications or {}):
        raise LedgerRejected("mission_already_published")
    key = binding["attempt_id"]
    row = items.get(key)
    if (
        not isinstance(row, dict)
        or row.get("id") != key
        or row.get("mission") != binding
        or row.get("status") != "approved"
        or row.get("expires") != approval["expires"]
    ):
        raise LedgerRejected("mission_queue_binding_mismatch")
    task_id = job["task"]
    task = state["tasks"].get(task_id) or {}
    assigned = task.get("assignment") or {}
    owner = {"id": plan["id"], "digest": approval["digest"], "job": job_id}
    if (
        assigned.get("agent") != worker_id or not _id(assigned.get("claim"))
        or assigned.get("mission") != owner or task.get("mission") != owner
    ):
        raise LedgerRejected("mission_worker_claim_mismatch")
    spec = row.get("spec")
    prompt = job["instruction"]
    if number > 1:
        prior = attempts[number - 2]
        failure = prior["verification"]
        if verdict_digest(failure, prior, job["check_ids"], require_failure=True) != parent_verdict_digest:
            raise LedgerRejected("mission_attempt_history_mismatch")
    expected_spec = {
        "schema_version": 1, "id": key, "task": task_id, "claim": assigned["claim"],
        "instruction": prompt, "provider": plan["provider"], "model": plan["model"],
        "timeout_seconds": plan["timeout_seconds"], "estimate": plan["estimate"],
    }
    if spec != expected_spec or row.get("digest") != spec_digest(expected_spec):
        raise LedgerRejected("mission_queue_spec_mismatch")
    ledger = ledger_from_queue(items)
    history = _attempt_ledger(plan, job, ledger, items)
    expected_history = {item["id"] for item in attempts if item.get("run_id") is not None}
    if history.keys() != expected_history:
        raise LedgerRejected("mission_attempt_history_mismatch")
    for item in attempts:
        if item["id"] in history:
            stored = items[item["id"]]
            if (
                item["status"] != stored["status"]
                or stored.get("reconciliation") is not None
                or item["run_id"] != stored["run_id"]
                or item.get("result_sha256") != (stored.get("result") or {}).get("sha256")
                or item.get("parent_verdict_digest") != stored["mission"].get("parent_verdict_digest")
            ):
                raise LedgerRejected("mission_attempt_history_mismatch")
    if any(record["task"] == task_id and record["actual"] is None for record in ledger.values()):
        raise LedgerRejected("mission_attempt_unresolved")
    check_workspace_capacity(plan, items, limits, published=publications)
    _, inputs_sha256 = dependency_payload(plan, job_id, publications or {}, predecessor_results or {})
    proposed = admit(
        ledger, limits, mode=mode, spec=spec, approved_digest=row["digest"], approval_expires=row["expires"],
        now=now, task=task, verified_backend=verified_backend, run_id=run_id,
        allow_subscription=allow_subscription,
    )
    if inputs_sha256 is not None:
        proposed[key]["inputs_sha256"] = inputs_sha256
    return proposed
