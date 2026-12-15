"""Run the Project OS CLI from any working directory."""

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
            print("PROJECT_OS_ROOT must point to a Project OS checkout", file=sys.stderr)
            return 1
        launch = ("import runpy, sys\n"
                  "sys.path.insert(0, sys.argv.pop(1))\n"
                  "runpy.run_module('project_os', run_name='__main__', alter_sys=True)")
        os.execv(sys.executable, [sys.executable, "-I", "-B", "-c", launch, str(root), *sys.argv[1:]])

    executable = shutil.which(explicit or "project-os")
    if not executable:
        print("Set PROJECT_OS_CLI or PROJECT_OS_ROOT, or put project-os on PATH", file=sys.stderr)
        return 1
    os.execv(executable, [executable, *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
