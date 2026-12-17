"""Synthetic Desktop observations. No native tools or allowance consumed."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from project_os.codex_visible import completed_turn, included_usage, visible_worker


class CodexVisibleTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.worker, self.coordinator, self.project, self.turn = [str(uuid4()) for _ in range(4)]
        self.row = {"id": self.worker, "kind": "codex", "cwd": str(self.root), "hostId": "local"}
        self.sidebar = {"threads": [self.row | {"projectId": self.project}]}
        self.detail = {"thread": self.row, "turns": []}

    def visible(self, **updates):
        kwargs = {"project_id": self.project, "before": {self.coordinator},
                  "sidebar": self.sidebar, "detail": self.detail}
        return visible_worker(self.root, self.worker, **(kwargs | updates))

    def test_required_native_read_and_desktop_project_placement(self):
        self.assertTrue(self.visible())
        self.assertFalse(self.visible(before={self.coordinator, self.worker}))
        self.assertFalse(self.visible(project_id=str(uuid4())))
        self.assertFalse(self.visible(sidebar={"threads": []}))
        self.assertFalse(self.visible(sidebar={"pinnedThreads": self.sidebar["threads"]}))
        for fields in ({"hostId": "other"}, {"kind": "chatgpt"}, {"id": self.coordinator},
                       {"cwd": "."}, {"cwd": str(self.root.parent)}, {"parentThreadId": self.coordinator}):
            self.assertFalse(self.visible(detail={"thread": self.row | fields}))
            self.assertFalse(self.visible(sidebar={"threads": [self.sidebar["threads"][0] | fields]}))

    def test_completion_requires_exact_successful_turn_and_thread(self):
        turn = {"id": self.turn, "status": "completed", "error": None}
        other = turn | {"id": str(uuid4())}
        read = self.detail | {"turns": [other, turn]}
        self.assertTrue(completed_turn(self.root, self.worker, self.turn, read))
        self.assertFalse(completed_turn(self.root, self.coordinator, self.turn, read))
        for turns in ([other], [turn, turn], [turn | {"status": "inProgress"}],
                      [turn | {"status": "failed"}], [turn | {"error": {"message": "private"}}]):
            self.assertFalse(completed_turn(self.root, self.worker, self.turn, read | {"turns": turns}))

    def test_included_codex_bucket_only(self):
        limits = {"limitId": "codex", "planType": "prolite", "primary": {"usedPercent": 10},
                  "credits": {"hasCredits": False, "unlimited": False}}
        response = {"ordinaryUsageAllowed": True, "rateLimits": limits}
        self.assertTrue(included_usage(response))
        self.assertFalse(included_usage(response | {"ordinaryUsageAllowed": False}))
        self.assertFalse(included_usage(response | {"rateLimitsByLimitId": {"different": limits}}))
        for fields in ({"limitId": "different"}, {"planType": None}, {"primary": {"usedPercent": 100}},
                       {"credits": {"hasCredits": True, "unlimited": False}}, {"spendControlReached": True}):
            self.assertFalse(included_usage(response | {"rateLimitsByLimitId": {"codex": limits | fields}}))
