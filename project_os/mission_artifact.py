"""Publish independently checked mission output at an exact no-clobber target."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import PurePosixPath
import stat

from .model import relative_path, require
from .service_store import safe_path

RESERVED = {".git", ".project-os"}


def destination(value):
    require(isinstance(value, str) and relative_path(value) == value and value != "."
            and ":" not in value and all(ord(char) >= 32 for char in value)
            and not RESERVED.intersection(part.casefold() for part in PurePosixPath(value).parts),
            "Mission artifact must be an exact non-control workspace path")
    return value


@contextmanager
def target_dir(root, path, *, create):
    parts = PurePosixPath(destination(path)).parts
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(root, flags)
    try:
        for part in parts[:-1]:
            if create:
                try:
                    os.mkdir(part, dir_fd=descriptor)
                except FileExistsError:
                    pass
            following = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        yield descriptor, parts[-1]
    finally:
        os.close(descriptor)


def current_digest(root, path):
    try:
        with target_dir(root, path, create=False) as (directory, name):
            file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(file, "rb") as stream:
                require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Mission target is not a file")
                content = stream.read(1024 * 1024 + 1)
    except FileNotFoundError:
        return None
    require(len(content) <= 1024 * 1024, "Mission artifact is too large")
    return sha256(content).hexdigest()


def publish(root, runtime, key, target, content, expected):
    require(sha256(content).hexdigest() == expected, "Mission artifact digest changed")
    stage = safe_path(runtime / ("mission-stage-" + key + ".bin"))
    if not stage.exists():
        from tempfile import NamedTemporaryFile
        from pathlib import Path

        with NamedTemporaryFile(dir=runtime, prefix=".mission-", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                try:
                    os.link(temporary, stage)
                except FileExistsError:
                    pass
            finally:
                temporary.unlink(missing_ok=True)
        runtime_dir = os.open(runtime, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(runtime_dir)
        finally:
            os.close(runtime_dir)
    require(stage.read_bytes() == content, "Mission publication stage changed")
    with target_dir(root, target, create=True) as (directory, name):
        try:
            os.link(stage, name, dst_dir_fd=directory, follow_symlinks=False)
        except FileExistsError:
            existing = os.stat(name, dir_fd=directory, follow_symlinks=False)
            staged = stage.stat()
            require((existing.st_dev, existing.st_ino) == (staged.st_dev, staged.st_ino),
                    "Mission artifact exists and cannot be replaced")
        os.fsync(directory)
    require(current_digest(root, target) == expected, "Published mission artifact digest differs")
