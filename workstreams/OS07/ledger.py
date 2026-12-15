"""Pure v0.2 budget transitions for the service's canonical journal."""

from dataclasses import asdict, fields
import hashlib
import json
import re

from project_os.providers import CLAUDE_SUBSCRIPTION, EXECUTION_PROVIDERS, SUBSCRIPTION_PROVIDERS

from .policy import Resources, _utc, resource_shortfalls


ZERO = Resources(0, 0, 0, 0)
PROVIDERS = EXECUTION_PROVIDERS
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,149}")
SPEC_FIELDS = frozenset({
    "schema_version", "id", "task", "claim", "instruction", "provider",
    "model", "timeout_seconds", "estimate",
})
DIMENSIONS = tuple(field.name for field in fields(Resources))


class LedgerRejected(ValueError):
    def __init__(self, reason: str, dimensions: tuple[str, ...] = ()):
        self.reason = reason
        self.dimensions = dimensions
        super().__init__(reason if not dimensions else f"{reason} ({', '.join(dimensions)})")


def new_ledger() -> dict:
    return {}


def _id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", value))


def worker_provider(provider: str) -> str:
    """Return the registered agent provider required by a queue backend."""
    if provider == CLAUDE_SUBSCRIPTION:
        return "claude"
    if isinstance(provider, str) and provider in PROVIDERS:
        return "codex"
    raise LedgerRejected("unsupported_worker_provider")


def _model_name(value, provider):
    return (
        isinstance(value, str)
        and MODEL_NAME.fullmatch(value) is not None
        and ".." not in value
        and not (provider == "ollama" and "cloud" in value.lower())
    )


def _resources(value) -> Resources:
    if isinstance(value, Resources):
        return value
    try:
        return Resources(**value)
    except (TypeError, ValueError):
        raise LedgerRejected("invalid_resources") from None


def _sum(records, *, include_slots=True):
    totals = [sum(getattr(record, key) for record in records) for key in DIMENSIONS]
    if not include_slots:
        totals[-1] = 0
    return Resources(*totals)


def budget_totals(ledger: dict) -> tuple[Resources, Resources]:
    """Return actual settled usage and estimates for all unresolved runs."""
    settled = []
    pending = []
    for record in ledger.values():
        if record["actual"] is None:
            pending.append(_resources(record["estimate"]))
        else:
            settled.append(_resources(record["actual"]))
    return _sum(settled, include_slots=False), _sum(pending)


def committed_totals(ledger: dict) -> Resources:
    return _sum(budget_totals(ledger))


def check_capacity(limits: Resources, committed: Resources, estimate: Resources) -> None:
    exceeded = resource_shortfalls(_resources(limits), _resources(committed), _resources(estimate))
    if exceeded:
        raise LedgerRejected("resource_limit_exceeded", exceeded)


def reserve(ledger: dict, limits: Resources, reservation_id: str, estimate: Resources) -> dict:
    """Return a proposed snapshot. Commit it with the intent under one writer lock."""
    if not _id(reservation_id):
        raise LedgerRejected("invalid_reservation_id")
    if reservation_id in ledger:
        raise LedgerRejected("reservation_replayed")
    estimate = _resources(estimate)
    if estimate.slots < 1:
        raise LedgerRejected("execution_slot_required")
    check_capacity(limits, committed_totals(ledger), estimate)
    return {
        **ledger,
        reservation_id: {"estimate": asdict(estimate), "actual": None},
    }


def settle(ledger: dict, reservation_id: str, actual: Resources) -> dict:
    """Apply verified actuals. An exact retry is a no-op."""
    record = ledger.get(reservation_id)
    if record is None:
        raise LedgerRejected("unknown_reservation")
    actual = _resources(actual)
    prior = record["actual"]
    if prior is not None:
        if _resources(prior) == actual:
            return ledger
        raise LedgerRejected("settlement_conflict")
    # An overage is an accounting fact and must survive replay.
    return {**ledger, reservation_id: {**record, "actual": asdict(actual)}}


def spec_digest(spec: dict) -> str:
    """Canonical SHA-256 over the complete queue spec including the resource estimate."""
    payload = json.dumps(
        spec, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False,
    ) + "\n"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def admit(
    ledger: dict,
    limits: Resources,
    *,
    mode: str,
    spec: dict,
    approved_digest: str,
    approval_expires: str,
    now: str,
    task: dict,
    verified_backend: tuple[str, str] | None,
    run_id: str,
    allow_subscription: bool = False,
) -> dict:
    """Validate and reserve one approved dispatch against current locked state."""
    if mode != "execute":
        raise LedgerRejected("execution_mode_required")
    if not isinstance(spec, dict) or set(spec) != SPEC_FIELDS:
        raise LedgerRejected("invalid_queue_spec")
    if (
        type(spec["schema_version"]) is not int
        or spec["schema_version"] != 1
        or not all(_id(spec[key]) for key in ("id", "task", "claim"))
        or not isinstance(spec["provider"], str)
        or not _model_name(spec["model"], spec["provider"])
        or not isinstance(spec["instruction"], str)
        or not 1 <= len(spec["instruction"].strip()) <= 8000
        or type(spec["timeout_seconds"]) is not int
        or not 1 <= spec["timeout_seconds"] <= 600
        or not isinstance(spec["estimate"], dict)
    ):
        raise LedgerRejected("invalid_queue_spec")
    if not _id(run_id):
        raise LedgerRejected("invalid_run_id")

    estimate = _resources(spec["estimate"])
    provider = spec["provider"]
    if provider in SUBSCRIPTION_PROVIDERS and allow_subscription is not True:
        raise LedgerRejected("subscription_disabled")
    if provider not in PROVIDERS or estimate.cost_microusd:
        raise LedgerRejected("zero_cost_provider_required")
    if verified_backend != (provider, spec["model"]):
        raise LedgerRejected("backend_unverified")
    if estimate.slots != 1 or estimate.tokens == 0:
        raise LedgerRejected("positive_tokens_and_one_slot_required")
    if estimate.wall_seconds < spec["timeout_seconds"]:
        raise LedgerRejected("runtime_estimate_below_timeout")

    assignment = task.get("assignment")
    if (
        task.get("id") != spec["task"]
        or task.get("status") != "assigned"
        or not isinstance(assignment, dict)
        or assignment.get("claim") != spec["claim"]
    ):
        raise LedgerRejected("active_claim_mismatch")
    if task.get("scopes") != []:
        raise LedgerRejected("read_only_claim_required")

    try:
        expires, current = _utc(approval_expires), _utc(now)
        digest = spec_digest(spec)
    except (TypeError, ValueError):
        raise LedgerRejected("invalid_approval_or_spec") from None
    if approved_digest != digest:
        raise LedgerRejected("approval_digest_mismatch")
    if expires <= current:
        raise LedgerRejected("approval_expired")

    for record in ledger.values():
        if record.get("run_id") == run_id or record.get("approval_digest") == digest:
            raise LedgerRejected("dispatch_replayed")
        if (
            record["actual"] is None
            and record.get("task") == spec["task"]
            and record.get("claim") == spec["claim"]
        ):
            raise LedgerRejected("claim_run_unresolved")

    proposed = reserve(ledger, limits, spec["id"], estimate)
    record = proposed[spec["id"]]
    record.update(
        run_id=run_id, task=spec["task"], claim=spec["claim"], approval_digest=digest,
    )
    return proposed


def settle_run(ledger: dict, reservation_id: str, run_id: str, actual: Resources) -> dict:
    """Settle verified completion or verified stop of the exact reserved run."""
    record = ledger.get(reservation_id)
    if record is None or not _id(run_id) or record.get("run_id") != run_id:
        raise LedgerRejected("run_identity_mismatch")
    return settle(ledger, reservation_id, actual)



def ledger_from_queue(items: dict) -> dict:
    """Validate nested reservations from the canonical replayed service queue."""
    ledger = new_ledger()
    seen_runs = set()
    for reservation_id, row in items.items():
        status = row["status"]
        if status in {"queued", "approved"}:
            if "reservation" in row:
                raise LedgerRejected("reservation_without_dispatch")
            continue
        if status not in {"dispatching", "uncertain", "completed", "stopped"}:
            raise LedgerRejected("unknown_queue_status")
        run_id = row.get("run_id")
        if not _id(run_id) or run_id in seen_runs:
            raise LedgerRejected("invalid_or_duplicate_run_id")
        seen_runs.add(run_id)
        spec = row["spec"]
        expected = {
            "run_id": run_id, "task": spec["task"], "claim": spec["claim"],
            "approval_digest": row["digest"], "estimate": asdict(_resources(spec["estimate"])),
        }
        reserved = row.get("reservation")
        if not isinstance(reserved, dict) or any(reserved.get(key) != val for key, val in expected.items()):
            raise LedgerRejected("reservation_binding_mismatch")
        actual = reserved.get("actual")
        if status in {"completed", "stopped"}:
            if actual is None:
                raise LedgerRejected("verified_usage_required")
            actual = asdict(_resources(actual))
        elif actual is not None:
            raise LedgerRejected("settlement_without_verified_outcome")
        if "inputs_sha256" in row or "inputs_sha256" in reserved:
            digest = reserved.get("inputs_sha256")
            if (
                not isinstance(digest, str)
                or re.fullmatch(r"[a-f0-9]{64}", digest) is None
                or row.get("inputs_sha256") != digest
            ):
                raise LedgerRejected("reservation_input_binding_mismatch")
            expected["inputs_sha256"] = digest
        ledger[reservation_id] = {**expected, "actual": actual}
    return ledger
