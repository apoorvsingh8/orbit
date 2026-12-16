"""Orchestration through real local peers and recording native transports."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import os
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from project_os import governance, orchestrator, repository, sessions
from project_os.service_store import ServiceJournal
from project_os.store import Store


HERE = Path(__file__).resolve().parent


class OrchestratorTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory(dir=HERE)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "work"}), creating=True)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        tree = self.git("mktree", stdin="")
        base = self.git("commit-tree", tree, "-m", "Synthetic base")
        self.git("update-ref", "HEAD", base)
        # Only fixture runtime state is ignored. Worker source remains visible to Git.
        (self.root / ".git" / "info" / "exclude").write_text(".project-os/\n")
        self.base = base
        journal = ServiceJournal(self.root)
        journal.prepare()
        (journal.path / "config.json").write_text(json.dumps({
            "schema_version": 1, "allow_subscription": True, "claude_usage_credits_disabled": True}))
        for name, provider in (("codex", "codex"), ("claude", "claude")):
            self.store.transact(lambda _, name=name, provider=provider: (
                "agent.registered", {"id": name, "provider": provider,
                                     "capabilities": ["session-worker"], "scopes": ["sessions"]}))
        governance.handle(self.root, "governance.policy", {
            "mode": "approved", "tools": ["session-turn", "quality"], "max_dispatches": 20,
            "limits": {"cost_microusd": 0, "tokens": 50000, "wall_seconds": 1200, "slots": 4}})
        estimate = {"cost_microusd": 0, "tokens": 4000, "wall_seconds": 30, "slots": 1}
        codex = {"provider": "codex-subscription", "worker": "codex", "model": "gpt-5.4",
                 "estimate": estimate}
        claude = {"provider": "claude-subscription", "worker": "claude", "model": "claude-sonnet-4-6",
                  "estimate": estimate}
        self.policy = {"base": base, "scope": ["app.py", "index.html"], "profile": "python-build",
                       "planner": codex, "workers": [{**codex, "roles": ["backend"]},
                       {**claude, "roles": ["frontend"]}], "max_repairs": 1,
                       "release_reviewer": "operator"}
        self.expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")

    def git(self, *args, stdin=None):
        process = subprocess.run(["git", "-C", str(self.root), *args], check=True,
                                 capture_output=True, input=stdin, text=True, timeout=12)
        return process.stdout.strip()

    def action(self, name, **payload):
        return orchestrator.handle(self.root, f"orchestrator.{name}", payload)

    def prepared(self):
        draft = self.action("plan", id="expenses", goal="Build a synthetic expense tracker with a Python API and HTML view.",
                            repository_id="root")
        question, = draft["questions"]
        draft = self.action("answer", id="expenses", question_id=question["id"],
                            answer="Use the reviewed repository, routes, files and local acceptance profile.",
                            policy=self.policy)
        return self.action("start", id="expenses", digest=draft["approval_digest"], expires=self.expires)

    def test_real_peers_record_repair_retest_and_verified_merge(self):
        independent_test = ("import unittest\nfrom app import cents\n"
                            "class ExpenseTest(unittest.TestCase):\n"
                            "    def test_number_of_cents(self):\n"
                            "        self.assertEqual(cents(3), 3)\n")
        canary = 'QA_CANARY = "repair-proven"'
        self.policy["scope"].append("test_expenses.py")
        self.policy["assertions"] = [{"path": "app.py", "contains": canary}]
        if os.environ.get("PROJECT_OS_OS06_PYTHON_QA") == "1":
            self.policy["profile"] = "python-tests"
        self.prepared()
        calls = []

        class Native:
            def __init__(inner, provider):
                inner.provider = provider
                inner.identity = "recorded-metadata"

            def prepare(inner):
                return None

            def turn(inner, prompt, **_):
                # Recorded provider results cover integration. The product synthesizes no app bytes.
                calls.append(inner.provider)
                data = json.JSONDecoder().raw_decode(prompt.split("\n", 1)[1])[0]
                if "roles" in data:
                    answer = {"requirements": ["Store expense amounts in integer cents", "Present expense list"],
                              "tasks": [{"id": "api", "role": "backend", "scope": ["app.py", "test_expenses.py"],
                                         "dependencies": [], "instruction": "Build the expense API"},
                                        {"id": "ui", "role": "frontend", "scope": ["index.html"],
                                         "dependencies": ["api"], "instruction": "Build the expense view"}]}
                elif inner.provider == "codex-subscription":
                    source = "def cents(amount):\n    return int(amount)\n"
                    if data["failed_checks"]:
                        self.assertEqual(data["scope"], ["app.py"])
                        self.assertIn("Verified previous candidate digest", prompt)
                        self.assertIn("Retained callable interface", prompt)
                        self.assertIn("test_number_of_cents", prompt)
                        self.assertIn(canary, data["approved_assertions"][0]["contains"])
                        answer = {"patches": {"app.py": {"sha256": sha256(source.encode()).hexdigest(),
                                  "changes": [{"operation": "append", "text": canary + "\n"}]}}}
                    else:
                        answer = {"edits": {"app.py": source, "test_expenses.py": independent_test},
                                  "note": "Return amounts in cents."}
                else:
                    self.assertIn('{"app.py": {"cents": "(amount)"}}', prompt)
                    self.assertIn('"edits":{"index.html":"<complete replacement text>"}', prompt)
                    self.assertIn("at most 3200 UTF-8 bytes", prompt)
                    upstream = data["dependencies"]["api"]
                    if upstream["note"] != "Return amounts in cents." or set(upstream["files"]) != {"app.py", "test_expenses.py"}:
                        raise AssertionError("Expected the verified predecessor candidate note and file digest")
                    answer = {"edits": {"index.html": "<!doctype html><html><head><title>Expenses</title></head><body><main>Expenses</main></body></html>"}}
                return {"status": "completed", "tokens": 17, "message": json.dumps(answer)}

        @contextmanager
        def engine(_root, _path, state):
            yield Native(state["provider"])

        def launch(root, identity):
            sessions.supervise(root, identity, native_factory=engine, idle_seconds=0)

        with patch.object(sessions, "_launch", launch):
            for _ in range(24):
                current = self.action("tick", id="expenses", steps=4)
                if current["status"] != "ready":
                    break
        if current["status"] != "completed" and (current.get("attention") or {}).get("run_id"):
            view = orchestrator.invoke_peer(self.root, "quality.status", {"run_id": current["attention"]["run_id"]})
            self.fail(view["gaps"])
        self.assertEqual(current["status"], "completed", current)
        self.assertIn("codex-subscription", calls)
        self.assertIn("claude-subscription", calls)
        results = [item["outcome"] for item in current["receipts"] if item["type"] == "quality"]
        self.assertEqual(results, ["failed", "passed"])
        merged = next(item for item in current["receipts"] if item["type"] == "merge")
        self.assertEqual(self.git("rev-parse", "HEAD"), merged["commit"])
        self.assertIn(canary, (self.root / "app.py").read_text())
        self.assertTrue((self.root / "index.html").is_file())
        self.assertEqual((self.root / "test_expenses.py").read_text(), independent_test)
        if os.environ.get("PROJECT_OS_OS06_PYTHON_QA") == "1":
            runs = [item["run_id"] for item in current["receipts"] if item["type"] == "quality"]
            hashes = [orchestrator.invoke_peer(self.root, "quality.status", {"run_id": run})["test_hashes"]
                      for run in runs]
            self.assertEqual(hashes[0], hashes[1])
            self.assertIn("test_expenses.py", hashes[0])
        self.assertEqual(current["repair_count"], 1)
        self.assertEqual(self.action("tick", id="expenses", steps=12)["status"], "completed")
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls.count("claude-subscription"), 1)

    def test_unknown_intent_is_held_without_repeat(self):
        self.prepared()
        calls = []

        def interrupt(_root, action, _payload):
            calls.append(action)
            raise KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            orchestrator.tick(self.store, "expenses", invoke=interrupt)
        resumed = orchestrator.tick(Store(self.root), "expenses", invoke=interrupt)
        self.assertEqual(resumed["status"], "uncertain")
        self.assertEqual(calls, ["sessions.preview"])
        self.assertEqual(resumed["pending"]["kind"], "session_start")

    def test_exact_scope_and_stale_baseline_gate(self):
        drafted = self.action("plan", id="test", goal="Draft one file", repository_id="root", policy=self.policy)
        with self.assertRaisesRegex(ValueError, "digest"):
            self.action("start", id="test", digest="0" * 64, expires=self.expires)
        revision = self.git("commit-tree", self.git("mktree", stdin=""), "-p", self.base, "-m", "Changed base")
        self.git("update-ref", "HEAD", revision)
        with self.assertRaisesRegex(ValueError, "baseline"):
            self.action("start", id="test", digest=drafted["approval_digest"], expires=self.expires)
        self.assertEqual(self.action("list")["items"][0]["status"], "ready")

    def test_suggested_scope_pins_existing_bytes_and_replanning_needs_fresh_authority(self):
        content = b"def total():\n    return 0\n"
        (self.root / "app.py").write_bytes(content)
        self.git("add", "app.py")
        self.git("commit", "-m", "Existing scope fixture")
        self.store.transact(lambda _: ("agent.registered", {"id": "route-codex", "provider": "codex",
                            "capabilities": ["session-worker", "backend-specialist", "planning-specialist"],
                            "scopes": ["sessions"]}))
        initial = self.action("plan", goal="Update app.py with the new expense total.", repository_id="root")
        identity = initial["id"]
        proposal = self.action("suggest", id=identity, models={"codex-subscription": "gpt-5.4"})
        self.assertEqual(proposal["scope"], ["app.py"])
        self.assertTrue(proposal["requires_confirmation"])
        self.assertEqual(proposal["policy"]["basis"], {"app.py": sha256(content).hexdigest()})
        self.assertEqual(self.action("show", id=identity)["status"], "clarifying")

        draft = self.action("answer", id=identity, question_id=initial["questions"][0]["id"],
                            answer="Use the inspected file and selected route.", policy=proposal["policy"])
        rejected = self.action("plan", goal="Unseen existing file edit", repository_id="root",
                               policy={**proposal["policy"], "basis": {}})
        with self.assertRaisesRegex(ValueError, "cited"):
            self.action("start", id=rejected["id"], digest=rejected["approval_digest"], expires=self.expires)

        approved = self.action("start", id=identity, digest=draft["approval_digest"], expires=self.expires)
        self.assertEqual(approved["approval"]["digest"], draft["approval_digest"])
        self.action("pause", id=identity)
        revisited = self.action("replan", id=identity, instruction="Preserve exact cents.", policy=proposal["policy"])
        self.assertGreater(revisited["revision"], approved["revision"])
        self.assertNotIn("approval", revisited)
        self.assertEqual(revisited["status"], "ready")
        with self.assertRaisesRegex(ValueError, "digest"):
            self.action("start", id=identity, digest=draft["approval_digest"], expires=self.expires)

    def test_browser_scenario_binds_the_exact_preview_and_retest(self):
        scenario = {"entry": "index.html", "steps": [{"click": "save"}, {"text": "Saved"}]}
        settings = orchestrator.policy({**self.policy, "profile": "web-smoke", "browser": scenario})
        row = {"id": "browser", "project": "work", "revision": 2, "receipts": [], "status": "ready",
               "phase": "quality", "policy": settings, "proposal": {"id": "candidate", "digest": "0" * 64}}
        first = orchestrator.next_step(row)
        self.assertEqual(first["payload"]["browser"], scenario)
        row["retest_of"] = "prior"
        second = orchestrator.next_step(row)
        self.assertEqual(second["payload"]["browser"], scenario)
        self.assertEqual(second["payload"]["retest_of"], "prior")
        self.assertNotEqual(first["id"], second["id"])

    def test_repair_rejects_changed_independent_test_bytes_and_never_reassigns_test_paths(self):
        content = "assert True\n"
        result = {"run_id": "failed-qa", "revision": "0" * 64,
                  "test_hashes": {"test_expenses.py": sha256(content.encode()).hexdigest()},
                  "repairs": [{"paths": ["app.py", "test_expenses.py"], "retest_of": "failed-qa",
                               "base_revision": "0" * 64}]}
        row = {"policy": {"scope": ["app.py", "test_expenses.py"], "profile": "python-tests"},
               "tasks": {"backend": {"edits": {"app.py": "def cents(value): return value\n",
                                                 "test_expenses.py": content}}}}
        self.assertEqual(orchestrator.repair_paths(row, result), {"app.py"})
        row["tasks"]["backend"]["edits"]["test_expenses.py"] = "assert False\n"
        with self.assertRaisesRegex(ValueError, "Retained test bytes"):
            orchestrator.repair_paths(row, result)

    def test_retained_interface_refuses_renames_stale_patches_and_test_edits(self):
        previous = "class ExpenseStore:\n    def create_expense(self, payload):\n        return payload\n"
        task = {"scope": ["app.py"], "edits": {"app.py": previous, "test_expenses.py": "assert True\n"}}

        def candidate(value):
            return orchestrator.edit_candidate(task, json.dumps(value).encode(), repair=True)

        renamed = previous.replace("create_expense", "add_expense")
        with self.assertRaisesRegex(ValueError, "callable interface"):
            candidate({"edits": {"app.py": renamed}})
        patch = {"sha256": "0" * 64, "changes": [{"operation": "append", "text": "QA_CANARY = True\n"}]}
        with self.assertRaisesRegex(ValueError, "prior candidate"):
            candidate({"patches": {"app.py": patch}})
        patch["sha256"] = sha256(previous.encode()).hexdigest()
        self.assertEqual(candidate({"patches": {"app.py": patch}})[0]["app.py"],
                         previous + "QA_CANARY = True\n")
        with self.assertRaisesRegex(ValueError, "assigned file scope"):
            candidate({"patches": {"app.py": patch, "test_expenses.py": patch}})

    def test_candidate_accepts_one_json_fence_and_rejects_extra_text_and_duplicate_keys(self):
        fence = bytes([96]) * 3
        bare = b'{"edits":{"research.md":"Legible result"}}'
        fenced = fence + b"json\n" + bare + b"\n" + fence
        task = {"scope": ["research.md"]}
        self.assertEqual(orchestrator.edit_candidate(task, fenced), orchestrator.edit_candidate(task, bare))
        for malformed in (b"Here is the candidate:\n" + fenced, fenced + b"\nexplanation",
                          fence + b"json\n{\"edits\":{},\"edits\":{}}\n" + fence):
            with self.assertRaises(ValueError):
                orchestrator.edit_candidate(task, malformed)

    def test_candidate_accepts_closed_file_entry_array_without_weakening_scope(self):
        tasks = {"scope": ["research.md", "design.md"]}
        original = [{"path": "research.md", "content": "Research"}, {"path": "design.md", "content": "Design"}]

        def candidate(edits):
            return orchestrator.edit_candidate(tasks, json.dumps({"edits": edits}).encode())

        self.assertEqual(candidate(original)[0], {"research.md": "Research", "design.md": "Design"})
        with self.assertRaisesRegex(ValueError, "repeated or invalid"):
            candidate([original[0], original[0]])
        with self.assertRaisesRegex(ValueError, "assigned file scope"):
            candidate([original[0], {"path": "../design.md", "content": "Invalid scope"}])
        with self.assertRaisesRegex(ValueError, "fields"):
            candidate([original[0], {**original[1], "mode": "append"}])

    def enable_continuity(self):
        primary = {**self.policy["planner"], "roles": ["backend", "research"]}
        fallback = {**self.policy["workers"][1], "roles": ["backend", "research"]}
        self.policy.update(scope=["design.md", "app.py"], workers=[primary],
                           continuity={"share": "workflow-checkpoint-v1", "fallbacks": [
                               {"from": "codex", "from_account": "codex-home", "account": "claude-home",
                                "route": fallback, "estimated_percent": 4}]})

    def quota(self, provider, remaining, *, included=True, lifetime=300):
        from project_os import subscriptions

        account = provider.split("-", 1)[0] + "-home"
        now = datetime.now(timezone.utc)
        subscriptions.record_provider_snapshot(self.root, provider=provider, account=account, included_only=included,
            observed_at=now.isoformat().replace("+00:00", "Z"), windows=[{"id": "primary",
            "remaining_percent": remaining,
            "reset_at": (now + timedelta(seconds=lifetime)).isoformat().replace("+00:00", "Z")}])

    def test_scoped_continuity_switches_after_completed_predecessor_and_releases(self):
        self.enable_continuity()
        self.quota("codex-subscription", 70)
        self.quota("claude-subscription", 40)
        started = self.prepared()
        calls = []
        note = "Use integer cents and preserve the original description."
        parent_body = "Integer cents keep storage deterministic.\n"
        source = "def cents(amount):\n    return int(amount)\n"

        @contextmanager
        def engine(_root, _path, state):
            class Native:
                identity = "fixture-native-session"

                def prepare(inner):
                    pass

                def turn(inner, prompt, **_):
                    calls.append((state["provider"], prompt))
                    if len(calls) == 1:
                        value = {"requirements": ["Store exact cents"], "tasks": [
                            {"id": "research", "role": "research", "scope": ["design.md"], "dependencies": [],
                             "instruction": "Document design constraints"},
                            {"id": "api", "role": "backend", "scope": ["app.py"], "dependencies": ["research"],
                             "instruction": "Implement the documented contract"}]}
                    elif len(calls) == 2:
                        self.quota("codex-subscription", 0)
                        value = {"edits": {"design.md": parent_body}, "note": note}
                    else:
                        value = {"edits": {"app.py": source}}
                    return {"status": "completed", "message": json.dumps(value), "tokens": 20}
            yield Native()

        def launch(root, identity):
            sessions.supervise(root, identity, native_factory=engine, idle_seconds=0)

        with patch.object(sessions, "_launch", launch):
            current = started
            for _ in range(25):
                current = self.action("tick", id="expenses", steps=4)
                if current["status"] != "ready":
                    break
            self.assertEqual(current["status"], "completed", current)
            self.assertEqual(orchestrator.tick_due(self.root), 0)
        self.assertEqual([provider for provider, _ in calls],
                         ["codex-subscription", "codex-subscription", "claude-subscription"])
        prompt = calls[-1][1]
        self.assertTrue(prompt.startswith("Portable workflow checkpoint\n"))
        self.assertIn(note, prompt)
        self.assertIn(sha256(parent_body.encode()).hexdigest(), prompt)
        self.assertIn("Build a synthetic expense tracker", prompt)
        self.assertIn("Use the reviewed repository", prompt)
        self.assertNotIn(str(self.root), prompt)
        switch, = current["continuity"]["routes"]
        self.assertEqual(switch["task"], "api")
        self.assertEqual(switch["worker"], "claude")
        self.assertEqual(switch["continuity"]["checkpoint"], sha256(prompt.encode()).hexdigest())
        self.assertEqual(switch["continuity"]["reason"], "quota_exhausted")
        self.assertNotIn(note, json.dumps(current))
        self.assertEqual(self.git("rev-parse", "HEAD"),
                         next(receipt["commit"] for receipt in current["receipts"] if receipt["type"] == "merge"))

    def test_manual_and_stale_quota_cannot_switch_and_service_resumes_on_refresh(self):
        from project_os import subscriptions

        self.enable_continuity()
        self.quota("claude-subscription", 40)
        snapshot = {"provider": "codex-subscription", "account": "codex-home",
                    "observed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    "windows": [{"id": "primary", "remaining_percent": 0}]}
        subscriptions.handle(self.root, "subscriptions.observe", snapshot)
        self.prepared()
        with patch.object(sessions, "_launch") as launched:
            waiting = self.action("tick", id="expenses")
            self.assertEqual(waiting["continuity"]["status"], "waiting")
            self.assertEqual(waiting["continuity"]["waiting"]["quota_status"], "unknown")
            self.assertEqual(orchestrator.tick_due(self.root), 0)
            self.quota("codex-subscription", 1, lifetime=0)
            self.assertEqual(orchestrator.tick_due(self.root), 0)
            launched.assert_not_called()
            self.quota("codex-subscription", 45)
            self.assertEqual(orchestrator.tick_due(self.root), 1)
            launched.assert_called_once()
        view = self.action("show", id="expenses")
        self.assertEqual(view["continuity"]["status"], "enabled")
        self.assertEqual([item["provider"] for item in view["receipts"]], ["codex-subscription"])

    def test_unknown_dispatched_outcome_does_not_switch_after_quota_update(self):
        self.enable_continuity()
        self.quota("codex-subscription", 70)
        self.quota("claude-subscription", 40)
        self.prepared()
        calls = []

        @contextmanager
        def engine(_root, _path, state):
            class Native:
                identity = "fixture-native-session"

                def prepare(inner):
                    pass

                def turn(inner, prompt, **_):
                    calls.append(state["provider"])
                    self.quota("codex-subscription", 0)
                    raise TimeoutError("Synthetic uncertain native outcome")
            yield Native()

        def launch(root, identity):
            sessions.supervise(root, identity, native_factory=engine, idle_seconds=0)

        with patch.object(sessions, "_launch", launch):
            result = self.action("tick", id="expenses", steps=5)
            self.assertEqual(result["status"], "uncertain")
            self.assertEqual(self.action("tick", id="expenses", steps=5)["status"], "uncertain")
            self.assertEqual(orchestrator.tick_due(self.root), 0)
        self.assertEqual(calls, ["codex-subscription"])
        self.assertEqual(result["continuity"]["routes"], [])

    def test_continuity_rejects_separately_bound_nonportable_reference_data(self):
        from copy import deepcopy

        self.enable_continuity()
        for change in ({"basis": {"app.py": "0" * 64}},
                       {"context": {"ids": ["private"], "workspace": "work", "sha256": "0" * 64}},
                       {"integration_runs": [{"run_id": "private", "sha256": "0" * 64}]}):
            with self.assertRaisesRegex(ValueError, "portable checkpoint"):
                orchestrator.policy({**self.policy, **change})
        same_provider = deepcopy(self.policy)
        same_provider["continuity"]["fallbacks"][0]["route"]["provider"] = "codex-subscription"
        with self.assertRaisesRegex(ValueError, "other provider"):
            orchestrator.policy(same_provider)

    def test_opted_in_service_refreshes_after_reset_outside_driver_lock(self):
        from project_os import subscriptions
        from project_os.portability import file_lock

        self.enable_continuity()
        self.quota("codex-subscription", 0, lifetime=0)
        self.prepared()
        pending = self.action("tick", id="expenses")
        self.assertEqual(pending["continuity"]["status"], "waiting")
        driver = orchestrator.record_path(self.store, "expenses").with_suffix(".driver")
        probes = []

        def probe(root, provider, account, *, timeout_seconds):
            self.assertEqual((root, provider, account), (self.root, "codex-subscription", "codex-home"))
            self.assertLessEqual(timeout_seconds, 20)
            # A real helper must probe outside both controller and subscription writer transactions.
            with file_lock(driver, blocking=False):
                probes.append(provider)
                self.quota(provider, 60)
            return {"observation": {}}

        with patch.object(subscriptions, "_probe_and_record", side_effect=probe):
            with patch.object(sessions, "_launch") as launched:
                self.action("show", id="expenses")
                self.action("list")
                self.assertEqual(orchestrator.tick_due(self.root), 0)
                self.assertEqual(probes, [])
                subscriptions.handle(self.root, "subscriptions.policy", {"auto_refresh": True})
                self.assertEqual(orchestrator.tick_due(self.root), 1)
                self.assertEqual(probes, ["codex-subscription"])
                launched.assert_called_once()
                self.assertEqual(orchestrator.tick_due(self.root), 0)
                self.assertEqual(probes, ["codex-subscription"])
        self.assertEqual(self.action("show", id="expenses")["continuity"]["status"], "enabled")

    def test_quota_change_before_grant_defers_without_dispatch_or_new_approval(self):
        self.enable_continuity()
        self.quota("codex-subscription", 60)
        self.quota("claude-subscription", 40)
        self.prepared()
        from project_os import continuity

        assess = continuity.assess

        def change(root, route, binding, **kwargs):
            result = assess(root, route, binding, **kwargs)
            self.quota("codex-subscription", 0)
            return result

        with patch.object(continuity, "assess", side_effect=change):
            with patch.object(sessions, "_launch") as launched:
                deferred = self.action("tick", id="expenses")
                self.assertNotIn("operation", deferred)
                self.assertEqual(deferred["receipts"], [])
                launched.assert_not_called()
        grants = governance.handle(self.root, "governance.inbox", {})["approvals"]
        self.assertEqual(grants, [])
        kinds = [item["kind"] for item in self.action("events", id="expenses")["items"]]
        self.assertIn("continuity_deferred", kinds)

    def test_near_limit_switch_requires_exact_opt_in_and_trusted_capacity(self):
        from project_os import continuity, subscriptions

        self.enable_continuity()
        subscriptions.handle(self.root, "subscriptions.policy", {"reserved_percent": 10})
        self.quota("codex-subscription", 7)
        self.quota("claude-subscription", 60)
        entry, = self.policy["continuity"]["fallbacks"]
        primary = self.policy["workers"][0]

        def advised(binding):
            return continuity.assess(self.root, primary, binding, is_planner=False, busy=set())

        chosen, waiting = advised(entry)
        self.assertIsNone(chosen)
        self.assertEqual(waiting["quota_status"], "reserved_headroom")

        permitted = {**entry, "switch_before_exhaustion": True}
        chosen, decision = advised(permitted)
        self.assertEqual(chosen, entry["route"])
        self.assertEqual(decision["reason"], "reserved_headroom")

        self.quota("codex-subscription", 15)
        estimated = {**permitted, "from_estimated_percent": 10}
        chosen, decision = advised(estimated)
        self.assertEqual(chosen, entry["route"])
        self.assertEqual(decision["reason"], "insufficient_capacity")
        self.assertIsNone(advised({**estimated, "switch_before_exhaustion": False})[0])

        self.quota("codex-subscription", 0, included=False)
        chosen, waiting = advised(estimated)
        self.assertIsNone(chosen)
        self.assertEqual(waiting["quota_status"], "paid_or_unverified")

    def test_near_limit_wait_can_refresh_the_approved_alternate(self):
        from project_os import continuity, subscriptions

        self.enable_continuity()
        subscriptions.handle(self.root, "subscriptions.policy", {"reserved_percent": 10})
        self.quota("codex-subscription", 7)
        self.quota("claude-subscription", 40, lifetime=0)
        entry, = self.policy["continuity"]["fallbacks"]
        primary = self.policy["workers"][0]

        with patch.object(subscriptions, "refresh_if_due", return_value={"status": "not_due"}) as refresh:
            continuity.refresh_waiting(self.root, primary, entry, is_planner=False)
            self.assertEqual([call.args[1] for call in refresh.call_args_list], ["codex-subscription"])
            refresh.reset_mock()
            continuity.refresh_waiting(self.root, primary, {**entry, "switch_before_exhaustion": True},
                                       is_planner=False)
            self.assertEqual([call.args[1] for call in refresh.call_args_list],
                             ["codex-subscription", "claude-subscription"])
