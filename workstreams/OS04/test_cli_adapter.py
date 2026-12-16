import concurrent.futures
from hashlib import sha256
import json
from pathlib import Path
import sys
import stat
import tempfile
import unittest
from unittest.mock import patch

from workstreams.OS04 import cli_adapter


# The fake backend exercises the actual subprocess boundary without model calls.
FAKE = """
import json, os, pathlib, sys, time
argv = sys.argv[1:]
if '--version' in argv:
    print('codex-cli 0.173.0')
elif argv[-2:] == ['login', 'status']:
    print(pathlib.Path(__file__).with_name('login-status').read_text().strip(), file=sys.stderr)
else:
    assert argv[argv.index('--sandbox') + 1] == 'read-only'
    assert argv[argv.index('-a') + 1] == 'never'
    assert '--ephemeral' in argv and '--ignore-user-config' in argv
    assert 'OPENAI_API_KEY' not in os.environ and 'HTTPS_PROXY' not in os.environ
    assert not any('PRIVATE' in argument for argument in argv)
    assert argv[-1] == '-'
    assert str(pathlib.Path.cwd()) == argv[argv.index('--cd') + 1]
    assert 'model_provider="openai"' in argv or 'wire_api="responses"' in ' '.join(argv)
    assert "sqlite_home=" + json.dumps(os.environ["TMPDIR"]) in argv
    assert "log_dir=" + json.dumps(os.environ["TMPDIR"]) in argv
    assert "shell_snapshot" in argv and "memories" in argv
    instruction = sys.stdin.read()
    with pathlib.Path('launches').open('a') as output:
        output.write('launch\\n')
    if instruction == 'timeout':
        time.sleep(20)
    elif instruction == 'bad-event':
        print(json.dumps({'type': 'error', 'message': 'PRIVATE'}))
    elif instruction == 'nonzero':
        print("sqlite database private path: Operation not permitted", file=sys.stderr)
        sys.exit(1)
    elif instruction == 'transport':
        print(json.dumps({'type': 'turn.started'}))
        print(json.dumps({'type': 'error', 'message': 'stream disconnected from PRIVATE'}))
        sys.exit(1)
    elif instruction == 'no-answer':
        print(json.dumps({'type': 'turn.started'}))
        print(json.dumps({'type': 'turn.completed'}))
    else:
        print(json.dumps({'type': 'turn.started'}))
        if instruction == 'rerouted':
            print(json.dumps({'type': 'item.completed', 'item': {
                'type': 'error', 'message': 'model rerouted: requested -> alternate (PRIVATE)'}}))
        print(json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': instruction}}))
        print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 5, 'output_tokens': 3}}))
"""


class CliAdapterTests(unittest.TestCase):
    def setUp(self):
        self.fixture = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.fixture.cleanup)
        self.workspace = Path(self.fixture.name).resolve()
        self.binary = self.workspace / "codex-fixture"
        self.binary.write_text(f"#!{sys.executable}\n{FAKE}", encoding="utf-8")
        self.binary.chmod(0o700)
        self.login = self.workspace / "login-status"
        self.login.write_text("Logged in using ChatGPT", encoding="utf-8")
        self.request = {
            "id": "queue-1", "task": "task-1", "claim": "claim-1",
            "provider": "codex-subscription", "model": "gpt-5.4",
            "timeout_seconds": 5, "instruction": "PRIVATE",
        }

    def execute(self, *, run_id="run-1", authorized=True, **kwargs):
        return cli_adapter.run(
            self.workspace, self.request, run_id=run_id, executable=self.binary,
            authorized=authorized, runtime_dir=self.workspace, **kwargs,
        )

    def test_disabled_by_default_leaves_no_intent_or_process(self):
        result = cli_adapter.run(self.workspace, self.request, run_id="run-1", executable=self.binary)
        self.assertEqual(result["reason"], "execution_not_authorized")
        self.assertFalse(list(self.workspace.glob("codex-dispatch-*")))
        self.assertFalse((self.workspace / "launches").exists())

    def test_subscription_checks_route_and_keeps_receipt_sanitized(self):
        with patch.dict("os.environ", {
            "OPENAI_API_KEY": "bad-fixture-key",
            "HTTPS_PROXY": "bad-fixture-proxy",
            "CODEX_HOME": "bad-fixture-home",
        }):
            result = self.execute(expected_message="PRIVATE")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["usage"], {"input_tokens": 5, "output_tokens": 3, "tokens": 8})
        self.assertTrue(result["output_matches"])
        self.assertEqual(result["execution_stage"], "review_verified")
        self.assertNotIn("PRIVATE", json.dumps(result))
        reference = result["result"]
        self.assertEqual(reference["path"], "codex-review-run-1.txt")
        artifact = self.workspace / reference["path"]
        self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o600)
        self.assertEqual(artifact.read_bytes(), b"PRIVATE")
        self.assertEqual(reference["sha256"], sha256(b"PRIVATE").hexdigest())
        self.assertNotIn("PRIVATE", (self.workspace / "codex-dispatch-run-1.json").read_text())
        retry = self.execute()
        self.assertEqual(retry["reason"], "dispatch_intent_already_exists")
        self.assertEqual((self.workspace / "launches").read_text().splitlines(), ["launch"])

    @unittest.skipUnless(Path("/usr/bin/sandbox-exec").is_file(), "requires the macOS isolation backend")
    def test_isolated_subscription_home_excludes_host_skills(self):
        home, scratch = (self.workspace / name for name in ("host-home", "scratch"))
        (home / ".codex").mkdir(parents=True)
        scratch.mkdir()
        auth = home / ".codex/auth.json"
        auth.touch()
        environment = cli_adapter._env(home, "codex-subscription")
        with patch.object(Path, "home", return_value=home):
            wrapper = cli_adapter._isolated_subscription(scratch, environment)
        self.assertIsNotNone(wrapper)
        self.assertEqual(Path(environment["HOME"]), scratch)
        runtime = Path(environment["CODEX_HOME"])
        self.assertEqual(runtime / "auth.json", scratch / "codex-home/auth.json")
        self.assertEqual((runtime / "auth.json").readlink(), auth)
        self.assertFalse((Path(environment["HOME"]) / ".agents").exists())

    def test_api_key_status_and_invalid_provider_block_before_intent(self):
        self.login.write_text("Logged in using an API key", encoding="utf-8")
        result = self.execute()
        self.assertEqual(result["reason"], "chatgpt_login_unverified")
        self.request["provider"] = "custom"
        self.assertEqual(self.execute()["reason"], "invalid_request")
        self.assertFalse(list(self.workspace.glob("codex-dispatch-*")))
        self.assertFalse((self.workspace / "launches").exists())

    def test_timeout_and_bad_receipts_are_uncertain_and_never_relaunch(self):
        for instruction, reason, timeout in [
            ("timeout", "worker_timeout", 1), ("bad-event", "completion_event_unverified", 5),
            ("nonzero", "worker_nonzero_exit", 5),
        ]:
            with self.subTest(instruction=instruction):
                self.request.update(instruction=instruction, timeout_seconds=timeout)
                result = self.execute(run_id=instruction)
                self.assertEqual((result["status"], result["reason"]), ("uncertain", reason))
                if instruction == "nonzero":
                    self.assertEqual(result["exit_code"], 1)
                    self.assertEqual(result["execution_stage"], "process_started")
                    self.assertEqual(result["diagnostic"], "runtime_write_denied")
                    self.assertNotIn("private path", json.dumps(result))
                self.assertEqual(self.execute(run_id=instruction)["reason"],
                                 "dispatch_intent_already_exists")
        self.assertEqual((self.workspace / "launches").read_text().splitlines(), ["launch"] * 3)

    def test_server_reported_model_reroute_never_publishes_candidate(self):
        self.request["instruction"] = "rerouted"
        result = self.execute()
        self.assertEqual((result["status"], result["reason"]), ("uncertain", "codex_model_rerouted"))
        self.assertNotIn("alternate", json.dumps(result))
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertFalse(list(self.workspace.glob("codex-review-*")))
        self.assertEqual(self.execute()["reason"], "dispatch_intent_already_exists")

    def test_provider_failure_reports_cli_turn_without_exposing_message(self):
        self.request["instruction"] = "transport"
        result = self.execute()
        self.assertEqual(result["execution_stage"], "cli_turn_started")
        self.assertEqual(result["diagnostic"], "provider_transport_error")
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_missing_review_and_artifact_collision_are_uncertain(self):
        self.request["instruction"] = "no-answer"
        result = self.execute(run_id="no-answer")
        self.assertEqual((result["status"], result["reason"]),
                         ("uncertain", "final_review_missing"))
        existing = self.workspace / "codex-review-run-1.txt"
        existing.write_text("previous", encoding="utf-8")
        self.request["instruction"] = "PRIVATE"
        result = self.execute()
        self.assertEqual((result["status"], result["reason"]),
                         ("uncertain", "review_artifact_unverified"))
        self.assertEqual(existing.read_text(), "previous")

    def test_parallel_claimants_spawn_once(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.execute(), range(2)))
        self.assertEqual({result["status"] for result in results}, {"completed", "uncertain"})
        self.assertEqual((self.workspace / "launches").read_text().splitlines(), ["launch"])

    def test_oss_models_must_be_local_and_commands_use_only_fixed_loopback(self):
        self.request.update(provider="ollama", model="gpt-oss:20b")
        with patch.object(cli_adapter, "_local_json", return_value={"remote_model": "gpt-oss-cloud"}):
            self.assertEqual(self.execute()["reason"], "local_model_unverified")
        document = {"modelfile": "FROM /models/blobs/sha256-" + ("a" * 64) + "\n"}
        with patch.object(cli_adapter, "_local_json", return_value=document) as get:
            self.assertEqual(self.execute()["status"], "completed")
            self.assertEqual(get.call_args.args[:3], (11434, "POST", "/api/show"))
        with patch.object(cli_adapter, "_local_json", return_value={"models": [
            {"type": "llm", "loaded_instances": [{"id": "gpt-oss"}]},
        ]}):
            self.assertTrue(cli_adapter._local_model("lmstudio", "gpt-oss", 2))
            self.assertFalse(cli_adapter._local_model("lmstudio", "other", 2))

    def test_marker_left_by_prior_process_remains_fenced(self):
        marker = self.workspace / "codex-dispatch-run-1.json"
        marker.touch()
        result = self.execute()
        self.assertEqual((result["status"], result["reason"]),
                         ("uncertain", "dispatch_intent_already_exists"))
        self.assertFalse((self.workspace / "launches").exists())


if __name__ == "__main__":
    unittest.main()
