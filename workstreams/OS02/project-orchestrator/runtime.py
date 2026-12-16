"""Run the Orbit CLI from any working directory."""

import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    explicit = os.environ.get("PROJECT_OS_CLI")
    checkout = os.environ.get("PROJECT_OS_ROOT")
    if checkout and not explicit:
        root = Path(checkout).expanduser().resolve()
        if not (root / "project_os" / "__main__.py").is_file():
            print("PROJECT_OS_ROOT must point to an Orbit-compatible checkout", file=sys.stderr)
            return 1
        launch = ("import runpy, sys\n"
                  "sys.path.insert(0, sys.argv.pop(1))\n"
                  "runpy.run_module('project_os', run_name='__main__', alter_sys=True)")
        os.execv(sys.executable, [sys.executable, "-I", "-B", "-c", launch, str(root), *sys.argv[1:]])

    # Orbit shares its executable name with other products. Keep the existing PATH
    # discovery contract and use Orbit itself only from an explicit trusted path.
    executable = shutil.which(explicit or "project-os")
    if sys.platform == "win32":
        # Run the Python launcher beside a packaged batch alias. This also handles
        # explicit extensionless paths on Python versions that require PATHEXT.
        candidate = Path(executable or explicit or "")
        if candidate.suffix.lower() == ".cmd":
            candidate = candidate.with_suffix("")
        if candidate.name.lower() in {"orbit", "project-os"} and candidate.is_file():
            os.execv(sys.executable, [sys.executable, "-B", str(candidate.resolve()), *sys.argv[1:]])
    if not executable:
        print("Set PROJECT_OS_CLI to the trusted Orbit launcher, set PROJECT_OS_ROOT, "
              "or put the compatible project-os launcher on PATH", file=sys.stderr)
        return 1
    os.execv(executable, [executable, *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
