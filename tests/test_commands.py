"""Command identity, scope and replay checks without a live backend."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from project_os import commands
from project_os.projects import ProjectRegistry
from project_os.store import Store


class CommandTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name).resolve()
        self.root, self.other = directory / "root", directory / "other"
        for path in (self.root, self.other):
            path.mkdir()
            Store(path).transact(lambda _: ("project.created", {"id": path.name, "mode": "init"}), creating=True)
        ProjectRegistry(self.root).enroll("other", self.other)

    def request(self, **payload):
        return {"action": "planning.draft", "request_id": "request-a", "payload": payload}

    def test_request_replays_across_routes_to_same_workspace(self):
        with patch.object(commands, "handler") as route:
            route.return_value.return_value = {"id": "sample"}
            first = commands.dispatch(self.root, self.request(_project="other", goal="A"))
            self.assertEqual(first, commands.dispatch(self.other, self.request(goal="A")))
            route.return_value.assert_called_once_with(self.other, "planning.draft", {"goal": "A"})
            self.assertEqual(commands.dispatch(self.other, self.request(goal="B"))[0], 409)
            self.assertEqual(commands.dispatch(self.root, self.request(_project=str(self.other), goal="A"))[0], 400)
            self.assertEqual(commands.dispatch(self.root, self.request(_project=None, goal="A"))[0], 400)

    def test_concurrent_duplicate_cannot_invoke_twice(self):
        entered, finish = Event(), Event()

        def work(*_):
            entered.set()
            self.assertTrue(finish.wait(5))
            return {"id": "sample"}

        with patch.object(commands, "handler", return_value=work), ThreadPoolExecutor() as pool:
            first = pool.submit(commands.dispatch, self.root, self.request(goal="A"))
            try:
                self.assertTrue(entered.wait(5))
                code, reply = commands.dispatch(self.root, self.request(goal="A"))
                self.assertEqual((code, reply["error"]["code"]), (409, "outcome_unconfirmed"))
            finally:
                finish.set()
            self.assertEqual(first.result(timeout=5)[0], 200)

    def test_reject_duplicate_keys_and_nonfinite_numbers(self):
        for message in (b'{"action":"a","action":"b"}', b'{"payload":NaN}',
                        b'{"payload":1e400}', rb'{"payload":"\ud800"}'):
            with self.assertRaises(commands.CommandError):
                commands.decode(message)

    def test_uncertain_result_is_visible_and_replay_cannot_invoke_twice(self):
        with patch.object(commands, "handler") as route:
            route.return_value.side_effect = OSError("synthetic transport error")
            request = self.request(goal="A")
            original = commands.dispatch(self.root, request)
            self.assertEqual(original[0], 503)
            self.assertEqual(commands.dispatch(self.root, request), original)
            route.return_value.assert_called_once()
            receipt = commands.dispatch(self.root, {"action": "console.receipt", "request_id": "lookup",
                                                    "payload": {"id": "request-a"}})[1]["result"]
            self.assertEqual(receipt["state"], "uncertain")
            self.assertNotIn("reply", receipt)

    def test_notification_setting_is_project_scoped_and_status_omits_destination(self):
        endpoint = "https://receiver.example.test/approved"
        reference = "FIXTURE_NOTIFICATION_CREDENTIAL"
        request = {"action": "parallel.notifications.configure", "request_id": "child-delivery",
                   "payload": {"_project": "other", "enabled": True, "endpoint": endpoint,
                               "start_at": "2030-01-01T00:00:00Z", "kinds": ["execution"],
                               "bearer_env": reference}}
        code, reply = commands.dispatch(self.root, request)
        self.assertEqual(code, 200, reply)
        self.assertEqual(reply, commands.dispatch(self.root, request)[1])
        child = commands.console(self.root, "other")
        self.assertEqual(child["notifications"]["state"], "enabled")
        self.assertEqual(commands.console(self.root)["notifications"]["state"], "disabled")
        self.assertNotIn(endpoint, json.dumps([reply, child]))
        self.assertNotIn(reference, json.dumps([reply, child]))

    def test_fixture_command_flow_requires_grant_and_verifies_before_publishing(self):
        self.exercise_command_flow("fixture")

    def test_recorded_local_transport_uses_exact_model_and_measured_usage(self):
        Store(self.root).transact(lambda _: ("agent.registered", {
            "id": "provider-worker", "provider": "codex", "capabilities": ["document-specialist"],
            "scopes": ["reports"],
        }))

        def transport(provider, body, _deadline):
            self.assertEqual((provider, body["model"]), ("ollama", "fixture-model:1"))
            self.assertFalse(body["stream"])
            self.assertNotIn("tools", body)
            return {"model": body["model"], "done": True, "done_reason": "stop",
                    "message": {"role": "assistant", "content": "# Recorded report\n"},
                    "prompt_eval_count": 12, "eval_count": 5}

        with patch("workstreams.OS04.local_adapter._local_model", return_value=True), \
                patch("workstreams.OS04.local_adapter._chat", side_effect=transport) as request:
            result = self.exercise_command_flow("ollama", model="fixture-model:1", worker="provider-worker")
        request.assert_called_once()
        self.assertEqual(result["actual"]["tokens"], 17)
        self.assertEqual((self.root / "reports/sample.md").read_bytes(), b"# Recorded report\n")

    def test_provider_expansion_requires_new_plan_and_execution_approval(self):
        Store(self.root).transact(lambda _: ("agent.registered", {
            "id": "planner", "provider": "codex", "capabilities": ["planning-specialist"],
            "scopes": ["planning"],
        }))
        serial = 0

        def call(action, **payload):
            nonlocal serial
            serial += 1
            return commands.dispatch(self.root, {"action": action, "request_id": f"planning-{serial}",
                                                 "payload": payload})[1]

        expires = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat().replace("+00:00", "Z")
        draft = call("planning.draft", id="sample", provider="fixture",
                     goal="Write a Markdown report at reports/sample.md.")["result"]
        self.assertTrue(call("planning.approve", id="sample", digest=draft["digest"], expires=expires)["ok"])
        estimate = {"cost_microusd": 0, "wall_seconds": 20, "tokens": 200, "slots": 1}
        scope = {"plan": "sample", "digest": draft["digest"], "worker": "planner", "tool": "goal-planner",
                 "provider": "ollama", "model": "fixture-model:1", "target": "planning/sample.json",
                 "effect": "execute"}
        expand = {"id": "sample", "digest": draft["digest"], "grant_id": "plan-grant", "run_id": "run-plan"}
        job, = draft["jobs"]
        answer = {"jobs": [{"id": job["id"], "requirements": [{
            "source": "Markdown report", "statement": "Provide a Markdown report.",
            "check_ids": [job["checks"][0]["id"]],
        }]}]}
        provider_reply = {"model": scope["model"], "done": True, "done_reason": "stop",
                          "message": {"role": "assistant", "content": json.dumps(answer)},
                          "prompt_eval_count": 10, "eval_count": 5}
        with patch("workstreams.OS04.local_adapter._local_model", return_value=True), \
                patch("workstreams.OS04.local_adapter._chat", return_value=provider_reply) as request:
            self.assertFalse(call("planning.expand", **expand)["ok"])
            request.assert_not_called()
            self.assertTrue(call("governance.policy", mode="approved", tools=["goal-planner"], max_dispatches=1,
                                 limits=estimate)["ok"])
            grant = call("governance.request", id="plan-grant", scope=scope, estimate=estimate)["result"]
            self.assertTrue(call("governance.approve", id=grant["id"], fingerprint=grant["fingerprint"],
                                 expires=expires)["ok"])
            reply = call("planning.expand", **expand)
        self.assertTrue(reply["ok"], reply)
        request.assert_called_once()
        revised = reply["result"]
        self.assertNotEqual(revised["digest"], draft["digest"])
        self.assertEqual(revised["status"], "draft")
        self.assertIsNone(revised["approval"])
        self.assertFalse(call("planning.approve", id="sample", digest=draft["digest"], expires=expires)["ok"])
        self.assertTrue(call("planning.approve", id="sample", digest=revised["digest"], expires=expires)["ok"])
        preview, = call("parallel.preview", plan_id="sample")["result"]["jobs"]
        self.assertTrue(call("governance.request", id="new-work", scope=preview["scope"],
                             estimate=preview["estimate"])["ok"])

    def exercise_command_flow(self, provider, **selection):
        serial = 0

        def command(action, *, expected=200, **payload):
            nonlocal serial
            serial += 1
            code, reply = commands.dispatch(self.root, {"action": action, "request_id": f"fixture-{serial}",
                                                       "payload": payload})
            self.assertEqual(code, expected, reply)
            return reply.get("result")

        expires = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat().replace("+00:00", "Z")
        path = "reports/sample.md"
        plan = command("planning.draft", id="sample", provider=provider, artifact=path,
                       goal="Write a Markdown report at reports/sample.md.", **selection)
        command("planning.approve", id="sample", digest=plan["digest"], expires=expires)
        command("parallel.execute", plan_id="sample", expected=422)
        job, = command("parallel.preview", plan_id="sample")["jobs"]
        command("governance.policy", mode="approved", tools=[job["scope"]["tool"]], max_dispatches=1,
                limits={**job["estimate"], "wall_seconds": 60})
        grant = command("governance.request", id="fixture-grant", scope=job["scope"],
                        estimate=job["estimate"], max_runs=1)
        command("governance.approve", id=grant["id"], fingerprint=grant["fingerprint"], expires=expires)
        execution = command("parallel.execute", plan_id="sample", grants={job["id"]: grant["id"]},
                            workers=1, wait=True)
        self.assertEqual(execution["jobs"][0]["status"], "awaiting_verification", execution)
        self.assertFalse((self.root / path).exists())
        command("parallel.verify", plan_id="sample", job_id=job["id"])
        artifact = command("planning.artifact", id="sample", job_id=job["id"])["artifact"]
        self.assertEqual(artifact["sha256"], sha256((self.root / path).read_bytes()).hexdigest())
        return execution["jobs"][0]
