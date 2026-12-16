# Orbit installation and foreground console

`Orbit-v1.8.zip` includes the `orbit` launcher, workspace setup, and a foreground loopback dashboard. Python 3.10 or later is required. On Windows the default install folder is under the user's Local AppData. Use a local NTFS workspace and install directory because release and scaffold publication rely on hard links. This avoids replacing existing files.

On Windows, run setup in PowerShell. Choose the workspace and plans explicitly. The console stays attached to its terminal. Stop it with Ctrl-C.

```powershell
python .\setup.py --workspace "C:\Projects\Example" --plans none
python "$env:LOCALAPPDATA\project-os\orbit" --root "C:\Projects\Example" console
python "$env:LOCALAPPDATA\project-os\setup.py" dashboard foreground --workspace "C:\Projects\Example" --port 8765
```

On Windows, the installed `orbit.cmd` is also available. From a macOS or Linux terminal, the foreground option uses the same durable install directory. The installed dashboard accepts approved local commands with its existing same-origin and confirmation checks.

```sh
python3 "$HOME/.local/share/project-os/setup.py" dashboard foreground \
  --workspace "/absolute/path/to/project" --port 8765
```

The Windows scope is ZIP installation, workspace preparation, core state and preferences, and the foreground dashboard and portable commands. Background supervision, login agents, authority and isolated worker execution, host polling, and native provider runs require separate platform testing. Writes that currently depend on POSIX directory descriptors remain gated. The launcher prints the foreground command on Windows so the user can open the selected workspace.

The native CI workflow runs on pushes and pull requests targeting `onboarding`. It installs a deterministic ZIP in an isolated fixture, exercises actual child-process file-lock contention, verifies command replay, and opens and checks the foreground loopback dashboard. The full offline suite runs separately on POSIX runners. Neither job calls a model or enables a service.
