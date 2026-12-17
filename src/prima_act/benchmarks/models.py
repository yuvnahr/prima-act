"""A private JSON-lines connection to a pinned, local inference environment."""
from collections import Counter
import os
from pathlib import Path
import subprocess
from threading import Condition, Thread
from time import perf_counter

from ..wire import encode, read_json, require
from .data import file_hash

ROLES = {"encoder", "reranker", "reader", "verifier"}
CALLBACK_SECONDS = 300
LARGE_INDEX_CALLBACK_SECONDS = 900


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
            self.log.write(b"Controller verified model files and is starting the worker profile.\n")
            self.log.flush()
            self.process = subprocess.Popen([str(python), "-u", str(script), str(manifest), device],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
                                            env=os.environ | {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
        except OSError:
            self.log.close()
            raise
        self._condition = Condition()
        self._pending = self._expired = None
        self._closed = False
        self._watchdog = Thread(target=self._watch_callback, name="prima-model-watchdog", daemon=True)
        self._watchdog.start()
        try:
            self.provenance["runtime"] = self.call("profile")
        except BaseException:
            self.close()
            raise
        self.start_seconds = perf_counter() - start
        self.indexed = set()

    def _watch_callback(self):
        with self._condition:
            while not self._closed:
                if self._pending is None:
                    self._condition.wait()
                    continue
                operation, deadline = self._pending
                remaining = deadline - perf_counter()
                if remaining > 0:
                    self._condition.wait(remaining)
                    continue
                self._expired = operation
                if self.process.poll() is None:
                    self.process.kill()
                return

    def call(self, operation, **inputs):
        message = encode(dict(op=operation, **inputs)) + b"\n"
        seconds = LARGE_INDEX_CALLBACK_SECONDS if operation == "index" and len(inputs.get("texts", ())) > 512 else CALLBACK_SECONDS
        with self._condition:
            if self._expired is not None:
                raise RuntimeError("model worker is unusable after a callback timeout")
            require(not self._closed and self._pending is None, "model callbacks require one open, serial connection")
            self._pending = operation, perf_counter() + seconds
            self._condition.notify()
        try:
            self.process.stdin.write(message)
            self.process.stdin.flush()
            line = self.process.stdout.readline()
        finally:
            with self._condition:
                self._pending = None
                self._condition.notify()
                if self._expired is not None:
                    raise TimeoutError(f"model callback {operation} exceeded its {seconds}-second response limit")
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
        # Preserve the sorted wire order and whole 32-record encoder batches.
        # A cold full corpus can exceed the watchdog for a single index call.
        keys = sorted(additions)
        for start in range(0, len(keys), 1024):
            batch = {key: additions[key] for key in keys[start:start + 1024]}
            self.call("index", texts=batch)
            self.indexed.update(batch)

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
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._condition.notify()
        self._watchdog.join(timeout=1)
        try:
            try:
                self.process.stdin.close()
            except BrokenPipeError:
                pass
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        finally:
            self.process.stdout.close()
            self.log.close()
            record_stage_resources(manifest_sha256=self.provenance["manifest_sha256"], device=self.provenance["device"],
                                   compute_ns=dict(self.compute), **({"timed_out_operation": self._expired} if self._expired else {}))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
