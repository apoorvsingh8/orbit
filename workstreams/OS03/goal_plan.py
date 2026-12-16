"""Compile a goal into a bounded proposal, independently checkable deliverables and a DAG."""

from hashlib import sha256
import json
from pathlib import PurePosixPath
import re

from project_os.mission_artifact import destination
from project_os.model import identifier, require
from project_os.store import encode
from workstreams.OS03.graph import validate
from workstreams.OS03.mission_plan import _authored_requirements
from workstreams.OS07.automation import _result_object


PATH = re.compile(r"(?<![\w./~:-])([\w.-]+(?:/[\w.-]+)*\.(?:md|txt|json))(?![\w/-]|\.[\w.])", re.I)
CLAUSES = re.compile(r"\n+|(?<=[.!?])\s+|\s*;\s*|(,?\s+then\s+)", re.I)
OUTPUT_VERB = re.compile(r"\b(?:write|draft|create|save|generate|prepare|produce)\b", re.I)
QUOTED = re.compile(r'(?:containing|include|contains|include the text|with the text|say|says)\s+["“]([^"”]+)["”]', re.I)
COUNT = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:bullet(?: points?)?|checklist items?)\b", re.I)
NUMBERS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
MAX_FILE = 1024 * 1024


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def key(prefix, value):
    return f"{prefix}-{digest(value)[:16]}"


def _task_rows(goal):
    clauses = [clause.strip(" \t-") for clause in CLAUSES.split(goal) if clause and clause.strip(" \t-")]
    require(len(clauses) <= 32, "Break the goal into at most 32 statements")
    rows = {}
    previous = None
    sequential = False
    for clause in clauses:
        if clause.strip(", ").lower() == "then":
            sequential = True
            continue
        paths = list(dict.fromkeys(PATH.findall(clause)))
        if not paths:
            if previous:
                rows[previous]["description"] += " " + clause
            continue
        mentioned_output = []
        for verb in OUTPUT_VERB.finditer(clause):
            mentioned_output = PATH.findall(clause[verb.end():])
            if mentioned_output:
                break
        target = destination(mentioned_output[0] if mentioned_output else paths[0])
        require(not target.startswith(("-", ".")), "Specify a visible workspace-relative artifact")
        require(target not in rows, "Specify each output once or clarify its dependency")
        upstream = []
        for path in paths:
            if path == target:
                continue
            require(path in rows, "Name the prerequisite output before the dependent output")
            upstream.append(path)
        if previous and not upstream and (sequential or re.search(
                r"^then\b|\b(using|based on|from|after)\s+(?:it|that|the (?:previous|prior)\b)", clause, re.I)):
            upstream.append(previous)
        rows[target] = {"description": clause, "dependencies": upstream}
        previous = target
        sequential = False
    return rows


def _checks(target, description):
    suffix = PurePosixPath(target).suffix.casefold()
    checks = [{"type": "utf8_nonempty"}]
    if suffix == ".json":
        checks.append({"type": "json_object"})
    if suffix == ".md":
        checks.append({"type": "markdown_heading"})
    for literal in QUOTED.findall(description):
        checks.append({"type": "contains", "value": literal})
    count = COUNT.search(description)
    if count:
        value = count[1].lower()
        value = int(value) if value.isdigit() else NUMBERS.index(value)
        require(1 <= value <= 100, "Bullet counts must be from 1 to 100")
        checks.append({"type": "bullet_count", "value": value})
    return checks


def _check_statement(check, target):
    kind = check["type"]
    if kind == "contains":
        return f"{target} contains {check['value']!r}."
    if kind == "bullet_count":
        return f"{target} contains exactly {check['value']} bullet points."
    labels = {"utf8_nonempty": "has nonempty UTF-8 content", "json_object": "is a valid JSON object",
              "markdown_heading": "contains a Markdown heading"}
    return f"{target} {labels[kind]}."



def propose(goal, project, identity, *, artifact=None):
    """Return a draft and explicit questions when its target is ambiguous."""
    identifier(project)
    identifier(identity)
    source = _authored_requirements(goal)
    if artifact is None:
        rows = _task_rows(goal)
    else:
        artifact = destination(artifact)
        rows = {artifact: {"description": goal, "dependencies": []}}
    questions = []
    if not rows and re.match(r"\s*(?:please\s+)?(?:summari[sz]e|draft|write|create|prepare|produce|generate)\s+\S", goal, re.I):
        if not re.search(r"(?:^|\s)[`'\"]?(?:/|~/|\.\./|https?://)|\b[^\s]+\.(?:py|sh|js|pdf|csv)\b", goal, re.I):
            suffix = ".json" if re.search(r"\bJSON\b", goal) else ".md"
            rows[f"outputs/{identity}{suffix}"] = {"description": goal, "dependencies": []}
    if not rows:
        questions.append("Which workspace-relative .md, .txt, or .json file should this goal create?")
    require(len(rows) <= 12, "Specify at most 12 deliverables")
    targets = [tuple(part.casefold() for part in PurePosixPath(path).parts) for path in rows]
    require(not any(a[:min(len(a), len(b))] == b[:min(len(a), len(b))]
                    for index, a in enumerate(targets) for b in targets[index+1:]),
            "Artifact targets overlap")

    graph = {"schema_version": 1, "requirements": [], "acceptance": [], "tasks": [], "evidence": []}
    jobs = []
    for target, row in rows.items():
        task = key("task", [project, identity, target])
        verify_task, requirement = task + "-verify", task + "-requirement"
        description = row["description"]
        checks = [{"id": key("check", [task, rule]), **rule}
                  for rule in _checks(target, description)]
        for check in checks:
            graph["acceptance"].append({
                "id": check["id"], "requirement_id": requirement, "statement": _check_statement(check, target),
            })
        graph["requirements"].append({
            "id": requirement, "statement": description, "source": source, "artifact": target,
        })
        check_ids = [check["id"] for check in checks]
        dependencies = [key("task", [project, identity, path]) for path in row["dependencies"]]
        role = "data-specialist" if target.lower().endswith(".json") else "document-specialist"
        graph["tasks"].extend((
            {"id": task, "title": f"Draft {target}", "status": "pending",
             "dependencies": [parent + "-verify" for parent in dependencies],
             "acceptance_ids": check_ids[:1], "scopes": [target], "role": role},
            {"id": verify_task, "title": f"Verify {target}", "status": "pending",
             "dependencies": [task], "acceptance_ids": check_ids, "role": "independent-verifier"},
        ))
        jobs.append({"id": task, "verification_task": verify_task, "artifact": target,
                     "instruction": description, "role": role, "checks": checks,
                     "dependencies": dependencies, "requirement_ids": [requirement]})
    diagnostics = validate(graph)
    require(not diagnostics, "Invalid goal graph: " + str(diagnostics))
    return {"schema_version": 1, "id": identity, "project": project, "goal": goal,
            "questions": questions, "graph": graph, "jobs": jobs}


def check_candidate(job, content):
    """Verify returned bytes in a controller step separate from the producer."""
    require(isinstance(content, bytes) and len(content) <= MAX_FILE, "Invalid candidate size")
    try:
        text = content.decode("utf-8")
    except UnicodeError:
        text = ""
    verdicts = []
    for check in job["checks"]:
        kind = check["type"]
        if kind == "utf8_nonempty":
            result = bool(text.strip())
        elif kind == "json_object":
            try:
                _result_object(content)
            except ValueError:
                result = False
            else:
                result = True
        elif kind == "markdown_heading":
            result = bool(re.search(r"^#{1,6}\s+\S", text, re.M))
        elif kind == "contains":
            result = check["value"] in text
        elif kind == "bullet_count":
            result = len(re.findall(r"^\s*[-*+]\s+\S", text, re.M)) == check["value"]
        else:
            raise ValueError("Unknown acceptance check")
        verdicts.append({"id": check["id"], "type": kind, "status": "pass" if result else "fail"})
    return verdicts


def impact(previous, revised, receipts):
    """Invalidate changed branches and carry only exact unchanged verified outputs."""
    old = {job["id"]: job for job in previous["jobs"]}
    new = {job["id"]: job for job in revised["jobs"]}
    changed = {identity for identity in new if new[identity] != old.get(identity)}
    for job in revised["jobs"]:
        if changed.intersection(job["dependencies"]):
            changed.add(job["id"])
    preserved = sorted(identity for identity in new.keys() - changed if identity in receipts)
    return {"added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()),
            "changed": sorted(changed & old.keys()), "preserved": preserved}


def expand_proposal(plan, content):
    """Validate a provider's scoped requirements against the approved authored goal."""
    require(isinstance(content, bytes) and 0 < len(content) <= 32768, "Planning response exceeds its byte limit")
    candidate = _result_object(content)
    require(set(candidate) == {"jobs"} and isinstance(candidate["jobs"], list)
            and len(candidate["jobs"]) == len(plan["jobs"]), "Planning response must cover the exact jobs")
    entries = {}
    for row in candidate["jobs"]:
        require(isinstance(row, dict) and set(row) == {"id", "requirements"} and isinstance(row["id"], str)
                and row["id"] not in entries, "Invalid or repeated planning response job")
        entries[row["id"]] = row["requirements"]
    require(entries.keys() == {job["id"] for job in plan["jobs"]},
            "Planning response changed the approved job identities")
    result = json.loads(encode(plan))
    graph = result["graph"]
    for job in result["jobs"]:
        entries_for_job = entries[job["id"]]
        require(isinstance(entries_for_job, list) and 1 <= len(entries_for_job) <= 12,
                "Each job requires one to twelve source-grounded requirements")
        mapped = set()
        for item in entries_for_job:
            require(isinstance(item, dict) and set(item) == {"source", "statement", "check_ids"},
                    "Invalid planning requirement fields")
            source, statement, check_ids = item["source"], item["statement"], item["check_ids"]
            require(isinstance(source, str) and len(source.strip()) >= 3 and source in plan["goal"],
                    "Requirement source must quote the founder goal")
            require(isinstance(statement, str) and len(statement.encode("utf-8")) <= 800,
                    "Requirement statement exceeds its limit")
            _authored_requirements(statement)
            allowed = {check["id"] for check in job["checks"]}
            require(isinstance(check_ids, list) and check_ids and all(isinstance(value, str) for value in check_ids)
                    and len(set(check_ids)) == len(check_ids) and set(check_ids) <= allowed,
                    "Requirement must cite approved checks for its job")
            identity = key("requirement", [job["id"], source, statement, sorted(check_ids)])
            require(identity not in mapped, "Planning response duplicated a requirement")
            mapped.add(identity)
            graph["requirements"].append({"id": identity, "statement": statement,
                                          "source": [source], "artifact": job["artifact"]})
            controller = next(task for task in graph["tasks"] if task["id"] == job["verification_task"])
            for check_id in sorted(check_ids):
                link = key("trace-check", [identity, check_id])
                original = next(check for check in graph["acceptance"] if check["id"] == check_id)
                graph["acceptance"].append({"id": link, "requirement_id": identity,
                                            "statement": original["statement"], "check_id": check_id})
                controller["acceptance_ids"].append(link)
            job["requirement_ids"].append(identity)
    require(not validate(graph), "Provider proposal has invalid traceability")
    return result
