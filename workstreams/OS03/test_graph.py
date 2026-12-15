from copy import deepcopy
from pathlib import Path
import unittest

from workstreams.OS03 import graph as os_graph


class TaskGraphTests(unittest.TestCase):
    def setUp(self):
        self.graph = os_graph.load_graph(Path(__file__).with_name("example.yaml"))

    def codes(self):
        return {issue["code"] for issue in os_graph.validate(self.graph)}

    def test_valid_baseline_and_trace(self):
        self.assertEqual(os_graph.validate(self.graph), [])
        self.assertEqual(os_graph.ready_tasks(self.graph), ["restore"])
        rows = os_graph.traceability(self.graph)
        self.assertEqual(
            [(row["requirement_id"], row["acceptance_id"], row["task_id"],
              row["outcome"], row["evidence_ids"]) for row in rows],
            [("REQ-1", "AC-1", "backup", "pass", ["EV-1"]),
             ("REQ-1", "AC-2", "restore", "missing", [])],
        )

    def test_no_ready_tasks_while_dependency_pending(self):
        self.graph["tasks"][0]["status"] = "pending"
        self.assertEqual(os_graph.ready_tasks(self.graph), ["backup"])
        result = os_graph.check_promotion(self.graph, "restore", "assigned")
        self.assertEqual(result[0]["code"], "unmet_dependencies")

    def test_indirect_and_self_cycles(self):
        for dependency in ("backup", "restore"):
            with self.subTest(dependency=dependency):
                self.graph["tasks"][0]["dependencies"] = [dependency]
                self.assertIn("cycle", self.codes())
                with self.assertRaises(os_graph.InvalidGraph):
                    os_graph.ready_tasks(self.graph)

    def test_dangling_links(self):
        self.graph["acceptance"][0]["requirement_id"] = "unknown-requirement"
        self.graph["tasks"][0]["dependencies"] = ["unknown-task"]
        self.graph["tasks"][1]["acceptance_ids"] = ["unknown-criterion"]
        self.graph["evidence"][0]["acceptance_id"] = "unknown-criterion"
        self.assertTrue({"unknown_requirement", "unknown_dependency", "unknown_criterion",
                         "missing_task", "unlinked_evidence"} <= self.codes())

    def test_duplicate_and_malformed_records(self):
        self.graph["tasks"][1]["id"] = "backup"
        self.graph["tasks"][0]["status"] = {}
        self.graph["tasks"][0]["dependencies"] = [{"unhashable": True}]
        self.graph["evidence"][0]["observed_at"] = "2026-02-30T12:00:00Z"
        self.graph["evidence"][0]["ref"] = "../outside"
        self.graph["evidence"][0]["verified"] = 1
        self.assertEqual(self.codes(), {"duplicate_id", "invalid_status", "invalid_field",
                                       "invalid_timestamp", "invalid_path"})

    def test_legal_promotion_does_not_mutate(self):
        before = deepcopy(self.graph)
        self.assertEqual(os_graph.check_promotion(self.graph, "restore", "assigned"), [])
        self.assertEqual(self.graph, before)
        self.assertEqual(os_graph.check_promotion(self.graph, "backup", "completed"), [])

    def test_illegal_promotions(self):
        for task_id, status, code in (
            ("restore", "completed", "invalid_transition"),
            ("backup", "pending", "invalid_transition"),
            ("none", "assigned", "unknown_task"),
        ):
            with self.subTest(task_id=task_id, status=status):
                issues = os_graph.check_promotion(self.graph, task_id, status)
                self.assertEqual(issues[0]["code"], code)

    def test_completion_requires_evidence_for_every_criterion(self):
        task = self.graph["tasks"][1]
        task["status"] = "assigned"
        task["acceptance_ids"].append("AC-1")
        evidence = {**self.graph["evidence"][0], "id": "EV-2",
                    "task_id": "restore", "acceptance_id": "AC-2"}
        self.graph["evidence"].append(evidence)
        result = os_graph.check_promotion(self.graph, "restore", "completed")
        self.assertEqual([item["code"] for item in result], ["missing_passing_evidence"])
        self.assertIn("AC-1", result[0]["message"])
        self.graph["evidence"].append({**evidence, "id": "EV-3", "acceptance_id": "AC-1"})
        self.assertEqual(os_graph.check_promotion(self.graph, "restore", "completed"), [])

    def test_new_failure_or_unverified_result_supersedes_older_pass(self):
        latest = {**self.graph["evidence"][0], "id": "EV-2", "observed_at": "2026-12-15T18:00:00.1Z"}
        self.graph["evidence"].insert(0, latest)
        for outcome, verified in (("fail", True), ("pass", False)):
            with self.subTest(outcome=outcome, verified=verified):
                latest.update(outcome=outcome, verified=verified)
                self.assertIn("missing_passing_evidence", self.codes())

    def test_equal_utc_times_with_conflicting_evidence(self):
        self.graph["tasks"][0]["status"] = "assigned"
        original = self.graph["evidence"][0]
        self.graph["evidence"].append({**original, "id": "EV-2", "outcome": "fail",
                                       "observed_at": "2026-12-15T18:00:00.000000Z"})
        rows = os_graph.traceability(self.graph)
        self.assertEqual(rows[0]["outcome"], "indeterminate")
        self.assertEqual(os_graph.check_promotion(self.graph, "backup", "completed")[0]["code"],
                         "missing_passing_evidence")

    def test_uncovered_requirements_and_tasks(self):
        self.graph["requirements"].append({"id": "REQ-2", "statement": "A second requirement."})
        self.assertIn("missing_criterion", self.codes())
        self.graph["tasks"][1]["acceptance_ids"] = []
        self.assertIn("unlinked_task", self.codes())


if __name__ == "__main__":
    unittest.main()
