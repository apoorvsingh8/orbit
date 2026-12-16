"""Build or verify a local, checksummed Project OS distribution."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from project_os.lifecycle_archive import publish, write_zip
from project_os.onboarding import payload


def digest_file(path):
    checksum = sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(data)
    return checksum.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    build = modes.add_parser("build")
    build.add_argument("--source", type=Path, required=True)
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--release-manifest", action="store_true", help="Create release.json beside the ZIP")
    verify = modes.add_parser("verify")
    verify.add_argument("--archive", type=Path, required=True)
    verify.add_argument("--sha256", required=True)
    args = parser.parse_args()
    try:
        if args.mode == "build":
            if args.release_manifest and not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_.-]{0,110}\.zip", args.output.name,
            ):
                raise ValueError("Use a simple ZIP filename for a local release archive")
            manifest = args.output.with_name("release.json")
            checksum = args.output.with_name(args.output.name + ".sha256")
            outputs = [checksum] + ([manifest] if args.release_manifest else [])
            if any(path.exists() or path.is_symlink() for path in outputs):
                raise ValueError("Release metadata output already exists")
            files, release = payload(args.source.resolve(strict=True))
            if "START-HERE.md" not in files:
                raise ValueError("Distribution has no agent onboarding entry point")
            digest = write_zip(args.output, files)
            created = [args.output]
            try:
                publish(checksum, f"{digest}  {args.output.name}\n".encode("utf-8"))
                created.append(checksum)
                if args.release_manifest:
                    record = {"schema_version": 1, "archive": args.output.name,
                              "sha256": digest, "release": release}
                    publish(manifest, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
            except OSError:
                for path in created:
                    path.unlink()
                raise
            result = {"sha256": digest, "release": release, "files": len(files)}
        else:
            if not re.fullmatch(r"[0-9a-f]{64}", args.sha256) or digest_file(args.archive) != args.sha256:
                raise ValueError("Archive checksum differs")
            result = {"sha256": args.sha256, "status": "verified"}
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
