"""Regression checks for the persisted host activity projection."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from project_os import host_activity
from project_os.service_store import ServiceJournal, replace


ROOT = Path(__file__).resolve().parents[1]
FIRST = "00000000-0000-4000-8000-000000000001"
SECOND = "00000000-0000-4000-8000-000000000002"
UNREGISTERED = "00000000-0000-4000-8000-000000000003"


class ActivityTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory(dir=ROOT)
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.journal = ServiceJournal(self.root)
        self.journal.store.transact(
            lambda _: ("project.created", {"id": "activity-test", "mode": "init"}), creating=True,
        )
        target = self.root / "registry" / "workstreams.yaml"
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps({"workstreams": [{"thread_ref": x} for x in (FIRST, SECOND)]}),
                          encoding="utf-8")
        self.journal.prepare()
        replace(self.journal.path / "config.json", {"schema_version": 1, "host_activity": {
            "executable": "/fixture/codex", "interval_seconds": 15,
        }})
        self.now = datetime(2026, 12, 15, 0, 0, 0, tzinfo=timezone.utc)
        self.source = self.now - timedelta(days=1)

    def poll(self, rows, **options):
        self.now += timedelta(seconds=15)

        def sample(_root, ids, **_config):
            self.assertEqual(ids, [FIRST, SECOND])
            return [{"thread_id": key, "updated_at": host_activity.canonical(updated),
                     "observed_at": host_activity.canonical(self.now), "raw": "never retained"}
                    for key, updated in rows]

        return host_activity.poll_activity(self.journal, sampler=sample,
                                           clock=lambda: host_activity.canonical(self.now), **options)

    def summary(self):
        return host_activity.summary(self.journal, host_activity.canonical(self.now), 30)

    def test_continuity_is_bound_to_the_running_monitor(self):
        rows = [(FIRST, self.source), (SECOND, self.source)]
        with host_activity.running(self.journal) as run_id:
            self.poll(rows, run_id=run_id)
            self.assertFalse(self.summary()["continuous"])
            self.poll(rows, run_id=run_id)
            self.assertTrue(self.summary()["continuous"])
        self.assertEqual(self.summary()["fresh"], 2)
        self.assertFalse(self.summary()["continuous"])
        with host_activity.running(self.journal) as run_id:
            self.assertFalse(self.summary()["continuous"])
            self.poll(rows, run_id=run_id)
            self.assertEqual(self.summary()["consecutive_unattended_polls"], 1)
            self.poll(rows, run_id=run_id)
            self.assertTrue(self.summary()["continuous"])
            self.poll(rows, force=True)
            self.assertFalse(self.summary()["continuous"])

    def test_activity_observation_failure_and_source_age_remain_distinct(self):
        with host_activity.running(self.journal) as run_id:
            self.poll([(FIRST, self.source), (SECOND, self.source)], run_id=run_id)
            original = self.summary()["threads"][0]
            advanced = self.source + timedelta(seconds=1)
            self.poll([(FIRST, advanced), (SECOND, self.source - timedelta(seconds=1)),
                       (UNREGISTERED, advanced)], run_id=run_id)
            partial = self.summary()
            self.assertEqual(partial["poll_outcome"], "partial")
            self.assertEqual(partial["threads"][0]["previous_update"]["updated_at"], original["updated_at"])
            self.assertEqual(partial["threads"][1]["observed_at"], original["observed_at"])
            self.poll([], run_id=run_id)
            failed = self.summary()
            self.assertEqual((failed["poll_outcome"], failed["fresh"], failed["stale"]), ("unavailable", 1, 1))
            self.assertFalse(failed["continuous"])
            self.assertNotIn("never retained", json.dumps(failed))
            self.assertNotIn(UNREGISTERED, json.dumps(failed))
            self.poll([(FIRST, advanced), (SECOND, self.source)], run_id=run_id)
            recovered = self.summary()
            self.assertEqual(recovered["last_availability_change"]["from"], "unavailable")
            self.assertEqual(recovered["fresh"], 2)
            self.assertEqual(recovered["threads"][0]["updated_at"], host_activity.canonical(advanced))
