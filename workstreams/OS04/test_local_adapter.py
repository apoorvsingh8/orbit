import hashlib
import json
import time
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workstreams.OS04 import local_adapter, mission_worker


class LocalAdapterTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.runtime = self.root / ".project-os" / "service"
        self.runtime.mkdir(parents=True)
        self.spec = {"provider": "ollama", "model": "example:latest", "timeout_seconds": 5,
                     "estimate": {"tokens": 100}, "instruction": "Approved instruction"}

    def test_exact_model_candidate_and_no_repeat(self):
        reply = {"model": self.spec["model"], "done": True, "done_reason": "stop",
                 "message": {"role": "assistant", "content": "candidate\n"},
                 "prompt_eval_count": 10, "eval_count": 2}
        with patch.object(local_adapter, "_local_model", return_value=True), \
                patch.object(local_adapter, "_chat", return_value=reply) as call:
            result = local_adapter.run(self.root, self.spec, run_id="run-1", authorized=True)
            repeat = local_adapter.run(self.root, self.spec, run_id="run-1", authorized=True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["usage"], {"tokens": 12})
        self.assertEqual(result["result"]["sha256"], hashlib.sha256(b"candidate\n").hexdigest())
        self.assertEqual((self.runtime / result["result"]["path"]).read_bytes(), b"candidate\n")
        self.assertEqual(repeat["reason"], "dispatch_intent_already_exists")
        call.assert_called_once()
        self.assertEqual(call.call_args.args[1], {"model": self.spec["model"],
                         "messages": [{"role": "user", "content": self.spec["instruction"]}],
                         "stream": False, "options": {"num_predict": 100}})

    def test_planning_candidate_uses_direct_recorded_http_transport(self):
        self.spec.update(provider="lmstudio", model="local-model")
        reply = {"model": "local-model", "choices": [
            {"finish_reason": "stop", "message": {"role": "assistant", "content": '{"jobs": []}'}}
        ], "usage": {"total_tokens": 11}}
        with patch.object(local_adapter, "_local_model", return_value=True), \
                patch.object(local_adapter.http.client, "HTTPConnection") as connection:
            client = connection.return_value
            client.getresponse.return_value.status = 200
            client.getresponse.return_value.read1.side_effect = [json.dumps(reply).encode(), b""]
            result = mission_worker.produce_candidate(
                self.root, self.spec, run_id="plan-1", authorized=True,
            )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["usage"], {"tokens": 11})
        self.assertEqual(connection.call_args.args[:2], ("127.0.0.1", 1234))
        method, path, data, headers = client.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
        self.assertEqual(headers, {"Content-Type": "application/json"})
        self.assertNotIn("tools", json.loads(data))
        self.assertEqual((self.runtime / result["result"]["path"]).read_bytes(), b'{"jobs": []}')

    def test_redirect_is_not_followed(self):
        with patch.object(local_adapter.http.client, "HTTPConnection") as connection:
            client = connection.return_value
            client.getresponse.return_value.status = 302
            self.assertIsNone(local_adapter._chat("ollama", {}, time.monotonic() + 2))
        connection.assert_called_once()
        client.request.assert_called_once()

    def test_policy_and_model_proof_precede_chat(self):
        with patch.object(local_adapter, "_local_model", return_value=False) as proof, \
                patch.object(local_adapter, "_chat") as call:
            self.assertEqual(local_adapter.run(self.root, self.spec, run_id="x")["status"], "blocked")
            result = local_adapter.run(self.root, self.spec, run_id="x", authorized=True)
        self.assertEqual(result["reason"], "local_model_unverified")
        proof.assert_called_once()
        call.assert_not_called()
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_lmstudio_wrong_model_and_tool_request_fail_closed(self):
        self.spec.update(provider="lmstudio", model="local-model")
        for index, reply in enumerate((
            {"model": "other", "choices": [{"finish_reason": "stop",
             "message": {"role": "assistant", "content": "candidate"}}]},
            {"model": "local-model", "choices": [{"finish_reason": "stop",
             "message": {"role": "assistant", "content": "candidate", "tool_calls": [{}]}}]},
        )):
            with patch.object(local_adapter, "_local_model", return_value=True), \
                    patch.object(local_adapter, "_chat", return_value=reply):
                result = local_adapter.run(self.root, self.spec, run_id=f"run-{index}", authorized=True)
            self.assertEqual(result["status"], "uncertain")
            self.assertNotIn("result", result)
        self.assertFalse(list(self.runtime.glob("local-review-*")))
