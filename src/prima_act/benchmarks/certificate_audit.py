"""Replay retained vector evidence and exhaustively rebuild accepted visibility."""
from collections import Counter
from heapq import nsmallest
from math import fsum

from ..wire import digest, encode, require
from .authority import DENIED
from .certificate import BATCH_RECORDS, MAX_ROUNDS, PROFILE, PROOF_BYTES, VECTOR_BYTES, configuration, finite, key, latest, vector
from .data import valid_citation, validate_source
from .retrieval import FIXED, rerank


class CertificateAudit:
    def __init__(self, trace, records, events, arm, caps):
        self.config = configuration(arm, caps)
        require(self.config is not None and records is not None and
                encode(trace.get("certificate_configuration")) == encode(self.config)
                and encode(trace.get("certificate_arm")) == encode(arm) and encode(trace.get("certificate_caps")) == encode(caps),
                "canonical trace configuration differs")
        evidence = trace["canonical_evidence"]
        require(set(evidence) == {"version", "profile", "model", "queries", "documents"} and
                type(evidence["version"]) is int and evidence["version"] == 1 and evidence["profile"] == PROFILE
                and len(encode(evidence)) <= VECTOR_BYTES, "invalid canonical evidence schema or capacity")
        self.records, self.arm, self.caps = records, arm, caps
        self.evidence = evidence
        self.queries = {identity: vector(blob) for identity, blob in evidence["queries"].items()}
        self.documents = {identity: vector(blob) for identity, blob in evidence["documents"].items()}
        known, revisions = {}, set()
        for record in [*sorted(records, key=lambda row: row["effective_at"]), *(event["record"] for event in events)]:
            validate_source(record)
            identity, revision = key(record)
            require((identity, revision) not in revisions and
                    (identity not in known or known[identity] < record["effective_at"]), "non-advancing public revision")
            known[identity] = record["effective_at"]
            revisions.add((identity, revision))
        require(self.documents.keys() <= {row["sha256"] for row in records} | {e["record"]["sha256"] for e in events},
                "canonical vector is unbound to public text")
        self.cache = {record["sha256"] for record in records}
        require(self.cache <= self.documents.keys(), "missing canonical initial document evidence")
        self.retained = self.cache.copy()
        self.seen_queries = set()
        self.reference = []
        self.adaptive = []

    def score(self, identity, record):
        q = self.queries[identity]
        d = self.documents[record["sha256"]]
        return fsum(q[i] * value for i, value in enumerate(d))

    def ranking(self, identity, current):
        return nsmallest(100, ((source_key, self.score(identity, record)) for source_key, record in current.items()),
                         key=lambda item: (-item[1], item[0]))

    def attempt(self, attempt, demand, check, slices, events, charges_before):
        require(not demand.get("archive") and not demand.get("as_of"), "canonical audit requires latest-only visibility")
        snapshot, accepted = check["snapshot"], check["accepted"]
        original = latest(self.records, events[:snapshot])
        identity = digest(demand["question"].encode())
        binding = attempt["canonical"]
        require(identity in self.queries and binding["query"] == identity
                and binding["vector_sha256"] == digest(self.evidence["queries"][identity].encode())
                and binding["comparisons"] == len(original), "canonical query or corpus binding differs")
        self.seen_queries.add(identity)
        hashes = [record["sha256"] for record in original.values()]
        self.check_work(binding["work"], hashes, query=True)
        self.cache.update(hashes)
        self.retained.update(hashes)
        capture = self.ranking(identity, original)
        require(all(finite(score) for score in attempt["dense_scores"]) and
                capture == list(zip(map(tuple, attempt["dense_pool"]), attempt["dense_scores"], strict=True)),
                "captured canonical ranking differs from exhaustive reconstruction")
        mode = self.arm.get("certificate_mode")
        needed = (mode and snapshot < accepted and check["artifact_sha256"] and check["time"] < demand["deadline"]
                  and check.get("authority") not in DENIED)
        if "release_proof" not in attempt:
            require(not needed and not slices and not attempt["charges"].get("certificate_pairs") and
                    "proof_sha256" not in check, "missing required retrieval-invariance receipt")
            return False
        require(mode and snapshot < accepted and check["artifact_sha256"], "unexpected retrieval-invariance receipt")
        paid = attempt.get("retrieval", {})
        planned = FIXED.get(self.arm["retrieval"], paid.get("target"))
        eligible = (len(capture) == 100 and planned in (32, 64, 68, 100) and paid.get("incomplete") is False
                    and paid.get("positions") == list(range(planned)) and attempt.get("confirmation", {}).get("approved") is True
                    and bool(attempt.get("packed_records")))
        depth = (planned if mode == "certFixed" and self.arm["retrieval"] in FIXED else 100) if eligible else 0
        prefix = capture[:depth]
        proof = attempt["release_proof"]
        floor = prefix[-1][1] if prefix else None
        require(set(proof) == {"configuration", "mode", "demand", "attempt", "snapshot", "deadline", "approval",
                               "canonical", "depth", "floor", "pool_sha256", "rounds"}
                and encode(proof["configuration"]) == encode(self.config) and proof["mode"] == mode and proof["canonical"] == binding
                and proof["demand"] == demand["id"] and proof["attempt"] == check["attempt"]
                and proof["deadline"] == demand["deadline"] and proof["snapshot"] == snapshot
                and proof["approval"] == check["artifact_sha256"] and type(proof["depth"]) is int and proof["depth"] == depth
                and proof["floor"] == floor and (floor is None or finite(proof["floor"]))
                and proof["pool_sha256"] == digest(encode([[k, original[k]["sha256"], original[k]["effective_at"], score]
                                                         for k, score in prefix]))
                and len(encode(proof)) <= PROOF_BYTES
                and check["proof_sha256"] == digest(encode(proof)), "release proof binding differs")
        covered, stop, charged = snapshot, None if eligible else "no_pool", 0
        previous_end = attempt["started_at"]
        for row, sample in zip(proof["rounds"], slices, strict=True):
            require(stop is None and previous_end <= sample["time"] < demand["deadline"]
                    and sample["applied"] == snapshot and sample["after"] == covered < sample["accepted"]
                    and row["sample"] == sample["order"] and row["after"] == covered
                    and row["through"] == sample["through"] == min(sample["accepted"], covered + BATCH_RECORDS),
                    "invalid certificate resample slice")
            covered, stop, spent, previous_end = self.round(row, sample, events, prefix, identity, floor,
                                                            demand["deadline"], charges_before + charged)
            charged += spent
        count = len(slices)
        require(count <= MAX_ROUNDS and previous_end <= check["time"] and check["covered"] == covered
                and charged == attempt["charges"].get("certificate_pairs", 0), "certificate charges or timing differ")
        if count:
            compute = Counter(attempt.get("compute", {}))
            for row in proof["rounds"]:
                compute.update(row.get("compute", {}))
            require(dict(compute) == attempt["release_compute"], "certificate compute delta differs")
        reason = ("deadline" if check["time"] >= demand["deadline"] else
                  "authority_refused" if check.get("authority") in DENIED else "applied_changed" if check["applied"] != snapshot
                  else stop or ("covered" if covered == accepted else "round_limit" if count == MAX_ROUNDS else None))
        success = reason == "covered"
        require(reason is not None and check["stop"] == reason and
                check["contract"] == ("retrieval-invariance-v1" if success else "global-strict"),
                "release proof disposition differs from accepted coverage")
        current = latest(self.records, events[:accepted])
        rebuild = None
        if all(record["sha256"] in self.documents for record in current.values()):
            rebuild = self.ranking(identity, current)
        if success:
            require(rebuild is not None and rebuild[:depth] == prefix, "full accepted rebuild contradicts release proof")
            positions, logits = paid["positions"], paid["logits"]
            inputs = [original[capture[i][0]] for i in positions]
            refreshed = [current[rebuild[i][0]] for i in positions]
            require(refreshed == inputs, "paid reranker input changed at accepted frontier")
            scores = dict(zip(positions, logits, strict=True))
            repeated = rerank([s for _, s in rebuild], [k for k, _ in rebuild], self.arm["retrieval"], paid["pairs"],
                              lambda batch: [scores[i] for i in batch])
            require(encode(repeated) == encode(paid) and all(valid_citation(span, current) for span in attempt["packed_records"]),
                    "accepted reranking or packed evidence differs")
            self.reference.append(dict(demand=demand["id"], attempt=check["attempt"], accepted=accepted, depth=depth,
                                       full_pool_changed=capture != rebuild, first_difference=None,
                                       paid_inputs_sha256=digest(encode(inputs)), prompt_sha256=attempt["prompt_sha256"],
                                       packed_sha256=digest(encode(attempt["packed_records"]))))
        if self.arm["retrieval"] == "prefix" and eligible:
            self.adaptive.append(dict(demand=demand["id"], attempt=check["attempt"], accepted=accepted,
                                      **adaptive_path(capture, rebuild, paid)))
        return success

    def check_work(self, work, hashes, *, query=False):
        misses = len(set(hashes) - self.cache)
        expected = dict(document_encodes=misses, cache_hits=sum(h in self.cache for h in hashes),
                        query_encodes=int(query), calls=int(query or bool(misses)))
        timings = {"worker_ipc_ns", "preprocessing_ns", "validation_ns"}
        require(set(work) == expected.keys() | timings and
                all(type(work.get(k)) is int and work[k] == value for k, value in expected.items()) and
                all(type(work[k]) is int and work[k] >= 0 for k in timings), "canonical encoder work differs")

    def round(self, row, sample, events, prefix, identity, floor, deadline, used):
        after, through = row["after"], row["through"]
        batch = events[after:through]
        actual = row["rows"]
        require(len(actual) == len(batch), "certificate round does not cover its captured slice")
        sources = {k[0] for k, _ in prefix}
        refresh = self.arm["certificate_mode"] == "refresh"
        selected, expected, stop = [], [], None
        for sequence, event in enumerate(batch, after + 1):
            record = event["record"]
            fact = {field: record[field] for field in ("source_id", "revision", "sha256", "effective_at")}
            expected.append(dict(fact, event=event["id"], sequence=sequence))
            if stop is None:
                impact = ("unsupported_edit" if set(event) != {"arrival", "id", "record"} else
                          "in_pool" if not refresh and record["source_id"] in sources else None)
                if impact:
                    expected[-1]["kind"] = stop = impact
                else:
                    selected.append(record)
        if refresh:
            current = latest(self.records, events[:through])
            selected = list(current.values()) if not stop else []
        elif stop:
            selected.clear()
        count, spent, end, covered = len(selected), 0, sample["time"], after
        if selected:
            start = row["precheck_at"]
            require(type(start) is int and end <= start, "certificate dispatch predates slice")
            end = start
            if start >= deadline:
                stop = "deadline_before_probe"
            elif count > self.caps["certificate_pairs"] - used:
                stop = "pair_budget"
            else:
                hashes = [record["sha256"] for record in selected]
                cache = "hit" if all(h in self.cache for h in hashes) else "miss"
                require(row["cache_state"] == cache, "certificate cache class differs")
                table = self.arm.get("certificate_admission")
                bound = table["bins"].get(f"{cache}:{count}") if table else None
                prediction = bound + table["final_ns"] if bound is not None else None
                require(row["predicted_ns"] == prediction, "certificate admission prediction differs")
                if table and (prediction is None or deadline - start <= prediction):
                    stop = "no_timing_bin" if prediction is None else "admission_slack"
                else:
                    spent, end = count, row["ended_at"]
                    require(start == row["began_at"] and type(end) is int and end >= start, "invalid paid probe timestamps")
                    require(set(row["compute"]) <= {"canonical_encode_cpu_ns"} and all(
                        type(value) is int and value >= 0 for value in row["compute"].values()) and
                        type(row["vector_bytes"]) is int and 0 <= row["vector_bytes"] <= VECTOR_BYTES and
                        type(row["controller_cpu_ns"]) is int and row["controller_cpu_ns"] >= 0,
                        "invalid probe resource evidence")
                    if "error" in row:
                        require(row["error"] in {"ArithmeticError", "OverflowError", "KeyError", "OSError", "BrokenPipeError",
                                                 "RuntimeError", "TypeError", "ValueError"}, "invalid probe error")
                        if row["work"]:
                            self.check_work(row["work"], hashes)
                        require(row["vector_bytes"] == 0, "failed probe retained vectors")
                        stop = "probe_error"
                    else:
                        self.check_work(row["work"], hashes)
                        new = set(hashes) - self.retained
                        require(row["vector_bytes"] == sum(len(encode({h: self.evidence["documents"][h]})) - 1 for h in new),
                                "retained probe bytes differ from the vector store")
                        self.retained.update(new)
                        if refresh:
                            rebuilt = self.ranking(identity, current)
                            require(row["refresh_sha256"] == digest(encode(rebuilt)), "paid refresh ranking differs")
                            stop = None if rebuilt[:len(prefix)] == prefix else "refresh_difference"
                            covered = through if not stop else after
                        else:
                            for item, record in zip(expected, selected):
                                score = self.score(identity, record)
                                item.update(score=score, kind="below_floor" if score < floor else "entrant")
                            for item in expected:
                                if item.get("kind") != "below_floor":
                                    stop = item["kind"]
                                    break
                                covered = item["sequence"]
        if not spent:
            require(row["began_at"] is None and row["ended_at"] is None and row["work"] == {} and
                    not {"error", "compute", "refresh_sha256", "vector_bytes", "controller_cpu_ns"} & row.keys(),
                    "unpaid probe contains work")
        require(encode(actual) == encode(expected) and type(row["charged"]) is int and row["charged"] == spent
                and row["covered"] == covered and row["stop"] == stop, "certificate row, score, charge or stop differs")
        return covered, stop, spent, end


def adaptive_path(capture, rebuilt, paid):
    if rebuilt is None:
        return dict(result="unknown_vectors", full_pool_changed=None)
    changed = capture != rebuilt
    keys = [k for k, _ in rebuilt]
    retained = dict(zip(paid["positions"], paid["logits"], strict=True))

    def observe(batch):
        if any(i not in retained or rebuilt[i][0] != capture[i][0] for i in batch):
            raise LookupError
        return [retained[i] for i in batch]

    try:
        result = rerank([s for _, s in rebuilt], keys, "prefix", 100, observe)
    except LookupError:
        return dict(result="unobserved_logits", full_pool_changed=changed)
    same = result["positions"] == paid["positions"] and encode(result["ranking"]) == encode(paid["ranking"])
    return dict(result="same_paid_path" if same else "decision_changed", full_pool_changed=changed,
                probabilities=[entry["probability"] for entry in result["decisions"]])
