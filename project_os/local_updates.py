"""Read an opt-in local release channel and stage verified updates."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from unicodedata import normalize
from zipfile import BadZipFile, ZipFile


from .portability import is_link


MAX_ARCHIVE = 64 * 1024 * 1024
SOURCE_FILE = "update-source.json"
AUTO_FILE = "update-auto.json"


def sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def regular(path, maximum):
    if is_link(path) or not path.is_file():
        raise ValueError(f"Missing or unsafe {path.name}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"Missing or unsafe {path.name}")
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError(f"{path.name} exceeds the size limit")
    return data


def source_record(install_dir):
    path = install_dir / SOURCE_FILE
    if not path.exists() and not is_link(path):
        return None
    record = json.loads(regular(path, 8192))
    if (not isinstance(record, dict) or set(record) != {"schema_version", "directory"}
            or type(record["schema_version"]) is not int or record["schema_version"] != 1 or not isinstance(record["directory"], str)
            or not Path(record["directory"]).is_absolute()):
        raise ValueError("Invalid local update source record")
    return record["directory"]


def manifest(directory):
    source = Path(directory)
    if source.resolve(strict=True) != source or not source.is_dir():
        raise ValueError("Local update source is no longer an ordinary directory")
    record = json.loads(regular(source / "release.json", 8192))
    if (not isinstance(record, dict)
            or set(record) != {"schema_version", "archive", "sha256", "release"}
            or type(record["schema_version"]) is not int or record["schema_version"] != 1 or not sha(record["sha256"]) or not sha(record["release"])
            or not isinstance(record["archive"], str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,110}\.zip", record["archive"])):
        raise ValueError("Invalid local release manifest")
    archive = source / record["archive"]
    if is_link(archive) or not archive.is_file():
        raise ValueError("Local release archive is unavailable")
    return record, archive


def check(install_dir, *, strict=False):
    try:
        directory = source_record(install_dir)
        if directory is None:
            return {"status": "disabled"}
        record, archive = manifest(directory)
        if sha256(regular(archive, MAX_ARCHIVE)).hexdigest() != record["sha256"]:
            raise ValueError("Archive checksum differs from the release manifest")
        current = regular(install_dir / "current", 256).decode("ascii").strip()
        return {"status": "current" if current == record["release"] else "available",
                "release": record["release"], "sha256": record["sha256"], "archive": record["archive"]}
    except (OSError, ValueError):
        if strict:
            raise
        return {"status": "unavailable"}


def auto_record(install_dir):
    path = install_dir / AUTO_FILE
    if not path.exists() and not is_link(path):
        return None
    record = json.loads(regular(path, 4096))
    if (not isinstance(record, dict) or set(record) != {"schema_version", "base", "sha256"}
            or type(record["schema_version"]) is not int or record["schema_version"] != 1
            or not sha(record["base"]) or not sha(record["sha256"])):
        raise ValueError("Invalid automatic update approval")
    return record


def cancel_auto(install_dir):
    (install_dir / AUTO_FILE).unlink(missing_ok=True)


def automatic(install_dir, expected=None, *, disable=False):
    """Configure or read a one-release pin through the local installation CLI."""
    from . import onboarding

    with onboarding.installation_lock(install_dir):
        if disable:
            cancel_auto(install_dir)
            return {"status": "disabled"}
        current = onboarding.verify_release(install_dir)
        if expected is None:
            approval = auto_record(install_dir)
            if approval is None:
                return {"status": "disabled"}
            return {"status": "armed" if approval["base"] == current else "inactive", **approval}
        if not sha(expected) or source_record(install_dir) is None:
            raise ValueError("Automatic updates require a local source and an approved archive SHA-256")
        if is_link(install_dir / AUTO_FILE):
            raise ValueError("Unsafe automatic update approval path")
        approval = {"schema_version": 1, "base": current, "sha256": expected}
        onboarding.atomic_write(install_dir / AUTO_FILE, json.dumps(approval).encode("utf-8"), 0o600)
        return {"status": "armed", **approval}


def apply_automatic_locked(install_dir, current):
    """Select the pinned candidate when it arrives. Caller holds installation_lock."""
    try:
        approval = auto_record(install_dir)
        if approval is None:
            return {"status": "disabled"}
        if approval["base"] != current:
            return {"status": "inactive"}
        directory = source_record(install_dir)
        if directory is None:
            return {"status": "held", "reason": "source_unavailable"}
        record, archive = manifest(directory)
        if record["sha256"] != approval["sha256"]:
            return {"status": "waiting"}
        if record["release"] == current:
            if sha256(regular(archive, MAX_ARCHIVE)).hexdigest() != approval["sha256"]:
                raise ValueError("Current release archive is invalid")
            return {"status": "current", "release": current}
        return _install_locked(install_dir, current, approval["sha256"], archive, record["release"])
    except (OSError, ValueError, RuntimeError):
        return {"status": "held", "reason": "verification_failed"}


def _install_locked(install_dir, previous, expected, archive, expected_release=None):
    from . import onboarding
    from .lifecycle_archive import member

    data = regular(archive, MAX_ARCHIVE)
    if sha256(data).hexdigest() != expected:
        raise ValueError("Archive differs from the explicitly approved SHA-256")
    onboarding.launcher_files(install_dir)
    with TemporaryDirectory(prefix=".update-", dir=install_dir) as directory:
        candidate = Path(directory).resolve()
        try:
            with ZipFile(BytesIO(data)) as bundle:
                entries = bundle.infolist()
                if len(entries) > 8192 or sum(entry.file_size for entry in entries) > MAX_ARCHIVE:
                    raise ValueError("Update archive exceeds extraction limits")
                seen = set()
                for entry in entries:
                    name = entry.filename
                    path = member(name)
                    key = normalize("NFC", name).casefold()
                    mode = stat.S_IFMT(entry.external_attr >> 16)
                    if (key in seen or entry.is_dir() or mode not in (0, stat.S_IFREG)
                            or not onboarding.bundle_path(name)):
                        raise ValueError("Unsafe or unexpected release archive entry")
                    seen.add(key)
                    destination = candidate.joinpath(*path.parts)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with destination.open("xb") as stream:
                        stream.write(bundle.read(entry))
        except (BadZipFile, RuntimeError, NotImplementedError) as exc:
            raise ValueError("Invalid or unsupported update ZIP") from exc
        _, calculated = onboarding.payload(candidate)
        if expected_release is not None and calculated != expected_release:
            raise ValueError("Extracted payload differs from the declared release")
        # Complete extraction cleanup before selecting the candidate. A failed cleanup
        # must not turn a successful selection into an apparent failed update.
        target, _ = onboarding.install(candidate, install_dir, select=False)
    onboarding.launcher_files(install_dir, create=True)
    onboarding.select_release(install_dir, target.name)
    return {"status": "selected", "release": target.name, "previous": previous, "sha256": expected}


def install(install_dir, expected, *, archive=None):
    from . import onboarding

    if not sha(expected):
        raise ValueError("Supply the reviewed archive SHA-256")
    with onboarding.installation_lock(install_dir):
        previous = onboarding.verify_release(install_dir)
        if archive is not None:
            archive = archive.expanduser().absolute()
            return _install_locked(install_dir, previous, expected, archive)
        directory = source_record(install_dir)
        if directory is None:
            raise ValueError("Set an opt-in local update source first")
        record, archive = manifest(directory)
        if record["sha256"] != expected:
            raise ValueError("Archive differs from the explicitly approved SHA-256")
        return _install_locked(install_dir, previous, expected, archive, record["release"])
