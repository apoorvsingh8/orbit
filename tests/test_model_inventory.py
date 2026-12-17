"""Catalog fixtures only. No local CLIs or credentials required."""
from contextlib import nullcontext
import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from project_os import model_inventory as mi


class ModelInventoryTests(unittest.TestCase):
    def test_codex_lists_pages_without_creating_a_thread(self):
        pipe = MagicMock()
        pipe.receive.side_effect = [
            {"id": 1, "result": {}},
            {"id": 2, "result": {"data": [{"model": "gpt-a", "id": "secret"}], "nextCursor": "cursor"}},
            {"id": 3, "result": {"data": [{"model": "gpt-b"}, {"model": "gpt-a"}, {"model": "sk-hidden"},
                                           {"model": "default"}, {"model": "../../file"}, {"id": "ignore"}]}},
        ]
        with patch.object(mi, "_transport", return_value=nullcontext(pipe)), \
                patch.object(mi.session_transport, "_codex_command", return_value=([], {}, Path("."))):
            self.assertEqual(mi._codex(Path(".")), ({"gpt-a", "gpt-b"}, {"default"}, False))
        messages = [call.args[0] for call in pipe.send.call_args_list]
        self.assertEqual([m["method"] for m in messages], ["initialize", "initialized", "model/list", "model/list"])
        self.assertEqual(messages[-1]["params"], {"limit": 50, "cursor": "cursor"})

    def test_claude_control_only_excludes_account_and_descriptions(self):
        pipe = MagicMock()
        pipe.receive.return_value = {"type": "control_response", "response": {
            "request_id": "catalog", "subtype": "success", "response": {
                "account": {"email": "secret"}, "models": [{"value": "sonnet", "description": "claude-fake-4"},
                {"value": "claude-sonnet-4-6"}, {"value": "sk-hidden"}, {"value": "private email"}]}}}
        with (patch.object(mi, "_transport", return_value=nullcontext(pipe)),
              patch.object(mi.claude_adapter, "_binary", return_value="fixture"),
              patch.object(mi.claude_adapter, "_child_env", return_value={}),
              patch.object(mi.claude_adapter, "_managed_configuration_present", return_value=False),
              patch.object(mi.claude_adapter, "_isolated_runtime", return_value=["guard"])):
            self.assertEqual(mi._claude(Path(".")), ({"claude-sonnet-4-6"}, {"sonnet"}, False))
        pipe.send.assert_called_once_with({"type": "control_request", "request_id": "catalog",
                                           "request": {"subtype": "initialize", "hooks": {}}})

    def test_configured_versus_observed_and_authorized(self):
        routes = {"codex": "gpt-a", "build@codex": "gpt-b", "claude": "claude-sonnet-4-6"}
        for enabled in (True, False):
            auth = {"enabled": True, "routes": routes} if enabled else {"enabled": False}
            with (patch.object(mi.team_policy, "status", return_value=auth),
                  patch.object(mi.governance, "_read"), patch.object(mi.team_policy, "receipt"),
                  patch.object(mi, "read", return_value={"routes": routes, "binding": "secret"}),
                  patch.object(mi, "_catalog", side_effect=[(True, "observed", {"gpt-b", "gpt-c"}, set()),
                                                          (True, "aliases_only", set(), {"sonnet"})])):
                result = mi.inventory(Path("."))
            self.assertEqual(result["routes"], routes)
            codex = result["providers"]["codex"]
            self.assertEqual(codex["configured_only"], ["gpt-a"])
            self.assertEqual(codex["authorized"], ["gpt-a", "gpt-b"] if enabled else [])
            self.assertEqual(result["providers"]["claude"]["configured_only"], ["claude-sonnet-4-6"])
            self.assertNotIn("secret", json.dumps(result))

    def test_timeout_closes_pipe_and_stops_process(self):
        process, pipe = MagicMock(), MagicMock()
        pipe.receive.return_value = None
        with (patch.object(mi.sys, "platform", "darwin"),
              patch.object(mi.cli_adapter, "_binary", return_value="fixture"),
              patch.object(mi, "TemporaryDirectory", return_value=nullcontext(".")),
              patch.object(mi.session_transport, "_codex_command", return_value=([], {}, Path("."))),
              patch.object(mi.subprocess, "Popen", return_value=nullcontext(process)),
              patch.object(mi.session_transport, "Pipe", return_value=pipe),
              patch.object(mi.cli_adapter, "_stop") as stop):
            self.assertEqual(mi._catalog("codex"), (True, "timeout", set(), set()))
        stop.assert_called_once_with(process)
        pipe.selector.close.assert_called_once()

    def test_unavailable_probes_are_sanitized(self):
        with (patch.object(mi.sys, "platform", "darwin"),
              patch.object(mi.cli_adapter, "_binary", side_effect=[None, "fixture"]),
              patch.object(mi, "TemporaryDirectory", return_value=nullcontext(".")),
              patch.object(mi, "_claude", side_effect=ValueError("secret"))):
            self.assertEqual(mi._catalog("codex"), (False, "missing", set(), set()))
            self.assertEqual(mi._catalog("claude"), (True, "unavailable", set(), set()))
