"""Create a restricted replay ZIP for the two final development diagnostics."""

import argparse
from pathlib import Path

from prima_act.benchmarks.research_archive import write_archive
from prima_act.wire import read_json, require


def archive(destination, identity, reuse, packing, storage_bytes):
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
    return write_archive(destination, identity, paths, storage_bytes)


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
