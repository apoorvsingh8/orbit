"""Read-only native quota projection and command boundary fixtures."""

import json
from pathlib import Path
from time import monotonic
import unittest
from unittest.mock import patch

from project_os import provider_usage
from workstreams.OS04 import claude_usage_probe
from workstreams.OS04 import session_transport


CODEX = "codex-subscription"
CLAUDE = "claude-subscription"


class ProviderUsageTests(unittest.TestCase):
    def test_disabled_and_unsupported_probes_launch_nothing(self):
        with patch.object(provider_usage, "_codex_probe") as probe:
            result = provider_usage.probe_subscriptions(CODEX)
            self.assertEqual(result["status"], "disabled")
            self.assertIsNone(result["observed_at"])
            with patch.object(provider_usage.sys, "platform", "linux"):
                self.assertEqual(provider_usage.probe_subscriptions(CODEX, enabled=True)["status"], "unknown")
            probe.assert_not_called()
        for value in (False, 0, 46):
            with self.subTest(value=value), self.assertRaises(ValueError):
                provider_usage.probe_subscriptions(CODEX, timeout_seconds=value)

    def test_codex_normalizes_only_the_known_bucket(self):
        account = {"type": "chatgpt", "planType": "prolite", "email": "private@example.invalid"}
        response = {"rateLimits": {"limitId": "other", "primary": {"usedPercent": 0}},
                    "rateLimitsByLimitId": {"codex": {
                        "limitId": "codex",
                        "primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1790000000},
                        "secondary": {"usedPercent": 31.5, "windowDurationMins": 10080, "resetsAt": 1790010000},
                        "credits": {"hasCredits": False, "unlimited": False, "balance": "private"},
                    }}}
        row = provider_usage._codex_record(account, response)
        self.assertEqual(row["status"], "observed")
        primary, secondary = row["windows"]
        self.assertEqual((primary["used_percent"], secondary["used_percent"]), (100, 31.5))
        self.assertEqual(primary["duration_minutes"], 300)
        self.assertTrue(primary["resets_at"].endswith("Z"))
        self.assertIs(row["credits_available"], False)
        self.assertIs(row["credits_unlimited"], False)
        self.assertIsNone(row["paid_usage_enabled"])
        self.assertNotIn("private", json.dumps(row))

    def test_codex_preserves_both_explicit_native_credit_flags(self):
        account = {"type": "chatgpt", "planType": "prolite"}
        for flags, expected in (
            ({}, (None, None)), ({"hasCredits": False}, (False, None)), ({"unlimited": False}, (None, False)),
            ({"hasCredits": False, "unlimited": False}, (False, False)),
            ({"hasCredits": False, "unlimited": True}, (False, True)),
            ({"hasCredits": True}, (True, None)),
            ({"hasCredits": 0, "unlimited": "false"}, (None, None)),
        ):
            with self.subTest(flags=flags):
                result = provider_usage._codex_record(account, {"rateLimits": {"credits": flags}})
                self.assertEqual((result["credits_available"], result["credits_unlimited"]), expected)
                self.assertIsNone(result["paid_usage_enabled"])
        alternate = provider_usage._codex_record({"type": "apiKey", "planType": "prolite"}, {
            "rateLimits": {"credits": {"hasCredits": False, "unlimited": False}},
        })
        self.assertIsNone(alternate["credits_available"])
        self.assertIsNone(alternate["credits_unlimited"])
        self.assertIsNone(alternate["plan"])
        self.assertEqual(alternate["status"], "unknown")

    def test_undisclosed_values_stay_unknown_and_do_not_assume_zero(self):
        row = provider_usage._codex_record({"type": "chatgpt", "planType": "private"}, {
            "rateLimits": {"primary": {"usedPercent": False, "windowDurationMins": -1, "resetsAt": True}},
        })
        self.assertEqual(row["status"], "partial")
        self.assertIsNone(row["plan"])
        self.assertEqual(row["windows"], [{"id": "primary", "used_percent": None,
                                          "duration_minutes": None, "resets_at": None}])
        self.assertNotIn("private", json.dumps(row))
        self.assertEqual(provider_usage._claude_record(None, {})["status"], "unknown")
        self.assertEqual(provider_usage._claude_record("max", None)["status"], "partial")

    def test_native_codex_adapter_sends_only_read_only_methods(self):
        responses = iter(({"id": 1, "result": {}},
                          {"id": 2, "result": {"account": {"type": "chatgpt", "planType": "pro"}}},
                          {"id": 3, "result": {"rateLimits": {"primary": {"usedPercent": 1}}}}))
        with patch.object(session_transport, "_codex_command", return_value=(["fixture"], {}, Path("/tmp"))), \
                patch.object(session_transport, "Pipe") as pipe, \
                patch.object(provider_usage.subprocess, "Popen"), \
                patch("workstreams.OS04.cli_adapter._stop"):
            pipe.return_value.receive.side_effect = lambda _: next(responses)
            row = provider_usage._codex_probe(3, Path("/tmp"))
        sent = [call.args[0] for call in pipe.return_value.send.call_args_list]
        self.assertEqual([item["method"] for item in sent],
                         ["initialize", "initialized", "account/read", "account/rateLimits/read"])
        self.assertEqual(sent[2]["params"], {"refreshToken": False})
        self.assertEqual(row["windows"][0]["used_percent"], 1)

    def test_native_claude_adapter_keeps_only_observed_supported_metadata(self):
        transport = {"percentages": {"current_session": 35, "current_week": 70, "opaque-identifier": 80},
                     "paid_usage_enabled": False, "account": "private@example.invalid"}
        with patch("workstreams.OS04.claude_adapter._auth_status", return_value={"plan": "pro", "authenticated": True}), \
                patch("workstreams.OS04.claude_adapter._binary", return_value="/path/to/claude"), \
                patch.object(provider_usage.subprocess, "Popen") as spawn, \
                patch.dict("os.environ", {"ANTHROPIC_API_KEY": "secret", "CLAUDE_CONFIG_DIR": "/private/config"}):
            process = spawn.return_value.__enter__.return_value
            process.returncode = 0
            process.communicate.return_value = (json.dumps(transport).encode(), None)
            row = provider_usage._claude_probe(3, Path("/tmp"))
        self.assertEqual([item["id"] for item in row["windows"]], ["current_session", "current_week"])
        self.assertIs(row["paid_usage_enabled"], False)
        self.assertIsNone(row["credits_available"])
        self.assertNotIn("private", json.dumps(row))
        self.assertNotIn("ANTHROPIC_API_KEY", spawn.call_args.kwargs["env"])
        self.assertNotIn("CLAUDE_CONFIG_DIR", spawn.call_args.kwargs["env"])


class ClaudeUsagePanelTests(unittest.TestCase):
    def test_panel_extracts_fixed_windows_and_explicit_credit_state(self):
        screen = (b"Private station\x1b[24m Current session 0% used Resets 6pm "
                  b"Current week (all models)   100% used "
                  b"Current week (Sonnet only) 20.5% used Usage credits\x1b[0m Usage credits are off")
        self.assertEqual(claude_usage_probe.parse_usage(screen), {
            "percentages": {"current_session": 0, "current_week": 100, "current_week_sonnet": 20.5},
            "paid_usage_enabled": False,
        })

    def test_conflicts_and_unfamiliar_windows_do_not_supply_authority(self):
        screen = (b"Current session 20% used Current session 40% used "
                  b"Current week (unknown model) 15% used Current week (all models) not available "
                  b"Usage credits are off Usage credits are on")
        self.assertEqual(claude_usage_probe.parse_usage(screen), {"percentages": {}, "paid_usage_enabled": None})

    def test_interactive_probe_sends_only_trust_and_usage_in_verified_fixture(self):
        work = Path("/private/tmp/project-os-fixture/workspace")
        frames = [
            b"Trust this folder /private/tmp/project-os-fixture/workspace Yes, I trust this folder \xe2\x9d\xaf No, exit",
            b"\xe2\x9d\xaf Yes, I trust this folder No, exit",
            b"? for shortcuts",
            b"/usage Show current plan usage",
            b"Current session 11% used Usage credits are disabled",
        ]
        with patch.object(claude_usage_probe, "_collect", side_effect=frames), \
                patch.object(claude_usage_probe.os, "write") as write:
            row = claude_usage_probe._interact(17, monotonic() + 30, work)
        self.assertEqual([call.args[1] for call in write.call_args_list], [b"\x1b[A", b"\r", b"/usage", b"\r"])
        self.assertEqual(row["percentages"], {"current_session": 11})

    def test_native_session_cost_menu_description_qualifies_usage_only(self):
        work = Path("/private/tmp/project-os-fixture/workspace")
        frames = [
            b"Trust this folder /private/tmp/project-os-fixture/workspace \xe2\x9d\xaf Yes, I trust this folder",
            b"? for shortcuts",
            b"> /usage\n/usage Show session cost, plan usage, and activity stats\n/usage-credits Configure usage credits",
            b"Current session 25% used Current week (all models) 40% used Usage credits are off",
        ]
        with patch.object(claude_usage_probe, "_collect", side_effect=frames), \
                patch.object(claude_usage_probe.os, "write") as write:
            row = claude_usage_probe._interact(17, monotonic() + 30, work)
        self.assertEqual([call.args[1] for call in write.call_args_list], [b"\r", b"/usage", b"\r"])
        self.assertEqual(row["percentages"], {"current_session": 25, "current_week": 40})
        self.assertIs(row["paid_usage_enabled"], False)

    def test_probe_never_accepts_a_parent_or_submits_a_billing_command(self):
        work = Path("/private/tmp/project-os-fixture/workspace")
        with patch.object(claude_usage_probe, "_collect",
                          return_value=b"Trust this folder /private/tmp/project-os-fixture"), \
                patch.object(claude_usage_probe.os, "write") as write:
            self.assertEqual(claude_usage_probe._interact(17, monotonic() + 30, work), {})
            write.assert_not_called()
        frames = [
            b"Trust this folder /private/tmp/project-os-fixture/workspace \xe2\x9d\xaf Yes, I trust this folder",
            b"? for shortcuts",
            b"/usage-credits",
        ]
        with patch.object(claude_usage_probe, "_collect", side_effect=frames), \
                patch.object(claude_usage_probe.os, "write") as write:
            self.assertEqual(claude_usage_probe._interact(17, monotonic() + 30, work), {})
            self.assertEqual([call.args[1] for call in write.call_args_list], [b"\r", b"/usage"])

    def test_echoed_usage_without_a_native_menu_is_never_submitted(self):
        work = Path("/private/tmp/project-os-fixture/workspace")
        for echo in (b"> /usage", b"Unknown command: /usage", b"/usage-credits View plan usage",
                     b"> /usage\n/usage-credits Show session cost, plan usage, and activity stats"):
            with self.subTest(echo=echo):
                frames = [
                    b"Trust this folder /private/tmp/project-os-fixture/workspace \xe2\x9d\xaf Yes, I trust this folder",
                    b"? for shortcuts",
                    echo,
                ]
                with patch.object(claude_usage_probe, "_collect", side_effect=frames), \
                        patch.object(claude_usage_probe.os, "write") as write:
                    self.assertEqual(claude_usage_probe._interact(17, monotonic() + 30, work), {})
                self.assertEqual([call.args[1] for call in write.call_args_list], [b"\r", b"/usage"])
