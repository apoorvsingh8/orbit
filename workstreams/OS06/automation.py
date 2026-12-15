"""Propose progress from trusted, replayed automation state."""

import re

from workstreams.OS07.automation import job_binding, job_queue_id, job_queue_spec, plan_digest, validate_plan
from workstreams.OS07.ledger import LedgerRejected, spec_digest
from .monitor import timestamp


PLAN_BLOCKERS = {"held": "plan_held", "failed": "plan_failed", "superseded": "plan_superseded",
                 "stopped": "plan_stopped"}
QUEUE_BLOCKERS = {"uncertain": "outcome_uncertain", "dispatching": "outcome_pending",
                  "stopped": "run_stopped", "failed": "run_failed", "held": "job_held",
                  "superseded": "job_superseded"}


def plan_gate(record, project, now):
    plan = record["plan"]
    if plan_digest(plan) != record["digest"] or record.get("approved_digest", record["digest"]) != record["digest"]:
        return "plan_digest_mismatch", False
    try:
        validate_plan(plan, project)
    except LedgerRejected as error:
        return error.reason, False
    state = record.get("status", "approved" if record.get("expires") else "added")
    if state != "approved":
        return PLAN_BLOCKERS.get(state, "awaiting_approval"), False
    if not record.get("expires"):
        return "awaiting_approval", False
    if timestamp(record["expires"]) <= now:
        return "approval_expired", True
    return None, True


def inspect_job(record, job, task, queue, gate, unresolved):
    plan = record["plan"]
    key = job_queue_id(plan, job["id"])
    binding = job_binding(plan, job["id"])
    assignment = task.get("assignment") or {}
    claim = assignment.get("claim")
    operation = {"project": record["plan"]["project"], "plan": record["plan"]["id"],
                 "plan_digest": record["digest"], "job": job["id"], "agent": job["agent"],
                 "task": job["task"], "queue_id": key, "claim": claim}
    owned = assignment.get("automation") == binding and assignment.get("agent") == job["agent"] and bool(claim)
    entry = queue.get(key)
    held = job["id"] in record.get("job_holds", {})
    if held:
        return operation, "verification_held" if entry and entry["status"] == "completed" else "job_held"
    if (entry is None or entry["status"] in {"queued", "approved"}) and job["task"] in unresolved:
        return operation, "task_run_unresolved"
    if entry is None:
        if gate:
            return operation, gate
        if task["status"] == "pending" and not assignment:
            return {**operation, "phase": "claim"}, "dispatch"
        if task["status"] == "assigned" and owned:
            return {**operation, "phase": "enqueue"}, "dispatch"
        return operation, "foreign_claim_or_completion"

    if not owned:
        return operation, "queue_ownership_mismatch"
    expected = job_queue_spec(plan, job["id"], claim)
    if (entry.get("id") != key or entry.get("spec") != expected or entry.get("automation") != binding
            or entry.get("digest") != spec_digest(expected)):
        return operation, "queue_ownership_mismatch"
    status = entry["status"]
    if status in QUEUE_BLOCKERS:
        return operation, QUEUE_BLOCKERS[status]
    if status in {"queued", "approved"}:
        if entry.get("run_id") or entry.get("reservation"):
            return operation, "dispatch_history_present"
        if gate or task["status"] != "assigned":
            return operation, gate or "claim_inactive"
        if status == "approved" and entry.get("expires") != record["expires"]:
            return operation, "queue_expiry_mismatch"
        return {**operation, "phase": "approve" if status == "queued" else "run"}, "dispatch"
    if status != "completed" or entry.get("reconciliation"):
        return operation, "verified_result_missing"

    observed = (entry.get("result") or {}).get("sha256")
    run_id = entry.get("run_id")
    if not isinstance(observed, str) or re.fullmatch(r"[a-f0-9]{64}", observed) is None or not isinstance(run_id, str) or not run_id:
        return operation, "verified_result_missing"
    if "expected_sha256" in job and observed != job["expected_sha256"]:
        return operation, "result_hash_mismatch"
    receipt = {**binding, "project": plan["project"], "task": job["task"], "agent": job["agent"],
               "queue_id": key, "claim": claim, "run_id": run_id, "sha256": observed}
    operation["receipt"] = receipt
    if task["status"] == "completed":
        evidence_path = f"project-os-evidence/{key}.json"
        evidence_digest = spec_digest({"schema_version": 1, "verification": receipt})
        matches = any(item.get("automation") == receipt and item.get("claim") == claim
                      and item.get("path") == evidence_path and item.get("sha256") == evidence_digest
                      for item in task.get("evidence", ()))
        return operation, "verified" if matches else "completion_provenance_missing"
    if task["status"] != "assigned":
        return operation, "claim_inactive"
    return operation, gate or "verify"


def verified_chain(jobs, inspections):
    """Require each persisted verification to have a fully verified ancestry."""
    verified = {}
    outstanding = {job["task"]: job for job in jobs}
    while outstanding:
        next_ready = [task for task, job in outstanding.items()
                      if inspections[task][1] == "verified"
                      and all(parent in verified for parent in job["dependencies"])]
        if not next_ready:
            break
        for task in next_ready:
            verified[task] = inspections[task][0]["receipt"]
            del outstanding[task]
    return verified


def evaluate_automation(records, project, queue, *, now):
    """Return sanitized progress and operations ordered by plan and job ID.

    Records are the root plan projections with plan, digest, and optional expiry.
    Tasks and queue rows are the full canonical projections. All effects belong
    to the caller, including reading private results and applying guarded writes.
    """
    current = timestamp(now)
    views, operations = [], []
    unresolved = {row.get("spec", {}).get("task") for row in queue.values()
                  if row["status"] in {"dispatching", "uncertain"}}
    for record in sorted(records, key=lambda item: item["plan"]["id"]):
        plan = record["plan"]
        gate, approved = plan_gate(record, project, current)
        jobs = sorted(plan["jobs"], key=lambda job: job["id"])
        if approved:
            inspections = {job["task"]: inspect_job(record, job, project["tasks"][job["task"]],
                                                    queue, gate, unresolved) for job in jobs}
            verified = verified_chain(jobs, inspections)
        else:
            inspections = {job["task"]: ({}, gate) for job in jobs}
            verified = {}
        entries = []
        for job in jobs:
            operation, disposition = inspections[job["task"]]
            missing = [task for task in job["dependencies"] if task not in verified]
            if disposition in {"dispatch", "verify", "verified"} and missing:
                disposition = "dependencies_incomplete"
            if disposition in {"dispatch", "verify"}:
                inputs = {task: verified[task] for task in job.get("inputs", {})}
                operations.append({"kind": disposition, **operation, "dependency_results": inputs})
            entries.append({"id": job["id"], "task": job["task"], "agent": job["agent"],
                            "queue_id": operation.get("queue_id"), "status": disposition,
                            "dependencies": job["dependencies"], "dependency_blockers": missing,
                            "run_id": operation.get("receipt", {}).get("run_id")})
        completed = bool(entries) and all(entry["status"] == "verified" for entry in entries)
        views.append({"id": plan["id"], "project": plan["project"], "digest": record["digest"],
                      "expires": record.get("expires"), "status": "completed" if completed else gate or "approved",
                      "jobs": entries})
    return {"plans": views, "operations": operations}
