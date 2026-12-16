"""Project-bound portfolio readiness, scheduling and delegated remote actions."""

from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
import re

from workstreams.OS03.project_registry import ProjectRegistry, _identity
from workstreams.OS07.ledger import _resources, budget_totals, check_capacity, committed_totals, spec_digest
from workstreams.OS07.policy import _utc

from . import governance
from .model import identifier, require, utc_now
from .portability import file_lock, sync_directory
from .service_store import read, replace, safe_path
from .store import Store


REMOTE_ACTIONS = {"approve", "answer", "acknowledge"}
ATTEMPT_RESULTS = {"completed", "stopped", "quota_exhausted", "unavailable", "uncertain"}
INVALID_EVIDENCE = (ValueError, KeyError, OSError, TypeError, RuntimeError)


def _fields(data, required=(), optional=()):
    require(isinstance(data, dict) and set(required) <= data.keys()
            and data.keys() <= set(required) | set(optional), "Invalid portfolio fields")


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _ident(value):
    identifier(value)
    return value


def _project(root, project_id):
    _ident(project_id)
    store = Store(root)
    here = store.replay()[1]["project"]["id"]
    path = store.root if project_id == here else ProjectRegistry(store.root).select(project_id)
    return path, spec_digest(_identity(path, project_id))


def _document(root):
    store = Store(root)
    store.prepare(creating=False)
    fingerprint = spec_digest(_identity(store.root))
    path = safe_path(store.directory / "portfolio.json")
    default = {"schema_version": 1, "anchor": fingerprint, "limits": None, "dependencies": {},
               "leases": {}, "rules": {}, "acks": {}, "remote": None, "requests": {}}
    data = read(path, default)
    require(isinstance(data, dict) and data.keys() == default.keys()
            and type(data["schema_version"]) is int and data["schema_version"] == 1
            and data["anchor"] == fingerprint, "Portfolio workspace identity differs")
    return store, path, data


def _write(root, operation):
    store = Store(root)
    store.prepare(creating=False)
    with file_lock(store.directory / "portfolio.lock"):
        _, path, state = _document(store.root)
        before = spec_digest(state)
        _refresh_runs(store.root, state)
        result = operation(state, utc_now())
        if spec_digest(state) != before:
            replace(path, state)
            sync_directory(path.parent)
        return result


def _node(root, node):
    _fields(node, ("project", "plan", "job", "digest"))
    require(_sha(node["digest"]), "Expected an exact plan digest")
    _ident(node["plan"])
    _ident(node["job"])
    _, identity = _project(root, node["project"])
    return {**node, "identity": identity}


def _ref(node):
    return {key: value for key, value in node.items() if key != "identity"}


def _node_id(node):
    return spec_digest(_ref(node))


def _verify_node(root, node):
    path, fingerprint = _project(root, node["project"])
    require(fingerprint == node["identity"], "Project enrollment changed")
    from . import planning

    plan = planning.handle(path, "planning.show", {"id": node["plan"]})
    require(plan["digest"] == node["digest"], "Portfolio plan revision changed")
    job = next((row for row in plan["jobs"] if row["id"] == node["job"]), None)
    require(job is not None, "Unknown portfolio job")
    return path, plan, job


def _ready(root, state, node):
    blocked = []
    pending = [node]
    visited = set()
    while pending:
        current = pending.pop()
        key = _node_id(current)
        if key in visited:
            continue
        visited.add(key)
        for item in state["dependencies"].get(key, []):
            upstream = item["upstream"]
            try:
                from . import planning

                path, _, _ = _verify_node(root, upstream)
                result = planning.handle(path, "planning.artifact", {"id": upstream["plan"], "job_id": upstream["job"]})
                require(item["sha256"] is None or result["artifact"]["sha256"] == item["sha256"],
                        "Portfolio predecessor evidence differs")
            except INVALID_EVIDENCE:
                blocked.append(_ref(upstream))
            pending.append(upstream)
    return blocked


def _dependency(root, state, data):
    _fields(data, ("downstream", "upstream"), ("sha256",))
    down, up = (_node(root, data[key]) for key in ("downstream", "upstream"))
    require(data.get("sha256") is None or _sha(data["sha256"]), "Invalid evidence digest")
    _verify_node(root, down)
    _verify_node(root, up)
    target, ancestor = _node_id(down), _node_id(up)
    pending = [ancestor]
    visited = set()
    while pending:
        branch = pending.pop()
        require(branch != target, "Portfolio dependencies form a cycle")
        if branch not in visited:
            visited.add(branch)
            pending.extend(_node_id(row["upstream"]) for row in state["dependencies"].get(branch, []))
    deps = state["dependencies"].setdefault(target, [])
    record = {"downstream": down, "upstream": up, "sha256": data.get("sha256")}
    matching = [row for row in deps if _node_id(row["upstream"]) == ancestor]
    require(not matching or matching == [record], "Dependency evidence binding differs")
    if not matching:
        deps.append(record)
    return {"downstream": _ref(down), "upstream": _ref(up), "sha256": record["sha256"]}


def _totals(state):
    ledger = {key: {"estimate": row["estimate"], "actual": row["actual"]}
              for key, row in state["leases"].items()}
    return committed_totals(ledger), budget_totals(ledger)


def _run_link(project, binding, run):
    return {"project": project, "identity": binding, "run": run["id"],
            "fingerprint": spec_digest([run["grant_id"], run["scope"], run["estimate"]])}


def _refresh_runs(root, state):
    for row in state["leases"].values():
        link = row.get("linked_run")
        if link is None or row["actual"] is not None:
            continue
        try:
            path, binding = _project(root, link["project"])
            run = governance._run(governance._read(path), link["run"])
            require(_run_link(link["project"], binding, run) == link, "Linked run changed")
            if run["status"] in {"completed", "stopped", "cancelled"} and run["actual"] is not None:
                outcome = "completed" if run["status"] == "completed" else "stopped"
                row.update(status=outcome, actual=run["actual"], settled_at=run["settled_at"])
            elif run["status"] == "uncertain":
                row["status"] = "uncertain"
        except INVALID_EVIDENCE:
            continue


def _membership(store):
    return safe_path(store.directory / "portfolio-member.json")


def _member_link(store):
    missing = object()
    link = read(_membership(store), missing)
    if link is missing:
        return None
    _fields(link, ("schema_version", "anchor_root", "anchor", "identity", "project"))
    require(type(link["schema_version"]) is int and link["schema_version"] == 1
            and isinstance(link["anchor_root"], str) and _sha(link["anchor"]) and _sha(link["identity"]),
            "Invalid portfolio membership")
    _ident(link["project"])
    return link


def _member(root, data):
    _fields(data, ("project", "enabled"))
    require(type(data["enabled"]) is bool, "Expected a boolean member setting")
    key = data["project"]
    path, identity = _project(root, key)
    store = Store(path)
    store.prepare(creating=False)
    anchor = Store(root).root
    link = {"schema_version": 1, "anchor_root": str(anchor), "anchor": spec_digest(_identity(anchor)),
            "identity": identity, "project": key}
    with file_lock(store.directory / "portfolio-member.lock"):
        destination = _membership(store)
        previous = _member_link(store)
        require(previous is None or previous == link, "Workspace already belongs to another portfolio")
        if data["enabled"] != (previous is not None):
            # Dispatch takes this same lock before transitioning a workspace run out of reserved.
            active = governance._read(path)["runs"].values()
            require(not any(run["status"] in {"dispatching", "uncertain"} for run in active),
                    "Resolve active governed runs before changing portfolio membership")

            def check(state, _now):
                if data["enabled"]:
                    require(state["limits"] is not None, "Set a shared portfolio budget first")
                else:
                    require(not any(row.get("linked_run", {}).get("identity") == identity
                                    and row["actual"] is None for row in state["leases"].values()),
                            "Resolve portfolio leases before changing membership")

            _write(anchor, check)
            require(_project(anchor, key) == (path, identity), "Project enrollment changed")
            if data["enabled"]:
                replace(destination, link)
            else:
                destination.unlink()
            sync_directory(destination.parent)
    return data


def _governed_node(path, project, binding, scope):
    if scope["tool"] not in {"fixture", "provider"}:
        return None
    from . import planning

    plan = planning.handle(path, "planning.show", {"id": scope["plan"]})
    require(plan["digest"] == scope["digest"], "Portfolio plan revision changed")
    job = next((row for row in plan["jobs"] if row["artifact"] == scope["target"]), None)
    require(job is not None, "Unknown portfolio job")
    return {"project": project, "identity": binding, "plan": scope["plan"], "digest": scope["digest"],
            "job": job["id"]}


def _claim_governed(anchor, store, member, run):
    def apply(state, now):
        project, binding = member["project"], member["identity"]
        require(state["anchor"] == member["anchor"] and _project(anchor, project) == (store.root, binding),
                "Portfolio membership changed")
        require(state["limits"] is not None, "Shared portfolio budget is unavailable")
        scope = run["scope"]
        link = _run_link(project, binding, run)
        node = _governed_node(store.root, project, binding, scope)
        require(node is None or not _ready(anchor, state, node), "A predecessor lacks verified evidence")
        leases = state["leases"]
        routed = leases.get(run["id"])
        if routed and routed.get("logical") is not None and routed["logical"]["identity"] == binding:
            route = routed["route"]
            require(route["node"] == node and route["grant_id"] == run["grant_id"]
                    and routed["estimate"] == run["estimate"] and routed["status"] in {"reserved", "dispatching"}
                    and routed.get("linked_run", link) == link, "Governed run differs from the routed lease")
            _validate_dispatch(anchor, state, routed, now)
            routed.update(status="dispatching", linked_run=link)
            return
        lease_id = spec_digest(["workspace-run", binding, run["id"]])
        existing = leases.get(lease_id)
        committed, _ = _totals(state)
        if existing is not None:
            require(existing.get("linked_run") == link and existing["status"] == "dispatching",
                    "Portfolio run already consumed")
            check_capacity(_resources(state["limits"]), committed, governance.ZERO)
            return
        if node is not None:
            require(not any((row.get("logical") == node or row["route"].get("node") == node) and row["status"] in {
                "reserved", "dispatching", "uncertain",
            } for row in leases.values()), "A portfolio run already holds this job")
        check_capacity(_resources(state["limits"]), committed, _resources(run["estimate"]))
        leases[lease_id] = {"id": lease_id, "logical": node, "route": {"provider": scope["provider"],
                            "model": scope["model"]}, "estimate": run["estimate"], "actual": None,
                            "status": "dispatching", "reserved_at": now, "linked_run": link}

    _write(anchor, apply)


@contextmanager
def dispatch_gate(root, run_id):
    """Acquire shared capacity before the workspace records a governed start."""
    store = Store(root)
    store.prepare(creating=False)
    with file_lock(store.directory / "portfolio-member.lock"):
        link = _member_link(store)
        if link is not None:
            try:
                anchor = Path(link["anchor_root"])
                require(anchor.is_absolute() and anchor.resolve(strict=True) == anchor,
                        "Portfolio anchor is unavailable")
                local = governance._read(root)
                run = governance._run(local, run_id)
                if run["status"] == "reserved":
                    governance._usable(local, governance._grant(local, run["grant_id"]), utc_now())
                    _claim_governed(anchor, store, link, run)
            except (OSError, KeyError, TypeError, RuntimeError) as error:
                raise ValueError("Portfolio admission unavailable") from error
        yield


def _task_spec(plan):
    targets = {job["id"]: job["artifact"] for job in plan["jobs"]}
    return {job["artifact"]: {
        "instruction": job["instruction"], "role": job["role"], "memory_context": job.get("memory_context"),
        "checks": [{key: value for key, value in check.items() if key != "id"} for check in job["checks"]],
        "dependencies": sorted(targets[key] for key in job["dependencies"]),
    } for job in plan["jobs"]}


def _candidate(root, logical, row, now):
    _fields(row, ("node", "grant_id", "observed_at", "availability", "capabilities"), ("latency_ms",))
    node = _node(root, row["node"])
    require(node["project"] == logical["project"] and node["identity"] == logical["identity"],
            "A route cannot switch workspaces")
    _ident(row["grant_id"])
    capabilities = row["capabilities"]
    require(isinstance(capabilities, list) and len(capabilities) <= 32, "Expected route capability IDs")
    names = {_ident(value) for value in capabilities}
    age = (_utc(now) - _utc(row["observed_at"])).total_seconds()
    require(row["availability"] in ("available", "unknown", "unavailable", "quota_exhausted"),
            "Invalid route availability")
    latency = row.get("latency_ms")
    require(latency is None or (type(latency) is int and 0 <= latency <= 600_000), "Invalid route latency")
    if not 0 <= age <= 300 or row["availability"] != "available":
        return None
    path, plan, job = _verify_node(root, node)
    _, logical_plan, logical_job = _verify_node(root, logical)
    require(plan["goal"] == logical_plan["goal"] and job["artifact"] == logical_job["artifact"]
            and _task_spec(plan) == _task_spec(logical_plan),
            "A route cannot change the reviewed task")
    approval = plan.get("approval")
    require(isinstance(approval, dict) and approval.get("digest") == node["digest"]
            and _utc(now) < _utc(approval["expires"]), "Route plan approval is stale")

    gov = governance._read(path)
    grant = governance._grant(gov, row["grant_id"])
    governance._usable(gov, grant, now)
    scope = grant["scope"]
    route = job.get("route") or job.get("routing")
    require(isinstance(route, dict) and scope["plan"] == node["plan"] and scope["digest"] == node["digest"]
            and scope["effect"] == "execute" and scope["tool"] in {"fixture", "provider"}
            and scope["target"] == job["artifact"]
            and all(scope[key] == route[key] for key in ("provider", "model", "worker")),
            "Route grant differs from the reviewed job")
    governance._check_planning_record(path, scope, now)
    governance._check_execution_route(path, scope)
    agent = Store(path).replay()[1]["agents"].get(scope["worker"])
    verified_names = {job["role"]} if scope["provider"] == "fixture" else set(
        (agent or {}).get("capabilities", ()),
    )
    names &= verified_names
    estimate = _resources(grant["estimate"])
    require(estimate.slots > 0 and estimate.cost_microusd == 0, "Route estimate does not qualify")
    existing = [value for value in gov["runs"].values() if value["grant_id"] == grant["id"]]
    require(len(gov["runs"]) < gov["policy"]["max_dispatches"] and len(existing) < grant["max_runs"]
            and not any(value["actual"] is None for value in existing),
            "Route grant has no available dispatch")
    usage = governance._usage(gov, items=governance.ServiceJournal(path).replay()[1])
    committed = _resources({key: usage["used"][key] + usage["reserved"][key] for key in usage["used"]})
    check_capacity(_resources(gov["policy"]["limits"]), committed, estimate)
    return {"node": node, "grant_id": grant["id"], "fingerprint": grant["fingerprint"],
            "provider": scope["provider"], "model": scope["model"], "worker": scope["worker"],
            "capabilities": names, "estimate": asdict(estimate), "latency_ms": latency,
            "observed_at": row["observed_at"]}


def _route(root, state, data, now):
    _fields(data, ("node", "candidates"), ("required", "id"))
    logical = _node(root, data["node"])
    _verify_node(root, logical)
    blocked = _ready(root, state, logical)
    if blocked:
        return {"status": "waiting_dependencies", "blocked": blocked}
    trials = [row for row in state["leases"].values() if row["logical"] == logical]
    if any(row["status"] in ("reserved", "dispatching", "uncertain", "completed") for row in trials):
        return {"status": "held", "reason": "prior_dispatch_held_or_completed"}
    if state["limits"] is None:
        return {"status": "held", "reason": "shared_budget_unconfigured"}
    rows, required = data["candidates"], data.get("required", [])
    require(isinstance(rows, list) and 1 <= len(rows) <= 32 and isinstance(required, list) and len(required) <= 32,
            "Expected bounded portfolio candidates and capabilities")
    needs = {_ident(key) for key in required}
    choices = []
    seen = {(row["route"]["provider"], row["route"]["model"]) for row in trials}
    committed, _ = _totals(state)
    for raw in rows:
        try:
            candidate = _candidate(root, logical, raw, now)
            if candidate is None or not needs <= candidate["capabilities"]:
                continue
            if (candidate["provider"], candidate["model"]) in seen:
                continue
            if _ready(root, state, candidate["node"]):
                continue
            estimate = _resources(candidate["estimate"])
            check_capacity(_resources(state["limits"]), committed, estimate)
        except INVALID_EVIDENCE:
            continue
        candidate["capabilities"] = sorted(candidate["capabilities"])
        choices.append(candidate)
    if not choices:
        return {"status": "unavailable", "reason": "no_available_approved_route"}
    chosen = min(choices, key=lambda row: (row["estimate"]["cost_microusd"], row["latency_ms"] is None,
                                           row["latency_ms"] or 0, row["estimate"]["tokens"],
                                           row["provider"], row["model"], row["grant_id"]))
    return {"status": "ready", "node": logical, "route": chosen}


def _reserve(root, state, data, now):
    _fields(data, ("id", "node", "candidates"), ("required",))
    key = _ident(data["id"])
    fingerprint = spec_digest(data)
    if key in state["leases"]:
        prior = state["leases"][key]
        require(prior.get("fingerprint") == fingerprint, "Portfolio reservation ID reused")
        return {**_public_lease(prior), "new": False}
    advice = _route(root, state, data, now)
    if advice["status"] != "ready":
        return {**advice, "new": False}
    route = advice["route"]
    row = {"id": key, "logical": advice["node"], "route": route, "estimate": route["estimate"], "actual": None,
           "status": "reserved", "reserved_at": now, "fingerprint": fingerprint}
    state["leases"][key] = row
    return {**_public_lease(row), "new": True}


def _public_lease(row):
    route = dict(row["route"])
    if "node" in route:
        route["node"] = _ref(route["node"])
    public = {key: row[key] for key in ("id", "status", "estimate", "actual", "reserved_at")}
    public.update(node=_ref(row["logical"]) if row["logical"] is not None else None, route=route)
    if "linked_run" in row:
        public.update(project=row["linked_run"]["project"], run_id=row["linked_run"]["run"])
    return public


def _validate_dispatch(root, state, row, now):
    route = row["route"]
    require("observed_at" in route and 0 <= (_utc(now) - _utc(route["observed_at"])).total_seconds() <= 300,
            "Portfolio route observation expired")
    path, _, job = _verify_node(root, route["node"])
    require(not _ready(root, state, row["logical"]) and not _ready(root, state, route["node"]),
            "A predecessor no longer has verified evidence")
    current = governance._read(path)
    grant = governance._grant(current, route["grant_id"])
    governance._usable(current, grant, now)
    require(grant["fingerprint"] == route["fingerprint"] and grant["estimate"] == row["estimate"]
            and grant["scope"]["target"] == job["artifact"], "Portfolio grant changed")
    governance._check_planning_record(path, grant["scope"], now)
    governance._check_execution_route(path, grant["scope"])
    check_capacity(_resources(state["limits"]), _totals(state)[0], governance.ZERO)


def check_dispatch(root, identity):
    """Consume the portfolio start opportunity before the local worker is dispatched."""
    _ident(identity)

    def apply(state, now):
        row = state["leases"].get(identity)
        require(row is not None and "fingerprint" in row, "Unknown routed portfolio lease")
        if row["status"] != "reserved":
            return {**_public_lease(row), "new": False}
        _validate_dispatch(root, state, row, now)
        row.update(status="dispatching", started_at=now)
        return {**_public_lease(row), "new": True}

    return _write(root, apply)


def settle(root, identity, outcome, actual=None):
    """Record observed terminal counters from a trusted scheduler. Unknown retains the lease."""
    _ident(identity)
    require(outcome in ATTEMPT_RESULTS, "Unknown portfolio attempt outcome")
    amounts = asdict(_resources(actual)) if actual is not None else None
    require((outcome == "uncertain") == (amounts is None), "Settlement requires outcome and observed usage")

    def apply(state, now):
        require(identity in state["leases"] and "fingerprint" in state["leases"][identity],
                "Unknown routed portfolio lease")
        row = state["leases"][identity]
        _, binding = _project(root, row["logical"]["project"])
        require(binding == row["logical"]["identity"], "Lease workspace changed")
        if "linked_run" in row:
            if row["status"] == "stopped" and outcome in {"quota_exhausted", "unavailable"}:
                require(row["actual"] == amounts, "Portfolio settlement differs from governed usage")
                row["status"] = outcome
                return _public_lease(row)
            require(outcome == "uncertain" or row["actual"] is not None,
                    "Linked portfolio lease requires a terminal governance receipt")
        if row["status"] not in {"reserved", "dispatching", "uncertain"}:
            require(row["status"] == outcome and row["actual"] == amounts, "Portfolio settlement differs")
        else:
            row.update(status=outcome, actual=amounts, settled_at=now)
        return _public_lease(row)

    return _write(root, apply)


def _reconcile(root, data):
    _fields(data, ("id",))
    state = _document(root)[2]
    row = state["leases"].get(_ident(data["id"]))
    require(row is not None and "fingerprint" in row, "Unknown routed portfolio lease")
    path, bound = _project(root, row["logical"]["project"])
    require(row["logical"]["identity"] == bound, "Lease workspace changed")
    actual = governance._run(governance._read(path), row["id"])
    require(actual["grant_id"] == row["route"]["grant_id"], "Lease grant and observed run differ")
    if actual["status"] in {"dispatching", "uncertain"}:
        return settle(root, row["id"], "uncertain")
    require(actual["status"] in {"completed", "stopped", "cancelled"} and actual["actual"] is not None,
            "Lease has no observed settlement")
    outcome = "completed" if actual["status"] == "completed" else "stopped"
    return settle(root, row["id"], outcome, actual["actual"])


def _rules(root, state, data):
    _fields(data, ("id", "project", "question_sha256", "answer", "expires"))
    key = _ident(data["id"])
    _, identity = _project(root, data["project"])
    require(_sha(data["question_sha256"]) and _utc(utc_now()) < _utc(data["expires"]),
            "Rule needs an exact question digest and future expiry")
    answer = governance._text(data["answer"])
    record = {**data, "answer": answer, "identity": identity}
    require(key not in state["rules"] or state["rules"][key] == record, "Rule identity already has different scope")
    state["rules"][key] = record
    return {name: record[name] for name in ("id", "project", "question_sha256", "expires")}


def _answer(path, data):
    _fields(data, ("id", "question_sha256", "answer"))
    _ident(data["id"])

    def apply(state, now):
        question = state["questions"].get(data["id"])
        require(question is not None and spec_digest(question["question"]) == data["question_sha256"],
                "Question content changed")
        answer = governance._answer(state, now, {"id": data["id"], "answer": data["answer"]})
        return {"id": answer["id"], "answered_at": answer["answered_at"]}

    return governance._mutate(path, apply)


def _apply_rule(root, state, data, now):
    _fields(data, ("rule_id", "question_id"))
    rule = state["rules"].get(_ident(data["rule_id"]))
    require(rule is not None and _utc(now) < _utc(rule["expires"]), "Rule missing or expired")
    path, identity = _project(root, rule["project"])
    require(identity == rule["identity"], "Rule workspace changed")
    return _answer(path, {"id": data["question_id"], "question_sha256": rule["question_sha256"],
                          "answer": rule["answer"]})


def _remote_config(root, state, data, now):
    _fields(data, ("enabled",), ("token_digest", "expires", "projects", "actions"))
    require(type(data["enabled"]) is bool, "Expected a boolean remote setting")
    if not data["enabled"]:
        _fields(data, ("enabled",))
        state["remote"] = None
        return {"enabled": False}
    projects, actions = data.get("projects"), data.get("actions")
    require(isinstance(projects, list) and 1 <= len(projects) <= 32 and isinstance(actions, list)
            and 1 <= len(actions) <= len(REMOTE_ACTIONS) and all(isinstance(key, str) for key in actions)
            and set(actions) <= REMOTE_ACTIONS and _sha(data.get("token_digest")),
            "Enable only explicitly scoped remote actions and projects")
    governance._expiry(data.get("expires"), now)
    bindings = {key: _project(root, key)[1] for key in projects}
    require(len(bindings) == len(projects) and len(set(actions)) == len(actions),
            "Duplicate remote actions or projects")
    _separate_bearers(root, data["token_digest"])
    for key in bindings:
        _separate_bearers(_project(root, key)[0], data["token_digest"])
    state["remote"] = {"token_digest": data["token_digest"], "projects": bindings,
                       "actions": sorted(actions), "expires": data["expires"]}
    return {"enabled": True, "projects": sorted(bindings), "actions": sorted(actions), "expires": data["expires"]}


def _separate_bearers(root, digest):
    read_only = governance._read(root)["remote"] or {}
    require(not compare_digest(read_only.get("token_digest", ""), digest),
            "Use a distinct management bearer")


def _remote_auth(state, authorization, now):
    config = state["remote"]
    token = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{32,256})", authorization) if isinstance(authorization, str) else None
    require(config is not None and token is not None and _utc(now) < _utc(config["expires"])
            and compare_digest(config["token_digest"], sha256(token[1].encode("ascii")).hexdigest()),
            "Portfolio remote authorization required")
    return config


def remote_status(root, authorization):
    """Project-scoped metadata for a dedicated private HTTPS action client."""
    state = _document(root)[2]
    config = _remote_auth(state, authorization, utc_now())
    _separate_bearers(root, config["token_digest"])
    output = []
    for key, binding in config["projects"].items():
        try:
            path, current = _project(root, key)
            require(binding == current, "Remote project enrollment changed")
            _separate_bearers(path, config["token_digest"])
            inbox = governance.handle(path, "governance.inbox", {})
            notifications = _notifications(path)
        except INVALID_EVIDENCE:
            output.append({"project": key, "available": False})
            continue
        output.append({"project": key, "available": True,
                       "approvals": [{"id": item["id"], "fingerprint": item["fingerprint"]}
                                     for item in inbox["approvals"] if "approve" in config["actions"]
                                     and item["status"] == "pending"
                                     and item["scope"]["effect"] in {"execute", "local_write"}],
                       "questions": [{"id": item["id"], "question_sha256": spec_digest(item["question"])}
                                     for item in inbox["questions"] if "answer" in config["actions"]
                                     and item["answer"] is None],
                       "notifications": [{"id": item["id"], "status": item["status"]}
                                         for item in notifications if "acknowledge" in config["actions"]
                                         and spec_digest([key, binding, item["id"]]) not in state["acks"]]})
    return {"items": output, "actions": config["actions"], "expires": config["expires"]}


def _notifications(path):
    from . import parallel

    return parallel.notifications(parallel.ServiceJournal(path))[-100:]


def _remote_effect(path, state, config, project_id, action, data, now):
    if action == "answer":
        return _answer(path, data)
    if action == "approve":
        _fields(data, ("id", "fingerprint", "expires"))
        require(_utc(data["expires"]) <= _utc(config["expires"]), "Approval outlives remote authority")

        def apply(workspace, at):
            grant = governance._grant(workspace, data["id"])
            scope = grant["scope"]
            require(scope["effect"] in {"execute", "local_write"}, "Effect requires local approval")
            governance._check_planning_record(path, scope, at)
            result = governance._approve(workspace, at, data)
            return {key: result[key] for key in ("id", "status", "expires", "fingerprint")}

        return governance._mutate(path, apply)

    _fields(data, ("id",))
    require(isinstance(data["id"], str) and any(item["id"] == data["id"] for item in _notifications(path)),
            "Unknown project notification")
    key = spec_digest([project_id, config["projects"][project_id], data["id"]])
    return state["acks"].setdefault(key, {"id": data["id"], "project": project_id, "acknowledged_at": now})


def remote_action(root, authorization, action, payload):
    """Run one audited remote action. No general command routing is exposed."""
    _fields(payload, ("project", "request_id", "payload"))
    require(isinstance(action, str) and action in REMOTE_ACTIONS, "Unknown remote action")
    key = _ident(payload["request_id"])
    project_id = _ident(payload["project"])
    store = Store(root)
    store.prepare(creating=False)
    with file_lock(store.directory / "portfolio.lock"):
        _, path, state = _document(store.root)
        now = utc_now()
        config = _remote_auth(state, authorization, now)
        require(action in config["actions"] and project_id in config["projects"], "Remote action outside grant")
        child, binding = _project(root, project_id)
        require(binding == config["projects"][project_id], "Remote project enrollment changed")
        _separate_bearers(root, config["token_digest"])
        _separate_bearers(child, config["token_digest"])
        fingerprint = spec_digest([action, binding, payload])
        if key in state["requests"]:
            entry = state["requests"][key]
            require(entry["fingerprint"] == fingerprint, "Remote request ID reused")
            require("result" in entry, "Remote request is held for reconciliation")
            return entry["result"]
        entry = {"action": action, "project": project_id, "fingerprint": fingerprint, "at": now}
        state["requests"][key] = entry
        replace(path, state)
        sync_directory(path.parent)
        try:
            result = _remote_effect(child, state, config, project_id, action, payload["payload"], now)
        except (ValueError, KeyError, TypeError):
            entry["result"] = {"status": "rejected"}
        else:
            entry["result"] = {"status": "completed", "result": result}
        replace(path, state)
        sync_directory(path.parent)
        return entry["result"]


def _list(root, state):
    _refresh_runs(root, state)
    store = Store(root)
    here = store.replay()[1]["project"]["id"]
    rows = []
    for project in dict.fromkeys([here, *(row["id"] for row in ProjectRegistry(root).list())]):
        try:
            path, binding = _project(root, project)
            status = governance.handle(path, "governance.status", {})
            inbox = governance.handle(path, "governance.inbox", {})
            linked = _member_link(Store(path))
        except INVALID_EVIDENCE:
            rows.append({"id": project, "status": "unavailable"})
        else:
            rows.append({"id": project, "status": "ready", "mode": status["policy"]["mode"],
                         "usage": status["usage"], "shared_budget": linked is not None
                         and linked["identity"] == binding and linked["anchor"] == state["anchor"],
                         "pending_approvals": sum(
                             item["status"] == "pending" for item in inbox["approvals"])})
    _, (used, reserved) = _totals(state)
    remote = state["remote"]
    return {"items": rows, "shared": {"limits": state["limits"], "used": asdict(used),
                                      "reserved": asdict(reserved)},
            "leases": [_public_lease(row) for row in state["leases"].values()],
            "remote": ({"enabled": True, "projects": sorted(remote["projects"]),
                        "actions": remote["actions"], "expires": remote["expires"]}
                       if remote else {"enabled": False})}


def handle(root, action, payload):
    """Workspace-local portfolio commands behind the existing transport."""
    if action in {"portfolio.list", "portfolio.status"}:
        _fields(payload)
        return _list(root, _document(root)[2])
    if action == "portfolio.route":
        state = _document(root)[2]
        _refresh_runs(root, state)
        projection = _route(root, state, payload, utc_now())
        if projection["status"] == "ready":
            projection["node"] = _ref(projection["node"])
            projection["route"]["node"] = _ref(projection["route"]["node"])
        return projection
    if action == "portfolio.readiness":
        _fields(payload, ("node",))
        node = _node(root, payload["node"])
        _verify_node(root, node)
        blockers = _ready(root, _document(root)[2], node)
        return {"node": _ref(node), "status": "waiting_dependencies" if blockers else "ready", "blocked": blockers}
    if action == "portfolio.reconcile":
        return _reconcile(root, payload)
    if action == "portfolio.member":
        return _member(root, payload)

    def write(state, now):
        if action == "portfolio.policy":
            _fields(payload, ("limits",))
            state["limits"] = asdict(_resources(payload["limits"]))
            return {"limits": state["limits"]}
        if action == "portfolio.dependency":
            return _dependency(root, state, payload)
        if action == "portfolio.reserve":
            return _reserve(root, state, payload, now)
        if action == "portfolio.rule":
            return _rules(root, state, payload)
        if action == "portfolio.answer":
            return _apply_rule(root, state, payload, now)
        if action == "portfolio.remote":
            return _remote_config(root, state, payload, now)
        raise ValueError("Unknown portfolio action")

    return _write(root, write)
