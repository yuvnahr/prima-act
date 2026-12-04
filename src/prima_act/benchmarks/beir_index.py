"""Prepare immutable, resumable BEIR document vectors outside the service window."""
import argparse
from base64 import b64decode
from math import isfinite
import os
from pathlib import Path
import platform
import shutil
from struct import iter_unpack
from time import perf_counter_ns
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .data import file_hash, validate_source, write_json
from .datasets import BEIR
from .models import Worker
from .quick_inputs import hardware


def inputs(records, model, profile, archive_sha256):
    dimension, batch = profile["dimension"], profile["batch_size"]
    require(type(dimension) is int and dimension > 0 and type(batch) is int and batch > 0, "invalid dense encoder profile")
    ordered = []
    unique = {}
    for row in records:
        validate_source(row)
        ordered.append([row["source_id"], row["revision"], row["sha256"]])
        unique.setdefault(row["sha256"], row)
    require(ordered and len({(row[0], row[1]) for row in ordered}) == len(ordered), "empty or duplicate BEIR document identities")
    host = hardware()["cpu"] if os.name == "nt" else platform.processor()
    binding = dict(schema=1, model=model, encoder=profile, host_cpu=host)
    plan = dict(archive_sha256=archive_sha256, corpus_sha256=digest(encode(ordered)), model=binding,
                documents=len(ordered), distinct_texts=len(unique), shard_rows=batch * 8)
    return plan, list(unique.values())


def shard_bytes(payload, binding):
    require(payload["binding"] == binding, "dense shard binding differs")
    raw = b64decode(payload["vectors"], validate=True)
    require(len(raw) == len(binding["ids"]) * binding["dimension"] * 4
            and digest(raw) == payload["vectors_sha256"] and all(isfinite(value) for value, in iter_unpack("<f", raw)),
            "dense shard has invalid length, hash or values")
    return raw


def retain(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f".{path.name}.{uuid4().hex}.partial")
    try:
        write_json(pending, value)
        try:
            if os.name == "nt":
                pending.rename(path)
            else:
                os.link(pending, path)
        except FileExistsError:
            require(path.read_bytes() == pending.read_bytes(), "concurrent dense cache evidence differs")
    finally:
        pending.unlink(missing_ok=True)


def install_index(cache, records, worker, archive_sha256, *, build=False, storage_bytes=256 * 1024**2):
    """Load every verified shard or resume preparing missing shards on request."""
    started = perf_counter_ns()
    plan, unique = inputs(records, worker.provenance, worker.call("dense_index_profile"), archive_sha256)
    identity = digest(encode(plan))
    index = cache / "manifests" / f"{identity}.json"
    if not build:
        require(index.is_file(), "full BEIR index is missing for this release, model and numeric backend")
    require(storage_bytes >= 0, "dense index storage budget must be nonnegative")
    worker.call("retain", identities=[])
    worker.indexed.clear()
    dimension = plan["model"]["encoder"]["dimension"]
    shards, hits, encoded, written = [], 0, 0, 0
    shard_size = plan["shard_rows"]
    for offset in range(0, len(unique), shard_size):
        batch = unique[offset:offset + shard_size]
        ids = [row["sha256"] for row in batch]
        binding = dict(model=plan["model"], dimension=dimension, ids=ids)
        key = digest(encode(binding))
        path = cache / "shards" / f"{key}.json"
        if path.is_file():
            require(not path.is_symlink(), "dense shard link is invalid")
            payload = read_json(path.read_bytes())
            shard_bytes(payload, binding)
            require(worker.call("restore_index_vectors", ids=ids, dimension=dimension, vectors=payload["vectors"]) == len(ids),
                    "worker did not restore every dense vector")
            worker.indexed.update(ids)
            hits += 1
        else:
            require(build, "a required BEIR dense shard is missing")
            cache.mkdir(parents=True, exist_ok=True)
            print(f"Encoding shard {offset // shard_size + 1}/{(len(unique) + shard_size - 1) // shard_size}", flush=True)
            worker.prepare(batch)
            vectors = worker.call("dump_index_vectors", ids=ids, dimension=dimension)
            payload = dict(binding=binding, vectors=vectors, vectors_sha256=digest(b64decode(vectors, validate=True)))
            shard_bytes(payload, binding)
            size = len(encode(payload))
            require(size <= min(storage_bytes - written, shutil.disk_usage(cache).free), "BEIR index storage budget exceeded")
            retain(path, payload)
            encoded += len(ids)
            written += size
        shards.append(dict(id=key, sha256=file_hash(path), rows=len(ids)))
    manifest = dict(schema=1, identity=identity, plan=plan, shards=shards)
    if build:
        retain(index, manifest)
    require(read_json(index.read_bytes()) == manifest and len(worker.indexed) == plan["distinct_texts"], "BEIR index manifest or coverage differs")
    return dict(identity=identity, manifest_sha256=file_hash(index), documents=plan["documents"],
                distinct_texts=plan["distinct_texts"], shards=len(shards), restored_shards=hits,
                encoded_documents=encoded, written_bytes=written, preparation_ns=perf_counter_ns() - started)


def verify_index_files(cache, records, archive_sha256, *, device, model_sha256):
    """Verify the complete corpus binding and stored vectors with no model worker."""
    matches = []
    for path in sorted((cache / "manifests").glob("*.json")):
        manifest = read_json(path.read_bytes())
        model = manifest["plan"]["model"]
        if model["model"]["device"] != device or model["model"]["manifest_sha256"] != model_sha256:
            continue
        plan, unique = inputs(records, model["model"], model["encoder"], archive_sha256)
        if plan != manifest["plan"]:
            continue
        identity = digest(encode(plan))
        require(path.stem == manifest["identity"] == identity and manifest["schema"] == 1 and not path.is_symlink(),
                "invalid BEIR manifest path or schema")
        size = plan["shard_rows"]
        batches = [unique[start:start + size] for start in range(0, len(unique), size)]
        for batch, shard in zip(batches, manifest["shards"], strict=True):
            ids = [row["sha256"] for row in batch]
            binding = {"model": plan["model"], "dimension": model["encoder"]["dimension"], "ids": ids}
            key = digest(encode(binding))
            file = cache / "shards" / f"{key}.json"
            require(shard["id"] == key and shard["rows"] == len(ids) and not file.is_symlink()
                    and file_hash(file) == shard["sha256"], "BEIR manifest shard differs")
            shard_bytes(read_json(file.read_bytes()), binding)
        matches.append(dict(identity=identity, documents=len(records), shards=len(batches), manifest_sha256=file_hash(path)))
    require(len(matches) == 1, "missing or ambiguous complete prepared BEIR index")
    return matches[0]


def main():
    import json
    from .quick_panels import beir_development

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=BEIR)
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--worker-python", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--storage-bytes", type=int, default=256 * 1024**2)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    archive, split, records, questions, _ = beir_development(args.data, args.name, {"panels": None}, 1)
    archive_sha256 = file_hash(archive)
    script = Path(__file__).resolve().parents[3] / "tools/model_worker.py"
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with Worker(args.worker_python.resolve(), script, args.models, args.log, args.device) as worker:
        result = install_index(args.data / "beir/index" / args.name, records, worker, archive_sha256,
                               build=not args.verify_only, storage_bytes=args.storage_bytes)
        profile = worker.call("dense_index_profile")
        unique = {row["sha256"]: row for row in records}
        sample = list(unique.values())[:profile["batch_size"] * 8]
        query_id, question = next(iter(questions.items()))
        warm = worker.rank(question, sample, min(100, len(sample)))
        worker.prepare(sample, reset=True)
        worker.indexed.clear()
        worker.prepare(sample)
        cold = worker.rank(question, sample, min(100, len(sample)))
        require(warm == cold, "recomputed and cached dense rankings differ on the first shard")
        result["ranking_parity"] = dict(documents=len(sample), split=split, query_sha256=digest(encode(query_id)),
                                        ranking_sha256=digest(encode(cold)), exact=True)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
