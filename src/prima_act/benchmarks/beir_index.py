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


QUALIFICATION_WIRE_CAPS = {"scifact": 170, "nfcorpus": 240, "fiqa": 330}


def verify_qualification_wire(run, corpora=tuple(QUALIFICATION_WIRE_CAPS), *, partial=False):
    """Verify the selected wire-parity roster and any retained complete prefix."""
    path = run / "execution.json"
    evidence = read_json(path.read_bytes())
    require(evidence["index_parity"] == "wire-batches-top100"
            and evidence["timing_profile"] == "legacy-v1" and evidence["prior_execution_sha256"] is None
            and (evidence.get("wire_corpora", list(QUALIFICATION_WIRE_CAPS)) == list(corpora))
            and evidence["stages"].keys() <= set(corpora),
            "BEIR wire qualification has a different workload or corpus roster")
    verified = []
    for name in corpora:
        stage = evidence["stages"].get(name)
        if partial and (stage is None or stage.get("exit_code") != 0):
            require(stage is None or stage.get("remaining_job_processes") == 0,
                    "BEIR wire qualification process cleanup is unverified")
            continue
        require(stage is not None, "BEIR wire qualification has a different workload or corpus roster")
        cap = QUALIFICATION_WIRE_CAPS[name]
        raw = (run / f"{name}.json").read_bytes()
        require(stage["receipt_sha256"] == digest(raw), f"{name} wire parity receipt changed")
        receipt = read_json(raw)
        parity = receipt["ranking_parity"]
        shards, queries = parity["cold_shards"], parity["queries"]
        require(stage["exit_code"] == stage["remaining_job_processes"] == 0 and stage["cap_seconds"] == cap
                and 0 < stage["elapsed_ns"] <= cap * 10**9
                and receipt["encoded_documents"] == receipt["written_bytes"] == 0
                and receipt["restored_shards"] == receipt["shards"] > 2
                and parity["exact"] is True and not parity["full_index_all_vectors_cold"]
                and parity["corpus_documents"] == receipt["documents"] >= receipt["distinct_texts"]
                and 100 <= parity["cold_documents"] == sum(shard["documents"] for shard in shards) < receipt["distinct_texts"]
                and [shard["ordinal"] for shard in shards] == [0, receipt["shards"] // 2, receipt["shards"] - 1]
                and len({row["query_sha256"] for row in queries}) == len(queries) == 3
                and all(shard["documents"] > 0 and shard["vectors_exact"] is True for shard in shards)
                and all(row["cold_sample_exact"] is True and row["mixed_full_exact"] is True for row in queries),
                f"{name} lacks complete restored, cold-batch and ranking parity evidence")
        verified.append(name)
    return (path, verified) if partial else path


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


def ranking_parity(cache, records, questions, worker, receipt, *, bounded_batches=False):
    """Cold-encode deterministic first, middle and last shards without changing the saved index."""
    manifest_path = cache / "manifests" / f"{receipt['identity']}.json"
    raw = manifest_path.read_bytes()
    require(digest(raw) == receipt["manifest_sha256"] and questions and len(records) >= 100
            and receipt["encoded_documents"] == 0, "ranking parity needs a fully restored BEIR index")
    manifest = read_json(raw)
    plan = manifest["plan"]
    # Match the original first occurrence order, including when a text repeats.
    first = {}
    for row in records:
        first.setdefault(row["sha256"], row)
    unique = list(first.values())
    size = plan["shard_rows"]
    chosen = sorted({0, len(manifest["shards"]) // 2, len(manifest["shards"]) - 1})
    batch_size = plan["model"]["encoder"]["batch_size"]
    subsets = []
    for ordinal in chosen:
        shard = unique[ordinal * size:(ordinal + 1) * size]
        # The canonical JSON request sorts the text dictionary by hash before encoding.
        ordered = sorted(shard, key=lambda row: row["sha256"]) if bounded_batches else shard
        offsets = sorted({0, (len(ordered) - 1) // batch_size * batch_size}) if bounded_batches else [0]
        batches = [(offset, ordered[offset:offset + batch_size] if bounded_batches else ordered) for offset in offsets]
        subsets.append((ordinal, shard, batches))
    selected = [row for _, _, batches in subsets for _, batch in batches for row in batch]
    require(len(selected) >= 100, "BEIR parity sample must support top-100")
    offered = sorted(questions, key=lambda key: (digest(encode([17, key])), key))[:3]
    print(f"Comparing restored top-100 over {len(records)} full and {len(selected)} sampled documents", flush=True)
    before = {key: worker.rank(questions[key], records, 100) for key in offered}
    sampled = {key: worker.rank(questions[key], selected, 100) for key in offered}
    refreshed = {row["sha256"] for row in selected}
    retained = sorted(worker.indexed - refreshed)
    require(worker.call("retain", identities=retained) == len(retained), "BEIR worker lost unrelated vectors")
    worker.indexed.difference_update(refreshed)
    checks = []
    for ordinal, shard, batches in subsets:
        member = manifest["shards"][ordinal]
        path = cache / "shards" / f"{member['id']}.json"
        raw = path.read_bytes()
        require(digest(raw) == member["sha256"], "BEIR parity shard changed")
        saved = read_json(raw)
        ids = [row["sha256"] for row in shard]
        dimension = plan["model"]["encoder"]["dimension"]
        binding = dict(model=plan["model"], dimension=dimension, ids=ids)
        expected = shard_bytes(saved, binding)
        offsets = {id: i * dimension * 4 for i, id in enumerate(ids)}
        exact = True
        documents = 0
        for offset, batch in batches:
            print(f"Cold-encoding shard {ordinal}, document offset {offset}, size {len(batch)}", flush=True)
            worker.prepare(batch)
            selected_ids = [row["sha256"] for row in batch]
            actual = b64decode(worker.call("dump_index_vectors", ids=selected_ids, dimension=dimension), validate=True)
            exact &= actual == b"".join(expected[offsets[id]:offsets[id] + dimension * 4] for id in selected_ids)
            documents += len(batch)
        checks.append(dict(ordinal=ordinal, documents=documents, vectors_exact=exact))
    outcomes = []
    for key in offered:
        cold = worker.rank(questions[key], selected, 100)
        full = worker.rank(questions[key], records, 100)
        outcomes.append(dict(query_sha256=digest(encode(key)), cold_sample_exact=sampled[key] == cold,
                             mixed_full_exact=before[key] == full, cold_sample_top100_sha256=digest(encode(cold)),
                             mixed_full_top100_sha256=digest(encode(full))))
    full_cold = len(selected) == plan["distinct_texts"]
    exact = all(row["vectors_exact"] for row in checks) and all(
        row["cold_sample_exact"] and row["mixed_full_exact"] for row in outcomes)
    return dict(exact=exact, cold_documents=len(selected), corpus_documents=len(records), cold_shards=checks,
                full_index_all_vectors_cold=full_cold, queries=outcomes)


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
    parser.add_argument("--parity", choices=("legacy-first-shard", "diverse-top100", "wire-batches-top100"),
                        default="legacy-first-shard")
    parser.add_argument("--worker-script", type=Path, help="historical worker for verified index restore")
    parser.add_argument("--model-check", type=Path, help="existing callback receipt for a historical worker")
    parser.add_argument("--out", type=Path, help="write the index and parity receipt")
    args = parser.parse_args()
    diverse = args.parity != "legacy-first-shard"
    if diverse and not args.verify_only:
        parser.error("diverse parity requires a previously prepared complete index")
    if args.worker_script and not (args.verify_only and args.model_check):
        parser.error("historical worker requires verified restore and a callback receipt")
    archive, split, records, questions, _ = beir_development(args.data, args.name, {"panels": None}, 3 if diverse else 1,
                                                              defer_qrels=True)
    archive_sha256 = file_hash(archive)
    from ..project import project_root

    script = args.worker_script or project_root() / "tools/model_worker.py"
    check = read_json(args.model_check.read_bytes()) if args.model_check else None
    if check:
        require(check["status"] == "model_callbacks_verified" and file_hash(script) == check["model"]["worker_sha256"],
                "BEIR worker differs from the verified callback receipt")
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with Worker(args.worker_python.resolve(), script, args.models, args.log, args.device) as worker:
        require(not check or worker.provenance == check["model"], "BEIR verified runtime differs")
        result = install_index(args.data / "beir/index" / args.name, records, worker, archive_sha256,
                               build=not args.verify_only, storage_bytes=args.storage_bytes)
        if diverse:
            result["ranking_parity"] = ranking_parity(args.data / "beir/index" / args.name, records, questions, worker, result,
                                                       bounded_batches=args.parity == "wire-batches-top100")
        else:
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
    if args.out:
        retain(args.out, result)
    print(json.dumps(result, indent=2))
    return 0 if result["ranking_parity"]["exact"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
