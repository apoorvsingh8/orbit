"""Read registered thread activity through a persistent Codex stdio process."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from time import monotonic, sleep

from .host_poll import Proxy
from .host_sync import _now, _time, targets


SOURCE = "codex_app_server_stdio"
TURN_STATUSES = {"inProgress", "interrupted", "failed", "completed"}
DISABLED_FEATURES = ("apps", "plugins", "hooks", "memories", "shell_snapshot")


def _source_time(value, observation_time):
    if type(value) is not int or value <= 0:
        return None
    try:
        reported = datetime.fromtimestamp(value, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    if reported > _time(observation_time):
        return None
    return reported.isoformat().replace("+00:00", "Z")


def _thread_activity(reply, observed_at, thread_id):
    result = reply.get("result")
    thread = result.get("thread") if isinstance(result, dict) else None
    if not isinstance(thread, dict) or thread.get("id") != thread_id:
        return None
    updated_at = _source_time(thread.get("updatedAt"), observed_at)
    if updated_at is None:
        return None
    return {"thread_id": thread_id, "observed_at": observed_at, "updated_at": updated_at}


def _last_turn(reply, observed_at):
    result = reply.get("result")
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        return None
    turn = data[0]
    status = turn.get("status")
    if (not isinstance(status, str) or status not in TURN_STATUSES
            or turn.get("itemsView") != "notLoaded" or turn.get("items") != []):
        return None
    started_at = _source_time(turn.get("startedAt"), observed_at)
    completed_at = _source_time(turn.get("completedAt"), observed_at)
    if started_at and completed_at and _time(completed_at) < _time(started_at):
        completed_at = None
    return {"status": status, "started_at": started_at, "completed_at": completed_at,
            "observed_at": observed_at}


class StdioActivityReader:
    """Keep one metadata-only child for sequential service ticks."""

    def __init__(self, executable, timeout=8):
        executable = Path(executable)
        if not executable.is_absolute() or ".." in executable.parts:
            raise ValueError("activity executable must be an explicit absolute path")
        if type(timeout) is not int or not 1 <= timeout <= 60:
            raise ValueError("activity timeout must be an integer between 1 and 60 seconds")
        self.executable = executable
        self.timeout = timeout
        self.process = None
        self.client = None
        self.sequence = 0
        self.workspace = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _start(self, root, deadline):
        command = [str(self.executable), "app-server", "--listen", "stdio://",
                   "-c", "analytics.enabled=false", "-c", 'web_search="disabled"']
        for name in DISABLED_FEATURES:
            command.extend(("--disable", name))
        env = {key: value for key, value in os.environ.items()
               if key in {"HOME", "PATH", "TMPDIR", "LANG"} or key.startswith("LC_")}
        self.process = subprocess.Popen(command, cwd=root, env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)
        self.client = Proxy(self.process, self.timeout)
        self.client.deadline = deadline
        self.workspace = root
        reply, _ = self._call("initialize", {"clientInfo": {
            "name": "project-os-activity", "version": "0.5"}})
        if "result" not in reply:
            raise OSError("activity server initialization failed")
        self.client.send({"method": "initialized"})

    def _call(self, method, params):
        if monotonic() >= self.client.deadline:
            raise TimeoutError("activity read timed out")
        self.sequence += 1
        self.client.send({"id": self.sequence, "method": method, "params": params})
        return self.client.response(self.sequence)

    def close(self):
        if self.client is not None:
            self.client.selector.close()
            self.client = None
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
            self.process = None
        self.workspace = None
        self.sequence = 0

    def collect(self, root, thread_ids=None):
        """Return only registered, allowlisted observations. The caller owns persistence."""
        root = Path(root).resolve(strict=True)
        registered = targets(root)
        ids = registered["thread_ids"]
        if thread_ids is not None:
            requested = set(thread_ids)
            ids = [thread_id for thread_id in ids if thread_id in requested]
        attempted_at = _now()
        samples = []
        if ids:
            deadline = monotonic() + self.timeout
            try:
                if self.process is None or self.process.poll() is not None or self.workspace != root:
                    self.close()
                    self._start(root, deadline)
                else:
                    self.client.deadline = deadline
                # Read activity for every registered ID before optional historical evidence.
                for thread_id in ids:
                    reply, observed_at = self._call("thread/read",
                                                  {"threadId": thread_id, "includeTurns": False})
                    sample = _thread_activity(reply, observed_at, thread_id)
                    if sample is not None:
                        samples.append(sample)
                for sample in samples:
                    reply, observed_at = self._call("thread/turns/list", {
                        "threadId": sample["thread_id"], "limit": 1, "sortDirection": "desc",
                        "itemsView": "notLoaded",
                    })
                    turn = _last_turn(reply, observed_at)
                    if turn is not None:
                        sample["last_turn"] = turn
            except (OSError, ValueError):
                self.close()
        else:
            self.close()
        unavailable = len(ids) - len(samples)
        outcome = ("no_targets" if not ids else "current" if not unavailable
                   else "partial" if samples else "unavailable")
        return {"project_id": registered["project_id"], "source": SOURCE, "last_poll_at": attempted_at,
                "poll_outcome": outcome, "registered": len(ids), "unavailable": unavailable,
                "samples": samples}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--executable", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=8)
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--interval", type=int, default=5)
    args = parser.parse_args(argv)
    if not 1 <= args.samples <= 120 or not 1 <= args.interval <= 60:
        parser.error("samples must be 1 to 120 and interval 1 to 60 seconds")
    try:
        with StdioActivityReader(args.executable, timeout=args.timeout) as reader:
            for index in range(args.samples):
                print(json.dumps(reader.collect(args.root), sort_keys=True), flush=True)
                if index + 1 < args.samples:
                    sleep(args.interval)
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, KeyError, TypeError):
        parser.exit(2, "activity: invalid workspace or reader configuration\n")


if __name__ == "__main__":
    main()
