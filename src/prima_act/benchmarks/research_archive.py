"""Import an authorized raw benchmark archive into a separate local directory."""
import argparse
from hashlib import file_digest
import ntpath
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from ..wire import encode, read_json, require
from .data import file_hash
from .quick_results import RUN_ID


def checked_members(zipped, storage_bytes):
    header = zipped.getinfo("manifest.json")
    # Expanded runs retain one terminal file per offer plus per-cell audits.
    require(0 < header.file_size <= 64 * 1024**2, "invalid raw archive inventory size")
    manifest = read_json(zipped.read(header))
    run = manifest["run"]
    require(type(manifest["schema"]) is int and manifest["schema"] == 1
            and manifest["kind"] == "local-raw-inventory" and RUN_ID.fullmatch(run),
            "invalid raw archive inventory")
    pins = manifest["files"]
    require(type(pins) is dict and pins, "invalid raw archive inventory")
    expected = {f"{run}/{name}" for name in pins} | {"manifest.json"}
    require(pins and len(zipped.infolist()) == len(expected) and set(zipped.namelist()) == expected,
            "raw archive has missing, duplicate or unexpected members")
    total = 0
    paths = set()
    directories = set()
    for name, pin in pins.items():
        parts = name.split("/")
        require(PurePosixPath(name).as_posix() == name and not any(part in ("", ".", "..") for part in parts)
                and not any(char in name for char in "\\:\0") and not any(ntpath.isreserved(part) for part in parts),
                "unsafe raw archive member")
        require(type(pin) is dict and pin.keys() == {"bytes", "sha256"} and type(pin["bytes"]) is int
                and pin["bytes"] >= 0 and type(pin["sha256"]) is str and re.fullmatch("[0-9a-f]{64}", pin["sha256"]),
                "invalid raw archive member commitment")
        member = zipped.getinfo(f"{run}/{name}")
        require(stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG) and member.file_size == pin["bytes"],
                "raw archive member type or size differs")
        total += member.file_size
        path = PurePosixPath(name)
        paths.add(path)
        directories.update(path.parents)
    require(total <= storage_bytes, f"raw archive exceeds the storage budget. Restore requires -StorageBytes {total}")
    all_paths = paths | directories
    require(len({str(path).casefold() for path in all_paths}) == len(all_paths) and paths.isdisjoint(directories),
            "case-colliding or overlapping raw archive members")
    return run, pins, total


def verify_member_bytes(zipped, run, pins):
    for name, pin in pins.items():
        with zipped.open(f"{run}/{name}") as source:
            require(file_digest(source, "sha256").hexdigest() == pin["sha256"], "raw archive member SHA-256 differs")


def write_archive(destination, identity, paths, storage_bytes, *, expected_pins=None):
    require(RUN_ID.fullmatch(identity) and type(storage_bytes) is int and storage_bytes > 0, "invalid private archive identity or storage cap")
    require(not destination.exists() and not destination.is_symlink(), "private archive destination already exists")
    require(all(source.is_file() and not source.is_symlink() for source in paths.values()), "invalid private archive input member")
    pins = {name: dict(bytes=source.stat().st_size, sha256=file_hash(source)) for name, source in paths.items()}
    require(all(name in pins and pins[name]["sha256"] == value for name, value in (expected_pins or {}).items()),
            "private archive input differs from the trusted original inventory")
    total = sum(pin["bytes"] for pin in pins.values())
    require(total <= storage_bytes, f"private raw inventory exceeds its storage cap. Export requires -StorageBytes {total}")
    with TemporaryDirectory(prefix=".private-replay-", dir=destination.parent.resolve()) as scratch:
        pending = Path(scratch) / destination.name
        with ZipFile(pending, "x", compression=ZIP_DEFLATED, compresslevel=6) as zipped:
            header = ZipInfo("manifest.json")
            header.create_system = 3
            zipped.writestr(header, encode(dict(schema=1, kind="local-raw-inventory", run=identity, files=pins)),
                            compress_type=ZIP_DEFLATED, compresslevel=6)
            for name, source in sorted(paths.items()):
                entry = ZipInfo(f"{identity}/{name}")
                entry.create_system = 3
                entry.compress_type = ZIP_DEFLATED
                entry.file_size = pins[name]["bytes"]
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


def import_archive(archive, expected_sha256, out, storage_bytes):
    require(archive.is_file(), "raw archive SHA-256 differs")
    with archive.open("rb") as stream:
        require(file_digest(stream, "sha256").hexdigest() == expected_sha256, "raw archive SHA-256 differs")
        with ZipFile(stream) as zipped:
            return extract_archive(zipped, out, storage_bytes)


def extract_archive(zipped, out, storage_bytes):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    run, pins, total = checked_members(zipped, storage_bytes)
    target = out / run
    require(target.resolve() == target and not target.is_symlink(), "unsafe raw archive destination")
    if target.exists():
        require({path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()} == pins.keys(),
                "existing raw archive import member set differs")
        for name, pin in pins.items():
            path = target / name
            require(path.resolve().is_relative_to(target) and not path.is_symlink() and file_hash(path) == pin["sha256"],
                    "existing raw archive import differs")
    else:
        free = shutil.disk_usage(out).free
        require(free >= total, f"insufficient disk for raw archive import. Need {total} bytes, available {free}")
        with TemporaryDirectory(prefix=".verified-", dir=out) as scratch:
            stage = Path(scratch).resolve() / run
            require(stage.is_relative_to(out) and target.is_relative_to(out), "archive publication escapes its destination")
            for name, pin in pins.items():
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(f"{run}/{name}") as source, path.open("xb") as dest:
                    shutil.copyfileobj(source, dest, length=1024**2)
                require(file_hash(path) == pin["sha256"], "raw archive member SHA-256 differs")
            stage.rename(target)
    return target, len(pins)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--storage-bytes", default=2 * 1024**3, type=int)
    args = parser.parse_args()
    target, count = import_archive(args.archive, args.sha256, args.out, args.storage_bytes)
    print(f"{target.name}: verified {count} private archive files")


if __name__ == "__main__":
    main()
