"""The live evidence path shared by pilot, release and component experiments."""
from collections import Counter
from dataclasses import asdict
from functools import lru_cache
from math import isfinite
from time import perf_counter_ns

from .._vendor.runtime import Source
from ..native import Usage, WIRE_CAP
from ..wire import digest, encode, read_json, require
from .certificate import CanonicalRetrieval, validate_arm
from .data import citation, normalize, valid_citation
from .embedding_cache import prime
from .packing import candidates as packing_candidates, select as select_evidence, utilities as packing_utilities
from .retrieval import Lexical, reciprocal_rank, rerank
from .serving_v2 import (ALTERNATE, REPAIR, alternate_prompt, can_reserve_alternate, diagnosis, exact_reader_binding,
                         exact_reply, policy as serving_policy, reader_binding, repair_reason, retrieval_binding,
                         retrieval_disposition, reused_reply)

INSTRUCTION = ('\nReturn just JSON with "answer" (string), "claims" (a list of short factual statements supporting '
               'the answer), and "citations" (a list of evidence labels, e.g. ["E1"]). '
               'Return answer UNKNOWN with empty lists if the evidence is insufficient.')
DIAGNOSTICS = ["public_citations"]
FINALS = ["identity", "citations", "joint_entailment"]
LIMITS = dict(pairs=200, prompt_tokens=1024, output_tokens=192, reader_calls=4, work=100,
              applications=12, verifications=30, primitives=50, bytes=120000)
ARMS = {
    "A": dict(retrieval="full100", recheck=False, strict=False, retry=False),
    "B": dict(retrieval="full100", recheck=False, strict=True, retry=True),
    "C": dict(retrieval="prefix", recheck=True, strict=True, retry=True),
    "D": dict(retrieval="probe68", recheck=True, strict=True, retry=True),
    "Full100": dict(retrieval="full100", recheck=False, strict=True, retry=True),
}


def parse_candidate(reply, selected, request, frontier):
    try:
        value = read_json(reply.strip())
        require(isinstance(value, dict) and value.keys() == {"answer", "claims", "citations"}
                and isinstance(value["answer"], str) and value["answer"].strip()
                and all(isinstance(value[key], list) and all(isinstance(v, str) and v.strip() for v in value[key])
                        for key in ("claims", "citations")), "reader response has invalid fields")
        require(len(set(value["citations"])) == len(value["citations"]), "reader repeated a citation")
        cited = [selected[label] for label in value["citations"]]
    except (KeyError, TypeError, ValueError):
        return dict(request=request, frontier=frontier, answer="UNKNOWN", claims=[], citations=[])
    return dict(request=request, frontier=frontier, answer=value["answer"].strip(), claims=value["claims"], citations=cited)


def entailment_pass(worker, question, artifact, threshold):
    premise = "\n".join(span["text"] for span in artifact["citations"])
    claims = artifact["claims"]
    answer_in_claim = any(normalize(artifact["answer"]) in normalize(claim) for claim in claims)
    joint = " ".join(claims) if claims else f"Question: {question}\nAnswer: {artifact['answer']}"
    hypotheses = [joint, *artifact["claims"]]
    scores = worker.entailment(premise, hypotheses)
    require(len(scores) == len(hypotheses) and all(isfinite(value) and 0 <= value <= 1 for value in scores),
            "invalid entailment probabilities")
    return answer_in_claim and all(score >= threshold for score in scores), scores


class Serving:
    def __init__(self, worker, native=None, *, output_cap=48, entailment_threshold=0.5, embedding_cache=None):
        require(type(output_cap) is int and output_cap > 0, "invalid reader output cap")
        require(0 <= entailment_threshold <= 1, "invalid entailment threshold")
        self.worker = worker
        self.native = native
        self.output_cap = output_cap
        self.entailment_threshold = entailment_threshold
        self.count = lru_cache(maxsize=4096)(lambda prompt: worker.count(prompt + INSTRUCTION))
        self.lexical = None
        self.visible = None
        self.canonical = None
        self.embedding_cache = embedding_cache
        self.embedding_setup = None

    def prepare_cell(self, records):
        self.count.cache_clear()
        self.visible = None
        self.canonical = None
        if hasattr(self.worker, "prepare"):
            self.worker.prepare(records, reset=True)

    def prepare_canonical(self, records, arm):
        require(validate_arm(arm), "canonical cell needs an explicit scoring profile")
        self.count.cache_clear()
        self.visible = None
        self.canonical = CanonicalRetrieval(self.worker)
        self.embedding_setup = None
        if self.embedding_cache:
            self.embedding_setup = prime(self.canonical, records, self.embedding_cache)
        else:
            for start in range(0, len(records), 32):
                self.canonical.encode(records[start:start + 32], promote=True)
        return self.canonical

    def attempt(self, demand, records, frontier, arm, caps, account, barrier=lambda _phase: None, *, previous=None):
        question, request = demand["question"], demand["id"]
        v2 = serving_policy(arm)
        reuse_policy = v2.get("reuse_policy") if v2 else None
        if reuse_policy:
            require(not demand.get("archive") and not demand.get("as_of"), "versioned reuse is latest-only")
        timing = {}
        trace = dict(frontier=frontier, stages_ns=timing, batches=[], candidates=[], charges={})
        used = Counter()
        compute = getattr(self.worker, "compute", Counter())
        initial_compute = compute.copy()

        def charge(key, value):
            require(type(value) is int and 0 <= value <= caps[key] - account[key] - used[key],
                    f"attempt exceeded remaining {key}")
            used[key] += value

        def measure(stage, operation, *args, **kwargs):
            begin = perf_counter_ns()
            try:
                return operation(*args, **kwargs)
            finally:
                timing[stage] = timing.get(stage, 0) + perf_counter_ns() - begin

        def complete(reason, artifact=None):
            account.update(used)
            trace.update(reason=reason, charges=dict(used), approved=artifact, compute=dict(compute - initial_compute))
            return trace

        barrier("pre_retrieval")
        keys = sorted(records)
        corpus = [records[key] for key in keys]
        require(corpus, "no visible evidence corpus")
        if arm.get("scoring_profile"):
            require(self.canonical is not None, "canonical retrieval was not prepared")
            dense, trace["canonical"] = measure("dense", self.canonical.rank, question, corpus, min(100, len(corpus)))
        else:
            if (not v2 or not v2["efficient"] or arm["retrieval"] in {"hybrid", "probe68"}) and self.visible is not records:
                self.lexical = measure("lexical_index", Lexical, corpus)
                self.visible = records
            dense = measure("dense", self.worker.rank, question, corpus, min(100, len(corpus)))
        indices = [position for position, _ in dense]
        require(len(indices) == min(100, len(keys)) and len(set(indices)) == len(indices)
                and all(type(i) is int and 0 <= i < len(keys) for i in indices), "invalid dense worker ranking")
        pool = [keys[i] for i in indices]
        trace.update(dense_pool=pool, dense_scores=[value for _, value in dense])
        policy = arm["retrieval"]
        reusable = None
        if v2 and v2["strict_reuse"]:
            binding = None if reuse_policy == "reader-only-v2" else measure(
                "reuse_retrieval_inputs", retrieval_binding, demand, records, arm,
                self.worker.provenance, pool, trace["dense_scores"])
            trace["reuse_inputs"] = binding
            if previous is not None:
                require(previous["outcome"] == "stale_frontier" and previous["frontier"] < frontier
                        and (previous["approved"] or previous["reason"] == "stale_before_reader"),
                        "reuse needs a rejected stale attempt and a fresh snapshot")
                if binding and binding == previous.get("reuse_inputs") and not previous["retrieval"]["incomplete"]:
                    reusable = previous
                trace["reuse"] = dict(version=1, source_frontier=previous["frontier"],
                                      source_approval_sha256=digest(encode(previous["approved"])) if previous["approved"] else None,
                                      retrieval_sha256=binding, reused_pairs=0)
                if reuse_policy:
                    trace["reuse"].update(version=2, policy=reuse_policy, demand=request,
                                          source_retrieval_sha256=previous.get("reuse_inputs"),
                                          retrieval_decision="stage_disabled" if reuse_policy == "reader-only-v2" else
                                          retrieval_disposition(binding, previous))
        if policy in ("native_dense", "hybrid"):
            ranking = pool[:10] if policy == "native_dense" else reciprocal_rank(pool, self.lexical.rank(question))
        else:
            if len(pool) != 100:
                return complete("insufficient_real_candidates")
            tail = measure("lexical_tail", self.lexical.tail, question, pool) if policy == "probe68" else ()
            trace["tail"] = tail

            def charged(batch):
                charge("pairs", len(batch))
                trace["batches"].append(batch)

            def score(batch):
                return measure("rerank", self.worker.rerank, question, [records[pool[i]]["text"] for i in batch])

            if reusable:
                retained = reusable["retrieval"]
                logits = dict(zip(retained["positions"], retained["logits"], strict=True))
                retrieval = measure("reuse_rerank", rerank, trace["dense_scores"], pool, policy, retained["pairs"],
                                    lambda batch: [logits[i] for i in batch], tail=tail)
                trace["reuse"]["reused_pairs"] = retrieval["pairs"]
            else:
                retrieval = rerank(trace["dense_scores"], pool, policy, caps["pairs"] - account["pairs"], score,
                                   tail=tail, charged=charged)
            trace["retrieval"] = retrieval
            if retrieval["incomplete"]:
                return complete("pair_budget")
            ranking = retrieval["ranking"]
        trace["ranking"] = ranking
        barrier("post_retrieval")
        sources = [Source(f"S{i}", key[0], key[1], records[key]["text"]) for i, key in enumerate(ranking)]
        packing = arm.get("packing", "closure")
        atoms, graph = packing_candidates(sources, arm.get("candidate_order"), method=packing)
        scores = packing_utilities(question, sources, atoms, packing)
        count = self.count
        if arm.get("scoring_profile") or "candidate_order" in arm:
            trace["packing_token_counts"] = tape = []

            def count(text):
                tokens = self.count(text)
                require(type(tokens) is int and tokens >= 0, "invalid packing token count")
                tape.append([digest(text.encode()), tokens])
                return tokens

        packed = measure("packing", select_evidence, question, sources, atoms, graph, scores, caps["prompt_tokens"], count, packing)
        trace["packing"] = dict(tokens=packed["tokens"], selected=packed["selected"], status=packed["status"],
                                atoms=[asdict(atom) for atom in atoms], graph={str(k): sorted(v) for k, v in graph.items()},
                                utility=scores, method=packing)
        if "candidate_order" in arm:
            trace["packing"]["candidate_order"] = arm["candidate_order"]
        barrier("post_selection")
        if packed["status"] != "selected_unverified":
            return complete(packed["status"])
        selected = {record["label"]: citation(records[record["source_id"], record["version"]],
                                              record["start"], record["end"]) for record in packed["records"]}
        trace["packed_records"] = list(selected.values())
        prompt = packed["prompt"] + INSTRUCTION
        trace["prompt_sha256"] = digest(prompt.encode("utf-8"))
        trace["prompt"] = prompt
        expected_tokens = packed["tokens"]
        artifacts, replies = [], []
        mode = v2["generation"] if v2 else "eager"
        if v2:
            trace["generation_v2"] = dict(decision=None, diagnostics=[], admission=[], winner=None)

        def generate(candidate_prompt, expected_tokens, *, estimate=0, repair=None):
            output_budget = min(self.output_cap, caps["output_tokens"] - account["output_tokens"] - used["output_tokens"])
            binding = None
            reused = None
            ids = None
            extra = {}
            if reuse_policy in {"independent-v2", "reader-only-v2"} and expected_tokens <= caps["prompt_tokens"]:
                ids = measure("reuse_reader_tokenize", self.worker.reader_ids, candidate_prompt)
                binding = measure("reuse_reader_binding", exact_reader_binding, demand, candidate_prompt,
                                  output_budget, expected_tokens, ids, trace["packed_records"],
                                  self.worker.provenance, len(replies), repair)
                reused, disposition = measure("reuse_reader_lookup", exact_reply, previous, len(replies), binding)
                extra = dict(token_ids=ids, binding=binding, reuse_decision=disposition)
            elif v2 and v2["strict_reuse"] and not reuse_policy:
                binding = measure("reuse_reader_binding", reader_binding, candidate_prompt, output_budget,
                                  expected_tokens, trace["packed_records"], self.worker.provenance)
                reused = measure("reuse_reader_lookup", reused_reply, reusable, len(replies), binding)
            denial = ("prompt_budget" if expected_tokens > caps["prompt_tokens"] else
                      "reader_budget" if not reused and (output_budget == 0 or
                      account["reader_calls"] + used["reader_calls"] == caps["reader_calls"]) else None)
            if v2:
                sample = barrier(f"reader_admission_{len(replies)}")
                tick, accepted = sample if isinstance(sample, tuple) else (sample, None)
                if tick is not None and tick + (0 if reused else estimate) >= demand["deadline"]:
                    denial = denial or "reader_slack"
                if accepted is not None and accepted != frontier:
                    denial = denial or "stale_before_reader"
                if accepted is not None:
                    extra["accepted"] = accepted
                trace["generation_v2"]["admission"].append(
                    dict(tick=tick, prompt_tokens=expected_tokens, output_cap=output_budget, denial=denial, **extra))
            if denial:
                return denial
            if reused:
                generated = reused
            else:
                charge("reader_calls", 1)
                if v2 and v2.get("journal_reader"):
                    barrier(f"paid_reader_{len(replies)}")
                try:
                    kwargs = {} if ids is None else {"expected_ids": ids}
                    generated = measure("reader", self.worker.generate, candidate_prompt, output_budget, **kwargs)
                except (OSError, RuntimeError) as exc:
                    if not v2 or not v2.get("journal_reader"):
                        raise
                    trace["reader_error"] = dict(index=len(replies), exception=type(exc).__name__)
                    return "reader_error"
                charge("output_tokens", generated["output_tokens"])
            require(generated["input_tokens"] == expected_tokens, "reader prompt token count differs from packing")
            require(type(generated["output_tokens"]) is int and 0 <= generated["output_tokens"] <= output_budget,
                    "reader exceeded the requested output cap")
            if binding:
                generated = generated | {"binding": binding}
            replies.append(generated | {"prompt": candidate_prompt})
            artifacts.append(parse_candidate(generated["text"], selected, request, frontier))
            if v2:
                trace["generation_v2"]["diagnostics"].append(diagnosis(generated, selected, output_budget))
            return None

        denial = generate(prompt, expected_tokens)
        if not denial and mode == "eager":
            alternate = prompt + ALTERNATE
            denial = generate(alternate, measure("packing", self.worker.count, alternate))
        if v2:
            generation = trace["generation_v2"]
            generation["decision"] = denial or ("eager" if mode == "eager" else "one_only" if mode == "one" else None)
        trace.update(candidates=artifacts, reader=replies)
        if not artifacts:
            return complete(denial or "reader_budget")
        control = arm.get("confirmation_control")
        require(control is None or control in ("sham", "recheck"), "unknown matched confirmation control")
        modes = (False, True) if control else (arm["recheck"] and not (v2 and v2["efficient"]),)
        decisions = []

        def alternative(spent, observations):
            reason = repair_reason(generation["diagnostics"][0], observations)
            generation["first_rejection"] = reason
            if reason not in REPAIR:
                generation["decision"] = reason
                return None
            left = {key: remaining[key] - spent[key] for key in Usage.keys}
            if not can_reserve_alternate(left, artifacts[0], DIAGNOSTICS, FINALS):
                generation["decision"] = "confirmation_budget"
                return None
            alternate = alternate_prompt(prompt, mode, reason)
            refusal = generate(alternate, measure("packing", self.worker.count, alternate),
                               estimate=v2["min_reader_ns"], repair=reason)
            if refusal:
                generation["decision"] = refusal
                return None
            candidate = encode(artifacts[1])
            generation["decision"] = ("alternate_wire_limit" if len(candidate) > WIRE_CAP else
                                      "duplicate_alternate" if artifacts[0] == artifacts[1] else "alternate")
            return candidate if generation["decision"] == "alternate" else None

        for recheck in modes:
            remaining = {key: caps[key] - account[key] - used[key] for key in Usage.keys}
            final, confirmation = measure("verification", self.confirm, question, artifacts, records,
                                          {"recheck": recheck}, remaining,
                                          supplier=alternative if mode in {"lazy", "targeted"} else None)
            for key, value in confirmation["used"].items():
                charge(key, value)
            decisions.append(dict(approved=final, confirmation=confirmation, recheck=recheck))
        if control:
            trace["confirmation_control"] = decisions
            decision = decisions[1 if control == "recheck" else 0]
        else:
            trace["confirmation"] = confirmation
            decision = decisions[0]
        final, confirmation = decision["approved"], decision["confirmation"]
        if v2:
            generation["winner"] = confirmation["selected"] if final else None
            if generation["decision"] is None:
                generation["decision"] = ("first_approved" if final else confirmation["reason"])
        barrier("post_final")
        reason = "approved" if final else confirmation["reason"] or "verification_rejected"
        if not final and v2 and generation["decision"] in {"stale_before_reader", "reader_error"}:
            reason = generation["decision"]
        return complete(reason, final)

    def confirm(self, question, candidates, records, arm, caps, diagnostic_tape=(), *, supplier=None):
        wires = []
        for candidate in candidates:
            wire = encode(candidate)
            if len(wire) > WIRE_CAP:
                return None, dict(reason="candidate_wire_limit", used=dict.fromkeys(Usage.keys, 0), observations=[],
                                  applied_proposals=[], setup_bytes=0, approved=False, selected=0, exhausted=False)
            wires.append(wire)
        observations = []
        scripted = iter(diagnostic_tape)
        # Only the decoded bytes are stable. Every obligation still checks its own evidence.
        decoded = {}

        def observe(wire, test, final):
            if wire not in decoded:
                decoded[wire] = read_json(wire)
            artifact = decoded[wire]
            obligation = (FINALS if final else DIAGNOSTICS)[test]
            probabilities = None
            if obligation in ("public_citations", "citations"):
                passed = (artifact["answer"] != "UNKNOWN" and bool(artifact["citations"])
                          and all(valid_citation(span, records) for span in artifact["citations"]))
            elif obligation == "joint_entailment":
                passed, probabilities = entailment_pass(self.worker, question, artifact, self.entailment_threshold)
            else:
                passed = wire == encode(artifact)
            clean = passed
            if not final:
                passed = next(scripted, passed)
            observation = dict(candidate=wires.index(wire), final=final, obligation=obligation,
                               passed=passed, clean=clean, probabilities=probabilities)
            if supplier and obligation == "joint_entailment" and not passed:
                observation["failure"] = ("entailment" if any(normalize(artifact["answer"]) in normalize(claim)
                                                              for claim in artifact["claims"]) else "attribution")
            observations.append(observation)
            return 0 if passed else 1

        require(self.native is not None, "native TemporalConfirm library required for serving")
        proposals = [(f"reader-{index}".encode(), wire, 0) for index, wire in enumerate(wires[1:], 1)
                     if wire != wires[0]]
        setup = encode(dict(initial=wires[0].decode(), proposals=[wire.decode() for _, wire, _ in proposals],
                            diagnostics=DIAGNOSTICS, finals=FINALS))
        def supply(spent):
            wire = supplier(spent, observations)
            if wire is not None:
                wires.append(wire)
            return wire

        result = self.native.confirm(wires[0], setup, proposals, [encode(test) for test in DIAGNOSTICS],
                                     [encode(test) for test in FINALS], caps, arm["recheck"], observe,
                                     supply=supply if supplier else None)
        result.update(observations=observations, setup_bytes=len(setup))
        approved = ((wires if supplier else [wires[0], *(wire for _, wire, _ in proposals)])[result["selected"]]
                    if result["approved"] else None)
        return decoded[approved] if approved else None, result
