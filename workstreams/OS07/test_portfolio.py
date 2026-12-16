"""Disposable cross-project and scoped portfolio authority regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import governance, parallel, planning, portfolio, quality, remote_monitor
from project_os.model import utc_now
from project_os.store import Store
from workstreams.OS03.project_registry import ProjectRegistry
from workstreams.OS07.ledger import spec_digest


ROOT = Path(__file__).resolve().parent
LIMIT = {"cost_microusd": 0, "tokens": 20000, "wall_seconds": 120, "slots": 1}


def expiry(minutes=10):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


class PortfolioFixture(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=ROOT)
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.root, self.alpha, self.beta = (base / name for name in ("host", "alpha", "beta"))
        for workspace in (self.root, self.alpha, self.beta):
            workspace.mkdir()
            Store(workspace).transact(lambda _: ("project.created", {"id": workspace.name}), creating=True)
        registry = ProjectRegistry(self.root)
        for workspace in (self.alpha, self.beta):
            registry.enroll(workspace.name, workspace)
        self.call("policy", limits=LIMIT)

    def call(self, action, **payload):
        return portfolio.handle(self.root, "portfolio." + action, payload)

    def plan(self, root, key, provider="fixture", *, goal="Write a markdown readiness report at reports/status.md."):
        data = {"id": key, "goal": goal,
                "artifact": "reports/status.md", "provider": provider}
        if provider != "fixture":
            actor = "worker"
            if actor not in Store(root).replay()[1]["agents"]:
                Store(root).transact(lambda _: ("agent.registered", {"id": actor, "provider": "codex",
                    "scopes": ["reports"], "capabilities": ["document-specialist"]}))
            data.update(worker=actor, model=provider + "-synthetic")
        drafted = planning.handle(root, "planning.draft", data)
        plan = planning.handle(root, "planning.approve", {"id": key, "digest": drafted["digest"], "expires": expiry()})
        return {"project": root.name, "plan": key, "job": plan["jobs"][0]["id"], "digest": plan["digest"]}

    def grant(self, root, node, key, *, configure=True, availability="available"):
        if configure:
            governance.handle(root, "governance.policy", {"mode": "approved", "limits": LIMIT,
                                "tools": ["provider", "fixture"], "max_dispatches": 5})
        job = parallel.handle(root, "parallel.preview", {"plan_id": node["plan"]})["jobs"][0]
        requested = governance.handle(root, "governance.request", {"id": key, "scope": job["scope"],
                                      "estimate": job["estimate"]})
        governance.handle(root, "governance.approve", {"id": key, "fingerprint": requested["fingerprint"],
                          "expires": expiry()})
        return {"node": node, "grant_id": key, "observed_at": utc_now(), "availability": availability,
                "capabilities": ["document-specialist"]}


class PortfolioTests(PortfolioFixture):
    def test_ordinary_worker_obeys_shared_budget_and_reuses_released_slot(self):
        for project in ("alpha", "beta"):
            self.call("member", project=project, enabled=True)
        first = self.plan(self.alpha, "first")
        self.grant(self.alpha, first, "hold")
        job = parallel.handle(self.alpha, "parallel.preview", {"plan_id": first["plan"]})["jobs"][0]
        governance.reserve(self.alpha, grant_id="hold", run_id="same-id", scope=job["scope"],
                           estimate=job["estimate"])
        self.assertTrue(governance.check_dispatch(self.alpha, "same-id")["new"])
        self.assertFalse(governance.check_dispatch(self.alpha, "same-id")["new"])
        governance.mark_uncertain(self.alpha, "same-id")
        with self.assertRaisesRegex(ValueError, "active governed runs"):
            self.call("member", project="alpha", enabled=False)
        status = subprocess.run([sys.executable, "-B", "-m", "project_os", "--root", str(self.root), "command"],
                                input=json.dumps({"action": "portfolio.status", "request_id": "after-restart",
                                                  "payload": {}}), text=True, capture_output=True, timeout=10)
        self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
        self.assertEqual(json.loads(status.stdout)["result"]["shared"]["reserved"]["slots"], 1)

        def execute(workspace, node, grant_id):
            return parallel.handle(workspace, "parallel.execute", {"plan_id": node["plan"],
                                   "grant_id": grant_id, "workers": 1, "wait": True})["jobs"][0]

        blocked = self.plan(self.beta, "blocked")
        self.grant(self.beta, blocked, "beta-blocked")
        with patch.object(parallel, "worktree", side_effect=AssertionError("Blocked worker entered worktree")) as tree:
            refusal = execute(self.beta, blocked, "beta-blocked")
            tree.assert_not_called()
        self.assertEqual(refusal["status"], "blocked")
        cancelled, = governance._read(self.beta)["runs"].values()
        self.assertEqual(cancelled["status"], "cancelled")

        # The anchor itself has not opted in and may continue using its own budget.
        standalone = self.plan(self.root, "standalone")
        self.grant(self.root, standalone, "standalone")
        self.assertEqual(execute(self.root, standalone, "standalone")["status"], "awaiting_verification")
        self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 1)

        governance.settle(self.alpha, "same-id", dict.fromkeys(LIMIT, 0), outcome="stopped", reconciled=True)
        fresh = self.plan(self.beta, "fresh")
        self.grant(self.beta, fresh, "beta-fresh", configure=False)
        begin_worktree = parallel.worktree

        def observe_lease(*args, **kwargs):
            self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 1)
            return begin_worktree(*args, **kwargs)

        with patch.object(parallel, "worktree", side_effect=observe_lease):
            completed = execute(self.beta, fresh, "beta-fresh")
        self.assertEqual(completed["status"], "awaiting_verification")
        self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 0)
        self.call("member", project="beta", enabled=False)

    def test_explicit_route_lease_is_adopted_without_double_charging(self):
        self.call("member", project="alpha", enabled=True)
        node = self.plan(self.alpha, "routed")
        candidate = self.grant(self.alpha, node, "routed")
        self.call("reserve", id="routed-run", node=node, candidates=[candidate])
        job = parallel.handle(self.alpha, "parallel.preview", {"plan_id": node["plan"]})["jobs"][0]
        governance.reserve(self.alpha, grant_id="routed", run_id="routed-run", scope=job["scope"],
                           estimate=job["estimate"])
        self.assertTrue(governance.check_dispatch(self.alpha, "routed-run")["new"])
        self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 1)
        actual = {"cost_microusd": 0, "tokens": 0, "wall_seconds": 1, "slots": 1}
        governance.settle(self.alpha, "routed-run", actual, outcome="completed")
        self.assertEqual(self.call("reconcile", id="routed-run")["actual"], actual)
        self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 0)

    def test_governed_last_slot_is_atomic_across_members(self):
        for workspace in (self.alpha, self.beta):
            self.call("member", project=workspace.name, enabled=True)
            node = self.plan(workspace, "concurrent")
            self.grant(workspace, node, "grant")
            job = parallel.handle(workspace, "parallel.preview", {"plan_id": node["plan"]})["jobs"][0]
            governance.reserve(workspace, grant_id="grant", run_id="same-local-id", scope=job["scope"],
                               estimate=job["estimate"])

        def dispatch(workspace):
            try:
                return governance.check_dispatch(workspace, "same-local-id")["new"]
            except ValueError:
                return False

        workspaces = (self.alpha, self.beta)
        with ThreadPoolExecutor(max_workers=2) as executor:
            winners = tuple(executor.map(dispatch, workspaces))
        self.assertEqual(sum(winners), 1)
        self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 1)
        winner = workspaces[winners.index(True)]
        loser = workspaces[winners.index(False)]
        governance.settle(winner, "same-local-id", dict.fromkeys(LIMIT, 0), outcome="stopped")
        self.assertTrue(dispatch(loser))
        self.assertEqual({row["project"] for row in self.call("status")["leases"]}, {"alpha", "beta"})

    def test_removed_enrollment_or_corrupt_membership_fails_closed(self):
        self.call("member", project="alpha", enabled=True)
        node = self.plan(self.alpha, "member-bound")
        self.grant(self.alpha, node, "grant")
        job = parallel.handle(self.alpha, "parallel.preview", {"plan_id": node["plan"]})["jobs"][0]
        governance.reserve(self.alpha, grant_id="grant", run_id="member-run", scope=job["scope"],
                           estimate=job["estimate"])
        registry = ProjectRegistry(self.root)
        registry.remove("alpha")
        with self.assertRaisesRegex(ValueError, "not registered"):
            governance.check_dispatch(self.alpha, "member-run")
        registry.enroll("alpha", self.alpha)
        (self.alpha / ".project-os" / "portfolio-member.json").write_text("null\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            governance.check_dispatch(self.alpha, "member-run")
        self.assertEqual(governance._read(self.alpha)["runs"]["member-run"]["status"], "reserved")

    def test_enrollment_isolation_and_dependency_evidence(self):
        upstream = self.plan(self.alpha, "upstream")
        downstream = self.plan(self.beta, "downstream")
        self.call("dependency", upstream=upstream, downstream=downstream)
        status = self.call("readiness", node=downstream)
        self.assertEqual(status["status"], "waiting_dependencies")
        self.assertEqual(status["blocked"], [upstream])
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.call("dependency", upstream=downstream, downstream=upstream)
        candidate = self.grant(self.alpha, upstream, "job")
        run = parallel.handle(self.alpha, "parallel.execute", {"plan_id": upstream["plan"],
                              "grant_id": candidate["grant_id"], "workers": 1, "wait": True})
        self.assertEqual(run["jobs"][0]["status"], "awaiting_verification")
        self.assertEqual(self.call("readiness", node=downstream)["status"], "waiting_dependencies")
        parallel.handle(self.alpha, "parallel.verify", {"plan_id": upstream["plan"], "job_id": upstream["job"]})
        self.assertEqual(self.call("readiness", node=downstream)["status"], "ready")
        (self.alpha / "reports/status.md").write_text("changed fixture", encoding="utf-8")
        self.assertEqual(self.call("readiness", node=downstream)["status"], "waiting_dependencies")
        listed = self.call("list")
        self.assertEqual({row["id"] for row in listed["items"]}, {"host", "alpha", "beta"})
        self.assertNotIn(str(self.alpha), str(listed))
        self.assertFalse((self.beta / "reports/status.md").exists())

    def test_quota_fallback_stale_observation_and_revoked_grant(self):
        primary = self.plan(self.alpha, "primary", "ollama")
        alternate = self.plan(self.alpha, "alternate", "lmstudio")
        different = self.plan(self.alpha, "different", "lmstudio", goal="Write a release checklist.")
        foreign = self.plan(self.beta, "foreign", "ollama")
        a = self.grant(self.alpha, primary, "a", availability="quota_exhausted")
        b = self.grant(self.alpha, alternate, "b", configure=False)
        unrelated = self.grant(self.alpha, different, "unrelated", configure=False)
        outside = self.grant(self.beta, foreign, "outside")
        demand = {"node": primary, "required": ["document-specialist"]}
        chosen = self.call("route", **demand, candidates=[a, b, outside])
        self.assertEqual(chosen["route"]["provider"], "lmstudio")
        self.assertEqual(self.call("route", **demand, candidates=[a, outside, unrelated])["status"], "unavailable")
        stale = b | {"observed_at": "2020-01-01T00:00:00Z"}
        self.assertEqual(self.call("route", **demand, candidates=[stale])["status"], "unavailable")
        result = self.call("reserve", id="shared", **demand, candidates=[a, b])
        self.assertTrue(result["new"])
        self.assertFalse(self.call("reserve", id="shared", **demand, candidates=[a, b])["new"])
        portfolio.settle(self.root, "shared", "uncertain")
        self.assertEqual(self.call("route", **demand, candidates=[a, b])["status"], "held")
        portfolio.settle(self.root, "shared", "quota_exhausted", dict.fromkeys(LIMIT, 0))
        eligible_primary = a | {"availability": "available"}
        self.assertEqual(self.call("route", **demand, candidates=[eligible_primary, b])["route"]["provider"], "ollama")
        governance.handle(self.alpha, "governance.revoke", {"id": "a"})
        self.assertEqual(self.call("route", **demand, candidates=[eligible_primary, b])["status"], "unavailable")

    def test_shared_last_slot_has_one_winner(self):
        a = self.plan(self.alpha, "one")
        b = self.plan(self.beta, "two")
        ca, cb = self.grant(self.alpha, a, "one"), self.grant(self.beta, b, "two")

        def attempt(item):
            key, node, candidate = item
            return self.call("reserve", id=key, node=node, candidates=[candidate])

        with ThreadPoolExecutor(max_workers=2) as executor:
            replies = list(executor.map(attempt, (("a", a, ca), ("b", b, cb))))
        self.assertEqual(sum(row["new"] for row in replies), 1)
        self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 1)

    def test_remote_answer_revocation_replay_and_project_boundary(self):
        governance.handle(self.alpha, "governance.question", {"id": "q", "question": "Use a short report?"})
        governance.handle(self.beta, "governance.question", {"id": "q", "question": "A private other question?"})
        token = "synthetic-portfolio-" + "a" * 32
        digest = sha256(token.encode()).hexdigest()
        auth = "Bearer " + token
        with self.assertRaises(ValueError):
            portfolio.remote_status(self.root, auth)
        self.call("remote", enabled=True, token_digest=digest, expires=expiry(),
                  projects=["alpha"], actions=["answer"])
        row, = portfolio.remote_status(self.root, auth)["items"]
        self.assertEqual(row["project"], "alpha")
        self.assertNotIn("short report", str(row))
        request = {"project": "alpha", "request_id": "request", "payload": {
            "id": "q", "question_sha256": spec_digest("Use a short report?"), "answer": "Yes.",
        }}
        with self.assertRaisesRegex(ValueError, "outside"):
            portfolio.remote_action(self.root, auth, "answer", request | {"project": "beta"})
        with self.assertRaises(ValueError):
            portfolio.remote_action(self.root, auth, "shell", request)
        accepted = portfolio.remote_action(self.root, auth, "answer", request)
        self.assertEqual(accepted["status"], "completed")
        self.assertEqual(portfolio.remote_action(self.root, auth, "answer", request), accepted)
        self.assertIsNone(governance.handle(self.beta, "governance.inbox", {})["questions"][0]["answer"])
        self.call("remote", enabled=False)
        with self.assertRaises(ValueError):
            portfolio.remote_action(self.root, auth, "answer", request)

    def test_quality_grant_rejects_scope_and_runs_reviewed_python_check(self):
        self.call("member", project="alpha", enabled=True)
        path = self.alpha / "report.py"
        path.write_text("amount_cents = 125\n", encoding="utf-8")
        spec = {"profile": "python-build", "files": ["report.py"]}
        proposal = quality.handle(self.alpha, "quality.preview", spec)
        governance.handle(self.alpha, "governance.policy", {"mode": "approved", "limits": proposal["estimate"],
                          "tools": ["quality"], "max_dispatches": 1})
        scope = proposal["scope"]
        for altered in (scope | {"worker": "other"}, scope | {"model": "other"},
                        scope | {"provider": "ollama"}, scope | {"target": "quality/shell"}):
            with self.assertRaises(ValueError):
                governance.handle(self.alpha, "governance.request", {"id": "invalid", "scope": altered,
                                  "estimate": proposal["estimate"]})
        grant = governance.handle(self.alpha, "governance.request", {"id": "qa", "scope": scope,
                                  "estimate": proposal["estimate"]})
        governance.handle(self.alpha, "governance.approve", {"id": "qa", "fingerprint": grant["fingerprint"],
                          "expires": expiry()})
        run = quality.handle(self.alpha, "quality.run", spec | {"revision": proposal["revision"],
                             "grant_id": "qa", "run_id": "qa-run"})
        self.assertEqual(run["status"], "passed")
        self.assertTrue(quality.handle(self.alpha, "quality.gate", {"run_id": "qa-run"})["passed"])
        lease, = self.call("status")["leases"]
        self.assertEqual((lease["project"], lease["run_id"], lease["status"]), ("alpha", "qa-run", "completed"))

    def test_remote_approval_is_bound_to_fingerprint_and_expiry(self):
        node = self.plan(self.alpha, "review")
        governance.handle(self.alpha, "governance.policy", {"mode": "approved", "limits": LIMIT,
                          "tools": ["fixture"], "max_dispatches": 1})
        job = parallel.handle(self.alpha, "parallel.preview", {"plan_id": node["plan"]})["jobs"][0]
        grant = governance.handle(self.alpha, "governance.request", {"id": "review", "scope": job["scope"],
                                  "estimate": job["estimate"]})
        token = "synthetic-approval-" + "a" * 32
        auth = "Bearer " + token
        self.call("remote", enabled=True, token_digest=sha256(token.encode()).hexdigest(), expires=expiry(),
                  projects=["alpha"], actions=["approve"])
        request = {"project": "alpha", "request_id": "stale", "payload": {
            "id": "review", "fingerprint": "0" * 64, "expires": expiry(2),
        }}
        self.assertEqual(portfolio.remote_action(self.root, auth, "approve", request)["status"], "rejected")
        payload = request["payload"] | {"fingerprint": grant["fingerprint"]}
        excessive = request | {"request_id": "excessive", "payload": payload | {"expires": expiry(20)}}
        self.assertEqual(portfolio.remote_action(self.root, auth, "approve", excessive)["status"], "rejected")
        accepted = portfolio.remote_action(self.root, auth, "approve", request | {
            "request_id": "exact", "payload": payload,
        })
        self.assertEqual(accepted["result"]["status"], "approved")

    def test_portfolio_dispatch_rejects_stale_observation_and_replays(self):
        node = self.plan(self.alpha, "dispatch")
        candidate = self.grant(self.alpha, node, "once")
        self.call("reserve", id="single-start", node=node, candidates=[candidate])
        with patch.object(portfolio, "utc_now", return_value=expiry(6)), self.assertRaisesRegex(
            ValueError, "observation expired",
        ):
            portfolio.check_dispatch(self.root, "single-start")
        self.assertTrue(portfolio.check_dispatch(self.root, "single-start")["new"])
        self.assertFalse(portfolio.check_dispatch(self.root, "single-start")["new"])
        job = parallel.handle(self.alpha, "parallel.preview", {"plan_id": node["plan"]})["jobs"][0]
        governance.reserve(self.alpha, grant_id="once", run_id="single-start", scope=job["scope"],
                           estimate=job["estimate"])
        self.assertTrue(governance.check_dispatch(self.alpha, "single-start")["new"])
        observed = {"cost_microusd": 0, "tokens": 0, "wall_seconds": 1, "slots": 1}
        governance.settle(self.alpha, "single-start", observed, outcome="completed")
        self.assertEqual(self.call("reconcile", id="single-start")["actual"], observed)
        self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 0)

    def test_portfolio_rechecks_revoked_lease_before_dispatch(self):
        node = self.plan(self.alpha, "revoked")
        candidate = self.grant(self.alpha, node, "revocable")
        self.call("reserve", id="will-revoke", node=node, candidates=[candidate])
        governance.handle(self.alpha, "governance.revoke", {"id": "revocable"})
        with self.assertRaisesRegex(ValueError, "revoked"):
            portfolio.check_dispatch(self.root, "will-revoke")
        self.assertEqual(self.call("status")["shared"]["reserved"]["slots"], 1)

    def test_rule_requires_matching_question_and_workspace(self):
        governance.handle(self.alpha, "governance.question", {"id": "q", "question": "Exact synthetic question"})
        governance.handle(self.alpha, "governance.question", {"id": "changed", "question": "Different question"})
        governance.handle(self.beta, "governance.question", {"id": "q", "question": "Exact synthetic question"})
        self.call("rule", id="rule", project="alpha", question_sha256=spec_digest("Exact synthetic question"),
                  answer="Use the selected baseline.", expires=expiry())
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("answer", rule_id="rule", question_id="changed")
        self.assertEqual(self.call("answer", rule_id="rule", question_id="q")["id"], "q")
        self.assertIsNone(governance.handle(self.beta, "governance.inbox", {})["questions"][0]["answer"])


class PortfolioTLSTests(PortfolioFixture):
    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_PORTFOLIO_TLS") == "1",
                         "Opt in to disposable private TLS")
    def test_private_endpoint_never_routes_general_mutations(self):
        from http.client import HTTPSConnection
        import json
        import ssl
        from threading import Thread
        from workstreams.OS07 import test_remote_monitor

        fixture = test_remote_monitor.RemoteTLSIntegration()
        try:
            fixture.setUp()
        except BaseException:
            fixture.doCleanups()
            raise
        self.addCleanup(fixture.doCleanups)
        governance.handle(self.alpha, "governance.question", {"id": "q", "question": "A synthetic question"})
        token = "test-portfolio-" + "x" * 32
        self.call("remote", enabled=True, token_digest=sha256(token.encode()).hexdigest(), expires=expiry(),
                  projects=["alpha"], actions=["answer"])
        with remote_monitor.create_server(self.root, bind="127.0.0.1", peers=["127.0.0.1"], port=0,
                                          cert=fixture.cert, key=fixture.key, portfolio_actions=True) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()

            def request(method, path, *, bearer=None, payload=None):
                headers = {"Content-Type": "application/json"}
                if bearer:
                    headers["Authorization"] = "Bearer " + bearer
                client = HTTPSConnection("127.0.0.1", server.server_port, timeout=3,
                                         context=ssl.create_default_context(cafile=str(fixture.cert)))
                try:
                    client.request(method, path, headers=headers,
                                   body=json.dumps(payload) if payload is not None else None)
                    response = client.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    client.close()

            try:
                self.assertEqual(request("GET", "/api/portfolio")[0], 403)
                self.assertEqual(request("GET", "/api/portfolio", bearer=token)[0], 200)
                self.assertEqual(request("GET", "/api/monitor", bearer=token)[0], 404)
                request_body = {"project": "alpha", "request_id": "first", "payload": {
                    "id": "q", "question_sha256": spec_digest("A synthetic question"), "answer": "Synthetic answer"}}
                self.assertEqual(request("POST", "/api/commands", bearer=token, payload=request_body)[0], 404)
                self.assertEqual(request("POST", "/api/portfolio/answer", bearer=token,
                                         payload=request_body | {"project": "beta"})[0], 403)
                self.assertEqual(request("POST", "/api/portfolio/answer", bearer=token, payload=request_body)[0], 200)
                self.call("remote", enabled=False)
                self.assertEqual(request("GET", "/api/portfolio", bearer=token)[0], 403)
            finally:
                server.shutdown()
                thread.join(3)
