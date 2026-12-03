"""Bounded immutable setup shards for exact canonical document embeddings."""
import os
from pathlib import Path
from time import perf_counter_ns

from ..wire import digest, encode, read_json, require
from .certificate import PROFILE, VECTOR_BYTES, vector
from .data import validate_source

SLOTS = 64


def profile(model, records):
    return dict(schema=1, profile=PROFILE, model=model, documents=sorted({row["sha256"] for row in records}))


def prime(canonical, records, cache):
    """Populate a cell's independently replayable index from matching pinned bytes."""
    start = perf_counter_ns()
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    for record in records:
        validate_source(record)
    binding = profile(canonical.worker.provenance, records)
    identity = digest(encode(binding))
    target = cache / f"{int(identity[:8], 16) % SLOTS:02d}.json"
    hit = False
    reason = "new_shard"
    if target.is_file():
        try:
            require(not target.is_symlink() and target.stat().st_size <= VECTOR_BYTES, "invalid shard path or size")
            shard = read_json(target.read_bytes())
            if shard["identity"] == identity:
                documents = shard["vectors"]
                require(shard["binding"] == binding and documents.keys() == set(binding["documents"])
                        and shard["vector_sha256"] == digest(encode(documents)), "shard content differs")
                canonical.cache.update({key: vector(value) for key, value in documents.items()})
                canonical.evidence["documents"].update(documents)
                # Match the existing per-entry reservation, including the first delimiter.
                canonical.bytes = len(encode(canonical.evidence)) + int(bool(documents))
                require(canonical.bytes <= VECTOR_BYTES, "canonical cell exceeds its vector bound")
                hit, reason = True, "verified_shard"
            else:
                reason = "slot_occupied"
        except (OSError, ValueError, KeyError, TypeError):
            canonical.evidence["documents"].clear()
            canonical.cache.clear()
            canonical.bytes = len(encode(canonical.evidence))
            reason = "invalid_shard"
    if not hit:
        for start_at in range(0, len(records), 32):
            canonical.encode(records[start_at:start_at + 32], promote=True)
    documents = canonical.evidence["documents"]
    vector_sha256 = digest(encode(documents))
    payload = encode(dict(identity=identity, binding=binding, vectors=documents, vector_sha256=vector_sha256))
    stored = 0
    if reason == "new_shard" and len(payload) <= VECTOR_BYTES:
        pending = target.with_suffix(".pending")
        owned = False
        try:
            with pending.open("xb") as stream:
                owned = True
                stream.write(payload)
            os.link(pending, target)
            stored = len(payload)
        except FileExistsError:
            reason = "concurrent_creation"
        except OSError:
            reason = "atomic_storage_unavailable"
        finally:
            if owned:
                pending.unlink(missing_ok=True)
    return dict(schema=1, identity=identity, vector_sha256=vector_sha256, hit=hit, reason=reason,
                document_encodes=0 if hit else len(documents), stored_bytes=stored, setup_ns=perf_counter_ns() - start)
