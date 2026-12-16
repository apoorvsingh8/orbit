import json
from hashlib import sha256
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from workstreams.OS04 import claude_adapter, mission_worker


MODEL = "claude-sonnet-4-6"
AUTH = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max"}
FAKE = """
import json, os, pathlib, sys, time
argv = sys.argv[1:]
fixture = pathlib.Path(__file__).parent
assert os.environ['TMPDIR'] == str(pathlib.Path.cwd())
assert not any(key in os.environ for key in ('ANTHROPIC_API_KEY', 'ANTHROPIC_BASE_URL',
    'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CONFIG_DIR', 'AWS_PROFILE',
    'GOOGLE_APPLICATION_CREDENTIALS', 'HTTPS_PROXY', 'WORKSPACE_PRIVATE'))
if argv == ['--version']:
    print('2.1.216 (Claude Code)')
elif argv[-3:] == ['auth', 'status', '--json']:
    assert argv[:3] == ['--safe-mode', '--setting-sources', '']
    print((fixture / 'auth.json').read_text())
else:
    assert argv[:3] == ['--safe-mode', '--setting-sources', '']
    assert '--bare' not in argv and '--fallback-model' not in argv
    assert argv[argv.index('--tools') + 1] == ''
    assert json.loads(argv[argv.index('--mcp-config') + 1]) == {'mcpServers': {}}
    assert '--strict-mcp-config' in argv and '--no-session-persistence' in argv
    settings = json.loads(argv[argv.index('--settings') + 1])
    assert settings['disableAllHooks'] is True
    assert settings['fallbackModel'] == [] and settings['availableModels'] == ['claude-sonnet-4-6']
    assert os.environ['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'claude-sonnet-4-6'
    assert argv[argv.index('--prompt-suggestions') + 1] == 'false'
    assert argv[argv.index('--max-turns') + 1] == '1'
    assert argv[argv.index('--model') + 1] == 'claude-sonnet-4-6'
    with (fixture / 'invocations').open('a') as log:
        log.write('one\\n')
    prompt = sys.stdin.read()
    if prompt == 'timeout':
        time.sleep(4)
    elif prompt == 'nonzero':
        print('usage limit with synthetic private detail', file=sys.stderr)
        sys.exit(1)
    elif prompt == 'malformed':
        print('invalid receipt with private detail')
    else:
        print((fixture / 'result.json').read_text())
"""


class ClaudeWorkerTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(fixture.cleanup)
        self.workspace = Path(fixture.name).resolve()
        self.runtime = self.workspace / ".project-os" / "service"
        self.runtime.mkdir(parents=True)
        self.executable = self.workspace / "claude-fixture"
        self.executable.write_text(f"#!{sys.executable}\n{FAKE}", encoding="utf-8")
        self.executable.chmod(0o700)
        self.auth = self.workspace / "auth.json"
        self.auth.write_text(json.dumps({**AUTH, "email": "private-fixture"}), encoding="utf-8")
        self.result = self.workspace / "result.json"
        self.write_result()
        self.spec = {"id": "q", "task": "t", "claim": "c", "provider": "claude-subscription",
                     "model": MODEL, "timeout_seconds": 5, "instruction": "Return a synthetic candidate."}
        sandbox = patch.object(claude_adapter, "_isolated_runtime", return_value=[])
        managed = patch.object(claude_adapter, "_managed_configuration_present", return_value=False)
        for fixture_patch in (sandbox, managed):
            fixture_patch.start()
            self.addCleanup(fixture_patch.stop)

    def write_result(self, **changes):
        data = {"type": "result", "subtype": "success", "is_error": False,
                "result": "candidate – private\n",
                "usage": {"input_tokens": 8, "output_tokens": 5, "cache_creation_input_tokens": 3,
                          "cache_read_input_tokens": 2},
                "modelUsage": {MODEL: {}}, "session_id": "private-fixture", "total_cost_usd": 0.01}
        self.result.write_text(json.dumps({**data, **changes}), encoding="utf-8")

    def run_worker(self, *, run_id="run-1", authorized=True, usage_credits_disabled=True):
        return claude_adapter.run(self.workspace, self.spec, run_id=run_id, authorized=authorized,
                                  executable=self.executable,
                                  usage_credits_disabled=usage_credits_disabled)

    def test_authorization_and_account_usage_gate_precede_subprocess(self):
        with patch.object(claude_adapter, "_metadata") as cli:
            self.assertEqual(self.run_worker(authorized=False)["reason"], "execution_not_authorized")
            self.assertEqual(self.run_worker(usage_credits_disabled=False)["reason"],
                             "claude_usage_credits_unverified")
        cli.assert_not_called()
        self.assertFalse(list(self.runtime.iterdir()))

    def test_alternative_or_unknown_routes_fail_closed(self):
        for index, override in enumerate((
            {"authMethod": "OAuth"}, {"subscriptionType": "free"}, {"apiProvider": "bedrock"},
            {"apiKeySource": "/login managed key"}, {"subscriptionType": None}, {"loggedIn": False},
        )):
            with self.subTest(override=override):
                self.auth.write_text(json.dumps({**AUTH, **override}), encoding="utf-8")
                result = self.run_worker(run_id=f"blocked-{index}")
                self.assertEqual((result["status"], result["reason"]),
                                 ("blocked", "claude_max_login_unverified"))
        self.assertFalse(list(self.runtime.iterdir()))

    def test_guarded_pro_route_uses_effective_user(self):
        self.auth.write_text(json.dumps({**AUTH, "subscriptionType": "pro"}), encoding="utf-8")
        from pwd import getpwuid
        with patch.dict(os.environ, {"USER": "untrusted-override"}):
            result = self.run_worker()
            actual = claude_adapter._child_env(self.workspace, self.runtime)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(actual["USER"], getpwuid(os.geteuid()).pw_name)

    def test_success_strips_environment_and_stages_only_private_answer(self):
        injected = dict.fromkeys(("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN",
                                  "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "AWS_PROFILE",
                                  "GOOGLE_APPLICATION_CREDENTIALS", "HTTPS_PROXY", "WORKSPACE_PRIVATE"),
                                 "fixture-injected")
        with patch.dict(os.environ, injected):
            result = self.run_worker()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["usage"], {"tokens": 18})
        expected = "candidate – private\n".encode()
        reference = result["result"]
        artifact = self.runtime / reference["path"]
        self.assertEqual(artifact.read_bytes(), expected)
        self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o600)
        self.assertEqual(reference["sha256"], sha256(expected).hexdigest())
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("total_cost_usd", result)
        self.assertEqual(self.run_worker()["reason"], "dispatch_intent_already_exists")
        self.assertEqual((self.workspace / "invocations").read_text(), "one\n")

    def test_model_drift_unknown_usage_and_invalid_result(self):
        self.write_result(modelUsage={"claude-haiku-4-5-20251001": {}})
        self.assertEqual(self.run_worker()["reason"], "claude_model_mismatch")
        self.write_result(usage={"input_tokens": True, "output_tokens": 5})
        success = self.run_worker(run_id="unknown-usage")
        self.assertEqual(success["status"], "completed")
        self.assertIsNone(success["usage"])
        self.spec["instruction"] = "malformed"
        malformed = self.run_worker(run_id="invalid-envelope")
        self.assertEqual(malformed["reason"], "completion_event_unverified")
        self.assertNotIn("detail", malformed)

    def test_missing_model_identity_holds_the_run_without_a_review(self):
        for index, value in enumerate((None, {}, {MODEL: None})):
            with self.subTest(value=value):
                self.write_result(modelUsage=value)
                result = self.run_worker(run_id=f"missing-{index}")
                self.assertEqual((result["status"], result["reason"]),
                                 ("uncertain", "claude_model_unverified"))
                self.assertNotIn("result", result)
        self.assertFalse(list(self.runtime.glob("claude-review-*")))

    def test_timeout_and_failure_reserve_run_without_relaunch(self):
        self.spec.update(instruction="timeout", timeout_seconds=1)
        timeout = self.run_worker()
        self.assertEqual((timeout["status"], timeout["reason"]), ("uncertain", "worker_timeout"))
        self.spec.update(instruction="nonzero", timeout_seconds=5)
        failure = self.run_worker(run_id="nonzero")
        self.assertEqual(failure["reason"], "worker_nonzero_exit")
        self.assertEqual(failure["diagnostic"], "subscription_rate_limited")
        self.assertNotIn("private", json.dumps(failure))
        self.assertEqual(self.run_worker(run_id="nonzero")["reason"], "dispatch_intent_already_exists")

    def test_mission_dispatches_claude_without_publishing(self):
        result = mission_worker.execute(
            self.workspace, self.spec, run_id="mission-1", artifact="docs/output.txt",
            authorized=True, executable=self.executable, usage_credits_disabled=True,
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["provider"], "claude-subscription")
        self.assertFalse((self.workspace / "docs").exists())

    def test_route_requires_an_explicit_claude_model_identifier(self):
        self.spec["model"] = "sonnet"
        self.assertEqual(self.run_worker()["reason"], "invalid_request")
        self.assertFalse(list(self.runtime.iterdir()))


if __name__ == "__main__":
    unittest.main()
