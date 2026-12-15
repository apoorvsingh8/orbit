"""Metadata-only client for the documented local app-server Unix WebSocket."""

from base64 import b64encode
from contextlib import ExitStack
from hashlib import sha1
import hmac
import json
import os
from pathlib import Path
import socket
import stat
import struct
from time import monotonic

from workstreams.OS05.host_poll import _thread_sample
from workstreams.OS05.host_sync import APP_SERVER_SOURCE, _now, ingest, targets

MAX_MESSAGE = 256 * 1024
WEBSOCKET_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class UnixWebSocket:
    def __init__(self, channel, stream, deadline):
        self.channel = channel
        self.stream = stream
        self.deadline = deadline

    def timeout(self):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("App-server deadline")
        self.channel.settimeout(remaining)

    def read(self, size):
        self.timeout()
        value = self.stream.read(size)
        if len(value) != size:
            raise OSError("App-server socket closed")
        return value

    def handshake(self):
        key = b64encode(os.urandom(16)).decode("ascii")
        request = ("GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                   "Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                   f"Sec-WebSocket-Key: {key}\r\n\r\n")
        self.timeout()
        self.channel.sendall(request.encode("ascii"))
        self.timeout()
        status = self.stream.readline(512).split()
        if len(status) < 2 or status[1] != b"101":
            raise OSError("App-server did not accept the WebSocket")
        headers = {}
        for _ in range(32):
            self.timeout()
            line = self.stream.readline(2048)
            if line == b"\r\n":
                break
            name, separator, value = line.partition(b":")
            if not separator or not line.endswith(b"\r\n"):
                raise OSError("Invalid WebSocket response header")
            headers[name.lower()] = value.strip()
        else:
            raise OSError("Oversized WebSocket response")
        expected = b64encode(sha1((key + WEBSOCKET_GUID).encode("ascii")).digest())
        if not hmac.compare_digest(headers.get(b"sec-websocket-accept", b""), expected):
            raise OSError("App-server WebSocket response did not match the request")

    def frame(self, opcode, data):
        self.timeout()
        size = len(data)
        mask = os.urandom(4)
        if size < 126:
            length = bytes((0x80 | size,))
        elif size < 65536:
            length = bytes((0x80 | 126,)) + struct.pack("!H", size)
        else:
            length = bytes((0x80 | 127,)) + struct.pack("!Q", size)
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))
        self.channel.sendall(bytes((0x80 | opcode,)) + length + mask + payload)

    def send(self, message):
        self.frame(1, json.dumps(message, separators=(",", ":")).encode("utf-8"))

    def response(self, request_id):
        parts = []
        total = 0
        while True:
            header, length = self.read(2)
            if header & 0x70 or length & 0x80:
                raise OSError("Unsupported app-server WebSocket frame")
            opcode, size = header & 0x0f, length & 0x7f
            if size in (126, 127):
                size = int.from_bytes(self.read(2 if size == 126 else 8), "big")
            if total + size > MAX_MESSAGE:
                raise OSError("App-server message exceeds its size limit")
            data = self.read(size)
            if opcode == 8:
                raise OSError("App-server closed the WebSocket")
            if opcode == 9:
                self.frame(10, data)
                continue
            if opcode == 10:
                continue
            if opcode != (0 if parts else 1):
                raise OSError("Unexpected app-server message framing")
            parts.append(data)
            total += size
            if header & 0x80:
                parsed = json.loads(b"".join(parts))
                if isinstance(parsed, dict) and parsed.get("id") == request_id and "method" not in parsed:
                    return parsed, _now()
                parts.clear()
                total = 0


def poll(root, path, *, timeout=8):
    target = Path(path)
    registered = targets(root)
    threads = registered["thread_ids"]
    samples = []
    if threads:
        try:
            mode = target.lstat()
            if not stat.S_ISSOCK(mode.st_mode) or mode.st_uid != os.geteuid():
                raise OSError("Use an explicit user-owned app-server socket")
            with ExitStack() as stack:
                channel = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
                channel.settimeout(timeout)
                channel.connect(str(target))
                stream = stack.enter_context(channel.makefile("rb"))
                client = UnixWebSocket(channel, stream, monotonic() + timeout)
                client.handshake()
                client.send({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                             "params": {"clientInfo": {"name": "project-os-monitor", "version": "0.4.0"}}})
                reply, _ = client.response(0)
                if "result" not in reply:
                    raise OSError("App-server initialization failed")
                client.send({"jsonrpc": "2.0", "method": "initialized"})
                for sequence, thread_id in enumerate(threads, 1):
                    client.send({"jsonrpc": "2.0", "id": sequence, "method": "thread/read",
                                 "params": {"threadId": thread_id, "includeTurns": False}})
                    reply, observed = client.response(sequence)
                    sample = _thread_sample(reply, observed, thread_id)
                    if sample is not None:
                        samples.append(sample)
        except (OSError, ValueError):
            pass
    result = ingest(root, {"schema_version": 1, "project_id": registered["project_id"],
                           "source": APP_SERVER_SOURCE, "samples": samples})
    unavailable = len(threads) - len(samples)
    host = "no_targets" if not threads else "current" if not unavailable else "partial" if samples else "unavailable"
    return {**result, "host": host, "unavailable": unavailable, "transport": "unix_websocket"}
