import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from project_os.capabilities import handle
from project_os.store import Store


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        Store(self.root).transact(
            lambda _: ("project.created", {"id": "synthetic", "mode": "init"}), creating=True
        )

    def write(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")

    def test_workspace_declarations_redact_values_and_keep_apps_unknown(self):
        self.write(".agents/skills/project-skill/SKILL.md", "private contents")
        self.write(".claude/settings.json", json.dumps({
            "enabledPlugins": {"example@market": True, "disabled@market": False},
            "permissions": {"allow": ["Read(private-data)", "Bash(hidden command)"]},
        }))
        self.write(".mcp.json", json.dumps({"mcpServers": {"candidate": {"command": "private executable"}}}))
        self.write(".codex/config.toml", '[mcp_servers.synthetic]\ncommand="private args"\n')
        result = handle(self.root, "capabilities.list", {})
        codex, claude = (result["providers"][name] for name in ("codex", "claude"))
        self.assertEqual({item["id"] for item in codex["items"]}, {"project-skill", "synthetic"})
        self.assertEqual({item["id"] for item in claude["items"]}, {"Bash", "Read", "candidate", "example@market"})
        self.assertTrue(all(item["execution"] == "unapproved" for item in claude["items"]))
        self.assertEqual(claude["connected_apps"], "unknown")
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("hidden", json.dumps(result))

    def test_home_inventory_requires_opt_in_and_reads_only_install_metadata(self):
        setup = {
            ".agents/skills/user-skill/SKILL.md",
            ".codex/plugins/cache/market/example/1.0/.codex-plugin/plugin.json",
            ".codex/plugins/cache/market/example/2.0/plugin.json",
            ".codex/plugins/cache/market/example/2.0/skills/bundled/SKILL.md",
            ".claude/skills/personal/SKILL.md",
            ".claude/plugins/cache/vendor/assistant/1.0/.claude-plugin/plugin.json",
            ".codex/auth.json", ".claude/.credentials.json", ".claude.json",
        }
        for path in setup:
            self.write("synthetic-home/" + path, "credential-or-manifest-body")
        home = self.root / "synthetic-home"
        (home / ".agents/skills/symlinked").symlink_to("user-skill", target_is_directory=True)
        (home / ".codex/plugins/cache/linked").symlink_to("market", target_is_directory=True)
        (home / ".claude/skills/no-manifest").mkdir()
        (home / ".claude/skills/no-manifest/SKILL.md").symlink_to("../personal/SKILL.md")
        with patch.dict(os.environ, {"HOME": str(home)}), patch("project_os.capabilities.utc_now") as time:
            time.return_value = "2026-12-15T10:00:00Z"
            with patch("workstreams.OS04.capability_discovery.scan") as scan:
                self.assertEqual(handle(self.root, "capabilities.list", {})["providers"]["codex"]["items"], [])
                with self.assertRaisesRegex(ValueError, "Enable capability discovery"):
                    handle(self.root, "capabilities.refresh", {"provider": "codex"})
                scan.assert_not_called()
            for provider in ("codex", "claude"):
                config = {"provider": provider, "source": "user", "enabled": True}
                self.assertEqual(handle(self.root, "capabilities.configure", config)["status"], "not_collected")
                with patch("workstreams.OS04.capability_discovery.os.open", wraps=os.open) as opened:
                    handle(self.root, "capabilities.refresh", {"provider": provider})
                home_opened = [call.args[0] for call in opened.call_args_list]
                self.assertFalse(any(str(path).endswith(("SKILL.md", "plugin.json", "auth.json", "credentials.json",
                                                         ".claude.json")) for path in home_opened))
            result = handle(self.root, "capabilities.list", {})["providers"]
            self.assertEqual({row["id"] for row in result["codex"]["items"]},
                             {"user-skill", "example@market", "example@market.bundled"})
            self.assertEqual({row["id"] for row in result["claude"]["items"]}, {"personal", "assistant@vendor"})
            self.assertNotIn(str(home), json.dumps(result))
            self.assertNotIn("credential-or-manifest-body", json.dumps(result))
            self.assertEqual(result["codex"]["user_discovery"]["status"], "fresh")
            time.return_value = "2026-12-16T10:00:00Z"
            self.assertEqual(handle(self.root, "capabilities.list", {})["providers"]["codex"]["items"], [])
            handle(self.root, "capabilities.configure", {"provider": "codex", "source": "user", "enabled": False})
            self.assertEqual(handle(self.root, "capabilities.list", {})["providers"]["codex"]["user_discovery"],
                             {"status": "disabled"})

    def test_host_metadata_is_scoped_fresh_and_unapproved(self):
        now = "2026-12-15T10:00:00Z"
        envelope = {"project_id": "synthetic", "provider": "codex", "observed_at": now, "items": [
            {"kind": "mcp_tool", "id": "query", "server": "server"},
            {"kind": "mcp", "id": "server", "auth": "unauthenticated"},
            {"kind": "app", "id": "docs", "auth": "authenticated"},
            {"kind": "app", "id": "public", "auth": "not_required"},
            {"kind": "app", "id": "unknown", "auth": "unknown"},
        ]}
        with patch("project_os.capabilities.utc_now", return_value=now) as time:
            with self.assertRaisesRegex(ValueError, "Enable capability discovery"):
                handle(self.root, "capabilities.import", envelope)
            handle(self.root, "capabilities.configure", {"provider": "codex", "source": "host", "enabled": True})
            for invalid in (
                {**envelope, "project_id": "another-project"},
                {**envelope, "observed_at": "2026-12-15T09:45:00Z"},
                {**envelope, "observed_at": "2026-12-15T10:00:01Z"},
                {**envelope, "items": [envelope["items"][0]]},
                {**envelope, "items": [{**envelope["items"][1], "token": "private-value"}]},
            ):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    handle(self.root, "capabilities.import", invalid)
            receipt = handle(self.root, "capabilities.import", envelope)
            self.assertEqual(receipt["status"], "fresh")
            with self.assertRaisesRegex(ValueError, "not newer"):
                handle(self.root, "capabilities.import", envelope)
            result = handle(self.root, "capabilities.list", {})["providers"]
            codex = result["codex"]
            self.assertEqual(codex["connected_apps"], "host_reported")
            self.assertEqual(codex["effective_tools"], "host_reported")
            self.assertEqual({row["id"]: row["auth"] for row in codex["items"]}, {
                "docs": "authenticated", "server": "unauthenticated", "query": "unauthenticated",
                "public": "not_required", "unknown": "unknown",
            })
            self.assertTrue(all(row["execution"] == "unapproved" for row in codex["items"]))
            self.assertEqual(result["claude"]["connected_apps"], "unknown")
            saved = self.root / ".project-os/service/capability-discovery.json"
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("private-value", saved.read_text())
            time.return_value = "2026-12-15T10:15:00Z"
            stale = handle(self.root, "capabilities.list", {})["providers"]["codex"]
            self.assertEqual(stale["host_metadata"]["status"], "stale")
            self.assertEqual(stale["connected_apps"], "unknown")
            self.assertEqual(stale["effective_tools"], "unknown")
            self.assertEqual(stale["items"], [])
            # An empty fresh report replaces, rather than merges with, former metadata.
            receipt = handle(self.root, "capabilities.import", {**envelope, "observed_at": time.return_value, "items": []})
            self.assertEqual(receipt["status"], "fresh")
            self.assertEqual(handle(self.root, "capabilities.list", {})["providers"]["codex"]["items"], [])
            handle(self.root, "capabilities.configure", {"provider": "codex", "source": "host", "enabled": False})
            self.assertEqual(handle(self.root, "capabilities.list", {})["providers"]["codex"]["host_metadata"],
                             {"status": "disabled"})

    def test_subscription_probe_checks_policy_and_never_claims_inference(self):
        with patch("workstreams.OS04.claude_adapter.probe") as provider:
            report = handle(self.root, "capabilities.probe", {"provider": "claude-subscription", "model": "m"})
            provider.assert_not_called()
        self.assertEqual(report["reason"], "subscription_disabled")
        with patch("workstreams.OS04.local_adapter.probe", return_value={
            "available": True, "provider": "ollama", "reason": "local_model_verified",
            "secret": "private",
        }):
            report = handle(self.root, "capabilities.probe", {"provider": "ollama", "model": "m"})
        self.assertTrue(report["available"])
        self.assertFalse(report["inference_verified"])
        self.assertNotIn("secret", report)

    def test_usage_preserves_measured_estimated_and_pending_quantities(self):
        rows = {
            "a": {"spec": {"provider": "ollama"}, "usage_basis": "measured",
                  "reservation": {"actual": {"tokens": 7}}},
            "b": {"spec": {"provider": "ollama"}, "usage_basis": "reserved_estimate",
                  "reservation": {"actual": {"tokens": 11}}},
            "c": {"spec": {"provider": "ollama"}, "status": "uncertain",
                  "reservation": {"actual": None, "estimate": {"tokens": 13}}},
        }
        with patch("project_os.capabilities.ServiceJournal.replay", return_value=(3, rows)):
            result = handle(self.root, "capabilities.usage", {})
        self.assertEqual(result, {
            "scope": "workspace_ledger", "account_usage": "unknown",
            "providers": [{"provider": "ollama", "measured_tokens": 7,
                           "estimated_tokens": 11, "reserved_tokens": 13}],
        })
