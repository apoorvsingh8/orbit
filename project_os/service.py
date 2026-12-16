"""Supervised monitor and opt-in dispatch against the durable service queue."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
import os
from pathlib import Path
import signal
import sqlite3
import stat
from threading import Event
from uuid import uuid4

from workstreams.OS05 import worker_context
from workstreams.OS06.service import (
    evaluate_tick, fresh_thread_rows, run_loop, status_at, validate_interval,
)
from workstreams.OS07.ledger import (
    LedgerRejected, admit, budget_totals, ledger_from_queue, settle_run, spec_digest, worker_provider,
)

from . import automation, missions, notifications, parallel
from .governance import check_legacy_admission
from .model import get_task, identifier, monitor, relative_path, require, utc_now
from .providers import CLAUDE_SUBSCRIPTION, SUBSCRIPTION_PROVIDERS
from .service_store import KEYS, ServiceJournal, amounts, public_queue, read, replace, specification
from .store import file_hash


def budgets(journal, items):
    used, reserved = map(asdict, budget_totals(ledger_from_queue(items)))
    limits = journal.config()["limits"]
    descriptions = (
        ("Cost", "USD microdollars"), ("Tokens", "tokens"),
        ("Worker time", "seconds"), ("Worker slots", "slots"),
    )
    return [{"id": key, "label": label, "unit": unit, "used": used[key],
             "reserved": reserved[key], "limit": limits[key]}
            for key, (label, unit) in zip(KEYS, descriptions)]


def snapshot(root, now=None):
    now = now or utc_now()
    journal = ServiceJournal(root)
    _, items = journal.replay()
    state = read(journal.path / "status.json", {})
    plans = automation.public(journal, journal.store.replay()[1], items) if automation.records(journal) else []
    return {"service": status_at(state.get("service"), now=now),
            "queue": public_queue(items), "budgets": budgets(journal, items), "automation": plans,
            "missions": missions.public(journal, items),
            "parallel": parallel.handle(root, "parallel.status", {})["executions"],
            "notifications": notifications.snapshot(journal)}


def freshness(root, rows, now):
    max_age = ServiceJournal(root).config()["observation_max_age_seconds"]
    return fresh_thread_rows(rows, now=now, observation_max_age_seconds=max_age)


def active_claim(state, spec):
    task = get_task(state, spec["task"])
    require(task["status"] == "assigned" and task["assignment"]["claim"] == spec["claim"],
            "Active task claim does not match")
    require(not task["scopes"], "Service queue requires a read-only task claim")
    return task


def public(row):
    return public_queue({row["id"]: row})[0]


def manage(root, args):
    journal = ServiceJournal(root)
    if args.action == "list":
        return public_queue(journal.replay()[1])
    if args.action == "result":
        row = journal.replay()[1].get(args.id)
        require(row and row["status"] == "completed" and row.get("result"),
                "Queue item has no verified review result")
        content = result_bytes(journal, row["run_id"], row["result"])
        return {"id": args.id, "run_id": row["run_id"], "review": content.decode("utf-8")}
    if args.action == "add":
        spec = specification(read(Path(args.file), None))
        result = journal.store.transact(inspect=lambda state: add(journal, state, spec))[1]
    elif args.action == "approve":
        identifier(args.id)
        def manual_approval(items):
            require(not any(items.get(args.id, {}).get(key) for key in ("automation", "mission")),
                    "Use the owning plan or mission approval")
            return "approved", {"id": args.id, "digest": args.digest, "expires": args.expires}
        result = journal.update(manual_approval)
    else:
        identifier(args.id)
        evidence = journal.store.workspace_path(args.evidence)
        require(evidence.is_file(), "Reconciliation evidence must be a workspace file")
        result = journal.update(lambda items: reconcile(journal, items, args, evidence))
    return public(result)


def add(journal, state, spec):
    task = active_claim(state, spec)
    require(not spec["id"].startswith(("auto-", "mission-"))
            and not any(task["assignment"].get(key) for key in ("automation", "mission")),
            "Request belongs to a scoped workflow")
    return journal.update(lambda items: ("queued", {"id": spec["id"], "spec": spec,
                                                     "digest": spec_digest(spec)}))


def reconcile(journal, items, args, evidence):
    row = items.get(args.id)
    require(row and row["status"] == "uncertain", "Queue item is not uncertain")
    raw = read(evidence, None)
    require(isinstance(raw, dict) and raw.get("run_id") == row["run_id"]
            and raw.get("outcome") == args.outcome, "Reconciliation evidence must identify run and outcome")
    actual = amounts(raw["actual"]) if "actual" in raw else row["spec"]["estimate"]
    ledger = settle_run(ledger_from_queue(items), args.id, row["run_id"], actual)
    return args.outcome, {"id": args.id, "run_id": row["run_id"], "reservation": ledger[args.id],
                          "usage_basis": "operator_reported" if "actual" in raw else "reserved_estimate",
                          "reconciliation": {"path": evidence.relative_to(journal.store.root).as_posix(),
                                             "sha256": file_hash(evidence)}}


def mark_uncertain(journal):
    for row in journal.replay()[1].values():
        if row["status"] == "dispatching":
            journal.update(lambda items: ("uncertain", {"id": row["id"], "run_id": row["run_id"],
                                                         "reason": "dispatch_outcome_unobserved"}))


def subscription_block(provider, config):
    if provider in SUBSCRIPTION_PROVIDERS and not config["allow_subscription"]:
        return "subscription_disabled"
    if provider == CLAUDE_SUBSCRIPTION and not config["claude_usage_credits_disabled"]:
        return "claude_usage_credits_unverified"
    return None


def execution_claim(state, spec):
    task = active_claim(state, spec)
    if spec["provider"] == CLAUDE_SUBSCRIPTION or worker_context.opted_in(spec):
        agent = state["agents"].get(task["assignment"]["agent"])
        if (agent is None or agent.get("enabled", True) is not True
                or agent.get("provider", "codex") != worker_provider(spec["provider"])):
            raise LedgerRejected("claude_worker_binding_mismatch" if spec["provider"] == CLAUDE_SUBSCRIPTION
                                 else "memory_context_worker_mismatch")
    return task


def reserve(journal, state, items, key, backend, run_id, *, effective=None):
    config = journal.config()
    row = items[key]
    task = execution_claim(state, row["spec"])
    reason = subscription_block(row["spec"]["provider"], config)
    if reason:
        raise LedgerRejected(reason)
    use_memory = worker_context.opted_in(row["spec"])
    if use_memory:
        require(not (row.get("automation") or row.get("mission")),
                "Worker memory requires an ordinary approved task claim")
    check_legacy_admission(journal.store.root, row["spec"]["estimate"], items)
    if row.get("automation"):
        reservation, invocation = automation.dispatch_reservation(journal, state, items, row, config,
                                                                  backend, run_id)
    elif row.get("mission"):
        reservation, invocation = missions.dispatch(journal, state, items, row, config, backend, run_id)
    else:
        require(not any(task["assignment"].get(field) for field in ("automation", "mission")),
                "Workflow claim requires scope-specific approval")
        ledger = admit(ledger_from_queue(items), config["limits"], mode="execute", spec=row["spec"],
                       approved_digest=row["digest"], approval_expires=row["expires"], task=task,
                       now=utc_now(), verified_backend=backend, run_id=run_id,
                       allow_subscription=config["allow_subscription"])
        reservation, invocation = ledger[key], row["spec"]
        if use_memory:
            try:
                worker_context.prepare(journal.store.root, invocation, agent_id=task["assignment"]["agent"])
            except worker_context.MemoryContextRejected:
                raise LedgerRejected("memory_context_rejected") from None
    if effective is not None:
        effective.update(invocation)
    data = {"id": key, "run_id": run_id, "reservation": reservation}
    if "inputs_sha256" in reservation:
        data["inputs_sha256"] = reservation["inputs_sha256"]
    return "dispatching", data


def result_bytes(journal, run_id, reference):
    require(isinstance(reference, dict) and set(reference) == {"path", "sha256"},
            "Invalid adapter result reference")
    path = relative_path(reference["path"])
    target = journal.path / path
    require(run_id in target.name and target.is_file() and not target.is_symlink()
            and target.resolve().is_relative_to(journal.path), "Invalid adapter result path")
    with target.open("rb") as stream:
        mode = stat.S_IMODE(os.fstat(stream.fileno()).st_mode)
        require(not mode & 0o077, "Adapter result is not private")
        content = stream.read(1024 * 1024 + 1)
    require(len(content) <= 1024 * 1024 and sha256(content).hexdigest() == reference["sha256"],
            "Adapter result hash differs from its receipt")
    return content


def finish(journal, items, row, receipt):
    key, run_id = row["id"], row["run_id"]
    require(isinstance(receipt, dict) and receipt["run_id"] == run_id,
            "Adapter receipt does not identify the dispatch")
    outcome = receipt["outcome"]
    host_receipt = {key: receipt[key] for key in ("reason", "duration_seconds", "tokens", "exit_code", "execution_stage", "diagnostic")
                    if key in receipt}
    if outcome not in {"completed", "stopped"}:
        return "uncertain", {"id": key, "run_id": run_id, "reason": "adapter_outcome_uncertain",
                             "host_receipt": host_receipt}
    result = receipt.get("result")
    require(outcome != "completed" or result is not None, "Completion requires a final review")
    if result is not None:
        result_bytes(journal, run_id, result)
    supplied = receipt.get("actual")
    actual = amounts(supplied) if supplied is not None else row["spec"]["estimate"]
    require(actual["cost_microusd"] == 0, "Unexpected monetary charge reported by adapter")
    ledger = settle_run(ledger_from_queue(items), key, run_id, actual)
    return outcome, {"id": key, "run_id": run_id, "reservation": ledger[key],
                     "usage_basis": "measured" if supplied is not None else "reserved_estimate",
                     "result": result, "host_receipt": host_receipt}


def execute_one(journal, config, adapter):
    if not any(config["limits"].values()):
        return False, "execution_budget_disabled"
    blocked_reason = "no_eligible_approved_request"
    for key, row in journal.replay()[1].items():
        if row["status"] != "approved":
            continue
        spec = row["spec"]
        reason = subscription_block(spec["provider"], config)
        if reason:
            blocked_reason = reason
            continue
        try:
            if spec["provider"] == CLAUDE_SUBSCRIPTION:
                execution_claim(journal.store.replay()[1], spec)
            backend = adapter.probe(journal.store.root, spec)
            if backend is None:
                blocked_reason = "backend_unavailable"
                continue
            run_id = uuid4().hex
            def authorize(state):
                effective = {}
                def select(items):
                    return reserve(journal, state, items, key, backend, run_id, effective=effective)
                return journal.update(select), effective

            _, (intent, invocation) = journal.store.transact(inspect=authorize)
        except (LedgerRejected, ValueError, OSError) as error:
            # Keep workstation paths, subprocess logs, and user instructions out of status.
            blocked_reason = error.reason if isinstance(error, LedgerRejected) else "dispatch_preflight_rejected"
            continue
        try:
            try:
                if worker_context.opted_in(spec):
                    task = execution_claim(journal.store.replay()[1], spec)
                    invocation = worker_context.prepare(journal.store.root, invocation,
                                                        agent_id=task["assignment"]["agent"])
                elif invocation.pop("_workflow_memory", False):
                    invocation = missions.with_worker_memory(journal, journal.store.replay()[1],
                                                            row, invocation)
            except (ValueError, OSError, KeyError, TypeError):
                # No provider was invoked. Settle the unused reservation deterministically.
                receipt = {"run_id": run_id, "outcome": "stopped", "reason": "memory_context_rejected",
                           "actual": dict.fromkeys(KEYS, 0)}
            else:
                receipt = adapter.execute(journal.store.root, invocation, run_id)
            journal.update(lambda items: finish(journal, items, intent, receipt))
        except (ValueError, OSError, KeyError, TypeError):
            journal.update(lambda items: ("uncertain", {"id": key, "run_id": run_id,
                                                         "reason": "adapter_receipt_unverified"}))
        return True, None
    return False, blocked_reason


def execute_cycle(journal, adapter=None, *, stop=None):
    parallel.run_pending(journal, stop=stop)
    if stop is not None and stop.is_set():
        return False, "stop_requested"
    if adapter is None:
        from .host_bridge import adapter as adapter
    config = journal.config()
    automation.verify_finished(journal)
    missions.progress(journal, prepare=any(config["limits"].values()))
    blocked = automation.prepare_one(journal) if any(config["limits"].values()) else None
    available, reason = execute_one(journal, config, adapter)
    if blocked and reason == "no_eligible_approved_request":
        reason = blocked
    automation.verify_finished(journal)
    missions.progress(journal, prepare=False)
    if stop is None or not stop.is_set():
        from . import console_events, orchestrator

        try:
            advanced = orchestrator.tick_due(journal.store.root)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            if not available and reason == "no_eligible_approved_request":
                return False, "orchestration_state_unavailable"
        else:
            if advanced:
                console_events.notify(journal.store, "orchestrator.tick", "progress", 200)
                if not available and reason == "no_eligible_approved_request":
                    return True, "orchestration_active"
    return available, reason


def tick(journal, mode, interval, adapter=None, *, fleet=False, activity=None, run_id=None,
         execute=None, deliver=None):
    from .dashboard import registry
    from .host_runtime import refresh

    refresh(journal, activity, run_id=run_id)
    config = journal.config()
    previous = read(journal.path / "status.json", {})
    _, state = journal.store.replay()
    require(state["project"] is not None, "Workspace is incomplete")
    now = utc_now()
    parallel.observe_stalls(journal, now)
    if deliver is None:
        notifications.flush_one(journal, now=now)
    else:
        deliver(now)
    report = monitor(state, now, config["stale_after_seconds"])
    report["workstreams"] = registry(journal.store.root)
    evaluated = evaluate_tick(report, now=now, config={**config, "mode": mode, "interval_seconds": interval},
                              checkpoint=previous.get("checkpoint"))
    service = evaluated["status"]
    if mode == "execute":
        available, reason = execute() if execute is not None else execute_cycle(journal, adapter)
        service.update(execution_available=available, execution_reason=reason)
    else:
        service["execution_available"] = False
        service["execution_reason"] = "monitor_only"
    if fleet:
        from .projects import monitor_enrollments
        service["fleet"] = monitor_enrollments(journal.store.root, interval)
    replace(journal.path / "status.json", {"service": service, "checkpoint": evaluated["checkpoint"]})
    return snapshot(journal.store.root)


def supervise(root, args):
    if args.action == "status":
        return snapshot(root)
    interval = validate_interval(args.interval)
    journal = ServiceJournal(root)
    fleet = getattr(args, "fleet", False)
    require(not fleet or args.mode == "monitor", "Fleet service is monitor-only")
    journal.prepare()
    with journal.runner():
        mark_uncertain(journal)
        if args.action == "tick":
            return tick(journal, args.mode, interval, fleet=fleet)
        stop = Event()

        def request_stop(*_):
            stop.set()

        previous = {name: signal.signal(name, request_stop) for name in (signal.SIGINT, signal.SIGTERM)}
        try:
            from .activity_source import ActivitySession
            from .host_activity import running

            with (running(journal) as run_id, ActivitySession() as activity,
                  ThreadPoolExecutor(1) as executor, ThreadPoolExecutor(1) as delivery_executor):
                execution = None
                delivery = None

                def schedule_delivery(now):
                    nonlocal delivery
                    if delivery is None or delivery.done():
                        if not stop.is_set():
                            delivery = delivery_executor.submit(notifications.flush_one, journal, now=now)

                def schedule_execution():
                    nonlocal execution
                    if execution is not None and not execution.done():
                        return False, "execution_cycle_in_progress"
                    previous_result = execution.result() if execution is not None else (False, "execution_cycle_started")
                    if not stop.is_set():
                        execution = executor.submit(execute_cycle, journal, stop=stop)
                    return previous_result

                run_loop(lambda: tick(journal, args.mode, interval, fleet=fleet, activity=activity,
                                      run_id=run_id, execute=schedule_execution, deliver=schedule_delivery),
                         stop=stop, interval_seconds=interval)
                if execution is not None:
                    execution.result()
        finally:
            for name, handler in previous.items():
                signal.signal(name, handler)
        result = read(journal.path / "status.json", {})
        if result.get("service"):
            result["service"]["status"] = "stopped"
            replace(journal.path / "status.json", result)
        return snapshot(root)


def handle(root, action, payload):
    return parallel.handle(root, action, payload)
