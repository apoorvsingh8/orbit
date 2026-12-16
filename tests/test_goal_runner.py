"""Isolated end-to-end tests for the detached goal wake runner. No providers, services or network."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from project_os import goal_runner, goal_wake
from project_os.store import Store

REPO = Path(__file__).resolve().parent.parent


def wait_for(check, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.1)
    return False


@unittest.skipUnless(os.name == "posix", "background runner is POSIX only")
class GoalRunnerEndToEnd(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(self.directory.name)
        self.store.prepare(creating=True)
        self.addCleanup(self.shutdown)

    def shutdown(self):
        try:
            if goal_wake.load(self.store) is not None:
                goal_wake.stop(self.store)
        except (ValueError, OSError):
            return
        wait_for(lambda: not goal_wake.running(self.store))

    def orbit(self, *arguments):
        env = {key: value for key, value in os.environ.items() if not key.startswith("PROJECT_OS")}
        env["PYTHONPATH"] = str(REPO)
        done = subprocess.run([sys.executable, "-B", "-m", "project_os", "--root", self.directory.name,
                               *arguments], cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
        return done

    def test_background_requires_explicit_confirmation(self):
        done = self.orbit("goal-wake", "start", "--background")
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(goal_wake.running(self.store))
        self.assertIsNone(goal_wake.load(self.store))

    def test_detached_runner_survives_cli_wakes_once_and_stops_on_flag(self):
        done = self.orbit("goal-wake", "start", "--background", "--confirm-user-enabled", "--interval", "86400")
        self.assertEqual(done.returncode, 0, done.stderr)
        started = json.loads(done.stdout)
        self.assertEqual(started["runner"], "started")
        # The launching CLI has exited; the runner must still be alive and have woken immediately.
        self.assertTrue(goal_wake.running(self.store))
        self.assertTrue(wait_for(lambda: (goal_wake.load(self.store) or {}).get("wakes", 0) >= 1))

        # A second start must reuse the single runner instead of competing with it.
        again = self.orbit("goal-wake", "start", "--background", "--confirm-user-enabled", "--interval", "86400")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["runner"], "already_active")
        with self.assertRaises(ValueError):
            goal_wake.loop(self.store, __import__("threading").Event(), sleep=lambda _: None)

        # Stop is a persisted flag; even with a one-day interval the runner exits promptly.
        stopped = self.orbit("goal-wake", "stop")
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertTrue(wait_for(lambda: not goal_wake.running(self.store), 15))
        self.assertEqual(goal_wake.load(self.store)["stop_reason"], "operator_stopped")

    def test_runner_wakes_repeatedly_and_exits_if_started_disabled(self):
        goal_wake.start(self.store, confirm=True, interval=goal_wake.MIN_INTERVAL)
        goal_wake.mutate(self.store, lambda state: {**state, "interval_seconds": 1})
        self.assertEqual(goal_runner.ensure_runner(self.store)["runner"], "started")
        self.assertEqual(goal_runner.ensure_runner(self.store)["runner"], "already_active")
        self.assertTrue(wait_for(lambda: goal_wake.load(self.store)["wakes"] >= 3))
        goal_wake.stop(self.store)
        self.assertTrue(wait_for(lambda: not goal_wake.running(self.store), 15))
        count = goal_wake.load(self.store)["wakes"]
        time.sleep(2.5)
        self.assertEqual(goal_wake.load(self.store)["wakes"], count)

        # Started against a disabled state, a new runner verifies and exits instead of looping.
        process = goal_runner.spawn(self.store)
        self.assertEqual(process.wait(timeout=20), 0)
        self.assertFalse(goal_wake.running(self.store))
        self.assertIn("finished", Path(goal_runner.log_path(self.store)).read_text())


if __name__ == "__main__":
    unittest.main()
