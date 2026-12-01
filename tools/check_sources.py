"""Check pinned file bytes. With --upstream, also check the four local source clones."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def source_root():
    env = ROOT / ".env"
    local = {}
    if env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.lstrip().startswith("#"):
                local[key.strip()] = value.strip()
    return Path(os.environ.get("PRIMA_SOURCE_ROOT") or local.get("PRIMA_SOURCE_ROOT") or ROOT.parent)


def check(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"pinned bytes changed: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", action="store_true")
    args = parser.parse_args()
    pins = json.loads((ROOT / "sources.json").read_bytes())
    root = source_root() if args.upstream else None
    local_count = upstream_count = 0
    for item in pins["files"]:
        if item["destination"] is not None:
            check(ROOT / item["destination"], item["local_sha256"])
            local_count += 1
        if root is not None:
            repository = pins["repositories"][item["repository"]]
            repo = (root / repository["directory"]).resolve()
            path = item["upstream_path"]
            check(repo / path, item["upstream_sha256"])
            committed = subprocess.check_output(
                ["git", "-c", f"safe.directory={repo.as_posix()}", "-C", repo,
                 "show", f"{repository['revision']}:{path}"])
            if committed.replace(b"\r\n", b"\n") != (repo / path).read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError(f"checkout differs from pinned Git revision: {repo / path}")
            upstream_count += 1
    print(f"Verified {local_count} extracted files and {upstream_count} upstream pins.")


if __name__ == "__main__":
    main()
