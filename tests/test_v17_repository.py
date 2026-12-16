"""Disposable real Git repositories, no network, accounts, or installed worker."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from project_os import repository as repo
from project_os.service_store import ServiceJournal


@unittest.skipUnless(shutil.which("git") and repo.os.name == "posix", "Requires POSIX Git")
class RepositoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.git("init", "-b", "main")
        (self.root / "a.py").write_text("x=1\n")
        (self.root / "remove").write_text("gone")
        self.git("add", "a.py", "remove")
        self.git("commit", "-m", "fixture")
        ServiceJournal(self.root).store.prepare(creating=True)
        self.base = self.call("inspect")["base"]
        self.edits = {"a.py": "x=2\n", "src/b.py": "pass", "remove": None}
        self.expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def git(self, *args):
        return repo._line(self.root, *args)

    def call(self, action, **fields):
        return repo.handle(self.root, "repository." + action, fields)

    def propose(self, key="change", scope=None):
        return self.call("propose", id=key, worker="coder", base=self.base,
                         scope=scope or list(self.edits), edits=self.edits)

    def approve(self, row, **fields):
        args = dict(id=row["id"], digest=row["digest"], decision="approve",
                    reviewer="operator", expires=self.expiry)
        return self.call("review", **{**args, **fields})

    def test_delivery(self):
        row = self.propose()
        args = dict(id=row["id"], digest=row["digest"])
        self.assertIn("-x=1\n+x=2", row["diff"])
        self.assertIn("No newline at end of file", row["diff"])
        self.assertEqual("project-os/change", self.call("pr", id="change")["head"])
        self.assertNotIn("diff", self.call("list")["items"][0])
        self.assertEqual("x=1\n", (self.root / "a.py").read_text())
        with self.assertRaises(ValueError):
            self.call("merge", **args)
        self.approve(row)
        merged = self.call("apply", **args)
        self.assertEqual(merged["commit"], self.git("rev-parse", "HEAD"))
        self.assertEqual("pass", (self.root / "src/b.py").read_text())
        self.assertFalse((self.root / "remove").exists())
        with self.assertRaises(ValueError):
            self.call("merge", **args)
        with self.assertRaises(ValueError):
            self.call("push", **args, confirm="push", remote="other")
        result = self.call("push", **args, confirm="push")
        bare = self.root / result["push"]["remote"]
        self.assertEqual(merged["commit"], repo._line(bare, "rev-parse", "HEAD"))
        with self.assertRaises(ValueError):
            self.call("push", **args, confirm="push")
        self.call("rollback", **args, commit=merged["commit"], confirm="rollback")
        self.assertEqual("", self.git("diff", self.base, "HEAD"))
        self.assertEqual(merged["commit"], self.git("rev-parse", "HEAD^"))

    def test_scope(self):
        for path in ("../evil", "/tmp/evil", ".Git/config", ".project-os/events/file", "a/./b",
                     "a//b", "a/../b", "a\\b", "file.key", ".env", "evil\nx"):
            self.edits = {path: "bad"}
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.propose()
        self.edits = {"unsafe": "bad"}
        with self.assertRaises(ValueError):
            self.propose(scope=["safe"])
        (self.root / "link").symlink_to(self.root)
        self.edits = {"link/x": "bad"}
        with self.assertRaises(ValueError):
            self.propose()
        self.assertFalse((self.root / "x").exists())

    def test_authority(self):
        row = self.propose()
        for kwargs in ({"digest": "wrong"}, {"reviewer": "coder"}, {"expires": "2020-01-01T00:00:00Z"}):
            with self.assertRaises(ValueError):
                self.approve(row, **kwargs)
        with self.assertRaises(ValueError):
            self.propose()
        self.approve(row, decision="reject")
        with self.assertRaises(ValueError):
            self.approve(row)
        with self.assertRaises(ValueError):
            self.call("inspect", repository_id="outside")

    def test_conflicts(self):
        row = self.propose()
        self.approve(row)
        args = dict(id="change", digest=row["digest"])
        (self.root / "a.py").write_text("dirty")
        with self.assertRaises(ValueError):
            self.call("merge", **args)
        (self.root / "a.py").write_text("x=1\n")
        (repo.review_tree(self.root, **args) / "a.py").write_text("tamper")
        with self.assertRaises(ValueError):
            self.call("merge", **args)
        self.assertEqual(self.base, self.git("rev-parse", "HEAD"))

    def test_github_mock(self):
        import json
        row = self.propose()
        self.approve(row)
        args = dict(id="change", digest=row["digest"], repo="example/test")
        merged = self.call("apply", id="change", digest=row["digest"])
        self.git("remote", "add", "origin", "https://github.com/example/test.git")
        head = merged["commit"]
        url = "https://github.com/example/test/pull/1"
        publish = "publish:example/test@" + head
        draft = "create-pr:example/test@" + head
        review = "review:example/test#1@" + head
        metadata = dict(full_name="example/test", private=True, visibility="private", archived=False,
                        permissions={"push": True}, default_branch="main", id=10)
        policy = dict(required_status_checks=dict(strict=True, contexts=["tests"]),
                      required_pull_request_reviews=dict(required_approving_review_count=1,
                                                         dismiss_stale_reviews=True),
                      enforce_admins=dict(enabled=True))
        checks = [dict(name="tests", bucket="pass", state="SUCCESS", link="fixture")]
        view = dict(reviewDecision="APPROVED", headRefOid=head, baseRefOid=self.base,
                    mergeStateStatus="CLEAN")
        pr = dict(state="open", draft=False, mergeable=True, mergeable_state="clean", html_url=url,
                  head=dict(repo=metadata, sha=head, ref=row["branch"]),
                  base=dict(repo=metadata, sha=self.base, ref="main"))
        endpoints = {"": metadata, "/git/ref/heads/main": {"object": {"sha": self.base}},
                     "/git/matching-refs/heads/" + row["branch"]: [],
                     "/git/ref/heads/" + row["branch"]: {"object": {"sha": head}},
                     "/branches/main/protection": policy, "/pulls/1": pr,
                     "/pulls/1/merge": dict(merged=True, sha="d"*40),
                     "/git/commits/" + "d"*40: dict(parents=[dict(sha=self.base), dict(sha=head)])}

        def gh(slug, *argv):
            self.assertEqual(slug, "example/test")
            if argv[0] == "api":
                route = argv[3].removeprefix("repos/example/test")
                if route == "/pulls/1/merge":
                    self.assertEqual(argv[4:], ("--method", "PUT", "-f", "sha=" + head,
                                                 "-f", "merge_method=merge"))
                return json.dumps(endpoints[route])
            if argv[1] == "create":
                self.assertIn("--draft", argv)
                return url
            return json.dumps(view if argv[1] == "view" else checks)

        with patch.object(repo, "_gh", side_effect=gh) as api, patch.object(repo, "_push_branch") as push:
            with self.assertRaises(ValueError):
                self.call("publish", **args, confirm=publish, actor="impersonate")
            with self.assertRaises(ValueError):
                self.call("publish", **{**args, "repo":"other/test"}, confirm=publish)
            with self.assertRaises(ValueError):
                self.call("publish", **args, confirm=draft)
            api.assert_not_called()
            metadata["private"] = False
            with self.assertRaises(ValueError):
                self.call("publish", **args, confirm=publish)
            push.assert_not_called()
            metadata["private"] = True
            result = self.call("publish", **args, confirm=publish)
            self.assertEqual("published", result["publish"]["status"])
            self.assertEqual(push.call_args.args[1], "https://github.com/example/test.git")
            self.assertTrue(push.call_args.kwargs["hosted"])
            with self.assertRaises(ValueError):
                self.call("publish", **args, confirm=publish)
            self.assertEqual(push.call_count, 1)
            result = self.call("github", **args, confirm=draft)
            self.assertEqual(url, result["github"]["url"])
            with self.assertRaises(ValueError):
                self.call("github", **args, confirm=draft)
            policy["enforce_admins"]["enabled"] = False
            with self.assertRaises(ValueError):
                self.call("github_review", **args, confirm=review)
            policy["enforce_admins"]["enabled"] = True
            result = self.call("github_review", **args, confirm=review)
            confirm = "merge:example/test#1@" + head + ":" + result["github"]["review_digest"]
            for data, key, bad in [(view, "reviewDecision", "CHANGES_REQUESTED"),
                                   (pr["base"], "sha", "f"*40), (pr["head"], "sha", "e"*40),
                                   (checks[0], "bucket", "fail"), (checks[0], "link", "changed"),
                                   (pr, "draft", True), (metadata, "id", 11)]:
                with patch.dict(data, {key:bad}), self.assertRaises(ValueError):
                    self.call("github_merge", **args, confirm=confirm)
            result = self.call("github_merge", **args, confirm=confirm)
            self.assertEqual("merged", result["github"]["merge"]["status"])
            with self.assertRaises(ValueError):
                self.call("github_merge", **args, confirm=confirm)

    def test_quality_and_revocation(self):
        row = self.call("propose", id="controller", worker="project-os-controller",
                        base=self.base, scope=["a.py"], edits={"a.py": "x=3\n"})
        args = dict(id=row["id"], digest=row["digest"])
        with self.assertRaises(ValueError):
            self.approve(row)
        with patch("project_os.quality.verify_proposal", return_value={"passed": True, "files": []}) as gate:
            with self.assertRaises(ValueError):
                self.approve(row, run_id="wrong")
            gate.return_value["files"] = ["a.py"]
            self.approve(row, run_id="checked")
            gate.return_value["passed"] = False
            with self.assertRaises(ValueError):
                self.call("apply", **args)
        self.assertEqual("revoked", self.call("revoke", **args)["status"])
        with self.assertRaises(ValueError):
            self.call("apply", **args)

    def test_worktree_redirection(self):
        row = self.propose()
        tree = repo.review_tree(self.root, row["id"], row["digest"])
        (tree / ".git").write_text("gitdir: " + str(self.root / ".git"))
        with self.assertRaises(ValueError):
            self.approve(row)
        self.assertEqual(self.base, self.git("rev-parse", "HEAD"))

    def test_hosted_transport_redirected_to_disposable_bare(self):
        row = self.propose()
        self.approve(row)
        args = dict(id=row["id"], digest=row["digest"])
        merged = self.call("apply", **args)
        tree = repo.review_tree(self.root, **args)
        bare = self.root / "fixture.git"
        self.git("init", "--bare", str(bare))
        destination = "https://github.com/example/test.git"
        run = repo.subprocess.run
        seen = []

        def redirect(argv, **kwargs):
            if "push" in argv:
                self.assertEqual(argv[-2:], [destination, merged["commit"] + ":refs/heads/" + row["branch"]])
                self.assertEqual(kwargs["env"]["GIT_ALLOW_PROTOCOL"], "https")
                self.assertNotIn("GH_TOKEN", kwargs["env"])
                self.assertIn("credential.helper=/usr/bin/gh auth git-credential", argv)
                self.assertFalse(any("force" in arg for arg in argv))
                kwargs["env"]["GIT_ALLOW_PROTOCOL"] = "file"
                argv[-2] = str(bare)
                seen.append(True)
            self.assertFalse(any("https://" in arg for arg in argv))
            return run(argv, **kwargs)

        with patch.object(repo, "_gh_path", return_value="/usr/bin/gh"), patch.object(
                repo.subprocess, "run", side_effect=redirect):
            repo._push_branch(tree, destination, merged, hosted=True)
        self.assertEqual([True], seen)
        self.assertEqual(merged["commit"], repo._line(bare, "rev-parse", "refs/heads/" + row["branch"]))
        self.assertEqual("refs/heads/" + row["branch"], repo._line(bare, "for-each-ref", "--format=%(refname)"))

