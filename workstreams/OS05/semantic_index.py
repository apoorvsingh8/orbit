"""Deterministic, local concept matching and import analysis."""

import ast
from collections import defaultdict
from pathlib import PurePosixPath
import re
import unicodedata


WORDS = re.compile(r"[^\W_]+", re.UNICODE)
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
STOP = frozenset("a an and are as at be by for from has how in is it of on or that the this to use was with".split())
CONCEPTS = {
    "access-control": "access authentication authenticate authorization authorise authorize permission grant privilege rbac acl",
    "asynchrony": "asynchronous async concurrency concurrent parallel worker thread",
    "budget": "allowance budget quota spend cost tokens capacity",
    "cancellation": "cancel abort stop interrupt terminate",
    "dependency": "dependency dependencies import downstream upstream prerequisite",
    "durability": "durable persistence persist checkpoint journal restart replay recover resume",
    "freshness": "freshness recent stale outdated expiry expire",
    "identity": "identity principal account agent session worker",
    "integrity": "integrity checksum digest hash signing tamper verify",
    "measurement": "timing latency throughput performance duration metrics",
    "ownership": "ownership claim lease assignment own reserve",
    "privacy": "privacy confidential sensitive redaction redact exposure disclosure",
    "quality": "quality test tests checks validation assertion verification evidence",
    "search": "retrieve retrieval search query index discover lookup",
    "shipping": "distribution archive zip export release package ship deploy",
    "isolation": "isolation isolated confinement sandbox containment worktree",
    "failure": "failure fault error broken crash exception",
    "compatibility": "compatibility portable portability migration upgrade platform",
}


def _stem(word):
    for suffix in ("ing", "ies", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def terms(text):
    normalized = unicodedata.normalize("NFKC", CAMEL.sub(" ", text))
    return {_stem(word) for word in WORDS.findall(normalized.casefold()) if word not in STOP}


CONCEPT_TERMS = {concept: terms(words) for concept, words in CONCEPTS.items()}


def concepts(tokens):
    return {concept for concept, words in CONCEPT_TERMS.items() if words & tokens}


def score(query, text):
    tokens = terms(text)
    literal = query & tokens
    related = concepts(query) & concepts(tokens)
    return 4 * len(literal) + 2 * len(related), sorted(related)


def excerpt(query, content):
    best = (0, 0, "")
    for number, line in enumerate(content.splitlines(), 1):
        value, _ = score(query, line)
        if value > best[0]:
            best = (value, number, line)
    _, line, text = best
    if not line:
        return 1, content.partition("\n")[0][:240]
    folded = text.casefold()
    offsets = [folded.index(term) for term in query if term in folded]
    start = max(0, min(offsets, default=0) - 60)
    return line, text[start:start + 240]


def _module(path):
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imports(path, content):
    module = _module(path)
    package = module.split(".") if module else []
    if package and PurePosixPath(path).stem != "__init__":
        package.pop()
    tree = ast.parse(content, filename=path)
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(item.name for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level > len(package):
                continue
            base = package[:len(package) - node.level + 1] if node.level else []
            if node.module:
                base.append(node.module)
            prefix = ".".join(base)
            names.add(prefix)
            names.update(".".join((*base, item.name)) for item in node.names if item.name != "*")
    return names


def impact(documents, selected):
    """Return reverse Python import dependencies among explicitly pinned files."""
    modules = defaultdict(set)
    for source_id, path, _ in documents:
        if path.endswith(".py"):
            modules[_module(path)].add(source_id)
    reverse = defaultdict(set)
    incomplete = []
    for source_id, path, content in documents:
        if not path.endswith(".py"):
            continue
        try:
            dependencies = _imports(path, content)
        except (SyntaxError, ValueError, RecursionError):
            incomplete.append(source_id)
            continue
        for dependency in dependencies:
            parts = dependency.split(".")
            while parts:
                candidates = modules.get(".".join(parts))
                if candidates:
                    if len(candidates) == 1:
                        target, = candidates
                        if target != source_id:
                            reverse[target].add(source_id)
                    else:
                        incomplete.append(source_id)
                    break
                parts.pop()
    seen = {selected}
    frontier = {selected}
    output = []
    distance = 0
    while frontier:
        distance += 1
        frontier = {neighbor for vertex in frontier for neighbor in reverse[vertex]} - seen
        output.extend({"id": source_id, "distance": distance} for source_id in sorted(frontier))
        seen.update(frontier)
    return {"dependents": output, "incomplete": sorted(set(incomplete))}
