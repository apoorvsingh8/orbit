from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os.service_store import ServiceJournal, replace
from project_os.store import Store
from workstreams.OS03.project_registry import ProjectRegistry


def initialize(path, project_id):
    path.mkdir()
    Store(path).transact(lambda _: ("project.created", {"id": project_id, "mode": "init"}), creating=True)
    return path


def workload(root, title, token_limit):
    store = Store(root)
    actions = (
        ("task.added", {"id": "task", "title": title, "dependencies": [], "capabilities": [], "scopes": []}),
        ("agent.registered", {"id": "worker", "capabilities": []}),
        ("task.assigned", {"task": "task", "agent": "worker"}),
    )
    for action in actions:
        store.transact(lambda _: action)
    journal = ServiceJournal(root)
    journal.prepare()
    replace(journal.path / "config.json", {
        "schema_version": 1,
        "limits": {"cost_microusd": 0, "tokens": token_limit, "wall_seconds": 0, "slots": 0},
    })
    journal.update(lambda _: ("queued", {
        "id": "job", "digest": title, "spec": {"task": "task", "claim": "4"},
    }))


class ProjectRegistryTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(prefix=".registry-test-", dir=Path(__file__).parent)
        self.addCleanup(fixture.cleanup)
        self.base = Path(fixture.name).resolve()
        self.host = initialize(self.base / "host", "host")
        self.first = initialize(self.base / "first", "first")
        self.second = initialize(self.base / "second", "second")
        self.registry = ProjectRegistry(self.host)

    def test_read_only_empty_and_durable_enrollment(self):
        self.assertEqual(self.registry.list(), [])
        self.assertFalse((self.host / ".project-os/service").exists())
        alias = self.base / "alias"
        alias.symlink_to(self.first, target_is_directory=True)
        self.registry.enroll("second", self.second)
        self.assertEqual(self.registry.enroll("first", alias)["root"], str(self.first))
        reopened = ProjectRegistry(self.host)
        self.assertEqual([row["id"] for row in reopened.list()], ["first", "second"])
        self.assertEqual(reopened.select("first"), self.first)
        self.assertEqual(reopened.select("second"), self.second)
        self.assertEqual(reopened.public_projects(), [
            {"id": "first", "status_url": "/api/v1/projects/first/status"},
            {"id": "second", "status_url": "/api/v1/projects/second/status"},
        ])

    def test_enrollment_requires_unique_nonoverlapping_managed_roots(self):
        self.registry.enroll("first", self.first)
        alias = self.base / "alias"
        alias.symlink_to(self.first, target_is_directory=True)
        nested = initialize(self.first / "nested", "nested")
        uninitialized = self.base / "ordinary"
        uninitialized.mkdir()
        for key, root in (("first", alias), ("other", alias), ("nested", nested),
                          ("second", uninitialized), ("wrong-id", self.second)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.registry.enroll(key, root)
        self.assertEqual([row["id"] for row in self.registry.list()], ["first"])

    def test_selection_rejects_unknown_id_absolute_path_and_traversal(self):
        self.registry.enroll("first", self.first)
        for value in ("second", str(self.second), "../second", "..", "first/status"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.registry.select(value)

    def test_move_repoint_and_replacement_fail_identity_checks(self):
        self.registry.enroll("first", self.first)
        marker = Path(".project-os/events/000000000001.json")
        original = (self.first / marker).read_bytes()
        moved = self.first.rename(self.base / "moved")
        with self.assertRaises(ValueError):
            self.registry.select("first")
        self.first.symlink_to(moved, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.registry.select("first")
        self.first.unlink()
        initialize(self.first, "first")
        (self.first / marker).write_bytes(original)
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.registry.select("first")
        self.assertEqual(self.registry.remove("first")["id"], "first")
        self.assertEqual(self.registry.enroll("first", self.first)["id"], "first")

    def test_creation_event_drift_and_symlinked_event_directory_block_resolution(self):
        self.registry.enroll("first", self.first)
        events = self.first / ".project-os/events"
        marker = events / "000000000001.json"
        original = marker.read_bytes()
        marker.write_bytes(original + b"\n")
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.registry.select("first")
        marker.write_bytes(original)
        moved = events.rename(self.first / ".project-os/relocated")
        events.symlink_to(moved, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.registry.select("first")

    def test_protects_registry_against_symlink_redirect(self):
        self.registry.enroll("first", self.first)
        registry_file = self.host / ".project-os/service/projects.json"
        other = registry_file.rename(self.base / "other.json")
        original = other.read_bytes()
        registry_file.symlink_to(other)
        with self.assertRaises(ValueError):
            self.registry.list()
        with self.assertRaises(ValueError):
            self.registry.remove("first")
        self.assertEqual(other.read_bytes(), original)

    def test_concurrent_writers_do_not_lose_enrollment(self):
        with ThreadPoolExecutor(max_workers=2) as workers:
            one = workers.submit(ProjectRegistry(self.host).enroll, "first", self.first)
            two = workers.submit(ProjectRegistry(self.host).enroll, "second", self.second)
            self.assertEqual({one.result()["id"], two.result()["id"]}, {"first", "second"})
        self.assertEqual([row["id"] for row in self.registry.list()], ["first", "second"])

    def test_independent_supervised_ticks_and_removal(self):
        workload(self.first, "only-first", 100)
        workload(self.second, "only-second", 200)
        self.registry.enroll("first", self.first)
        self.registry.enroll("second", self.second)
        local = Path(".project-os/service/status.json")
        with patch("project_os.service.execute_one", side_effect=AssertionError("Must stay monitor-only")):
            first = self.registry.tick("first")
            self.assertTrue((self.first / local).is_file())
            self.assertFalse((self.second / local).exists())
            first_status = (self.first / local).read_bytes()
            second = self.registry.tick("second")
        self.assertEqual((self.first / local).read_bytes(), first_status)
        for snapshot, digest, limit in ((first, "only-first", 100), (second, "only-second", 200)):
            self.assertEqual(snapshot["service"]["execution_reason"], "monitor_only")
            self.assertEqual([(row["id"], row["digest"], row["status"]) for row in snapshot["queue"]],
                             [("job", digest, "queued")])
            self.assertEqual(next(row["limit"] for row in snapshot["budgets"] if row["id"] == "tokens"), limit)
        self.registry.remove("first")
        with self.assertRaises(ValueError):
            self.registry.tick("first")
        self.assertEqual((self.first / local).read_bytes(), first_status)
        self.assertTrue((self.first / ".project-os/events/000000000004.json").is_file())
        self.assertEqual(self.registry.select("second"), self.second)

    def test_runner_lock_prevents_concurrent_tick_in_same_workspace(self):
        self.registry.enroll("first", self.first)
        journal = ServiceJournal(self.first)
        journal.prepare()
        with journal.runner(), self.assertRaisesRegex(ValueError, "already active"):
            self.registry.tick("first")


if __name__ == "__main__":
    unittest.main()
