"""Synthetic project workspace activity and organizer fixtures."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import commands, governance, orchestrator, sessions, workspace
from project_os.model import utc_now
from project_os.store import Store
from workstreams.OS03.project_registry import ProjectRegistry
from workstreams.OS05 import host_sync


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="workspace-v18-")
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.make_project("main", "fixture")

    def make_project(self, path_name, key):
        root = self.base / path_name
        root.mkdir()
        store = Store(root)
        store.transact(lambda _: ("project.created", {"id": key, "mode": "init"}), creating=True)
        return root

    def action(self, command, *, root=None, **payload):
        return workspace.handle(root or self.root, f"workspace.{command}", payload)

    def make_run(self):
        return orchestrator.handle(self.root, "orchestrator.plan", {
            "id": "local-workflow", "goal": "Private workspace goal text", "repository_id": "root",
        })

    def linked_run(self):
        self.make_run()

        def link(run):
            run["tasks"]["write"] = {"id": "write", "role": "implementation", "scope": ["out.txt"],
                                     "worker": "writer", "status": "running", "session": "worker-live",
                                     "route": {"provider": "codex-subscription"}}
            orchestrator.evidence(run, "session", id="previous-worker", provider="claude-subscription", task="write")
            orchestrator.evidence(run, "session", id="worker-live", provider="codex-subscription", task="write")
            return run

        orchestrator.mutate(Store(self.root), "local-workflow", link)

    def native(self, key, *, provider="codex-subscription", status="running", at=None):
        path = sessions._path(self.root, key)
        path.mkdir(parents=True)
        sessions._save(path, {"id": key, "provider": provider, "model": "private-model-name", "worker": "writer",
                              "status": status, "source": "native_worker", "updated_at": at or utc_now(),
                              "heartbeat": at or utc_now(), "native_session": "never-show-native-id",
                              "turns": [{"id": "start", "run_id": "private-turn-run", "operation": "start",
                                         "status": "dispatching", "result": {"path": "private-result.txt"}}]})

    def test_run_task_sessions_and_inbox_are_projected_with_independent_detail(self):
        self.linked_run()
        self.native("worker-live")
        self.native("previous-worker", provider="claude-subscription", status="closed")
        governance.handle(self.root, "governance.question", {"id": "review-question", "question": "Private operator input"})
        governance.handle(self.root, "governance.request", {
            "id": "worker-approval", "scope": {"plan": "private-approval-plan", "digest": "c" * 64,
                "worker": "writer", "tool": "session-turn", "provider": "codex-subscription",
                "model": "private-model-name", "target": "sessions/worker-live", "effect": "execute"},
            "estimate": {"cost_microusd": 0, "tokens": 10, "wall_seconds": 1, "slots": 1},
        })
        view = self.action("list")
        items = {row["source_id"]: row for row in view["items"]}
        run, task, worker, question = (items[key] for key in ("local-workflow", "write", "worker-live", "scope"))
        self.assertEqual(task["parent_id"], run["id"])
        self.assertEqual(question["parent_id"], run["id"])
        self.assertEqual(worker["parent_id"], task["id"])
        self.assertEqual(items["worker-approval"]["parent_id"], worker["id"])
        self.assertTrue(items["worker-approval"]["attention"])
        self.assertTrue(worker["active"])
        self.assertTrue(run["active"])
        self.assertEqual(run["providers"], ["claude-subscription", "codex-subscription"])
        first = self.action("show", id=run["id"])
        second = self.action("show", id=task["id"])
        self.assertEqual(first["thread"]["id"], second["parent"]["id"])
        self.assertEqual({row["source_id"] for row in first["children"]}, {"scope", "write"})
        self.assertEqual({row["source_id"] for row in second["children"]}, {"worker-live", "previous-worker"})
        worker_view = self.action("show", id=worker["id"])
        combined = json.dumps([view, first, second, worker_view])
        for excluded in ("Private workspace goal text", "Private operator input", "private-result.txt",
                         "private-turn-run", "private-model-name", "never-show-native-id",
                         "private-approval-plan", "out.txt"):
            self.assertNotIn(excluded, combined)

    def test_adopted_chat_freshness_and_redaction_use_only_matching_cached_evidence(self):
        alias, reference = "registered-chat", "sensitive-provider-reference-123"
        sessions.handle(self.root, "sessions.adopt", {
            "id": alias, "provider": "codex-subscription", "reference": reference,
        })
        absent, = self.action("list")["items"]
        self.assertEqual(absent["freshness"], "unknown")
        self.assertIsNone(absent["activity_at"])
        self.assertFalse(absent["active"])
        observed = utc_now()
        signals = {"threads": [{"thread_id": reference, "status": "active", "state": "current",
                                 "observed_at": observed, "needs_attention": True,
                                 "message": "sensitive host transcript"},
                                {"thread_id": "other-project-host-chat", "status": "active", "state": "current",
                                 "observed_at": observed, "needs_attention": True}]}
        with patch.object(sessions, "_observations", return_value=signals):
            row, = self.action("list")["items"]
            detail = self.action("show", id=row["id"])
        self.assertTrue(row["metadata_only"])
        self.assertEqual(row["capabilities"], ["observe"])
        self.assertEqual(row["activity_at"], observed)
        self.assertTrue(row["attention"])
        self.assertTrue(row["active"])
        self.assertEqual(detail["timeline"][0]["type"], "host_observation")
        for value in (reference, "other-project-host-chat", "sensitive host transcript"):
            self.assertNotIn(value, json.dumps(detail))
        signals["threads"][0]["state"] = "stale"
        with patch.object(sessions, "_observations", return_value=signals):
            stale, = self.action("list")["items"]
        self.assertFalse(stale["active"])
        self.assertFalse(stale["attention"])
        self.assertEqual(stale["freshness"], "stale")
        self.assertEqual(stale["activity_at"], observed)

    @unittest.skipUnless(os.name == "posix", "Desktop observation recording requires POSIX")
    def test_registered_desktop_observation_flows_through_cache_without_provider_access(self):
        reference = "private-codex-provider-reference"
        Store(self.root).transact(lambda _: ("agent.registered", {
            "id": "codex-recorder", "provider": "codex", "session_ref": reference,
            "scopes": [], "capabilities": [],
        }))
        sessions.handle(self.root, "sessions.adopt", {
            "id": "desktop-overview", "provider": "codex-subscription", "reference": reference,
        })
        first = (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat().replace("+00:00", "Z")

        def persist(status, flags, at):
            return host_sync.ingest(self.root, {"schema_version": 1, "project_id": "fixture",
                                               "source": host_sync.SOURCE, "samples": [{
                                                   "thread_id": reference, "observed_at": at,
                                                   "status": status, "flags": flags,
                                               }]})

        self.assertEqual(persist("active", ["waitingOnUserInput"], first)["accepted"], 1)
        with patch("subprocess.Popen", side_effect=AssertionError("Workspace read launched a process")):
            row, = self.action("list")["items"]
        self.assertTrue(row["active"])
        self.assertTrue(row["attention"])
        self.assertEqual(row["activity_source"], host_sync.SOURCE)
        self.assertEqual(row["activity_at"], first)
        self.assertEqual(persist("idle", [], utc_now())["accepted"], 1)
        next_row = self.action("show", id=row["id"])["thread"]
        self.assertEqual(next_row["host_status"], "idle")
        self.assertFalse(next_row["active"])
        self.assertFalse(next_row["attention"])
        self.assertNotIn(reference, json.dumps(next_row))

    def test_organizer_revisions_expiry_and_state_preserve_backend_and_survive_reads(self):
        self.make_run()
        items = self.action("list", kind="orchestrator")["items"]
        identity = items[0]["id"]
        pinned = self.action("update", id=identity, operation="pin", expected_revision=0)["thread"]
        self.assertTrue(pinned["pinned"])
        self.assertEqual(pinned["revision"], 1)
        self.assertEqual(self.action("update", id=identity, operation="pin")["thread"]["revision"], 1)
        with self.assertRaisesRegex(ValueError, "revision changed"):
            self.action("update", id=identity, operation="settle", expected_revision=0)
        expire = datetime.now(timezone.utc) + timedelta(hours=1)
        until = expire.isoformat().replace("+00:00", "Z")
        snoozed = self.action("update", id=identity, operation="snooze", until=until)["thread"]
        self.assertEqual(snoozed["revision"], 2)
        self.assertEqual(self.action("list", filter="snoozed")["items"][0]["id"], identity)
        self.assertFalse(self.action("list", kind="orchestrator", filter="attention")["items"])
        persisted = (self.root / ".project-os" / "workspace-organizer.json").read_bytes()
        with patch.object(workspace, "utc_now", return_value=(expire + timedelta(seconds=1)).isoformat().replace("+00:00", "Z")):
            self.assertIsNone(self.action("show", id=identity)["thread"]["snoozed_until"])
            self.assertEqual(self.action("list", filter="attention", kind="orchestrator")["items"][0]["id"], identity)
        self.assertEqual((self.root / ".project-os" / "workspace-organizer.json").read_bytes(), persisted)
        settled = self.action("update", id=identity, operation="settle")["thread"]
        self.assertTrue(settled["settled"])
        self.assertEqual(settled["status"], items[0]["status"])
        self.assertEqual(settled["activity_at"], items[0]["activity_at"])
        self.assertTrue(settled["pinned"])
        restored = self.action("update", id=identity, operation="reactivate")["thread"]
        self.assertFalse(restored["settled"])
        self.assertEqual(self.action("list", filter="active", kind="orchestrator")["items"][0]["id"], identity)
        self.assertEqual(self.action("show", id=identity)["thread"]["revision"], 4)
        self.assertEqual(orchestrator.handle(self.root, "orchestrator.show", {"id": "local-workflow"})["status"], "clarifying")

    def test_two_writers_with_same_revision_preserve_one_exact_preference(self):
        self.make_run()
        identity = self.action("list", kind="orchestrator")["items"][0]["id"]

        def apply(operation):
            try:
                return self.action("update", id=identity, operation=operation, expected_revision=0)["thread"]
            except ValueError as error:
                return str(error)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(apply, ("pin", "settle"))
        winners = [item for item in (first, second) if isinstance(item, dict)]
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]["revision"], 1)
        self.assertEqual(self.action("show", id=identity)["thread"], winners[0])

    def test_enrolled_routing_isolates_same_source_id_and_read_replay_creates_no_files(self):
        self.make_run()
        sibling = self.make_project("neighbor", "other")
        twin = self.make_project("clone", "fixture")
        ProjectRegistry(self.root).enroll("other", str(sibling))
        for root in (sibling, twin):
            orchestrator.handle(root, "orchestrator.plan", {
                "id": "local-workflow", "goal": "Another goal", "repository_id": "root",
            })
        own = self.action("list", kind="orchestrator")["items"][0]["id"]
        neighbor = self.action("list", root=sibling, kind="orchestrator")["items"][0]["id"]
        same_name = self.action("list", root=twin, kind="orchestrator")["items"][0]["id"]
        self.assertEqual(len({own, neighbor, same_name}), 3)
        command = {"request_id": "live-thread", "action": "workspace.show",
                   "payload": {"id": neighbor, "_project": "other"}}
        before = sorted(path.relative_to(sibling) for path in sibling.rglob("*"))
        with patch("subprocess.Popen", side_effect=AssertionError("Workspace read launched a process")):
            status, reply = commands.dispatch(self.root, command)
            _, replay = commands.dispatch(self.root, command)
        self.assertEqual(status, 200, reply)
        self.assertEqual(reply["result"]["thread"], replay["result"]["thread"])
        self.assertEqual(sorted(path.relative_to(sibling) for path in sibling.rglob("*")), before)
        command["payload"]["id"] = own
        self.assertEqual(commands.dispatch(self.root, command)[0], 422)
        command["action"] = "workspace.update"
        command["payload"]["operation"] = "pin"
        self.assertEqual(commands.dispatch(self.root, command)[0], 422)
        self.assertFalse((self.root / ".project-os" / "workspace-organizer.json").exists())
        self.assertFalse((sibling / ".project-os" / "workspace-organizer.json").exists())

    def test_rename_replays_within_selected_project_and_remains_searchable(self):
        neighbor = self.make_project("neighbor", "other")
        ProjectRegistry(self.root).enroll("other", neighbor)
        for root in (self.root, neighbor):
            orchestrator.handle(root, "orchestrator.plan", {
                "id": "same-workflow", "goal": "Private goal to keep out of display titles",
                "repository_id": "root",
            })
        own, = self.action("list", kind="orchestrator")["items"]
        original, = self.action("list", root=neighbor, kind="orchestrator")["items"]
        self.assertEqual(original["title"], "Run same-workflow")
        self.assertIsNone(original["custom_title"])
        command = {"request_id": "rename-one", "action": "workspace.update", "payload": {
            "_project": "other", "id": original["id"], "operation": "rename",
            "expected_revision": 0, "title": "  Expense audit  ",
        }}
        status, saved = commands.dispatch(self.root, command)
        self.assertEqual(status, 200, saved)
        self.assertEqual(commands.dispatch(self.root, command), (status, saved))
        renamed = saved["result"]["thread"]
        self.assertEqual(renamed["title"], "Expense audit")
        self.assertEqual(renamed["custom_title"], "Expense audit")
        for field in ("id", "source_id", "status", "activity_at"):
            self.assertEqual(renamed[field], original[field])
        self.assertEqual(renamed["revision"], 1)
        self.assertEqual(self.action("show", root=neighbor, id=original["id"])["thread"], renamed)
        self.assertEqual(self.action("list", root=neighbor, query="EXPENSE audit")["items"], [renamed])
        self.assertEqual(self.action("list", root=neighbor, kind="orchestrator", query="same-workflow")["items"], [renamed])
        self.assertEqual(self.action("list", query="expense")["items"], [])
        self.assertEqual(self.action("show", id=own["id"])["thread"], own)
        self.assertEqual(commands.dispatch(self.root, {**command, "request_id": "wrong-project",
                         "payload": {key: value for key, value in command["payload"].items() if key != "_project"}})[0], 422)

        untouched = self.action("update", root=neighbor, id=original["id"], operation="rename",
                                title="Expense audit", expected_revision=1)["thread"]
        self.assertEqual(untouched["revision"], 1)
        with self.assertRaisesRegex(ValueError, "revision changed"):
            self.action("update", root=neighbor, id=original["id"], operation="rename", title=None, expected_revision=0)
        reset = self.action("update", root=neighbor, id=original["id"], operation="rename",
                            title=None, expected_revision=1)["thread"]
        self.assertEqual(reset["title"], original["title"])
        self.assertIsNone(reset["custom_title"])
        self.assertEqual(reset["revision"], 2)

    def test_rename_rejects_non_printable_and_unbounded_titles(self):
        self.make_run()
        original, = self.action("list", kind="orchestrator")["items"]
        for title in ("", "   ", "x" * 81, "Two\nlines", "A\u202eB", False, []):
            with self.subTest(title=title), self.assertRaisesRegex(ValueError, "printable"):
                self.action("update", id=original["id"], operation="rename", title=title)
        with self.assertRaisesRegex(ValueError, "Rename needs"):
            self.action("update", id=original["id"], operation="rename")
        with self.assertRaisesRegex(ValueError, "Rename needs"):
            self.action("update", id=original["id"], operation="pin", title="Name")
        self.assertEqual(self.action("show", id=original["id"])["thread"], original)
        self.assertFalse((self.root / ".project-os" / "workspace-organizer.json").exists())

    def test_filters_pagination_and_missing_source(self):
        self.make_run()
        self.native("worker-one")
        self.native("worker-two", status="running", at="2000-01-01T00:00:00.000000Z")
        self.assertEqual(self.action("list", query="worker-one")["items"][0]["source_id"], "worker-one")
        stale, = self.action("list", kind="session", status="unconfirmed")["items"]
        self.assertEqual(stale["source_id"], "worker-two")
        self.assertFalse(stale["active"])
        first = self.action("list", limit=1)
        self.assertEqual(first["next_offset"], 1)
        second = self.action("list", limit=1, offset=1)
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])
        self.assertFalse(any(row["parent_id"] for row in self.action("list", include_children=False)["items"]))
        with patch.object(sessions, "handle", side_effect=OSError("private error")):
            partial = self.action("list")
        self.assertEqual(partial["sources"]["sessions"], "unavailable")
        self.assertTrue(any(row["kind"] == "orchestrator" for row in partial["items"]))
        self.assertNotIn("private error", json.dumps(partial))
