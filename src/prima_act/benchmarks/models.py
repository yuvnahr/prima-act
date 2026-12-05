"""A private JSON-lines connection to a pinned, local inference environment."""
from collections import Counter
import os
from pathlib import Path
import subprocess
from time import perf_counter

from ..wire import encode, read_json, require
from .data import file_hash

ROLES = {"encoder", "reranker", "reader", "verifier"}


def record_stage_resources(**row):
    if resources := os.environ.get("PRIMA_STAGE_RESOURCES"):
        with Path(resources).open("ab") as stream:
            stream.write(encode(row) + b"\n")


class Worker:
    def __init__(self, python, script, manifest, log, device):
        manifest = Path(manifest).resolve()
        spec = read_json(manifest.read_bytes())
        require(set(spec["models"]) == ROLES, "model manifest must pin all four roles")
        for model in spec["models"].values():
            directory = manifest.parent / model["directory"]
            require(model["files"] and all(file_hash(directory / name) == value for name, value in model["files"].items()),
                    f"model files differ from manifest: {directory}")
            require({p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()}
                    == model["files"].keys(), f"unregistered model files: {directory}")
        self.provenance = dict(manifest_sha256=file_hash(manifest), worker_sha256=file_hash(script), device=device)
        self.compute = Counter()
        self.log = Path(log).open("xb")
        start = perf_counter()
        try:
            self.process = subprocess.Popen([str(python), "-u", str(script), str(manifest), device],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
                                            env=os.environ | {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
        except OSError:
            self.log.close()
            raise
        try:
            self.provenance["runtime"] = self.call("profile")
        except BaseException:
            self.close()
            raise
        self.start_seconds = perf_counter() - start
        self.indexed = set()

    def call(self, operation, **inputs):
        self.process.stdin.write(encode(dict(op=operation, **inputs)) + b"\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(f"model worker exited during {operation}; see its stderr log")
        result = read_json(line)
        self.compute.update(result.get("compute", {}))
        if "error" in result:
            raise RuntimeError(f"model operation {operation} failed: {result['error']}")
        return result["result"]

    def canonical_encode(self, *, question=None, texts=()):
        return self.call("canonical_encode", question=question, texts=list(texts))

    def prepare(self, records, *, reset=False):
        if reset:
            visible = {record["sha256"] for record in records}
            self.call("retain", identities=sorted(visible))
            self.indexed.intersection_update(visible)
        additions = {record["sha256"]: record["text"] for record in records
                     if record["sha256"] not in self.indexed}
        if additions:
            self.call("index", texts=additions)
            self.indexed.update(additions)

    def rank(self, question, records, k):
        self.prepare(records)
        return self.call("rank", question=question, indices=[record["sha256"] for record in records], k=k)

    def rerank(self, question, texts, *, details=False):
        return self.call("rerank", question=question, texts=texts, details=details)

    def count(self, prompt):
        return self.call("count", prompt=prompt)

    def reader_ids(self, prompt):
        return self.call("reader_ids", prompt=prompt)

    def generate(self, prompt, max_new_tokens, *, expected_ids=None):
        inputs = {} if expected_ids is None else {"expected_ids": expected_ids}
        return self.call("generate", prompt=prompt, max_new_tokens=max_new_tokens, **inputs)

    def entailment(self, premise, claims):
        return self.call("entailment", premise=premise, claims=claims)

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()
            self.log.close()
        record_stage_resources(manifest_sha256=self.provenance["manifest_sha256"], device=self.provenance["device"],
                               compute_ns=dict(self.compute))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
