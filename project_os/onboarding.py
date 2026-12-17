"""Install the self-contained toolkit and open its workspace dashboard."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
import re
from pathlib import Path, PurePosixPath
from shutil import rmtree
import sys
from tempfile import NamedTemporaryFile, mkdtemp
import webbrowser

from .portability import WINDOWS, display_command, file_lock, is_link, python_command



PLAN_IDS = {"codex", "claude", "local", "manual", "none"}
CLI = "orbit"
LEGACY_CLI = "project-os"
PYTHON_LAUNCHERS = {CLI, LEGACY_CLI}
TOP_LEVEL = {"setup.py", *PYTHON_LAUNCHERS, "orbit.cmd", "project-os.cmd", "START-HERE.md", "README.md", "AGENTS.md", "CLAUDE.md",
             "CONTEXT.md", "LICENSE", "THIRD-PARTY-NOTICES.md", ".gitignore"}
WORKSTREAMS = {"OS02", "OS03", "OS04", "OS05", "OS06", "OS07"}
OPERATOR_GUIDES = {
    "workstreams/OS02/CLAUDE-CODE.md",
    "workstreams/OS02/LIFECYCLE.md",
    "workstreams/OS02/PORTABILITY.md",
    "workstreams/OS05/INTELLIGENCE-v17.md",
    "workstreams/OS05/MEMORY-v1.md",
    "workstreams/OS06/CONTINUITY-v18.md",
    "workstreams/OS07/PORTFOLIO.md",
}
CHECKOUT_ONLY_GUIDES = {"docs/candidate-qa.md", "docs/live-worker-smoke.md", "docs/release-qa.md",
                        "docs/v17-acceptance.md", "docs/v17-coverage.md"}


def bundle_path(value):
    """Select functional code and shipped documentation, excluding local state."""
    path = PurePosixPath(value)
    parts = path.parts
    if (path.is_absolute() or set(parts) & {"..", "__pycache__", ".git", ".scratch", ".project-os"}
            or "HANDOFF" in path.name or path.suffix in {".pyc", ".plist", ".sqlite", ".sqlite3"}):
        return False
    if path.as_posix() in OPERATOR_GUIDES:
        return True
    if len(parts) == 1:
        return path.name in TOP_LEVEL
    if parts[0] == "project_os":
        return len(parts) == 2 and path.suffix == ".py"
    if parts[0] in {"docs", "examples"}:
        return (path.as_posix() not in CHECKOUT_ONLY_GUIDES
                and not any(part.startswith(".") for part in parts[1:])
                and not path.name.endswith((".local.json", ".local.yaml", ".local.yml"))
                and path.suffix in {".md", ".yml", ".json", ".py", ".csv", ".example"})
    if parts[:3] == (".claude", "skills", "project-orchestrator"):
        return len(parts) == 4 and path.suffix == ".md"
    if parts[:3] == ("workstreams", "OS01", "dashboard"):
        return len(parts) == 4 and (path.suffix in {".css", ".html", ".js", ".svg"}
                                    or path.name in {"inter-latin.woff2", "Inter-OFL.txt"})
    if parts[:3] == ("workstreams", "OS02", "project-orchestrator"):
        return path.suffix in {".py", ".md", ".yaml", ".txt"}
    return (len(parts) == 3 and parts[0] == "workstreams" and parts[1] in WORKSTREAMS
            and path.suffix == ".py" and not path.name.startswith("test_"))


def atomic_write(path, data, mode):
    with NamedTemporaryFile(dir=path.parent, prefix=".setup-", delete=False) as stream:
        temp = Path(stream.name)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def managed_directory(path):
    if is_link(path):
        raise ValueError(f"Setup state cannot be a symlink: {path}")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_dir():
        raise ValueError(f"Expected a directory: {path}")
    stat = path.stat()
    if hasattr(os, "getuid") and (stat.st_uid != os.getuid() or stat.st_mode & 0o022):
        raise ValueError(f"Setup state must be owned and writable only by this user: {path}")
    return path


@contextmanager
def installation_lock(install_dir):
    managed_directory(install_dir)
    marker = install_dir / "installation.json"
    if marker.is_symlink() or (not marker.exists()
                               and any(path.name != "setup.lock" for path in install_dir.iterdir())):
        raise ValueError("Choose an empty or existing Orbit installation directory")
    with file_lock(install_dir / "setup.lock"):
        yield


def payload_paths(source):
    flat = ("project_os", "workstreams/OS01/dashboard", ".claude/skills/project-orchestrator",
            *(f"workstreams/{name}" for name in sorted(WORKSTREAMS)))
    recursive = ("docs", "examples", "workstreams/OS02/project-orchestrator")
    for prefix in (*flat, *recursive):
        relative = Path(prefix)
        if any(is_link(source / part) for part in (*relative.parents, relative)):
            raise ValueError(f"Invalid distribution directory: {prefix}")
        directory = source / relative
        if not directory.is_dir():
            continue
        if prefix in flat:
            yield from directory.iterdir()
            continue
        for folder, directories, files in os.walk(directory):
            parent = Path(folder)
            directories[:] = [name for name in directories if name not in {"__pycache__", ".git", ".scratch", ".project-os"}
                              and (prefix not in {"docs", "examples"} or not name.startswith("."))
                              and not is_link(parent / name)]
            yield from (parent / name for name in files)
    yield from (source / name for name in TOP_LEVEL)


def payload(source):
    source = source.resolve(strict=True)
    selected = {}
    for path in payload_paths(source):
        name = path.relative_to(source).as_posix()
        if bundle_path(name):
            if is_link(path):
                raise ValueError(f"Invalid distribution path: {name}")
            if path.is_file():
                selected[name] = path.read_bytes()
    required = {"setup.py", "project-os", "project_os/onboarding.py", "project_os/dashboard.py",
                "workstreams/OS01/dashboard/index.html"}
    if not required <= selected.keys():
        raise ValueError("The extracted Orbit distribution is incomplete")
    return selected, payload_digest(selected)


def payload_digest(files):
    manifest = {name: sha256(data).hexdigest() for name, data in files.items()}
    return sha256(json.dumps(manifest, sort_keys=True).encode("ascii")).hexdigest()


def check_release(target, digest):
    if not target.is_dir() or target.resolve(strict=True) != target:
        raise ValueError("Release path is unsafe or missing")
    recorded, actual = payload(target)
    present = set()
    for path in target.rglob("*"):
        if path.is_symlink() or (not path.is_dir() and not path.is_file()):
            raise ValueError("Release contains an unsafe entry")
        if path.is_file():
            present.add(path.relative_to(target).as_posix())
    if actual != digest or present != recorded.keys():
        raise ValueError("Release contents differ from the recorded checksum")


def select_release(install_dir, digest):
    atomic_write(install_dir / "current", (digest + "\n").encode("ascii"), 0o600)


LEGACY_WRAPPER = b"""#!/usr/bin/env python3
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


ORBIT_WRAPPER = LEGACY_WRAPPER.replace(b"Project OS", b"Orbit")


def _launcher_matches(path, content):
    from .local_updates import regular

    try:
        return regular(path, len(content)) == content
    except (OSError, ValueError):
        return False


def _known_launcher(path, content):
    return (_launcher_matches(path, content)
            or (path.name == LEGACY_CLI and _launcher_matches(path, LEGACY_WRAPPER)))


def preferred_launcher(directory, *, durable=False):
    for name in (CLI, LEGACY_CLI):
        path = directory / name
        if ((not durable and not is_link(path) and path.is_file())
                or (durable and _known_launcher(path, ORBIT_WRAPPER))):
            return path
    raise ValueError("No safe Orbit or compatible launcher in the selected directory")


def launcher_files(install_dir, *, create=False):
    from .lifecycle_archive import publish

    wrappers = dict.fromkeys((CLI, LEGACY_CLI), ORBIT_WRAPPER)
    if WINDOWS:
        wrappers.update({name + ".cmd": f'@echo off\r\npython "%~dp0{name}" %*\r\n'.encode("ascii")
                         for name in PYTHON_LAUNCHERS})
    missing = []
    for name, content in wrappers.items():
        path = install_dir / name
        if is_link(path) or (path.exists() and not _known_launcher(path, content)):
            raise ValueError(f"The installation contains an unrelated or unsafe launcher: {name}")
        if not path.exists():
            missing.append((path, content))
    if create:
        for path, content in missing:
            # Create exclusively so a concurrent unrelated file cannot be overwritten.
            publish(path, content, mode=0o700)


def install(source, install_dir, *, select=True):
    install_dir = install_dir.resolve(strict=True)
    files, digest = payload(source)
    marker = install_dir / "installation.json"
    if is_link(marker):
        raise ValueError("The installation record cannot be a symlink")
    if marker.exists():
        if json.loads(marker.read_text(encoding="utf-8")) != {"schema_version": 1, "toolkit": "project-os"}:
            raise ValueError("The directory belongs to another installation")
    else:
        if any(path.name != "setup.lock" for path in install_dir.iterdir()):
            raise ValueError("Choose an empty or existing Orbit installation directory")
        atomic_write(marker, b'{"schema_version":1,"toolkit":"project-os"}\n', 0o600)
    if select:
        launcher_files(install_dir)
    releases = managed_directory(install_dir / "releases")
    target = releases / digest
    if is_link(target):
        raise ValueError("The installed release cannot be a symlink")
    if not target.exists():
        stage = Path(mkdtemp(prefix=".release-", dir=releases))
        try:
            for name, data in files.items():
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(0o755 if name in PYTHON_LAUNCHERS or name == "setup.py" else 0o644)
            check_release(stage, digest)
            stage.rename(target)
        finally:
            if stage.exists():
                rmtree(stage)
    else:
        check_release(target, digest)
    current_file = install_dir / "current"
    current = None
    if is_link(current_file):
        raise ValueError("Unsafe current release pointer")
    if current_file.exists():
        current = current_file.read_text(encoding="utf-8").strip()
    if not select:
        return target, current != digest
    launcher_files(install_dir, create=True)
    atomic_write(install_dir / "setup.py", files["setup.py"], 0o700)
    select_release(install_dir, digest)
    return target, current != digest


def verify_release(install_dir, release=None):
    install_dir = install_dir.resolve(strict=True)
    marker = install_dir / "installation.json"
    pointer = install_dir / "current"
    if any(is_link(path) or not path.is_file() for path in (marker, pointer)):
        raise ValueError("Missing or unsafe installation record")
    if json.loads(marker.read_text(encoding="utf-8")) != {"schema_version": 1, "toolkit": "project-os"}:
        raise ValueError("The directory belongs to another installation")
    chosen = pointer.read_text(encoding="ascii").strip() if release is None else release
    if not isinstance(chosen, str) or not re.fullmatch(r"[0-9a-f]{64}", chosen):
        raise ValueError("Expected an exact release SHA-256")
    target = install_dir / "releases" / chosen
    check_release(target, chosen)
    return chosen


def installation_action(install_dir, action, release=None):
    if action == "verify":
        return {"release": verify_release(install_dir, release), "status": "verified"}
    with installation_lock(install_dir):
        from .local_updates import cancel_auto

        selected = verify_release(install_dir, release)
        pointer = install_dir / "current"
        previous = pointer.read_text(encoding="ascii").strip()
        cancel_auto(install_dir)
        if selected != previous:
            select_release(install_dir, selected)
        return {"release": selected, "previous": previous, "status": "selected",
                "running_processes": "unchanged"}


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
    if argv and argv[0] == "installation":
        parser = argparse.ArgumentParser(prog="setup.py installation", description="Verify or select an installed release.")
        parser.add_argument("action", choices=("verify", "rollback", "source", "check", "update", "auto"))
        parser.add_argument("--release")
        source = parser.add_mutually_exclusive_group()
        source.add_argument("--directory", type=Path)
        source.add_argument("--disable", action="store_true")
        source.add_argument("--archive", type=Path, help="Install one explicitly reviewed local ZIP")
        parser.add_argument("--sha256")
        parser.add_argument("--install-dir", type=Path, default=default_install)
        args = parser.parse_args(argv[1:])
        if args.action == "rollback" and args.release is None:
            parser.error("rollback requires --release SHA256")
        if args.action == "source" and args.directory is None and not args.disable:
            parser.error("source requires --directory PATH or --disable")
        if args.action == "update" and args.sha256 is None:
            parser.error("update requires the reviewed --sha256")
        if (args.directory is not None and args.action != "source"
                or args.archive is not None and args.action != "update"
                or args.disable and (args.action not in {"source", "auto"} or args.sha256 is not None)
                or args.sha256 is not None and args.action not in {"update", "auto"}
                or args.release is not None and args.action not in {"verify", "rollback"}):
            parser.error("This option does not apply to the selected installation command")
        return args
    if argv and argv[0] == "plans":
        parser = argparse.ArgumentParser(prog="setup.py plans", description="Read the selected worker routes.")
        launcher_args(parser, default_install)
        return parser.parse_args(argv[1:], namespace=argparse.Namespace(action="plans"))
    if argv and argv[0] == "dashboard":
        parser = argparse.ArgumentParser(prog="setup.py dashboard", description="Manage the local dashboard.")
        parser.add_argument("action", choices=("open", "status", "stop", "foreground"))
        launcher_args(parser, default_install)
        parser.add_argument("--port", type=port_number, default=8765)
        parser.add_argument("--no-browser", action="store_true")
        parser.add_argument("--guided", action="store_true", help="Open the project setup guide")
        args = parser.parse_args(argv[1:])
        if args.guided and args.action not in {"open", "foreground"}:
            parser.error("--guided applies to dashboard open or foreground")
        return args
    parser = argparse.ArgumentParser(prog="setup.py", description=__doc__,
                                     epilog="Use 'setup.py dashboard --help' to reopen, check, or stop the dashboard.")
    launcher_args(parser, default_install)
    parser.add_argument("--project-id")
    from .lifecycle_templates import BUILT_INS

    parser.add_argument("--template", choices=tuple(BUILT_INS), help="Seed an optional built-in project brief")
    parser.add_argument("--plans", type=plan_ids)
    discovery = parser.add_mutually_exclusive_group()
    discovery.add_argument("--discover", dest="standalone", action="store_false", default=None, help="Rejoin automatic discovery")
    discovery.add_argument("--standalone", action="store_true", default=None, help="Keep this workspace out of automatic discovery")
    discovery.add_argument("--project-hub", type=Path, help="Also list this project in an existing workspace")
    parser.add_argument("--team-route", action="append", default=[], metavar="[ROLE@]PLAN=MODEL",
                        help="Repeat for each base plan and optional role override, e.g. build@codex=MODEL")
    parser.add_argument("--team-turns", type=int)
    parser.add_argument("--claude-credits-off", action="store_true")
    parser.add_argument("--preferred-worker", choices=sorted(PLAN_IDS - {"none"}))
    parser.add_argument("--port", type=port_number, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    parser.add_argument("--guided", action="store_true", help="Open the project setup guide")
    return parser.parse_args(argv)


def reject_nested_workspace(workspace, install_dir):
    """Refuse to create a project inside, or around, another Orbit project.

    Takes resolved paths, so symlinked ancestors are judged by their real location. Reads only.
    """
    for parent in workspace.parents:
        marker = parent / ".project-os"
        if marker.is_symlink() or marker.exists():
            owner = f"the existing Orbit workspace {parent}"
            break
    else:
        owner = None
        catalog = install_dir / "workspace-catalog.json"
        if catalog.is_file() and not is_link(catalog):
            from workstreams.OS03.project_registry import _load_records

            for row in _load_records(catalog).values():
                root = Path(row["root"]).resolve()
                if root != workspace and (workspace.is_relative_to(root) or root.is_relative_to(workspace)):
                    owner = f"the registered project {row['id']!r} at {root}"
                    break
    if owner:
        raise ValueError(
            f"{workspace} overlaps {owner}. Orbit projects must be independent sibling folders. "
            "Choose a separate folder outside it, or pass --standalone to intentionally keep this "
            "nested project out of automatic discovery.")


def agent_plans(workspace, install_dir):
    from . import plan_settings

    from . import team_policy
    permission = team_policy.status(workspace)
    settings = plan_settings.public(workspace)
    chosen = [plan for plan in settings["plans"] if plan != "none"]
    routes = {route["plan"]: route for route in settings["routes"]}
    primary = settings["preferred_worker"] or next(iter(chosen), None)
    reviewer = next((plan for plan in chosen if plan != primary and (
        plan == "manual" or any(worker["installation"] == "detected" for worker in routes[plan]["workers"])
    )), None)
    return {**settings, "team": permission, "launcher": str(preferred_launcher(install_dir, durable=True)),
            "handoff": {"primary": routes.get(primary), "reviewer": routes.get(reviewer),
                        "authorization": "automatic_team" if permission["enabled"] else "separate_approval_required"}}


def dashboard(install_dir, workspace, action, port):
    if os.name != "posix":
        raise ValueError("Background dashboard management requires macOS or Linux. Run the foreground dashboard.")
    from .dashboard_launcher import dashboard as supervise_dashboard

    return supervise_dashboard(install_dir, workspace, action, port)


def _foreground_help(install_dir, workspace, port):
    argv = python_command(install_dir / "setup.py", "dashboard", "foreground", "--workspace",
                          workspace, "--port", str(port))
    return {"status": "foreground_required", "command": display_command(argv)}


def open_dashboard(install_dir, workspace, port, automatic):
    if WINDOWS:
        return _foreground_help(install_dir, workspace, port)
    try:
        return dashboard(install_dir, workspace, "open", port)
    except (OSError, ValueError, RuntimeError):
        if automatic["status"] != "selected":
            raise
        from .local_updates import cancel_auto

        previous = verify_release(install_dir, automatic["previous"])
        cancel_auto(install_dir)
        select_release(install_dir, previous)
        automatic.update(status="rolled_back", rejected_release=automatic["release"], release=previous,
                         reason="dashboard_start_failed")
        return dashboard(install_dir, workspace, "open", port)


def main(*, source, default_install=None, argv=None):
    from . import local_updates

    requested = sys.argv[1:] if argv is None else argv
    home_install = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
                    if WINDOWS else Path.home() / ".local" / "share")
    args = parse(requested, default_install or home_install / "project-os")
    try:
        if not hasattr(args, "workspace"):
            chosen = args.install_dir.expanduser()
            if is_link(chosen) or not chosen.is_dir():
                raise ValueError("Choose an existing installation directory")
            installed = chosen.resolve(strict=True)
            if args.action == "check":
                verify_release(installed)
                result = local_updates.check(installed, strict=True)
            elif args.action == "update":
                result = local_updates.install(installed, args.sha256, archive=args.archive)
            elif args.action == "auto":
                result = local_updates.automatic(installed, args.sha256, disable=args.disable)
            elif args.action == "source":
                with installation_lock(installed):
                    verify_release(installed)
                    record = installed / local_updates.SOURCE_FILE
                    if is_link(record) or (record.exists() and not record.is_file()):
                        raise ValueError("Unsafe local update source record")
                    if args.disable:
                        local_updates.cancel_auto(installed)
                        record.unlink(missing_ok=True)
                        result = {"status": "disabled"}
                    else:
                        directory = args.directory.expanduser()
                        if is_link(directory):
                            raise ValueError("The update source directory cannot be a symlink")
                        directory = directory.resolve(strict=True)
                        local_updates.manifest(directory)
                        if local_updates.source_record(installed) != str(directory):
                            local_updates.cancel_auto(installed)
                        atomic_write(record, json.dumps({"schema_version": 1, "directory": str(directory)})
                                     .encode("utf-8"), 0o600)
                        result = {"status": "configured"}
            else:
                result = installation_action(installed, args.action, args.release)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        requested_workspace = args.workspace.expanduser()
        if is_link(requested_workspace):
            raise ValueError("The workspace directory cannot be a symlink")
        workspace = requested_workspace.resolve()
        chosen = args.install_dir.expanduser().absolute()
        if is_link(chosen):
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

            from . import team_policy
            if (not args.standalone and not args.project_hub
                    and not (workspace / ".project-os").exists() and not is_link(workspace / ".project-os")):
                reject_nested_workspace(workspace, install_dir)
            if args.project_hub:
                from workstreams.OS03.project_registry import ProjectRegistry
                from .store import Store
                hub = args.project_hub.expanduser().resolve(strict=True)
                if hub.is_relative_to(workspace) or workspace.is_relative_to(hub):
                    raise ValueError("Choose separate project folders")
                host = Store(hub).replay()[1]["project"]
                if not host:
                    raise ValueError("Choose an initialized project as the hub")
                registry = ProjectRegistry(hub)
                key = args.project_id or onboard_workspace.default_project_id(workspace)
                if (workspace / ".project-os/events").is_dir():
                    current_project = Store(workspace).replay()[1]["project"]
                    if current_project:
                        key = current_project["id"]
                if key == host["id"]:
                    raise ValueError("Choose a project ID distinct from the hub")
                for item in registry.list():
                    if item["id"] == key and registry.select(key) != workspace:
                        raise ValueError("A different project already uses this ID")
            if args.team_route:
                if args.team_turns is None or not 1 <= args.team_turns <= 10000:
                    raise ValueError("Specify the agreed --team-turns budget (1–10000)")
                routes = team_policy.parse_routes(args.team_route, args.plans or plan_settings.load(workspace)["plans"],
                                                  args.claude_credits_off)
            elif args.team_turns is not None or args.claude_credits_off:
                raise ValueError("Select --team-route for automatic workers")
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
        if action == "foreground":
            verify_release(install_dir)
            from .dashboard import serve

            if args.guided:
                from .onboarding_guide import HREF

                def announce(url):
                    print(json.dumps({"onboarding_url": url + "/" + HREF}), flush=True)
            else:
                announce = None
            serve(workspace, args.port, settings_writes=True, on_ready=announce)
            return 0
        if action == "plans":
            print(json.dumps(agent_plans(workspace, install_dir), indent=2, sort_keys=True))
            return 0
        if action in {"status", "stop"} and not install_dir.exists():
            print(json.dumps({"status": "stopped", "workspace": str(workspace)}, indent=2))
            return 0
        auto = {"status": "disabled"}
        with installation_lock(install_dir):
            if hasattr(args, "action"):
                if args.action == "open" and not (install_dir / "current").is_file():
                    raise ValueError("Run Orbit setup for this workspace first")
                if args.action == "open" and (install_dir / local_updates.AUTO_FILE).exists():
                    from .plan_settings import load

                    load(workspace)
                    auto = local_updates.apply_automatic_locked(install_dir, verify_release(install_dir))
                if WINDOWS and args.action != "open":
                    raise ValueError("Manage a Windows foreground dashboard from its terminal")
                if args.action == "open":
                    result = open_dashboard(install_dir, workspace, args.port, auto)
                else:
                    result = dashboard(install_dir, workspace, args.action, args.port)
            else:
                pointer = install_dir / "current"
                if pointer.exists() or is_link(pointer):
                    current = verify_release(install_dir)
                    target = install_dir / "releases" / current
                    changed = False
                else:
                    target, changed = install(source, install_dir)
                    current = target.name
                prepared = onboard_workspace.prepare_workspace(workspace, project_id=args.project_id, toolkit=target)
                existing = plan_settings.load(workspace)
                if args.plans is not None or args.preferred_worker is not None:
                    plans = args.plans if args.plans is not None else existing["plans"]
                    preferred = args.preferred_worker
                    plan_settings.save(workspace, plans=plans, preferred_worker=preferred)
                auto = local_updates.apply_automatic_locked(install_dir, current)
                if auto["status"] == "selected":
                    target = install_dir / "releases" / auto["release"]
                    changed = True
                skills = onboard_workspace.install_project_skills(workspace, plans=plan_settings.load(workspace)["plans"],
                                                                  toolkit=target)
                if args.team_route:
                    team_policy.authorize(workspace, routes, args.team_turns)
                settings = agent_plans(workspace, install_dir)
                result = {"install_dir": str(install_dir), "workspace": str(workspace),
                          "release": target.name, "installation_changed": changed, "project": prepared,
                          "settings": settings, "skills": skills, "dashboard": {"status": "not_started"}}
                from .lifecycle import FIRST_WORKFLOW, handle as lifecycle

                if args.project_hub:
                    key = prepared["project_id"]
                    if key == host["id"]:
                        raise ValueError("Choose a project ID distinct from the hub")
                    if any(r["id"] == key for r in registry.list(explicit_only=True)):
                        if registry.select(key) != workspace:
                            raise ValueError("A different project already uses this ID")
                    else:
                        registry.enroll(key, workspace)
                    result["project_hub"] = {"host": host["id"], "project": key}
                if args.template is not None:
                    result["template"] = lifecycle(workspace, "lifecycle.templates.apply", {"template": args.template})
                from workstreams.OS03.project_registry import record_setup
                result["discovery"] = record_setup(install_dir, workspace, prepared["project_id"],
                                                   standalone=args.standalone)
                result["first_workflow"] = dict(FIRST_WORKFLOW)
                if not args.no_launch:
                    result["dashboard"] = open_dashboard(install_dir, workspace, args.port, auto)
                    if auto["status"] == "rolled_back":
                        result.update(release=auto["release"], installation_changed=False)
        if action in {None, "open", "status"}:
            result["update"] = local_updates.check(install_dir)
        if action in {None, "open"}:
            result["automatic_update"] = auto
        opened = result.get("dashboard", result)
        if action in {None, "open"}:
            from .onboarding_guide import HREF, status as guide_status

            release = result.get("release") or verify_release(install_dir)
            deployed = install_dir / "releases" / release / "project_os" / "onboarding_guide.py"
            if deployed.is_file():
                guide = guide_status(workspace)
                result["onboarding"] = {key: guide[key] for key in ("project_id", "step", "status", "recommended")}
                result["onboarding"]["href"] = HREF
                if opened.get("url"):
                    result["onboarding"]["url"] = opened["url"].rstrip("/") + "/" + HREF
            else:
                result["onboarding"] = {"status": "unavailable_for_installed_release"}
        if (not args.no_browser and getattr(args, "action", "open") == "open" and opened.get("url")):
            try:
                guided_url = result.get("onboarding", {}).get("url") if args.guided else None
                opened["browser_opened"] = bool(webbrowser.open(guided_url or opened["url"]))
            except (OSError, webbrowser.Error):
                opened["browser_opened"] = False
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        print(f"orbit setup: {error}", file=sys.stderr)
        return 1


def handle(root, action, payload):
    """Expose workspace lifecycle actions from the installed command router."""
    from .lifecycle import handle as lifecycle_handle

    return lifecycle_handle(root, action, payload)
