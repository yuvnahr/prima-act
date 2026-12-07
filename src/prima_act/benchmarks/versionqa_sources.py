"""Recover pinned VersionQA source documents and audit exact chunk coordinates."""
import argparse
from collections import Counter
from datetime import date
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from ..wire import digest, encode, read_json, require
from .data import file_hash, valid_citation
from .datasets import VERSIONQA, checksum, parquet_records, sources
from .quick_process import atomic_json, atomic_text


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


def authority_catalog(folder, mapping, originals):
    """Bind corpus lineages to the pinned source and license tables."""
    source_table = (originals / "SOURCES.md").read_bytes()
    require(digest(source_table) == mapping["source_inventory_sha256"], "VersionQA source inventory bytes differ")
    counts = {}
    for line in source_table.decode("utf-8").splitlines():
        if row := re.fullmatch(r"\| ([\w-]+) \| ([0-9]+) \| https://.+ \|", line):
            name, count = row.groups()
            require(name not in counts, "duplicate VersionQA source inventory project")
            counts[name] = int(count)
    legal = folder == "versionqa-legal"
    path_groups = {}
    legal_sources = {}
    chapter_ids = {}
    for path, document in mapping["documents"].items():
        parts = PurePosixPath(path).parts
        require(len(parts) >= 4 and parts[0] == "corpus" and (legal or parts[1] in {"docs", "changelog"}),
                "unexpected VersionQA original corpus layout")
        group = path_groups[path] = parts[1 if legal else 2]
        if legal:
            url = urlsplit(document["url"])
            match = re.fullmatch(r"/(ukpga/[0-9]{4}/[0-9]+)/.+/([0-9]{4}-[0-9]{2}-[0-9]{2})", url.path)
            if url.hostname == "www.legislation.gov.uk" and match and match[2] == document["version"]:
                chapter, snapshot = match.groups()
                try:
                    date.fromisoformat(snapshot)
                except ValueError:
                    continue
                legal_sources[path] = chapter, snapshot
                chapter_ids.setdefault(group, set()).add(chapter)
    require(dict(Counter(path_groups.values())) == counts and counts, "VersionQA source inventory project counts differ")
    shared = Counter(chapter for chapters in chapter_ids.values() for chapter in chapters)
    rows = {}
    for path, group in path_groups.items():
        if legal:
            chapter, snapshot = legal_sources.get(path, (None, None))
            if chapter_ids.get(group) != {chapter} or shared[chapter] != 1:
                rows[path] = dict(status="UNKNOWN", reason="unresolved_act_or_source_snapshot")
                continue
            rows[path] = dict(status="bound", source_group=group, lineage=chapter, snapshot_date=snapshot,
                              effective_at=None, time_basis="source_snapshot_without_provision_commencement")
        else:
            project = group.removesuffix("_releases").removesuffix("_whatsnew")
            rows[path] = dict(status="bound", source_group=project, lineage=f"software:{project}", snapshot_date=None,
                              effective_at=None, time_basis="version_only_without_release_date")
    return dict(schema=1, release=mapping["revision"], source_inventory_sha256=mapping["source_inventory_sha256"],
                license_inventory_sha256=mapping["license_inventory_sha256"], originals=rows,
                coverage=dict(Counter(row["status"] for row in rows.values())))


def chunk_authority(chunk_id, category, mapping, catalog):
    path = mapping["chunks"].get(chunk_id, {}).get("path")
    authority = catalog["originals"].get(path, dict(status="UNKNOWN", reason="no_original_document"))
    if authority["status"] == "bound" and authority["source_group"] != category:
        return dict(status="UNKNOWN", reason="released_chunk_group_differs_from_catalog")
    return authority


def audit_authority(folder, root):
    verified = verify_saved(folder, root)
    raw = (root / "original-coordinates.json").read_bytes()
    require(digest(raw) == verified["sha256"], "VersionQA source map changed after validation")
    mapping = read_json(raw)
    catalog = authority_catalog(folder, mapping, root / "originals")
    chunks = Counter(chunk_authority(row["chunk_id"], row["category"], mapping, catalog)["status"]
                     for row in parquet_records(root / "chunks.parquet", columns=["chunk_id", "category"]))
    require(file_hash(root / "chunks.parquet") == mapping["chunks_sha256"], "VersionQA chunks changed during lineage audit")
    summary = dict(release=verified["release"], mapping_sha256=digest(encode(mapping)), coordinates=verified["coverage"],
                   sources=catalog["coverage"], catalog_sha256=digest(encode(catalog)),
                   lineages=len({row["lineage"] for row in catalog["originals"].values() if row["status"] == "bound"}),
                   chunks=dict(chunks), effective_dates_verified=0)
    return catalog, summary


def project_span(span, chunk_id, mapping, originals, source_record):
    key = source_record["source_id"], source_record["revision"]
    require(valid_citation(span, {key: source_record}), "published chunk subspan does not match its immutable source")
    entry = mapping["chunks"].get(chunk_id, {"status": "missing"})
    if entry["status"] != "exact":
        return dict(chunk_id=chunk_id, status="UNKNOWN", reason=entry["status"])
    require(entry["version"] == span["revision"], "original-coordinate map has a different revision")
    name = entry["path"]
    path = originals / name
    require(path.resolve().is_relative_to(originals.resolve()) and not path.is_symlink(), "unsafe VersionQA original path")
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    original = mapping["documents"][name]
    require(digest(raw) == original["sha256"], "VersionQA original bytes changed")
    lower, upper = entry["codepoints"]
    byte_lower, byte_upper = entry["bytes"]
    chunk = text[lower:upper]
    require(chunk == source_record["text"] and raw[byte_lower:byte_upper] == chunk.encode(), "mapped VersionQA chunk differs")
    start, end = lower + span["start"], lower + span["end"]
    byte_start = byte_lower + len(chunk[:span["start"]].encode("utf-8"))
    byte_end = byte_start + len(span["text"].encode("utf-8"))
    require(text[start:end] == span["text"] and raw[byte_start:byte_end] == span["text"].encode("utf-8"),
            "VersionQA original subspan failed its codepoint and byte round trip")
    return dict(status="exact", chunk_id=chunk_id, path=name, release=mapping["revision"], revision=span["revision"],
                source_sha256=original["sha256"], license=original["license"], source_url=original["url"],
                codepoints=[start, end], bytes=[byte_start, byte_end])


def project_run(folder, root, run, *, receipt=None):
    from .transfer import versionqa_corpus

    verified = verify_saved(folder, root)
    mapping_raw = (root / "original-coordinates.json").read_bytes()
    require(digest(mapping_raw) == verified["sha256"], "verified VersionQA coordinate map changed")
    mapping = read_json(mapping_raw)
    corpus, metadata, _ = versionqa_corpus(root, folder.endswith("legal"))
    require(read_json((run / "sources.json").read_bytes()) == metadata, "retained source identities differ from the pinned release")
    by_key = {(row["source_id"], row["revision"]): row for row in corpus}
    identifiers = {(row["source_id"], row["revision"]): chunk_id for chunk_id, row in metadata.items()}
    require(len(identifiers) == len(metadata) == len(by_key), "ambiguous VersionQA chunk identity")
    if receipt is None:
        receipt = read_json((run / "receipt.json").read_bytes())
    schema = receipt.get("original_citation_schema", 1)
    require(type(schema) is int and schema in (1, 2), "unknown VersionQA citation projection scheme")
    sources = authority_catalog(folder, mapping, root / "originals") if schema == 2 else None
    releases = []
    for row in receipt["rows"]:
        path = run / row["trace_path"]
        require(path.resolve().is_relative_to(run.resolve()) and not path.is_symlink()
                and file_hash(path) == row["trace_sha256"], "VersionQA retained trace changed")
        trace = read_json(path.read_bytes())
        terminal, = trace["rows"]
        require(terminal["id"] == row["id"] and row["published"] is (terminal["artifact"] is not None),
                "VersionQA release row differs from its trace")
        if terminal["artifact"] is None:
            continue
        checkout, = [item for item in trace["history"] if item["kind"] == "terminal" and item["demand"] == row["id"]]
        require(terminal["outcome"] == checkout["outcome"] == "published"
                and checkout["artifact_sha256"] == digest(terminal["artifact"].encode()),
                "VersionQA owned publication bytes differ from the terminal receipt")
        artifact = read_json(terminal["artifact"])
        require(artifact["request"] == row["id"], "VersionQA artifact belongs to a different demand")
        citations = []
        for span in artifact["citations"]:
            key = span["source_id"], span["revision"]
            chunk_id = identifiers[key]
            projected = project_span(span, chunk_id, mapping, root / "originals", by_key[key])
            if sources is not None:
                projected["authority"] = chunk_authority(chunk_id, metadata[chunk_id]["group"], mapping, sources)
            citations.append(projected)
        releases.append(dict(id=row["id"], arm=row["arm"], track=row["track"], trace_sha256=row["trace_sha256"], citations=citations))
    result = dict(schema=schema, release=verified["release"], mapping_sha256=verified["sha256"], mapping_coverage=verified,
                  publications=releases, citation_status=dict(Counter(span["status"] for release in releases for span in release["citations"])))
    if sources is not None:
        result.update(authority_catalog_sha256=digest(encode(sources)), authority_status=dict(Counter(
            span["authority"]["status"] for release in releases for span in release["citations"])))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", choices=("software", "legal"), required=True)
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--git-cache", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--project-run", type=Path)
    parser.add_argument("--authority-out", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    folder = "versionqa-" + args.domain
    root = args.data.resolve() / folder
    if args.authority_out:
        if args.project_run or args.out or args.git_cache or args.offline or args.verify_only or args.authority_out.exists():
            parser.error("authority catalog needs a new output path and an existing verified source map")
        catalog, summary = audit_authority(folder, root)
        with args.authority_out.open("xb") as stream:
            stream.write(encode(dict(catalog=catalog, **summary)))
        print(summary)
        return
    if args.project_run:
        if not args.verify_only and (not args.out or args.out.exists()):
            parser.error("citation projection needs a new --out file")
        result = project_run(folder, root, args.project_run)
        if args.verify_only:
            retained = args.project_run / "original-citations.json"
            receipt = read_json((args.project_run / "receipt.json").read_bytes())
            raw = retained.read_bytes()
            require(digest(raw) == receipt["original_citations_sha256"] and read_json(raw) == result,
                    "VersionQA original citation projection did not reproduce")
        else:
            atomic_json(args.out, result)
        print(result["citation_status"])
        return
    if args.verify_only or (root / "original-coordinates.json").is_file():
        print(verify_saved(folder, root))
        return
    if args.git_cache is None:
        parser.error("source preparation needs --git-cache")
    result = coordinates(folder, root, args.git_cache.resolve(), offline=args.offline)
    atomic_text(root / "original-coordinates.json", encode(result).decode("utf-8"))
    print(f"{folder}: {len(result['documents'])} originals, chunk mapping coverage {result['chunk_counts']}")


if __name__ == "__main__":
    main()
