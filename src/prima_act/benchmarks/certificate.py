"""Canonical retrieval inputs for the experimental cross-edit release contract."""
from base64 import b64decode, b64encode
from binascii import Error
from collections import Counter
from math import fsum, isfinite
from struct import unpack
from time import perf_counter_ns, process_time_ns

from ..wire import digest, encode, require
from .data import validate_source
from .packing import ORDERS, RANKED_CONTEXT
from .retrieval import FIXED

PROFILE = "cpu-singleton-f32-fsum-v1"
PANEL = "certificate-dev-v1"
DIMENSIONS = 384
MAX_ROUNDS = 8
BATCH_RECORDS = 4
VECTOR_BYTES = 8 * 1024 * 1024
PROOF_BYTES = 64 * 1024
MAX_PAIRS = 4096
POLICIES = (*FIXED, "prefix")
MODES = {"cert100", "certFixed", "refresh"}


def with_certificate(arm, mode="cert100", *, admission=None):
    """Enable an experimental release policy on a matched canonical strict arm."""
    result = dict(arm, scoring_profile=PROFILE, certificate_mode=mode)
    if admission is not None:
        result["certificate_admission"] = admission
    validate_arm(result)
    return result


def validate_arm(arm):
    profile = arm.get("scoring_profile")
    if arm.get("packing") == RANKED_CONTEXT:
        require(profile == PROFILE and arm.get("strict") is True and not arm.get("certificate_mode"),
                "ranked context requires canonical strict release without a certificate")
    if "candidate_order" in arm:
        require(not arm.get("certificate_mode") and arm.get("strict") is True and arm["candidate_order"] in ORDERS
                and arm.get("packing", "closure") in {"closure", "coalesced"}
                and (profile is not None or arm.get("retrieval") == "native_dense"),
                "experimental candidate ordering requires a dependency-closed strict arm")
    if profile is None:
        require(not any(key.startswith("certificate_") for key in arm), "certificate requires canonical retrieval")
        return False
    mode = arm.get("certificate_mode")
    require(profile == PROFILE and arm.get("strict") is True and arm.get("retrieval") in POLICIES
            and set(arm) <= {"strict", "retry", "retrieval", "recheck", "packing", "scoring_profile",
                             "certificate_mode", "certificate_admission", "serving_v2", "candidate_order"}
            and type(arm.get("retry")) is bool and type(arm.get("recheck")) is bool
            and arm.get("packing", "closure") in ("closure", "sentence", "coalesced", RANKED_CONTEXT)
            and ("certificate_mode" not in arm or mode in MODES), "unsupported canonical arm")
    if "certificate_admission" in arm:
        table = arm["certificate_admission"]
        require(mode in {"cert100", "certFixed"} and isinstance(table, dict)
                and set(table) == {"version", "final_ns", "bins"} and type(table["version"]) is int
                and table["version"] == 1 and type(table["final_ns"]) is int and table["final_ns"] >= 0
                and isinstance(table["bins"], dict)
                and all(key in {f"{state}:{n}" for state in ("hit", "miss") for n in range(1, BATCH_RECORDS + 1)}
                        and type(value) is int and value > 0 for key, value in table["bins"].items()),
                "invalid deadline admission table")
    return True


def configuration(arm, caps):
    if validate_arm(arm):
        limit = caps.get("certificate_pairs")
        require(type(limit) is int and 0 <= limit <= MAX_PAIRS, "invalid certificate pair cap")
        return dict(version=1, profile=PROFILE, max_rounds=MAX_ROUNDS, batch_records=BATCH_RECORDS,
                    vector_bytes=VECTOR_BYTES, proof_bytes=PROOF_BYTES, certificate_pairs=limit)
    return None


def key(record):
    return record["source_id"], record["revision"]


def finite(value):
    return type(value) in (int, float) and -2 <= value <= 2 and isfinite(value)


def vector(blob):
    require(type(blob) is str and len(blob) == DIMENSIONS * 16 // 3, "invalid canonical vector encoding")
    try:
        binary = b64decode(blob, validate=True)
    except (ValueError, Error) as exc:
        raise ValueError("invalid canonical vector encoding") from exc
    require(len(binary) == DIMENSIONS * 4 and b64encode(binary).decode("ascii") == blob,
            "invalid canonical vector dimensions")
    values = unpack(f"<{DIMENSIONS}f", binary)
    require(all(isfinite(value) for value in values) and 0.99999 <= fsum(x * x for x in values) <= 1.00001,
            "invalid canonical vector values or normalization")
    return values


def dot(query, document):
    # Products of binary32 operands are exact in binary64.
    return fsum(q * d for q, d in zip(query, document, strict=True))


def protected(attempt, arm, demand, visible):
    """Return the dependency depth only after checking the paid path and pool."""
    if demand.get("archive") or demand.get("as_of") or arm["retrieval"] not in POLICIES:
        return 0
    pool, scores = attempt.get("dense_pool"), attempt.get("dense_scores")
    if (not isinstance(pool, (list, tuple)) or not isinstance(scores, (list, tuple)) or
            len(pool) != 100 or len(scores) != 100 or not all(finite(score) for score in scores)
            or any(not isinstance(item, (list, tuple)) or len(item) != 2 or
                   any(type(part) is not str or not part for part in item) for item in pool)):
        return 0
    pool = list(map(tuple, pool))
    if (len({item[0] for item in pool}) != 100 or not set(pool) <= visible.keys()
            or list(zip(scores, pool)) != sorted(zip(scores, pool), key=lambda item: (-item[0], item[1]))):
        return 0
    retrieval = attempt.get("retrieval", {})
    depth = FIXED.get(arm["retrieval"], retrieval.get("target"))
    if (depth not in (32, 64, 68, 100) or retrieval.get("incomplete") is not False
            or retrieval.get("positions") != list(range(depth)) or attempt["approved"] is None
            or not attempt.get("confirmation", {}).get("approved") or not attempt.get("packed_records")
            or not attempt.get("canonical")):
        return 0
    return FIXED.get(arm["retrieval"], 100) if arm.get("certificate_mode") == "certFixed" else 100


def static_kind(event, source_ids):
    if set(event) != {"id", "arrival", "record"}:
        return "unsupported_edit"
    if event["record"]["source_id"] in source_ids:
        return "in_pool"
    return None


def verdict(score, floor):
    require(finite(score) and finite(floor), "invalid certificate comparison")
    return "below_floor" if score < floor else "entrant"


def event_evidence(event, sequence):
    record = event["record"]
    return dict(event=event["id"], sequence=sequence, source_id=record["source_id"], revision=record["revision"],
                sha256=record["sha256"], effective_at=record["effective_at"])


def latest(records, edits):
    visible = {record["source_id"]: record for record in sorted(records, key=lambda row: row["effective_at"])}
    for event in edits:
        visible[event["record"]["source_id"]] = event["record"]
    return {key(record): record for record in visible.values()}


class CanonicalRetrieval:
    def __init__(self, worker):
        self.worker = worker
        self.evidence = dict(version=1, profile=PROFILE, model=worker.provenance, queries={}, documents={})
        self.cache = {}
        self.bytes = len(encode(self.evidence))

    def encode(self, records, *, question=None, promote=False, work=None):
        preparation = perf_counter_ns()
        for record in records:
            validate_source(record)
        hashes = [record["sha256"] for record in records]
        missing = {record["sha256"]: record["text"] for record in records if record["sha256"] not in self.cache}
        if work is not None:
            work.update(document_encodes=len(missing), cache_hits=sum(h in self.cache for h in hashes),
                        query_encodes=int(question is not None), calls=int(bool(missing) or question is not None),
                        preprocessing_ns=perf_counter_ns() - preparation, validation_ns=0)
        begin = perf_counter_ns()
        try:
            blobs = self.worker.canonical_encode(question=question, texts=list(missing.values())) if (
                question is not None or missing) else []
        finally:
            if work is not None:
                work["worker_ipc_ns"] = perf_counter_ns() - begin
        start_validation = perf_counter_ns()
        try:
            require(isinstance(blobs, list) and len(blobs) == len(missing) + int(question is not None),
                    "canonical encoder returned an incomplete result")
            values = [vector(blob) for blob in blobs]
            query = None
            entries = []
            if question is not None:
                query = values.pop(0)
                entries.append(("queries", digest(question.encode()), blobs[0]))
            new = dict(zip(missing, values, strict=True))
            entries.extend(("documents", identity, blob) for identity, blob in zip(
                missing, blobs[int(question is not None):], strict=True))
            added = 0
            for role, identity, blob in entries:
                retained = self.evidence[role].get(identity)
                require(retained is None or retained == blob, "canonical encoder disagrees for an identical input")
                if retained is None:
                    added += len(encode({identity: blob})) - 1
            require(self.bytes + added <= VECTOR_BYTES, "canonical evidence byte limit")
            self.bytes += added
            for role, identity, blob in entries:
                self.evidence[role][identity] = blob
        finally:
            if work is not None:
                work["validation_ns"] = perf_counter_ns() - start_validation
        if promote:
            self.cache.update(new)
        return query, [new[h] if h in new else self.cache[h] for h in hashes]

    def rank(self, question, corpus, k):
        work = {}
        query, documents = self.encode(corpus, question=question, promote=True, work=work)
        scores = [dot(query, document) for document in documents]
        ranked = sorted(range(len(scores)), key=lambda i: (-scores[i], key(corpus[i])))[:k]
        query_id = digest(question.encode())
        binding = dict(query=query_id, vector_sha256=digest(self.evidence["queries"][query_id].encode()),
                       comparisons=len(corpus), work=work)
        return [(i, scores[i]) for i in ranked], binding

    def probe(self, binding, records, work):
        blob = self.evidence["queries"][binding["query"]]
        require(digest(blob.encode()) == binding["vector_sha256"], "captured query vector differs")
        query = vector(blob)
        _, documents = self.encode(records, work=work)
        return [dot(query, document) for document in documents]


def compute_delta(worker, before):
    return dict(getattr(worker, "compute", Counter()) - before)


class ReleaseCheck:
    def __init__(self, canonical, configuration, demand, attempt, arm, snapshot, visible, number, approval):
        self.canonical, self.demand, self.attempt, self.arm = canonical, demand, attempt, arm
        self.visible = visible
        self.depth = protected(attempt, arm, demand, visible) if canonical and approval else 0
        self.pool = list(map(tuple, attempt["dense_pool"][:self.depth])) if self.depth else []
        self.sources = {item[0] for item in self.pool}
        self.floor = attempt["dense_scores"][self.depth - 1] if self.depth else None
        self.covered = snapshot
        self.stop = None if self.depth else "no_pool"
        self.rounds = []
        captured = [[k, visible[k]["sha256"], visible[k]["effective_at"], score]
                    for k, score in zip(self.pool, attempt.get("dense_scores", ())) ]
        self.proof = dict(configuration=configuration, mode=arm["certificate_mode"], demand=demand["id"],
                          attempt=number, snapshot=snapshot, deadline=demand["deadline"], approval=approval,
                          canonical=attempt.get("canonical"), depth=self.depth, floor=self.floor,
                          pool_sha256=digest(encode(captured)), rounds=self.rounds)

    def extend(self, selected, sample, caps, account, now):
        after = self.covered
        mode = self.arm["certificate_mode"]
        rows = [event_evidence(event, after + i) for i, event in enumerate(selected, 1)]
        round_ = dict(sample=sample, after=after, through=after + len(rows), rows=rows, charged=0, work={},
                      predicted_ns=None, began_at=None, ended_at=None, stop=None, covered=after)
        self.rounds.append(round_)
        if mode == "refresh":
            unsupported = next((i for i, event in enumerate(selected) if static_kind(event, ()) is not None), None)
            if unsupported is None:
                self.visible = latest(self.visible.values(), selected)
                records = [self.visible[k] for k in sorted(self.visible)]
            else:
                records = []
                rows[unsupported]["kind"] = "unsupported_edit"
                self.stop = "unsupported_edit"
        else:
            records = []
            for event, row in zip(selected, rows, strict=True):
                kind = static_kind(event, self.sources)
                if kind:
                    row["kind"] = kind
                    self.stop = kind
                    records.clear()
                    break
                records.append(event["record"])
        if records:
            self.compare(round_, records, caps, account, now)
        round_.update(stop=self.stop, covered=self.covered)

    def compare(self, round_, records, caps, account, now):
        started = now()
        round_["precheck_at"] = started
        count = len(records)
        if started >= self.demand["deadline"]:
            self.stop = "deadline_before_probe"
            return
        if count > caps["certificate_pairs"] - account["certificate_pairs"]:
            self.stop = "pair_budget"
            return
        state = "hit" if all(record["sha256"] in self.canonical.cache for record in records) else "miss"
        round_["cache_state"] = state
        if table := self.arm.get("certificate_admission"):
            cost = table["bins"].get(f"{state}:{count}")
            round_["predicted_ns"] = cost + table["final_ns"] if cost is not None else None
            if cost is None or self.demand["deadline"] - started <= round_["predicted_ns"]:
                self.stop = "no_timing_bin" if cost is None else "admission_slack"
                return
        account["certificate_pairs"] += count
        round_.update(charged=count, began_at=started)
        before = getattr(self.canonical.worker, "compute", Counter()).copy()
        bytes_before = self.canonical.bytes
        cpu = process_time_ns()
        try:
            scores = self.canonical.probe(self.attempt["canonical"], records, round_["work"])
            require(len(scores) == count and all(finite(score) for score in scores), "invalid probe scores")
        except (ArithmeticError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            self.stop = "probe_error"
            round_["error"] = type(exc).__name__
            return
        finally:
            round_.update(ended_at=now(), controller_cpu_ns=process_time_ns() - cpu,
                          compute=compute_delta(self.canonical.worker, before),
                          vector_bytes=self.canonical.bytes - bytes_before)
        if self.arm["certificate_mode"] == "refresh":
            ranking = sorted(zip(map(key, records), scores, strict=True), key=lambda item: (-item[1], item[0]))[:100]
            expected = list(zip(self.pool, self.attempt["dense_scores"][:self.depth], strict=True))
            round_["refresh_sha256"] = digest(encode(ranking))
            if ranking[:self.depth] != expected:
                self.stop = "refresh_difference"
            else:
                self.covered = round_["through"]
        else:
            for row, score in zip(round_["rows"], scores):
                row.update(score=score, kind=verdict(score, self.floor))
            for row in round_["rows"]:
                if row.get("kind") != "below_floor":
                    self.stop = row["kind"]
                    break
                self.covered = row["sequence"]
