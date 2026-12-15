import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from project_os.model import monitor as baseline_monitor
from workstreams.OS06.monitor import evaluate, recovery_proposals


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent


def at(seconds):
    return f"2026-01-01T00:{seconds // 60:02d}:{seconds % 60:02d}Z"


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads((HERE / "example-spec.yaml").read_text())
        self.events = json.loads((HERE / "example-events.yaml").read_text())

    def append(self, seconds, kind, **data):
        self.events.append({"schema_version": 1, "sequence": len(self.events) + 1,
                            "at": at(seconds), "kind": kind, "data": data})

    def item_event(self, seconds, kind, attempt=1, **data):
        self.append(seconds, kind, item_id="gap-01", attempt=attempt, **data)

    def evaluate(self, seconds, checkpoint=None):
        return evaluate(self.spec, self.events, as_of=at(seconds), checkpoint=checkpoint)

    def item_action(self, seconds):
        return self.evaluate(seconds)["decision"]["items"][0]["kind"]

    def test_stale_session_resume_and_late_success(self):
        checkpoint = self.evaluate(59)["checkpoint"]
        self.assertEqual(self.item_action(59), "wait_for_session")
        resumed = self.evaluate(60, checkpoint)
        self.assertEqual(resumed["decision"]["items"][0]["kind"], "reconcile")
        self.assertEqual(resumed, self.evaluate(60))
        self.item_event(61, "attempt_succeeded", session_id="offline-session-1", result_ref="result")
        self.assertEqual(self.evaluate(61, checkpoint), self.evaluate(61))
        self.assertEqual(self.item_action(61), "verify")
        self.item_event(62, "verification_recorded", verdict="pass", evidence_ref="evidence")
        self.assertEqual(self.evaluate(62)["decision"]["status"], "complete")

    def test_retry_wait_attempt_fencing_and_exhaustion(self):
        self.item_event(61, "attempt_failed", session_id="offline-session-1",
                        failure_ref="reconciled-abandonment", retryable=True)
        self.assertEqual(self.item_action(70), "wait_for_retry")
        self.assertEqual(self.item_action(71), "retry")
        premature = {"item_id": "gap-01", "attempt": 2, "session_id": "offline-session-2"}
        self.append(70, "attempt_started", **premature)
        with self.assertRaisesRegex(ValueError, "not eligible"):
            self.evaluate(70)
        self.events.pop()
        self.append(71, "attempt_started", **premature)
        self.item_event(72, "heartbeat", session_id="offline-session-1")
        with self.assertRaisesRegex(ValueError, "running attempt"):
            self.evaluate(72)
        self.events.pop()
        self.item_event(72, "attempt_succeeded", attempt=2, session_id="offline-session-2",
                        result_ref="result")
        self.item_event(73, "verification_recorded", attempt=2, verdict="fail",
                        evidence_ref="failed-check", retryable=True)
        self.assertEqual(self.evaluate(100)["decision"]["status"], "blocked")

    def test_replay_safety_and_permanent_failure(self):
        self.item_event(61, "attempt_failed", session_id="offline-session-1",
                        failure_ref="reconciled-abandonment", retryable=True)
        self.spec["items"][0]["replay_safe"] = False
        self.assertEqual(self.item_action(71), "blocked_failure")
        self.spec["items"][0]["replay_safe"] = True
        self.events[-1]["data"]["retryable"] = False
        self.assertEqual(self.item_action(71), "blocked_failure")

    def test_question_scope_and_resume(self):
        self.events.clear()
        self.spec["items"].append({**self.spec["items"][0], "id": "gap-02"})
        self.append(0, "question_opened", question_id="q1", item_id="gap-01", question="Proceed?")
        result = self.evaluate(80)
        self.assertEqual([item["kind"] for item in result["decision"]["items"]],
                         ["wait_for_answer", "start"])
        self.append(81, "question_answered", question_id="q1", answer_ref="decision-01")
        self.assertEqual(self.evaluate(81, result["checkpoint"]), self.evaluate(81))
        self.assertEqual(self.item_action(81), "start")
        self.append(82, "question_opened", question_id="q2", question="Global decision?")
        self.assertEqual(self.evaluate(90)["decision"]["status"], "waiting")

    def test_open_global_question_delays_completion(self):
        self.item_event(1, "attempt_succeeded", session_id="offline-session-1", result_ref="result")
        self.item_event(2, "verification_recorded", verdict="pass", evidence_ref="evidence")
        self.append(3, "question_opened", question_id="q1", question="Release now?")
        self.assertEqual(self.evaluate(3)["decision"]["status"], "waiting")
        self.append(4, "question_answered", question_id="q1", answer_ref="decision-01")
        self.assertEqual(self.evaluate(4)["decision"]["status"], "complete")

    def test_heartbeat_resets_staleness_and_wrong_session_rejected(self):
        self.item_event(59, "heartbeat", session_id="wrong")
        with self.assertRaisesRegex(ValueError, "session mismatch"):
            self.evaluate(59)
        self.events[-1]["data"]["session_id"] = "offline-session-1"
        self.assertEqual(self.item_action(118), "wait_for_session")
        self.assertEqual(self.item_action(119), "reconcile")

    def test_deadline_and_explicit_stop(self):
        self.spec["deadline"] = at(60)
        self.assertEqual(self.evaluate(60)["decision"]["reason"], "deadline_reached")
        self.append(59, "stop_requested")
        self.assertEqual(self.evaluate(60)["decision"]["reason"], "stop_requested")
        self.item_event(61, "heartbeat", session_id="offline-session-1")
        with self.assertRaisesRegex(ValueError, "final event"):
            self.evaluate(61)

    def test_checkpoint_integrity_and_time_ordering(self):
        checkpoint = self.evaluate(60)["checkpoint"]
        with self.assertRaisesRegex(ValueError, "precedes checkpoint"):
            self.evaluate(59, checkpoint)
        self.events[0]["data"]["session_id"] = "edited"
        with self.assertRaisesRegex(ValueError, "checkpoint prefix"):
            self.evaluate(60, checkpoint)
        self.events[0]["data"]["session_id"] = "offline-session-1"
        self.spec["stale_after_seconds"] = 30
        with self.assertRaisesRegex(ValueError, "spec mismatch"):
            self.evaluate(60, checkpoint)
        corrupt = copy.deepcopy(checkpoint)
        corrupt["data"]["state"]["stopped"] = True
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.evaluate(60, corrupt)

    def test_journal_rejects_wrong_sequence_future_and_out_of_order_events(self):
        self.item_event(2, "heartbeat", session_id="offline-session-1")
        with self.assertRaisesRegex(ValueError, "later than"):
            self.evaluate(1)
        self.item_event(1, "heartbeat", session_id="offline-session-1")
        with self.assertRaisesRegex(ValueError, "time ordered"):
            self.evaluate(2)
        self.events[-1]["sequence"] = 2
        with self.assertRaisesRegex(ValueError, "sequence"):
            self.evaluate(2)

    def test_baseline_report_yields_stable_claim_bound_proposals(self):
        state = {"project": {"id": "demo"}, "tasks": {
            "task-01": {"id": "task-01", "status": "assigned", "assignment": {
                "agent": "agent-1", "claim": "7", "heartbeat_at": at(0)
            }}
        }}
        unchanged = copy.deepcopy(state)
        before = baseline_monitor(state, at(59), 60)
        report = baseline_monitor(state, at(60), 60)
        self.assertEqual(recovery_proposals(before), [])
        proposal, = recovery_proposals(report)
        self.assertEqual(proposal["claim"], "7")
        self.assertEqual(proposal["id"], recovery_proposals(baseline_monitor(state, at(80), 60))[0]["id"])
        self.assertEqual(state, unchanged)
        assignment = state["tasks"]["task-01"]["assignment"]
        assignment["heartbeat_at"] = at(10)
        renewed, = recovery_proposals(baseline_monitor(state, at(80), 60))
        self.assertNotEqual(renewed["id"], proposal["id"])

    def test_cli_checkpoint_round_trip(self):
        with TemporaryDirectory(dir=HERE) as temporary:
            checkpoint = Path(temporary) / "checkpoint.yaml"
            command = [sys.executable, "-B", str(HERE / "monitor.py"),
                       str(HERE / "example-spec.yaml"), str(HERE / "example-events.yaml")]
            first = subprocess.run(command + ["--as-of", at(59), "--write-checkpoint", str(checkpoint)],
                                   cwd=ROOT, text=True, capture_output=True, check=True)
            self.assertEqual(json.loads(first.stdout)["checkpoint"], json.loads(checkpoint.read_text()))
            second = subprocess.run(command + ["--as-of", at(60), "--resume", str(checkpoint)],
                                    cwd=ROOT, text=True, capture_output=True, check=True)
            self.assertEqual(json.loads(second.stdout), self.evaluate(60))


if __name__ == "__main__":
    unittest.main()
