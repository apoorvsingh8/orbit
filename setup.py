#!/usr/bin/env python3
"""Install Project OS or manage its local dashboard."""

import re
import sys
from pathlib import Path


def main():
    if sys.version_info < (3, 10):
        print("Project OS setup requires Python 3.10 or later.", file=sys.stderr)
        return 2
    if not sys.platform.startswith(("darwin", "linux", "win32")):
        print("Project OS setup supports macOS, Linux, and Windows foreground operation.", file=sys.stderr)
        return 2

    folder = Path(__file__).resolve().parent
    installed = not (folder / "project_os" / "onboarding.py").is_file()
    if installed:
        try:
            current = (folder / "current").read_text(encoding="utf-8").strip()
            if not re.fullmatch(r"[0-9a-f]{64}", current):
                raise ValueError("Invalid installation record")
            payload = (folder / "releases" / current).resolve(strict=True)
            if payload != folder / "releases" / current:
                raise ValueError("Invalid installation path")
        except (OSError, ValueError):
            print("Project OS installation is unavailable. Rerun setup from the ZIP.", file=sys.stderr)
            return 2
    else:
        payload = folder
    sys.path.insert(0, str(payload))
    sys.dont_write_bytecode = True
    from project_os.onboarding import main as run

    return run(source=payload, default_install=folder if installed else None)


if __name__ == "__main__":
    raise SystemExit(main())
