"""Install the self-contained toolkit and open its workspace dashboard."""

import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
from shutil import rmtree
import sys
from tempfile import NamedTemporaryFile, mkdtemp
import webbrowser

from .dashboard_launcher import dashboard


PLAN_IDS = {"codex", "claude", "local", "manual", "none"}
TOP_LEVEL = {"setup.py", "project-os", "START-HERE.md", "README.md", "AGENTS.md", "CLAUDE.md",
             "CONTEXT.md", "THIRD-PARTY-NOTICES.md", ".gitignore"}
WORKSTREAMS = {"OS02", "OS03", "OS04", "OS05", "OS06", "OS07"}


def bundle_path(value):
    """Select functional code and shipped documentation, excluding local state."""
    path = PurePosixPath(value)
    parts = path.parts
    if (path.is_absolute() or ".." in parts or "__pycache__" in parts
            or "HANDOFF" in path.name or path.suffix in {".pyc", ".plist", ".sqlite", ".sqlite3"}):
        return False
    if len(parts) == 1:
        return path.name in TOP_LEVEL
    if parts[0] == "project_os":
        return len(parts) == 2 and path.suffix == ".py"
    if parts[0] in {"docs", "examples"}:
        return (not any(part.startswith(".") for part in parts[1:])
                and not path.name.endswith((".local.json", ".local.yaml", ".local.yml"))
                and path.suffix in {".md", ".yml", ".json", ".py", ".csv", ".example"})
    if parts[:3] == (".claude", "skills", "project-orchestrator"):
        return len(parts) == 4 and path.suffix == ".md"
    if parts[:3] == ("workstreams", "OS01", "dashboard"):
        return len(parts) == 4 and path.suffix in {".css", ".html", ".js"}
    if parts[:3] == ("workstreams", "OS02", "project-orchestrator"):
        return path.suffix in {".py", ".md", ".yaml", ".txt"}
    return (len(parts) == 3 and parts[0] == "workstreams" and parts[1] in WORKSTREAMS
            and path.suffix == ".py" and not path.name.startswith("test_"))


def atomic_write(path, data, mode):
    with NamedTemporaryFile(dir=path.parent, prefix=".setup-", delete=False) as stream:
        temp = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def managed_directory(path):
    if path.is_symlink():
        raise ValueError(f"Setup state cannot be a symlink: {path}")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_dir():
        raise ValueError(f"Expected a directory: {path}")
    stat = path.stat()
    if stat.st_uid != os.getuid() or stat.st_mode & 0o022:
        raise ValueError(f"Setup state must be owned and writable only by this user: {path}")
    return path


@contextmanager
def installation_lock(install_dir):
    managed_directory(install_dir)
    marker = install_dir / "installation.json"
    if marker.is_symlink() or (not marker.exists()
                               and any(path.name != "setup.lock" for path in install_dir.iterdir())):
        raise ValueError("Choose an empty or existing Project OS installation directory")
    lock = install_dir / "setup.lock"
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def payload(source):
    selected = {}
    for prefix in ("project_os", "workstreams", "docs", "examples", ".claude"):
        for path in (source / prefix).rglob("*"):
            name = path.relative_to(source).as_posix()
            if bundle_path(name) and path.is_file():
                if path.is_symlink() or not path.resolve().is_relative_to(source):
                    raise ValueError(f"Invalid distribution path: {name}")
                selected[name] = path.read_bytes()
    for name in TOP_LEVEL:
        path = source / name
        if path.is_file():
            if path.is_symlink():
                raise ValueError(f"Invalid distribution path: {name}")
            selected[name] = path.read_bytes()
    required = {"setup.py", "project-os", "project_os/onboarding.py", "project_os/dashboard.py",
                "workstreams/OS01/dashboard/index.html"}
    if not required <= selected.keys():
        raise ValueError("The extracted Project OS distribution is incomplete")
    manifest = {name: sha256(data).hexdigest() for name, data in sorted(selected.items())}
    digest = sha256(json.dumps(manifest, sort_keys=True).encode("ascii")).hexdigest()
    return selected, digest


def install(source, install_dir):
    files, digest = payload(source)
    marker = install_dir / "installation.json"
    if marker.is_symlink():
        raise ValueError("The installation record cannot be a symlink")
    if marker.exists():
        if json.loads(marker.read_text(encoding="utf-8")) != {"schema_version": 1, "toolkit": "project-os"}:
            raise ValueError("The directory belongs to another installation")
    else:
        if any(path.name != "setup.lock" for path in install_dir.iterdir()):
            raise ValueError("Choose an empty or existing Project OS installation directory")
        atomic_write(marker, b'{"schema_version":1,"toolkit":"project-os"}\n', 0o600)
    releases = managed_directory(install_dir / "releases")
    target = releases / digest
    if target.is_symlink():
        raise ValueError("The installed release cannot be a symlink")
    if not target.exists():
        stage = Path(mkdtemp(prefix=".release-", dir=releases))
        try:
            for name, data in files.items():
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(0o755 if name in {"project-os", "setup.py"} else 0o644)
            stage.rename(target)
        finally:
            if stage.exists():
                rmtree(stage)
    elif not target.is_dir() or payload(target)[1] != digest:
        raise ValueError("The installed release has changed. Choose a new installation directory.")
    current_file = install_dir / "current"
    current = None
    if current_file.exists() and not current_file.is_symlink():
        current = current_file.read_text(encoding="utf-8").strip()
    atomic_write(install_dir / "setup.py", files["setup.py"], 0o700)
    launcher = b"""#!/usr/bin/env python3
import re
import runpy
import sys
from pathlib import Path

install = Path(__file__).resolve().parent
current = (install / "current").read_text(encoding="utf-8").strip()
if not re.fullmatch(r"[0-9a-f]{64}", current):
    raise SystemExit("Invalid Project OS installation record")
payload = (install / "releases" / current).resolve(strict=True)
if payload != install / "releases" / current:
    raise SystemExit("Invalid Project OS installation path")
sys.dont_write_bytecode = True
sys.path.insert(0, str(payload))
runpy.run_module("project_os", run_name="__main__", alter_sys=True)
"""
    atomic_write(install_dir / "project-os", launcher, 0o700)
    atomic_write(current_file, (digest + "\n").encode("ascii"), 0o600)
    return target, current != digest


def plan_ids(value):
    choices = [item.strip() for item in value.split(",")]
    if not choices or len(set(choices)) != len(choices) or not set(choices) <= PLAN_IDS:
        raise argparse.ArgumentTypeError("Use a comma-separated selection of codex, claude, local, manual, or none")
    if "none" in choices and len(choices) != 1:
        raise argparse.ArgumentTypeError("Choose none on its own")
    return choices


def port_number(value):
    number = int(value)
    if not 0 <= number <= 65535:
        raise argparse.ArgumentTypeError("Port must be from 0 to 65535")
    return number


def launcher_args(parser, default_install):
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--install-dir", type=Path, default=default_install)


def parse(argv, default_install):
    if argv and argv[0] == "plans":
        parser = argparse.ArgumentParser(prog="setup.py plans", description="Read the selected worker routes.")
        launcher_args(parser, default_install)
        return parser.parse_args(argv[1:], namespace=argparse.Namespace(action="plans"))
    if argv and argv[0] == "dashboard":
        parser = argparse.ArgumentParser(prog="setup.py dashboard", description="Manage the local dashboard.")
        parser.add_argument("action", choices=("open", "status", "stop"))
        launcher_args(parser, default_install)
        parser.add_argument("--port", type=port_number, default=8765)
        parser.add_argument("--no-browser", action="store_true")
        return parser.parse_args(argv[1:])
    parser = argparse.ArgumentParser(prog="setup.py", description=__doc__,
                                     epilog="Use 'setup.py dashboard --help' to reopen, check, or stop the dashboard.")
    launcher_args(parser, default_install)
    parser.add_argument("--project-id")
    parser.add_argument("--plans", type=plan_ids)
    parser.add_argument("--preferred-worker", choices=sorted(PLAN_IDS - {"none"}))
    parser.add_argument("--port", type=port_number, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    return parser.parse_args(argv)


def agent_plans(workspace, install_dir):
    from . import plan_settings

    settings = plan_settings.public(workspace)
    chosen = [plan for plan in settings["plans"] if plan != "none"]
    routes = {route["plan"]: route for route in settings["routes"]}
    primary = settings["preferred_worker"] or next(iter(chosen), None)
    reviewer = next((plan for plan in chosen if plan != primary and (
        plan == "manual" or any(worker["installation"] == "detected" for worker in routes[plan]["workers"])
    )), None)
    return {**settings, "launcher": str(install_dir / "project-os"),
            "handoff": {"primary": routes.get(primary), "reviewer": routes.get(reviewer),
                        "authorization": "separate_approval_required"}}


def main(*, source, default_install=None, argv=None):
    requested = sys.argv[1:] if argv is None else argv
    args = parse(requested, default_install or Path.home() / ".local" / "share" / "project-os")
    try:
        requested_workspace = args.workspace.expanduser()
        if requested_workspace.is_symlink():
            raise ValueError("The workspace directory cannot be a symlink")
        workspace = requested_workspace.resolve()
        chosen = args.install_dir.expanduser().absolute()
        if chosen.is_symlink():
            raise ValueError("The installation directory cannot be a symlink")
        install_dir = chosen.resolve()
        home = Path.home().resolve()
        global_settings = [home / item for item in (".codex", ".claude", ".agents")]
        global_settings.extend(Path(os.environ[name]).expanduser().resolve() for name in
                               ("CODEX_HOME", "CLAUDE_CONFIG_DIR") if os.environ.get(name))
        if (workspace == home or install_dir == home or any(
                item.is_relative_to(protected.resolve()) for item in (workspace, install_dir)
                for protected in global_settings)):
            raise ValueError("Choose paths outside user-wide agent settings and the home directory itself")
        if workspace.is_relative_to(install_dir) or install_dir.is_relative_to(workspace):
            raise ValueError("Choose separate, non-overlapping workspace and installation directories")
        if workspace == source or install_dir == source:
            raise ValueError("Use a workspace and installation directory separate from the extracted toolkit")
        if not hasattr(args, "action"):
            from . import onboard_workspace, plan_settings
            from .model import identifier

            if args.project_id is not None:
                identifier(args.project_id)
            if args.preferred_worker is not None:
                effective = args.plans
                if effective is None:
                    effective = (plan_settings.load(workspace)["plans"]
                                 if (workspace / ".project-os" / "events").is_dir() else ["none"])
                if args.preferred_worker not in effective:
                    raise ValueError("The preferred worker must be one of the selected plans")

        action = getattr(args, "action", None)
        if action == "plans":
            print(json.dumps(agent_plans(workspace, install_dir), indent=2, sort_keys=True))
            return 0
        if action in {"status", "stop"} and not install_dir.exists():
            print(json.dumps({"status": "stopped", "workspace": str(workspace)}, indent=2))
            return 0
        with installation_lock(install_dir):
            if hasattr(args, "action"):
                if args.action == "open" and not (install_dir / "current").is_file():
                    raise ValueError("Run Project OS setup for this workspace first")
                result = dashboard(install_dir, workspace, args.action, args.port)
            else:
                target, changed = install(source, install_dir)
                prepared = onboard_workspace.prepare_workspace(workspace, project_id=args.project_id, toolkit=target)
                existing = plan_settings.load(workspace)
                if args.plans is not None or args.preferred_worker is not None:
                    plans = args.plans if args.plans is not None else existing["plans"]
                    preferred = args.preferred_worker
                    plan_settings.save(workspace, plans=plans, preferred_worker=preferred)
                skills = onboard_workspace.install_project_skills(workspace, plans=plan_settings.load(workspace)["plans"],
                                                                  toolkit=target)
                settings = agent_plans(workspace, install_dir)
                result = {"install_dir": str(install_dir), "workspace": str(workspace),
                          "release": target.name, "installation_changed": changed, "project": prepared,
                          "settings": settings, "skills": skills, "dashboard": {"status": "not_started"}}
                if not args.no_launch:
                    result["dashboard"] = dashboard(install_dir, workspace, "open", args.port)
        opened = result.get("dashboard", result)
        if (not args.no_browser and getattr(args, "action", "open") == "open" and opened.get("url")):
            try:
                opened["browser_opened"] = bool(webbrowser.open(opened["url"]))
            except (OSError, webbrowser.Error):
                opened["browser_opened"] = False
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        print(f"project-os setup: {error}", file=sys.stderr)
        return 1
