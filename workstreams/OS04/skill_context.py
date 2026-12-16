"""Read exact, approved workspace skill text without loading host extensions."""

from contextlib import ExitStack
from hashlib import sha256
import os
import re
import stat


_SKILL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
_MAX_SKILL = 4096


def _read(root, parts):
    with ExitStack() as opened:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(root, flags)
        opened.callback(os.close, fd)
        for part in parts[:-1]:
            fd = os.open(part, flags, dir_fd=fd)
            opened.callback(os.close, fd)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        opened.callback(os.close, fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Approved skill must be a regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(_MAX_SKILL + 1)
    if len(data) > _MAX_SKILL:
        raise ValueError("Approved skill exceeds its size limit")
    return data


def extend_instruction(root, provider, instruction, skills):
    """Use only literal, hash-verified skill documents from the routed workspace."""
    if not isinstance(skills, (tuple, list)) or len(skills) > 4 or not isinstance(instruction, str):
        raise ValueError("Invalid approved skills")
    host = {"claude-subscription": ".claude", "codex-subscription": ".agents"}.get(provider)
    if host is None:
        raise ValueError("The selected execution route has no workspace skill catalog")
    seen = set()
    sections = []
    for descriptor in skills:
        if not isinstance(descriptor, dict) or set(descriptor) != {"id", "sha256"}:
            raise ValueError("Invalid approved skill descriptor")
        name, digest = descriptor["id"], descriptor["sha256"]
        if (not isinstance(name, str) or not _SKILL_ID.fullmatch(name) or name in seen
                or not isinstance(digest, str) or not _DIGEST.fullmatch(digest)):
            raise ValueError("Invalid approved skill descriptor")
        seen.add(name)
        data = _read(root, (host, "skills", name, "SKILL.md"))
        if sha256(data).hexdigest() != digest:
            raise ValueError("Approved skill changed")
        sections.append(f"Approved skill guidance ({name})\n{data.decode('utf-8')}")
    return instruction + "\n\n" + "\n\n".join(sections)
