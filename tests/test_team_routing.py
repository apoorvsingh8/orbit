"""Synthetic routing tests. No outside receipts, workers, credentials or transports."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import backlog, governance, plan_settings, team, team_policy, team_queue
from project_os.__main__ import parser
from project_os.store import Store


DEFAULTS = {"codex": "gpt-6.2-sol", "claude": "claude-sonnet-5-5"}
ROUTES = {**DEFAULTS, "test@codex": "gpt-6.1", "research@claude": "claude-opus-5-1"}


class RouteTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for ctx in (patch.dict(os.environ, {"HOME": str(self.root), "USERPROFILE": str(self.root)}),
                    patch.object(team_policy, "host_slots", return_value=8)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "models"}), creating=True)
        plan_settings.save(self.root, plans=list(DEFAULTS))
        self.tasks = {"a": "Build module PRIVATE", "b": "Test module PRIVATE",
                      "c": "Build helper PRIVATE", "d": "Research performance PRIVATE"}
        backlog.plan(self.root, {"tasks": [
            {"id": key, "title": key, "brief": brief, "scopes": [key]} for key, brief in self.tasks.items()]})

    @patch("sys.platform", "darwin")
    def test_setup_validation_and_plan_bound_receipt(self):
        parse = team_policy.parse_routes
        defaults = [k + "=" + v for k, v in DEFAULTS.items()]
        self.assertEqual(parse([k + "=" + v for k, v in reversed(list(ROUTES.items()))],
                               list(DEFAULTS), True), ROUTES)
        for extra in ("test@codex=auto", "unknown@codex=gpt-6", "test@claude=opus",
                      "test@codex=bad model", "test@codex=gpt-latest", "codex=gpt-6"):
            with self.assertRaises(ValueError):
                parse([*defaults, extra], list(DEFAULTS), True)
        for items, plans, attested in ((defaults, ["codex"], True), (defaults, list(DEFAULTS), False),
                                        (["build@codex=gpt-6"], ["codex"], False),
                                        ([*defaults, "test@codex=gpt-6", "test@claude=claude-opus-5-1"],
                                         list(DEFAULTS), True)):
            with self.assertRaises(ValueError):
                parse(items, plans, attested)
        self.assertEqual(team_policy.authorize(self.root, ROUTES, 5)["routes"], ROUTES)
        path = team_policy.receipt(governance._read(self.root))
        saved = json.loads(path.read_text())
        saved["routes"]["test@codex"] = "gpt-7"
        path.write_text(json.dumps(saved))
        self.assertFalse(team_policy.status(self.root)["enabled"])
        with self.assertRaises(ValueError):
            team.recommend(self.root, {"tasks": self.tasks})

    def test_role_defaults_and_explicit_pins_are_deterministic(self):
        plan = team.preview(self.root, {"routes": DEFAULTS, "tasks": self.tasks})
        jobs = plan["jobs"]
        self.assertEqual([j["role"] for j in jobs], ["build", "test", "build", "research"])
        self.assertEqual([j["model"] for j in jobs], [DEFAULTS[p] for p in ("codex", "claude", "claude", "claude")])
        reverse = team.preview(self.root, {"routes": DEFAULTS, "tasks": dict(reversed(list(self.tasks.items())))})
        self.assertEqual(plan["digest"], reverse["digest"])
        pinned = team.preview(self.root, {"routes": ROUTES, "tasks": self.tasks, "roles": {"a": "test"}})
        self.assertEqual([j["model"] for j in pinned["jobs"][:2]], ["gpt-6.1"] * 2)
        self.assertNotEqual(pinned["digest"], plan["digest"])
        with self.assertRaises(ValueError):
            team.launch(self.root, {"routes": DEFAULTS, "tasks": self.tasks}, pinned["digest"])
        self.assertFalse(governance._read(self.root)["grants"])

    def test_recommendation_and_queue_share_plan_without_disclosing_briefs(self):
        request = {"tasks": self.tasks}
        with self.assertRaises(ValueError):
            team.recommend(self.root, request)
        team_policy.authorize(self.root, ROUTES, 4)
        with self.assertRaises(ValueError):
            team.recommend(self.root, {**request, "routes": DEFAULTS})
        with patch.object(team_queue, "read_json", return_value=request), patch.object(team, "launch") as launch:
            report = team.run(parser().parse_args(["--root", str(self.root), "team", "--recommend"]))
            launch.assert_not_called()
            self.assertFalse(governance._read(self.root)["grants"])
            self.assertFalse(self.store.replay()[1]["agents"])
            self.assertNotIn("PRIVATE", json.dumps(report))
            self.assertEqual([r["model"] for r in report["recommendations"]],
                             [DEFAULTS["codex"], "gpt-6.1", DEFAULTS["claude"], "claude-opus-5-1"])
            with patch.object(backlog, "_require_host"), patch.object(team_queue, "wake", return_value="idle"):
                backlog.start(self.root)
            self.assertEqual(team_queue.tick(self.root)["launched"], 4)
            _, queued, digest = launch.call_args.args
            self.assertTrue(launch.call_args.kwargs["automatic"])
            self.assertEqual(queued["routes"], ROUTES)
            self.assertEqual(digest, report["digest"])
            self.assertEqual(queued["roles"]["d"], "research")
        team_policy.disable(self.root)
        with self.assertRaisesRegex(ValueError, "permission changed"):
            team.launch(self.root, queued, digest, automatic=True)

    def test_budget_and_worker_model_are_visible(self):
        team_policy.authorize(self.root, ROUTES, 1)
        request = {"tasks": self.tasks, "roles": {"a": "test"}}
        report = team.recommend(self.root, request)
        self.assertEqual(report["remaining"], 1)
        self.assertEqual(sum(row["selected"] for row in report["recommendations"]), 1)
        with patch.object(team.sessions, "_launch"), patch.object(team, "watch", return_value={"completed": False}):
            outcome = team.automatic(self.root, request)
        job = outcome["batches"][0]["assignments"][0]
        self.assertEqual((job["model"], job["provider"]), ("gpt-6.1", "codex-subscription"))
        self.assertEqual(team.activity(self.root, self.store.replay()[1])["a"]["model"], "gpt-6.1")
        self.assertEqual(len(outcome["batches"][0]["assignments"]), 1)


if __name__ == "__main__":
    unittest.main()
