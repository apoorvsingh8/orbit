"""Private coding worktrees and digest-bound, fast-forward-only publication."""
from datetime import timedelta
from hashlib import sha256
import difflib
import json
import os
from pathlib import Path
import re
import stat
import shutil
import subprocess
import unicodedata

from .mission_artifact import destination
from .model import identifier, require, utc_now
from .service_store import ServiceJournal, read, replace, safe_path, timestamp

MAX_BYTES = 256 * 1024
READS = {"inspect", "show", "list", "pr"}


def _git(root, *args):
    env = dict(PATH=os.defpath, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_LITERAL_PATHSPECS="1", GIT_ALLOW_PROTOCOL="file", LC_ALL="C")
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
           "-c", "core.autocrlf=false", "-c", "commit.gpgSign=false",
           "-c", "user.name=Project OS", "-c", "user.email=project-os@localhost",
           "-C", str(root), *args]
    result = subprocess.run(cmd, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=45)
    require(result.returncode == 0, f"Repository {args[0]} refused or conflicted")
    return result.stdout


def _line(root, *args):
    return _git(root, *args).decode().rstrip("\n")


def _inspect(root):
    require(safe_path(root / ".git").is_dir(), "Expected an initialized Git root")
    require(Path(_line(root, "rev-parse", "--show-toplevel")).resolve() == root, "Unexpected Git root")
    target = _line(root, "symbolic-ref", "--short", "HEAD")
    require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", target), "Unsupported Git target")
    require(not _git(root, "ls-files", "--", ".project-os"), "Control files must be untracked")
    clean = not _git(root, "status", "--porcelain", "-uno")
    return dict(repository_id="root", base=_line(root, "rev-parse", "--verify", "HEAD"),
                target=target, clean=clean)


def _path(value):
    destination(value)
    for part in value.split("/"):
        require(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_. -]*", part)
                and not part.endswith((" ", "."))
                and not part.lower().endswith((".key", ".pem", ".p12", ".pfx")),
                "Unsafe repository path")
    require(len(value) <= 240, "Repository path too long")
    return value


def _text(value):
    require(isinstance(value, str) and len(value.encode()) <= MAX_BYTES
            and all(c in "\t\n" or unicodedata.category(c) not in ("Cc", "Cf") for c in value),
            "Repository edits require bounded plain UTF-8 LF text")
    require(not re.search(r"-----BEGIN [^\n]*PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{20,}|"
                          r"AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{24,}", value), "Possible secret in edit")
    return value


def _bytes(root, path):
    file = root
    for part in path.split("/"):
        file = safe_path(file / part)
        if not file.exists():
            return None
        if file != root / path:
            require(file.is_dir(), "Parent is not a directory")
    info = file.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= MAX_BYTES,
            "Expected a bounded ordinary file")
    return file.read_bytes()


def _base(root, base, path):
    item = _line(root, "ls-tree", base, "--", path)
    if not item:
        return None
    require(item.startswith(("100644 blob ", "100755 blob ")) and item.endswith("\t" + path),
            "Only regular tracked files are editable")
    spec = base + ":" + path
    require(int(_line(root, "cat-file", "-s", spec)) <= MAX_BYTES, "File too large")
    return _git(root, "cat-file", "blob", spec)


def _digest(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _patch(path, old, new):
    before = "/dev/null" if old is None else "a/" + path
    after = "/dev/null" if new is None else "b/" + path
    require((old or "").count("\n") + (new or "").count("\n") <= 12000,
            "Too many lines to review")
    lines = difflib.unified_diff((old or "").splitlines(True), (new or "").splitlines(True),
                                 before, after)
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                   for line in lines) or f"--- {before}\n+++ {after}\n"


def _propose(root, private, payload):
    require(set(payload) == {"id", "base", "scope", "edits", "worker"}, "Invalid proposal fields")
    identifier(payload["worker"])
    info = _inspect(root)
    require(info["base"] == payload["base"] and info["clean"], "Repository baseline conflict")
    scope, edits = payload["scope"], payload["edits"]
    require(isinstance(scope, list) and 0 < len(scope) <= 32 and isinstance(edits, dict)
            and edits and len({_path(p).lower() for p in scope}) == len(scope)
            and edits.keys() <= set(scope), "Invalid edit scope")
    branch = "project-os/" + payload["id"]
    patches, hashes, total = [], {}, 0
    for path, value in sorted(edits.items()):
        original = _base(root, info["base"], path)
        require(original == _bytes(root, path), "Conflicting file at target")
        old = None if original is None else _text(original.decode())
        new = None if value is None else _text(value)
        if new == old:
            continue
        total += len(original or b"") + len((new or "").encode())
        require(total <= MAX_BYTES, "Proposal too large")
        hashes[path] = _digest(new)
        patches.append(_patch(path, old, new))
    require(hashes, "Proposal contains no changes")
    private.mkdir(mode=0o700)
    mirror, tree = private / "mirror", private / "tree"
    _git(root, "clone", "--no-local", "--no-checkout", "--single-branch", "--no-tags",
         "--", str(root), str(mirror))
    _git(mirror, "worktree", "add", "-b", branch, "--", str(tree), info["base"])
    for path in hashes:
        value = edits[path]
        require(_bytes(tree, path) == _base(root, info["base"], path), "Checkout mismatch")
        target = tree / path
        if value is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value.encode())
    row = dict(**info, schema_version=1, id=payload["id"], worker=payload["worker"], branch=branch,
               scope=scope, paths=sorted(hashes), hashes=hashes, diff="".join(patches), created_at=utc_now())
    _check_tree(tree, row)
    return dict(**row, digest=_digest([str(root), row]), status="proposed")


def _check_tree(tree, row):
    safe_path(tree)
    pointer = safe_path(tree / ".git")
    mirror = safe_path(tree.parent / "mirror")
    expected = safe_path(safe_path(safe_path(mirror / ".git") / "worktrees") / "tree")
    require(pointer.is_file() and pointer.read_text().strip() == "gitdir: " + str(expected),
            "Unexpected Git worktree pointer")
    require(_line(tree, "rev-parse", "HEAD") == row.get("commit", row["base"])
            and _line(tree, "symbolic-ref", "--short", "HEAD") == row["branch"], "Candidate moved")
    for path in row["paths"]:
        data = _bytes(tree, path)
        require(_digest(None if data is None else data.decode()) == row["hashes"][path],
                "Candidate content changed")
    return tree


def _load(root, folder, key):
    identifier(key)
    row = read(folder / (key + ".json"), None)
    require(row and row["id"] == key, "Unknown repository proposal")
    original = {k: row[k] for k in ("repository_id", "base", "target", "clean", "schema_version",
               "id", "worker", "branch", "scope", "paths", "hashes", "diff", "created_at")}
    require(row["digest"] == _digest([str(root), original]), "Proposal integrity failure")
    return row


def review_tree(root, id, digest):
    journal = ServiceJournal(root)
    journal.store.prepare(creating=False)
    root = journal.store.root
    folder = safe_path(journal.path / "repository")
    row = _load(root, folder, id)
    require(row["digest"] == digest and row["status"] in {"proposed", "approved", "merged"},
            "Proposal unavailable or stale")
    return _check_tree(safe_path(folder / ('proposal-' + id)) / "tree", row)

def _baseline(root, row, revision):
    info = _inspect(root)
    require(info["clean"] and info["target"] == row["target"] and info["base"] == revision,
            "Repository conflict, refresh before proceeding")
    for path in row["paths"]:
        require(_bytes(root, path) == _base(root, revision, path), "Target has conflicting edits")


def _verify_quality(root, row, tree, run_id):
    if run_id is not None:
        identifier(run_id)
        from .quality import verify_proposal
        evidence = verify_proposal(root, run_id, row["id"], row["digest"], tree)
        require(evidence["passed"] and set(row["paths"]) <= set(evidence["files"]),
                "Quality evidence does not cover the proposal")


def _commit(tree, row):
    _git(tree, "add", "--", *row["paths"])
    snapshot = _line(tree, "write-tree")
    changed = _git(tree, "diff-tree", "--no-renames", "--name-only", "-r", "-z",
                   row["base"], snapshot).decode().split("\0")[:-1]
    require(sorted(changed) == row["paths"], "Commit exceeds reviewed scope")
    for path in changed:
        data = _base(tree, snapshot, path)
        require(_digest(None if data is None else data.decode()) == row["hashes"][path],
                "Git transformations changed reviewed bytes")
        if data is not None:
            before = _line(tree, "ls-tree", row["base"], "--", path)[:6] or "100644"
            require(_line(tree, "ls-tree", snapshot, "--", path)[:6] == before, "Mode changed")
    commit = _line(tree, "commit-tree", snapshot, "-p", row["base"], "-m", "Project OS " + row["id"])
    _git(tree, "update-ref", "HEAD", commit, row["base"])
    return commit


def _pr(row):
    return dict(title="Project OS " + row["id"], head=row["branch"], base=row["target"],
                digest=row["digest"], commit=row.get("commit"),
                body="Reviewed paths:\n" + "\n".join("- " + p for p in row["paths"]))


def _gh_path():
    executable = shutil.which("gh", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")
    require(executable, "GitHub CLI unavailable")
    return executable


def _gh(repo, *args):
    # Only operator credentials, never worker tokens or caller-supplied host overrides.
    env = dict(HOME=str(Path.home()), PATH=os.defpath, GH_HOST="github.com", GH_PROMPT_DISABLED="1")
    result = subprocess.run([_gh_path(), *args], env=env, cwd="/", capture_output=True,
                            stdin=subprocess.DEVNULL, timeout=45)
    require(result.returncode == 0, "GitHub operation refused or uncertain, inspect the remote")
    return result.stdout.decode().strip()


def _api(repo, suffix="", *args):
    return json.loads(_gh(repo, "api", "--hostname", "github.com", "repos/" + repo + suffix, *args))


def _origin(root, repo):
    require(isinstance(repo, str) and re.fullmatch(r"[A-Za-z0-9][\w-]*/[\w-][\w.-]*", repo, re.ASCII)
            and not repo.endswith((".git", ".")) and ".." not in repo, "Expected canonical GitHub slug")
    permitted = {"https://github.com/" + repo, "https://github.com/" + repo + ".git"}
    for flags in [("--all",), ("--push", "--all")]:
        require(_line(root, "remote", "get-url", *flags, "origin") in permitted,
                "Expected one pinned HTTPS origin for fetch and push")


def _push_branch(tree, destination, row, *, hosted):
    # A fresh clone prevents inheriting local URL rewrites, push options or credential helpers.
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(prefix="project-os-delivery-") as folder:
        _git(tree, "clone", "--bare", "--no-local", "--no-tags", "--single-branch",
             "--branch", row["branch"], "--", str(tree), folder)
        require(_line(folder, "rev-parse", "HEAD") == row["commit"], "Unexpected delivery head")
        ref = row["commit"] + ":refs/heads/" + row["branch"]
        if not hosted:
            _git(folder, "push", "--no-verify", destination, ref)
            return
        env = dict(PATH=os.defpath, HOME=str(Path.home()), GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1",
                   GH_HOST="github.com", GIT_ALLOW_PROTOCOL="https")
        result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c",
                                 "http.followRedirects=false", "-c", "credential.helper=",
                                 "-c", "credential.helper=" + _gh_path() + " auth git-credential",
                                 "push", "--no-verify", "--porcelain", destination, ref],
                                cwd=folder, env=env, capture_output=True, stdin=subprocess.DEVNULL,
                                timeout=60)
        require(result.returncode == 0 and b"*\t" in result.stdout,
                "Branch publication uncertain, inspect the remote")


def _review_remote(repo, row, number):
    slug = "github.com/" + repo
    policy = _api(repo, "/branches/" + row["target"] + "/protection")
    checks = policy.get("required_status_checks") or {}
    reviews = policy.get("required_pull_request_reviews") or {}
    require(checks.get("strict") is True and checks.get("contexts")
            and reviews.get("required_approving_review_count", 0) >= 1
            and reviews.get("dismiss_stale_reviews") is True
            and policy.get("enforce_admins", {}).get("enabled") is True
            and not (policy.get("allow_force_pushes") or {}).get("enabled")
            and not any((reviews.get("bypass_pull_request_allowances") or {}).values()),
            "Strict protected branch, enforced checks and independent review required")
    results = json.loads(_gh(repo, "pr", "checks", number, "--repo", slug, "--required",
                             "--json", "name,bucket,state,link"))
    require(results and all(item["bucket"] == "pass" for item in results)
            and set(checks["contexts"]) <= {item["name"] for item in results},
            "Required checks unavailable or unsuccessful")
    view = json.loads(_gh(repo, "pr", "view", number, "--repo", slug, "--json",
                          "reviewDecision,headRefOid,baseRefOid,mergeStateStatus"))
    require(view == dict(reviewDecision="APPROVED", headRefOid=row["commit"],
                         baseRefOid=row["base"], mergeStateStatus="CLEAN"),
            "Review decision or checked revisions changed")
    pr = _api(repo, "/pulls/" + number)
    require(pr["state"] == "open" and pr["draft"] is False and pr["mergeable"] is True
            and pr["mergeable_state"] == "clean" and pr["html_url"] == row["github"]["url"]
            and all(pr[key]["repo"]["full_name"] == repo and pr[key]["sha"] == sha
                    and pr[key]["ref"] == name for key, sha, name in (
                        ("head", row["commit"], row["branch"]), ("base", row["base"], row["target"]))),
            "Pull request is stale, cross-repository, draft or blocked")
    return _digest([row["digest"], repo, number, policy, sorted(results, key=lambda i: i["name"]), view])


def _github(root, row, payload, save, action):
    repo = payload["repo"]
    _origin(root, repo)
    pr = _pr(row)
    created = row.get("github", {})
    number = str(created.get("number", ""))
    scope = repo + ("#" + number if action in {"github_review", "github_merge"} else "")
    command = {"publish": "publish", "github": "create-pr", "github_review": "review",
               "github_merge": "merge"}[action]
    confirmation = command + ":" + scope + "@" + row["commit"]
    if action == "github_merge":
        require(created.get("review_digest") and "merge" not in created, "Expected current remote review")
        confirmation += ":" + created["review_digest"]
    require(payload["confirm"] == confirmation and row["branch"] != row["target"],
            "Expected scoped operation confirmation and distinct feature branch")
    if action == "publish":
        require("publish" not in row and not created, "Already published or uncertain")
    elif action == "github":
        require(not created and ("publish" not in row or row["publish"]["status"] == "published"),
                "Already submitted or uncertain")
    else:
        require(created.get("status") == "created" and "merge" not in created and number.isdigit(),
                "Missing draft PR receipt or merge already attempted")
    info = _api(repo)
    require(info["full_name"] == repo and info["private"] is True and info["visibility"] == "private"
            and info["archived"] is False and info["permissions"]["push"] is True
            and info["default_branch"] != row["branch"]
            and all(r["repo"] == repo and r["repo_id"] == info["id"] for r in
                    (row[k] for k in ("publish", "github") if k in row)), "Expected private writable origin")
    require(_api(repo, "/git/ref/heads/" + pr["base"])["object"]["sha"] == row["base"],
            "GitHub base changed")
    feature = "/git/ref/heads/" + pr["head"]
    if action == "publish":
        require(_api(repo, "/git/matching-refs/heads/" + pr["head"]) == [], "Feature already exists")
    else:
        require(_api(repo, feature)["object"]["sha"] == row["commit"], "Published head changed")
    if action in {"github_review", "github_merge"}:
        digest = _review_remote(repo, row, number)
        if action == "github_review":
            created.update(review_digest=digest, reviewed_at=utc_now())
            return
        require(digest == created["review_digest"], "Remote review changed")
    require(timestamp(row["expires"]) > timestamp(utc_now()), "Approval expired")
    receipt = dict(repo=repo, repo_id=info["id"], status="uncertain")
    if action == "publish":
        row["publish"] = receipt
        save()
        tree = review_tree(root, row["id"], row["digest"])
        _push_branch(tree, "https://github.com/" + repo + ".git", row, hosted=True)
        require(_api(repo, feature)["object"]["sha"] == row["commit"], "Publication uncertain")
        receipt.update(status="published", commit=row["commit"], branch=row["branch"])
    elif action == "github":
        row["github"] = receipt
        save()
        url = _gh(repo, "pr", "create", "--repo", "github.com/" + repo, "--base", pr["base"],
                  "--head", pr["head"], "--title", pr["title"], "--body", pr["body"], "--draft")
        require(re.fullmatch("https://github.com/" + re.escape(repo) + r"/pull/[1-9][0-9]*", url),
                "Unrecognized GitHub receipt")
        receipt.update(status="created", url=url, number=int(url.rsplit("/", 1)[1]))
    else:
        created["merge"] = receipt
        save()
        merged = _api(repo, "/pulls/" + number + "/merge", "--method", "PUT",
                      "-f", "sha=" + row["commit"], "-f", "merge_method=merge")
        require(merged["merged"] is True and re.fullmatch("[a-f0-9]{40}", merged["sha"]),
                "GitHub merge uncertain")
        commit = _api(repo, "/git/commits/" + merged["sha"])
        require([p["sha"] for p in commit["parents"]] == [row["base"], row["commit"]],
                "Unexpected GitHub merge parents, inspect remote")
        receipt.update(status="merged", commit=merged["sha"])


def _dispatch(root, folder, action, p):
    if action in {"inspect", "list"}:
        require(not p, "Expected empty request")
        if action == "inspect":
            return _inspect(root)
        return {"items": [{k: v for k, v in _load(root, folder, path.stem).items()
                           if k not in ("diff", "hashes")} for path in sorted(folder.glob("*.json"))]}
    key = p.get("id")
    identifier(key)
    record = safe_path(folder / (key + ".json"))
    private = safe_path(folder / ("proposal-" + key))
    if action == "propose":
        require(not record.exists() and not private.exists(), "Proposal ID already claimed")
        row = _propose(root, private, p)
        replace(record, row)
        return row
    row = _load(root, folder, key)
    if action in {"show", "pr"}:
        require(set(p) == {"id"}, "Expected proposal ID")
        return row if action == "show" else _pr(row)

    def save():
        replace(record, row)

    def fields(*extras):
        require(set(p) == {"id", "digest", *extras}, "Unexpected repository command fields")

    require(row["digest"] == p.get("digest"), "Repository digest mismatch")
    if action == "revoke":
        fields()
        require(row["status"] == "approved", "Only unused approval can be revoked")
        row.update(status="revoked")
    elif action == "review":
        fields("decision", "reviewer", "expires", *(["run_id"] if "run_id" in p else []))
        identifier(p["reviewer"])
        require(row["status"] == "proposed" and p["decision"] in ("approve", "reject")
                and p["reviewer"].lower() != row["worker"].lower(), "Expected independent review")
        now = timestamp(utc_now())
        require(now < timestamp(p["expires"]) <= now + timedelta(days=1), "Invalid review expiration")
        if p["decision"] == "approve":
            _baseline(root, row, row["base"])
            tree = review_tree(root, key, row["digest"])
            require(row["worker"] != "project-os-controller" or p.get("run_id"),
                    "Orchestrated review requires quality evidence")
            _verify_quality(root, row, tree, p.get("run_id"))
        row.update(status="approved" if p["decision"] == "approve" else "rejected",
                   reviewer=p["reviewer"], expires=p["expires"], run_id=p.get("run_id"))
    elif action in ("merge", "apply", "rollback"):
        undo = action == "rollback"
        if undo:
            fields("commit", "confirm")
            require(row["status"] == "merged" and row["commit"] == p["commit"]
                    and p["confirm"] == "rollback", "Expected exact rollback approval")
            current = row["commit"]
            _baseline(root, row, current)
            commit = _line(root, "commit-tree", row["base"] + "^{tree}", "-p", current,
                           "-m", "Roll back Project OS " + key)
            row.update(status="rolling_back", rollback_commit=commit)
            save()
        else:
            fields()
            require(row["status"] == "approved" and timestamp(row["expires"]) > timestamp(utc_now()),
                    "Current approval required")
            current = row["base"]
            _baseline(root, row, current)
            tree = review_tree(root, key, row["digest"])
            _verify_quality(root, row, tree, row["run_id"])
            row.update(status="merging")
            save()
            commit = _commit(tree, row)
            row.update(commit=commit)
            save()
            _git(root, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                 str(tree), commit)
            require(timestamp(row["expires"]) > timestamp(utc_now()), "Approval expired")
        _baseline(root, row, current)
        _git(root, "merge", "--ff-only", "--no-overwrite-ignore", "--no-edit", commit)
        _baseline(root, row, commit)
        row.update(status="rolled_back" if undo else "merged")
    elif action in ("push", "publish", "github", "github_review", "github_merge"):
        require(row["status"] == "merged" and timestamp(row["expires"]) > timestamp(utc_now()),
                "Expected current merged approval")
        _baseline(root, row, row["commit"])
        if action != "push":
            fields("repo", "confirm")
            try:
                _github(root, row, p, save, action)
            except (KeyError, TypeError, AttributeError, IndexError) as exc:
                raise ValueError("Unrecognized GitHub response, inspect remote") from exc
        else:
            fields("confirm")
            require(p["confirm"] == "push" and "push" not in row, "Expected new private push approval")
            bare = private / "delivery.git"
            bare.mkdir(mode=0o700)
            _git(bare, "init", "--bare", "--initial-branch=" + row["branch"])
            row["push"] = {"status": "uncertain"}
            save()
            _push_branch(review_tree(root, key, row["digest"]), str(bare), row, hosted=False)
            require(_line(bare, "rev-parse", "HEAD") == row["commit"], "Push verification failed")
            row["push"] = dict(status="pushed", commit=row["commit"], branch=row["branch"],
                               remote=bare.relative_to(root).as_posix())
    else:
        raise ValueError("Unknown repository action")
    save()
    return row


def handle(root, action, payload):
    require(os.name == "posix" and isinstance(payload, dict) and action.startswith("repository."),
            "Expected a POSIX repository command")
    p = dict(payload)
    require(p.pop("repository_id", "root") == "root", "Unrecognized repository")
    action = action.split(".", 1)[1]
    journal = ServiceJournal(root)
    root = journal.store.root
    folder = safe_path(journal.path / "repository")
    try:
        journal.store.prepare(creating=False)
        if action in READS:
            return _dispatch(root, folder, action, p)
        import fcntl
        journal.prepare()
        folder.mkdir(mode=0o700, exist_ok=True)
        with safe_path(folder / "writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return _dispatch(root, folder, action, p)
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise ValueError("Repository unavailable or interrupted, inspect state before retry") from exc


