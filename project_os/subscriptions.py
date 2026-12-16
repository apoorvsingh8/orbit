"""Workspace subscription observations and read-only routing advice."""

from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from math import floor, isfinite
import re

from .model import require, utc_now
from .portability import file_lock, sync_directory
from .providers import CLAUDE_SUBSCRIPTION, CODEX_SUBSCRIPTION, SUBSCRIPTION_PROVIDERS
from .service_store import ServiceJournal, read, replace, safe_path, timestamp
from .store import Store, encode, file_hash


DEFAULT_POLICY = {"freshness_seconds": 900, "reserved_percent": 10, "unknown": "hold",
                  "auto_refresh": False, "refresh_interval_seconds": 300}
COMPLEXITY = {"low": 0, "medium": 1, "high": 2}
PURPOSES = ("worker", "orchestrator")
MAX_HISTORY = 256
OPAQUE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,149}\Z")
SOURCES = {CODEX_SUBSCRIPTION: "codex_app_server", CLAUDE_SUBSCRIPTION: "claude_code_usage"}
ELIGIBLE_PLANS = {CODEX_SUBSCRIPTION: {"plus", "pro", "prolite"}, CLAUDE_SUBSCRIPTION: {"pro", "max"}}


def _fields(value, required=(), optional=()):
    require(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
            "Invalid subscription fields")


def _id(value, label="account"):
    require(isinstance(value, str) and OPAQUE_ID.fullmatch(value) and ".." not in value,
            f"Invalid subscription {label} ID")
    return value


def _provider(value):
    require(isinstance(value, str) and value in SUBSCRIPTION_PROVIDERS, "Unsupported subscription provider")
    return value


def _model(value):
    require(isinstance(value, str) and MODEL_ID.fullmatch(value) and ".." not in value,
            "Invalid subscription model ID")
    return value


def _percent(value, *, estimate=False):
    require(type(value) in (int, float) and 0 <= value <= 100 and isfinite(value)
            and (not estimate or value > 0), "Invalid subscription percentage")
    return float(value)


def _utc(value):
    return _utc_text(timestamp(value))


def _utc_text(value):
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _digest(value):
    return sha256(encode(value).encode("utf-8")).hexdigest()


def _policy(data):
    _fields(data, (), DEFAULT_POLICY)
    require(bool(data), "Provide subscription policy fields")
    if "freshness_seconds" in data:
        seconds = data["freshness_seconds"]
        require(type(seconds) is int and 60 <= seconds <= 86400, "Freshness must be 60 to 86400 seconds")
    if "reserved_percent" in data:
        _percent(data["reserved_percent"])
    if "unknown" in data:
        require(data["unknown"] in ("hold", "allow_pinned"), "Invalid policy for unknown quotas")
    if "auto_refresh" in data:
        require(type(data["auto_refresh"]) is bool, "Expected a boolean auto refresh setting")
    if "refresh_interval_seconds" in data:
        interval = data["refresh_interval_seconds"]
        require(type(interval) is int and 60 <= interval <= 3600, "Refresh interval must be 60 to 3600 seconds")
    return dict(data)


def _storage(root):
    store = Store(root)
    store.prepare(creating=False)
    marker = safe_path(store.events / "000000000001.json")
    path = safe_path(store.directory / "subscriptions.json")
    return path, file_hash(marker)


def _state(path, binding):
    initial = {"version": 1, "workspace": binding, "policy": DEFAULT_POLICY.copy(), "providers": {}, "refreshes": {}}
    result = read(path, initial)
    _fields(result, initial)
    require(type(result["version"]) is int and result["version"] == 1 and result["workspace"] == binding
            and isinstance(result["providers"], dict) and isinstance(result["refreshes"], dict),
            "Subscription evidence belongs to a different workspace")
    _policy(result["policy"])
    return result


def _update(root, operation):
    path, binding = _storage(root)
    with file_lock(path.with_suffix(".lock")):
        state = _state(path, binding)
        before = _digest(state)
        result = operation(state)
        if _digest(state) != before:
            replace(path, state)
            sync_directory(path.parent)
        return result


def _records(state, provider, *, create=False):
    blank = {"accounts": {}, "aliases": {}}
    return state["providers"].setdefault(provider, blank) if create else state["providers"].get(provider, blank)


def _account(records, account, *, create=False):
    key = records["aliases"].get(account, account)
    if create and key not in records["accounts"]:
        require(len(records["accounts"]) < 32, "Too many subscription accounts for this provider")
        records["accounts"][key] = {}
    return key, records["accounts"].get(key, {})


def _snapshot_windows(items):
    require(isinstance(items, list) and len(items) <= 12, "Expected up to 12 subscription windows")
    windows = {}
    for item in items:
        _fields(item, ("id",), ("remaining_percent", "reset_at", "window_seconds"))
        name = _id(item["id"], "window")
        require(name not in windows, "Duplicate subscription window")
        remaining = item.get("remaining_percent")
        reset = item.get("reset_at")
        duration = item.get("window_seconds")
        require(duration is None or (type(duration) is int and 60 <= duration <= 90 * 86400),
                "Invalid subscription window duration")
        windows[name] = {"id": name, "remaining_percent": None if remaining is None else _percent(remaining),
                         "reset_at": None if reset is None else _utc(reset), "window_seconds": duration}
    return [windows[key] for key in sorted(windows)]


def _trim(snapshots):
    ordered = sorted(snapshots, key=lambda key: (snapshots[key]["at"], key), reverse=True)
    return {key: snapshots[key] for key in ordered[:MAX_HISTORY]}


def _record(root, provider, account, observed_at, windows, *, host, source, included_only=None, details=None):
    provider, account = _provider(provider), _id(account)
    if host is not None:
        _id(host, "host alias")
    checked = _utc(utc_now())
    observed = _utc(observed_at) if observed_at is not None else None
    require(observed is not None or (source == "provider" and not windows and included_only is None),
            "Subscription observations require a timestamp")
    require(observed is None or timestamp(observed) <= timestamp(checked), "Subscription observation is in the future")
    require(included_only is None or type(included_only) is bool, "Invalid included-only evidence")
    record = {"at": observed or checked, "observed_at": observed, "source": source,
              "windows": _snapshot_windows(windows), "included_only": included_only, "details": details or {}}
    identity = _digest(record)

    def apply(state):
        records = _records(state, provider, create=True)
        key, snapshots = _account(records, account, create=True)
        existing = snapshots.get(identity)
        hosts = sorted(set(existing["hosts"] if existing else ()) | ({host} if host else set()))
        require(len(hosts) <= 32, "Too many host aliases for one subscription observation")
        snapshots[identity] = {**record, "hosts": hosts}
        records["accounts"][key] = _trim(snapshots)
        return {"provider": provider, "account": key, "duplicate": existing is not None,
                "observation": _public_snapshot(snapshots[identity])}

    return _update(root, apply)


def record_provider_snapshot(root, *, provider, account, observed_at, windows, host=None, included_only=None):
    """Persist normalized evidence from a trusted provider adapter."""
    return _record(root, provider, account, observed_at, windows, host=host, source="provider",
                   included_only=included_only)


def _alias(root, payload):
    _fields(payload, ("provider", "account", "alias"))
    provider = _provider(payload["provider"])
    account, alias = _id(payload["account"]), _id(payload["alias"], "alias")

    def apply(state):
        records = _records(state, provider, create=True)
        key, snapshots = _account(records, account, create=True)
        aliases, accounts = records["aliases"], records["accounts"]
        require(alias != key and (len(aliases) < 128 or aliases.get(alias) == key),
                "Invalid or excessive subscription aliases")
        require(aliases.get(alias, key) == key, "Alias is already bound to a different account")
        previous = accounts.pop(alias, {})
        for identity, observation in previous.items():
            if identity in snapshots:
                row = snapshots[identity]
                hosts = sorted(set(row["hosts"]) | set(observation["hosts"]))
                require(len(hosts) <= 32, "Too many host aliases for one subscription observation")
                row["hosts"] = hosts
            else:
                snapshots[identity] = observation
        for label, target in tuple(aliases.items()):
            if target == alias:
                aliases[label] = key
        aliases[alias] = key
        accounts[key] = _trim(snapshots)
        return {"provider": provider, "account": key, "aliases": _aliases(records, key)}

    return _update(root, apply)


def _aliases(records, key):
    return sorted(alias for alias, account in records["aliases"].items() if account == key)


def _public_snapshot(row):
    return {key: row[key] for key in ("observed_at", "source", "windows", "included_only", "details", "hosts")}


def _latest(snapshots, source):
    rows = sorted((row for row in snapshots.values() if row["source"] == source),
                  key=lambda row: row["at"], reverse=True)
    if not rows:
        return None
    latest = rows[0]
    for row in rows[1:]:
        if row["at"] != latest["at"]:
            break
        if (row["windows"], row["included_only"]) != (latest["windows"], latest["included_only"]):
            return dict(latest, windows=[], included_only=None, details={"reason": "conflicting_observations"})
    return latest


def _window_views(snapshot, policy, now):
    if snapshot is None:
        return []
    observed = snapshot["observed_at"]
    fresh = observed is not None and timestamp(observed) <= now < timestamp(observed) + timedelta(
        seconds=policy["freshness_seconds"],
    )
    views = []
    for item in snapshot["windows"]:
        reset, remaining = item["reset_at"], item["remaining_percent"]
        if not fresh or (reset is not None and timestamp(reset) <= now):
            status = "stale"
        else:
            status = "unknown" if remaining is None else "fresh"
        views.append({**item, "status": status, "source": snapshot["source"], "observed_at": observed,
                      "used_percent": None if remaining is None else round(100 - remaining, 8)})
    return views


def _has_fresh(snapshot, policy, now):
    return any(window["status"] == "fresh" for window in _window_views(snapshot, policy, now))


def _display_snapshot(snapshots, policy, now):
    provider = _latest(snapshots, "provider")
    manual = _latest(snapshots, "manual")
    if _has_fresh(provider, policy, now):
        return provider
    if _has_fresh(manual, policy, now):
        return manual
    return max((row for row in (provider, manual) if row is not None),
               key=lambda row: row["at"], default=None)


def _display_status(windows):
    statuses = {window["status"] for window in windows}
    if statuses == {"fresh"}:
        return "fresh"
    if "fresh" in statuses:
        return "partial"
    return "stale" if "stale" in statuses else "unknown"


def _list(state, now):
    items = []
    for provider, records in sorted(state["providers"].items()):
        for account, snapshots in sorted(records["accounts"].items()):
            display = _display_snapshot(snapshots, state["policy"], now)
            windows = _window_views(display, state["policy"], now)
            provider_row = _latest(snapshots, "provider")
            items.append({"provider": provider, "account": account, "aliases": _aliases(records, account),
                          "status": _display_status(windows), "windows": windows,
                          "latest_observed_at": display["observed_at"] if display else None,
                          "source": display["source"] if display else None,
                          "provider_evidence": _public_snapshot(provider_row) if provider_row else None})
    return {"items": items, "policy": dict(state["policy"])}


def _history(state, payload):
    _fields(payload, ("provider", "account"), ("limit",))
    provider = _provider(payload["provider"])
    account = _id(payload["account"])
    limit = payload.get("limit", 30)
    require(type(limit) is int and 1 <= limit <= MAX_HISTORY, "Invalid subscription history limit")
    key, snapshots = _account(_records(state, provider), account)
    ordered = sorted(snapshots.values(), key=lambda row: row["at"], reverse=True)
    return {"provider": provider, "account": key, "items": [_public_snapshot(row) for row in ordered[:limit]]}


def _refresh(root, payload):
    _fields(payload, ("provider", "account", "enabled"), ("host",))
    provider, account = _provider(payload["provider"]), _id(payload["account"])
    host = payload.get("host")
    if host is not None:
        _id(host, "host alias")
    require(payload["enabled"] is True, "Explicitly enable the subscription metadata probe")
    _storage(root)
    return _probe_and_record(root, provider, account, host=host)


def _probe_and_record(root, provider, account, *, host=None, timeout_seconds=35):

    from .provider_usage import probe_subscriptions

    report = probe_subscriptions(provider, enabled=True, timeout_seconds=timeout_seconds)
    required = ("provider", "source", "observed_at", "status", "reason", "plan", "windows",
                "credits_available", "paid_usage_enabled")
    _fields(report, required, ("credits_unlimited",))
    require(report["provider"] == provider and report["source"] == SOURCES[provider]
            and report["status"] in ("disabled", "observed", "partial", "unknown"), "Invalid quota probe result")
    for value in (report["reason"], report["plan"]):
        if value is not None:
            _id(value, "probe metadata")
    credits, paid = report["credits_available"], report["paid_usage_enabled"]
    unlimited = report.get("credits_unlimited")
    require(all(value is None or type(value) is bool for value in (credits, unlimited, paid)),
            "Invalid payment metadata")
    included = _included_evidence(provider, report, unlimited)
    require(isinstance(report["windows"], list) and len(report["windows"]) <= 12, "Invalid quota windows")
    windows = []
    for row in report["windows"]:
        _fields(row, ("id", "used_percent", "duration_minutes", "resets_at"))
        used, duration = row["used_percent"], row["duration_minutes"]
        require(duration is None or (type(duration) is int and 1 <= duration <= 90 * 1440),
                "Invalid quota window duration")
        windows.append({"id": row["id"], "remaining_percent": None if used is None else round(100 - _percent(used), 8),
                        "reset_at": row["resets_at"], "window_seconds": None if duration is None else 60 * duration})
    details = {key: report[key] for key in ("source", "status", "reason", "plan",
                                            "credits_available", "paid_usage_enabled")}
    details["credits_unlimited"] = unlimited
    return _record(root, provider, account, report["observed_at"], windows, host=host, source="provider",
                   included_only=included, details=details)


def _included_evidence(provider, report, unlimited):
    if report["observed_at"] is None:
        return None
    credits, paid = report["credits_available"], report["paid_usage_enabled"]
    if credits is True or unlimited is True or paid is True:
        return False
    if report["plan"] not in ELIGIBLE_PLANS[provider]:
        return None
    if provider == CODEX_SUBSCRIPTION:
        # The guarded native route uses these credit flags. They do not tell us the billing preference.
        return True if credits is False and unlimited is False else None
    return True if paid is False else None


def _enabled(config, provider):
    return config["allow_subscription"] and (
        provider != CLAUDE_SUBSCRIPTION or config["claude_usage_credits_disabled"]
    )


def _next_observation(snapshot, policy, now):
    if _display_status(_window_views(snapshot, policy, now)) != "fresh":
        return now
    windows = snapshot["windows"]
    if any(row["remaining_percent"] == 0 and row["reset_at"] is None for row in windows):
        return now
    expires = timestamp(snapshot["observed_at"]) + timedelta(seconds=policy["freshness_seconds"])
    return min([expires, *(timestamp(row["reset_at"]) for row in windows if row["reset_at"] is not None)])


def refresh_if_due(root, provider, *, account=None, timeout_seconds=20):
    """Claim a bounded metadata refresh for a locally opted-in account before probing outside the writer lock."""
    provider = _provider(provider)
    if account is not None:
        _id(account)
    require(type(timeout_seconds) is int and 1 <= timeout_seconds <= 35, "Invalid refresh timeout")
    path, binding = _storage(root)
    idle = {"status": "disabled", "account": None, "next_refresh_at": None}
    if not _state(path, binding)["policy"]["auto_refresh"]:
        return idle
    config = ServiceJournal(root).config()

    def claim(state):
        now = timestamp(utc_now())
        policy = state["policy"]
        if not policy["auto_refresh"]:
            return idle
        if not _enabled(config, provider):
            return dict(idle, status="ineligible")
        records = _records(state, provider)
        current = account
        if current is None and len(records["accounts"]) == 1:
            current, = records["accounts"]
        if current is None:
            return dict(idle, status="account_unknown")
        key, snapshots = _account(records, current)
        verified = _latest(snapshots, "provider")
        if verified is None:
            return dict(idle, status="account_unknown")
        status = dict(idle, account=key)
        due = _next_observation(verified, policy, now)
        prior = state["refreshes"].get(provider)
        retry = timestamp(prior["started_at"]) + timedelta(seconds=policy["refresh_interval_seconds"]) if prior else now
        if due > now:
            return dict(status, status="not_due", next_refresh_at=_utc_text(max(due, retry)))
        if retry > now:
            return dict(status, status="throttled", next_refresh_at=_utc_text(retry))
        state["refreshes"][provider] = {"account": key, "started_at": _utc_text(now)}
        return dict(status, status="claimed", next_refresh_at=_utc_text(
            now + timedelta(seconds=policy["refresh_interval_seconds"]),
        ))

    outcome = _update(root, claim)
    if outcome["status"] != "claimed":
        return outcome
    receipt = _probe_and_record(root, provider, outcome["account"], timeout_seconds=timeout_seconds)
    return dict(outcome, status="refreshed", observation=receipt["observation"])


def _decision(config, state, provider, model, account, purpose, estimate, now, *, strict):
    records = _records(state, provider)
    key = account
    if key is None and len(records["accounts"]) == 1:
        key, = records["accounts"]
    if key is not None:
        key, snapshots = _account(records, key)
    else:
        snapshots = {}
    verified = _latest(snapshots, "provider")
    snapshot = verified if strict else _display_snapshot(snapshots, state["policy"], now)
    windows = _window_views(snapshot, state["policy"], now)
    if provider == CLAUDE_SUBSCRIPTION and not re.search(r"(?:^|[-/])sonnet(?:$|[-/])", model.lower()):
        windows = [row for row in windows if row["id"] != "current_week_sonnet"]
    included = None
    if verified is not None and verified["observed_at"] is not None:
        observed = timestamp(verified["observed_at"])
        if observed <= now < observed + timedelta(seconds=state["policy"]["freshness_seconds"]):
            included = verified["included_only"]
    result = {"provider": provider, "model": model, "account": key, "status": "unknown", "reset_at": None,
              "observed_at": snapshot["observed_at"] if snapshot else None,
              "source": snapshot["source"] if snapshot else None,
              "included_status": {None: "unknown", True: "included_only", False: "paid_possible"}[included],
              "remaining_percent": None, "headroom_percent": None, "capacity": None,
              "automatic_eligible": False}

    if not _enabled(config, provider):
        result["status"] = "ineligible"
        return result
    if included is False or (strict and included is None and snapshot is not None and
                             snapshot["observed_at"] is not None and _has_fresh(snapshot, state["policy"], now)):
        result["status"] = "paid_or_unverified"
        return result
    exhausted = [row for row in windows if row["status"] == "fresh" and row["remaining_percent"] == 0]
    if exhausted and (not strict or included is True):
        resets = [row["reset_at"] for row in exhausted]
        result.update(status="quota_exhausted", remaining_percent=0.0, headroom_percent=0.0,
                      capacity=0 if estimate is not None else None,
                      reset_at=max(resets) if all(resets) else None)
        return result
    if not windows or any(row["status"] != "fresh" for row in windows) or (strict and included is not True):
        return result

    remaining = min(row["remaining_percent"] for row in windows)
    reserved = state["policy"]["reserved_percent"] if purpose == "worker" else 0
    headroom = round(max(0, remaining - reserved), 8)
    capacity = floor(Decimal(str(headroom)) / Decimal(str(estimate))) if estimate is not None else None
    if headroom <= 0:
        status = "reserved_headroom"
    elif capacity == 0:
        status = "insufficient_capacity"
    else:
        status = "available"
    result.update(status=status, remaining_percent=remaining, headroom_percent=headroom, capacity=capacity,
                  automatic_eligible=status == "available" and included is True and snapshot["source"] == "provider")
    return result


def _context(root):
    path, binding = _storage(root)
    return ServiceJournal(root).config(), _state(path, binding), timestamp(utc_now())


def route_status(root, provider, model, *, account=None, purpose="worker", complexity="low", estimated_percent=None):
    """Check the exact route against fresh provider evidence without probing or dispatching."""
    provider, model = _provider(provider), _model(model)
    if account is not None:
        _id(account)
    require(purpose in PURPOSES and isinstance(complexity, str) and complexity in COMPLEXITY,
            "Invalid subscription routing purpose or complexity")
    estimate = None if estimated_percent is None else _percent(estimated_percent, estimate=True)
    config, state, now = _context(root)
    return _decision(config, state, provider, model, account, purpose, estimate, now, strict=True)


def advise(root, candidates, *, complexity, purpose="worker"):
    """Rank supplied eligible routes by capability, evidence and budget headroom."""
    require(isinstance(complexity, str) and complexity in COMPLEXITY and purpose in PURPOSES,
            "Invalid subscription routing complexity or purpose")
    require(isinstance(candidates, list) and 1 <= len(candidates) <= 32, "Expected up to 32 candidate routes")
    config, state, now = _context(root)
    items = []
    for candidate in candidates:
        _fields(candidate, ("provider", "model", "account", "complexity"), ("estimated_percent", "pinned"))
        provider, model = _provider(candidate["provider"]), _model(candidate["model"])
        account = _id(candidate["account"])
        level, estimate = candidate["complexity"], candidate.get("estimated_percent")
        pinned = candidate.get("pinned", False)
        require(isinstance(level, str) and level in COMPLEXITY and type(pinned) is bool, "Invalid candidate capacity")
        estimate = None if estimate is None else _percent(estimate, estimate=True)
        row = _decision(config, state, provider, model, account, purpose, estimate, now, strict=False)
        if COMPLEXITY[level] < COMPLEXITY[complexity]:
            row.update(status="ineligible", automatic_eligible=False)
        row.update(complexity=level, estimated_percent=estimate, pinned=pinned)
        items.append(row)
    available = [row for row in items if row["status"] == "available"]
    selected = min(available, key=lambda row: (
        not row["automatic_eligible"], COMPLEXITY[row["complexity"]],
        row["capacity"] is None, -(row["capacity"] or 0), -row["headroom_percent"],
        row["provider"], row["model"], row["account"],
    ), default=None)
    if selected is not None:
        return {"status": "available", "selected": selected, "items": items}
    if len(items) == 1 and items[0]["pinned"] and items[0]["status"] == "unknown" and (
        state["policy"]["unknown"] == "allow_pinned"
    ):
        return {"status": "pinned_unknown", "selected": items[0], "items": items}
    return {"status": "waiting", "selected": None, "items": items}


def handle(root, action, payload):
    """Source-mapped workspace command handlers. Reads never refresh a provider."""
    if action == "subscriptions.observe":
        _fields(payload, ("provider", "account", "observed_at", "windows"), ("host",))
        return _record(root, payload["provider"], payload["account"], payload["observed_at"], payload["windows"],
                       host=payload.get("host"), source="manual")
    if action == "subscriptions.refresh":
        return _refresh(root, payload)
    if action == "subscriptions.alias":
        return _alias(root, payload)
    if action == "subscriptions.policy":
        policy = _policy(payload)

        def apply(state):
            state["policy"].update(policy)
            return {"policy": dict(state["policy"])}

        return _update(root, apply)
    if action == "subscriptions.route":
        _fields(payload, ("candidates", "complexity"), ("purpose",))
        return advise(root, payload["candidates"], complexity=payload["complexity"],
                      purpose=payload.get("purpose", "worker"))
    if action in ("subscriptions.list", "subscriptions.history"):
        path, binding = _storage(root)
        state = _state(path, binding)
        if action == "subscriptions.history":
            return _history(state, payload)
        _fields(payload)
        return _list(state, timestamp(utc_now()))
    raise ValueError("Unknown subscriptions action")
