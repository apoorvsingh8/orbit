"""Revision-bound, local-only checks and independently verifiable QA receipts."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic

from . import governance, quality_browser
from .model import identifier, require, utc_now
from .service_store import ServiceJournal, read, replace, safe_path
from .store import encode

PROFILES = {
    "python-build": "Compile UTF-8 Python to bytecode without importing project code",
    "python-tests": "Compile and run unittest discovery inside the macOS sandbox",
    "web-smoke": "Check static HTML title, body text and local assets without running scripts",
}
WORKER = "8e1ed5302425aaa9a2436a18020045391bd1242842ca593079bd47b5ddc8cbd3"
ESTIMATE = {"cost_microusd": 0, "tokens": 0, "wall_seconds": 10, "slots": 1}
EXTENSIONS = {".py", ".html", ".css", ".js", ".json", ".md", ".txt", ".svg"}
OPTIONS = {"files", "profile", "assertions", "proposal", "retest_of", "probes", "browser"}


def _digest(value):
    return sha256(encode(value).encode("utf-8")).hexdigest()


def _supported(profile):
    return (sys.platform == "darwin" or sys.platform.startswith("linux") and profile != "python-tests")


def _worker():
    data = safe_path(Path(__file__).with_name("quality_worker.py")).read_bytes()
    require(sha256(data).hexdigest() == WORKER, "Quality worker is unverified")
    return data.decode("utf-8")


def _tree(root, proposal):
    if proposal is None:
        return root
    require(isinstance(proposal, dict) and set(proposal) == {"id", "digest"}
            and isinstance(proposal["digest"], str) and re.fullmatch("[0-9a-f]{64}", proposal["digest"]),
            "Invalid QA proposal")
    identifier(proposal["id"])
    from .repository import review_tree
    return review_tree(root, proposal["id"], proposal["digest"])


def _source(tree, name):
    # Resolve each component relative to a held directory descriptor, including on macOS.
    descriptor = os.open(tree, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in name.split("/")[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        fd = os.open(Path(name).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "QA needs unlinked regular files")
            data = stream.read(262145)
            require(len(data) <= 262144, "QA file exceeds 256 KiB")
            return data
    finally:
        os.close(descriptor)


def _snapshot(tree, files):
    require(isinstance(files, list) and 1 <= len(files) <= 32 and all(
        isinstance(name, str) and 1 <= len(name) <= 180 and Path(name).suffix in EXTENSIONS
        and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) for part in name.split("/"))
        for name in files) and len({name.lower() for name in files}) == len(files), "Invalid QA file scope")
    try:
        data = {name: _source(tree, name) for name in sorted(files)}
    except OSError:
        raise ValueError("QA source unavailable or unsafe") from None
    require(sum(map(len, data.values())) <= 1048576, "QA scope exceeds 1 MiB")
    return data, {name: sha256(raw).hexdigest() for name, raw in data.items()}


def _path(root, run_id):
    identifier(run_id)
    return safe_path(safe_path(ServiceJournal(root).path / "quality") / (run_id + ".json"))


def _receipt(root, run_id):
    row = read(_path(root, run_id), None)
    state = governance._read(root)
    run = state["runs"].get(run_id)
    if row is None:
        return {"run_id": run_id, "status": "uncertain" if run else "unrecorded"}
    digest = row.pop("evidence_sha256", None)
    require(run and run["status"] == "completed" and run["grant_id"] == row.get("grant_id")
            and row.get("run_id") == run_id and run["scope"] == row.get("scope")
            and run.get("evidence_sha256") == digest == _digest(row), "Quality evidence is not verified")
    return {**row, "evidence_sha256": digest}


def _probe_value(value):
    return (value is None or type(value) is bool or type(value) is int and abs(value) < 2**53
            or isinstance(value, str) and len(value) <= 512)


def _prepare(root, spec):
    require({"profile", "files"} <= spec.keys() <= OPTIONS, "Invalid QA fields")
    profile = spec["profile"]
    require(isinstance(profile, str) and profile in PROFILES and _supported(profile),
            "Unsupported QA profile or platform")
    _worker()
    state = governance._read(root)
    proposal = spec.get("proposal")
    data, hashes = _snapshot(_tree(root, proposal), spec["files"])
    required = ".html" if profile == "web-smoke" else ".py"
    require(any(name.endswith(required) for name in data), "Missing QA profile entry point")
    tests = {name: digest for name, digest in hashes.items()
             if Path(name).name.startswith("test") and name.endswith(".py")}
    if profile == "python-tests":
        require(any("/" not in name for name in tests), "Include a root test*.py file")
    assertions = spec.get("assertions", [])
    require(isinstance(assertions, list) and len(assertions) <= 32 and all(
        isinstance(item, dict) and set(item) == {"path", "contains"}
        and isinstance(item["path"], str) and item["path"] in data
        and isinstance(item["contains"], str) and 1 <= len(item["contains"].strip())
        and len(item["contains"]) <= 512 for item in assertions), "Invalid QA assertions")
    probes = spec.get("probes", [])
    require(isinstance(probes, list) and len(probes) <= 4 and all(
        profile == "python-tests" and "app.py" in data and isinstance(case, dict)
        and set(case) == {"function", "args", "expected"} and isinstance(case["function"], str)
        and re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,63}", case["function"])
        and isinstance(case["args"], list) and len(case["args"]) <= 8
        and all(map(_probe_value, case["args"])) and _probe_value(case["expected"])
        for case in probes), "Invalid independent QA probes")
    revision = _digest(hashes)
    plan = {"profile": profile, "files": list(data), "assertions_sha256": _digest(assertions),
            "probes_sha256": _digest(probes), "expected_sha256": [_digest(case["expected"]) for case in probes],
            "test_hashes": tests if profile == "python-tests" else {}, "worker_sha256": WORKER,
            "python": sys.version.split()[0], "platform": sys.platform}
    if "browser" in spec:
        require(profile == "web-smoke", "Browser steps require the web-smoke profile")
        plan["browser"] = quality_browser.binding(spec["browser"], data)
    prior = spec.get("retest_of")
    if prior is not None:
        old = _receipt(root, prior)
        require(old["status"] == "failed" and old["revision"] != revision
                and all(old[key] == value for key, value in plan.items())
                and old.get("browser") == plan.get("browser") and bool(old["proposal"]) == bool(proposal),
                "Retest needs a changed revision and the same failing checks")
    binding = {"schema_version": 1, "project": state["project"], "workspace": state["workspace"],
               "proposal": proposal, "retest_of": prior, "revision": revision, **plan}
    digest = _digest(binding)
    scope = {"plan": "quality-" + digest[:40], "digest": digest, "effect": "execute",
             "worker": "local-quality-worker", "provider": "local-quality", "model": "qa-v1",
             "target": "quality/" + profile, "tool": "quality"}
    return {**binding, "scope": scope, "estimate": dict(ESTIMATE), "max_runs": 1}, data


def _execute(profile, data, probes):
    worker = _worker()
    deadline = monotonic() + 9
    with TemporaryDirectory(prefix="quality-") as temp:
        directory = Path(temp).resolve() / "source"
        directory.mkdir(mode=0o700)
        for name, raw in data.items():
            target = directory / name
            target.parent.mkdir(exist_ok=True, parents=True)
            with target.open("xb") as stream:
                stream.write(raw)
            target.chmod(0o400)
        checks = []
        stages = [("build", None)]
        if profile == "python-tests":
            stages.append(("python-tests", None))
            stages.extend(("probe", case) for case in probes)
        for stage, case in stages:
            request = encode({"function": case["function"], "args": case["args"]}).encode() if case else b""
            environment = {"LC_ALL": "C"}
            if stage == "python-tests":
                scratch = directory.parent / "scratch"
                scratch.mkdir(mode=0o700)
                environment["TMPDIR"] = str(scratch)
            with TemporaryFile() as output:
                try:
                    child = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", worker, stage, *data],
                                           cwd=directory, env=environment, input=request,
                                           stdout=output, stderr=subprocess.DEVNULL, start_new_session=True,
                                           timeout=max(.01, deadline - monotonic()))
                except subprocess.TimeoutExpired:
                    return [*checks, {"kind": stage, "passed": False, "reason": "timeout"}]
                output.seek(0)
                raw = output.read(262145)
            if stage == "build":
                if child.returncode or len(raw) > 262144:
                    return [{"kind": stage, "passed": False, "reason": "worker_error"}]
                checks = json.loads(raw)
                if any(not check["passed"] for check in checks):
                    break
            elif stage == "probe":
                measured = sha256(raw + b"\n").hexdigest()
                success = child.returncode == 0 and measured == _digest(case["expected"])
                checks.append({"kind": "probe", "path": "app.py", "passed": success,
                               "actual_sha256": measured, "function": case["function"],
                               **({} if success else {"reason": "sandbox_unavailable"
                                  if child.returncode == 3 else "unexpected_result"})})
            elif child.returncode == 0 and re.fullmatch(rb"[1-9][0-9]{0,4}", raw):
                checks.append({"kind": "unittest", "passed": True, "count": int(raw)})
            else:
                reason = {1: "test_failure", 2: "no_tests", 3: "sandbox_unavailable"}
                checks.append({"kind": "unittest", "passed": False,
                               "reason": reason.get(child.returncode, "worker_error")})
        return checks


def _review(row, data):
    # Reconstruct expected coverage from the scoped source, independently of child exit status.
    expected = [("compile" if name.endswith(".py") else "html", name)
                for name in data if name.endswith((".py", ".html"))]
    if row["profile"] == "python-tests":
        expected.append(("unittest", None))
    expected.extend(("probe", "app.py") for _ in row["expected_sha256"])
    if [item.get("actual_sha256") for item in row["checks"] if item["kind"] == "probe"] != row["expected_sha256"]:
        return False
    if "browser" in row:
        expected.append(("browser", row["browser"]["entry"]))
    expected.extend(("contains", item["path"]) for item in row["assertions"])
    checks = row["checks"]
    if not expected or expected != [(item["kind"], item.get("path")) for item in checks]:
        return False
    for check in checks:
        if check["passed"] is not True:
            return False
        if check["kind"] == "compile" and not re.fullmatch("[a-f0-9]{64}", check.get("bytecode_sha256", "")):
            return False
        if check["kind"] == "html" and not (check["title_present"] and check["body_content"]
                                           and all(data[name] for name in check["assets"])):
            return False
        if check["kind"] == "browser" and not (
                check.get("completed_steps") == row["browser"]["steps"]
                and re.fullmatch("[0-9a-f]{64}", check.get("screenshot_sha256", ""))
                and set(check.get("served", [])) <= data.keys()
                and row["browser"]["entry"] in check.get("served", [])):
            return False
        if check["kind"] == "unittest" and not 1 <= check["count"] <= 10000:
            return False
    return all(item["contains"].encode() in data[item["path"]] for item in row["assertions"])


def _public(row):
    return {key: value for key, value in row.items() if key != "assertions"}


def _run(root, payload):
    require({"revision", "run_id", "grant_id"} <= payload.keys(), "Missing quality run fields")
    run_id, grant_id = payload["run_id"], payload["grant_id"]
    identifier(run_id)
    identifier(grant_id)
    spec = {key: value for key, value in payload.items() if key not in ("revision", "run_id", "grant_id")}
    preview, data = _prepare(root, spec)
    require(preview["revision"] == payload["revision"], "Stale quality revision")
    state = governance._read(root)
    grant = state["grants"].get(grant_id)
    require(grant and grant["max_runs"] == 1 and grant["scope"] == preview["scope"]
            and grant["estimate"] == ESTIMATE, "Exact single-use quality approval required")
    ServiceJournal(root).prepare()
    path = _path(root, run_id)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    require(not path.exists(), "Quality run already recorded")
    require(governance.reserve(root, grant_id=grant_id, run_id=run_id, scope=preview["scope"],
                               estimate=ESTIMATE)["new"], "Quality run already reserved")
    zero = dict.fromkeys(ESTIMATE, 0)
    try:
        require(governance.check_dispatch(root, run_id)["new"], "Quality dispatch unavailable")
    except (OSError, ValueError):
        governance.settle(root, run_id, zero, outcome="cancelled")
        raise
    start = monotonic()
    try:
        checks = _execute(preview["profile"], data, spec.get("probes", []))
        if "browser" in preview and checks and all(check["passed"] for check in checks):
            checks.append(quality_browser.run(spec["browser"], preview["browser"], data, start + 9))
        assertions = spec.get("assertions", [])
        for item in assertions:
            checks.append({"kind": "contains", "path": item["path"],
                           "passed": item["contains"].encode() in data[item["path"]]})
        row = {**preview, "run_id": run_id, "grant_id": grant_id, "checks": checks,
               "assertions": assertions, "observed_at": utc_now()}
        gaps = [check for check in checks if not check["passed"]]
        if not gaps and not _review(row, data):
            gaps.append({"kind": "coverage", "reason": "incomplete"})
        blocked = any(gap.get("reason") in {"sandbox_unavailable", "worker_error", "incomplete"} for gap in gaps)
        try:
            current = _snapshot(_tree(root, preview["proposal"]), preview["files"])[0] == data
        except (ValueError, OSError):
            current = False
        if not current:
            gaps.append({"kind": "revision", "reason": "changed_during_run"})
            blocked = True
        repairs = [{"task": "repair-" + gap["kind"], "paths": [gap["path"]] if "path" in gap else list(data),
                    "retest_of": run_id, "base_revision": preview["revision"]}
                   for gap in gaps] if not blocked else []
        summaries = [" ".join(str(value) for value in
                     (gap["kind"], gap.get("path"), gap.get("reason", "failed"), gap.get("line"))
                     if value is not None)[:240] for gap in gaps]
        row.update(status="blocked" if blocked else "failed" if gaps else "passed", gaps=summaries, repairs=repairs)
        digest = _digest(row)
        replace(path, {**row, "evidence_sha256": digest})
    except Exception:
        governance.mark_uncertain(root, run_id)
        raise OSError("Quality outcome requires reconciliation") from None
    governance.settle(root, run_id, {**zero, "wall_seconds": max(1, int(monotonic() - start + .999))},
                      outcome="completed", evidence_sha256=digest)
    return _public(_receipt(root, run_id))


def _gate(root, run_id, tree=None):
    row = _receipt(root, run_id)
    if row["status"] != "passed":
        return {**_public(row), "passed": False}
    try:
        _worker()
        data, hashes = _snapshot(tree if tree is not None else _tree(root, row["proposal"]), row["files"])
        current = (("browser" not in row or quality_browser.binary()[1] == row["browser"]["browser_sha256"])
                   and _digest(hashes) == row["revision"] and row["worker_sha256"] == WORKER
                   and row["python"] == sys.version.split()[0] and row["platform"] == sys.platform
                   and _review(row, data))
    except (ValueError, OSError):
        current = False
    return {**_public(row), "passed": current, "status": "passed" if current else "stale"}


def verify_proposal(root, run_id, proposal_id, digest, tree):
    result = _gate(root, run_id, tree)
    require(result["passed"] and result["proposal"] == {"id": proposal_id, "digest": digest},
            "Quality gate does not verify this proposal")
    return result


def handle(root, action, payload):
    require(isinstance(payload, dict), "Invalid QA request")
    root = ServiceJournal(root).store.root
    if action == "quality.list":
        require(not payload, "Unexpected QA parameters")
        governance._read(root)
        return {"browser_configured": quality_browser.configured(), "items": [{"id": key, "description": value, "available": _supported(key),
                           "requires": "macOS sandbox" if key == "python-tests" else "macOS or Linux"}
                          for key, value in PROFILES.items()]}
    if action == "quality.preview":
        return _prepare(root, payload)[0]
    if action == "quality.run":
        return _run(root, payload)
    require(set(payload) == {"run_id"}, "Expected quality run ID")
    if action == "quality.status":
        return _public(_receipt(root, payload["run_id"]))
    if action == "quality.gate":
        return _gate(root, payload["run_id"])
    raise ValueError("Unknown quality action")
