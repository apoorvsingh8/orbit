# Distribution and workspace lifecycle

Start with the ZIP's [agent instructions](../../START-HERE.md). Install into a separate per-user folder, then reuse its launcher and the selected workspace's `PROJECT-OS.md`. A model, agent login, and background monitor are optional for onboarding and diagnostics.

## Build and check a ZIP

Build from a reviewed checkout. Keep the checksum with the archive and compare it through a trusted distribution channel.

```sh
python3 -B workstreams/OS02/distribution.py build --source . --output /path/to/new/project-os.zip
python3 -B workstreams/OS02/distribution.py verify --archive /path/to/project-os.zip --sha256 SHA256
```

The builder uses fixed archive metadata and an allowlist shared with setup. Existing output paths are protected. Checksums verify integrity. Trust in the archive depends on how its expected checksum was obtained.

## Verify and roll back an installation

The installed setup script records each payload under its digest. Select a retained release only after checking that it can read your workspace format. Stop an affected dashboard through its existing controls when you are ready to reopen it on the selected version.

```sh
python3 -B "$install_dir/setup.py" installation verify --install-dir "$install_dir"
python3 -B "$install_dir/setup.py" installation rollback --install-dir "$install_dir" --release SHA256
```

Rollback selects a verified existing payload. Running processes and workspace records are outside this command.

## Workspace commands

The [command envelope](../../docs/commands-v1.md) supports the following lifecycle actions. Select the intended project before sending the command.

| Action | Payload | Result |
| --- | --- | --- |
| `lifecycle.diagnostics` | `{}` | Runtime and platform details, executable presence, and task counts |
| `lifecycle.templates.list` | `{}` | Available brief templates |
| `lifecycle.templates.apply` | `{"template":"software"}` | Creates or preserves the Frame brief |
| `lifecycle.projects.list` | `{}` | Enrolled project IDs and status links |
| `lifecycle.projects.select` | `{"project_id":"example"}` | Validated enrolled project link |
| `lifecycle.backup.create` | `{"name":"checkpoint"}` | Private recovery archive and its SHA-256 |
| `lifecycle.backup.restore` | `{"name":"checkpoint","destination":"restored"}` | Verified new workspace in a private recovery slot |
| `lifecycle.handoff.export` | `{"name":"transfer"}` | Redacted task counts and resume instructions |

Pause workspace writers before a backup. The backup checks the runner lock and compares two snapshots. It includes allowlisted project and service records, command receipts, planning and governance state, available evidenced artifacts, and selected instructions. It excludes rebuildable caches, observation and memory stores, arbitrary project files, and common credential filenames. Treat recovery archives as private because approved requests, results, and registrations belong to project state. Keep a separate copy of source files and other files outside the recovery scope.

Restore verifies the manifest, file digests, and journal replay before publishing a new workspace. Workspace-bound grants remain inactive in the recovered copy. Reassess authority before enabling execution or changing configuration. Keep the handoff export for sharing progress without private project content. Setup and background dashboard management are verified on the POSIX path. Native Windows setup entry, command journal locking, and no-clobber restore still need platform verification.

## Opt in to checks from a local release folder

Build a candidate with `distribution.py build --release-manifest` into a new folder. Share the archive SHA-256 through a trusted channel and put the candidate ZIP and its generated `release.json` in the selected local folder. A checksum proves integrity against the reviewed value. It does not identify the publisher.

```sh
python3 -B "$install_dir/setup.py" installation source --directory /absolute/path/to/release-folder
python3 -B "$install_dir/setup.py" installation check
python3 -B "$install_dir/setup.py" installation update --sha256 REVIEWED_ARCHIVE_SHA256
python3 -B "$install_dir/setup.py" installation rollback --release PREVIOUS_RELEASE_SHA256
```

The check reports a different available payload, the current payload, or a disabled or unavailable source. Setup and dashboard open/status check the selected folder on demand. They leave the active release selected until an explicit update or rollback. The guided update uses the local CLI. Dashboard source selection and installation controls are outside the browser API. Run `installation source --disable` to turn checks off.

Review the exact archive digest before passing it to `installation update`. The installer checks both the archive and the extracted payload before switching the release pointer. Keep the previous release ID from the receipt. Reopen a dashboard using the existing stop/open commands when ready to use the new release.
