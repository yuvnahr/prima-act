"""Recover pinned VersionQA source documents and audit exact chunk coordinates."""
import argparse
from collections import Counter
from io import BytesIO
from pathlib import Path, PurePosixPath
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from ..wire import digest, encode, read_json, require
from .data import file_hash
from .datasets import VERSIONQA, checksum, parquet_records, sources
from .quick_process import atomic_json


DOCUMENTATION = {"README.md", "SOURCES.md", "LICENSES.md"}
TREE_SHA256 = {
    "versionqa-software": "4985def2522fb1cae54f116ea253593e5400039fb5cee0a4777bfa779da2eba1",
    "versionqa-legal": "c17212fc3dcf2bcced36addb3c00f53df5989309ec2fe853e9e9eb2a193dc326",
}


def git(cache, *args, input=None):
    return subprocess.check_output(["git", "-C", cache, "-c", "credential.interactive=never", *args],
                                   input=input, timeout=180)


def tree(cache, revision):
    require(git(cache, "rev-parse", f"{revision}^{{commit}}").decode().strip() == revision,
            "VersionQA commit identity differs")
    listing = git(cache, "ls-tree", "-rz", revision, "--", "corpus", *sorted(DOCUMENTATION))
    pins = {}
    for line in listing.decode().strip("\0").split("\0"):
        header, name = line.split("\t", 1)
        mode, kind, blob = header.split()
        path = PurePosixPath(name)
        require(kind == "blob" and mode == "100644" and not path.is_absolute()
                and ".." not in path.parts and "\\" not in name and ":" not in name
                and (name in DOCUMENTATION or path.parts[0] == "corpus"), "unexpected VersionQA tree member")
        pins[name] = blob
    require(DOCUMENTATION < pins.keys() and len({name.casefold() for name in pins}) == len(pins),
            "VersionQA tree is incomplete or has colliding file paths")
    return pins


def validate_originals(root, pins):
    files = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
    require(files == pins.keys(), "VersionQA original document path set differs")
    for name, blob in pins.items():
        path = root / name
        require(path.resolve().is_relative_to(root.resolve()) and not path.is_symlink()
                and checksum(path, "git_blob") == blob, f"VersionQA original blob differs: {name}")
        require(not path.read_bytes().startswith(b"version https://git-lfs.github.com/spec/v1\n"),
                f"VersionQA original is an LFS pointer: {name}")


def write_blobs(cache, pins, stage):
    requested = "".join(f"{blob}\n" for blob in pins.values()).encode("ascii")
    stream = BytesIO(git(cache, "cat-file", "--batch", input=requested))
    for name, expected in pins.items():
        blob, kind, size = stream.readline().decode("ascii").split()
        require(blob == expected and kind == "blob", "VersionQA batch returned an unexpected object")
        size = int(size)
        data = stream.read(size)
        require(size == len(data) and stream.read(1) == b"\n", "truncated VersionQA batch object")
        path = stage / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(data)
    require(not stream.read(1), "VersionQA batch returned extra bytes")


def materialize(folder, cache, root, *, offline):
    repo, revision, *_ = VERSIONQA[folder]
    target = root / "originals"
    if not offline and not (cache / ".git").is_dir():
        cache.mkdir(parents=True, exist_ok=True)
        git(cache, "init", "--quiet")
    try:
        pins = tree(cache, revision)
    except subprocess.CalledProcessError:
        if offline:
            raise
        git(cache, "fetch", "--depth=1", f"https://huggingface.co/datasets/{repo}", revision)
        pins = tree(cache, revision)
    require(digest(encode(pins)) == TREE_SHA256[folder], "VersionQA original-document tree differs from its release checksum")
    if not target.exists():
        require(not offline, "VersionQA original document snapshot is missing")
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".versionqa-", dir=root) as temporary:
            stage = Path(temporary) / "originals"
            write_blobs(cache, pins, stage)
            validate_originals(stage, pins)
            try:
                stage.rename(target)
            except FileExistsError:
                pass
    validate_originals(target, pins)
    return target, revision, pins


def license_rows(originals, pins):
    result = {}
    for line in (originals / "LICENSES.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("| `corpus/"):
            continue
        path, version, url, license_name = (part.strip() for part in line.split("|")[1:-1])
        path = path[1:-1]
        require(path in pins and path not in result and urlsplit(url).scheme == "https" and license_name,
                f"invalid VersionQA license row: {path}")
        result[path] = dict(version=version or None, url=url, license=license_name, git_blob=pins[path])
    require(result.keys() == pins.keys() - DOCUMENTATION, "VersionQA source and license inventory coverage differs")
    return result


def locate(text, chunk):
    """Return offsets only where the entire chunk is a unique exact occurrence."""
    if not chunk:
        return {"status": "empty_chunk"}
    at = text.find(chunk)
    if at < 0:
        return {"status": "no_exact_match"}
    if text.find(chunk, at + 1) >= 0:
        return {"status": "ambiguous"}
    end = at + len(chunk)
    byte_start = len(text[:at].encode("utf-8"))
    return dict(status="exact", codepoints=[at, end], bytes=[byte_start, byte_start + len(chunk.encode("utf-8"))])


def matching_version(folder, path, catalog_version, chunk_version):
    if catalog_version == chunk_version:
        return True
    if folder != "versionqa-software":
        return False
    suffix = PurePosixPath(path).stem.rsplit("_", 1)[-1]
    return suffix == chunk_version and (catalog_version is None or catalog_version.replace(".", "") == chunk_version)


def coordinates(folder, root, cache, *, offline):
    originals, revision, pins = materialize(folder, cache, root, offline=offline)
    return map_originals(folder, root, originals, revision, pins)


def map_originals(folder, root, originals, revision, pins):
    documents = license_rows(originals, pins)
    chunks = root / "chunks.parquet"
    chunks_sha256 = file_hash(chunks)
    require(chunks_sha256 == sources()[f"{folder}/chunks.parquet"][2], "VersionQA chunk release checksum differs")
    current, raw, text = None, None, None
    results = {}
    for row in parquet_records(chunks, columns=["chunk_id", "version_raw", "text", "file_path"]):
        identity = row["chunk_id"]
        require(isinstance(identity, str) and identity and identity not in results, "invalid or duplicate VersionQA chunk ID")
        prefix = "large_dataset/raw/" if folder == "versionqa-software" else "raw/"
        name = "corpus/" + row["file_path"].removeprefix(prefix)
        source = documents.get(name) if row["file_path"].startswith(prefix) else None
        if source is None:
            results[identity] = dict(status="missing_original")
            continue
        if not matching_version(folder, name, source["version"], row["version_raw"]):
            results[identity] = dict(status="different_release_version", path=name, version=row["version_raw"])
            continue
        if current != name:
            current = name
            raw = (originals / name).read_bytes()
            text = raw.decode("utf-8")
            source["sha256"] = digest(raw)
        mapping = locate(text, row["text"])
        if mapping["status"] == "exact":
            start, end = mapping["bytes"]
            require(raw[start:end] == row["text"].encode("utf-8"), "VersionQA coordinate round trip differs")
        results[identity] = dict(mapping, path=name, version=row["version_raw"])
    require(results, "VersionQA chunk source map is empty")
    counts = Counter(row["status"] for row in results.values())
    return dict(schema=1, kind="versionqa-exact-original-coordinates", revision=revision, chunks_sha256=chunks_sha256,
                source_inventory_sha256=file_hash(originals / "SOURCES.md"),
                license_inventory_sha256=file_hash(originals / "LICENSES.md"), tree=pins,
                documents=documents, chunk_counts=dict(counts), chunks=results)


def verify_saved(folder, root):
    saved = read_json((root / "original-coordinates.json").read_bytes())
    pins, revision = saved["tree"], VERSIONQA[folder][1]
    require(digest(encode(pins)) == TREE_SHA256[folder], "saved VersionQA source tree differs from the release")
    originals = root / "originals"
    validate_originals(originals, pins)
    actual = map_originals(folder, root, originals, revision, pins)
    require(actual == saved, "saved VersionQA coordinates differ from independently recomputed offsets")
    return dict(kind=actual["kind"], release=revision, source_documents=len(actual["documents"]),
                coverage=actual["chunk_counts"], sha256=file_hash(root / "original-coordinates.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", choices=("software", "legal"), required=True)
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--git-cache", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    folder = "versionqa-" + args.domain
    root = args.data.resolve() / folder
    if args.verify_only:
        print(verify_saved(folder, root))
        return
    if args.git_cache is None:
        parser.error("source preparation needs --git-cache")
    result = coordinates(folder, root, args.git_cache.resolve(), offline=args.offline)
    atomic_json(root / "original-coordinates.json", result)
    print(f"{folder}: {len(result['documents'])} originals, chunk mapping coverage {result['chunk_counts']}")


if __name__ == "__main__":
    main()
