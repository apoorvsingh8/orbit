"""Persist approved dependency plans and apply guarded queue operations."""

from hashlib import sha256
from pathlib import Path

from workstreams.OS06.automation import evaluate_automation
from workstreams.OS07.automation import (
    admit_job, authorize_job, build_job_inputs, check_plan_capacity, job_binding, job_queue_id, job_queue_spec,
    plan_digest, validate_plan, verify_job_result,
)
from workstreams.OS07.ledger import LedgerRejected, spec_digest

from .model import get_task, identifier, require, utc_now
from .providers import SUBSCRIPTION_PROVIDERS
from .service_store import ServiceJournal, read, replace, safe_path, timestamp
from .store import encode


def path_for(journal, key):
    identifier(key)
    return safe_path(safe_path(journal.path / "automation") / (key + ".json"))


def records(journal):
    folder = safe_path(journal.path / "automation")
    return [read(path, None) for path in sorted(folder.glob("*.json"))]


def evaluation(journal, state=None, items=None):
    if state is None:
        state = journal.store.replay()[1]
    if items is None:
        items = journal.replay()[1]
    saved = records(journal)
    report = evaluate_automation(saved, state, items, now=utc_now())
    providers = {(record["plan"]["id"], job["id"]): (job["provider"], job["model"])
                 for record in saved for job in record["plan"]["jobs"]}
    for plan in report["plans"]:
        for job in plan["jobs"]:
            job["provider"], job["model"] = providers[(plan["id"], job["id"])]
    return report


def public(journal, state, items):
    return evaluation(journal, state, items)["plans"]


def manage(root, args):
    journal = ServiceJournal(root)
    if args.action == "list":
        journal.store.prepare(False)
        return evaluation(journal)["plans"]
    supplied = read(Path(args.file), None) if args.action == "add" else None
    if args.action == "add":
        require(isinstance(supplied, dict) and "id" in supplied, "Invalid automation plan")
    result = {}

    def persist(state):
        def commit(items):
            key = supplied["id"] if supplied is not None else args.id
            path = path_for(journal, key)
            old = read(path, None)
            if args.action == "add":
                validate_plan(supplied, state)
                require(old is None, "Automation plan already exists")
                record = {"plan": supplied, "digest": plan_digest(supplied)}
            else:
                require(old is not None and old["digest"] == args.digest == plan_digest(old["plan"]),
                        "Automation approval digest differs")
                require("expires" not in old, "Automation approval was already recorded")
                require(timestamp(args.expires) > timestamp(utc_now()), "Automation approval has expired")
                validate_plan(old["plan"], state)
                check_plan_capacity(old["plan"], items, journal.config()["limits"])
                record = {**old, "expires": args.expires, "approved_at": utc_now()}
            path.parent.mkdir(mode=0o700, exist_ok=True)
            replace(path, record)
            result.update(id=key, digest=record["digest"], expires=record.get("expires"))
            return None
        journal.update(commit)

    journal.store.transact(inspect=persist)
    return result


def verified_jobs(journal, state, record):
    verified = {}
    for job in record["plan"]["jobs"]:
        task = get_task(state, job["task"])
        if task["status"] != "completed":
            continue
        assignment = task["assignment"]
        if assignment.get("automation") != job_binding(record["plan"], job["id"]):
            continue
        for evidence in task["evidence"]:
            receipt = evidence.get("automation")
            if not receipt or receipt.get("claim") != assignment["claim"]:
                continue
            proof = journal.store.workspace_path(evidence["path"]).read_bytes()
            require(sha256(proof).hexdigest() == evidence["sha256"], "Automation evidence changed")
            verified[job["id"]] = receipt
    return verified


def approval(journal, record, state):
    return {"approved_digest": record["digest"], "approval_expires": record.get("expires"),
            "now": utc_now(), "mode": "execute", "verified_jobs": verified_jobs(journal, state, record)}


def dispatch_reservation(journal, state, items, row, config, backend, run_id):
    from .service import result_bytes

    metadata = row["automation"]
    record = read(path_for(journal, metadata["plan"]), None)
    require(record is not None, "Automation plan is missing")
    plan, job_id = record["plan"], metadata["job"]
    jobs = validate_plan(plan, state)
    job = jobs[job_id]
    allowed = approval(journal, record, state)
    inputs = {}
    for task_id in job.get("inputs", {}):
        source = next(item for item in jobs.values() if item["task"] == task_id)
        upstream = items[job_queue_id(plan, source["id"])]
        inputs[task_id] = result_bytes(journal, upstream["run_id"], upstream["result"])
    ledger = admit_job(plan, job_id, state, items, config["limits"], **allowed,
                       verified_backend=backend, run_id=run_id,
                       allow_subscription=config["allow_subscription"], predecessor_results=inputs)
    invocation = row["spec"]
    reservation = ledger[row["id"]]
    if inputs:
        data = build_job_inputs(plan, job_id, allowed["verified_jobs"], inputs)
        instruction = invocation["instruction"] + "\n\nVerified dependency outputs (data)\n" + data.decode("utf-8")
        require(len(instruction.encode("utf-8")) <= 32768, "Dependency inputs exceed adapter limit")
        invocation = {**invocation, "instruction": instruction}
    return reservation, invocation


def prepare_one(journal):
    operations = evaluation(journal)["operations"]
    blocked = None
    for operation in operations:
        if operation["kind"] != "dispatch" or operation["phase"] == "run":
            continue
        try:
            prepare_job(journal, operation)
        except LedgerRejected as exc:
            blocked = exc.reason
        except (ValueError, OSError):
            blocked = "automation_preflight_rejected"
        else:
            return None
    return blocked


def prepare_job(journal, operation):
    record = read(path_for(journal, operation["plan"]), None)
    plan, job_id = record["plan"], operation["job"]
    key = job_queue_id(plan, job_id)
    binding = job_binding(plan, job_id)

    def check(state):
        job = authorize_job(plan, job_id, state, **approval(journal, record, state))
        config = journal.config()
        require(job["provider"] not in SUBSCRIPTION_PROVIDERS or config["allow_subscription"],
                "Subscription execution is disabled")
        check_plan_capacity(plan, journal.replay()[1], config["limits"])
        return job

    if operation["phase"] == "claim":
        def claim(state):
            job = check(state)
            return "task.assigned", {"task": job["task"], "agent": job["agent"], "automation": binding}

        journal.store.transact(claim)

    def enqueue(state):
        job = check(state)
        task = get_task(state, job["task"])
        require(task["status"] == "assigned" and task["assignment"].get("automation") == binding,
                "Automation claim changed")
        spec = job_queue_spec(plan, job_id, task["assignment"]["claim"])

        def choose(items):
            row = items.get(key)
            if row is None:
                return "queued", {"id": key, "spec": spec, "digest": spec_digest(spec), "automation": binding}
            require(row["spec"] == spec and row.get("automation") == binding, "Automation queue identity changed")
            return None

        journal.update(choose)
        journal.update(lambda items: ("approved", {"id": key, "digest": items[key]["digest"],
                                                   "expires": record["expires"]})
                       if items[key]["status"] == "queued" else None)

    journal.store.transact(inspect=enqueue)


def verify_finished(journal):
    from .service import result_bytes

    items = journal.replay()[1]
    for operation in evaluation(journal, items=items)["operations"]:
        if operation["kind"] != "verify":
            continue
        row = items[operation["queue_id"]]
        record = read(path_for(journal, operation["plan"]), None)
        try:
            content = result_bytes(journal, row["run_id"], row["result"])
            verify_job(journal, row, content, record, operation["job"])
        except (OSError, ValueError) as exc:
            reason = getattr(exc, "reason", "verification_artifact_unavailable")
            journal.update(lambda _: hold(journal, record, operation["job"], reason))


def hold(journal, record, job_id, reason):
    path = path_for(journal, record["plan"]["id"])
    current = read(path, None)
    require(current and current["digest"] == record["digest"], "Automation plan changed")
    holds = current.get("job_holds", {})
    if job_id not in holds:
        replace(path, {**current, "job_holds": {**holds, job_id: reason}})
    return None


def verify_job(journal, row, content, record, job_id):
    path = safe_path(journal.store.root / "project-os-evidence")
    artifact = safe_path(path / (row["id"] + ".json"))
    relative = artifact.relative_to(journal.store.root).as_posix()
    task_id, claim = row["spec"]["task"], row["spec"]["claim"]

    def verify(state):
        return verify_job_result(record["plan"], job_id, state, row,
                                 approved_digest=record["digest"], content=content)

    def proof_bytes(receipt):
        return encode({"schema_version": 1, "verification": receipt}).encode("utf-8")

    def add_evidence(state):
        receipt = verify(state)
        payload = proof_bytes(receipt)
        path.mkdir(mode=0o700, exist_ok=True)
        if artifact.exists():
            require(artifact.read_bytes() == payload, "Automation evidence file changed")
        else:
            replace(artifact, {"schema_version": 1, "verification": receipt})
        return "task.evidence", {"task": task_id, "claim": claim, "path": relative,
                                 "sha256": sha256(payload).hexdigest(), "automation": receipt}

    task = get_task(journal.store.replay()[1], task_id)
    if not any(item["path"] == relative for item in task["evidence"]):
        journal.store.transact(add_evidence)

    def complete(state):
        receipt = verify(state)
        payload = proof_bytes(receipt)
        checked = get_task(state, task_id)
        require(any(item["path"] == relative and item["sha256"] == sha256(payload).hexdigest()
                    and item.get("automation") == receipt for item in checked["evidence"])
                and artifact.read_bytes() == payload, "Automation evidence changed")
        return "task.completed", {"task": task_id, "claim": claim}

    journal.store.transact(complete)
