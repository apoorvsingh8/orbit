# Upgrade to Orbit

Project OS is now **Orbit by Keel Labs**, or **Orbit** for short. The v1.9 distribution is `Orbit-v1.9.zip`. Existing v1.8 Orbit installations use the same paths and launchers. Use `orbit` in new commands. Existing scripts can keep using the supported `project-os` launcher.

## Keep the same workspace and installation

Verify the SHA-256 of `Orbit-v1.9.zip` against its release metadata. Keep the intact archive and extract a copy to a fresh folder. For the first switch from a pre-Orbit installation, run the **extracted Orbit** setup script and point it at the existing installation.

```sh
orbit_extract="/absolute/path/to/extracted/orbit"
existing_install="$HOME/.local/share/project-os"
orbit_zip="/absolute/path/to/Orbit-v1.9.zip"
reviewed_sha256="REVIEWED_ARCHIVE_SHA256"
python3 "$orbit_extract/setup.py" installation update \
  --install-dir "$existing_install" --archive "$orbit_zip" --sha256 "$reviewed_sha256"
```

Set `existing_install` to your actual installation path and substitute the verified checksum. Repeat setup preserves the active release. The old updater cannot import Orbit's new launcher and assets. This one-time update leaves the configured release channel intact. Keep the previous release ID for rollback, then use the installed setup script for the [regular update and rollback flow](onboarding.md#repeat-setup-or-update-safely).

With the default Unix installation, check both launchers against your existing workspace:

```sh
workspace="/absolute/path/to/existing/workspace"
install="$HOME/.local/share/project-os"
python3 "$install/orbit" --version
python3 "$install/orbit" --root "$workspace" resume
python3 "$install/project-os" --root "$workspace" resume
python3 "$install/setup.py" dashboard open --workspace "$workspace"
```

Use your original `install_dir` for a custom or Windows installation. In PowerShell, run the same launcher files with `python` and your existing path.

## Compatible names and interfaces

- Installation and workspace paths keep their existing names, including `$HOME/.local/share/project-os`, `.project-os/`, and `PROJECT-OS.md`. Continue using the same workspace, project ID, and saved preferences.
- The `project_os` Python package, `setup.py`, existing flags and environment variables beginning with `PROJECT_OS_` remain valid. Existing service definitions and local update markers retain their identities.
- Command envelopes, API paths, headers, and persisted record formats keep their established names. The existing GitHub repository URLs continue to work.
