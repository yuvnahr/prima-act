"""Package and replay the authorized final development diagnostics on an offline host."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.quick_work import verify_partition
from prima_act.benchmarks.research_archive import checked_members, import_archive, write_archive
from prima_act.wire import digest, encode, read_json, require


RELEASE = Path("benchmark-readiness/20261205-final-engineering")
SOURCE_REF = "refs/remotes/origin/main"
DEVELOPMENT = ("manifest.json", "comparison/census.json", "comparison/corpus.public.json",
               "comparison/development.public.json", "comparison/development.truth.json")
CAP = 512 * 1024**2


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), "-c", "core.autocrlf=false", *args], timeout=120)


def create(project, revision, release_sha, archive, development, destination):
    from verify_final_release import verify, verify_private_replay

    require(re.fullmatch(r"[0-9a-f]{40}", revision) and git(project, "rev-parse", SOURCE_REF).decode().strip() == revision,
            "fetch origin/main and specify its exact published revision")
    committed = git(project, "show", f"{revision}:{(RELEASE / 'manifest.json').as_posix()}")
    require(digest(committed) == release_sha, "published release manifest differs from its trusted digest")
    release = project / RELEASE
    verify(release, project, release_sha)
    verify_private_replay(release, archive, development)
    with ZipFile(archive) as raw:
        identity, _, _ = checked_members(raw, CAP)
    with TemporaryDirectory(prefix=".final-kit-", dir=destination.parent) as scratch:
        stage = Path(scratch)
        source = stage / "source.bundle"
        git(project, "bundle", "create", str(source), SOURCE_REF)
        verify_bundle(project, source, revision)
        metadata = stage / "handoff.json"
        metadata.write_bytes(encode(dict(schema=1, scope="exposed development replay only", revision=revision,
                                         release_sha256=release_sha, raw_sha256=file_hash(archive), source_sha256=file_hash(source))))
        paths = {"handoff.json": metadata, "source.bundle": source, "raw.zip": archive}
        paths.update({f"development/{name}": development / name for name in DEVELOPMENT})
        return write_archive(destination, identity, paths, CAP)


def verify_bundle(project, bundle, revision):
    refs = git(project, "bundle", "list-heads", str(bundle)).decode().splitlines()
    require(refs == [f"{revision} {SOURCE_REF}"], "replay kit source does not contain the exact published ref")


def replay(kit, kit_sha, revision, release_sha, output, operator_host):
    require(re.fullmatch(r"[0-9a-f]{40}", revision) and operator_host.strip(), "supply an exact revision and operator host label")
    require(not output.is_symlink() and not output.exists(), "replay output must be a new directory")
    out = output.resolve()
    payload, members = import_archive(kit, kit_sha, out, CAP)
    require(members == 3 + len(DEVELOPMENT)
            and {path.relative_to(payload).as_posix() for path in payload.rglob("*") if path.is_file()}
            == {"handoff.json", "source.bundle", "raw.zip"} | {f"development/{name}" for name in DEVELOPMENT},
            "replay kit inventory differs from the permitted assets")
    metadata = read_json((payload / "handoff.json").read_bytes())
    source, archive = payload / "source.bundle", payload / "raw.zip"
    require(metadata == dict(schema=1, scope="exposed development replay only", revision=revision,
                             release_sha256=release_sha, raw_sha256=file_hash(archive), source_sha256=file_hash(source)),
            "replay kit identity or contents differ from the trusted release")
    checkout = out / "source"
    checkout.mkdir()
    git(checkout, "init", "--quiet")
    verify_bundle(checkout, source, revision)
    git(checkout, "bundle", "verify", str(source))
    git(checkout, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", str(source), SOURCE_REF)
    require(git(checkout, "rev-parse", "FETCH_HEAD").decode().strip() == revision, "replay kit restored a different source")
    git(checkout, "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", revision)
    development = payload / "development"
    verify_partition(development, "comparison")
    release = checkout / RELEASE
    command = [sys.executable, str(checkout / "tools/verify_final_release.py"), "--release", str(release),
               "--expected-sha256", release_sha, "--restricted-archive", str(archive), "--development", str(development)]
    result = read_json(subprocess.check_output(command, cwd=checkout, env=os.environ | {"PYTHONPATH": str(checkout / "src")}, timeout=600))
    require(result["private_raw_replay"] == "PASS" and not git(checkout, "status", "--porcelain"),
            "offline replay failed or changed the pinned source checkout")
    receipt = metadata | dict(kit_sha256=kit_sha, operator_host=operator_host, system=platform.system(),
                              architecture=platform.machine(), python=platform.python_version(),
                              verified_utc=datetime.now(timezone.utc).isoformat(), verification=result)
    with (out / "receipt.json").open("xb") as stream:
        stream.write(encode(receipt))
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    exporter = actions.add_parser("export")
    importer = actions.add_parser("replay")
    for action in (exporter, importer):
        action.add_argument("--revision", required=True)
        action.add_argument("--release-sha256", required=True)
        action.add_argument("--out", type=Path, required=True)
    exporter.add_argument("--archive", type=Path, required=True)
    exporter.add_argument("--development", type=Path, required=True)
    importer.add_argument("--kit", type=Path, required=True)
    importer.add_argument("--kit-sha256", required=True)
    importer.add_argument("--operator-host", required=True)
    args = parser.parse_args()
    if args.action == "export":
        sha, members = create(Path(__file__).resolve().parents[1], args.revision, args.release_sha256, args.archive.resolve(),
                              args.development.resolve(), args.out.resolve())
        print(f"{members} restricted handoff files, ZIP SHA-256 {sha}")
    else:
        result = replay(args.kit, args.kit_sha256, args.revision, args.release_sha256, args.out, args.operator_host)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
