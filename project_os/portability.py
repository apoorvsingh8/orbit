"""POSIX and Windows primitives for the installation and foreground console."""

from contextlib import contextmanager
import errno
import os
from pathlib import Path
import stat
import sys


WINDOWS = os.name == "nt"


def is_link(path):
    """Reject symlinks and Windows junctions/reparse points at managed paths."""
    try:
        details = Path(path).lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(details.st_mode) or bool(
        getattr(details, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


@contextmanager
def file_lock(path, *, blocking=True):
    """Lock a private regular file on the same byte/descriptor as other callers."""
    path = Path(path)
    if is_link(path):
        raise ValueError("A lock path cannot be a symlink or reparse point")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags | getattr(os, "O_BINARY", 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode) or is_link(path):
            raise ValueError("A lock must be a regular file")
        if WINDOWS:
            import msvcrt

            try:
                msvcrt.locking(descriptor, msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno == errno.EACCES:
                    raise BlockingIOError(exc.errno, "Lock is busy") from exc
                raise
        else:
            import fcntl

            flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
            fcntl.flock(descriptor, flags)
        yield
    finally:
        os.close(descriptor)


def sync_directory(path):
    """Flush directory metadata where Python supports directory descriptors."""
    if os.name != "posix":
        return
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def python_command(script, *args):
    """Invoke a Python launcher by interpreter, including extensionless ZIP launchers."""
    return [sys.executable, "-X", "utf8", "-B", os.fspath(script), *map(os.fspath, args)]


def display_command(argv):
    if WINDOWS:
        # Quote for PowerShell (single quotes suppress variable expansion).
        return "& " + " ".join("'" + item.replace("'", "''") + "'" for item in argv)
    import shlex

    return shlex.join(argv)
