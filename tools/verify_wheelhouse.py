"""Resolve and read a locked wheelhouse with the target interpreter without installing it."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def verify(wheelhouse, lock):
    with TemporaryDirectory(prefix="prima-wheels-") as scratch:
        subprocess.run([sys.executable, "-I", "-m", "pip", "--isolated", "--no-cache-dir",
                        "--disable-pip-version-check", "download", "--no-index", "--only-binary=:all:",
                        "--find-links", str(wheelhouse), "--dest", scratch, "-r", str(lock)], check=True)
        for path in sorted(Path(scratch).glob("*.whl")):
            with ZipFile(path) as wheel:
                if broken := wheel.testzip():
                    raise ValueError(f"corrupt wheel {path.name}: {broken}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheelhouse", type=Path)
    parser.add_argument("lock", type=Path)
    args = parser.parse_args()
    verify(args.wheelhouse, args.lock)
