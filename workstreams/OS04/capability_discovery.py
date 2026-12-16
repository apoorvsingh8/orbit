"""Opt-in inventory of default install locations using names and file types only."""

from contextlib import ExitStack
import os
from pathlib import Path
import stat


_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_LAYOUT = {
    "codex": ((".agents/skills", ".codex/skills"), ".codex/plugins/cache",
              (".codex-plugin/plugin.json", "plugin.json")),
    "claude": ((".claude/skills",), ".claude/plugins/cache", (".claude-plugin/plugin.json",)),
}


def _mode(directory, name):
    try:
        return os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return 0


def _folder(closers, directory, relative):
    for name in Path(relative).parts:
        if not stat.S_ISDIR(_mode(directory, name)):
            return None
        directory = os.open(name, _FLAGS, dir_fd=directory)
        closers.callback(os.close, directory)
    return directory


def _manifest(directory, relative):
    with ExitStack() as closers:
        path = Path(relative)
        parent = _folder(closers, directory, path.parent)
        return parent is not None and stat.S_ISREG(_mode(parent, path.name))


def scan(provider, valid_id):
    """Inspect bounded install trees, without opening any files or following symlinks."""
    skills, plugins, manifests = _LAYOUT[provider]
    records = set()
    remaining = 4096

    def directories(parent):
        nonlocal remaining
        with os.scandir(parent) as entries:
            for entry in entries:
                remaining -= 1
                if remaining < 0:
                    raise ValueError("User capability scan exceeds its directory limit")
                if valid_id(entry.name) and entry.is_dir(follow_symlinks=False):
                    with ExitStack() as closers:
                        directory = _folder(closers, parent, entry.name)
                        if directory is not None:
                            yield entry.name, directory

    def collect_skills(parent, relative, prefix=""):
        with ExitStack() as closers:
            folder = _folder(closers, parent, relative)
            if folder is not None:
                for name, skill in directories(folder):
                    identity = prefix + name
                    if valid_id(identity) and _manifest(skill, "SKILL.md"):
                        records.add(("skill", identity))

    with ExitStack() as closers:
        home = os.open(Path.home(), _FLAGS)
        closers.callback(os.close, home)
        for folder in skills:
            collect_skills(home, folder)
        cache = _folder(closers, home, plugins)
        if cache is not None:
            for market, market_dir in directories(cache):
                for name, package in directories(market_dir):
                    identity = f"{name}@{market}"
                    if not valid_id(identity):
                        continue
                    for _version, installed in directories(package):
                        if any(_manifest(installed, manifest) for manifest in manifests):
                            records.add(("plugin", identity))
                            collect_skills(installed, "skills", prefix=identity + ".")
    if len(records) > 500:
        raise ValueError("User capability inventory exceeds its item limit")
    return sorted(records)
