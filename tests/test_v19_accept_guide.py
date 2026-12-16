"""Independent guided onboarding acceptance over the installed CLI and dashboard."""

import os
import unittest

import test_v18_accept_workspace as workspace_fixture


ENABLED = os.environ.get("PROJECT_OS_V19_ACCEPT") == "1"
GOAL = "Prepare a draft checklist for the fictional Harbor release."
STATUS = "lifecycle.guide.status"
UPDATE = "lifecycle.guide.update"


class InstalledGuide(workspace_fixture.InstalledWorkspace):
    def setup_project(self, *args):
        self.guided_setup = super().setup_project("--guided", "--plans", "none", *args)
        return self.guided_setup

    def guide(self, *, cli=False):
        return self.invoke_action(STATUS, cli=cli)

    def advance(self, current, operation="next", **fields):
        return self.invoke_action(UPDATE, operation=operation, revision=current["revision"], **fields)

    def recorded_files(self):
        return {name: data for name, data in self.state_hashes().items()
                if not name.endswith(("cache.sqlite3", "-shm", "-wal", ".lock"))}


@unittest.skipUnless(ENABLED, "set PROJECT_OS_V19_ACCEPT=1 for guided onboarding acceptance")
class V19Guide(InstalledGuide):
    def test_first_use_replays_safely_and_creates_only_one_draft(self):
        self.assertEqual(self.guided_setup["onboarding"]["href"], "#onboarding")
        self.assertEqual(self.guided_setup["onboarding"]["url"], self.origin + "/#onboarding")
        before = self.recorded_files()
        initial = self.guide()
        self.assertEqual(initial, self.guide(cli=True))
        self.assertEqual(initial["project_id"], "candidate")
        self.assertEqual(initial["step"], "project")
        self.assertEqual(initial["plans"], ["none"])
        self.assertEqual(self.recorded_files(), before, "Opening a guide wrote a durable record")

        move = self.message(UPDATE, operation="next", revision=initial["revision"])
        first = self.post(move)[1]
        self.assertEqual(self.command(move), first, "Exact browser retry differed on the CLI")
        tools = self.result(first, move)
        self.assertEqual(tools["step"], "tools")
        self.deny(UPDATE, operation="next", revision=initial["revision"])
        self.assertEqual(self.guide(), tools)
        check = self.advance(tools, plans=["codex", "claude"], preferred_worker="claude")
        self.assertEqual(check["step"], "check")
        back = self.advance(check, "back")
        self.assertEqual(back["step"], "tools")
        self.assertEqual(back["plans"], ["codex", "claude"])
        self.assertEqual(back["preferred_worker"], "claude")
        check_again = self.advance(back, plans=back["plans"], preferred_worker=back["preferred_worker"])
        goal = self.advance(check_again)
        self.assertEqual(goal["step"], "goal")
        draft = self.advance(goal, goal=GOAL)
        self.assertEqual(draft["step"], "finish")
        self.assertEqual(draft["status"], "completed")
        identity = draft["goal_id"]
        listed = self.invoke_action("workspace.list", kind="orchestrator")
        self.assertEqual([row["source_id"] for row in listed["items"]], [identity])
        self.assertIn(GOAL, self.invoke_action("orchestrator.show", id=identity, conversation=True)["messages"][0]["text"])
        settings = self.invoke_action("lifecycle.onboarding.status", cli=True)["settings"]
        self.assertEqual(settings["plans"], ["codex", "claude"])
        self.assertEqual(settings["preferred_worker"], "claude")
        self.assertFalse(self.invoke_action("sessions.list")["items"])

        self.dashboard_action("stop")
        restarted = self.dashboard_action("open")
        self.origin = restarted["url"].rstrip("/")
        self.token = self.read_console()["csrf_token"]
        returning = self.guide()
        self.assertEqual(returning["goal_id"], identity)
        self.assertEqual(returning["revision"], draft["revision"])
        edit = self.advance(returning, "reopen")
        check = self.advance(edit, plans=["claude"], preferred_worker="claude")
        goal = self.advance(check)
        updated = self.advance(goal)
        self.assertEqual(updated["goal_id"], identity)
        self.assertEqual(updated["status"], "completed")
        listed = self.invoke_action("workspace.list", kind="orchestrator")
        self.assertEqual([row["source_id"] for row in listed["items"]], [identity])
        self.assertFalse(self.invoke_action("sessions.list")["items"])
        self.assert_no_worker()

    def test_skip_and_wrong_project_mutations_preserve_initial_project(self):
        child = self.base / "Other Fixture Workspace"
        self.cli("init", "other", root=child)
        self.cli("projects", "add", "other", child)
        local = self.guide()
        other = self.invoke_action(STATUS, cli=True, project="other")
        self.assertEqual(other["project_id"], "other")
        self.assertEqual(local["project_id"], "candidate")
        skipped = self.advance(local, "skip")
        self.assertEqual(skipped["status"], "skipped")
        self.assertFalse(skipped.get("goal_id"))
        self.assertEqual(self.invoke_action(STATUS, cli=True, project="other"), other)
        message = self.message(UPDATE, _project="unregistered", operation="next", revision=local["revision"])
        status, denial = self.post(message, code=None)
        self.assertIn(status, (400, 403, 404, 409, 422), denial)
        self.assertFalse(denial.get("ok"), denial)
        self.assertEqual(self.guide(), skipped)
        self.assertFalse(self.invoke_action("workspace.list", kind="orchestrator")["items"])
        self.assert_no_worker()
