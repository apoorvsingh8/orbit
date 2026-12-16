"""Workspace authority, approvals, and durable dispatch accounting."""

from dataclasses import asdict
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
import json
import os
from pathlib import PurePosixPath
import re
import stat

from workstreams.OS07.automation import acceptance_rule, verify_result
from workstreams.OS07.ledger import (
    _id, _resources, budget_totals, check_capacity, committed_totals, ledger_from_queue,
    spec_digest, worker_provider,
)
from workstreams.OS07.policy import CredentialRef, Resources, _utc

from .model import require, utc_now
from .providers import CLAUDE_SUBSCRIPTION, EXECUTION_PROVIDERS, SUBSCRIPTION_PROVIDERS
from .service_store import ServiceJournal, read, replace, safe_path
from .store import Store


MODES = {"observe", "propose", "approved", "unattended"}
EFFECTS = {"execute", "local_write", "network_read", "remote_write"}
ZERO = Resources(0, 0, 0, 0)
RESOURCE_KEYS = tuple(asdict(ZERO))
MAX_ARTIFACT = 1024 * 1024


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _fields(value, required=(), optional=()):
    require(isinstance(value, dict) and set(required) <= value.keys()
            and value.keys() <= set(required) | set(optional), "Invalid governance fields")


def _path(value):
    require(isinstance(value, str) and value and not any(
        ord(char) < 32 or char in "\\:" for char in value
    ), "Invalid workspace artifact")
    path = PurePosixPath(value)
    require(path.parts and not path.is_absolute() and path.as_posix() == value
            and not any(part.casefold() in {"..", ".git", ".project-os"} for part in path.parts),
            "Invalid workspace artifact")
    return value


def _expiry(value, now):
    require(_utc(now) < _utc(value) <= _utc(now) + timedelta(days=30),
            "Governance expiry must be within 30 days")


def _scope(value):
    _fields(value, ("plan", "digest", "worker", "tool", "provider", "model", "target", "effect"),
            ("artifact", "acceptance", "preview_digest", "expected_revision", "credential"))
    require(all(_id(value[key]) for key in ("plan", "worker", "tool", "provider"))
            and _hash(value["digest"]) and isinstance(value["effect"], str)
            and value["effect"] in EFFECTS, "Invalid governance scope")
    require(isinstance(value["model"], str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,149}", value["model"])
            and ".." not in value["model"], "Invalid scoped model")
    require(isinstance(value["target"], str) and len(value["target"]) <= 512, "Invalid scoped target")
    _path(value["target"])
    if value["effect"] == "remote_write":
        require(_hash(value.get("preview_digest")) and isinstance(value.get("expected_revision"), str)
                and re.fullmatch(r"[a-f0-9]{7,64}", value["expected_revision"]),
                "Remote writes need a preview and expected revision")
    else:
        require(not {"preview_digest", "expected_revision"} & value.keys(), "Unexpected remote fields")
    if "credential" in value:
        ref = value["credential"]
        _fields(ref, ("provider", "ref"))
        require(isinstance(ref["provider"], str), "Invalid credential reference provider")
        CredentialRef(**ref)
    if "artifact" in value or "acceptance" in value:
        require("artifact" in value and "acceptance" in value, "Artifact and acceptance are required together")
        _path(value["artifact"])
        _rule(value["acceptance"])
    return value


def _rule(rule):
    require(isinstance(rule, dict), "Invalid approval acceptance rule")
    if set(rule) == {"type", "expected"} and rule["type"] == "sha256":
        job = {"expected_sha256": rule["expected"]}
    else:
        job = {"acceptance": rule}
    acceptance_rule(job)
    return job


def _base(project, identity):
    return {"schema_version": 1, "project": project, "workspace": identity,
            "policy": {"mode": "propose", "limits": asdict(ZERO), "tools": [], "max_dispatches": 0,
                       "revision": 0},
            "grants": {}, "questions": {}, "runs": {}, "audit": [], "plans": {}, "remote": None}


def _state(store, project):
    identity = sha256(os.fsencode(store.root)).hexdigest()
    path = safe_path(store.directory / "governance.json")
    default = _base(project, identity)
    data = read(path, default)
    require(isinstance(data, dict) and set(data) == set(default) and data["schema_version"] == 1
            and data["project"] == project and data["workspace"] == identity,
            "Governance state belongs to a different workspace")
    return path, data


def _read(root):
    store = Store(root)
    store.prepare(creating=False)
    project = store.replay()[1]["project"]
    require(project is not None, "Workspace is incomplete")
    return _state(store, project["id"])[1]


def _mutate(root, callback):
    store = Store(root)

    def apply(project):
        path, state = _state(store, project["project"]["id"])
        prior = spec_digest(state)
        result = callback(state, utc_now())
        if spec_digest(state) != prior:
            replace(path, state)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return result

    return store.transact(inspect=apply)[1]


def _audit(state, now, action, identity):
    state["audit"].append({"sequence": len(state["audit"]) + 1,
                           "at": now, "action": action, "id": identity})


def _usage(state, *, items=None):
    # Workflow reservations use their existing journal. New command reservations are separate.
    ledger = ledger_from_queue(items) if items is not None else {}
    own = {f"command:{run_id}": {"estimate": row["estimate"], "actual": row["actual"]}
           for run_id, row in state["runs"].items()}
    complete = ledger | own
    used, reserved = budget_totals(complete)
    basis_for = {key: row.get("usage_basis") for key, row in (items or {}).items()}
    basis_for.update({f"command:{key}": row.get("usage_basis") for key, row in state["runs"].items()})
    groups = {"measured": {}, "estimated": {}, "operator_reported": {}, "unknown": {}}
    for key, row in complete.items():
        if row["actual"] is None:
            continue
        basis = basis_for.get(key)
        label = "estimated" if basis == "reserved_estimate" else basis
        groups[label if label in groups else "unknown"][key] = row
    quality = {name: asdict(budget_totals(group)[0]) for name, group in groups.items()}
    return {"used": asdict(used), "reserved": asdict(reserved), "settlement_basis": quality,
            "unsettled": sum(row["actual"] is None for row in state["runs"].values()),
            "uncertain": sum(row["status"] == "uncertain" for row in state["runs"].values())}


def _status(root, state):
    items = ServiceJournal(root).replay()[1]
    return {"project_id": state["project"], "policy": state["policy"], "usage": _usage(state, items=items),
            "remote_monitoring": {"enabled": _monitor_active(state),
                                  "expires": state["remote"]["expires"] if state["remote"] else None}}


def _grant_view(state, grant, now):
    status = grant["status"]
    if status == "approved":
        scope = grant["scope"]
        if grant["policy_revision"] != state["policy"]["revision"] or state["plans"].get(scope["plan"]) != scope["digest"]:
            status = "superseded"
        elif _utc(grant["expires"]) <= _utc(now):
            status = "expired"
    return {**grant, "status": status}


def _grant(state, key):
    require(_id(key) and key in state["grants"], "Unknown governance grant")
    return state["grants"][key]


def _check_bundled_tool(scope, estimate, max_runs):
    if scope["provider"] != "local-tool" and scope["tool"] not in {"mcp-tool", "plugin-tool"}:
        return
    from .tools_runtime import validate_grant_scope

    require(max_runs == 1, "Bundled tools require a single-use grant")
    validate_grant_scope(scope, estimate)


def _check_quality_route(scope, estimate, max_runs):
    if scope["provider"] != "local-quality" and scope["tool"] != "quality":
        return
    _fields(scope, ("plan", "digest", "worker", "tool", "provider", "model", "target", "effect"))
    require(scope["provider"] == "local-quality" and scope["tool"] == "quality"
            and scope["effect"] == "execute" and scope["worker"] == "local-quality-worker"
            and scope["model"] == "qa-v1"
            and scope["plan"] == "quality-" + scope["digest"][:40]
            and scope["target"] in {"quality/python-build", "quality/python-tests", "quality/web-smoke"}
            and max_runs == 1, "Quality approval must bind one reviewed check")
    limits = _resources(estimate)
    require(limits.cost_microusd == 0 and limits.tokens == 0 and limits.slots == 1
            and 1 <= limits.wall_seconds <= 120, "Quality estimate exceeds its required bounds")


def _request(state, now, data):
    _fields(data, ("id", "scope", "estimate"), ("max_runs",))
    key = data["id"]
    require(_id(key), "Invalid request identifier")
    scope = _scope(data["scope"])
    estimate = asdict(_resources(data["estimate"]))
    ceiling = data.get("max_runs", 1)
    require(type(ceiling) is int and 1 <= ceiling <= 100, "Invalid grant dispatch limit")
    require(scope["effect"] != "remote_write" or ceiling == 1, "Remote writes require a single-use grant")
    _check_bundled_tool(scope, estimate, ceiling)
    _check_quality_route(scope, estimate, ceiling)
    spec = {"scope": scope, "estimate": estimate, "max_runs": ceiling}
    fingerprint = spec_digest({"project": state["project"], "workspace": state["workspace"],
                               "id": key, **spec})
    if key in state["grants"]:
        prior = _grant(state, key)
        require(prior["fingerprint"] == fingerprint, "Governance request ID reused with different scope")
        return _grant_view(state, prior, now)
    active = state["plans"].setdefault(scope["plan"], scope["digest"])
    require(active == scope["digest"], "Plan approval scope changed")
    grant = {"id": key, **spec, "fingerprint": fingerprint, "status": "pending",
             "requested_at": now, "approved_at": None, "expires": None, "revoked_at": None}
    state["grants"][key] = grant
    _audit(state, now, "request", key)
    return grant


def _approve(state, now, data):
    _fields(data, ("id", "fingerprint", "expires"))
    grant = _grant(state, data["id"])
    require(grant["fingerprint"] == data["fingerprint"], "Approval fingerprint differs")
    if grant["status"] == "approved":
        require(grant["expires"] == data["expires"], "Approval already recorded")
        return _grant_view(state, grant, now)
    _expiry(data["expires"], now)
    require(grant["status"] == "pending", "Grant is no longer pending")
    require(state["plans"][grant["scope"]["plan"]] == grant["scope"]["digest"], "Plan approval scope changed")
    grant.update(status="approved", approved_at=now, expires=data["expires"],
                 policy_revision=state["policy"]["revision"])
    _audit(state, now, "approve", grant["id"])
    return grant


def _revoke(state, now, data):
    _fields(data, ("id",))
    grant = _grant(state, data["id"])
    if grant["status"] != "revoked":
        grant.update(status="revoked", revoked_at=now)
        _audit(state, now, "revoke", grant["id"])
    return grant


def _policy(state, now, data):
    _fields(data, ("mode", "limits", "tools", "max_dispatches"))
    mode, tools, ceiling = data["mode"], data["tools"], data["max_dispatches"]
    require(isinstance(mode, str) and mode in MODES and isinstance(tools, list)
            and all(_id(tool) for tool in tools) and len(set(tools)) == len(tools)
            and type(ceiling) is int and 0 <= ceiling <= 10000, "Invalid autonomy policy")
    body = {"mode": mode, "limits": asdict(_resources(data["limits"])), "tools": sorted(tools),
            "max_dispatches": ceiling}
    current = state["policy"]
    if any(current[key] != value for key, value in body.items()):
        state["policy"] = {**body, "revision": current["revision"] + 1}
        _audit(state, now, "policy", str(state["policy"]["revision"]))
    return state["policy"]


def _text(value):
    require(isinstance(value, str) and 1 <= len(value.strip()) <= 1000
            and all(ord(char) >= 32 or char == "\n" for char in value), "Invalid inbox text")
    return value.strip()


def _question(state, now, data):
    _fields(data, ("id", "question"))
    key, text = data["id"], _text(data["question"])
    require(_id(key), "Invalid question ID")
    if key in state["questions"]:
        require(state["questions"][key]["question"] == text, "Question ID reused")
    else:
        state["questions"][key] = {"id": key, "question": text, "answer": None, "asked_at": now}
        _audit(state, now, "question", key)
    return state["questions"][key]


def _answer(state, now, data):
    _fields(data, ("id", "answer"))
    key, text = data["id"], _text(data["answer"])
    require(_id(key) and key in state["questions"], "Unknown question")
    row = state["questions"][key]
    require(row["answer"] is None or row["answer"] == text, "Question already answered")
    if row["answer"] is None:
        row.update(answer=text, answered_at=now)
        _audit(state, now, "answer", key)
    return row


def _monitor(state, now, data):
    _fields(data, ("enabled",), ("token_digest", "expires"))
    require(type(data["enabled"]) is bool, "Expected boolean monitor setting")
    if data["enabled"]:
        require(_hash(data.get("token_digest")), "Remote monitoring requires a token digest")
        _expiry(data.get("expires"), now)
        value = {"token_digest": data["token_digest"], "expires": data["expires"]}
    else:
        require(len(data) == 1, "Unexpected remote monitoring fields")
        value = None
    if value != state["remote"]:
        state["remote"] = value
        _audit(state, now, "monitor", "remote")
    return {"enabled": value is not None, "expires": value["expires"] if value else None}


def change_plan(root, plan_id, digest):
    """Register a trusted current revision and revoke previous scope."""
    require(_id(plan_id) and _hash(digest), "Invalid plan identity")

    def apply(state, now):
        journal = ServiceJournal(root)
        current = read(safe_path(safe_path(journal.path / "planning") / (plan_id + ".json")), None)
        if current is not None:
            require(current["digest"] == digest, "Planning revision changed before governance synchronization")
        if state["plans"].get(plan_id) != digest:
            state["plans"][plan_id] = digest
            for grant in state["grants"].values():
                if grant["scope"]["plan"] == plan_id and grant["scope"]["digest"] != digest:
                    _revoke(state, now, {"id": grant["id"]})
            _audit(state, now, "plan", plan_id)
        return {"id": plan_id, "digest": digest}

    return _mutate(root, apply)


def _usable(state, grant, now):
    scope, policy = grant["scope"], state["policy"]
    _check_bundled_tool(scope, grant["estimate"], grant["max_runs"])
    _check_quality_route(scope, grant["estimate"], grant["max_runs"])
    require(grant["status"] == "approved" and _utc(now) < _utc(grant["expires"]),
            "Grant is missing, expired or revoked")
    require(grant["policy_revision"] == policy["revision"], "Governance policy changed")
    require(state["plans"].get(scope["plan"]) == scope["digest"], "Plan approval scope changed")
    require(policy["mode"] in {"approved", "unattended"} and scope["tool"] in policy["tools"],
            "Autonomy policy blocks this tool")
    require(policy["mode"] != "approved" or grant["max_runs"] == 1,
            "Approved mode requires a single-use grant")
    require(policy["mode"] != "unattended" or scope["effect"] != "remote_write",
            "Unattended remote writes are not allowed")


def _run(state, run_id):
    require(_id(run_id) and run_id in state["runs"], "Unknown governed run")
    return state["runs"][run_id]


def check_legacy_admission(root, estimate, items):
    """Apply a configured shared resource ceiling to legacy queue admission.

    Call while holding the root writer lock. Unconfigured projects keep legacy limits.
    """
    state = _read(root)
    if state["policy"]["revision"] == 0:
        return
    usage = _usage(state, items=items)
    committed = Resources(*(usage["used"][key] + usage["reserved"][key] for key in RESOURCE_KEYS))
    check_capacity(_resources(state["policy"]["limits"]), committed, _resources(estimate))


def reserve(root, *, grant_id, run_id, scope, estimate):
    """Reserve budget durably. Never use a duplicate reply to launch a worker."""
    require(_id(run_id), "Invalid governed run ID")
    scope = _scope(scope)
    amounts = _resources(estimate)
    require(amounts.slots > 0, "An execution slot is required")
    if scope["effect"] == "execute":
        require(scope["provider"] in EXECUTION_PROVIDERS | {"fixture", "local-tool", "local-quality"} and amounts.cost_microusd == 0,
                "Only approved zero-cost execution routes are supported")

    def apply(state, now):
        grant = _grant(state, grant_id)
        require(spec_digest(scope) == spec_digest(grant["scope"]) and asdict(amounts) == grant["estimate"],
                "Dispatch scope or estimate differs from approval")
        if run_id in state["runs"]:
            prior = _run(state, run_id)
            require(prior["grant_id"] == grant_id, "Run ID reused across grants")
            return {**prior, "new": False}
        _usable(state, grant, now)
        _check_planning_record(root, scope, now)
        _check_execution_route(root, scope)
        rows = state["runs"]
        require(len(rows) < state["policy"]["max_dispatches"], "Workspace dispatch allowance exhausted")
        same = [item for item in rows.values() if item["grant_id"] == grant_id]
        require(len(same) < grant["max_runs"], "Grant dispatch allowance exhausted")
        require(not any(item["actual"] is None for item in same), "Previous grant run is unresolved")
        authorized = Resources(
            amounts.cost_microusd * grant["max_runs"], amounts.tokens * grant["max_runs"],
            amounts.wall_seconds * grant["max_runs"], amounts.slots,
        )
        check_capacity(authorized, committed_totals({str(index): item for index, item in enumerate(same)}), amounts)
        usage = _usage(state, items=ServiceJournal(root).replay()[1])
        committed = Resources(*(usage["used"][key] + usage["reserved"][key] for key in RESOURCE_KEYS))
        check_capacity(_resources(state["policy"]["limits"]), committed, amounts)
        row = {"id": run_id, "grant_id": grant_id, "scope": scope, "estimate": asdict(amounts),
               "actual": None, "status": "reserved", "reserved_at": now}
        rows[run_id] = row
        _audit(state, now, "reserve", run_id)
        return {**row, "new": True}

    return _mutate(root, apply)


def _check_execution_route(root, scope):
    if scope["effect"] != "execute" or scope["provider"] not in SUBSCRIPTION_PROVIDERS:
        return
    config = ServiceJournal(root).config()
    require(config["allow_subscription"] is True, "Subscription execution is disabled")
    if scope["provider"] == CLAUDE_SUBSCRIPTION:
        require(config["claude_usage_credits_disabled"] is True, "Claude usage credits are unverified")


def _check_planning_record(root, scope, now, *, run_id=None):
    journal = ServiceJournal(root)
    directory = safe_path(journal.path / "planning")
    record = read(directory / (scope["plan"] + ".json"), None)
    if record is None:
        require(scope["tool"] not in {"fixture", "provider", "goal-planner"}, "Approved planning record unavailable")
        return
    approval = record.get("approval")
    require(spec_digest(record["plan"]) == record["digest"] == scope["digest"] and isinstance(approval, dict)
            and approval["digest"] == scope["digest"] and _utc(now) < _utc(approval["expires"]),
            "Current planning approval does not match this grant")
    if scope["effect"] == "execute" and scope["tool"] == "goal-planner":
        require(scope["target"] == f"planning/{scope['plan']}.json", "Planner target differs from grant")
        _worker_scope(root, scope, scope["target"], "planning-specialist")
        if run_id is not None:
            require(record.get("claims", {}).get("$planning") == run_id, "Planner claim changed")
    if scope["effect"] == "execute" and scope["tool"] in {"fixture", "provider"}:
        job = next((item for item in record["plan"]["jobs"]
                    if item["artifact"] == scope["target"] and all(
                        item.get("routing", item.get("route", {}))[key] == scope[key]
                        for key in ("worker", "provider", "model")
                    )), None)
        require(job is not None, "Current job route or artifact differs from grant")
        if scope["provider"] != "fixture":
            _worker_scope(root, scope, job["artifact"], job["role"])


def _worker_scope(root, scope, target, capability):
    agent = Store(root).replay()[1]["agents"].get(scope["worker"])
    require(isinstance(agent, dict) and agent.get("enabled", True) is True
            and agent.get("provider", "codex") == worker_provider(scope["provider"])
            and capability in agent.get("capabilities", [])
            and any(PurePosixPath(target).is_relative_to(parent) for parent in agent.get("scopes", [])),
            "Worker scope or capabilities changed")

def check_dispatch(root, run_id):
    """Atomically consume the one start opportunity and recheck live authority."""
    from .portfolio import dispatch_gate

    def apply(state, now):
        row = _run(state, run_id)
        if row["status"] != "reserved":
            return {**row, "new": False}
        _usable(state, _grant(state, row["grant_id"]), now)
        _check_planning_record(root, row["scope"], now, run_id=run_id)
        _check_execution_route(root, row["scope"])
        row.update(status="dispatching", started_at=now)
        _audit(state, now, "dispatch", run_id)
        return {**row, "new": True}

    with dispatch_gate(root, run_id):
        return _mutate(root, apply)


def mark_uncertain(root, run_id):
    def apply(state, now):
        row = _run(state, run_id)
        require(row["status"] in {"dispatching", "uncertain"}, "Run cannot become uncertain")
        if row["status"] == "dispatching":
            row.update(status="uncertain", uncertain_at=now)
            _audit(state, now, "uncertain", run_id)
        return row

    return _mutate(root, apply)


def settle(root, run_id, actual, *, outcome, usage_basis="measured", reconciled=False,
           artifact_sha256=None, evidence_sha256=None):
    """Record trusted counters. Uncertain attempts require explicit reconciliation."""
    amounts = asdict(_resources(actual))
    require(outcome in {"completed", "stopped", "cancelled"}
            and usage_basis in {"measured", "estimated", "operator_reported"}
            and (artifact_sha256 is None or _hash(artifact_sha256))
            and (evidence_sha256 is None or _hash(evidence_sha256)), "Invalid settlement")

    def apply(state, now):
        row = _run(state, run_id)
        if row["actual"] is not None:
            require(row["actual"] == amounts and row["status"] == outcome
                    and row["usage_basis"] == usage_basis and row.get("artifact_sha256") == artifact_sha256
                    and row.get("evidence_sha256") == evidence_sha256, "Run settlement differs")
            return row
        if row["status"] == "reserved":
            require(outcome == "cancelled" and amounts == asdict(ZERO), "Run has no observed start")
        elif row["status"] == "uncertain":
            require(reconciled is True and outcome != "cancelled", "Run requires explicit reconciliation")
        else:
            require(row["status"] == "dispatching" and outcome != "cancelled", "Run cannot settle")
        row.update(status=outcome, actual=amounts, settled_at=now, usage_basis=usage_basis,
                   artifact_sha256=artifact_sha256, evidence_sha256=evidence_sha256, reconciled=reconciled is True)
        _audit(state, now, "settle", run_id)
        return row

    return _mutate(root, apply)


def _artifact_bytes(root, target):
    parts = PurePosixPath(_path(target)).parts
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root, flags)
    try:
        for part in parts[:-1]:
            following = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = following
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Artifact is not a regular file")
            content = stream.read(MAX_ARTIFACT + 1)
        require(len(content) <= MAX_ARTIFACT, "Artifact exceeds verification limit")
        return content
    finally:
        os.close(directory)


def _reconcile(root, payload):
    _fields(payload, ("run_id", "evidence"))
    root = Store(root).root
    run = _run(_read(root), payload["run_id"])
    require(run["status"] == "uncertain" or run.get("reconciled") is True,
            "Only uncertain runs can be reconciled here")
    content = _artifact_bytes(root, payload["evidence"])
    document = json.loads(content)
    _fields(document, ("run_id", "outcome", "actual"))
    require(document["run_id"] == payload["run_id"] and document["outcome"] in {"stopped", "completed"},
            "Reconciliation evidence does not bind the run outcome")
    result = settle(root, document["run_id"], document["actual"], outcome=document["outcome"],
                    usage_basis="operator_reported", reconciled=True, evidence_sha256=sha256(content).hexdigest())
    keys = ("id", "status", "actual", "usage_basis", "evidence_sha256", "settled_at")
    return {key: result[key] for key in keys}


def _verify(root, run_id):
    def apply(state, now):
        row = _run(state, run_id)
        scope = row["scope"]
        require(row["status"] == "completed" and not row.get("reconciled") and "artifact" in scope
                and _hash(row.get("artifact_sha256")), "Run has no verifiable artifact grant")
        require(state["plans"].get(scope["plan"]) == scope["digest"], "Plan verification scope changed")
        digest = verify_result(_rule(scope["acceptance"]), _artifact_bytes(root, scope["artifact"]))
        require(row["artifact_sha256"] == digest, "Artifact differs from the dispatched run")
        receipt = {"project_id": state["project"], "plan": scope["plan"], "digest": scope["digest"],
                   "run_id": run_id, "artifact": scope["artifact"], "sha256": digest}
        if "verification" in row:
            prior = row["verification"]
            require(all(prior[key] == value for key, value in receipt.items()), "Verified artifact changed")
            return prior
        row["verification"] = {**receipt, "verified_at": now}
        _audit(state, now, "verify", run_id)
        return row["verification"]

    return _mutate(root, apply)


def _monitor_active(state):
    monitor = state["remote"]
    return monitor is not None and _utc(utc_now()) < _utc(monitor["expires"])


def remote_monitor_enabled(root):
    """Check whether a new read-only listener may start."""
    return _monitor_active(_read(root))


def remote_snapshot(root, authorization):
    """Read an explicitly enabled, project-scoped projection after bearer verification."""
    state = _read(root)
    monitor = state["remote"]
    match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{32,256})", authorization) if isinstance(authorization, str) else None
    require(_monitor_active(state) and match is not None,
            "Remote monitoring authorization required")
    digest = sha256(match[1].encode("ascii")).hexdigest()
    require(compare_digest(monitor["token_digest"], digest), "Remote monitoring authorization required")
    result = _status(root, state)
    return {"project_id": result["project_id"], "mode": result["policy"]["mode"], "usage": result["usage"],
            "counts": {"pending_approvals": sum(item["status"] == "pending" for item in state["grants"].values()),
                       "open_questions": sum(item["answer"] is None for item in state["questions"].values())}}


def handle(root, action, payload):
    """Dispatch trusted local governance commands from the shared envelope."""
    mutations = {
        "governance.policy": _policy, "governance.request": _request, "governance.approve": _approve,
        "governance.revoke": _revoke, "governance.question": _question, "governance.answer": _answer,
        "governance.monitor": _monitor,
    }
    if action in mutations:
        return _mutate(root, lambda state, now: mutations[action](state, now, payload))
    if action == "governance.reconcile":
        return _reconcile(root, payload)
    if action == "governance.verify":
        _fields(payload, ("run_id",))
        return _verify(Store(root).root, payload["run_id"])
    _fields(payload)
    state = _read(root)
    if action == "governance.status":
        return _status(root, state)
    if action == "governance.inbox":
        now = utc_now()
        return {"approvals": [_grant_view(state, grant, now) for grant in state["grants"].values()],
                "questions": list(state["questions"].values())}
    if action == "governance.audit":
        return {"events": state["audit"]}
    raise ValueError("Unknown governance action")
