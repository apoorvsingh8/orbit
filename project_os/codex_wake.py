"""Send one explicitly enabled wake to an idle thread on its existing Codex app-server.

The chat wake controller owns durable authorization, deduplication and the tracked
reference. Never spawn a separate runtime to infer whether another host is idle.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import stat
from time import monotonic
from uuid import UUID

from .host_socket import UnixWebSocket


def _endpoint():
    default = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return Path(os.environ.get("ORBIT_CODEX_WAKE_SOCKET") or
                default / "app-server-control" / "app-server-control.sock")


@contextmanager
def _connect(path, timeout=15):
    if not hasattr(os, "geteuid") or not path.is_absolute() or ".." in path.parts:
        raise OSError("Invalid socket path")
    link = path.lstat()
    if link.st_uid != os.geteuid():
        raise OSError("Expected an operator-owned endpoint")
    # Codex can publish a short alias pointing to its private daemon directory.
    path = path.resolve(strict=True)
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise OSError("Expected an operator-owned socket")
    deadline = monotonic() + timeout
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
        channel.settimeout(timeout)
        channel.connect(str(path))
        with channel.makefile("rb") as stream:
            client = UnixWebSocket(channel, stream, deadline)
            client.handshake()
            _rpc(client, 0, "initialize", {"clientInfo": {"name": "orbit-chat-wake", "version": "1"}})
            client.send({"method": "initialized"})
            yield client


def _rpc(client, number, method, params):
    client.send({"id": number, "method": method, "params": params})
    reply, _ = client.response(number)
    if "error" in reply or not isinstance(reply.get("result"), dict):
        raise ValueError("No confirmed response")
    return reply["result"]


def _included(client):
    account = _rpc(client, 2, "account/read", {"refreshToken": False}).get("account")
    if (not isinstance(account, dict) or account.get("type") != "chatgpt"
            or account.get("planType") not in ("plus", "pro", "prolite")):
        return False
    limits = _rpc(client, 3, "account/rateLimits/read", {}).get("rateLimits")
    return _included_limits(limits, account["planType"])


def _included_limits(limits, plan):
    if (not isinstance(limits, dict) or limits.get("rateLimitReachedType") is not None
            or (limits.get("spendControlReached") is not None and limits["spendControlReached"] is not False)
            or limits.get("planType") not in (None, plan)):
        return False
    credits = limits.get("credits")
    if not isinstance(credits, dict) or credits.get("hasCredits") is not False or credits.get("unlimited") is not False:
        return False
    windows = [limits[key] for key in ("primary", "secondary") if limits.get(key) is not None]
    return bool(windows) and all(isinstance(w, dict) and type(w.get("usedPercent")) in (int, float)
                                 and 0 <= w["usedPercent"] < 100 for w in windows)


def _hold(thread, root, reference):
    if not isinstance(thread, dict) or thread.get("id") != reference:
        return {"status": "blocked", "reason": "thread_mismatch"}
    cwd = thread.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute() or Path(cwd).resolve() != root:
        return {"status": "blocked", "reason": "workspace_mismatch"}
    if thread.get("modelProvider") != "openai" or thread.get("parentThreadId") is not None:
        return {"status": "blocked", "reason": "unsupported_thread"}
    state = thread.get("status")
    if isinstance(state, dict) and state.get("type") == "active":
        return {"status": "busy", "reason": "thread_active"}
    if not isinstance(state, dict) or state.get("type") != "idle":
        return {"status": "blocked", "reason": "idle_unverified"}
    if type(thread.get("updatedAt")) is not int:
        return {"status": "blocked", "reason": "thread_version_unverified"}
    return None


def _thread_id(value):
    try:
        return isinstance(value, str) and len(value) == 36 and str(UUID(value)) == value
    except ValueError:
        return False


def deliver(root, reference, prompt):
    """A confirmed turn acknowledgement proves acceptance only, never completion."""
    sending = False
    try:
        if (not _thread_id(reference)
                or not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 12000):
            return {"status": "blocked", "reason": "invalid_wake"}
        workspace = Path(root).resolve(strict=True)
        read = {"threadId": reference, "includeTurns": False}
        with _connect(_endpoint()) as client:
            initial = _rpc(client, 1, "thread/read", read).get("thread")
            hold = _hold(initial, workspace, reference)
            if hold:
                return hold
            if not _included(client):
                return {"status": "blocked", "reason": "included_quota_unverified"}
            resumed = _rpc(client, 4, "thread/resume", {"threadId": reference, "excludeTurns": True})
            hold = _hold(resumed.get("thread"), workspace, reference)
            if hold:
                return hold
            if resumed.get("modelProvider") != "openai":
                return {"status": "blocked", "reason": "unsupported_thread"}
            # No atomic idle-only turn/start exists. Recheck after attaching and avoid
            # model, sandbox, permission, or workspace overrides on the user's thread.
            final = _rpc(client, 5, "thread/read", read).get("thread")
            hold = _hold(final, workspace, reference)
            if hold:
                return hold
            if any(snapshot["updatedAt"] != initial["updatedAt"] for snapshot in (resumed["thread"], final)):
                return {"status": "busy", "reason": "thread_changed"}
            sending = True
            turn = _rpc(client, 6, "turn/start", {"threadId": reference,
                        "input": [{"type": "text", "text": prompt, "text_elements": []}]}).get("turn")
            if (isinstance(turn, dict) and isinstance(turn.get("id"), str) and turn["id"]
                    and turn.get("status") in ("inProgress", "completed") and turn.get("error") is None):
                return {"status": "delivered", "reason": "turn_accepted", "turn_id": turn["id"]}
    except (ValueError, OSError, RuntimeError, TypeError):
        if not sending:
            return {"status": "blocked", "reason": "codex_host_unavailable"}
    return {"status": "uncertain", "reason": "turn_unconfirmed"}
