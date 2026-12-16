"""Bounded, replayable scoped execution for approved console plans."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
import sqlite3
from pathlib import Path
import stat
import subprocess
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import governance, planning
from .mission_artifact import current_digest, destination, target_dir
from .model import identifier, overlap, require, utc_now
from .service_store import ServiceJournal, read, replace, safe_path, timestamp
from workstreams.OS07.ledger import spec_digest


VERSION = 1
MAX_BYTES = 1024 * 1024
STALL_SECONDS = 120
class WorkerBlocked(ValueError):
    """The attempt was refused before a provider effect could start."""


CONCLUDED = {"completed", "cancelled", "failed", "conflict", "uncertain", "blocked"}


def digest_bytes(content):
    return sha256(content).hexdigest()


def runtime(journal):
    return safe_path(journal.path / "parallel")


def records(journal):
    return [read(path, None) for path in sorted(runtime(journal).glob("*.json"))]


def worker_path(journal, attempt_id):
    identifier(attempt_id)
    return safe_path(safe_path(runtime(journal) / "workers") / attempt_id)


def record_path(journal, plan_id):
    identifier(plan_id)
    return safe_path(runtime(journal) / f"{plan_id}.json")


def change(journal, plan_id, update, *, project_fence=False):
    path = record_path(journal, plan_id)
    journal.prepare()
    path.parent.mkdir(mode=0o700, exist_ok=True)
    lock = safe_path(path.parent / "writer.sqlite3")
    with closing(sqlite3.connect(lock, timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        def save(_state=None):
            result = update(read(path, None))
            replace(path, result)
            return result
        return journal.store.transact(inspect=save)[1] if project_fence else save()


def transition(record, status, *, job=None, reason=None):
    at = utc_now()
    entry = {"sequence": len(record["events"]) + 1, "at": at, "status": status}
    target = record if job is None else record["jobs"][job]
    if job is not None:
        entry["job"] = job
    target.update(status=status, updated_at=at, reason=reason)
    if job is not None and status == "awaiting_verification" and "actual" in target:
        entry["actual"] = target["actual"]
    if reason is not None:
        entry["reason"] = reason
    record["events"].append(entry)


def plan_view(root, plan_id):
    identifier(plan_id)
    return planning.handle(root, "planning.show", {"id": plan_id})


def route_for(job):
    return job.get("routing") or job["route"]


def job_scope(plan, job):
    route = route_for(job)
    return {"plan": plan["id"], "digest": plan["digest"], "worker": route["worker"],
            "tool": "fixture" if route["provider"] == "fixture" else "provider",
            "provider": route["provider"], "model": route["model"], "target": job["artifact"],
            "effect": "execute"}


def estimate_for(job):
    return {"cost_microusd": 0, "slots": 1,
            "tokens": 0 if route_for(job)["provider"] == "fixture" else 4000, "wall_seconds": 30}


def jobs_from_plan(plan, grants):
    source = plan["jobs"]
    carried = set(plan.get("carried", []))
    require(1 <= len(source) <= 24 and set(grants) == {job["id"] for job in source} - carried,
            "Supply a grant for each scoped job")
    jobs = {}
    for job in source:
        key = job["id"]
        if key in carried:
            receipt = plan["receipts"][key]
            jobs[key] = {"id": key, "path": destination(job["artifact"]), "dependencies": job["dependencies"],
                         "grant_id": None, "artifact": receipt, "carried": True}
            continue
        identifier(grants[key])
        require(route_for(job)["worker"] is not None, "An approved job needs an eligible worker")
        jobs[key] = {"id": key, "path": destination(job["artifact"]),
                     "dependencies": job["dependencies"], "grant_id": grants[key],
                     "scope": job_scope(plan, job), "estimate": estimate_for(job)}
    return jobs


def git(directory, *args):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=always",
         "-C", str(directory), *args],
        env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=25, check=False,
    )


def base_revision(root):
    try:
        result = git(root, "rev-parse", "--show-toplevel", "HEAD")
    except FileNotFoundError:
        require(not (root / ".git").exists(), "Git is required for an existing repository")
        return None
    lines = result.stdout.decode("utf-8", errors="replace").splitlines()
    if result.returncode or len(lines) != 2 or Path(lines[0]).resolve() != root:
        return None
    return lines[1]


def worktree(root, private, revision):
    """Check out a pinned local revision without registering anything in the source repo."""
    tree = private / "tree"
    if revision is None:
        tree.mkdir(mode=0o700)
        return tree, "empty_fixture"
    mirror = private / "mirror"
    require(git(root, "clone", "--shared", "--no-checkout", "--no-tags", "--", str(root),
                str(mirror)).returncode == 0, "Isolated local clone failed")
    require(git(mirror, "worktree", "add", "--detach", "--", str(tree), revision).returncode == 0,
            "Isolated worktree checkout failed")
    return tree, "git_worktree"


def write_target(root, path, content, preimage):
    """Publish one approved file and keep its previous bytes until the base check passes."""
    with target_dir(root, path, create=True) as (directory, name):
        stage_name = ".project-os-stage-" + os.urandom(12).hex()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(stage_name, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            require(current_digest(root, path) == preimage, "Target changed since execution was authorized")
            if preimage is None:
                os.link(stage_name, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            else:
                mode = stat.S_IMODE(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode)
                os.chmod(stage_name, mode, dir_fd=directory)
                os.replace(stage_name, name, src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:
                os.unlink(stage_name, dir_fd=directory)
            except FileNotFoundError:
                pass


def zero(estimate):
    return dict.fromkeys(estimate, 0)


def execute_worker(root, private, job):
    try:
        prepared = planning.execution_plan(root, job["scope"]["plan"], job["id"])
        require(prepared["digest"] == job["scope"]["digest"], "Plan changed before execution")
    except ValueError as error:
        raise WorkerBlocked("Plan or its verified evidence changed") from error
    planned = prepared["job"]
    try:
        reservation = governance.reserve(root, grant_id=job["grant_id"], run_id=job["attempt_id"],
                                         scope=job["scope"], estimate=job["estimate"])
    except ValueError as error:
        raise WorkerBlocked("Execution grant or budget rejected") from error
    require(reservation["new"], "Run already has a reservation")
    try:
        provider = job["scope"]["provider"]
        if provider != "fixture":
            from .service import subscription_block
            require(subscription_block(provider, ServiceJournal(root).config()) is None,
                    "Provider route is disabled")
        require(planning.begin_execution(root, prepared["plan"], job["id"],
                plan_digest=prepared["digest"], run_id=job["attempt_id"]), "Run is already claimed")
        require(governance.check_dispatch(root, job["attempt_id"])["new"], "Run cannot dispatch")
    except ValueError as error:
        governance.settle(root, job["attempt_id"], zero(job["estimate"]), outcome="cancelled")
        raise WorkerBlocked("Dispatch was refused") from error
    try:
        private.mkdir(mode=0o700, parents=True)
        tree, kind = worktree(root, private, job.get("base_revision"))
        active = read(record_path(ServiceJournal(root), prepared["plan"]), None)
        if active is None or active["status"] == "cancelled":
            governance.settle(root, job["attempt_id"], zero(job["estimate"]), outcome="stopped")
            return {"blocked": True}
        if provider != "fixture":
            prompt = planning.worker_prompt(root, prepared["plan"], job["id"], plan_digest=prepared["digest"])
            if prepared["feedback"]:
                failures = [check["id"] for check in prepared["feedback"] if check["status"] == "fail"]
                prompt += "\nRevise to satisfy these failed checks: " + ", ".join(failures)
            if "memory_context" in planned:
                from workstreams.OS05.worker_context import prepare_workflow

                try:
                    scope = job["scope"]
                    journal = ServiceJournal(root)
                    record = planning._record(journal, prepared["plan"])
                    require(record["digest"] == prepared["digest"]
                            and record["claims"].get(job["id"]) == job["attempt_id"],
                            "Parallel memory claim changed")
                    authority = governance._read(root)
                    run = governance._run(authority, job["attempt_id"])
                    require(run["status"] == "dispatching" and run["scope"] == scope
                            and run["grant_id"] == job["grant_id"], "Parallel memory dispatch changed")
                    governance._usable(authority, governance._grant(authority, run["grant_id"]), utc_now())
                    governance._check_planning_record(root, scope, utc_now(), run_id=job["attempt_id"])
                    prompt = prepare_workflow(
                        root, prompt, planned["memory_context"], workflow="parallel",
                        plan_id=prepared["plan"], artifact=job["path"], agent_id=scope["worker"],
                    )
                except (ValueError, OSError, KeyError):
                    governance.settle(root, job["attempt_id"], zero(job["estimate"]), outcome="stopped")
                    planning.release_unstarted_memory_claim(
                        root, prepared["plan"], job["id"], plan_digest=prepared["digest"], run_id=job["attempt_id"],
                    )
                    return {"blocked": True, "reason": "memory_context_rejected"}
            planned = {**planned, "instruction": prompt}
        content, actual = produce(root, tree, planned, job)
        write_target(tree, job["path"], content, current_digest(tree, job["path"]))
        receipt = {"kind": kind, "sha256": digest_bytes(content), "route": provider,
                   "actual": actual or {**job["estimate"], "slots": 0}}
        verified_candidate(tree, job, receipt)
        governance.settle(root, job["attempt_id"], receipt["actual"], outcome="completed",
                          usage_basis="measured" if actual is not None else "estimated",
                          artifact_sha256=receipt["sha256"])
        return receipt
    except (ValueError, OSError, subprocess.SubprocessError):
        governance.mark_uncertain(root, job["attempt_id"])
        raise


def produce(root, tree, planned, job):
    if job["scope"]["provider"] == "fixture":
        content = planned["content"].encode("utf-8")
        require(digest_bytes(content) == planned["sha256"], "Fixture differs from approved bytes")
        return content, zero(job["estimate"])
    from workstreams.OS04.mission_worker import produce_candidate
    from .service import result_bytes

    journal = ServiceJournal(root)
    config = journal.config()
    provider, model = job["scope"]["provider"], job["scope"]["model"]
    private_results = tree / ".project-os" / "service"
    private_results.mkdir(mode=0o700, parents=True)
    spec = {"id": job["attempt_id"], "task": job["id"], "claim": job["attempt_id"],
            "instruction": planned["instruction"] + "\nReturn only the final content for " + job["path"],
            "provider": provider, "model": model, "timeout_seconds": job["estimate"]["wall_seconds"],
            "estimate": job["estimate"]}
    result = produce_candidate(tree, spec, run_id=job["attempt_id"], authorized=True,
                               artifact=job["path"], runtime_dir=private_results,
                               isolate_subscription_home=config["isolate_subscription_home"],
                               usage_credits_disabled=config["claude_usage_credits_disabled"])
    require(result["status"] == "completed" and result["run_id"] == job["attempt_id"],
            "Provider execution outcome is unverified")
    reference = result["result"]
    result_path = (private_results / destination(reference["path"])).relative_to(journal.path).as_posix()
    content = result_bytes(journal, job["attempt_id"], {**reference, "path": result_path})
    usage = result.get("usage")
    actual = None if usage is None else {"cost_microusd": 0, "slots": 0,
                                        "wall_seconds": result["duration_seconds"], "tokens": usage["tokens"]}
    return content, actual


def schedule(record, journal):
    if record["status"] != "running":
        return []
    started = []
    for key, job in sorted(record["jobs"].items()):
        if job["status"] != "queued":
            continue
        dependencies = [record["jobs"][dependency]["status"] for dependency in job["dependencies"]]
        if any(state in CONCLUDED - {"completed"} for state in dependencies):
            transition(record, "blocked", job=key, reason="dependency_did_not_complete")
            continue
        if any(state != "completed" for state in dependencies):
            continue
        if any(overlap(job["path"], other["path"]) or (
                job["scope"]["provider"] != "fixture" and job["scope"]["worker"] == other["scope"]["worker"]
        ) for other in started):
            continue
        try:
            matches = current_digest(journal.store.root, job["path"]) is None
        except (OSError, ValueError):
            matches = False
        if not matches:
            transition(record, "conflict", job=key, reason="target_already_exists")
            continue
        number = job.get("attempt_number", 1)
        job["attempt_id"] = spec_digest([record["digest"], key, number])
        transition(record, "running", job=key)
        started.append({**job, "base_revision": record.get("base_revision")})
        if len(started) == record["workers"]:
            break
    return started


def refresh_artifact(journal, record, key):
    job = record["jobs"][key]
    try:
        receipt = planning.handle(journal.store.root, "planning.artifact",
                                  {"id": record["id"], "job_id": key})["artifact"]
    except ValueError:
        return
    require(receipt["run_id"] == job["run_id"] and receipt["path"] == job["path"],
            "Verification provenance changed")
    job["artifact"] = receipt
    transition(record, "completed", job=key)


def recover_candidate(journal, record, key):
    """Trust a staged candidate only when the planning journal binds its run."""
    try:
        plan = plan_view(journal.store.root, record["id"])
    except ValueError:
        return False
    if plan["digest"] != record["digest"]:
        return False
    job = record["jobs"][key]
    planned = next(item for item in plan["jobs"] if item["id"] == key)
    for attempt in planned["attempts"]:
        if attempt["run_id"] == job.get("attempt_id") and attempt["status"] in {"awaiting_verification", "verified"}:
            job["run_id"] = attempt["run_id"]
            transition(record, "awaiting_verification", job=key, reason="recovered_staged_candidate")
            refresh_artifact(journal, record, key)
            return True
    return False


def fence_changed_evidence(journal, record):
    changed = False
    for key, job in record["jobs"].items():
        if job["status"] != "completed":
            continue
        receipt = job.get("artifact")
        try:
            valid = bool(receipt) and receipt["path"] == job["path"] and (
                current_digest(journal.store.root, job["path"]) == receipt["sha256"]
            )
        except (OSError, ValueError):
            valid = False
        if not valid:
            transition(record, "conflict", job=key, reason="verified_evidence_changed")
            changed = True
    if changed:
        for key, job in record["jobs"].items():
            if job["status"] == "queued":
                transition(record, "blocked", job=key, reason="verified_evidence_changed")
        transition(record, "held", reason="verified_evidence_changed")
    return changed


def prepare_wave(journal, plan_id):
    started = []

    def prepare(record):
        for key, job in record["jobs"].items():
            if job["status"] == "awaiting_verification":
                refresh_artifact(journal, record, key)
            if job["status"] == "running":
                if recover_candidate(journal, record, key):
                    continue
                try:
                    governance.mark_uncertain(journal.store.root, job["attempt_id"])
                except ValueError:
                    pass
                transition(record, "uncertain", job=key, reason="worker_outcome_unobserved")
        if record["status"] != "running" or fence_changed_evidence(journal, record):
            return record
        if timestamp(utc_now()) >= timestamp(record["expires"]):
            for key, job in record["jobs"].items():
                if job["status"] == "queued":
                    transition(record, "blocked", job=key, reason="approval_expired")
        started.extend(schedule(record, journal))
        close_plan(record)
        return record

    change(journal, plan_id, prepare)
    return started


def close_plan(record):
    if record["status"] == "running" and all(job["status"] in CONCLUDED for job in record["jobs"].values()):
        status = "completed" if all(job["status"] == "completed" for job in record["jobs"].values()) else "held"
        transition(record, status)


def finish(journal, plan_id, job, receipt):
    def integrate(record):
        key = job["id"]
        current = record["jobs"][key]
        if current["status"] != "running" or current.get("attempt_id") != job["attempt_id"]:
            return record
        if record["status"] == "cancelled":
            transition(record, "cancelled", job=key, reason="publication_fenced")
        elif receipt is None:
            transition(record, "uncertain", job=key, reason="worker_outcome_unverified")
        elif receipt.get("blocked"):
            reason = ("memory_context_rejected" if receipt.get("reason") == "memory_context_rejected"
                      else "dispatch_not_authorized")
            transition(record, "blocked", job=key, reason=reason)
        elif timestamp(utc_now()) >= timestamp(record["expires"]):
            transition(record, "blocked", job=key, reason="approval_expired")
        else:
            candidate = worker_path(journal, job["attempt_id"]) / "tree"
            try:
                content = verified_candidate(candidate, job, receipt)
                result = planning.record_candidate(journal.store.root, plan_id, key,
                                                   plan_digest=record["digest"], run_id=job["attempt_id"],
                                                   content=content)
                current["run_id"] = result["run_id"]
                current["worker_kind"] = receipt["kind"]
                current["route"] = receipt["route"]
                current["actual"] = receipt["actual"]
                transition(record, "awaiting_verification", job=key)
            except (ValueError, OSError):
                transition(record, "conflict", job=key, reason="candidate_or_target_changed")
        close_plan(record)
        return record

    change(journal, plan_id, integrate)


def verified_candidate(candidate, job, receipt):
    with target_dir(candidate, job["path"], create=False) as (directory, name):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Candidate must be a regular file")
            content = stream.read(MAX_BYTES + 1)
    require(len(content) <= MAX_BYTES and digest_bytes(content) == receipt["sha256"],
            "Candidate failed independent verification")
    return content


def run_pending(journal, *, plan_id=None, worker=execute_worker, stop=None):
    """Run one wave while the caller holds the workspace service runner lock."""
    selected = [plan_id] if plan_id else [record["id"] for record in records(journal)
                                         if record["status"] in {"running", "paused", "cancelled"}]
    for identity in selected:
        if stop is not None and stop.is_set():
            break
        jobs = prepare_wave(journal, identity)
        if not jobs:
            continue
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = {pool.submit(worker, journal.store.root, worker_path(journal, job["attempt_id"]), job): job for job in jobs}
            for future in as_completed(futures):
                try:
                    receipt = future.result()
                except WorkerBlocked:
                    receipt = {"blocked": True}
                except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError):
                    receipt = None
                finish(journal, identity, futures[future], receipt)
        break


def stalled(job, now):
    return (job["status"] == "running"
            and (now - timestamp(job["updated_at"])).total_seconds() >= STALL_SECONDS)


def observe_stalls(journal, now):
    """Record at most one advisory stall event for each in-flight attempt."""
    current = timestamp(now)
    for snapshot in records(journal):
        if not any(stalled(job, current) and job.get("notified_stall") != job.get("attempt_id")
                   for job in snapshot["jobs"].values()):
            continue

        def mark(record):
            for key, job in record["jobs"].items():
                if stalled(job, current) and job.get("notified_stall") != job.get("attempt_id"):
                    record["events"].append({"sequence": len(record["events"]) + 1, "at": now,
                                             "status": "stalled", "job": key,
                                             "reason": "attempt_age_threshold_reached"})
                    job["notified_stall"] = job["attempt_id"]
            return record

        change(journal, snapshot["id"], mark)


def public(record, root=None):
    jobs = []
    now = timestamp(utc_now())
    for job in record["jobs"].values():
        row = {key: job[key] for key in ("id", "path", "dependencies", "status", "reason", "updated_at")}
        if job["status"] == "running":
            row["stalled"] = stalled(job, now)
        for key in ("run_id", "worker_kind", "route", "actual"):
            if key in job:
                row[key] = job[key]
        if root is not None:
            if "artifact" in job:
                try:
                    if current_digest(root, job["path"]) == job["artifact"]["sha256"]:
                        row["artifact"] = job["artifact"]
                    else:
                        row.update(status="conflict", reason="verified_artifact_changed")
                except (OSError, ValueError):
                    row.update(status="conflict", reason="verified_artifact_changed")
            elif job["status"] == "awaiting_verification" and record["status"] != "cancelled":
                try:
                    receipt = planning.handle(root, "planning.artifact",
                                              {"id": record["id"], "job_id": job["id"]})["artifact"]
                except ValueError:
                    pass
                else:
                    if receipt["run_id"] == job["run_id"]:
                        row.update(status="completed", artifact=receipt)
        jobs.append(row)
    view = {key: record[key] for key in ("id", "project", "digest", "status", "workers", "updated_at")}
    if view["status"] in {"running", "completed"} and any(
            job["reason"] == "verified_artifact_changed" for job in jobs):
        view["status"] = "held"
    elif view["status"] == "running" and all(job["status"] == "completed" for job in jobs):
        view["status"] = "completed"
    return {**view, "jobs": jobs}


def submit(journal, payload):
    plan_id = payload["plan_id"]
    plan = plan_view(journal.store.root, plan_id)
    approval = plan["approval"]
    require(plan["status"] in {"approved", "completed"} and approval
            and approval["digest"] == plan["digest"], "Execution requires a currently approved plan")
    project = journal.store.replay()[1]["project"]["id"]
    require(plan["project"] == project and plan["id"] == plan_id, "Approved plan belongs to a different workspace")
    from .team_policy import host_slots
    workers = payload.get("workers", host_slots())
    require(type(workers) is int and workers >= 1, "Worker count must be positive")
    slots = governance._read(journal.store.root)["policy"]["limits"]["slots"]
    workers = min(workers, host_slots(), max(1, slots), max(1, len(plan["jobs"]) - len(plan.get("carried", []))))
    grants = payload.get("grants")
    pending_jobs = [job for job in plan["jobs"] if job["id"] not in plan.get("carried", [])]
    if grants is None and len(pending_jobs) == 1 and payload.get("grant_id"):
        grants = {pending_jobs[0]["id"]: payload["grant_id"]}
    if grants is None:
        grants = {}
        approved = governance.handle(journal.store.root, "governance.inbox", {})["approvals"]
        for job in pending_jobs:
            matches = [grant["id"] for grant in approved if grant["status"] == "approved"
                       and grant["scope"] == job_scope(plan, job) and grant["estimate"] == estimate_for(job)]
            require(len(matches) == 1, "Approve one exact governance grant per job or specify its ID")
            grants[job["id"]] = matches[0]
    require(isinstance(grants, dict), "Provide governance grant IDs by job")
    jobs = jobs_from_plan(plan, grants)
    available = {item["id"]: item for item in governance.handle(
        journal.store.root, "governance.inbox", {})["approvals"]}
    for job in jobs.values():
        if job.get("carried"):
            require(current_digest(journal.store.root, job["path"]) == job["artifact"]["sha256"],
                    "Carried artifact differs from its verified digest")
            continue
        grant = available.get(job["grant_id"], {})
        require(grant.get("status") == "approved" and grant.get("scope") == job["scope"]
                and grant.get("estimate") == job["estimate"], "A job grant differs from its approved scope or estimate")
    revision = base_revision(journal.store.root)

    def save(existing):
        if existing is not None:
            if existing["digest"] == approval["digest"]:
                require(all(existing["jobs"][key]["grant_id"] == job["grant_id"] for key, job in jobs.items()),
                        "Plan execution identity differs")
                return existing
            require(existing["status"] in {"completed", "held", "cancelled"}
                    and all(job["status"] in CONCLUDED - {"uncertain"} for job in existing["jobs"].values()),
                    "Prior plan execution needs reconciliation")
            archive = safe_path(runtime(journal) / "history")
            archive.mkdir(mode=0o700, exist_ok=True)
            replace(safe_path(archive / (existing["digest"] + ".json")), existing)
        record = {"schema_version": VERSION, "id": plan_id, "project": project, "digest": approval["digest"],
                   "expires": approval["expires"], "workers": workers, "jobs": jobs, "events": [],
                  "base_revision": revision}
        transition(record, "running")
        for key, job in jobs.items():
            transition(record, "completed" if job.get("carried") else "queued", job=key)
        close_plan(record)
        return record

    return change(journal, plan_id, save)


def control(journal, plan_id, action):
    next_state = {"pause": "paused", "resume": "running", "cancel": "cancelled"}[action]
    allowed = {"pause": {"running"}, "resume": {"paused"}, "cancel": {"running", "paused"}}[action]

    def apply(record):
        require(record is not None, "Unknown execution")
        if record["status"] == next_state:
            return record
        require(record["status"] in allowed, "Execution cannot make that transition")
        transition(record, next_state)
        if action == "cancel":
            for key, job in record["jobs"].items():
                if job["status"] in {"queued", "awaiting_verification"}:
                    transition(record, "cancelled", job=key)
        return record

    return change(journal, plan_id, apply, project_fence=action == "cancel")


def verification_allowed(root, plan_id, job_id, run_id):
    """Fence direct planning verification when called under the project writer."""
    record = read(record_path(ServiceJournal(root), plan_id), None)
    if record:
        job = record["jobs"].get(job_id)
        if job and job.get("attempt_id") == run_id:
            require(record["status"] != "cancelled" and job["status"] != "cancelled",
                    "Execution was cancelled before verification")
    return True


def event_records(journal):
    history = safe_path(runtime(journal) / "history")
    previous = [read(path, None) for path in sorted(history.glob("*.json"))]
    return list({row["digest"]: row for row in previous + records(journal)}.values())


def notifications(journal):
    events = [{"id": f"{record['digest']}:{event['sequence']}", "plan_id": record["id"], **event}
              for record in event_records(journal) for event in record["events"]
              if event["status"] in CONCLUDED | {"held", "stalled"}
              and not ("job" in event and event["status"] == "completed")]
    return sorted(events, key=lambda event: (event["at"], event["id"]))


def outbox(journal, payload):
    rows = notifications(journal)
    limit = payload.get("limit", 100)
    require(type(limit) is int and 1 <= limit <= 250, "Notification page size must be 1 to 250")
    after = payload.get("after")
    if after is not None:
        cursors = [row["id"] for row in rows]
        require(after in cursors, "Unknown notification cursor")
        rows = rows[cursors.index(after) + 1:]
    page = rows[:limit]
    return {"notifications": page, "cursor": page[-1]["id"] if page else after, "has_more": len(rows) > limit}


def remote_snapshot(root, authorization):
    """Read authenticated execution and host signals without returning private content."""
    status = governance.remote_snapshot(root, authorization)
    from .host_runtime import summary as host_summary
    journal = ServiceJournal(root)
    rows = records(journal)
    observed = host_summary(journal.store.root)
    host = {"source_status": observed["source_status"], "last_poll_at": observed["last_poll_at"],
            "continuous": observed["continuous"], "continuous_source": observed["continuous_source"],
            "persisted_activity": {"source": observed["activity"].get("source"),
                                   "state": observed["activity"].get("state")}}
    return {**status, "parallel": {
        "executions": [{"id": row["id"], "status": row["status"], "updated_at": row["updated_at"],
                        "job_states": [job["status"] for job in row["jobs"].values()]} for row in rows],
        "daily": summary(journal, {}),
    }, "host_sync": host}


def summary(journal, payload):
    try:
        zone_name = payload.get("timezone", "UTC")
        zone = timezone.utc if zone_name == "UTC" else ZoneInfo(zone_name)
        day = date.fromisoformat(payload["date"]) if payload.get("date") else datetime.now(zone).date()
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Invalid date or timezone") from None
    counts = {}
    queue_seconds = []
    spend = 0
    tokens = 0
    for record in event_records(journal):
        queued = {}
        for event in record["events"]:
            at = timestamp(event["at"])
            key = event.get("job")
            if key is not None and event["status"] == "queued":
                queued[key] = at
            if at.astimezone(zone).date() != day:
                continue
            status = event["status"]
            if key is not None and status == "awaiting_verification":
                actual = event.get("actual", {})
                spend += actual.get("cost_microusd", 0)
                tokens += actual.get("tokens", 0)
            if key is not None:
                counts[status] = counts.get(status, 0) + 1
                if status == "running" and key in queued:
                    queue_seconds.append((at - queued[key]).total_seconds())
    return {"date": day.isoformat(), "timezone": str(zone), "job_transitions": counts,
            "dispatched_jobs": len(queue_seconds),
            "mean_queue_seconds": sum(queue_seconds) / len(queue_seconds) if queue_seconds else None,
            "cost_microusd": spend, "tokens": tokens}


ACTIONS = {
    "parallel.status": ((), ("plan_id",)),
    "parallel.notifications": ((), ("after", "limit")),
    "parallel.notifications.configure": (("enabled",), ("endpoint", "start_at", "kinds", "timezone",
                                                      "bearer_env", "max_attempts")),
    "parallel.summary": ((), ("date", "timezone")),
    "parallel.preview": (("plan_id",), ()),
    "parallel.execute": (("plan_id",), ("workers", "wait", "grants", "grant_id")),
    "parallel.verify": (("plan_id", "job_id"), ()),
    "parallel.repair": (("plan_id", "job_id", "grant_id"), ()),
    "parallel.pause": (("plan_id",), ()),
    "parallel.resume": (("plan_id",), ()),
    "parallel.cancel": (("plan_id",), ()),
}


def handle(root, action, payload):
    require(action in ACTIONS, "Unknown parallel command")
    required, optional = ACTIONS[action]
    require(isinstance(payload, dict) and set(required) <= payload.keys()
            and payload.keys() <= set(required) | set(optional), "Invalid parallel command fields")
    for field in ("plan_id", "job_id", "grant_id"):
        if field in payload:
            identifier(payload[field])
    journal = ServiceJournal(root)
    if action == "parallel.status":
        rows = records(journal)
        return {"executions": [public(row, journal.store.root) for row in rows if payload.get("plan_id", row["id"]) == row["id"]]}
    if action == "parallel.notifications":
        return outbox(journal, payload)
    if action == "parallel.notifications.configure":
        from .notifications import configure

        return configure(journal, payload)
    if action == "parallel.summary":
        return summary(journal, payload)
    if action == "parallel.preview":
        plan = plan_view(journal.store.root, payload["plan_id"])
        return {"plan_id": plan["id"], "jobs": [{"id": job["id"], "scope": job_scope(plan, job),
                "estimate": estimate_for(job)} for job in plan["jobs"] if job["id"] not in plan.get("carried", [])],
                "carried": plan.get("carried", [])}
    if action == "parallel.repair":
        key, plan_id = payload["job_id"], payload["plan_id"]
        grant_id = payload["grant_id"]
        identifier(grant_id)
        prepared = planning.execution_plan(journal.store.root, plan_id, key)
        require(prepared["attempt"] > 1 and prepared["feedback"], "Repair needs a confirmed failure")
        def repair(record):
            job = record["jobs"][key]
            require(record["status"] in {"held", "running"} and job["status"] in {"failed", "awaiting_verification"}
                    and record["digest"] == prepared["digest"], "Repair cannot reuse an unverified attempt")
            job.update(grant_id=grant_id, attempt_number=prepared["attempt"])
            if record["status"] == "held":
                transition(record, "running")
            transition(record, "queued", job=key, reason="confirmed_failure_authorized_for_repair")
            return record
        return public(change(journal, plan_id, repair), journal.store.root)
    if action == "parallel.verify":
        key, plan_id = payload["job_id"], payload["plan_id"]
        def verify(record):
            job = record["jobs"][key]
            require(record["status"] in {"running", "paused"} and job["status"] == "awaiting_verification",
                    "Job does not have a staged candidate")
            checked = planning.handle(journal.store.root, "planning.verify",
                                      {"id": plan_id, "job_id": key, "run_id": job["run_id"]})
            if checked["artifact"]:
                refresh_artifact(journal, record, key)
            else:
                transition(record, "failed", job=key, reason="independent_verification_failed")
            close_plan(record)
            return record
        return public(change(journal, plan_id, verify), journal.store.root)
    if action == "parallel.execute":
        wait = payload.get("wait", True)
        require(type(wait) is bool, "wait must be a boolean")
        record = submit(journal, payload)
        if wait and record["status"] == "running":
            try:
                with journal.runner():
                    run_pending(journal, plan_id=record["id"])
            except ValueError as error:
                if str(error) != "Service runner is already active":
                    raise
            record = read(record_path(journal, record["id"]), None)
        return public(record, journal.store.root)
    if action in {"parallel.pause", "parallel.resume", "parallel.cancel"}:
        return public(control(journal, payload["plan_id"], action.split(".")[1]), journal.store.root)
    raise ValueError("Unknown parallel command")
