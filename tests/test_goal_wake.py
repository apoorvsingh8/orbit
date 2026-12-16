"""Isolated regression tests for the durable goal wake. No providers, services or network."""

from datetime import datetime, timedelta, timezone
import tempfile
import unittest
from unittest import mock

from project_os import goal_wake, orchestrator
from project_os.store import Store


def stamp(delta=0):
    moment = datetime.now(timezone.utc) + timedelta(seconds=delta)
    return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")


class GoalWakeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(self.directory.name)
        self.store.prepare(creating=True)
        self.ticks = []
        patch = mock.patch.object(orchestrator, "tick", self.fake_tick)
        patch.start()
        self.addCleanup(patch.stop)

    def fake_tick(self, store, identity, steps=1, **options):
        self.ticks.append((identity, options.get("scheduled")))
        row = orchestrator.lookup(store, identity)
        return orchestrator.mutate(store, identity, lambda current: orchestrator.event(current, "step") or current)

    def run_row(self, identity, status="ready", approved=True, expires=3600, pending=None):
        def create(_):
            row = {"schema_version": 1, "id": identity, "status": status, "pending": pending,
                   "events": [], "updated_at": stamp(), "policy": {}}
            if approved:
                row["approval"] = {"digest": "x", "expires": stamp(expires)}
            return row
        orchestrator.mutate(self.store, identity, create)

    def start(self, **options):
        return goal_wake.start(self.store, confirm=True, **options)

    def test_requires_explicit_enable_and_never_runs_unenabled(self):
        self.run_row("a")
        with self.assertRaises(ValueError):
            goal_wake.start(self.store, confirm=False)
        self.assertEqual(goal_wake.wake(self.store)["reason"], "not_enabled")
        self.assertEqual(self.ticks, [])

    def test_only_authorized_ready_runs_advance(self):
        self.run_row("ok")
        self.run_row("unapproved", approved=False)
        self.run_row("expired", expires=-5)
        self.run_row("held", status="held")
        self.run_row("busy", pending={"id": "op"})
        self.start()
        result = goal_wake.wake(self.store)
        self.assertEqual(result["advanced"], ["ok"])
        self.assertEqual(result["skipped"], {"expired": "approval_expired", "busy": "operation_pending"})
        self.assertEqual(self.ticks, [("ok", True)])

    def test_interval_prevents_duplicate_dispatch(self):
        self.run_row("a")
        self.start(interval=60)
        self.assertTrue(goal_wake.wake(self.store)["woke"])
        self.assertEqual(goal_wake.wake(self.store)["reason"], "not_due")
        self.assertEqual(len(self.ticks), 1)
        later = stamp(61)
        self.assertTrue(goal_wake.wake(self.store, now=later)["woke"])

    def test_concurrent_wake_lease_blocks_second_wake(self):
        self.run_row("a")
        self.start()
        from project_os.portability import file_lock
        with file_lock(goal_wake.paths(self.store)[0].with_suffix(".wake")):
            self.assertEqual(goal_wake.wake(self.store, force=True)["reason"], "wake_in_progress")
        self.assertEqual(self.ticks, [])

    def test_pause_resume_and_service_guard(self):
        self.run_row("a")
        self.start()
        goal_wake.pause(self.store, True)
        self.assertEqual(goal_wake.wake(self.store, force=True)["reason"], "paused")
        self.assertTrue(goal_wake.paused(self.store.root))
        self.assertEqual(orchestrator.tick_due(self.store.root), 0)
        self.assertEqual(self.ticks, [])
        goal_wake.pause(self.store, False)
        self.assertFalse(goal_wake.paused(self.store.root))
        self.assertTrue(goal_wake.wake(self.store, force=True)["woke"])

    def test_stop_is_durable_and_status_reports_it(self):
        self.run_row("a")
        self.start()
        self.assertEqual(goal_wake.public(self.store, goal_wake.load(self.store))["state"], "enabled")
        view = goal_wake.stop(self.store)
        self.assertEqual((view["state"], view["stop_reason"]), ("stopped", "operator_stopped"))
        self.assertEqual(goal_wake.wake(self.store, force=True)["reason"], "not_enabled")
        self.assertEqual(self.ticks, [])

    def test_dependencies_gate_runs(self):
        self.run_row("first")
        self.run_row("second")
        self.start(after=["second:first"])
        result = goal_wake.wake(self.store)
        self.assertEqual(result["selected"], ["first"])
        self.assertEqual(result["skipped"], {"second": "dependency_incomplete"})
        orchestrator.mutate(self.store, "first", lambda row: {**row, "status": "completed"})
        again = goal_wake.wake(self.store, force=True)
        self.assertEqual(again["selected"], ["second"])

    def test_cyclic_or_self_dependencies_rejected(self):
        for after in (["a:a"], ["a:b", "b:a"], ["bad"]):
            with self.assertRaises(ValueError):
                self.start(after=after)

    def test_fair_rotation_under_run_limit(self):
        for name in ("a", "b", "c"):
            self.run_row(name)
        self.start(max_runs=2)
        seen = []
        for _ in range(3):
            seen.append(goal_wake.wake(self.store, force=True)["selected"])
        self.assertEqual(seen, [["a", "b"], ["c", "a"], ["b", "c"]])

    def test_scope_limits_runs(self):
        self.run_row("a")
        self.run_row("b")
        self.start(runs=["b"])
        self.assertEqual(goal_wake.wake(self.store)["selected"], ["b"])

    def test_wake_limit_and_expiry_disable_automatically(self):
        self.run_row("a")
        self.start(max_wakes=1)
        goal_wake.wake(self.store, force=True)
        self.assertEqual(goal_wake.wake(self.store, force=True)["reason"], "wake_limit_reached")
        self.assertFalse(goal_wake.load(self.store)["enabled"])
        self.start(hours=1)
        self.assertEqual(goal_wake.wake(self.store, now=stamp(3 * 3600), force=True)["reason"], "expired")

    def test_bounds_validated(self):
        for options in ({"interval": 1}, {"max_runs": 0}, {"max_runs": True}, {"hours": 10000}, {"max_wakes": 0}):
            with self.assertRaises(ValueError):
                self.start(**options)

    def test_approvals_are_never_created_or_renewed(self):
        self.run_row("expired", expires=-5)
        self.run_row("unapproved", approved=False)
        self.start()
        goal_wake.wake(self.store)
        self.assertEqual(self.ticks, [])
        self.assertIsNone(orchestrator.lookup(self.store, "unapproved").get("approval"))
        self.assertEqual(orchestrator.lookup(self.store, "expired")["status"], "ready")

    def test_loop_stops_when_disabled_and_rejects_second_runner(self):
        from threading import Event
        self.run_row("a")
        self.start(interval=15)
        stop = Event()

        def sleeping(_seconds):
            goal_wake.stop(self.store)

        result = goal_wake.loop(self.store, stop, sleep=sleeping)
        self.assertEqual(result["cycles"], 2)
        self.assertEqual(len(self.ticks), 1)
        from project_os.portability import file_lock
        with file_lock(goal_wake.paths(self.store)[2]):
            with self.assertRaises(ValueError):
                goal_wake.loop(self.store, stop)


class ServiceIntegrationTests(unittest.TestCase):
    """Service/limit/fail-safe integration tests sharing the GoalWakeTests fixture helpers."""

    setUp = GoalWakeTests.setUp
    fake_tick = GoalWakeTests.fake_tick
    run_row = GoalWakeTests.run_row
    start = GoalWakeTests.start

    def test_no_fixed_run_limit_and_optional_lower_cap(self):
        names = [f"r{index}" for index in range(11)]
        for name in names:
            self.run_row(name)
        self.start()
        self.assertEqual(len(goal_wake.wake(self.store, force=True)["selected"]), 11)
        self.assertEqual(len(goal_wake.wake(self.store, force=True, limit=3)["selected"]), 3)
        self.assertIsNone(goal_wake.load(self.store)["max_runs_per_wake"])
        goal_wake.start(self.store, confirm=True, max_runs=2)
        self.assertEqual(len(goal_wake.wake(self.store, force=True, limit=5)["selected"]), 2)

    def test_service_tick_never_configured_keeps_legacy(self):
        self.run_row("a")
        self.run_row("b")
        self.assertEqual(orchestrator.tick_due(self.store.root), 2)
        self.assertEqual(orchestrator.tick_due(self.store.root, limit=1), 1)

    def test_service_tick_honors_scope_dependencies_interval_and_single_dispatch(self):
        for name in ("first", "second", "other"):
            self.run_row(name)
        self.start(runs=["first", "second"], after=["second:first"], interval=60)
        self.assertEqual(orchestrator.tick_due(self.store.root), 1)
        self.assertEqual([item[0] for item in self.ticks], ["first"])
        self.assertEqual(orchestrator.tick_due(self.store.root), 0)  # not due: no second dispatch
        self.assertEqual(goal_wake.wake(self.store)["reason"], "not_due")
        self.assertEqual(len(self.ticks), 1)

    def test_service_tick_fails_safe_when_stopped_expired_or_invalid(self):
        self.run_row("a")
        self.start()
        goal_wake.stop(self.store)
        self.assertEqual(orchestrator.tick_due(self.store.root), 0)
        self.start()
        goal_wake.mutate(self.store, lambda state: {**state, "interval_seconds": "bad"})
        self.assertEqual(orchestrator.tick_due(self.store.root), 0)
        self.assertEqual(goal_wake.wake(self.store, force=True)["reason"], "invalid_state")
        self.assertTrue(goal_wake.paused(self.store.root))
        self.assertEqual(self.ticks, [])
        self.start(hours=1)
        self.assertEqual(goal_wake.wake(self.store, now=stamp(7200))["reason"], "expired")
        self.assertEqual(orchestrator.tick_due(self.store.root), 0)

    def test_paused_fails_closed_on_malformed_or_unknown_state(self):
        self.assertFalse(goal_wake.paused(self.store.root))  # never configured
        self.start()
        self.assertFalse(goal_wake.paused(self.store.root))
        goal_wake.pause(self.store, True)
        self.assertTrue(goal_wake.paused(self.store.root))
        goal_wake.pause(self.store, False)
        for change in ({"interval_seconds": "bad"}, {"max_runs_per_wake": 0},
                       {"expires_at": "garbage"}):
            goal_wake.mutate(self.store, lambda state, change=change: {**state, **change})
            self.assertTrue(goal_wake.paused(self.store.root), change)
            self.assertFalse(goal_wake.wake(self.store, force=True)["woke"])
            self.start()
        self.assertEqual(self.ticks, [])

    def test_cli_max_runs_defaults_to_no_cap(self):
        from project_os.__main__ import parser as build_parser
        cli = build_parser()
        parsed = cli.parse_args(["goal-wake", "start", "--confirm-user-enabled"])
        self.assertIsNone(parsed.max_runs)
        self.assertEqual(cli.parse_args(["goal-wake", "start", "--max-runs", "3"]).max_runs, 3)

    def test_duplicate_start_is_safe(self):
        for name in ("a", "b", "c"):
            self.run_row(name)
        self.start()
        self.assertEqual(len(goal_wake.wake(self.store, force=True)["selected"]), 3)
        before = dict(goal_wake.load(self.store)["runs"])
        self.start()  # restart keeps rotation history, resets counters, never dispatches
        state = goal_wake.load(self.store)
        self.assertEqual(state["runs"], before)
        self.assertEqual((state["wakes"], len(self.ticks)), (0, 3))
        self.assertEqual(goal_wake.wake(self.store)["woke"], True)
        self.assertEqual(goal_wake.wake(self.store)["reason"], "not_due")
        self.assertEqual(len(self.ticks), 6)

    def test_stop_during_dispatch_prevents_next_run(self):
        self.run_row("a")
        self.run_row("b")
        self.start()
        original = self.fake_tick

        def stopping(store, identity, steps=1, **options):
            original(store, identity, steps, **options)
            goal_wake.stop(store)
            return orchestrator.lookup(store, identity)

        with mock.patch.object(orchestrator, "tick", stopping):
            goal_wake.wake(self.store, force=True)
        self.assertEqual(len(self.ticks), 1)

    def test_public_includes_scope_and_run_title_and_approval_expiry(self):
        self.run_row("a")
        view = goal_wake.start(self.store, confirm=True, runs=["a"])
        self.assertEqual(view["scope"], ["a"])
        self.assertEqual(goal_wake.public(self.store, None)["state"], "never_enabled")
        row = orchestrator.lookup(self.store, "a")
        shown = orchestrator.public({**row, "goal": "SECRET GOAL", "messages": [], "questions": [], "tasks": {},
                                     "receipts": [], "attention": None, "repair_count": 0, "revision": 1,
                                     "project": "p", "repository_id": "root", "phase": "planning"})
        self.assertEqual(shown["approval_expires"], row["approval"]["expires"])
        self.assertIsNone(shown["title"])
        self.assertNotIn("SECRET GOAL", str(shown))
        with self.assertRaises(ValueError):
            orchestrator.display_title("multi\nline")
        self.assertEqual(orchestrator.display_title("Ship it"), "Ship it")


if __name__ == "__main__":
    unittest.main()
