"""Install and inspect the portable Project OS workspace scaffold."""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import stat
import tempfile
from pathlib import Path, PurePosixPath


TEMPLATE = Path(__file__).resolve().parent / "templates" / "workspace"
STAGE_ID = re.compile(r"[0-9]{2}_[a-z0-9]+(?:-[a-z0-9]+)*")
ARTIFACT = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\.md")
LINK = re.compile(r"\[[^\]\n]+\]\(([^()\s]+)\)")


class ScaffoldError(ValueError):
    """A workspace path or contract cannot be used."""


def _root(path: str | Path, *, must_exist: bool) -> Path:
    candidate = Path(path)
    if candidate.is_symlink():
        raise ScaffoldError("workspace root is a symlink")
    root = candidate.resolve()
    if root.exists() and not root.is_dir():
        raise ScaffoldError("workspace root must be a directory")
    if must_exist and not root.is_dir():
        raise ScaffoldError("workspace directory does not exist")
    if not root.exists() and not root.parent.is_dir():
        raise ScaffoldError("workspace parent directory does not exist")
    return root


def _locate(root: Path, relative: str) -> Path | None:
    """Find a regular file, checking spelling and type of every existing component."""
    current = root
    parts = PurePosixPath(relative).parts
    for index, part in enumerate(parts):
        if not current.exists():
            return None
        matches = sorted(entry.name for entry in current.iterdir()
                         if entry.name.casefold() == part.casefold())
        if not matches:
            return None
        if matches != [part]:
            raise ScaffoldError(f"case collision for {part}: {', '.join(matches)}")
        current = current / part
        metadata = current.lstat()
        mode = metadata.st_mode
        if getattr(metadata, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise ScaffoldError(f"obstructed path at {current.relative_to(root).as_posix()}")
        expected = stat.S_ISREG if index == len(parts) - 1 else stat.S_ISDIR
        if not expected(mode):
            raise ScaffoldError(f"obstructed path at {current.relative_to(root).as_posix()}")
    return current


def _template_files() -> list[Path]:
    files = sorted(path for path in TEMPLATE.rglob("*") if path.is_file())
    if not files:
        raise ScaffoldError("bundled workspace templates are missing")
    return files


def _install_file(root: Path, relative: str, content: bytes) -> None:
    destination = root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Publish complete bytes exclusively. A retry can reuse files already installed.
    descriptor, name = tempfile.mkstemp(prefix=".scaffold-", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "wb") as staged:
            staged.write(content)
        os.link(name, destination)
    finally:
        os.unlink(name)


def _setup(path: str | Path, *, adopting: bool, dry_run: bool) -> dict:
    root = _root(path, must_exist=adopting)
    report = {
        "mode": "adopt" if adopting else "init",
        "dry_run": dry_run,
        "ok": False,
        "created": [],
        "planned": [],
        "unchanged": [],
        "collisions": [],
    }
    pending = {}
    for source in _template_files():
        relative = source.relative_to(TEMPLATE).as_posix()
        content = source.read_bytes()
        try:
            existing = _locate(root, relative)
            if existing is None:
                pending[relative] = content
            elif existing.read_bytes() == content:
                report["unchanged"].append(relative)
            else:
                report["collisions"].append({
                    "path": relative, "reason": "existing file differs", "blocking": not adopting,
                })
        except (ScaffoldError, OSError) as exc:
            report["collisions"].append({"path": relative, "reason": str(exc), "blocking": True})

    if any(item["blocking"] for item in report["collisions"]):
        return report

    report["planned"] = list(pending)
    if not dry_run:
        for relative, content in pending.items():
            try:
                if _locate(root, relative) is not None:
                    raise ScaffoldError("destination appeared after preflight")
                _install_file(root, relative, content)
                report["created"].append(relative)
            except (ScaffoldError, OSError) as exc:
                report["collisions"].append({"path": relative, "reason": str(exc), "blocking": True})
                return report
    report["ok"] = True
    return report


def init_workspace(path: str | Path, *, dry_run: bool = False) -> dict:
    """Install the scaffold, aborting on any differing managed file."""
    return _setup(path, adopting=False, dry_run=dry_run)


def adopt_workspace(path: str | Path, *, dry_run: bool = False) -> dict:
    """Install missing scaffold files and report preserved regular-file collisions."""
    return _setup(path, adopting=True, dry_run=dry_run)


def _relative(source: str, target: str) -> str:
    if not target or "\\" in target:
        raise ScaffoldError(f"invalid path in {source}")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), target))
    if resolved in (".", "..") or resolved.startswith(("/", "../")):
        raise ScaffoldError(f"path leaves workspace in {source}: {target}")
    return resolved


def _read(root: Path, path: str) -> str:
    existing = _locate(root, path)
    if existing is None:
        raise ScaffoldError(f"missing {path}")
    return existing.read_text(encoding="utf-8")


def _links(source: str, document: str) -> set[str]:
    targets = set()
    for target in LINK.findall(document):
        if target.startswith("#") or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target):
            continue
        targets.add(_relative(source, target.split("#", 1)[0]))
    return targets


def _manifest(root: Path) -> list[dict]:
    manifest = json.loads(_read(root, "_shared/stages.yaml"))
    if not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int:
        raise ScaffoldError("invalid stage manifest")
    stages = manifest.get("stages")
    if manifest["schema_version"] != 1 or not isinstance(stages, list) or not stages:
        raise ScaffoldError("expected a v1 manifest with at least one stage")
    prior_number = -1
    for stage in stages:
        if not isinstance(stage, dict):
            raise ScaffoldError("invalid stage record")
        stage_id, inputs, artifact = (stage.get(key) for key in ("id", "inputs", "output"))
        if not isinstance(stage_id, str) or not STAGE_ID.fullmatch(stage_id):
            raise ScaffoldError(f"invalid stage ID: {stage_id!r}")
        number = int(stage_id[:2])
        if number <= prior_number:
            raise ScaffoldError("stage numbers must be unique and ascending")
        if not isinstance(artifact, str) or not ARTIFACT.fullmatch(artifact) or artifact == "check.md":
            raise ScaffoldError(f"invalid output for {stage_id}")
        if not isinstance(inputs, list) or not all(isinstance(path, str) for path in inputs):
            raise ScaffoldError(f"invalid inputs for {stage_id}")
        prior_number = number
    return stages


def _check_text(root: Path, path: str) -> str:
    found = _locate(root, path)
    return found.read_text(encoding="utf-8").strip() if found else ""


def walk_workspace(path: str | Path) -> dict:
    """Check template routing and report the first stage whose recorded gate is held."""
    root = _root(path, must_exist=True)
    report = {"ok": False, "errors": [], "next_stage": None, "stages": []}
    try:
        stages = _manifest(root)
        entry, index = "AGENTS.md", "CONTEXT.md"
        routes = {entry: {index}, index: {"_shared/stages.yaml"}}
        for stage in stages:
            contract = f"stages/{stage['id']}/CONTEXT.md"
            routes[index].add(contract)
            routes[contract] = {"_shared/checks.md"}
        for source, required in routes.items():
            document = _read(root, source)
            targets = _links(source, document)
            for missing in sorted(required - targets):
                report["errors"].append(f"{source} needs a link to {missing}")
            for target in sorted(targets):
                # Adopted entry files may also link to existing directories.
                destination = root / target
                if not destination.resolve().is_relative_to(root) or not destination.exists():
                    report["errors"].append(f"broken local link in {source}: {target}")

        for stage in stages:
            stage_id = stage["id"]
            contract = f"stages/{stage_id}/CONTEXT.md"
            document = _read(root, contract)
            for section in ("Inputs", "Process", "Outputs", "Check"):
                if f"## {section}" not in document.splitlines():
                    report["errors"].append(f"{contract} needs a {section} section")
            output = f"output/{stage['output']}"
            check = "output/check.md"
            for name in [*stage["inputs"], output, check]:
                if f"`{name}`" not in document:
                    report["errors"].append(f"{contract} needs a path for {name}")

            inputs = [_relative(contract, name) for name in stage["inputs"]]
            missing_inputs = [name for name in inputs if not _check_text(root, name)]
            artifact = _relative(contract, output)
            check_path = _relative(contract, check)
            verdict = _check_text(root, check_path).partition("\n")[0]
            if report["next_stage"] is not None:
                status = "blocked_by_prior_stage"
            elif verdict.startswith("fail: ") and verdict[6:].strip():
                status = "failed"
            elif missing_inputs:
                status = "waiting_for_inputs"
            elif not _check_text(root, artifact):
                status = "waiting_for_output"
            elif verdict != "pass":
                status = "waiting_for_check"
            else:
                status = "passed"
            if status != "passed" and report["next_stage"] is None:
                report["next_stage"] = stage_id
            report["stages"].append({
                "id": stage_id, "status": status, "missing_inputs": missing_inputs,
                "output": artifact, "check": check_path,
            })
    except (ScaffoldError, OSError, ValueError) as exc:
        report["errors"].append(str(exc))
    report["ok"] = not report["errors"]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("init", "adopt", "walk"):
        definition = commands.add_parser(command)
        definition.add_argument("workspace", type=Path)
        if command != "walk":
            definition.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "walk":
            report = walk_workspace(args.workspace)
        else:
            setup = init_workspace if args.command == "init" else adopt_workspace
            report = setup(args.workspace, dry_run=args.dry_run)
    except (ScaffoldError, OSError) as exc:
        report = {"ok": False, "errors": [str(exc)]}
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
