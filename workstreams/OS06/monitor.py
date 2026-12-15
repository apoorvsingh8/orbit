"""Deterministic, offline monitoring and recovery for Project OS."""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z", value
    ):
        raise ValueError("expected an ISO UTC timestamp ending in Z")
    return datetime.fromisoformat(value[:-1]).replace(tzinfo=timezone.utc)


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identifier(value):
    require(isinstance(value, str) and bool(value.strip()), "expected a nonempty string")
    return value


def integer(value, minimum):
    require(type(value) is int and value >= minimum, f"expected integer >= {minimum}")
    return value


def initial_state(spec):
    require(type(spec["version"]) is int and spec["version"] == 1, "unsupported spec version")
    identifier(spec["run_id"])
    integer(spec["stale_after_seconds"], 1)
    if "deadline" in spec:
        timestamp(spec["deadline"])

    items = {}
    for item in spec["items"]:
        item_id = identifier(item["id"])
        require(item_id not in items, f"duplicate item {item_id}")
        integer(item["max_attempts"], 1)
        integer(item["retry_delay_seconds"], 0)
        require(type(item["replay_safe"]) is bool, "replay_safe must be a boolean")
        identifier(item["criterion"])
        items[item_id] = {"status": "ready", "attempt": 0}
    require(bool(items), "at least one required item is needed")
    return {"items": items, "questions": {}, "stopped": False, "last_event_at": None}


def blocked(state, item_id):
    return any(
        entry["item_id"] in (None, item_id)
        for entry in state["questions"].values()
        if entry["status"] == "open"
    )


def item_action(spec, state, item, now):
    item_id = item["id"]
    record = state["items"][item_id]
    status = record["status"]
    attempt = record["attempt"]
    if status == "verified":
        return None
    if status == "running":
        stale_at = timestamp(record["heartbeat_at"]) + timedelta(seconds=spec["stale_after_seconds"])
        if now >= stale_at:
            return {"kind": "reconcile", "attempt": attempt, "session_id": record["session_id"]}
        return {"kind": "wait_for_session", "attempt": attempt, "until": iso(stale_at)}
    if blocked(state, item_id):
        return {"kind": "wait_for_answer"}
    if status == "ready":
        return {"kind": "start", "attempt": 1}
    if status == "succeeded":
        return {"kind": "verify", "attempt": attempt, "criterion": item["criterion"],
                "result_ref": record["result_ref"]}

    retry_allowed = record["retryable"] and item["replay_safe"] and attempt < item["max_attempts"]
    if not retry_allowed:
        return {"kind": "blocked_failure", "attempt": attempt}
    eligible_at = timestamp(record["failed_at"]) + timedelta(seconds=item["retry_delay_seconds"])
    if now < eligible_at:
        return {"kind": "wait_for_retry", "attempt": attempt + 1, "until": iso(eligible_at)}
    return {"kind": "retry", "attempt": attempt + 1}


def recovery_proposals(report):
    """Derive claim-bound proposals from the baseline project_os.model.monitor report."""
    project_id = identifier(report["project"])
    proposals = []
    for task in sorted(report["tasks"], key=lambda task: task["id"]):
        if task["status"] != "assigned" or task.get("stale") is not True:
            continue
        task_id, claim = identifier(task["id"]), identifier(task["claim"])
        heartbeat_at = task["heartbeat_at"]
        timestamp(heartbeat_at)
        proposals.append({
            "id": digest([project_id, task_id, claim, heartbeat_at]),
            "kind": "reconcile_stale_claim",
            "project_id": project_id,
            "task_id": task_id,
            "claim": claim,
            "agent_id": identifier(task["agent"]),
            "heartbeat_at": heartbeat_at,
            "on_confirmed_abandonment": "requeue_then_dispatch",
        })
    return proposals


def decision(spec, state, now):
    if state["stopped"]:
        return {"status": "stopped", "reason": "stop_requested", "items": []}
    questions = sorted(key for key, entry in state["questions"].items() if entry["status"] == "open")
    if not questions and all(record["status"] == "verified" for record in state["items"].values()):
        return {"status": "complete", "reason": "all_items_verified", "items": []}
    deadline = spec.get("deadline")
    if deadline is not None and now >= timestamp(deadline):
        return {"status": "stopped", "reason": "deadline_reached", "items": []}

    actions = []
    for item in sorted(spec["items"], key=lambda entry: entry["id"]):
        action = item_action(spec, state, item, now)
        if action is not None:
            actions.append({"item_id": item["id"], **action})
    kinds = {action["kind"] for action in actions}
    if kinds & {"start", "retry", "reconcile", "verify"}:
        status = "action_required"
    elif questions or kinds & {"wait_for_answer", "wait_for_retry", "wait_for_session"}:
        status = "waiting"
    else:
        status = "blocked"
    due = [timestamp(action["until"]) for action in actions if "until" in action]
    if deadline is not None:
        due.append(timestamp(deadline))
    return {"status": status, "items": actions, "pending_question_ids": questions,
            "next_check_at": iso(min(due)) if due else None}


def apply_event(spec, state, event, now):
    kind = event["kind"]
    data = event["data"]
    require(isinstance(data, dict), "event data must be an object")
    at = timestamp(event["at"])
    require(at <= now, "event is later than the evaluation time")
    previous = state["last_event_at"]
    require(previous is None or at >= timestamp(previous), "events must be time ordered")
    require(not state["stopped"], "stop_requested must be the final event")

    if kind == "stop_requested":
        state["stopped"] = True
    elif kind == "question_opened":
        question_id = identifier(data["question_id"])
        identifier(data["question"])
        require(question_id not in state["questions"], "question ID already used")
        item_id = data.get("item_id")
        require(item_id is None or identifier(item_id) in state["items"], "unknown question item")
        state["questions"][question_id] = {"item_id": item_id, "status": "open",
                                            "question": data["question"]}
    elif kind == "question_answered":
        question = state["questions"][identifier(data["question_id"])]
        require(question["status"] == "open", "question already answered")
        question.update(status="answered", answer_ref=identifier(data["answer_ref"]))
    else:
        apply_item_event(spec, state, {**data, "kind": kind, "at": event["at"]}, at)
    state["last_event_at"] = event["at"]


def apply_item_event(spec, state, event, at):
    kind = event["kind"]
    item_id = identifier(event["item_id"])
    item = next((item for item in spec["items"] if item["id"] == item_id), None)
    require(item is not None, "unknown item")
    record = state["items"][item_id]
    attempt = integer(event["attempt"], 1)

    if kind in {"attempt_started", "verification_recorded"}:
        deadline = spec.get("deadline")
        require(deadline is None or at < timestamp(deadline), "run deadline reached")
        action = item_action(spec, state, item, at)
        allowed = {"start", "retry"} if kind == "attempt_started" else {"verify"}
        require(action is not None and action["kind"] in allowed and action["attempt"] == attempt,
                f"{kind} is not eligible for item {item_id} at attempt {attempt}")
        if kind == "attempt_started":
            state["items"][item_id] = {"status": "running", "attempt": attempt,
                                       "session_id": identifier(event["session_id"]),
                                       "heartbeat_at": event["at"]}
            return
        evidence_ref = identifier(event["evidence_ref"])
        require(event["verdict"] in ("pass", "fail"), "verification verdict must be pass or fail")
        if event["verdict"] == "pass":
            record.update(status="verified", evidence_ref=evidence_ref)
        else:
            record_failure(record, event, evidence_ref)
        return

    require(kind in {"heartbeat", "attempt_succeeded", "attempt_failed"}, f"unknown event {kind}")
    require(record["status"] == "running" and record["attempt"] == attempt,
            "event does not match a running attempt")
    require(identifier(event["session_id"]) == record["session_id"], "event session mismatch")
    if kind == "heartbeat":
        record["heartbeat_at"] = event["at"]
    elif kind == "attempt_succeeded":
        record.update(status="succeeded", result_ref=identifier(event["result_ref"]))
    else:
        record_failure(record, event, identifier(event["failure_ref"]))


def record_failure(record, event, reference):
    require(type(event["retryable"]) is bool, "retryable must be a boolean")
    record.update(status="failed", retryable=event["retryable"], failed_at=event["at"],
                  failure_ref=reference)


def evaluate(spec, events, *, as_of, checkpoint=None):
    """Return a decision and resumable checkpoint for an append-only event journal."""
    now = timestamp(as_of)
    require(isinstance(events, list), "the event journal must be an array")
    spec_hash = digest(spec)
    state = initial_state(spec)
    cursor = 0
    if checkpoint is not None:
        header = checkpoint["data"]
        require(digest(header) == checkpoint["checksum"], "checkpoint checksum mismatch")
        require(header["version"] == 1 and header["spec_hash"] == spec_hash,
                "checkpoint spec mismatch")
        cursor = integer(header["cursor"], 0)
        require(cursor <= len(events) and header["prefix_hash"] == digest(events[:cursor]),
                "event journal differs from checkpoint prefix")
        require(now >= timestamp(header["as_of"]), "resume time precedes checkpoint")
        state = deepcopy(header["state"])

    for index in range(cursor, len(events)):
        try:
            event = events[index]
            require(type(event["schema_version"]) is int and event["schema_version"] == 1,
                    "unsupported event version")
            require(integer(event["sequence"], 1) == index + 1, "unexpected event sequence")
            apply_event(spec, state, event, now)
        except (ValueError, KeyError, TypeError, OverflowError) as error:
            raise ValueError(f"event {index + 1}: {error}") from error

    result = decision(spec, state, now)
    data = {"version": 1, "spec_hash": spec_hash, "cursor": len(events),
            "prefix_hash": digest(events), "as_of": iso(now), "state": state}
    return {"run_id": spec["run_id"], "as_of": data["as_of"], "cursor": len(events),
            "decision": result, "checkpoint": {"data": data, "checksum": digest(data)}}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_checkpoint(path, checkpoint):
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(checkpoint, file, indent=2, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("events", type=Path)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--resume", type=Path, metavar="CHECKPOINT")
    parser.add_argument("--write-checkpoint", type=Path, metavar="CHECKPOINT")
    args = parser.parse_args(argv)
    try:
        if args.write_checkpoint is not None:
            inputs = {args.spec.resolve(), args.events.resolve()}
            require(args.write_checkpoint.resolve() not in inputs, "checkpoint cannot replace an input")
        checkpoint = load(args.resume) if args.resume is not None else None
        result = evaluate(load(args.spec), load(args.events), as_of=args.as_of, checkpoint=checkpoint)
        if args.write_checkpoint is not None:
            write_checkpoint(args.write_checkpoint, result["checkpoint"])
    except (OSError, KeyError, ValueError, TypeError, OverflowError) as error:
        print(f"monitor: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
