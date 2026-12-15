import os
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from workstreams.OS04 import desktop_runtime_probe


AT = "2026-12-15T20:00:00Z"


class EndpointTests(unittest.TestCase):
    def setUp(self):
        registry = patch.object(desktop_runtime_probe, "targets", return_value={
            "project_id": "project-os", "thread_ids": ["allowed"],
        })
        registry.start()
        self.addCleanup(registry.stop)

    def test_absent_default_never_attempts_to_connect(self):
        with patch.object(Path, "lstat", side_effect=FileNotFoundError), \
                patch.object(desktop_runtime_probe.socket, "socket") as channel:
            result = desktop_runtime_probe.probe("/", "/default.sock")
        self.assertEqual(result["endpoint"], "absent")
        self.assertEqual(result["desktop_runtime_identity"], "unverified")
        channel.assert_not_called()

    def test_regular_socket_name_and_foreign_socket_are_rejected(self):
        for mode, uid in [(stat.S_IFREG, os.geteuid()), (stat.S_IFSOCK, os.geteuid() + 1)]:
            with self.subTest(mode=mode, uid=uid), \
                    patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=mode, st_uid=uid)), \
                    patch.object(desktop_runtime_probe.socket, "socket") as channel:
                result = desktop_runtime_probe.probe("/", "/foreign.sock")
            self.assertEqual(result["endpoint"], "unsupported")
            channel.assert_not_called()

    def test_metadata_only_binding_and_unverified_identity(self):
        path = SimpleNamespace(st_mode=stat.S_IFSOCK, st_uid=os.geteuid())
        for returned in ("allowed", "wrong-id"):
            with self.subTest(returned=returned), patch.object(Path, "lstat", return_value=path), \
                    patch.object(desktop_runtime_probe.socket, "socket"), \
                    patch.object(desktop_runtime_probe, "UnixWebSocket") as transport:
                client = transport.return_value
                client.response.side_effect = [({"result": {}}, AT), ({"result": {"thread": {
                    "id": returned, "status": {"type": "active",
                                              "activeFlags": ["waitingOnApproval", "unknown"]},
                    "preview": "private", "turns": [{"text": "private"}],
                }}}, AT)]
                result = desktop_runtime_probe.probe("/", "/explicit.sock")
            self.assertEqual(result["endpoint"], "reachable")
            self.assertEqual(result["desktop_runtime_identity"], "unverified")
            self.assertEqual(result["source"], "codex_app_server")
            sent = [call.args[0] for call in client.send.call_args_list]
            self.assertEqual([message["method"] for message in sent],
                             ["initialize", "initialized", "thread/read"])
            self.assertEqual(sent[-1]["params"], {"threadId": "allowed", "includeTurns": False})
            expected = [{"thread_id": "allowed", "observed_at": AT, "status": "active",
                         "flags": ["waitingOnApproval"]}] if returned == "allowed" else []
            self.assertEqual(result["samples"], expected)
