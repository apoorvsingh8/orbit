"""Opt-in webhook delivery for Project OS execution and daily metadata."""

from contextlib import closing, contextmanager
from datetime import date, time, timedelta, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import ipaddress
import json
import os
import re
from secrets import token_hex
import sqlite3
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import memory, parallel
from .model import require, utc_now
from .service_store import read, replace, safe_path, timestamp


SCHEMA = 1
KINDS = ("execution", "daily_summary")
STATE_FILE = "notification-delivery.json"
CONFIGURE = "parallel.notifications.configure"


def configuration(journal):
    raw = read(journal.path / "config.json", {})
    return validate_configuration(raw.get("notification_delivery"))


def validate_configuration(supplied):
    if supplied is None:
        return None
    require(isinstance(supplied, dict) and type(supplied.get("enabled")) is bool,
            "Invalid notification delivery configuration")
    if not supplied["enabled"]:
        return None
    keys = {"enabled", "endpoint", "start_at", "kinds", "timezone", "bearer_env", "max_attempts"}
    require(set(supplied) <= keys and {"endpoint", "start_at", "kinds"} <= supplied.keys(),
            "Invalid notification delivery configuration")
    endpoint = supplied["endpoint"]
    require(isinstance(endpoint, str) and len(endpoint) <= 1024
            and all(32 < ord(char) < 127 for char in endpoint), "Invalid notification endpoint")
    url = urlsplit(endpoint)
    require(url.hostname and url.username is None and url.password is None and not url.query
            and not url.fragment and url.path.startswith("/") and "\\" not in endpoint,
            "Invalid notification endpoint")
    loopback = False
    try:
        loopback = ipaddress.ip_address(url.hostname).is_loopback
    except ValueError:
        pass
    require(url.scheme == "https" or (url.scheme == "http" and loopback),
            "An HTTPS notification endpoint is required")
    require(url.port is None or url.port > 0, "Invalid notification endpoint port")
    kinds = supplied["kinds"]
    require(isinstance(kinds, list) and kinds and all(kind in KINDS for kind in kinds)
            and len(set(kinds)) == len(kinds), "Invalid notification event kinds")
    zone_name = supplied.get("timezone", "UTC")
    require(isinstance(zone_name, str), "Invalid notification timezone")
    try:
        zone = timezone.utc if zone_name == "UTC" else ZoneInfo(zone_name)
    except ZoneInfoNotFoundError:
        raise ValueError("Invalid notification timezone") from None
    bearer = supplied.get("bearer_env")
    require(bearer is None or (url.scheme == "https" and isinstance(bearer, str)
            and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", bearer)), "Invalid bearer environment reference")
    maximum = supplied.get("max_attempts", 5)
    require(type(maximum) is int and 1 <= maximum <= 12, "Invalid notification retry limit")
    return {"url": url, "destination": sha256(endpoint.encode()).hexdigest(),
            "start_at": timestamp(supplied["start_at"]), "kinds": kinds, "zone": zone,
            "bearer_env": bearer, "max_attempts": maximum}


@contextmanager
def delivery_lock(journal, *, timeout):
    path = safe_path(journal.path / "notification-writer.sqlite3")
    for suffix in ("-journal", "-wal", "-shm"):
        safe_path(path.with_name(path.name + suffix))
    with closing(sqlite3.connect(path, timeout=timeout)) as db:
        db.execute("BEGIN IMMEDIATE")
        yield


def configure(journal, payload):
    """Save a reviewed configuration without attempting an outbound request."""
    require(isinstance(payload, dict) and type(payload.get("enabled")) is bool,
            "Specify an explicit notification delivery setting")
    if not payload["enabled"]:
        require(payload.keys() == {"enabled"}, "Disable only accepts the enabled field")
    validate_configuration(payload)

    def save(_items):
        path = safe_path(journal.path / "config.json")
        current = read(path, {"schema_version": SCHEMA})
        require(isinstance(current, dict) and type(current.get("schema_version")) is int
                and current["schema_version"] == SCHEMA, "Unsupported service configuration")
        replace(path, {**current, "notification_delivery": payload})
        return None

    journal.prepare()
    with delivery_lock(journal, timeout=10):
        journal.update(save)
    return snapshot(journal)


def state_path(journal):
    return safe_path(journal.path / STATE_FILE)


def load(journal):
    value = read(state_path(journal), {"schema_version": SCHEMA, "destinations": {}})
    require(value["schema_version"] == SCHEMA, "Unknown notification delivery state")
    return value


def snapshot(journal):
    available = {"state": "disabled", "configurable": CONFIGURE in parallel.ACTIONS,
                 "pending": 0, "delivered": 0, "exhausted": 0,
                 "last_attempt_at": None, "last_success_at": None}
    try:
        config = configuration(journal)
        if config is None:
            return available
        destination = load(journal)["destinations"].get(config["destination"], {})
        attempts = destination.get("attempts", {})
        available.update(state="enabled", pending=sum(row["state"] == "pending" for row in attempts.values()),
                         delivered=sum(row["state"] == "delivered" for row in attempts.values()),
                         exhausted=sum(row["state"] == "exhausted" for row in attempts.values()),
                         last_attempt_at=destination.get("last_attempt_at"),
                         last_success_at=destination.get("last_success_at"))
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        available["state"] = "configuration_unavailable"
    return available


def daily_metadata(journal, day, zone):
    summary = parallel.summary(journal, {"date": day.isoformat(), "timezone": str(zone)})
    try:
        visible = memory.handle(journal.store.root, "memory.list", {})
    except (KeyError, OSError, TypeError, ValueError):
        summary["current_decisions"] = {"available": False}
    else:
        rows = [item for item in visible["records"] if item["kind"] == "decision"]
        summary["current_decisions"] = {"available": True, "truncated": bool(visible["truncated"]),
                                        "active": sum(item["status"] == "active" for item in rows),
                                        "proposed": sum(item["status"] == "proposed" for item in rows)}
    return summary


def payloads(journal, config, destination, project, now):
    if "daily_summary" in config["kinds"]:
        zone = config["zone"]
        local_start = config["start_at"].astimezone(zone)
        first = local_start.date() + timedelta(days=int(local_start.time() != time.min))
        yesterday = now.astimezone(zone).date() - timedelta(days=1)
        latest = destination.get("summary_days", {}).get(str(zone))
        day = max(first, date.fromisoformat(latest) + timedelta(days=1)) if latest else first
        if day <= yesterday:
            key = f"daily:{zone}:{day.isoformat()}"
            yield key, "daily_summary", daily_metadata(journal, day, zone)

    if "execution" in config["kinds"]:
        for event in parallel.notifications(journal):
            if config["start_at"] <= timestamp(event["at"]) <= now:
                # Project only durable orchestration fields. Unknown additions stay local.
                data = {name: event[name] for name in ("plan_id", "job", "status", "at", "sequence") if name in event}
                yield f"execution:{event['id']}", "execution", data

def request(config, key, document):
    url = config["url"]
    headers = {"Content-Type": "application/json", "Idempotency-Key": key}
    bearer_env = config["bearer_env"]
    if bearer_env is not None:
        token = os.environ.get(bearer_env)
        require(token is not None and re.fullmatch(r"[^\s\x00-\x1f\x7f]+", token) is not None,
                "Notification bearer is unavailable")
        headers["Authorization"] = "Bearer " + token
    connection_class = HTTPSConnection if url.scheme == "https" else HTTPConnection
    with closing(connection_class(url.hostname, port=url.port, timeout=4)) as connection:
        body = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        connection.request("POST", url.path, body=body.encode("utf-8"), headers=headers)
        return 200 <= connection.getresponse().status < 300


def flush_one(journal, *, now=None, send=request):
    """Attempt one delivery. Persist the exact body and ID before any network use."""
    now = utc_now() if now is None else now
    current = timestamp(now)
    try:
        config = configuration(journal)
        if config is None or current < config["start_at"]:
            return snapshot(journal)
        with delivery_lock(journal, timeout=0):
            # A configuration command can win the lock after the initial read.
            config = configuration(journal)
            if config is None or current < config["start_at"]:
                return snapshot(journal)
            state = load(journal)
            project = journal.store.replay()[1]["project"]["id"]
            state.setdefault("workspace", token_hex(16))
            dest = state["destinations"].setdefault(config["destination"], {"attempts": {}})
            deliver(journal, config, state, dest, project, now, current, send)
    except (AttributeError, KeyError, OSError, TypeError, ValueError, sqlite3.Error):
        # Delivery health is independent of local monitoring and execution.
        pass
    return snapshot(journal)


def deliver(journal, config, state, dest, project, now, current, send):
    attempts = dest["attempts"]
    pending = [row for row in attempts.values() if row["state"] == "pending"]
    row = next((item for item in pending if item["kind"] in config["kinds"]
                and timestamp(item["next_attempt_at"]) <= current), None)
    if row is None:
        events = payloads(journal, config, dest, project, current)
        for identity, kind, data in events:
            key = sha256(json.dumps([state["workspace"], project, config["destination"], identity]).encode()).hexdigest()
            if key not in attempts:
                row = attempts[key] = {"key": key, "kind": kind, "state": "pending", "attempts": 0,
                                       "body": {"schema_version": SCHEMA, "project_id": project, "id": key,
                                                "kind": kind, "data": data}}
                if kind == "daily_summary":
                    dest.setdefault("summary_days", {})[data["timezone"]] = data["date"]
                break
    if row is None:
        return
    if row["attempts"] >= config["max_attempts"]:
        row["state"] = "exhausted"
        row.pop("body")
        replace(state_path(journal), state)
        return
    row["attempts"] += 1
    dest["last_attempt_at"] = now
    delay = min(3600, 30 * 2 ** min(row["attempts"] - 1, 7))
    row["next_attempt_at"] = (current + timedelta(seconds=delay)).isoformat().replace("+00:00", "Z")
    replace(state_path(journal), state)
    try:
        acknowledged = send(config, row["key"], row["body"]) is True
    except (HTTPException, OSError, UnicodeError, ValueError):
        acknowledged = False
    if acknowledged:
        row["state"] = "delivered"
        dest["last_success_at"] = now
    elif row["attempts"] >= config["max_attempts"]:
        row["state"] = "exhausted"
    if row["state"] != "pending":
        # Keep the idempotency receipt and discard the delivered body.
        row.pop("body")
    replace(state_path(journal), state)
