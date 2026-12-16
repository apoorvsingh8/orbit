"""Install or upgrade the project-orchestrator skill without overwriting local edits."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile


SOURCE = Path(__file__).resolve().parent / "project-orchestrator"
LEDGER = ".project-orchestrator-install.json"
CHECKOUT = Path(__file__).resolve().parents[2]
CLAUDE_SKILL = ".claude/skills/project-orchestrator"
CLAUDE_FILES = (f"{CLAUDE_SKILL}/SKILL.md", f"{CLAUDE_SKILL}/PLAYBOOK.md", "CLAUDE.md")


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _destination(root: Path, relative: str) -> Path:
    current = root
    parts = Path(relative).parts
    for index, part in enumerate(parts):
        if current.exists():
            matches = sorted(p.name for p in current.iterdir() if p.name.casefold() == part.casefold())
            if matches and matches != [part]:
                raise ValueError(f"case collision at {current / part}")
        current = current / part
        try:
            metadata = current.lstat()
            mode = metadata.st_mode
            if getattr(metadata, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise ValueError(f"obstructed install path {current}")
        except FileNotFoundError:
            continue
        expected = stat.S_ISREG if index == len(parts) - 1 else stat.S_ISDIR
        if not expected(mode):
            raise ValueError(f"obstructed install path {current}")
    return current


def _publish(path: Path, content: bytes, expected: bytes | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, staged = tempfile.mkstemp(prefix=".skill-install-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
        if expected is None:
            os.link(staged, path)
        else:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
                raise ValueError(f"file changed during upgrade: {path}")
            os.replace(staged, path)
    finally:
        Path(staged).unlink(missing_ok=True)


def install_skill(skills_dir: str | Path, *, upgrade: bool = False) -> dict:
    """Install under an existing skills directory. Run one installer at a time."""
    parent = Path(skills_dir).expanduser().resolve(strict=True)
    if not parent.is_dir():
        raise ValueError("skill parent must be a directory")
    root = _destination(parent, "project-orchestrator/SKILL.md").parent
    if root.exists() and not upgrade:
        raise ValueError("skill directory already exists. Pass --upgrade after reviewing it")

    ledger = _destination(root, LEDGER)
    previous = ledger.read_bytes() if ledger.exists() else None
    installed = json.loads(previous) if previous is not None else {}
    if not isinstance(installed, dict) or not all(
        isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
        for value in installed.values()
    ):
        raise ValueError("invalid installation ledger")
    report = {"path": str(root), "created": [], "updated": [], "preserved": [], "unchanged": []}
    sources = sorted(SOURCE.rglob("*"))
    pending = []
    for source in sources:
        relative = source.relative_to(SOURCE)
        if not source.is_file() or source.suffix == ".pyc" or "__pycache__" in relative.parts:
            continue
        name = relative.as_posix()
        destination = _destination(root, name)
        incoming = source.read_bytes()
        local = destination.read_bytes() if destination.exists() else None
        if incoming == local:
            action = "unchanged"
        elif local is None:
            action = "created"
        elif installed.get(name) == _digest(local):
            action = "updated"
        else:
            report["preserved"].append(name)
            continue
        if action != "unchanged":
            pending.append((destination, incoming, local))
        report[action].append(name)
        installed[name] = _digest(incoming)

    for destination, content, local in pending:
        _publish(_destination(root, destination.relative_to(root).as_posix()), content, local)
    ledger_data = (json.dumps(installed, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if ledger_data != previous:
        _publish(ledger, ledger_data, previous)
    return report


def install_claude_project(root: str | Path, *, dry_run: bool = False) -> dict:
    """Install only project-local instructions and preserve existing authored files."""
    requested = Path(root).expanduser()
    if requested.is_symlink():
        raise ValueError("Claude project root cannot be a symlink")
    root = requested.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Claude project root must be an existing directory")
    home = Path.home().resolve()
    user_settings = [home / ".claude", home / ".codex", home / ".agents"]
    config_path = os.environ.get("CLAUDE_CONFIG_DIR")
    if config_path:
        user_settings.append(Path(config_path).expanduser().resolve())
    if root == home or any(root.is_relative_to(path.resolve()) for path in user_settings):
        raise ValueError("choose a workspace outside user-wide Claude, Codex, and agent settings")

    incoming = {name: (CHECKOUT / name).read_bytes() for name in CLAUDE_FILES}
    destinations = {name: _destination(root, name) for name in CLAUDE_FILES}
    contents = {
        name: path.read_bytes() if path.exists() else None for name, path in destinations.items()
    }
    entry = f"{CLAUDE_SKILL}/SKILL.md"
    skill_root = destinations[entry].parent
    foreign_skill = (
        contents[entry] != incoming[entry] and skill_root.is_dir()
        and (contents[entry] is not None or any(skill_root.iterdir()))
    )

    report = {"path": str(root), "dry_run": dry_run, "created": [], "planned": [],
              "preserved": [], "unchanged": [], "skipped": []}
    for name, local in contents.items():
        if local == incoming[name]:
            report["unchanged"].append(name)
        elif local is not None:
            report["preserved"].append(name)
        elif foreign_skill and name.startswith(f"{CLAUDE_SKILL}/"):
            report["skipped"].append(name)
        else:
            report["planned"].append(name)

    if not dry_run:
        for name in report["planned"]:
            _publish(_destination(root, name), incoming[name], None)
            report["created"].append(name)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    locations = parser.add_mutually_exclusive_group()
    locations.add_argument("--skills-dir", type=Path)
    locations.add_argument("--claude-project", type=Path, metavar="WORKSPACE")
    parser.add_argument("--upgrade", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="preview Claude project-local installation")
    args = parser.parse_args()
    if args.claude_project is not None and args.upgrade:
        parser.error("--upgrade applies to the managed Codex skill installation")
    if args.claude_project is None and args.dry_run:
        parser.error("--dry-run needs --claude-project")
    try:
        if args.claude_project is not None:
            report = install_claude_project(args.claude_project, dry_run=args.dry_run)
        else:
            skills_dir = args.skills_dir if args.skills_dir is not None else Path.home() / ".agents" / "skills"
            report = install_skill(skills_dir, upgrade=args.upgrade)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
