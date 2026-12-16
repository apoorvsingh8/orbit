# Orbit distribution and workspace lifecycle

Start with the ZIP's [agent instructions](../../START-HERE.md). Install into a separate per-user folder, then reuse its launcher and the selected workspace's `PROJECT-OS.md`. A model, agent login, and background monitor are optional for onboarding and diagnostics.

For the first upgrade from Project OS, use the extracted Orbit toolkit's `setup.py` with the intact local Orbit ZIP and its reviewed checksum. The existing installation and workspace directories retain their names, and both launchers address the selected release. Use `python` on Windows.

```sh
python3 "$orbit_extract/setup.py" installation update --install-dir "$existing_install" \
  --archive "$orbit_zip" --sha256 "$reviewed_sha256"
```

The explicit archive leaves any configured update channel in place. Reopen the dashboard from the installed setup script. [First upgrade and rollback](../../START-HERE.md#upgrade-an-existing-installation)

## Build and check a ZIP

Build from a reviewed checkout. Keep the checksum with the archive and compare it through a trusted distribution channel.

```sh
python3 -B workstreams/OS02/distribution.py build --source . --output /path/to/new/Orbit-v1.8.zip
python3 -B workstreams/OS02/distribution.py verify --archive /path/to/Orbit-v1.8.zip --sha256 SHA256
```

For a reviewed commit and update channel, build the ZIP, checksum and `release.json` together.

```sh
python3 -B scripts/build-onboarding-zip.py --commit REVIEWED_COMMIT --release-manifest --output /path/to/new/Orbit-v1.8.zip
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
| `lifecycle.onboarding.status` | `{}` | Workspace identity, routing, plan and skill presence, and platform capabilities |
| `lifecycle.templates.list` | `{}` | Template IDs and descriptors |
| `lifecycle.templates.show` | `{"template":"team"}` | Portable template definition |
| `lifecycle.templates.save` | `{template, title, brief, roles}` | Saves a new custom definition or preserves identical content |
| `lifecycle.templates.apply` | `{"template":"software"}` | Creates or preserves the Frame brief and optional team role file |
| `lifecycle.projects.list` | `{}` | Enrolled project IDs and status links |
| `lifecycle.projects.select` | `{"project_id":"example"}` | Validated enrolled project link |
| `lifecycle.backup.create` | `{"name":"checkpoint"}` | Private recovery archive and its SHA-256 |
| `lifecycle.backup.restore` | `{"name":"checkpoint","destination":"restored"}` | Verified new workspace in a private recovery slot |
| `lifecycle.handoff.export` | `{"name":"transfer"}` | Redacted task counts and resume instructions |

Pause workspace writers before a backup. The backup checks the runner lock and compares two snapshots. It includes allowlisted project and service records, command receipts, planning and governance state, available evidenced artifacts, and selected instructions. It excludes rebuildable caches, observation and memory stores, arbitrary project files, and common credential filenames. Treat recovery archives as private because approved requests, results, and registrations belong to project state. Keep a separate copy of source files and other files outside the recovery scope.

Restore verifies the manifest, file digests, and journal replay before publishing a new workspace. Workspace-bound grants remain inactive in the recovered copy. Reassess authority before enabling execution or changing configuration. Keep the handoff export for sharing progress without private project content. Windows uses the foreground dashboard. Check runtime capabilities in `lifecycle.onboarding.status`.

## Team and project templates

Use `general`, `software`, `research`, or `team` when setting up a new workspace. Apply a template to an initialized project through `lifecycle.templates.apply`. The Frame brief is created only when its path is free. Team roles appear in `stages/01_frame/team-template.json` beside the matching brief. A role describes responsibility and capabilities for planning. Use the regular agent and approval commands to register a worker or authorize execution.

To save your own template, send the following payload to `lifecycle.templates.save`.

```json
{
  "template": "release-review",
  "title": "Release review",
  "brief": "# Release review\n\n## Change\n\n## Checks\n\n## Handoff\n",
  "roles": [{"id":"reviewer","responsibilities":"Run the approved checks on the candidate.","capabilities":["verification"]}]
}
```

Read the definition back with `lifecycle.templates.show` and send its `result` as the save payload in another workspace. Use generic instructions and advisory roles because this material is meant for reuse. Use a new template ID for a changed definition. Private workspace backups include saved template definitions.

## Opt in to checks from a local release folder

Build a candidate with `distribution.py build --release-manifest` into a new folder. Share the archive SHA-256 through a trusted channel and put the candidate ZIP and its generated `release.json` in the selected local folder. A checksum proves integrity against the reviewed value. It does not identify the publisher.

```sh
python3 -B "$install_dir/setup.py" installation source --directory /absolute/path/to/release-folder
python3 -B "$install_dir/setup.py" installation check
python3 -B "$install_dir/setup.py" installation update --sha256 REVIEWED_ARCHIVE_SHA256
python3 -B "$install_dir/setup.py" installation rollback --release PREVIOUS_RELEASE_SHA256
```

The check reports a different available payload, the current payload, or a disabled or unavailable source. Setup and dashboard open/status check the selected folder on demand. The guided update uses the local CLI. Dashboard source selection and installation controls are outside the browser API. Run `installation source --disable` to turn checks off.

Review the exact archive digest before passing it to `installation update`. The installer checks both the archive and the extracted payload before switching the release pointer. Keep the previous release ID from the receipt. Reopen a dashboard using the existing stop/open commands when ready to use the new release.

Run `installation auto --sha256 REVIEWED_ARCHIVE_SHA256` to let setup or `dashboard open` select that exact archive when available from the configured folder. Run `installation auto` to inspect the pin. The authorization applies to one archive and the currently selected base release. It becomes inactive once a different release is selected. `installation auto --disable`, a source change, and manual rollback clear the pin. If verification fails, the old release stays selected. If a managed dashboard fails its startup check during automatic activation, Orbit verifies and restores the previous release, clears the pin, and tries to open the dashboard on that release.
