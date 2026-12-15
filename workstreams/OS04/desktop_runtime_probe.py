"""Read-only capability probe for the documented or an explicitly supplied endpoint."""

import argparse
import json
import os
from pathlib import Path
import socket
import stat
from time import monotonic

from project_os.host_socket import UnixWebSocket
from workstreams.OS05.host_poll import _thread_sample
from workstreams.OS05.host_sync import targets


def _metadata(client, registered):
    client.send({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                 "params": {"clientInfo": {"name": "project-os-runtime-probe", "version": "1"}}})
    initialized, _ = client.response(0)
    if "result" not in initialized:
        raise OSError("initialization failed")
    client.send({"jsonrpc": "2.0", "method": "initialized"})
    for request_id, thread_id in enumerate(registered, 1):
        client.send({"jsonrpc": "2.0", "id": request_id, "method": "thread/read",
                     "params": {"threadId": thread_id, "includeTurns": False}})
        reply, observed_at = client.response(request_id)
        sample = _thread_sample(reply, observed_at, thread_id)
        if sample is not None:
            yield sample


def probe(root, path, *, timeout=4):
    registration = targets(root)
    registered = tuple(registration["thread_ids"])
    result = {
        "project_id": registration["project_id"], "registered": len(registered),
        "endpoint": "not_probed", "source": "codex_app_server",
        "desktop_runtime_identity": "unverified", "samples": [],
    }
    if not registered:
        return {**result, "endpoint": "no_targets"}
    if type(timeout) is not int or not 1 <= timeout <= 10:
        raise ValueError("probe timeout must be 1 to 10 seconds")
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("use an absolute socket path")
    try:
        details = path.lstat()
    except FileNotFoundError:
        return {**result, "endpoint": "absent"}
    except OSError:
        return {**result, "endpoint": "unavailable"}
    if not stat.S_ISSOCK(details.st_mode) or details.st_uid != os.geteuid():
        return {**result, "endpoint": "unsupported"}
    try:
        deadline = monotonic() + timeout
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(timeout)
            channel.connect(str(path))
            with channel.makefile("rb") as stream:
                client = UnixWebSocket(channel, stream, deadline)
                client.handshake()
                result["samples"].extend(_metadata(client, registered))
        result["endpoint"] = "reachable"
    except (OSError, ValueError):
        result["endpoint"] = "unavailable"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--socket", type=Path, default=Path.home() / ".codex" /
                        "app-server-control/app-server-control.sock")
    args = parser.parse_args()
    try:
        result = probe(args.root, args.socket)
    except (ValueError, OSError):
        parser.exit(2, "runtime probe could not read its workspace or socket configuration\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
