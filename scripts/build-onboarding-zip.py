#!/usr/bin/env python3
"""Build a deterministic Orbit ZIP from a reviewed Git commit."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from tempfile import NamedTemporaryFile
from unicodedata import normalize
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from project_os.lifecycle_archive import member, publish
from project_os.onboarding import PYTHON_LAUNCHERS, bundle_path, payload, payload_digest


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def committed_files(commit):
    files = {}
    with tarfile.open(fileobj=BytesIO(git("archive", commit)), mode="r:") as snapshot:
        for entry in snapshot:
            if not entry.isdir() and bundle_path(entry.name):
                if not entry.isfile():
                    raise ValueError(f"Distribution entry is not a regular file: {entry.name}")
                files[entry.name] = snapshot.extractfile(entry).read()
    return files


def archive(output, commit, *, working_tree=False, release_manifest=False):
    commit = git("rev-parse", "--verify", f"{commit}^{{commit}}").decode("ascii").strip()
    if working_tree:
        files, source_digest = payload(ROOT)
        source = f"Working tree based on {commit}\nPayload SHA-256 {source_digest}"
    else:
        files = committed_files(commit)
        source = f"Commit {commit}"
    if not {"setup.py", "START-HERE.md", "project-os"} <= files.keys():
        raise ValueError("Commit does not contain the onboarding entry points")
    portable_names = {normalize("NFC", member(name).as_posix()).casefold() for name in files}
    if len(portable_names) != len(files):
        raise ValueError("Distribution paths collide on case-insensitive or Unicode-normalizing filesystems")
    if output.exists() or output.is_symlink():
        raise ValueError(f"Output already exists: {output}")
    checksum_file = output.with_name(output.name + ".sha256")
    if checksum_file.exists() or checksum_file.is_symlink():
        raise ValueError(f"Checksum output already exists: {checksum_file}")
    manifest_file = output.with_name("release.json")
    if release_manifest:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,110}\.zip", output.name):
            raise ValueError("Use a simple ZIP filename for a local release archive")
        if manifest_file.exists() or manifest_file.is_symlink():
            raise ValueError(f"Release manifest already exists: {manifest_file}")
    with NamedTemporaryFile(dir=output.parent, prefix=".project-os-zip-", delete=False) as staged:
        temp = Path(staged.name)
        try:
            with ZipFile(staged, "w", compression=ZIP_DEFLATED, compresslevel=9) as bundle:
                for name, data in sorted(files.items()):
                    entry = ZipInfo(name)
                    entry.create_system = 3
                    mode = 0o755 if name in PYTHON_LAUNCHERS or name == "setup.py" else 0o644
                    entry.external_attr = (0o100000 | mode) << 16
                    entry.compress_type = ZIP_DEFLATED
                    bundle.writestr(entry, data, compresslevel=9)
            staged.flush()
            os.fsync(staged.fileno())
            staged.close()
            with ZipFile(temp) as checked:
                if checked.testzip() is not None or set(checked.namelist()) != files.keys():
                    raise ValueError("Archive verification failed")
            digest = sha256(temp.read_bytes()).hexdigest()
            os.chmod(temp, 0o644)
            os.link(temp, output)
        finally:
            temp.unlink(missing_ok=True)
    created = [output]
    try:
        publish(checksum_file, f"{digest}  {output.name}\n".encode("utf-8"))
        created.append(checksum_file)
        if release_manifest:
            record = {"schema_version": 1, "archive": output.name, "sha256": digest,
                      "release": payload_digest(files)}
            publish(manifest_file, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
    except OSError:
        for path in created:
            path.unlink()
        raise
    return source, digest, len(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--commit", default="HEAD")
    source.add_argument("--working-tree", action="store_true", help="Build an uncommitted local candidate")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--release-manifest", action="store_true", help="Create release.json beside the ZIP")
    args = parser.parse_args()
    output = args.output.expanduser().absolute()
    try:
        source, digest, files = archive(output, args.commit, working_tree=args.working_tree,
                                        release_manifest=args.release_manifest)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"build-onboarding-zip: {error}\n")
    print(f"{output}\n{source}\nSHA-256 {digest}\n{files} files")


if __name__ == "__main__":
    main()
