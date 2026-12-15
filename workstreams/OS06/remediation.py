"""Pure v0.4 mission remediation decisions over durable attempt history."""

import re

from workstreams.OS07.ledger import spec_digest
from workstreams.OS07.mission_policy import mission_digest, repair_ceiling

from .monitor import identifier, integer, require, timestamp


def attempt_id(plan, number, *, job_id=None):
    """Return the single stable queue identity for this plan and attempt slot."""
    integer(number, 1)
    job = identifier(job_id if job_id is not None else plan["id"])
    return "mission-run-" + spec_digest([plan["project"], plan["id"], mission_digest(plan), job, number])[:56]


def sha256_string(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def decision(status, reason, operation=None):
    return {"status": status, "reason": reason, "operation": operation}


def verify_binding(attempt, verdict, check_ids):
    """Normalize one trusted recheck with complete run-specific evidence."""
    require(verdict["attempt_id"] == attempt["id"] and verdict["run_id"] == attempt["run_id"]
            and verdict["result_sha256"] == attempt["result_sha256"], "verification binding changed")
    require(isinstance(verdict["checks"], list), "verification checks must be an array")
    checks = {}
    for check in verdict["checks"]:
        check_id = identifier(check["id"])
        require(check_id in check_ids and check_id not in checks, "verification check coverage changed")
        status = check["status"]
        require(status in ("pass", "fail"), "unknown check status")
        normalized = {"id": check_id, "status": status}
        if status == "fail":
            code = check.get("code")
            require(isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code),
                    "invalid diagnosis code")
            normalized["code"] = code
        checks[check_id] = normalized
    require(checks.keys() == check_ids, "verification check coverage changed")
    return {"attempt_id": verdict["attempt_id"], "run_id": verdict["run_id"],
            "result_sha256": verdict["result_sha256"], "checks": [checks[key] for key in sorted(checks)]}


def validate_history(plan, attempts, check_ids, ceiling, job_id, artifact):
    require(isinstance(attempts, list) and len(attempts) <= ceiling, "attempt count exceeds policy")
    prior_failure = None
    run_ids = set()
    for number, attempt in enumerate(attempts, start=1):
        require(integer(attempt["number"], 1) == number and attempt["id"] == attempt_id(plan, number, job_id=job_id),
                "attempt identity or sequence changed")
        require(attempt.get("parent_verdict_digest") == prior_failure, "repair cause changed")
        status = attempt["status"]
        require(status in {"queued", "approved", "dispatching", "completed", "uncertain", "stopped", "failed"},
                "unknown attempt status")
        run_id = attempt.get("run_id")
        if status in {"queued", "approved"}:
            require(run_id is None and attempt.get("reservation") is None, "attempt already has dispatch history")
        if run_id is not None:
            require(identifier(run_id) not in run_ids, "attempt run ID was reused")
            run_ids.add(run_id)

        verdict = attempt.get("verification")
        publication = attempt.get("publication")
        if status == "completed" and attempt.get("reconciliation") is None:
            identifier(run_id)
            require(sha256_string(attempt.get("result_sha256")), "completed attempt has no result digest")
        else:
            require(verdict is None, "only observed completed attempts may have verification")

        normalized = verify_binding(attempt, verdict, check_ids) if verdict is not None else None
        failures = [row for row in normalized["checks"] if row["status"] == "fail"] if normalized else []
        checked_digest = spec_digest(normalized) if normalized else None
        prior_failure = checked_digest if failures else None
        if number < len(attempts):
            require(prior_failure is not None and publication is None,
                    "only a confirmed failed check may precede a repair")
        if publication is not None:
            require(checked_digest is not None and not failures
                    and publication.get("verdict_digest") == checked_digest
                    and publication.get("attempt_id") == attempt["id"]
                    and publication.get("run_id") == run_id
                    and publication.get("result_sha256") == attempt["result_sha256"],
                    "publication must bind a fresh passing verdict")
            if artifact is not None:
                require(publication.get("path") == artifact, "publication target changed")
    if not attempts:
        return None, [], None
    return attempts[-1], failures, checked_digest


def evaluate_remediation(plan, attempts, *, approval, required_check_ids, now, budget_available,
                         job_id=None, artifact=None):
    """Propose one stable operation after validating all prior repair lineage.

    The caller derives the check set and approval from persisted trusted state,
    verifies filesystem bytes, and serializes all effects under its writer locks.
    """
    current = timestamp(now)
    identifier(plan["id"])
    identifier(plan["project"])
    job_id = identifier(job_id if job_id is not None else plan["id"])
    artifact = artifact if artifact is not None else plan.get("artifact")
    ceiling = repair_ceiling(plan["max_repairs"])
    require(type(budget_available) is bool, "budget availability must be a boolean")
    keys = [identifier(key) for key in required_check_ids]
    check_ids = set(keys)
    require(bool(check_ids) and len(check_ids) == len(keys), "required check IDs must be unique")
    plan_hash = mission_digest(plan)
    if approval is not None and approval["digest"] != plan_hash:
        return decision("held", "approval_digest_mismatch")
    attempt, failures, checked_digest = validate_history(plan, attempts, check_ids, ceiling, job_id, artifact)
    if attempt is not None and attempt.get("publication") is not None:
        return decision("completed", "verified_artifact_published")
    if attempt is not None and attempt.get("reconciliation") is not None:
        return decision("held", "dispatch_reconciled_without_observed_result")
    if attempt is not None and attempt["status"] in {"dispatching", "uncertain", "stopped", "failed"}:
        reason = {"dispatching": "dispatch_outcome_pending", "uncertain": "dispatch_outcome_uncertain",
                  "stopped": "dispatch_stopped", "failed": "dispatch_failed_without_verdict"}
        return decision("held", reason[attempt["status"]])
    if approval is None:
        return decision("waiting", "awaiting_approval")
    if current >= timestamp(approval["expires"]):
        return decision("held", "approval_expired")

    if attempt is None:
        number, kind = 1, "start"
    elif attempt["status"] in {"queued", "approved"}:
        number, kind = attempt["number"], "resume_dispatch"
    elif attempt.get("verification") is None:
        number, kind = attempt["number"], "verify"
    elif not failures:
        number, kind = attempt["number"], "publish"
    elif attempt["number"] == ceiling:
        return decision("exhausted", "repair_limit_reached")
    else:
        number, kind = attempt["number"] + 1, "repair"
    if kind in {"start", "resume_dispatch", "repair"} and not budget_available:
        return decision("held", "budget_unavailable")

    operation = {"kind": kind, "project": plan["project"], "mission": plan["id"], "plan_digest": plan_hash,
                 "job": job_id, "attempt_id": attempt_id(plan, number, job_id=job_id), "number": number}
    if kind in {"verify", "publish"}:
        operation.update(run_id=attempt["run_id"], result_sha256=attempt["result_sha256"])
    if kind == "publish":
        operation["verdict_digest"] = checked_digest
    if kind == "repair":
        operation.update(parent_verdict_digest=checked_digest, failed_checks=failures,
                         failed_result_sha256=attempt["result_sha256"])
    if kind == "resume_dispatch" and number > 1:
        operation["parent_verdict_digest"] = attempt["parent_verdict_digest"]
    return decision("action_required", kind, operation)
