"""Private workspace recovery packages and no-clobber installation helpers."""

from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .portability import is_link
from .service_store import ServiceJournal
from .store import Store


MAX_BYTES = 64 * 1024 * 1024
STORAGE = ".project-os/"
SECRET = re.compile(r"(^|[._-])(env|secret[s]?|credential[s]?|token[s]?|id_rsa)([._-]|$)", re.I)
STATE = re.compile(
    r"events/[0-9]{12}\.json|(?:plan-settings|governance(?:\.source-[0-9a-f]{64})?)\.json|commands/[^/]+\.json|"
    r"templates/[a-z0-9][a-z0-9_-]{0,63}\.json|"
    r"service/(?:events/[0-9]{12}\.json|(?:missions|mission-policies|automation|parallel|planning(?:/history)?)/[^/]+\.json|"
    r"planning/[0-9a-f]{64}\.candidate|config\.json|(?:codex|claude)-review-[^/]+\.txt|mission-stage-[^/]+\.bin)"
)


def member(name):
    relative = PurePosixPath(name)
    if (not relative.parts or relative.is_absolute() or relative.as_posix() != name
            or ".." in relative.parts or "\\" in name or ":" in name
            or any(ord(char) < 32 for char in name)):
        raise ValueError("Unsafe archive path")
    for part in relative.parts:
        stem = part.split(".", 1)[0].upper()
        if (part.endswith((".", " ")) or any(char in part for char in '<>"|?*')
                or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]|CONIN\$|CONOUT\$", stem)):
            raise ValueError("Archive path is not portable")
    return relative


def approved_path(name):
    path = member(name)
    if name.startswith(STORAGE):
        suffix = name[len(STORAGE):]
        return bool(STATE.fullmatch(suffix)) and not SECRET.search(path.name)
    return all(not part.startswith(".") and not SECRET.search(part) for part in path.parts)


def checked_file(root, name):
    current = root
    for part in member(name).parts:
        current /= part
        if is_link(current):
            raise ValueError("Workspace snapshot paths cannot contain symlinks")
    if not stat.S_ISREG(current.lstat().st_mode):
        raise ValueError("Workspace snapshot expects regular files")
    return current


def snapshot(root):
    store = Store(root)
    store.prepare(creating=False)
    _, state = store.replay()
    names = {path.relative_to(root).as_posix() for path in store.events.glob("*.json")}
    service = root / ".project-os/service"
    if is_link(service):
        raise ValueError("Service storage cannot be a symlink")
    state_root = root / ".project-os"
    for folder in (service, service / "events", service / "missions", service / "mission-policies",
                   service / "automation", service / "parallel", service / "planning",
                   service / "planning/history", state_root, state_root / "commands", state_root / "templates"):
        if is_link(folder):
            raise ValueError("Service storage cannot be a symlink")
        if folder.is_dir():
            names.update(path.relative_to(root).as_posix() for path in folder.iterdir()
                         if approved_path(path.relative_to(root).as_posix()) and not path.is_dir())
    for task in state["tasks"].values():
        for evidence in task["evidence"]:
            name = evidence["path"]
            if approved_path(name) and (root / name).is_file():
                names.add(name)
    for name in sorted(names):
        if name.startswith(".project-os/service/planning/") and name.endswith(".json") and "/history/" not in name:
            plan = json.loads(checked_file(root, name).read_text(encoding="utf-8"))
            for receipt in plan.get("receipts", {}).values():
                artifact = receipt.get("path")
                if isinstance(artifact, str) and approved_path(artifact) and (root / artifact).is_file():
                    names.add(artifact)
    for name in ("AGENTS.md", "CONTEXT.md", "CLAUDE.md"):
        if (root / name).is_file():
            names.add(name)
    file_bytes = {}
    total = 0
    for name in sorted(names):
        path = checked_file(root, name)
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES - total + 1)
        total += len(data)
        if total > MAX_BYTES:
            raise ValueError("Recovery package exceeds the 64 MiB limit")
        file_bytes[name] = data
    return state["project"]["id"], file_bytes


def publish(path, data, *, mode=0o600):
    """Publish bytes exclusively, preserving an existing destination."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".lifecycle-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.chmod(mode)
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_zip(output, files):
    """Write a reproducible ZIP to a new path with no implicit replacement."""
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".bundle-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            with ZipFile(stream, "w", compression=ZIP_DEFLATED, compresslevel=9) as bundle:
                for name, data in sorted(files.items()):
                    member(name)
                    entry = ZipInfo(name)
                    entry.create_system = 3
                    entry.external_attr = (0o100000 | (0o755 if name in {"setup.py", "orbit", "project-os"} else 0o600)) << 16
                    entry.compress_type = ZIP_DEFLATED
                    bundle.writestr(entry, data, compresslevel=9)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            with temporary.open("rb") as content:
                digest = sha256()
                for chunk in iter(lambda: content.read(1024 * 1024), b""):
                    digest.update(chunk)
            os.link(temporary, output)
            return digest.hexdigest()
        finally:
            temporary.unlink(missing_ok=True)


def backup(root, output):
    with ServiceJournal(root).runner():
        project, files = snapshot(root)
        if (project, files) != snapshot(root):
            raise ValueError("Workspace changed during backup. Pause workspace writers and retry.")
    manifest = {"schema_version": 1, "project_id": project,
                "files": {name: sha256(data).hexdigest() for name, data in files.items()}}
    return write_zip(output, {**files, "snapshot.json": json.dumps(manifest, sort_keys=True).encode("utf-8")})


def restore(package, target):
    if is_link(package) or not package.is_file():
        raise ValueError("Recovery package must be a regular file")
    with ZipFile(package) as zipped:
        entries = zipped.infolist()
        if len(entries) > 8192 or sum(item.file_size for item in entries) > MAX_BYTES + 1024 * 1024:
            raise ValueError("Recovery package exceeds the size limit")
        normalized = set()
        for entry in entries:
            name = entry.filename
            key = name.casefold()
            if (key in normalized or (name != "snapshot.json" and not approved_path(name))
                    or stat.S_ISLNK(entry.external_attr >> 16) or entry.is_dir()):
                raise ValueError("Invalid recovery package member")
            normalized.add(key)
        manifest = json.loads(zipped.read("snapshot.json"))
        names = {item.filename for item in entries} - {"snapshot.json"}
        if (not isinstance(manifest, dict) or manifest.get("schema_version") != 1
                or not isinstance(manifest.get("files"), dict) or set(manifest["files"]) != names):
            raise ValueError("Invalid recovery manifest")
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".restore-") as directory:
            staged = Path(directory) / "workspace"
            staged.mkdir()
            for name in sorted(names):
                data = zipped.read(name)
                if sha256(data).hexdigest() != manifest["files"][name]:
                    raise ValueError("Recovery package file digest differs")
                path = staged / name
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    if hasattr(os, "fchmod"):
                        os.fchmod(stream.fileno(), 0o600)
                    stream.write(data)
            store = Store(staged)
            store.prepare(creating=False)
            _, state = store.replay()
            if state["project"]["id"] != manifest["project_id"]:
                raise ValueError("Recovered project ID differs")
            ServiceJournal(staged).replay()
            # Grants are bound to the source's absolute root. Retain that
            # history as inactive evidence and start with default authority.
            authority = staged / ".project-os/governance.json"
            if authority.exists():
                identity = sha256(authority.read_bytes()).hexdigest()
                source_authority = authority.with_name(f"governance.source-{identity}.json")
                if source_authority.exists() and source_authority.read_bytes() != authority.read_bytes():
                    raise ValueError("Recovered authority history differs")
                authority.replace(source_authority)
            if os.name == "nt":
                # Windows rename rejects an existing destination.
                staged.rename(target)
            else:
                target.mkdir(mode=0o700)
                try:
                    staged.rename(target)
                except OSError:
                    target.rmdir()
                    raise
    return manifest["project_id"]
