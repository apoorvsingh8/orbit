"""Installed workspace and subscription acceptance through CLI and loopback HTTP."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import unittest

from test_candidate import CandidateFixture
import test_candidate_commands as transport


ENABLED = os.environ.get("PROJECT_OS_V18_ACCEPT") == "1"
CODEX = "codex-subscription"
CLAUDE = "claude-subscription"


def utc(offset=timedelta()):
    return (datetime.now(timezone.utc) + offset).isoformat().replace("+00:00", "Z")


class InstalledWorkspace(CandidateFixture):
    dashboard_action = transport.CandidateCommandTests.dashboard_action
    request = transport.CandidateCommandTests.request
    read_console = transport.CandidateCommandTests.read_console
    post = transport.CandidateCommandTests.post
    command = transport.CandidateCommandTests.command
    result = transport.CandidateCommandTests.result

    def setUp(self):
        super().setUp()
        self.workspace.mkdir()
        (self.workspace / "operator-notes.txt").write_text("Existing synthetic project content.\n", encoding="utf-8")
        started = self.setup_project("--port", "0")
        self.addCleanup(self.dashboard_action, "stop")
        self.origin = started["dashboard"]["url"].rstrip("/")
        self.token = self.read_console()["csrf_token"]
        self.assertTrue(self.token)
        self.serial = 0

    def message(self, action, **body):
        self.serial += 1
        return transport.envelope(action, f"v18-accept-{self.serial}", **body)

    def invoke_action(self, action, *, cli=False, project=None, **body):
        message = self.message(action, **({"_project": project} if project else {}), **body)
        if cli:
            reply = self.command(message)
        else:
            controls = {"X-Project-OS-CSRF": self.read_console(project)["csrf_token"]} if project else None
            reply = self.post(message, headers=controls)[1]
        return self.result(reply, message, project=project or "candidate")

    def deny(self, action, *, project=None, **body):
        message = self.message(action, **({"_project": project} if project else {}), **body)
        controls = {"X-Project-OS-CSRF": self.read_console(project)["csrf_token"]} if project else None
        status, reply = self.post(message, code=None, headers=controls)
        self.assertIn(status, (400, 403, 409, 422), reply)
        self.assertFalse(reply["ok"], reply)

    def state_hashes(self):
        root = self.workspace / ".project-os"
        return {item.relative_to(root).as_posix(): sha256(item.read_bytes()).hexdigest()
                for item in root.rglob("*") if item.is_file()}

    def draft_thread(self, identity, goal, *, project=None):
        self.invoke_action("orchestrator.plan", project=project, id=identity, goal=goal, repository_id="root")
        listing = self.invoke_action("workspace.list", cli=True, project=project, kind="orchestrator")
        return next(row for row in listing["items"] if row["source_id"] == identity)


@unittest.skipUnless(ENABLED, "set PROJECT_OS_V18_ACCEPT=1 for installed v1.8 QA")
class V18WorkspaceAcceptance(InstalledWorkspace):
    def test_workspace_reopens_metadata_and_organizer_without_dispatch(self):
        raised = "Approval needed for the local fixture"
        first = self.draft_thread("first-v18", raised)
        second = self.draft_thread("second-v18", "Review the fictional inventory totals")
        reference = "fake-provider-reference-keep-private"
        self.invoke_action("sessions.adopt", id="observed-worker", provider=CLAUDE, reference=reference)
        candidate_rows = self.read_console()["workspace"]["items"]
        self.assertEqual({row["kind"] for row in candidate_rows} & {"session", "orchestrator"}, {"session", "orchestrator"})
        note, = [row for row in candidate_rows if row["source_id"] == "observed-worker"]
        self.assertTrue(note["metadata_only"])
        self.assertNotIn(reference, json.dumps(candidate_rows))
        self.assertNotEqual(first["id"], second["id"])

        update = self.message("workspace.update", id=first["id"], operation="pin", expected_revision=first["revision"])
        first_reply = self.post(update)[1]
        self.assertEqual(first_reply, self.command(update), "CLI replay changed the browser mutation result")
        pinned = self.result(first_reply, update)["thread"]
        self.assertTrue(pinned["pinned"])
        self.assertEqual(pinned.get("activity_at"), first.get("activity_at"), "Pinning fabricated activity")
        self.deny("workspace.update", id=first["id"], operation="unpin", expected_revision=first["revision"])
        until = utc(timedelta(hours=1))
        snoozed = self.invoke_action("workspace.update", id=second["id"], operation="snooze",
                                     expected_revision=second["revision"], until=until)["thread"]
        self.assertEqual(snoozed["snoozed_until"], until)
        self.assertEqual(snoozed.get("activity_at"), second.get("activity_at"))

        self.dashboard_action("stop")
        self.origin = self.dashboard_action("open")["url"].rstrip("/")
        self.token = self.read_console()["csrf_token"]
        one, = self.invoke_action("workspace.list", filter="pinned")["items"]
        two, = self.invoke_action("workspace.list", filter="snoozed")["items"]
        self.assertEqual((one["id"], two["id"]), (first["id"], second["id"]))
        for thread in (one, two):
            detail = self.invoke_action("workspace.show", id=thread["id"])
            self.assertEqual(detail["thread"]["id"], thread["id"])
            self.assertTrue({"parent", "children", "timeline"} <= detail.keys())
            self.assertNotIn(reference, json.dumps(detail))
            self.assertFalse({"messages", "transcript", "instruction", "prompt"} & detail.keys())
        before = self.state_hashes()
        for thread in (one, two, note):
            self.invoke_action("workspace.show", cli=True, id=thread["id"])
        self.read_console()
        self.assertEqual(self.state_hashes(), before, "Workspace reads or rendering wrote state")
        self.assertEqual((self.workspace / "operator-notes.txt").read_text(), "Existing synthetic project content.\n")
        self.assert_no_worker()

    def test_workspace_projects_and_old_planning_remain_independent(self):
        child = self.base / "Neighbor Project"
        self.cli("init", "v18-neighbor", root=child)
        self.cli("projects", "add", "v18-neighbor", child)
        neighbor = self.draft_thread("same-local-id", "Scoped neighbor fixture", project="v18-neighbor")
        own = self.draft_thread("same-local-id", "Scoped home fixture")
        home_ids = {item["id"] for item in self.invoke_action("workspace.list")["items"]}
        if neighbor["id"] != own["id"]:
            self.assertNotIn(neighbor["id"], home_ids)
            self.deny("workspace.update", id=neighbor["id"], operation="pin")
        self.invoke_action("workspace.update", project="v18-neighbor", id=neighbor["id"], operation="pin")
        self.assertFalse(self.invoke_action("workspace.show", id=own["id"])["thread"]["pinned"])
        self.assertTrue(self.invoke_action("workspace.show", project="v18-neighbor", id=neighbor["id"])["thread"]["pinned"])
        legacy = self.invoke_action("planning.draft", cli=True, id="legacy-paper", artifact="reports/compat.md",
                                    goal="Write a Markdown report that contains the words 'legacy route'.")
        self.assertEqual(self.invoke_action("planning.show", id=legacy["id"])["digest"], legacy["digest"])
        self.assert_no_worker()

    def observe(self, provider, account, *, remaining=None, observed=None, reset=None):
        return self.invoke_action("subscriptions.observe", provider=provider, account=account,
                                  observed_at=observed or utc(), windows=[{"id": "primary",
                                  "remaining_percent": remaining, "reset_at": reset or utc(timedelta(hours=2))}])

    def test_subscription_aliases_freshness_and_advisory_routing_do_not_dispatch(self):
        runtime = self.workspace / ".project-os/service"
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / "config.json").write_text(json.dumps({"schema_version": 1, "allow_subscription": True,
                    "claude_usage_credits_disabled": True}), encoding="utf-8")
        self.invoke_action("subscriptions.policy", freshness_seconds=300, reserved_percent=10, unknown="hold")
        fresh = utc(timedelta(seconds=-20))
        reset = utc(timedelta(hours=2))
        self.observe(CODEX, "primary-subscription", remaining=0, observed=fresh, reset=reset)
        self.invoke_action("subscriptions.alias", provider=CODEX, account="primary-subscription", alias="second-host")
        self.observe(CLAUDE, "alternate-subscription", remaining=80, observed=fresh, reset=reset)
        self.observe(CLAUDE, "old-evidence-account", remaining=90, observed=utc(timedelta(hours=-2)))
        self.observe(CLAUDE, "undisclosed-account", observed=fresh)
        recorded = self.invoke_action("subscriptions.list", cli=True)
        by_account = {item["account"]: item for item in recorded["items"]}
        self.assertIn("second-host", by_account["primary-subscription"]["aliases"])
        self.assertNotIn("second-host", by_account)
        self.assertEqual(by_account["primary-subscription"]["windows"][0]["remaining_percent"], 0)
        self.assertIsNone(by_account["undisclosed-account"]["windows"][0].get("remaining_percent"))
        no_candidate = [{"provider": CODEX, "model": "fixture-codex", "account": "primary-subscription", "complexity": "low"},
                        {"provider": CLAUDE, "model": "fixture-claude", "account": "old-evidence-account", "complexity": "low"},
                        {"provider": CLAUDE, "model": "fixture-claude", "account": "undisclosed-account", "complexity": "low"}]
        denied = self.invoke_action("subscriptions.route", candidates=no_candidate, complexity="low")
        self.assertIsNone(denied["selected"])
        eligible = {**no_candidate[-1], "account": "alternate-subscription", "estimated_percent": 5}
        before_reads = self.state_hashes()
        accepted = self.invoke_action("subscriptions.route", cli=True, candidates=[*no_candidate, eligible], complexity="low")
        self.assertEqual(accepted["selected"]["provider"], CLAUDE)
        self.assertEqual(accepted["selected"]["account"], "alternate-subscription")
        self.assertFalse(accepted["selected"]["automatic_eligible"], "Manual evidence granted automatic authority")
        history = self.invoke_action("subscriptions.history", provider=CODEX, account="primary-subscription")
        self.assertTrue(history["items"])
        console = self.read_console()["subscriptions"]
        self.assertEqual({item["account"] for item in console["items"]}, set(by_account))
        self.assertEqual(self.state_hashes(), before_reads, "Advisory routing and quota reads wrote authority or usage records")
        self.assert_no_worker()
