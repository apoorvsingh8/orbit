"""Durable, approved artifact missions supervised by the existing queue."""

from hashlib import sha256
from pathlib import Path, PurePosixPath

from workstreams.OS03.mission_plan import plan_mission, verify_candidate
from workstreams.OS04.mission_worker import plan_assignments
from workstreams.OS05 import worker_context
from workstreams.OS06.remediation import attempt_id, evaluate_remediation
from workstreams.OS07.ledger import LedgerRejected, spec_digest, worker_provider
from workstreams.OS07.mission_policy import (
    admit_attempt, authorize_attempt, authorize_worker, check_approval, check_workspace_capacity,
    dependency_payload, publication_receipt,
)

from .mission_artifact import current_digest, publish
from .model import get_task, identifier, require, utc_now
from .providers import SUBSCRIPTION_PROVIDERS
from .service_store import ServiceJournal, read, replace, safe_path, specification, timestamp


POLICY_FIELDS = {"schema_version", "provider", "model", "timeout_seconds", "estimate", "max_repairs"}
OPTIONAL = {"agent", "eligible_agents", "capabilities", "artifact", "acceptance", "deliverables", "memory_context"}


def mission_path(journal, kind, identity):
    identifier(identity)
    return safe_path(safe_path(journal.path / kind) / (identity + ".json"))


def records(journal):
    return [read(path, None) for path in sorted(safe_path(journal.path / "missions").glob("*.json"))]


def job_task(plan, job):
    return job["task"]


def attempt_key(plan, job, number):
    return attempt_id(plan, number, job_id=job["id"])


def worker(state, payload, artifact):
    eligible = payload.get("eligible_agents", [])
    if "agent" in payload:
        require(not eligible, "Specify agent or eligible_agents")
        eligible = [payload["agent"]]
    capabilities = payload.get("capabilities", [])
    require(isinstance(eligible, list) and eligible and isinstance(capabilities, list),
            "Mission requires an allowed worker list")
    for item in eligible + capabilities:
        identifier(item)
    provider = worker_provider(payload["provider"])
    for actor in sorted(set(eligible)):
        registered = state["agents"].get(actor)
        if (registered and registered.get("enabled", True) is True
                and registered.get("provider", "codex") == provider
                and set(capabilities) <= set(registered["capabilities"])
                and any(PurePosixPath(artifact).is_relative_to(scope) for scope in registered.get("scopes", []))):
            return actor
    raise ValueError("No registered mission worker matches the required capabilities")


def compile_plan(payload, state):
    require(isinstance(payload, dict) and POLICY_FIELDS | {"id", "project", "instruction"} <= payload.keys()
            and payload.keys() <= POLICY_FIELDS | {"id", "project", "instruction"} | OPTIONAL,
            "Invalid mission specification")
    require(type(payload["schema_version"]) is int and payload["schema_version"] == 1
            and payload["project"] == state["project"]["id"], "Mission project differs")
    identifier(payload["id"])
    require(type(payload["max_repairs"]) is int and 0 <= payload["max_repairs"] <= 3,
            "Mission supports zero to three approved repairs per job")
    text = payload["instruction"]
    require(isinstance(text, str) and 0 < len(text.strip()) <= 6000, "Founder instruction is required")
    proposed = plan_mission(payload)
    graph = {key: value for key, value in proposed.items() if key != "jobs"}
    pending = {job["id"]: job for job in proposed["jobs"]}
    ordered = []
    while pending:
        selected = [identity for identity in sorted(pending)
                    if set(pending[identity]["dependencies"]) <= {job["id"] for job in ordered}]
        require(selected, "Mission dependency cycle")
        for identity in selected:
            job = pending.pop(identity)
            ordered.append({**job, "agent": worker(state, payload, job["artifact"]), "checks": job["check_ids"]})
    opted_in = worker_context.descriptors(payload.get("memory_context", {}), (job["artifact"] for job in ordered))
    for job in ordered:
        if job["artifact"] in opted_in:
            job["memory_context"] = opted_in[job["artifact"]]
    plan = {**payload, "graph": graph, "jobs": ordered}
    for job in ordered:
        authorize_worker(plan, job["id"], state, job["agent"])
        queue_spec(plan, job, 1, "planned")
    return plan


def queue_spec(plan, job, number, claim):
    return specification({"schema_version": 1, "id": attempt_key(plan, job, number),
                          "task": job_task(plan, job), "claim": claim, "instruction": job["instruction"],
                          **{field: plan[field] for field in ("provider", "model", "timeout_seconds", "estimate")}})


def verify_plan(journal, record, state, items):
    plan = record["plan"]
    check_approval(plan, record, project_id=state["project"]["id"], mode="execute", now=utc_now())
    config = journal.config()
    require(plan["provider"] not in SUBSCRIPTION_PROVIDERS or config["allow_subscription"],
            "Subscription execution is disabled")
    check_workspace_capacity(plan, items, config["limits"], published=record["publications"])


def manage(root, args):
    journal = ServiceJournal(root)
    if args.action == "list":
        return public(journal, journal.replay()[1])
    if args.action == "show":
        result = read(mission_path(journal, "missions", args.id), None)
        require(result is not None, "Unknown mission")
        return result
    reply = {}

    def transaction(state):
        def commit(items):
            if args.action == "policy":
                path = mission_path(journal, "mission-policies", args.name)
                policy = read(Path(args.file), None)
                require(isinstance(policy, dict) and POLICY_FIELDS <= policy.keys()
                        and policy.keys() <= POLICY_FIELDS | OPTIONAL, "Invalid named mission policy")
                require(not path.exists(), "Mission policy already exists")
                document = policy
                reply.update(name=args.name, digest=spec_digest(policy))
            elif args.action == "approve":
                path = mission_path(journal, "missions", args.id)
                old = read(path, None)
                require(old and old["digest"] == args.digest == spec_digest(old["plan"]),
                        "Mission approval digest differs")
                require("expires" not in old, "Mission approval already recorded")
                document = {**old, "expires": args.expires, "approved_at": utc_now()}
                verify_plan(journal, document, state, items)
                reply.update(id=args.id, digest=args.digest, expires=args.expires)
            else:
                if args.action == "start":
                    policy = read(mission_path(journal, "mission-policies", args.policy), None)
                    require(policy is not None, "Unknown mission policy")
                    instruction = Path(args.instruction_file).read_text(encoding="utf-8") if args.instruction_file else args.instruction
                    require(not (args.instruction_file and args.instruction), "Supply exactly one instruction")
                    payload = {**policy, "id": args.id, "project": state["project"]["id"], "instruction": instruction}
                else:
                    payload = read(Path(args.file), None)
                plan = compile_plan(payload, state)
                path = mission_path(journal, "missions", plan["id"])
                require(not path.exists(), "Mission already exists")
                document = {"plan": plan, "digest": spec_digest(plan), "checks": {}, "publications": {}}
                if args.action == "start":
                    document["policy"] = {"name": args.policy, "sha256": spec_digest(policy)}
                reply.update(id=plan["id"], digest=document["digest"], jobs=len(plan["jobs"]))
            path.parent.mkdir(mode=0o700, exist_ok=True)
            replace(path, document)
            return None
        journal.update(commit)

    journal.store.transact(inspect=transaction)
    return reply


def attempts_for(plan, job, items):
    return [items[identity] for number in range(1, plan["max_repairs"] + 2)
            if (identity := attempt_key(plan, job, number)) in items]


def attempt_history(record, job, items):
    history = []
    for number, row in enumerate(attempts_for(record["plan"], job, items), 1):
        verification = record["checks"].get(row["id"])
        publication = record["publications"].get(job["id"])
        normalized = {**row, "number": number,
                      "result_sha256": (row.get("result") or {}).get("sha256"),
                      "parent_verdict_digest": row["mission"].get("parent_verdict_digest")}
        if verification:
            normalized["verification"] = verification
        if publication and publication["attempt_id"] == row["id"]:
            normalized["publication"] = publication
        history.append(normalized)
    return history


def dependencies_passed(journal, record, job):
    for dependency in job["dependencies"]:
        receipt = record["publications"].get(dependency)
        if not receipt or current_digest(journal.store.root, receipt["path"]) != receipt["result_sha256"]:
            return False
    return True


def safe_check(job, content):
    shape, accepted = job["check_ids"]
    try:
        text = content.decode("utf-8")
        require(text.strip(), "empty artifact")
    except (ValueError, UnicodeError):
        return [{"id": shape, "status": "fail", "code": "invalid_utf8_or_empty"},
                {"id": accepted, "status": "fail", "code": "candidate_format_failed"}]
    results = [{"id": shape, "status": "pass"}]
    try:
        verify_candidate(job["acceptance"], content)
    except LedgerRejected as exc:
        results.append({"id": accepted, "status": "fail", "code": exc.reason})
    else:
        results.append({"id": accepted, "status": "pass"})
    return results


def failure(verification):
    return next((check["code"] for check in verification.get("checks", []) if check["status"] == "fail"), None)


def persist(journal, record, update):
    path = mission_path(journal, "missions", record["plan"]["id"])
    def write(_items):
        current = read(path, None)
        require(current["digest"] == record["digest"], "Mission record changed")
        replace(path, update(current))
        return None
    journal.update(write)


def allowed_wait(record):
    return record.get("expires") and timestamp(record["expires"]) > timestamp(utc_now())


def inspect_attempt(record, job, items):
    history = attempt_history(record, job, items)
    advice = evaluate_remediation(record["plan"], history, approval=record if record.get("expires") else None,
                                  required_check_ids=job["check_ids"], now=utc_now(), budget_available=True,
                                  job_id=job["id"], artifact=job["artifact"])
    operation = advice["operation"] or {}
    return operation.get("kind", advice["status"]), history[-1] if history else None, operation, advice["reason"]


def public(journal, items):
    output = []
    for record in records(journal):
        plan = record["plan"]
        jobs = []
        for job in plan["jobs"]:
            stage, _, _, reason = inspect_attempt(record, job, items)
            publication = record["publications"].get(job["id"])
            if publication:
                try:
                    intact = current_digest(journal.store.root, publication["path"]) == publication["result_sha256"]
                except (OSError, ValueError):
                    intact = False
                stage = "completed" if intact else "artifact_changed"
            elif not allowed_wait(record) and stage in {"start", "repair", "resume", "approved"}:
                stage = "expired" if record.get("expires") else "awaiting_approval"
            elif stage == "start" and not set(job["dependencies"]) <= record["publications"].keys():
                stage = "waiting_dependencies"
            jobs.append({"id": job["id"], "artifact": job["artifact"], "agent": job["agent"],
                         "dependencies": job["dependencies"], "status": stage, "checks": job["checks"],
                         "requirement": next((row["id"] for row in plan["graph"]["requirements"]
                                              if row["artifact"] == job["artifact"]), None),
                         "reason": reason, "publication": publication,
                         "attempts": [{"id": row["id"], "run_id": row.get("run_id"),
                                       "status": row["status"], "verification": record["checks"].get(row["id"])}
                                      for row in attempts_for(plan, job, items)]})
        phases = {job["status"] for job in jobs}
        if phases == {"completed"}:
            status = "completed"
        elif not record.get("expires"):
            status = "awaiting_approval"
        elif not allowed_wait(record):
            status = "expired"
        elif phases & {"held", "exhausted", "artifact_changed"}:
            status = "held"
        else:
            status = "approved"
        output.append({"id": plan["id"], "project": plan["project"], "status": status,
                       "provider": plan["provider"], "model": plan["model"],
                       "digest": record["digest"], "expires": record.get("expires"),
                       "policy": record.get("policy"), "jobs": jobs,
                       "requirements": [{"id": item["id"], "artifact": item["artifact"]}
                                        for item in plan["graph"]["requirements"]]})
    return output


def candidate_queue(journal, record, job, operation):
    number = operation["number"]
    plan = record["plan"]
    identity = job_task(plan, job)
    owned = {"id": plan["id"], "digest": record["digest"], "job": job["id"]}

    def task_payload(state):
        verify_plan(journal, record, state, journal.replay()[1])
        require(dependencies_passed(journal, record, job), "Mission dependency artifact is unverified")
        require(current_digest(journal.store.root, job["artifact"]) is None,
                "Mission artifact already exists")
        return "task.added", {"id": identity, "title": f"Produce {job['artifact']}",
                              "dependencies": [job_task(plan, next(item for item in plan["jobs"] if item["id"] == dep))
                                               for dep in job["dependencies"]],
                              "capabilities": plan.get("capabilities", []), "scopes": [], "mission": owned}
    state = journal.store.replay()[1]
    if identity not in state["tasks"]:
        journal.store.transact(task_payload)
        state = journal.store.replay()[1]
    task = get_task(state, identity)
    require(task.get("mission") == owned, "Mission task identity collision")

    if task["status"] == "pending":
        def assign(current):
            verify_plan(journal, record, current, journal.replay()[1])
            require(dependencies_passed(journal, record, job), "Mission dependency artifact changed")
            require(current_digest(journal.store.root, job["artifact"]) is None, "Mission artifact already exists")
            active_missions = [
                other.get("mission") for other in current["tasks"].values() if other["status"] == "assigned"
            ]
            targets = [other["artifact"] for entry in records(journal) for other in entry["plan"]["jobs"]
                       if {"id": entry["plan"]["id"], "digest": entry["digest"], "job": other["id"]}
                       in active_missions]
            decision = plan_assignments(current, [{**job, "capabilities": plan.get("capabilities", []),
                                                   "provider": plan["provider"]}],
                                        authorize=lambda _, agent: bool(authorize_worker(plan, job["id"], current, agent["id"])),
                                        reserved_paths=targets)
            require(decision["assignments"], "No eligible mission worker is available")
            return "task.assigned", {"task": identity, "agent": job["agent"], "mission": owned}

        state, _ = journal.store.transact(assign)
        task = get_task(state, identity)

    def enqueue(current):
        task = get_task(current, identity)
        assignment = task.get("assignment") or {}
        require(task["status"] == "assigned" and assignment.get("mission") == owned,
                "Mission claim is unavailable")
        spec = queue_spec(plan, job, number, assignment["claim"])
        def select(items):
            verify_plan(journal, record, current, items)
            existing = items.get(spec["id"])
            provenance = authorize_attempt(plan, job["id"], current, attempt_history(record, job, items),
                                           approval=record, now=utc_now(), mode="execute",
                                           worker_id=job["agent"], number=number,
                                           parent_verdict_digest=operation.get("parent_verdict_digest"))
            if existing:
                require(existing["spec"] == spec and existing.get("mission") == provenance,
                        "Mission queue identity collision")
                return None
            return "queued", {"id": spec["id"], "spec": spec, "digest": spec_digest(spec),
                              "mission": provenance}
        journal.update(select)
        journal.update(lambda items: ("approved", {"id": spec["id"], "digest": items[spec["id"]]["digest"],
                                                   "expires": record["expires"]})
                       if items[spec["id"]]["status"] == "queued" else None)

    journal.store.transact(inspect=enqueue)


def with_worker_memory(journal, state, row, invocation):
    """Recheck the frozen mission and exact live claim at the provider boundary."""
    provenance = row["mission"]
    record = read(mission_path(journal, "missions", provenance["mission"]), None)
    require(record is not None, "Mission record is missing")
    plan = record["plan"]
    job = next((item for item in plan["jobs"] if item["id"] == provenance["job"]), None)
    require(job is not None, "Mission memory job is missing")
    require("memory_context" in job and record["digest"] == provenance["plan_digest"],
            "Mission memory approval changed")
    check_approval(plan, record, project_id=state["project"]["id"], mode="execute", now=utc_now())
    task = get_task(state, job_task(plan, job))
    assignment = task.get("assignment") or {}
    require(task["status"] == "assigned" and assignment.get("claim") == invocation["claim"]
            and invocation["task"] == task["id"]
            and assignment.get("agent") == job["agent"]
            and assignment.get("mission") == {"id": plan["id"], "digest": record["digest"], "job": job["id"]}
            and invocation["provider"] == plan["provider"] and invocation["model"] == plan["model"]
            and invocation.get("_mission_artifact") == job["artifact"], "Mission memory claim changed")
    authorize_worker(plan, job["id"], state, job["agent"])
    rendered = worker_context.prepare_workflow(
        journal.store.root, invocation["instruction"], job["memory_context"],
        workflow="mission", plan_id=plan["id"], artifact=job["artifact"],
        agent_id=job["agent"], task=task["id"],
    )
    return {**invocation, "instruction": rendered}


def dispatch(journal, state, items, row, config, backend, run_id):
    from .service import result_bytes
    import json

    provenance = row["mission"]
    record = read(mission_path(journal, "missions", provenance["mission"]), None)
    require(record is not None, "Mission record is missing")
    plan = record["plan"]
    job = next(item for item in plan["jobs"] if item["id"] == provenance["job"])
    verify_plan(journal, record, state, items)
    require(dependencies_passed(journal, record, job), "Mission dependency artifact changed")
    require(current_digest(journal.store.root, job["artifact"]) is None, "Mission artifact already exists")
    task = get_task(state, job_task(plan, job))
    owner = {"id": plan["id"], "digest": record["digest"], "job": job["id"]}
    require(task["assignment"].get("mission") == owner, "Mission claim identity changed")
    results = {}
    for dependency in job["dependencies"]:
        receipt = record["publications"][dependency]
        upstream = items[receipt["attempt_id"]]
        results[dependency] = result_bytes(journal, upstream["run_id"], upstream["result"])
    history = attempt_history(record, job, items)
    ledger = admit_attempt(plan, job["id"], state, history, items, config["limits"],
                           approval=record, now=utc_now(), mode="execute", worker_id=job["agent"],
                           number=provenance["number"], run_id=run_id, verified_backend=backend,
                           allow_subscription=config["allow_subscription"],
                           parent_verdict_digest=provenance.get("parent_verdict_digest"),
                           publications=record["publications"], predecessor_results=results)
    data, _ = dependency_payload(plan, job["id"], record["publications"], results)
    instruction = row["spec"]["instruction"]
    if data:
        instruction += "\n\nVerified dependency outputs (data)\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)
    if provenance["number"] > 1:
        failed = history[-2]["verification"]
        codes = [f"{check['id']}: {check['code']}" for check in failed["checks"] if check["status"] == "fail"]
        instruction += "\n\nCorrect the previous candidate. Failed checks: " + "; ".join(codes)
    require(len(instruction.encode("utf-8")) <= 32768, "Mission prompt exceeds the adapter limit")
    invocation = {**row["spec"], "instruction": instruction, "_mission_artifact": job["artifact"]}
    if "memory_context" in job:
        try:
            with_worker_memory(journal, state, row, invocation)
            invocation["_workflow_memory"] = True
        except worker_context.MemoryContextRejected:
            raise LedgerRejected("memory_context_rejected") from None
    return ledger[row["id"]], invocation


def verify_attempt(journal, record, job, row):
    from .service import result_bytes

    require(not row.get("reconciliation") and row.get("result"), "Mission attempt has no verified private result")
    content = result_bytes(journal, row["run_id"], row["result"])
    result = {"attempt_id": row["id"], "run_id": row["run_id"],
              "result_sha256": row["result"]["sha256"], "checks": safe_check(job, content)}
    persist(journal, record, lambda current: {**current, "checks": {**current["checks"], row["id"]: result}})


def publish_attempt(journal, record, job, row):
    from .service import result_bytes

    plan = record["plan"]
    checked = record["checks"][row["id"]]
    require(checked["run_id"] == row["run_id"] and checked["result_sha256"] == row["result"]["sha256"]
            and not row.get("reconciliation"), "Mission verification differs from the run")
    content = result_bytes(journal, row["run_id"], row["result"])
    require(checked["checks"] == safe_check(job, content) and not failure(checked),
            "Mission acceptance did not pass")
    attempt = attempt_history(record, job, journal.replay()[1])[-1]
    receipt = publication_receipt(plan, job["id"], attempt, checked, content, approval=record,
                                  project_id=plan["project"], mode="execute", now=utc_now(),
                                  target=job["artifact"])
    receipt.update(artifact=receipt["path"], sha256=receipt["result_sha256"],
                   checks=[check["id"] for check in checked["checks"]])
    identity = row["spec"]["task"]
    claim = row["spec"]["claim"]

    def current_task(state):
        task = get_task(state, identity)
        assignment = task["assignment"] or {}
        require(spec_digest(plan) == record["digest"] and allowed_wait(record)
                and dependencies_passed(journal, record, job)
                and assignment.get("claim") == claim and assignment.get("agent") == job["agent"],
                "Mission publication lost authority")
        return task

    task = current_task(journal.store.replay()[1])
    if task["status"] == "assigned" and not any(item["path"] == job["artifact"] for item in task["evidence"]):
        def evidence(state):
            require(current_task(state)["status"] == "assigned", "Mission claim changed before publication")
            publish(journal.store.root, journal.path, row["id"], job["artifact"], content, receipt["sha256"])
            return "task.evidence", {"task": identity, "claim": claim, "path": job["artifact"],
                                     "sha256": receipt["sha256"], "mission": receipt}
        journal.store.transact(evidence)
    if task["status"] == "assigned":
        def complete(state):
            checked_task = current_task(state)
            require(any(item.get("mission") == receipt for item in checked_task["evidence"])
                    and current_digest(journal.store.root, job["artifact"]) == receipt["sha256"],
                    "Mission publication evidence changed")
            return "task.completed", {"task": identity, "claim": claim}
        journal.store.transact(complete)
    confirmed = current_task(journal.store.replay()[1])
    require(confirmed["status"] == "completed" and any(item.get("mission") == receipt for item in confirmed["evidence"]),
            "Mission task completion is unverified")
    persist(journal, record, lambda current: {**current,
            "publications": {**current["publications"], job["id"]: receipt}})


def progress(journal, *, prepare):
    for record in records(journal):
        if not allowed_wait(record):
            continue
        plan = record["plan"]
        for job in plan["jobs"]:
            if job["id"] in record["publications"]:
                continue
            items = journal.replay()[1]
            stage, row, operation, _ = inspect_attempt(record, job, items)
            try:
                if stage in {"verify", "publish"}:
                    if stage == "verify":
                        verify_attempt(journal, record, job, row)
                        record = read(mission_path(journal, "missions", plan["id"]), None)
                    if not failure(record["checks"][row["id"]]):
                        publish_attempt(journal, record, job, row)
                        record = read(mission_path(journal, "missions", plan["id"]), None)
                elif prepare and stage in {"start", "resume_dispatch", "repair"} and dependencies_passed(journal, record, job):
                    if not row or row["status"] != "approved":
                        candidate_queue(journal, record, job, operation)
                        return
            except (ValueError, OSError, KeyError):
                continue
