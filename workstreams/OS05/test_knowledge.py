import copy
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import knowledge


HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
TASK = {"workstream_id": "OS05", "task_id": "DEMO-1"}


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.project, self.db = knowledge.rebuild(FIXTURES / "records.yaml")
        self.addCleanup(self.db.close)

    def by_key(self, scope=TASK):
        return {entry["key"]: entry for entry in knowledge.resolve(self.db, scope)}

    def build_custom(self, edit):
        with tempfile.TemporaryDirectory(dir=HERE) as temporary:
            path = Path(temporary) / "records.yaml"
            data = json.loads((FIXTURES / "records.yaml").read_text(encoding="utf-8"))
            edit(data)
            path.write_text(json.dumps(data), encoding="utf-8")
            project_id, db = knowledge.rebuild(path)
        self.addCleanup(db.close)
        return project_id, db

    def checkpoint(self):
        return json.loads((FIXTURES / "checkpoint.yaml").read_text(encoding="utf-8"))

    def test_scope_and_precedence(self):
        self.assertEqual(self.by_key()["format"]["records"][0]["id"], "D-2")
        self.assertEqual(self.by_key({})["format"]["records"][0]["id"], "P-1")
        self.assertEqual(self.by_key({"workstream_id": "OS03"})["format"]["records"][0]["id"], "P-1")
        self.assertNotIn("verbosity", self.by_key({"workstream_id": "OS05", "task_id": "DEMO-2"}))
        with self.assertRaisesRegex(ValueError, "requires a workstream"):
            self.by_key({"task_id": "DEMO-1"})

    def test_authority_then_scope_and_proposed_replacement(self):
        def edit(data):
            data["records"][1]["authority"] = "founder"
            data["records"][-1]["status"] = "proposed"

        _, db = self.build_custom(edit)
        task_format = next(entry for entry in knowledge.resolve(db, TASK) if entry["key"] == "format")
        self.assertEqual(task_format["records"][0]["id"], "D-1")
        other_scope = {"workstream_id": "OS05", "task_id": "DEMO-2"}
        self.assertEqual(knowledge.search(db, other_scope, "D-2"), [])

        def retire(data):
            edit(data)
            data["records"][-2]["status"] = "retired"

        _, db = self.build_custom(retire)
        task_format = next(entry for entry in knowledge.resolve(db, TASK) if entry["key"] == "format")
        self.assertEqual(task_format["records"][0]["id"], "P-1")

    def test_local_cannot_supersede_project_history(self):
        bundle = json.loads((FIXTURES / "local.synthetic.yaml").read_text(encoding="utf-8"))
        bundle["records"][0]["supersedes"] = ["D-2"]
        with tempfile.TemporaryDirectory(dir=HERE) as temporary:
            path = Path(temporary) / "local.yaml"
            path.write_text(json.dumps(bundle), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid supersession"):
                knowledge.rebuild(FIXTURES / "records.yaml", path)

    def test_conflict_and_search(self):
        conflict = self.by_key()["naming"]
        self.assertEqual(conflict["status"], "conflict")
        self.assertEqual([record["id"] for record in conflict["records"]], ["K-2", "K-3"])
        self.assertEqual(knowledge.search(self.db, TASK, "SYNTHETIC INPUTS"), [self.by_key()["data-source"]])

    def test_equal_values_with_multiple_sources_resolve(self):
        _, db = self.build_custom(lambda data: data["records"][7].update(value="singular"))
        naming = next(entry for entry in knowledge.resolve(db, TASK) if entry["key"] == "naming")
        self.assertEqual(naming["status"], "resolved")
        self.assertEqual(len(naming["records"]), 2)

    def test_retired_replacement_does_not_reactivate_older_decision(self):
        _, db = self.build_custom(lambda data: data["records"][-1].update(status="retired"))
        entry = next(entry for entry in knowledge.resolve(db, TASK) if entry["key"] == "format")
        self.assertEqual(entry["records"][0]["id"], "P-3")

    def test_private_overlay_suppresses_fallback_and_metadata(self):
        _, db = knowledge.rebuild(FIXTURES / "records.yaml", FIXTURES / "local.synthetic.yaml")
        with closing(db):
            portable = knowledge.resolve(db, TASK)
            self.assertNotIn("format", {entry["key"] for entry in portable})
            self.assertEqual(knowledge.search(db, TASK, "local"), [])
            local = {entry["key"]: entry for entry in knowledge.resolve(db, TASK, portable=False)}
            self.assertEqual(local["format"]["status"], "conflict")
            self.assertEqual([record["id"] for record in local["format"]["records"]], ["D-2", "LOCAL-1"])
            envelope = knowledge.handoff(self.project, db, self.checkpoint())
            resumed = knowledge.resume(self.project, db, envelope)
            self.assertFalse(envelope["context_complete"])
            self.assertFalse(resumed["context_complete"])
            self.assertEqual(resumed["status"], "review_required")
            self.assertEqual(knowledge.resume(self.project, self.db, envelope)["status"], "review_required")
            for payload in (portable, envelope, resumed):
                for restricted in ("LOCAL-", "synthetic local", "local-example", "local-provenance"):
                    self.assertNotIn(restricted, json.dumps(payload))

    def test_declared_impact(self):
        _, previous = knowledge.rebuild(FIXTURES / "previous.yaml")
        with closing(previous):
            changes = knowledge.impact(knowledge.resolve(previous, TASK), knowledge.resolve(self.db, TASK))
        self.assertEqual(changes, [{
            "key": "guidance:format", "status_before": "resolved", "status_after": "resolved",
            "record_ids_before": ["D-1"], "record_ids_after": ["D-2"],
            "affected_paths": ["docs/schema.md", "docs/workflow.md"],
        }])

    def test_handoff_detects_change_and_conflict(self):
        checkpoint = self.checkpoint()
        _, previous = knowledge.rebuild(FIXTURES / "previous.yaml")
        with closing(previous):
            envelope = knowledge.handoff(self.project, previous, checkpoint)
        result = knowledge.resume(self.project, self.db, envelope)
        self.assertEqual(result["status"], "review_required")
        self.assertEqual(result["changed_keys"], ["guidance:format"])
        self.assertEqual(result["conflict_keys"], ["knowledge:naming"])
        self.assertEqual(result["checkpoint"], checkpoint)
        with self.assertRaisesRegex(ValueError, "project mismatch"):
            knowledge.resume("other", self.db, envelope)

    def test_handoff_ready_and_blocked(self):
        _, db = self.build_custom(lambda data: data["records"][7].update(status="retired"))
        checkpoint = self.checkpoint()
        envelope = knowledge.handoff(self.project, db, checkpoint)
        self.assertEqual(knowledge.resume(self.project, db, envelope)["status"], "ready")
        blocked = copy.deepcopy(checkpoint)
        blocked["blocked"] = ["Await source evidence."]
        envelope = knowledge.handoff(self.project, db, blocked)
        self.assertEqual(knowledge.resume(self.project, db, envelope)["status"], "review_required")

    def test_invalid_inputs(self):
        cases = [
            ("duplicate record", lambda b: b["records"].append(b["records"][0])),
            ("missing supersession", lambda b: b["records"][-1].update(supersedes=["missing"])),
            ("invalid supersession", lambda b: b["records"][-1].update(at="2026-12-15T09:00:00Z")),
            ("invalid supersession", lambda b: b["records"][-1].update(authority="operator")),
            ("approved decisions", lambda b: b["records"][-1].update(evidence=[])),
            ("visibility bundle", lambda b: b["records"][0].update(visibility="local")),
            ("workspace-relative", lambda b: b["records"][0].update(affected_paths=["../outside"])),
            ("timestamp", lambda b: b["records"][0].update(at="2026-12-15T10:00:00-08:00")),
            ("invalid status", lambda b: b["records"][0].update(status=["active"])),
            ("nonempty text", lambda b: b["records"][0].update(rationale=" ")),
        ]
        for error, edit in cases:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.build_custom(edit)

    def test_cli_handoff_resume_and_error(self):
        cmd = [sys.executable, "-B", str(HERE / "knowledge.py"), "--records",
               str(FIXTURES / "records.yaml")]
        handoff = subprocess.check_output(cmd + ["handoff", str(FIXTURES / "checkpoint.yaml")], text=True)
        with tempfile.TemporaryDirectory(dir=HERE) as temporary:
            path = Path(temporary) / "checkpoint.yaml"
            path.write_text(handoff, encoding="utf-8")
            result = subprocess.check_output(cmd + ["resume", str(path)], text=True)
            self.assertEqual(json.loads(result)["changed_keys"], [])
        bad_scope = subprocess.run(cmd + ["resolve", "--task-id", "DEMO-1"],
                                   capture_output=True, text=True)
        self.assertEqual(bad_scope.returncode, 2)
        self.assertIn("requires a workstream", bad_scope.stderr)


if __name__ == "__main__":
    unittest.main()
