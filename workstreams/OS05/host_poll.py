"""Bounded automatic polling of an existing Codex app server."""

import json
import os
from pathlib import Path
import selectors
import stat
import subprocess
from time import monotonic

from .host_sync import APP_SERVER_SOURCE, _now, _signals, ingest, targets


MAX_LINE = 256 * 1024


class Proxy:
    """Read only matching JSON-RPC responses. Keep raw host data in memory."""

    def __init__(self, process, timeout):
        self.process = process
        self.selector = selectors.DefaultSelector()
        self.selector.register(process.stdout, selectors.EVENT_READ)
        self.deadline = monotonic() + timeout
        self.buffer = b""

    def send(self, message):
        self.process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        self.process.stdin.flush()

    def response(self, request_id):
        while monotonic() < self.deadline:
            line, delimiter, rest = self.buffer.partition(b"\n")
            if delimiter:
                self.buffer = rest
                if len(line) > MAX_LINE:
                    raise OSError("oversized host response")
                message = json.loads(line)
                if isinstance(message, dict) and message.get("id") == request_id and "method" not in message:
                    return message, _now()
                continue
            if len(self.buffer) > MAX_LINE:
                raise OSError("oversized host response")
            if not self.selector.select(max(0, self.deadline - monotonic())):
                break
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise OSError("host disconnected")
            self.buffer += chunk
        raise TimeoutError("host poll timed out")


def _thread_sample(reply, observed_at, thread_id):
    result = reply.get("result")
    thread = result.get("thread") if isinstance(result, dict) else None
    if not isinstance(thread, dict) or thread.get("id") != thread_id:
        return None
    raw = thread.get("status")
    if isinstance(raw, dict):
        raw, flags = raw.get("type"), raw.get("activeFlags", [])
    else:
        flags = thread.get("activeFlags", [])
    try:
        status, flags = _signals(raw, flags)
    except ValueError:
        return None
    return {"thread_id": thread_id, "observed_at": observed_at, "status": status, "flags": flags}


def poll(root, *, socket=None, timeout=8, command=None, transport=None):
    """Refresh registered IDs once, without booting or discovering host processes."""
    if type(timeout) is not int or not 1 <= timeout <= 60:
        raise ValueError("poll timeout must be an integer between 1 and 60 seconds")
    if transport not in (None, "proxy", "unix_websocket"):
        raise ValueError("invalid app-server polling transport")
    if socket is not None:
        socket = Path(socket)
        if not socket.is_absolute() or ".." in socket.parts:
            raise ValueError("app-server socket must be an explicit absolute path")
    native = transport == "unix_websocket" or (transport is None and socket is not None and command is None)
    if native:
        if socket is None or command is not None:
            raise ValueError("native app-server polling requires a socket and no proxy command")
        from project_os.host_socket import poll as socket_poll

        try:
            if socket.is_symlink() and socket.lstat().st_uid == os.geteuid():
                target = socket.resolve(strict=True)
                details = target.lstat()
                if stat.S_ISSOCK(details.st_mode) and details.st_uid == os.geteuid():
                    socket = target
        except (OSError, RuntimeError):
            # The shared client reports broken or unavailable sockets without
            # replacing an earlier observation.
            pass
        return socket_poll(root, socket, timeout=timeout)

    workspace = targets(root)
    registered = workspace["thread_ids"]
    if not registered:
        return {"project_id": workspace["project_id"], "host": "no_targets",
                "accepted": 0, "ignored": 0, "unavailable": 0}
    if command is None:
        command = ["codex", "app-server", "proxy"]
        if socket is not None:
            command.extend(("--sock", str(socket)))
    entries = []
    try:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            proxy = Proxy(process, timeout)
            try:
                proxy.send({"id": 0, "method": "initialize", "params": {
                    "clientInfo": {"name": "project-os-host-sync", "version": "0.3"}}})
                initialized, _ = proxy.response(0)
                if "result" not in initialized:
                    raise OSError("host initialization failed")
                proxy.send({"method": "initialized"})
                for request_id, thread_id in enumerate(registered, 1):
                    proxy.send({"id": request_id, "method": "thread/read",
                                "params": {"threadId": thread_id, "includeTurns": False}})
                    reply, observed_at = proxy.response(request_id)
                    sample = _thread_sample(reply, observed_at, thread_id)
                    if sample is not None:
                        entries.append(sample)
            finally:
                proxy.selector.close()
                if process.poll() is None:
                    process.kill()
    except (OSError, ValueError):
        pass
    result = ingest(root, {"schema_version": 1, "project_id": workspace["project_id"],
                           "source": APP_SERVER_SOURCE, "samples": entries})
    unavailable = len(registered) - len(entries)
    result["unavailable"] = unavailable
    result["host"] = "current" if not unavailable else "partial" if entries else "unavailable"
    return result
