"""Durable local queue journal and disposable service read model."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from .portability import is_link
from .model import identifier, require, utc_now
from .providers import EXECUTION_PROVIDERS
from .store import Store, encode

KEYS = ("cost_microusd", "tokens", "wall_seconds", "slots")
ZERO = dict.fromkeys(KEYS, 0)


def timestamp(value):
    require(isinstance(value, str) and re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value),
            "Expected UTC timestamp ending in Z")
    return datetime.fromisoformat(value[:-1]).replace(tzinfo=timezone.utc)


def amounts(value):
    require(isinstance(value, dict) and value.keys() == ZERO.keys()
            and all(type(value[key]) is int and value[key] >= 0 for key in KEYS),
            "Expected nonnegative integer cost_microusd, tokens, wall_seconds and slots")
    return dict(value)


def safe_path(path):
    require(not is_link(path), f"Service path cannot be a symlink: {path.name}")
    return path


def read(path, default):
    path = safe_path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def replace(path, value):
    safe_path(path)
    with NamedTemporaryFile(dir=path.parent, prefix=".status-", delete=False,
                            mode="w", encoding="utf-8") as stream:
        source = Path(stream.name)
        try:
            stream.write(encode(value))
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(source, path)
        finally:
            source.unlink(missing_ok=True)


def specification(value):
    keys = {"schema_version", "id", "task", "claim", "instruction",
            "provider", "model", "timeout_seconds", "estimate"}
    require(isinstance(value, dict) and set(value) == keys and type(value["schema_version"]) is int and value["schema_version"] == 1,
            "Invalid queue specification")
    for key in ("id", "task", "claim"):
        identifier(value[key])
    require(isinstance(value["model"], str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,149}", value["model"])
            and ".." not in value["model"], "Invalid model ID")
    require(isinstance(value["provider"], str) and value["provider"] in EXECUTION_PROVIDERS,
            "Unsupported provider")
    require(value["provider"] != "ollama" or "cloud" not in value["model"].lower(),
            "Ollama model must be local")
    require(isinstance(value["instruction"], str) and 0 < len(value["instruction"].strip()) <= 8000
            and "\x00" not in value["instruction"],
            "Instruction must contain 1 to 8000 characters")
    timeout = value["timeout_seconds"]
    require(type(timeout) is int and 1 <= timeout <= 600, "Timeout must be 1 to 600 seconds")
    estimate = amounts(value["estimate"])
    require(estimate["cost_microusd"] == 0 and estimate["slots"] == 1
            and estimate["wall_seconds"] >= timeout and estimate["tokens"] > 0,
            "Estimate requires zero cost, one slot, positive tokens and the full timeout")
    return value


def transition(items, event):
    data = event["data"]
    key, at = data["id"], event["at"]
    kind = event["kind"]
    if kind == "queued":
        require(key not in items, f"Queue item {key!r} already exists")
        items[key] = {**data, "status": "queued", "updated_at": at}
        return
    require(key in items, f"Unknown queue item {key!r}")
    row = items[key]
    if kind == "approved":
        require(row["status"] in {"queued", "approved"}, "Queue item cannot be approved")
        require(row["digest"] == data["digest"], "Approval digest differs from specification")
        require(timestamp(data["expires"]) > timestamp(at), "Approval must expire in the future")
    elif kind == "dispatching":
        require(row["status"] == "approved" and timestamp(row["expires"]) > timestamp(at),
                "Queue approval has expired or was consumed")
    elif kind in {"completed", "stopped", "uncertain"}:
        require(row["status"] in {"dispatching", "uncertain"} and row["run_id"] == data["run_id"],
                "Run does not match the active dispatch")
    else:
        raise ValueError(f"Unknown service event {kind!r}")
    row.update(data, status=kind, updated_at=at)


class ServiceJournal:
    def __init__(self, root):
        self.store = Store(root)
        self.path = safe_path(self.store.directory / "service")
        self.events = safe_path(self.path / "events")

    def prepare(self):
        self.store.prepare(creating=False)
        self.path.mkdir(mode=0o700, exist_ok=True)
        ignore = safe_path(self.path / ".gitignore")
        if not ignore.exists():
            with NamedTemporaryFile(dir=self.path, prefix=".ignore-", delete=False) as staged:
                source = Path(staged.name)
                try:
                    staged.write(b"*\n")
                    staged.flush()
                    os.fsync(staged.fileno())
                    staged.close()
                    try:
                        os.link(source, ignore)
                    except FileExistsError:
                        pass
                finally:
                    source.unlink(missing_ok=True)
        require(ignore.read_bytes() == b"*\n", "Service runtime ignore rule has been changed")
        self.events.mkdir(mode=0o700, exist_ok=True)

    def replay(self):
        items = {}
        sequence = 0
        for path in sorted(self.events.glob("*.json")):
            sequence += 1
            event = read(path, None)
            require(event["schema_version"] == 1 and event["sequence"] == sequence
                    and path.name == f"{sequence:012d}.json", "Invalid service journal sequence")
            transition(items, event)
        return sequence, items

    def update(self, choose):
        self.prepare()
        lock = safe_path(self.path / "writer.sqlite3")
        for sidecar in self.path.glob("writer.sqlite3-*"):
            safe_path(sidecar)
        with closing(sqlite3.connect(lock, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            sequence, items = self.replay()
            change = choose(items)
            if change is None:
                return None
            kind, data = change
            event = {"schema_version": 1, "sequence": sequence + 1, "at": utc_now(),
                     "kind": kind, "data": data}
            transition(items, event)
            Store.write_event(self, sequence + 1, event)
            return items[data["id"]]

    @contextmanager
    def runner(self):
        self.prepare()
        lock = safe_path(self.path / "runner.sqlite3")
        for sidecar in self.path.glob("runner.sqlite3-*"):
            safe_path(sidecar)
        with closing(sqlite3.connect(lock, timeout=0)) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if ("database is locked" in str(exc)
                        or getattr(exc, "sqlite_errorcode", None) == getattr(sqlite3, "SQLITE_BUSY", -1)):
                    raise ValueError("Service runner is already active") from None
                raise
            yield

    def config(self):
        data = read(self.path / "config.json", {"schema_version": 1})
        require(data.get("schema_version") == 1, "Unknown service configuration version")
        allow_subscription = data.get("allow_subscription", False)
        require(type(allow_subscription) is bool, "allow_subscription must be a boolean")
        claude_usage_credits_disabled = data.get("claude_usage_credits_disabled", False)
        require(type(claude_usage_credits_disabled) is bool, "claude_usage_credits_disabled must be a boolean")
        isolate_login = data.get("isolate_subscription_home", False)
        require(type(isolate_login) is bool, "isolate_subscription_home must be a boolean")
        result = {"limits": amounts(data.get("limits", ZERO)), "allow_subscription": allow_subscription,
                  "isolate_subscription_home": isolate_login,
                  "claude_usage_credits_disabled": claude_usage_credits_disabled}
        for key, default in (("stale_after_seconds", 900), ("observation_max_age_seconds", 300)):
            value = data.get(key, default)
            require(type(value) is int and value > 0, f"Invalid {key}")
            result[key] = value
        return result


def public_queue(items):
    return [
        {"id": key, "task": row["spec"]["task"], "status": row["status"],
         "provider": row["spec"].get("provider"), "model": row["spec"].get("model"),
         "updated_at": row["updated_at"], "run_id": row.get("run_id"), "reason": row.get("reason"),
         "digest": row["digest"], "expires": row.get("expires"),
         "usage_basis": row.get("usage_basis"), "host_receipt": row.get("host_receipt")}
        for key, row in items.items()
    ]
