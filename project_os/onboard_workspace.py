"""Prepare one workspace and its selected project-local host skills."""

from __future__ import annotations

from collections.abc import Iterable
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import tempfile

from .model import identifier
from .onboarding import preferred_launcher
from .portability import WINDOWS, is_link, python_command


TOOLKIT = Path(__file__).resolve().parents[1]
INSTALLER = Path("workstreams/OS02/install_skill.py")
CODEX_SKILL = Path(".agents/skills/project-orchestrator")
CODEX_SKILL_LEDGER = ".project-orchestrator-install.json"
ROUTING = "PROJECT-OS.md"
PLAN_IDS = frozenset({"codex", "claude", "local", "manual", "none"})


class WorkspaceSetupError(ValueError):
    """Workspace setup could not safely proceed."""


def _selection(root: str | Path, toolkit: str | Path | None) -> tuple[Path, Path]:
    requested = Path(root).expanduser()
    if is_link(requested):
        raise WorkspaceSetupError("the workspace root cannot be a symlink")
    workspace = requested.resolve()
    installed = Path(toolkit or TOOLKIT).expanduser().resolve(strict=True)
    if any(ord(character) < 32 or ord(character) == 127 for character in str(workspace) + str(installed)):
        raise WorkspaceSetupError("workspace and toolkit paths cannot contain control characters")
    try:
        preferred_launcher(installed)
    except ValueError as error:
        raise WorkspaceSetupError(str(error)) from None
    if workspace.is_relative_to(installed) or installed.is_relative_to(workspace):
        raise WorkspaceSetupError("keep the workspace separate from the toolkit installation")

    home = Path.home().resolve()
    settings = [home / name for name in (".agents", ".claude", ".codex")]
    settings.extend(Path(os.environ[name]).expanduser() for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")
                    if os.environ.get(name))
    if workspace == home or any(workspace.is_relative_to(path.resolve()) for path in settings):
        raise WorkspaceSetupError("choose a project folder outside the home root and user-wide agent settings")
    if workspace.exists() and not workspace.is_dir():
        raise WorkspaceSetupError("the workspace must be a directory")
    return workspace, installed


def _directory(root: Path, relative: Path) -> Path:
    """Preflight the managed directory chain without following managed symlinks."""
    current = root
    for part in relative.parts:
        if current.is_dir():
            matches = sorted(item.name for item in current.iterdir() if item.name.casefold() == part.casefold())
            if matches and matches != [part]:
                raise WorkspaceSetupError(f"case collision for {current / part}: {', '.join(matches)}")
        current /= part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(mode) or is_link(current):
            raise WorkspaceSetupError(f"obstructed workspace directory: {current}")
    return current


def _json_command(script: Path, *args: str) -> dict:
    try:
        completed = subprocess.run(python_command(script, *args), cwd=script.parent,
                                   capture_output=True, text=True, encoding="utf-8", timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise WorkspaceSetupError(f"{script.name} did not finish within 60 seconds. Rerun setup to resume.") from exc
    if completed.returncode:
        raise WorkspaceSetupError(completed.stderr.strip() or f"{script.name} exited {completed.returncode}")
    try:
        result = json.loads(completed.stdout)
    except ValueError as exc:
        raise WorkspaceSetupError(f"{script.name} did not return valid JSON") from exc
    if not isinstance(result, dict):
        raise WorkspaceSetupError(f"{script.name} did not return a JSON object")
    return result


def _durable_launcher(installed: Path) -> Path:
    """Use the stable wrapper when the caller passed its active release payload."""
    local = preferred_launcher(installed)
    if installed.parent.name != "releases" or not re.fullmatch(r"[0-9a-f]{64}", installed.name):
        return local
    base = installed.parent.parent
    record = base / "installation.json"
    pointer = base / "current"
    if any(is_link(path) or not path.is_file() for path in (record, pointer)):
        return local
    if (json.loads(record.read_text(encoding="utf-8")) == {"schema_version": 1, "toolkit": "project-os"}
            and pointer.read_text(encoding="utf-8").strip() == installed.name):
        try:
            return preferred_launcher(base, durable=True)
        except ValueError:
            pass
    return local


def _routing(workspace: Path, launcher: Path) -> dict[str, str]:
    path = workspace / ROUTING
    matches = sorted(item.name for item in workspace.iterdir() if item.name.casefold() == ROUTING.casefold())
    if matches and matches != [ROUTING]:
        return {"path": str(path), "status": "preserved", "reason": "case collision"}

    setup = launcher.with_name("setup.py")
    plan_command = ""
    if setup.is_file() and not setup.is_symlink() and launcher.parent.joinpath("current").is_file():
        plan_command = (
            f'python3 -B {shlex.quote(str(setup))} plans --workspace "$project_os_workspace" '
            f'--install-dir {shlex.quote(str(launcher.parent))}\n'
        )

    content = f"""# Orbit by Keel Labs routing

Use the installed toolkit and this workspace. Read `AGENTS.md` and `CONTEXT.md` when present.

```sh
project_os_cli={shlex.quote(str(launcher))}
project_os_workspace={shlex.quote(str(workspace))}
"$project_os_cli" --root "$project_os_workspace" resume
"$project_os_cli" --root "$project_os_workspace" monitor
{plan_command}```

Before proposing a worker, check the saved plans with the setup command above when available.
The underlying preferences live in `.project-os/plan-settings.json`.
The `plans` list records the selected host plans and `preferred_worker` is an optional selected
plan ID. If the file or selection is absent, use the dashboard and workspace commands for monitoring.

For Codex, use the project-local skill in `.agents/skills/project-orchestrator/`. If using the
skill's Python launcher, set `PROJECT_OS_CLI="$project_os_cli"` for that command. For Claude
Code, use the project-local `/project-orchestrator` skill and set `PROJECT_OS="$project_os_cli"`
when following its playbook. For local or manual work, use the same launcher and explicit
workspace root. If a selected host is unavailable, review another selected plan with the operator
before changing routes. For mixed plans, use the preferred plan only as a recommendation.

For multi-part requests use the project-orchestrator skill before assigning tasks. Check
`monitor` for independent tasks, launch approved work with `team` and follow the session IDs
in the dashboard under Sessions. Keep the coordinator in the original conversation.

Use the installed launcher with `--root PROJECT`. Stage up to 64 tasks per `backlog plan` batch
and 500 total. Use `backlog status` to inspect and `backlog start` to queue authorized work.
Both accept `--milestone M1`. `backlog pause` and `backlog resume` affect the whole project queue.
Treat worker returns as candidates. Get the active claim from `monitor` or from `assign TASK AGENT`
for ready unassigned work. Have authorized workers integrate, test and record
`evidence TASK RELATIVE_PATH --claim CLAIM`. Accept evidence before `complete TASK --claim CLAIM`.
Verify completion with `monitor`. For Kanban, replace the verified workspace dashboard URL's
fragment with `#tasks/board` and check the project ID and cards before sharing.

Plan settings do not grant account access, choose a model, approve work, or enable execution.
Confirm the exact provider, model, scope, and approval through the normal Orbit workflow
before starting a worker. Use monitor mode when no worker route has been agreed.
""".encode("utf-8")
    if WINDOWS:
        # Generated routing remains Markdown. Use the installed Python
        # launcher and a PowerShell block instead of POSIX variable syntax.
        def quote(value):
            return "'" + str(value).replace("'", "''") + "'"

        commands = [
            f'python {quote(launcher)} --root {quote(workspace)} resume',
            f'python {quote(launcher)} --root {quote(workspace)} monitor',
        ]
        if plan_command:
            commands.append(f'python {quote(setup)} plans --workspace {quote(workspace)} '
                            f'--install-dir {quote(launcher.parent)}')
        current = content.decode("utf-8")
        current = current.replace('PROJECT_OS_CLI="$project_os_cli"', 'PROJECT_OS_CLI to the installed launcher')
        current = current.replace('PROJECT_OS="$project_os_cli"', 'PROJECT_OS to the installed launcher')
        fence = chr(96) * 3
        start = current.index(fence + "sh")
        end = current.index(fence, start + len(fence))
        content = (current[:start] + fence + "powershell\n" + "\n".join(commands) + "\n"
                   + current[end:]).encode("utf-8")

    if not os.path.lexists(path):
        with tempfile.NamedTemporaryFile(dir=workspace, prefix=".setup-routing-", delete=False) as staged:
            temporary = Path(staged.name)
            try:
                staged.write(content)
                staged.flush()
                staged.close()
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    pass
                else:
                    return {"path": str(path), "status": "created"}
            finally:
                temporary.unlink(missing_ok=True)
    mode = path.lstat().st_mode
    if not is_link(path) and stat.S_ISREG(mode) and path.read_bytes() == content:
        return {"path": str(path), "status": "present"}
    return {"path": str(path), "status": "preserved", "reason": "existing routing file"}


def default_project_id(workspace):
    return re.sub(r"[^a-z0-9_.-]+", "-", workspace.name.lower()).strip("._-")[:80] or "project"


def prepare_workspace(root: str | Path, *, project_id: str | None = None,
                      toolkit: str | Path | None = None) -> dict:
    """Create, adopt, or reopen a workspace through the installed toolkit launcher."""
    workspace, installed = _selection(root, toolkit)
    if project_id is not None:
        identifier(project_id)

    events = _directory(workspace, Path(".project-os/events"))
    launcher = _durable_launcher(installed)
    collisions = []
    if events.is_dir() and any(events.glob("*.json")):
        state = _json_command(launcher, "--root", str(workspace), "resume")
        existing_id = (state.get("project") or {}).get("id")
        if not isinstance(existing_id, str):
            raise WorkspaceSetupError("the existing ledger has no project ID")
        if project_id is not None and project_id != existing_id:
            raise WorkspaceSetupError(f"workspace already belongs to project {existing_id!r}")
        project_id = existing_id
        mode = "existing"
    else:
        if project_id is None:
            project_id = default_project_id(workspace)
        mode = "adopt" if workspace.is_dir() and any(workspace.iterdir()) else "init"
        event = _json_command(launcher, "--root", str(workspace), mode, project_id, "--scaffold")
        data = event.get("data") or {}
        if event.get("kind") != "project.created" or data.get("id") != project_id:
            raise WorkspaceSetupError("the launcher did not confirm project creation")
        collisions = data.get("scaffold", {}).get("collisions", [])

    return {"workspace": str(workspace), "project_id": project_id, "mode": mode,
            "collisions": collisions, "launcher": str(launcher),
            "agent_routing": _routing(workspace, launcher)}


def _codex(installed: Path, workspace: Path) -> dict:
    skill = _directory(workspace, CODEX_SKILL)
    entry = skill / "SKILL.md"
    if skill.is_dir() and any(skill.iterdir()):
        if is_link(entry) or (entry.exists() and not entry.is_file()):
            raise WorkspaceSetupError(f"obstructed skill entry: {entry}")
        ledger = skill / CODEX_SKILL_LEDGER
        if is_link(ledger) or (ledger.exists() and not ledger.is_file()):
            raise WorkspaceSetupError(f"obstructed skill installation ledger: {ledger}")
        if not ledger.is_file():
            source = installed / "workstreams/OS02/project-orchestrator/SKILL.md"
            matching = entry.is_file() and entry.read_bytes() == source.read_bytes()
            return {"status": "present" if matching else "preserved", "path": str(skill),
                    "instruction": "Open the workspace in Codex and use its project-local skill. Review any existing skill before merging changes."}

    skill.parent.mkdir(parents=True, exist_ok=True)
    result = _json_command(installed / INSTALLER, "--skills-dir", str(skill.parent),
                           *(["--upgrade"] if skill.is_dir() else []))
    status = "preserved" if result["preserved"] else (
        "installed" if result["created"] or result["updated"] else "present"
    )
    return {"status": status, **result,
            "instruction": "Open this workspace in a new Codex session and use $project-orchestrator."}


def _claude(installed: Path, workspace: Path) -> dict:
    result = _json_command(installed / INSTALLER, "--claude-project", str(workspace), "--upgrade")
    if result.get("preserved") or result.get("skipped"):
        status = "preserved"
    else:
        status = "installed" if result.get("created") or result.get("updated") else "present"
    return {**result, "status": status,
            "instruction": "Open this workspace in a new Claude Code session and use /project-orchestrator."}


def install_project_skills(root: str | Path, *, plans: Iterable[str],
                           toolkit: str | Path | None = None) -> dict:
    """Install selected host templates, leaving existing and user-wide files alone."""
    workspace, installed = _selection(root, toolkit)
    selected = tuple(dict.fromkeys(plans))
    if any(plan not in PLAN_IDS for plan in selected) or ("none" in selected and len(selected) != 1):
        raise WorkspaceSetupError("select Codex, Claude, local, or manual plans, or select none alone")
    if not workspace.is_dir():
        raise WorkspaceSetupError("prepare the workspace before installing project skills")

    manual = {
        "local": "Use the installed launcher with this workspace. Ollama and LM Studio selection is advisory until reviewed in the normal approval flow.",
        "manual": "Give your agent the workspace's AGENTS.md and CONTEXT.md and the reported installed launcher, or manage the workspace directly through the local dashboard.",
        "none": "Use the local dashboard and installed launcher to manage the workspace.",
    }
    outcomes = {}
    for plan in selected:
        try:
            if plan == "codex":
                outcomes[plan] = _codex(installed, workspace)
            elif plan == "claude":
                outcomes[plan] = _claude(installed, workspace)
            else:
                outcomes[plan] = {"status": "instructions", "instruction": manual[plan]}
        except (OSError, WorkspaceSetupError) as exc:
            outcomes[plan] = {"status": "blocked", "reason": str(exc)}
    return outcomes
