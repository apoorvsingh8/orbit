"""Record one governed provider planning request without calling a model."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import governance, planning
from project_os.store import Store
from workstreams.OS04 import local_adapter


class ProviderPlanningTests(unittest.TestCase):
    def test_expansion_uses_approved_route_and_returns_a_new_draft(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            store = Store(root)
            store.transact(lambda _: ("project.created", {"id": "synthetic"}), creating=True)
            store.transact(lambda _: ("agent.registered", {
                "id": "planner", "provider": "codex", "capabilities": ["planning-specialist"],
                "scopes": ["planning"],
            }))
            expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
            goal = 'Write reports/summary.md containing "approved sample".'
            draft = planning.handle(root, "planning.draft", {"id": "review", "goal": goal})
            planning.handle(root, "planning.approve", {
                "id": draft["id"], "digest": draft["digest"], "expires": expires,
            })
            estimate = {"cost_microusd": 0, "tokens": 100, "wall_seconds": 15, "slots": 1}
            governance.handle(root, "governance.policy", {
                "mode": "approved", "limits": estimate, "tools": ["goal-planner"], "max_dispatches": 1,
            })
            grant = governance.handle(root, "governance.request", {
                "id": "planning-grant", "estimate": estimate, "max_runs": 1,
                "scope": {"plan": draft["id"], "digest": draft["digest"], "worker": "planner",
                          "tool": "goal-planner", "provider": "ollama", "model": "fixture:latest",
                          "target": "planning/review.json", "effect": "execute"},
            })
            governance.handle(root, "governance.approve", {
                "id": grant["id"], "fingerprint": grant["fingerprint"], "expires": expires,
            })
            job, = draft["jobs"]
            candidate = json.dumps({"jobs": [{"id": job["id"], "requirements": [{
                "statement": "Include the approved sample in the summary.", "source": "approved sample",
                "check_ids": [job["checks"][0]["id"]],
            }]}]})
            reply = {"model": "fixture:latest", "done": True, "done_reason": "stop",
                     "message": {"role": "assistant", "content": candidate},
                     "prompt_eval_count": 10, "eval_count": 5}
            command = {"id": draft["id"], "digest": draft["digest"], "grant_id": grant["id"], "run_id": "run-review"}
            with patch.object(local_adapter, "_local_model", return_value=True), \
                    patch.object(local_adapter, "_chat", return_value=reply) as send:
                revision = planning.handle(root, "planning.expand", command)
                with self.assertRaises(ValueError):
                    planning.handle(root, "planning.expand", command)
            send.assert_called_once()
            provider, request, _deadline = send.call_args.args
            self.assertEqual((provider, request["model"]), ("ollama", "fixture:latest"))
            self.assertIn(goal.replace('"', '\\"'), request["messages"][0]["content"])
            self.assertNotIn("tools", request)
            self.assertEqual(revision["status"], "draft")
            self.assertEqual(revision["revision"], 2)
            self.assertNotEqual(revision["digest"], draft["digest"])
            self.assertFalse((root / job["path"]).exists())
            usage = governance.handle(root, "governance.status", {})["usage"]
            self.assertEqual(usage["settlement_basis"]["measured"]["tokens"], 15)
