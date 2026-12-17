"""Advisory project intake with opt-in, replayable pathway decisions."""

import re

from .model import identifier, require
from .portability import is_link
from .store import Store


PATHWAYS = {
    "ideate": ("Ideate", "Clarify the problem, compare ideas, and capture the decisions still open."),
    "research": ("Research", "Define the research questions, collect evidence, and summarize findings and gaps."),
    "write-requirements": ("Write Requirements", "Draft scoped requirements and testable acceptance criteria."),
    "implement-existing-requirements": (
        "Implement Existing Requirements",
        "Map the requirements to scoped implementation work and verification evidence.",
    ),
    "build-new": ("Build New", "Agree the smallest useful deliverable, its scope, and its acceptance checks."),
    "improve-existing": (
        "Improve Existing", "Capture the current behavior, scope the change, and define a regression check.",
    ),
    "test-qa": ("Test/QA", "Identify the candidate and expected behavior, then record checks and findings."),
    "diagnose-repair": (
        "Diagnose/Repair", "Capture the symptom, reproduce it, and document evidence for a scoped repair.",
    ),
}

CHECKS = {
    "ideate": "Check that each option addresses the stated problem and constraints.",
    "research": "Check findings against the research questions and cite the supporting evidence.",
    "write-requirements": "Review scope, acceptance criteria, and unresolved decisions with the owner.",
    "implement-existing-requirements": "Confirm the applicable requirements revision and authorized scope.",
    "build-new": "Confirm the target, authorized scope, and prototype or delivery acceptance criteria.",
    "improve-existing": "Confirm the baseline and allowed behavior change before modifying it.",
    "test-qa": "Check results against the exact candidate and acceptance criteria.",
    "diagnose-repair": "Verify the reproduction and confirm repair authority before making changes.",
}

FRAME = "stages/01_frame/CONTEXT.md"
DELIVER = "stages/02_deliver/CONTEXT.md"
VERIFY = "stages/03_verify/CONTEXT.md"
STAGES = {
    "implement-existing-requirements": (FRAME, DELIVER, VERIFY),
    "build-new": (FRAME, DELIVER, VERIFY),
    "improve-existing": (FRAME, DELIVER, VERIFY),
    "test-qa": (FRAME, VERIFY),
    "diagnose-repair": (FRAME, DELIVER, VERIFY),
}
REQUIREMENTS = (
    "PRD.md", "REQUIREMENTS.md", "SPEC.md", "prd.md", "requirements.md", "spec.md",
    "docs/PRD.md", "docs/requirements.md", "docs/spec.md", "stages/01_frame/output/plan.md",
)
IMPLEMENTATION = (
    "src", "app", "lib", "tests", "Sources", "package.json", "pyproject.toml",
    "Cargo.toml", "go.mod", "Makefile",
)
PREFIX = re.compile(
    r"^(?:please\s+|let(?:'|’)s\s+|can you\s+|could you\s+|help me\s+|i (?:want|need) (?:you )?to\s+)+"
)
INTENTS = (
    (r"(?:ideate|brainstorm|explore ideas)\b", "ideate"),
    (r"(?:research|compare|evaluate options|investigate options|survey)\b", "research"),
    (r"(?:write|draft|define|document|specify|update)\b[^.!?\n]*\b(?:requirements|specification|spec|prd|acceptance criteria)\b",
     "write-requirements"),
    (r"(?:test|qa|verify|validate|run qa|review acceptance)\b", "test-qa"),
    (r"(?:run|execute)\s+(?:the\s+)?"
     r"(?:(?:regression|unit|integration|smoke|acceptance|end-to-end|e2e|browser|device)\s+)*"
     r"(?:tests?|test suite|checks?)\b", "test-qa"),
    (r"(?:debug|diagnose|fix|repair|troubleshoot|reproduce|investigate|find why|find out why)\b", "diagnose-repair"),
    (r"(?:improve|refactor|enhance|optimi[sz]e|extend|modify|change|update)\b", "improve-existing"),
    (r"(?:implement|build|create|start)\s+(?:a\s+)?(?:new|greenfield)\b", "build-new"),
    (r"(?:implement|build|deliver)\s+(?:the\s+)?(?:(?:existing|accepted|approved)\s+)?"
     r"(?:requirements|specification|spec|prd|accepted plan)\b(?=$|[.!?]|\s+(?:for|in|on|using|with)\b)", "implement-existing-requirements"),
    (r"(?:implement|build|deliver)\s+(?:the|our|existing|accepted|approved)\s+"
     r"[^.!?\n]*?\b(?:requirements|specification|spec|prd)\b(?=$|[.!?,]|\s+(?:for|in|on|using|with)\b)",
     "implement-existing-requirements"),
    (r"(?:implement|build|deliver)\b[^.!?\n]*\b(?:from|per|according to|against)\s+"
     r"(?:the\s+)?(?:(?:existing|accepted|approved)\s+)?(?:requirements|specification|spec|prd)\b",
     "implement-existing-requirements"),
)


def local_path(store, path, *, file_only=False):
    target = store.workspace_path(path)
    require(target != store.root, "Evidence must name a specific workspace path")
    exists = target.is_file() if file_only else target.is_file() or target.is_dir()
    return target.relative_to(store.root).as_posix() if exists else None


def evidence(store, paths, defaults, *, file_only=False):
    require(isinstance(paths, list) and len(paths) <= 16, "Provide up to 16 evidence paths")
    found = []
    for path in paths:
        require(isinstance(path, str) and len(path) <= 512, "Invalid evidence path")
        resolved = local_path(store, path, file_only=file_only)
        require(resolved is not None, f"Evidence is unavailable: {path}")
        found.append(resolved)
    if not paths:
        for path in defaults:
            if is_link(store.root / path):
                continue
            try:
                resolved = local_path(store, path, file_only=file_only)
            except ValueError:
                continue
            if resolved is not None:
                found.append(resolved)
    return list(dict.fromkeys(found))


def infer(goal, supplied_requirements, implementation):
    action = PREFIX.sub("", goal.lower())
    for pattern, pathway in INTENTS:
        if re.match(pattern, action):
            return pathway, "The requested outcome identifies this pathway."
    if re.match(r"(?:implement|build|create|add|ship)\b", action):
        if supplied_requirements and action.startswith(("implement", "build", "ship")):
            return "implement-existing-requirements", "The delivery request includes specific requirements files."
        if implementation:
            return "improve-existing", "The goal calls for a change and there is evidence of an existing project."
        if action.startswith(("build", "create")):
            return "build-new", "The goal calls for a build and no implementation markers were found."
    return None, "The goal does not identify a single pathway."


def selection(store, payload):
    required = {"goal"}
    optional = {"pathway", "conversation", "requirements", "implementation"}
    require(required <= payload.keys() <= required | optional, "Expected a goal and optional pathway evidence")
    goal = payload["goal"]
    require(isinstance(goal, str) and 0 < len(goal.strip()) <= 4000, "Provide a goal of up to 4000 characters")
    goal = goal.strip()
    conversation = payload.get("conversation")
    if "conversation" in payload:
        identifier(conversation)
    explicit = payload.get("pathway")
    if "pathway" in payload:
        require(isinstance(explicit, str) and explicit in PATHWAYS, "Unknown pathway")
    requirements = evidence(store, payload.get("requirements", []), REQUIREMENTS, file_only=True)
    implementation = evidence(store, payload.get("implementation", []), IMPLEMENTATION)
    if explicit:
        pathway, reason = explicit, "The explicit pathway choice takes precedence."
    else:
        pathway, reason = infer(goal, payload.get("requirements"), implementation)
    name, deliverable = PATHWAYS.get(pathway, (None, None))
    status, question = "selected", None
    if pathway is None:
        status = "needs-clarification"
        question = "What outcome should the coordinator deliver first?"
    elif pathway == "implement-existing-requirements" and not requirements:
        status = "needs-input"
        deliverable = "Identify the requirements and confirm the applicable revision."
        question = "Which requirements should guide the implementation? Provide the workspace-relative file."
    return {
        "schema_version": 1, "conversation": conversation, "pathway": pathway, "status": status,
        "label": name, "source": "explicit" if explicit else "inferred" if pathway else "undetermined",
        "reason": reason, "requirements": requirements, "implementation": implementation,
        "next_deliverable": deliverable, "next_check": CHECKS.get(pathway), "question": question,
        "stage_contracts": evidence(store, [], STAGES.get(pathway, (FRAME,)), file_only=True),
    }


def current(state, conversation=None):
    routes = state.get("pathways", {})
    if conversation is not None:
        return routes.get("conversations", {}).get(conversation)
    return routes.get("latest")


def apply_record(state, event):
    route = event["data"]
    require(type(route.get("schema_version")) is int and route["schema_version"] == 1,
            "Unsupported project pathway record")
    require(route.get("pathway") in PATHWAYS, "Invalid recorded pathway")
    conversation = route.get("conversation")
    if conversation is not None:
        identifier(conversation)
    routes = state.setdefault("pathways", {"conversations": {}})
    saved = {**route, "sequence": event["sequence"], "recorded_at": event["at"]}
    routes["latest"] = saved
    if conversation is not None:
        routes["conversations"][conversation] = saved


def read_state(store):
    if not store.directory.exists() and not is_link(store.directory):
        return {"project": None}
    # Unmanaged folders can contain setup files. Only replay an event store.
    if not store.events.exists() and not is_link(store.events):
        require(not is_link(store.directory), "Project storage cannot be a symlink")
        return {"project": None}
    store.prepare(creating=False)
    return store.replay()[1]


def handle(root, action, payload):
    store = Store(root)
    if action == "pathways.show":
        require(payload.keys() <= {"conversation"}, "Expected an optional conversation identifier")
        conversation = payload.get("conversation")
        if "conversation" in payload:
            identifier(conversation)
        state = read_state(store)
        project = state["project"]
        return {"schema_version": 1, "project": project["id"] if project else None,
                "conversation": conversation, "route": current(state, conversation)}
    require(action in {"pathways.preview", "pathways.record"}, "Unknown pathway action")
    route = selection(store, payload)
    state = read_state(store)
    project = state["project"]
    if action == "pathways.record":
        require(project is not None, "Use init or adopt before recording a pathway")
        if route["pathway"] is not None:
            def mutation(locked_state):
                previous = current(locked_state, route["conversation"])
                return "project.pathway.recorded", {
                    **route, "previous_sequence": previous["sequence"] if previous else None,
                }

            state, _ = store.transact(mutation)
            route = current(state, route["conversation"])
    return {"schema_version": 1, "project": project["id"] if project else None,
            "route": route, "recorded": "sequence" in route}


def arguments(commands):
    actions = commands.add_parser("pathway", help="Choose and resume a project pathway").add_subparsers(
        dest="action", required=True
    )
    for action in ("preview", "record", "show"):
        command = actions.add_parser(action)
        command.add_argument("--project", help="Select an enrolled project by ID")
        command.add_argument("--conversation", help="Use a stable conversation identifier")
        if action != "show":
            command.add_argument("goal")
            command.add_argument("--pathway", choices=tuple(PATHWAYS), help="Use the explicitly chosen pathway")
            command.add_argument("--requirements", action="append", help="Workspace-relative requirements file")
            command.add_argument("--implementation", action="append", help="Workspace-relative implementation path")


def manage(root, args):
    if args.project is not None:
        from .projects import ProjectRegistry

        root = ProjectRegistry(root).select(args.project)
    keys = ("conversation",) if args.action == "show" else (
        "goal", "pathway", "conversation", "requirements", "implementation"
    )
    payload = {key: getattr(args, key) for key in keys if getattr(args, key) is not None}
    return handle(root, f"pathways.{args.action}", payload)
