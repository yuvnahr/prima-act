"""Create a restricted replay ZIP for the two final development diagnostics."""

import argparse
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.quick_results import RUN_ID
from prima_act.benchmarks.research_archive import checked_members, verify_member_bytes
from prima_act.wire import encode, read_json, require


def archive(destination, identity, reuse, packing, storage_bytes):
    require(RUN_ID.fullmatch(identity) and type(storage_bytes) is int and storage_bytes > 0, "invalid private archive identity or storage cap")
    require(not destination.exists() and not destination.is_symlink(), "private archive destination already exists")
    paths = {}
    inputs = {"reuse": reuse.resolve(), "packing": packing.resolve()}
    for prefix, root in inputs.items():
        require(not destination.resolve().is_relative_to(root), "archive output must be outside the raw evidence")
        execution = read_json((root / "execution.json").read_bytes())
        require(execution.get("remaining_job_processes") == 0 and (root / "planned.json").is_file(), "unfinished diagnostic directory")
        for path in sorted(root.rglob("*")):
            require(not path.is_symlink() and not path.is_junction() and path.resolve().is_relative_to(root), "unsafe private evidence member")
            if path.is_file():
                paths[f"{prefix}/{path.relative_to(root).as_posix()}"] = path
    pins = {name: dict(bytes=source.stat().st_size, sha256=file_hash(source)) for name, source in paths.items()}
    require(sum(pin["bytes"] for pin in pins.values()) <= storage_bytes, "private raw inventory exceeds its storage cap")
    with TemporaryDirectory(prefix=".private-replay-", dir=destination.parent.resolve()) as scratch:
        pending = Path(scratch) / destination.name
        with ZipFile(pending, "x", compression=ZIP_DEFLATED, compresslevel=6) as zipped:
            zipped.writestr("manifest.json", encode(dict(schema=1, kind="local-raw-inventory", run=identity, files=pins)))
            for name, source in paths.items():
                entry = ZipInfo(f"{identity}/{name}")
                entry.compress_type = ZIP_DEFLATED
                with source.open("rb") as stream, zipped.open(entry, "w") as member:
                    shutil.copyfileobj(stream, member, length=1024**2)
        with ZipFile(pending) as zipped:
            require(checked_members(zipped, storage_bytes)[1] == pins, "created private archive inventory differs")
            verify_member_bytes(zipped, identity, pins)
        archive_sha = file_hash(pending)
        if os.name == "nt":
            pending.rename(destination)
        else:
            os.link(pending, destination)
    return archive_sha, len(pins)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("out", "reuse", "packing"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--id", required=True)
    parser.add_argument("--storage-bytes", type=int, default=512 * 1024**2)
    args = parser.parse_args()
    sha256, members = archive(args.out, args.id, args.reuse, args.packing, args.storage_bytes)
    print(f"{members} restricted archive files, SHA-256 {sha256}")


if __name__ == "__main__":
    main()
