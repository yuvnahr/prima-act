"""Import an authorized raw benchmark archive into a separate local directory."""
import argparse
import ntpath
from pathlib import Path, PurePosixPath
import shutil
import stat
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from ..wire import read_json, require
from .data import file_hash
from .quick_results import RUN_ID


def checked_members(zipped, storage_bytes):
    header = zipped.getinfo("manifest.json")
    require(0 < header.file_size <= 16 * 1024**2, "invalid raw archive inventory size")
    manifest = read_json(zipped.read(header))
    run = manifest["run"]
    require(manifest["schema"] == 1 and manifest["kind"] == "local-raw-inventory" and RUN_ID.fullmatch(run),
            "invalid raw archive inventory")
    pins = manifest["files"]
    expected = {f"{run}/{name}" for name in pins} | {"manifest.json"}
    require(pins and len(zipped.infolist()) == len(expected) and set(zipped.namelist()) == expected,
            "raw archive has missing, duplicate or unexpected members")
    total = 0
    for name, pin in pins.items():
        parts = name.split("/")
        require(PurePosixPath(name).as_posix() == name and not any(part in ("", ".", "..") for part in parts)
                and not any(char in name for char in "\\:\0") and not any(ntpath.isreserved(part) for part in parts),
                "unsafe raw archive member")
        member = zipped.getinfo(f"{run}/{name}")
        require(stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG) and member.file_size == pin["bytes"],
                "raw archive member type or size differs")
        total += member.file_size
        require(total <= storage_bytes, "raw archive exceeds the storage budget")
    require(len({name.casefold() for name in pins}) == len(pins), "case-colliding raw archive members")
    return run, pins, total


def import_archive(archive, expected_sha256, out, storage_bytes):
    require(archive.is_file() and file_hash(archive) == expected_sha256, "raw archive SHA-256 differs")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive) as zipped:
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
            require(shutil.disk_usage(out).free >= total, "insufficient disk for raw archive import")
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
