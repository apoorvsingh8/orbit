"""Detached background runner for the explicitly enabled goal wake (POSIX only).

``start_background`` records the user's explicit enablement through ``goal_wake.start`` and
then makes sure exactly one detached ``python -I -B`` process is looping ``goal_wake.loop``.
The runner is single-instance by the kernel-held ``goal-wake.runner`` lock (released
automatically if the process dies), and it is stopped only through the persisted state
(``goal-wake stop``, expiry or wake limit) or its own SIGTERM/SIGINT handler. No PID is
ever recorded or signalled by this module.
"""

import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from threading import Event

from . import goal_wake
from .model import require, utc_now
from .portability import file_lock
from .service_store import safe_path, timestamp
from .store import Store

STARTUP_TIMEOUT = 15.0
SLICE = 1.0  # a persisted stop/expiry is noticed within this many seconds, even on long intervals
ACQUIRE_ATTEMPTS = 8  # tolerate brief status probes holding the runner lock


def _launch_lock(store):
    return file_lock(goal_wake.paths(store)[0].with_suffix(".launch"))


def log_path(store):
    return safe_path(store.directory / "goal-wake.log")


def _bootstrap():
    return ("import sys; sys.path.insert(0, sys.argv.pop(1));"
            "from project_os.goal_runner import child_main; sys.exit(child_main(sys.argv[1]))")


def spawn(store):
    """Start the detached runner process; the caller must hold the launch lock."""
    package_parent = Path(__file__).resolve().parent.parent
    fd = os.open(log_path(store), os.O_CREAT | os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as log:
        return subprocess.Popen([sys.executable, "-I", "-B", "-c", _bootstrap(), str(package_parent),
                                 str(store.root)], cwd=package_parent, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, start_new_session=True, close_fds=True)


def ensure_runner(store, timeout=STARTUP_TIMEOUT):
    """Return {'runner': 'started'|'already_active'}; raise ValueError if startup fails."""
    require(os.name == "posix", "Background goal wake requires a POSIX host")
    with _launch_lock(store):
        if goal_wake.running(store):
            return {"runner": "already_active"}
        process = spawn(store)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if goal_wake.running(store):
                return {"runner": "started"}
            if process.poll() is not None:
                break
            time.sleep(0.05)
        if process.poll() is None:
            # Our own unconfirmed child only (never a recorded or foreign PID).
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if goal_wake.running(store):
            return {"runner": "already_active"}
        raise ValueError(f"Goal wake runner did not start. See {log_path(store)}")


def start_background(root, args):
    store = Store(root)
    result = goal_wake.manage(root, args)  # validates and persists explicit enablement
    try:
        result.update(ensure_runner(store))
    except (ValueError, OSError):
        goal_wake.stop(store)  # never leave a silently "enabled" state without a runner
        raise
    result["runner_active"] = goal_wake.running(store)
    result["log"] = str(log_path(store))
    return result


def _make_sleep(store, stop_event):
    def sleep(seconds):
        deadline = time.monotonic() + seconds
        while not stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            stop_event.wait(min(SLICE, remaining))
            try:
                state = goal_wake.load(store)
            except (ValueError, OSError):
                continue
            if (state is None or not state["enabled"]
                    or timestamp(state["expires_at"]) <= timestamp(utc_now())):
                stop_event.set()
    return sleep


def child_main(root):
    """Entry point of the detached process."""
    store = Store(root)
    stop_event = Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop_event.set())
    sleeper = _make_sleep(store, stop_event)
    for attempt in range(ACQUIRE_ATTEMPTS):
        try:
            outcome = goal_wake.loop(store, stop_event, sleep=sleeper)
        except ValueError as error:
            if "already active" not in str(error):
                print(f"goal wake runner failed: {error}", flush=True)
                return 1
            if attempt + 1 == ACQUIRE_ATTEMPTS:
                print("goal wake runner already active; exiting", flush=True)
                return 0
            time.sleep(0.25)
            continue
        print(f"goal wake runner finished after {outcome['cycles']} cycle(s)", flush=True)
        return 0
    return 0
