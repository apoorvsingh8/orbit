"""Optional project hooks for registered Orbit coordinators."""

import argparse
import json
import os
from pathlib import Path
import shlex
import stat
import sys

from . import sessions
from .model import identifier
from .portability import is_link


REMINDER = (
    "This chat is registered as an Orbit coordinator. Reread the project's "
    "orchestration policy and project-orchestrator skill, then check the saved "
    "pathway, resume and monitor before routing more work. Preserve held work and "
    "reconcile uncertain launches before retrying. Use fresh visible worker chats."
)
DENIAL = (
    "This chat is registered as an Orbit coordinator. Route independent work "
    "through fresh top-level visible chats with Orbit."
)
AGENT_TOOLS = {"claude": ("Agent", "Task"), "codex": ("spawn_agent", "Agent")}
SETTINGS = {"codex": ".codex/hooks.json", "claude": ".claude/settings.local.json"}


def _registered(root, provider, reference):
    for folder in sessions._base(root).iterdir():
        if is_link(folder) or not folder.is_dir():
            continue
        try:
            row = sessions._load(folder, required=False)
        except (OSError, ValueError, RecursionError):
            continue
        if (
            isinstance(row, dict)
            and row.get("id") == folder.name
            and row.get("provider") == f"{provider}-subscription"
            and row.get("reference") == reference
            and row.get("source") == "adopted"
            and row.get("session_type") == "orchestrator"
        ):
            return True
    return False


def decide(root, provider, payload):
    if not isinstance(payload, dict):
        return {}
    event = payload.get("hook_event_name")
    reminder = event == "SessionStart" and payload.get("source") in ("compact", "resume")
    guarded_call = event == "PreToolUse" and payload.get("tool_name") in AGENT_TOOLS[provider]
    if not (reminder or guarded_call):
        return {}
    if payload.get("agent_id") is not None:
        return {}

    reference = payload.get("session_id")
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return {}
    try:
        identifier(reference)
        root = Path(root).resolve(strict=True)
        working = Path(cwd).resolve(strict=True)
        if not working.is_dir() or not working.is_relative_to(root):
            return {}
        for directory in (working, *working.parents):
            if directory == root:
                break
            if (directory / ".project-os").exists() or is_link(directory / ".project-os"):
                return {}
        if not _registered(root, provider, reference):
            return {}
    except (OSError, ValueError, RuntimeError):
        return {}

    output = {"hookEventName": event}
    if guarded_call:
        output.update(permissionDecision="deny", permissionDecisionReason=DENIAL)
    else:
        output["additionalContext"] = REMINDER
    return {"hookSpecificOutput": output}


def _entries(root, provider):
    source = Path(__file__).resolve().parents[1]
    # Isolate imports from the host's cwd and PYTHONPATH, including for source checkouts.
    bootstrap = (
        'import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); '
        'runpy.run_module("project_os.coordinator_hook", run_name="__main__")'
    )
    command = shlex.join((sys.executable, "-I", "-B", "-c", bootstrap, str(source),
                          "--root", str(root), "--provider", provider))
    return {
        event: {"matcher": matcher, "hooks": [{"type": "command", "command": command}]}
        for event, matcher in (("PreToolUse", "^(" + "|".join(AGENT_TOOLS[provider]) + ")$"),
                               ("SessionStart", "^(compact|resume)$"))
    }


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Invalid JSON constant {value}")


def _read_settings(path):
    if is_link(path.parent) or is_link(path):
        raise ValueError(f"Hook settings cannot use links: {path}")
    if path.parent.exists() and not path.parent.is_dir():
        raise ValueError(f"Expected a directory: {path.parent}")
    if not path.exists():
        return None, 0o600
    details = path.stat()
    if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1 or details.st_uid != os.geteuid():
        raise ValueError(f"Expected a regular, singly linked settings file owned by you: {path}")
    return path.read_bytes(), stat.S_IMODE(details.st_mode)


def _merge(original, entries):
    settings = {} if original is None else json.loads(
        original.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
    if not isinstance(settings, dict) or not isinstance(settings.setdefault("hooks", {}), dict):
        raise ValueError("Settings and hooks must be JSON objects")
    added = {}
    replacements = {}
    for event, entry in entries.items():
        groups = settings["hooks"].setdefault(event, [])
        if not isinstance(groups, list) or any(
            not isinstance(group, dict) or not isinstance(group.get("hooks"), list) for group in groups
        ):
            raise ValueError(f"Expected a list of hook groups for {event}")
        if entry in groups:
            continue
        if any(isinstance(handler, dict)
               and "project_os.coordinator_hook" in str(handler.get("command", ""))
               for group in groups for handler in group["hooks"]):
            replacements[event] = [entry]
            continue
        groups.append(entry)
        added[event] = [entry]
    return settings, added, replacements


def setup(root, provider, *, apply=False):
    """Preview or append project hook groups without changing host trust."""
    from .onboarding import atomic_write
    from .portability import WINDOWS, file_lock
    from .store import Store

    if WINDOWS:
        raise ValueError("Host guard setup currently requires a POSIX host")
    store = Store(root)
    store.prepare(creating=False)
    path = store.root / SETTINGS[provider]
    entries = _entries(store.root, provider)
    if not apply:
        original, _ = _read_settings(path)
        _, added, replacements = _merge(original, entries)
        result = {"path": str(path), "status": "preview" if added else "configured", "additions": added}
        if replacements:
            result.update(status="review-required", proposed_replacements=replacements)
        return result

    with file_lock(store.directory / "coordinator-hook-setup.lock"):
        original, mode = _read_settings(path)
        settings, added, replacements = _merge(original, entries)
        if replacements:
            events = ", ".join(replacements)
            raise ValueError(f"An Orbit coordinator hook already exists for {events}. Preview and replace it manually.")
        if added:
            data = (json.dumps(settings, indent=2, ensure_ascii=True, allow_nan=False) + "\n").encode("utf-8")
            path.parent.mkdir(exist_ok=True)
            if _read_settings(path) != (original, mode):
                raise ValueError(f"Settings changed during setup. Review and retry: {path}")
            atomic_write(path, data, mode)
    return {"path": str(path), "status": "applied" if added else "configured", "additions": added}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--provider", required=True, choices=("codex", "claude"))
    parser.add_argument("action", nargs="?", choices=("setup",), help="preview project hook settings")
    parser.add_argument("--apply", action="store_true", help="write the setup merge")
    args = parser.parse_args()
    if args.action == "setup":
        try:
            result = setup(args.root, args.provider, apply=args.apply)
        except (OSError, ValueError, RecursionError) as exc:
            parser.exit(1, f"Setup failed: {exc}\n")
        print(json.dumps(result, indent=2))
        return
    if args.apply:
        parser.error("--apply requires setup")
    try:
        payload = json.load(sys.stdin)
    except (ValueError, RecursionError):
        payload = None
    print(json.dumps(decide(args.root, args.provider, payload)))


if __name__ == "__main__":
    main()
