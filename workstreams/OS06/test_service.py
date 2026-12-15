from copy import deepcopy
import json
from pathlib import Path
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from workstreams.OS06.service import evaluate_tick, run_loop, status_at


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent


def at(seconds):
    return f"2026-01-01T00:{seconds // 60:02d}:{seconds % 60:02d}Z"


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.task = {"id": "task-1", "status": "assigned", "agent": "agent-1",
                     "claim": "3", "heartbeat_at": at(0), "stale": False}
        self.report = {"project": "demo", "tasks": [self.task]}
        self.config = {"stale_after_seconds": 20, "observation_max_age_seconds": 10}

    def tick(self, seconds, checkpoint=None):
        return evaluate_tick(self.report, now=at(seconds), config=self.config, checkpoint=checkpoint)

    def test_pending_action_survives_serialized_checkpoint_restart(self):
        initial = self.tick(19)
        self.assertEqual(initial["proposals"], [])
        first = self.tick(20, initial["checkpoint"])
        proposal, = first["proposals"]
        key = proposal["id"]
        self.assertEqual(first["new_proposal_ids"], [key])
        checkpoint = json.loads(json.dumps(first["checkpoint"]))
        resumed = self.tick(21, checkpoint)
        self.assertEqual(resumed["proposals"], [proposal])
        self.assertEqual(resumed["checkpoint"]["pending_actions"][key]["first_seen_at"], at(20))
        self.assertEqual(resumed["new_proposal_ids"], [])
        self.assertEqual(resumed["withdrawn_proposal_ids"], [])

    def test_heartbeat_and_reassignment_withdraw_old_actions(self):
        first = self.tick(20)
        old, = first["proposals"]
        self.task["heartbeat_at"] = at(15)
        refreshed = self.tick(21, first["checkpoint"])
        self.assertEqual(refreshed["withdrawn_proposal_ids"], [old["id"]])
        self.assertEqual(refreshed["checkpoint"]["pending_actions"], {})
        self.task["claim"] = "8"
        current = self.tick(35, refreshed["checkpoint"])
        new, = current["proposals"]
        self.assertEqual(new["claim"], "8")
        self.assertNotEqual(new["id"], old["id"])
        self.task.update(status="completed")
        finished = self.tick(36, current["checkpoint"])
        self.assertEqual(finished["withdrawn_proposal_ids"], [new["id"]])
        self.assertEqual(finished["proposals"], [])

    def test_policy_change_does_not_reemit_same_proposal(self):
        first = self.tick(20)
        self.config["stale_after_seconds"] = 40
        withdrawn = self.tick(21, first["checkpoint"])
        self.assertEqual(withdrawn["withdrawn_proposal_ids"], first["new_proposal_ids"])
        restored = self.tick(40, withdrawn["checkpoint"])
        self.assertEqual(restored["proposals"], first["proposals"])
        self.assertEqual(restored["new_proposal_ids"], [])

    def test_freshness_only_uses_source_timestamp(self):
        self.report["workstreams"] = [
            {"id": "older", "thread_observed_at": at(10), "thread_status": "active",
             "thread_flags": ["waitingOnApproval"]},
            {"id": "recent", "thread_observed_at": at(11), "thread_status": "active"},
            {"id": "missing", "thread_observed_at": None},
            {"id": "future", "thread_observed_at": at(21)},
        ]
        original = deepcopy(self.report)
        view = self.tick(20)["workstreams"]
        self.assertEqual([row["observation_freshness"] for row in view],
                         ["stale", "current", "unobserved", "stale"])
        self.assertEqual(view[0]["thread_flags"], ["waitingOnApproval"])
        self.assertEqual(view[0]["thread_observed_at"], at(10))
        self.assertEqual(self.report, original)

    def test_stale_view_preserves_last_tick_and_proposal(self):
        status = self.tick(20)["status"]
        self.assertEqual(status_at(None, now=at(20))["status"], "not_started")
        self.assertEqual(status_at(status, now=at(64))["status"], "current")
        stale = status_at(status, now=at(65))
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(stale["last_tick_at"], at(20))
        self.assertEqual(stale["proposals"], status["proposals"])
        self.assertEqual(status["status"], "current")
        stopped = {**stale, "status": "stopped"}
        self.assertEqual(status_at(stopped, now=at(100))["status"], "stopped")

    def test_incompatible_checkpoint_and_backward_clock(self):
        previous = self.tick(21)["checkpoint"]
        with self.assertRaisesRegex(ValueError, "precedes"):
            self.tick(20, previous)
        with self.assertRaisesRegex(ValueError, "different project"):
            self.tick(22, {**previous, "project": "other"})

    def test_modes_remain_advisory(self):
        observed = self.tick(20)
        self.config["mode"] = "execute"
        candidate = self.tick(20)
        self.assertEqual(observed["proposals"], candidate["proposals"])
        self.assertEqual(observed["checkpoint"], candidate["checkpoint"])
        self.assertEqual(candidate["status"]["mode"], "execute")
        self.assertEqual(candidate["proposals"][0]["kind"], "reconcile_stale_claim")
        self.assertEqual(self.task["status"], "assigned")

    def test_loop_fixed_delay_sensible_bounds_and_error_exit(self):
        calls = []

        class Stop:
            def is_set(self):
                return False

            def wait(self, seconds):
                calls.append(seconds)
                return len(calls) == 4

        stop = Stop()
        run_loop(lambda: calls.append("tick"), stop=stop, interval_seconds=15)
        self.assertEqual(calls, ["tick", 15, "tick", 15])
        for value in (0, True, 301):
            with self.subTest(value=value), self.assertRaises(ValueError):
                run_loop(lambda: self.fail("invalid interval ticked"), stop=stop,
                         interval_seconds=value)
        with self.assertRaisesRegex(RuntimeError, "failed before save"):
            def fail():
                raise RuntimeError("failed before save")
            run_loop(fail, stop=stop)
        self.assertEqual(calls, ["tick", 15, "tick", 15])

    @unittest.skipUnless(sys.platform in ("darwin", "linux"), "POSIX service runner")
    def test_runner_exclusive_and_reacquires_after_kill(self):
        with TemporaryDirectory(dir=HERE) as directory:
            run = [sys.executable, "-B", "-c", """
from pathlib import Path
import sys
from workstreams.OS06.service import runner_lock
with runner_lock(Path(sys.argv[1]) / "runner.sqlite3"):
    print('locked', flush=True)
    if sys.argv[2] == 'hold':
        sys.stdin.readline()
""", directory]
            with subprocess.Popen(run + ["hold"], cwd=ROOT, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as first:
                try:
                    self.assertTrue(select.select([first.stdout], [], [], 5)[0], "runner did not start")
                    self.assertEqual(first.stdout.readline().strip(), "locked")
                    blocked = subprocess.run(run + ["exit"], cwd=ROOT, text=True,
                                             capture_output=True, timeout=5)
                    self.assertNotEqual(blocked.returncode, 0)
                    self.assertIn("Another service runner", blocked.stderr)
                finally:
                    first.kill()
                    first.wait(timeout=5)
            restarted = subprocess.run(run + ["exit"], cwd=ROOT, text=True,
                                       capture_output=True, timeout=5)
            self.assertEqual(restarted.returncode, 0, restarted.stderr)
            self.assertEqual(restarted.stdout.strip(), "locked")


if __name__ == "__main__":
    unittest.main()
