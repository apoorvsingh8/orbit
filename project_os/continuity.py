"""Validate and route an explicitly approved portable workflow checkpoint."""

from .model import identifier, require
from .service_store import timestamp


SHARE = "workflow-checkpoint-v1"
COMPLEXITY = {"low", "medium", "high"}
QUOTA_BLOCKS = {"quota_exhausted", "reserved_headroom", "insufficient_capacity"}


def validate(value, primaries, validate_route):
    require(isinstance(value, dict) and value.keys() == {"share", "fallbacks"} and value["share"] == SHARE,
            "A fallback needs explicit consent to a portable workflow checkpoint")
    fallbacks = value["fallbacks"]
    require(isinstance(fallbacks, list) and 1 <= len(fallbacks) <= len(primaries),
            "Choose an exact worker fallback")
    seen = set()
    for entry in fallbacks:
        required = {"from", "from_account", "account", "route"}
        estimates = {"from_estimated_percent", "estimated_percent"}
        require(isinstance(entry, dict) and required <= entry.keys() <= required | estimates | {"complexity", "switch_before_exhaustion"},
                "Invalid continuity route binding")
        for field in ("from", "from_account", "account"):
            identifier(entry[field])
        for field in estimates & entry.keys():
            estimate = entry[field]
            require(type(estimate) in (int, float) and 0 < estimate <= 100,
                    "Estimated quota percentage must be greater than zero and at most 100")
        require(entry.get("complexity", "high") in COMPLEXITY, "Invalid continuity workload complexity")
        require(type(entry.get("switch_before_exhaustion", False)) is bool,
                "Near-limit switching requires an explicit boolean approval")
        primary = primaries.get(entry["from"])
        require(primary is not None and entry["from"] not in seen, "Unknown or repeated primary worker")
        fallback = validate_route(entry["route"])
        require(fallback["worker"] != primary["worker"] and fallback["provider"] != primary["provider"],
                "Continuity requires a distinct registered worker on the other provider")
        require(set(primary.get("roles", [])) <= set(fallback.get("roles", [])),
                "Continuity route does not cover the approved worker roles")
        seen.add(entry["from"])
    return value


def binding(policy, primary):
    return next((item for item in policy.get("continuity", {}).get("fallbacks", [])
                 if item["from"] == primary["worker"]), None)


def identity(route):
    return {key: route[key] for key in ("provider", "model", "worker")}


def _reset(value):
    if not isinstance(value, str):
        return None
    try:
        timestamp(value)
    except ValueError:
        return None
    return value


def quota_status(root, route, account, purpose, complexity, estimated_percent):
    from .subscriptions import route_status

    result = route_status(root, route["provider"], route["model"], account=account, purpose=purpose,
                          complexity=complexity, estimated_percent=estimated_percent)
    require(all(result.get(key) == route[key] for key in ("provider", "model")),
            "Quota status did not identify the inspected route")
    if result["status"] in QUOTA_BLOCKS | {"available"} and (
            result.get("source") != "provider" or result.get("included_status") != "included_only"):
        return {**result, "status": "paid_or_unverified"}
    return result


def switch_allowed(entry, status):
    return status == "quota_exhausted" or bool(entry.get("switch_before_exhaustion") and status in QUOTA_BLOCKS)


def assess(root, primary, entry, *, is_planner, busy):
    purpose = "orchestrator" if is_planner else "worker"
    complexity = entry.get("complexity", "high")
    current = quota_status(root, primary, entry["from_account"], purpose, complexity, entry.get("from_estimated_percent"))
    if current["status"] == "available":
        if primary["worker"] not in busy:
            return primary, None
        return None, {"reason": "primary_busy", "primary": identity(primary)}
    reason = current["status"]
    wait = {"reason": "quota_wait" if reason in QUOTA_BLOCKS else "quota_unverified",
            "quota_status": reason, "primary": identity(primary), "reset_at": _reset(current.get("reset_at"))}
    if switch_allowed(entry, reason):
        fallback = entry["route"]
        other = quota_status(root, fallback, entry["account"], purpose, complexity, entry.get("estimated_percent"))
        if other["status"] == "available" and fallback["worker"] not in busy:
            return fallback, {"reason": reason, "primary": identity(primary), "alternate": identity(fallback),
                              "reset_at": wait["reset_at"], "observed_at": _reset(other.get("observed_at"))}
    return None, wait

def refresh_waiting(root, primary, entry, *, is_planner):
    """Read or refresh only the exact bound accounts under the existing opt-in."""
    from .subscriptions import refresh_if_due

    purpose = "orchestrator" if is_planner else "worker"
    report = refresh_if_due(root, primary["provider"], account=entry["from_account"])
    if report["status"] in {"disabled", "ineligible", "account_unknown"}:
        return
    current = quota_status(root, primary, entry["from_account"], purpose,
                           entry.get("complexity", "high"), entry.get("from_estimated_percent"))
    if switch_allowed(entry, current["status"]):
        refresh_if_due(root, entry["route"]["provider"], account=entry["account"])
