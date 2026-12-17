"""Resume a closed, project-local Claude Code session for one tool-free turn.

The public CLI cannot inject into a running Desktop conversation. Never use
--bg (may fork), --continue (ambiguous), or a title to select a session.
"""
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID

from workstreams.OS04 import claude_adapter as adapter
from . import provider_usage, team_policy
from .portability import file_lock


def _session(root, reference):
    if not isinstance(reference, str) or str(UUID(reference)) != reference:
        raise ValueError("Expected canonical session UUID")
    folder = re.sub(r"[^a-zA-Z0-9]", "-", str(root))
    return Path.home().resolve() / ".claude" / "projects" / folder / (reference + ".jsonl")


def _runtime(scratch, session):
    wrapper = adapter._isolated_runtime(scratch)
    if not wrapper:
        raise ValueError("Isolation unavailable")
    # Allow only this session to persist. Other transcripts remain unreadable.
    projects = json.dumps(str(session.parent.parent), ensure_ascii=False)
    target = json.dumps(str(session), ensure_ascii=False)
    history = json.dumps(str(session.parents[2] / "history.jsonl"), ensure_ascii=False)
    wrapper[-1] += (f"(deny file-read-data (subpath {projects}))"
                    f"(allow file-read-data (literal {projects}) (literal {json.dumps(str(session.parent))}))"
                    f"(deny file-read* file-write* (literal {history}))"
                    f"(allow file-read-data file-write-data (literal {target}))")
    return wrapper


def _included():
    usage = provider_usage.probe_subscriptions(adapter.PROVIDER, enabled=True)
    windows = usage["windows"]
    return (usage["status"] == "observed" and usage["plan"] in ("pro", "max")
            and usage["paid_usage_enabled"] is False
            and {"current_session", "current_week"} <= {w["id"] for w in windows}
            and all(0 <= w["used_percent"] < 100 for w in windows))


def _command(binary, model, reference):
    flags = [f for f in adapter._COMMAND_FLAGS if f != "--no-session-persistence"]
    settings = json.dumps({**adapter._SETTINGS, "availableModels": [model]})
    return [binary, *adapter._SAFE_FLAGS, *flags, "--settings", settings,
            "--model", model, "--resume", reference]


def _occupied(wrapper, binary, root, reference, env):
    check = adapter._metadata([*wrapper, binary, *adapter._SAFE_FLAGS, "agents",
                               "--json", "--cwd", str(root)], env=env, cwd=root, timeout=8)
    rows = json.loads(check.stdout)
    if check.returncode or not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Unavailable session inventory")
    # Even an idle interactive terminal owns its conversation.
    return any(not row.get("sessionId") or row["sessionId"] == reference for row in rows)


def _bound(session, root, reference):
    if session.resolve() != session or not session.is_file() or session.stat().st_nlink != 1:
        return False
    # Claude's folder naming is lossy. Require the actual working directory.
    with session.open("rb") as transcript:
        for line in transcript:
            event = json.loads(line)
            if event.get("type") == "user":
                return event.get("cwd") == str(root) and event.get("sessionId") == reference
    return False


def _persisted(session, offset, reference, prompt, reply):
    # A UUID in stdout alone cannot distinguish a transient reply from a saved turn.
    seen = False
    with session.open("rb") as transcript:
        transcript.seek(offset)
        for line in transcript:
            entry = json.loads(line)
            if entry.get("type") not in ("user", "assistant"):
                continue
            if entry.get("sessionId") != reference:
                return False
            content = entry["message"]["content"]
            if isinstance(content, list):
                content = "".join(c["text"] for c in content if c.get("type") == "text")
            if entry["type"] == "user":
                if seen or content.strip() != prompt.strip():
                    return False
                seen = True
            elif seen and content.strip() == reply.strip():
                return True
    return False


def _send(command, root, env, prompt, reference, model, session):
    before = session.stat()
    with subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as process:
        try:
            output, _ = process.communicate(input=prompt.encode("utf-8"), timeout=90)
        except BaseException:
            adapter._stop(process)
            raise
    result = adapter._result(output) or {}
    usage = result.get("modelUsage")
    after = session.stat()
    if (process.returncode == 0 and result.get("session_id") == reference
            and result.get("subtype") == "success" and result.get("is_error") is False
            and isinstance(usage, dict) and set(usage) == {model} and isinstance(usage[model], dict)
            and isinstance(result.get("result"), str) and result["result"].strip()
            and before.st_ino == after.st_ino and before.st_size < after.st_size
            and _persisted(session, before.st_size, reference, prompt, result["result"])):
        receipt = {"status": "delivered"}
        if result["result"].strip() == "ADVANCE_GOAL":
            receipt["action"] = "advance_goal"
        return receipt
    return {"status": "uncertain", "reason": "claude_resume_unconfirmed"}


def deliver(root, reference, prompt):
    attempted = False
    try:
        root = Path(root).resolve(strict=True)
        session = _session(root, reference)
        policy = team_policy.status(root)
        model = policy.get("routes", {}).get("claude")
        if not policy["enabled"] or not adapter._valid_route(adapter.PROVIDER, model):
            return {"status": "blocked", "reason": "claude_route_required"}
        binary = adapter._binary("claude")
        if not binary or not _bound(session, root, reference):
            return {"status": "blocked", "reason": "claude_local_session_required"}
        with file_lock(session, blocking=False), TemporaryDirectory() as directory:
            scratch = Path(directory).resolve()
            wrapper = _runtime(scratch, session)
            env = {**adapter._child_env(Path.home().resolve(), scratch),
                   "ANTHROPIC_DEFAULT_HAIKU_MODEL": model}
            if not _included():
                return {"status": "blocked", "reason": "claude_included_usage_unverified"}
            if team_policy.status(root) != policy or not _bound(session, root, reference):
                return {"status": "blocked", "reason": "claude_binding_changed"}
            if _occupied(wrapper, binary, root, reference, env):
                return {"status": "busy", "reason": "claude_session_open"}
            command = [*wrapper, *_command(binary, model, reference)]
            # Claude combines transcript and prompt-history suppression in one
            # flag. Only this isolated resume may persist, with the global
            # history path explicitly denied by the sandbox above.
            env.pop("CLAUDE_CODE_SKIP_PROMPT_HISTORY", None)
            attempted = True
            return _send(command, root, env, prompt, reference, model, session)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError) as error:
        if attempted:
            return {"status": "uncertain", "reason": "claude_resume_unconfirmed"}
        if isinstance(error, BlockingIOError):
            return {"status": "busy", "reason": "claude_session_locked"}
        return {"status": "blocked", "reason": "claude_preflight_failed"}
