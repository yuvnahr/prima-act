"""Frozen WikiFactDiff grids, resumable cells and separate audit and score stages."""
from collections import Counter
from dataclasses import asdict
import os
from pathlib import Path
from random import Random
from time import perf_counter_ns
from uuid import uuid4

from .._vendor.runtime import Source, pack
from .._vendor.selector import closure, prompt
from ..native import WIRE_CAP, Usage
from ..wire import digest, encode, read_json, require
from .certificate import compute_delta, configuration
from .data import citation, file_hash, normalize, source, valid_citation, write_json
from .embedding_cache import profile as embedding_profile
from .packing import candidates as packing_candidates, select as select_evidence, utilities as packing_utilities
from .pilot import SEEDS, select_units, wiki_labels
from .replay import NS, run_trace
from .scoring import score_trace
from .retrieval import Lexical, rerank
from .serve import ARMS, DIAGNOSTICS, FINALS, INSTRUCTION, parse_candidate
from .serving_v2 import (ALTERNATE, REPAIR, alternate_prompt, can_reserve_alternate, diagnosis, exact_reader_binding,
                         policy as serving_policy, reader_binding, repair_reason, retrieval_binding, reused_reply)
from .trace_audit import audit_trace


CELL_MEMBERS = ("inputs.json", "trace.json", "audit.json")


def primary_blocks(units, deadline, rate, *, count, block_size=8, seed=17):
    require(0 < count <= len(units) and block_size > 0 and deadline > 1 and rate > 0, "invalid registered trace dimensions")
    interval = max(1, round(NS / rate))
    selected = list(units[:count])
    cases = [("stable", "irrelevant", "prearrival", "in_flight")[i % 4] for i in range(count)]
    Random(seed).shuffle(cases)
    blocks = []
    for start in range(0, count, block_size):
        demands, events = [], []
        for j, unit in enumerate(selected[start:start + block_size]):
            kind = cases[start + j]
            arrival = (j + 1) * interval
            demands.append(dict(id=unit["id"], lineage=unit["id"], group=unit["group"], question=unit["question"],
                                arrival=arrival, deadline=arrival + deadline, stratum=kind))
            if kind == "stable":
                continue
            if kind == "irrelevant":
                edit = source(f"control:{unit['id']}", "1", "Housekeeping: a historical catalog entry was reformatted.",
                              unit["edit"]["effective_at"])
            else:
                edit = unit["edit"]
            time = arrival - max(1, interval // 4) if kind == "prearrival" else arrival + max(0, deadline // 2)
            events.append(dict(id=f"edit:{unit['id']}", arrival=time, record=edit))
        blocks.append(dict(id=f"{start // block_size:04d}", demands=demands, events=events))
    return blocks


def seal(path, filename, value):
    partial = path / f".{filename}.{uuid4().hex}.partial"
    write_json(partial, value)
    os.replace(partial, path / filename)


def materialize_cell(path, input_spec, records, serving, *, instrument=True):
    """Run one immutable cell, preserving aborted journals for an explicit rerun."""
    path = Path(path)
    inputs_hash = digest(encode(input_spec))
    config = configuration(input_spec["arm"], input_spec["caps"])
    v2 = serving_policy(input_spec["arm"])
    if v2:
        require(input_spec.get("reader_output_cap") == serving.output_cap
                and input_spec.get("model") == serving.worker.provenance,
                "v2 cell needs its exact model and reader cap")
    if config:
        require(input_spec.get("certificate") == config and input_spec["model"] == serving.worker.provenance,
                "experimental cell profile or worker differs from frozen inputs")
    if (path / "sealed.json").is_file():
        sealed, _, _, _ = _read_verified_cell(path, records)
        require(sealed["inputs_sha256"] == inputs_hash, "resume attempted with different frozen cell inputs")
        return sealed
    if path.exists():
        previous_inputs = path / "inputs.json"
        if previous_inputs.is_file():
            previous_spec = read_json(previous_inputs.read_bytes())
            if config or "certificate" in previous_spec:
                require(encode(previous_spec) == encode(input_spec), "resume attempted with different experimental inputs")
        previous = path / "attempts"
        previous.mkdir(exist_ok=True)
        partial = previous / uuid4().hex
        partial.mkdir()
        for file in sorted(path.iterdir()):
            if file.name != "attempts":
                file.rename(partial / file.name)
    else:
        path.mkdir(parents=True)
    write_json(path / "inputs.json", input_spec)
    journal_path = path / "partial-events.jsonl"
    terminal_path = path / "partial-terminals"
    terminal_path.mkdir()
    index_start = perf_counter_ns()
    canonical = None
    if config:
        index_compute = serving.worker.compute.copy()
        canonical = serving.prepare_canonical(records, input_spec["arm"])
        index_compute = compute_delta(serving.worker, index_compute)
    else:
        serving.prepare_cell(records)
    index_prepare_ns = perf_counter_ns() - index_start
    with journal_path.open("xb") as output:
        def journal(row):
            output.write(encode(row) + b"\n")
            output.flush()

        def terminal(row):
            seal(terminal_path, digest(encode(row["id"])) + ".json", row)

        trace = run_trace(records, input_spec["demands"], input_spec["events"], serving.attempt, input_spec["arm"],
                          input_spec["caps"], journal=journal if instrument else None, on_terminal=terminal,
                          drain=input_spec.get("drain", True), observation_ns=input_spec.get("source_window_ns", 0),
                          canonical=canonical, phase_edits=input_spec.get("phase_edits"), authority=input_spec.get("authority_v1"))
    if config:
        trace.update(canonical_index_compute=index_compute, certificate_entailment_threshold=serving.entailment_threshold)
        if serving.embedding_setup:
            trace["canonical_index_cache"] = serving.embedding_setup
    if v2:
        trace["v2_reader_output_cap"] = serving.output_cap
    if not input_spec.get("drain", True):
        trace["observation_window_ns"] = trace["elapsed_ns"]
    trace["index_prepare_ns"] = index_prepare_ns
    write_json(path / "trace.json", trace)
    audit = _replay_cell(input_spec, trace, records, inputs_hash, file_hash(path / "trace.json"))
    write_json(path / "audit.json", audit)
    files = {name: file_hash(path / name) for name in CELL_MEMBERS}
    receipt = dict(status="complete/audited", inputs_sha256=inputs_hash, files=files, clock=trace["clock"])
    seal(path, "sealed.json", receipt)
    return receipt


def _replay_cell(spec, trace, records, inputs_hash, trace_hash):
    require(spec["corpus_sha256"] == digest(encode(records)), "cell's public corpus differs from freeze")
    config = configuration(spec["arm"], spec["caps"])
    require(trace.get("authority_v1") == spec.get("authority_v1"), "authority policy differs from sealed inputs")
    if config:
        require(spec.get("certificate") == config and trace["canonical_evidence"]["model"] == spec["model"]
                and trace["certificate_entailment_threshold"] == spec.get("entailment_threshold", 0.5),
                "sealed canonical evidence differs from the input model or verifier")
        if shard := trace.get("canonical_index_cache"):
            evidence = trace["canonical_evidence"]["documents"]
            documents = {record["sha256"]: evidence[record["sha256"]] for record in records}
            require(serving_policy(spec["arm"]) and shard["schema"] == 1 and type(shard["hit"]) is bool
                    and shard["identity"] == digest(encode(embedding_profile(spec["model"], records)))
                    and shard["vector_sha256"] == digest(encode(documents))
                    and shard["document_encodes"] == (0 if shard["hit"] else len(documents))
                    and type(shard["stored_bytes"]) is int and shard["stored_bytes"] >= 0
                    and type(shard["setup_ns"]) is int and 0 <= shard["setup_ns"] <= trace["index_prepare_ns"],
                    "shared embedding shard receipt differs")
        if phase := spec.get("phase_edits"):
            require(phase == "during_encode" and len(spec["demands"]) == 1, "unknown forced comparison timing")
            offer = trace["rows"][0]["attempts"][0]
            phases = offer["phase_times"]
            start, end = phases["certificate_sample"], offer["checked_at"]
            if phase in phases or not serving_policy(spec["arm"]):
                start, end = phases[phase], phases["certificate_sample"]
            require(all(start <= row["time"] <= end
                        for row in trace["history"] if row["kind"] == "accepted"), "edit escaped the forced encoding barrier")
    else:
        require("certificate" not in spec, "unknown experimental cell version")
    result = audit_trace(trace, spec["demands"], spec["events"], spec["arm"], spec["caps"], records=records)
    audit_inference(trace, spec, records)
    result.update(inputs_sha256=inputs_hash, trace_sha256=trace_hash,
                  inference_boundary="retained model logits, generation and verifier probabilities")
    return result


def _read_verified_cell(path, records):
    path = Path(path)
    receipt = read_json((path / "sealed.json").read_bytes())
    require(receipt["status"] == "complete/audited", "cell seal does not attest a completed audit")
    hashes = receipt["files"]
    require(isinstance(hashes, dict) and hashes.keys() == set(CELL_MEMBERS), "cell seal has the wrong member set")
    require(receipt["inputs_sha256"] == hashes["inputs.json"], "cell seal has the wrong input binding")
    members = {name: (path / name).read_bytes() for name in CELL_MEMBERS}
    for name, data in members.items():
        require(digest(data) == hashes[name], f"sealed cell file differs: {name}")
    spec, trace = (read_json(members[name]) for name in CELL_MEMBERS[:2])
    require(receipt["clock"] == trace["clock"], "cell seal clock differs from trace")
    audit = _replay_cell(spec, trace, records, hashes["inputs.json"], hashes["trace.json"])
    require(encode(audit) == members["audit.json"], "stored cell audit differs from independent replay")
    return receipt, spec, trace, audit


def verify_cell(path, records):
    return _read_verified_cell(path, records)[-1]


def sealed_trace_prefix(directory, roster):
    observed = {path.name for path in directory.glob("*.json")}
    prefix = roster[:len(observed)]
    require(observed == set(prefix), "retained traces are not an exact scheduled prefix")
    return prefix


def audit_panel_trace(path, spec, records):
    saved = read_json(path.read_bytes())
    trace = saved["trace"]
    require(encode(saved["inputs"]) == encode(spec)
            and audit_trace(trace, spec["demands"], spec["events"], spec["arm"], spec["caps"]) == saved["audit"],
            "retained panel trace differs from its approved inputs or static audit")
    audit_inference(trace, spec, records)
    terminal, = trace["rows"]
    return terminal


def audit_inference(trace, spec, records):
    offers = {row["id"]: row for row in spec["demands"]}
    by_event = {row["id"]: row["record"] for row in spec["events"]}
    applied = [by_event[row["event"]] for row in trace["history"] if row["kind"] == "applied"]
    initial = {(row["source_id"], row["revision"]): row for row in records}
    index_cache = {}
    v2 = serving_policy(spec["arm"])
    reuse_policy = v2.get("reuse_policy") if v2 else None
    for terminal in trace["rows"]:
        pair_remaining = spec["caps"]["pairs"]
        spent = Counter()
        offer = offers[terminal["id"]]
        previous = None
        for attempt in terminal["attempts"]:
            frontier = attempt["frontier"]
            cache_key = frontier, offer.get("as_of"), offer.get("archive", False)
            if cache_key not in index_cache:
                archive = initial | {(row["source_id"], row["revision"]): row for row in applied[:frontier]}
                as_of = offer.get("as_of")
                eligible = {key: row for key, row in archive.items() if not as_of or row["effective_at"] <= as_of}
                latest = {row["source_id"]: row for row in sorted(eligible.values(), key=lambda item: item["effective_at"])}
                current = eligible if offer.get("archive") else {(k, row["revision"]): row for k, row in latest.items()}
                index_cache[cache_key] = current, None
            current, lexical = index_cache[cache_key]
            pool = [tuple(key) for key in attempt["dense_pool"]]
            require(len(pool) == min(100, len(current)) == len(set(pool)) and set(pool) <= current.keys(),
                    "retained neural pool contains an unavailable revision")
            reusable = None
            if v2 and v2["strict_reuse"]:
                binding = None if reuse_policy == "reader-only-v2" else retrieval_binding(
                    offer, current, spec["arm"], spec.get("model"), pool, attempt["dense_scores"])
                require(attempt["reuse_inputs"] == binding, "strict retry dependencies differ")
                if previous:
                    require(previous["outcome"] == "stale_frontier" and previous["frontier"] < frontier
                            and (previous["approved"] or previous["reason"] == "stale_before_reader"),
                            "reuse source was not a stale attempt")
                    if binding and binding == previous["reuse_inputs"] and not previous["retrieval"]["incomplete"]:
                        reusable = previous
                    receipt = dict(version=1, source_frontier=previous["frontier"],
                            source_approval_sha256=digest(encode(previous["approved"])) if previous["approved"] else None,
                            retrieval_sha256=binding,
                            reused_pairs=previous["retrieval"]["pairs"] if reusable else 0)
                    if reuse_policy:
                        reason = ("stage_disabled" if reuse_policy == "reader-only-v2" else
                                  "unavailable_dependencies" if not binding else
                                  "changed_dependencies" if binding != previous["reuse_inputs"] else
                                  "hit" if reusable else "incomplete_source")
                        receipt.update(version=2, policy=reuse_policy, demand=offer["id"],
                                       source_retrieval_sha256=previous["reuse_inputs"], retrieval_decision=reason)
                    require(attempt["reuse"] == receipt, "reuse receipt differs from the source attempt and rebuilt ranking")
                else:
                    require("reuse" not in attempt, "first attempt cannot reuse a stale approval")
            else:
                require("reuse_inputs" not in attempt and "reuse" not in attempt, "unexpected strict retry evidence")
            retrieval = attempt.get("retrieval")
            if retrieval is not None:
                policy = spec["arm"]["retrieval"]
                tail = []
                if policy == "probe68":
                    if lexical is None:
                        lexical = Lexical([current[key] for key in sorted(current)])
                        index_cache[cache_key] = current, lexical
                    tail = lexical.tail(offer["question"], pool)
                evidence = reusable["retrieval"] if reusable else retrieval
                by_position = dict(zip(evidence["positions"], evidence["logits"], strict=True))
                expected = rerank(attempt["dense_scores"], pool, policy,
                                  evidence["pairs"] if reusable else pair_remaining, lambda batch: [
                    by_position[i] for i in batch], tail=tail)
                paid = 0 if reusable else expected["pairs"]
                require(encode(expected) == encode(retrieval) and ([] if reusable else retrieval["batches"]) == attempt["batches"]
                        and attempt["charges"].get("pairs", 0) == paid, "retained paid retrieval differs from policy")
                pair_remaining -= paid
            if packing := attempt.get("packing"):
                ranking = [tuple(row) for row in attempt["ranking"]]
                sources = [Source(f"S{i}", key[0], key[1], current[key]["text"]) for i, key in enumerate(ranking)]
                order = spec["arm"].get("candidate_order")
                method = spec["arm"].get("packing", "closure")
                atoms, graph = packing_candidates(sources, order, method=method)
                require(packing.get("candidate_order") == order, "packing candidate order differs from its frozen arm")
                require(packing["graph"] == {str(key): sorted(values) for key, values in graph.items()}
                        and packing["utility"] == packing_utilities(offer["question"], sources, atoms, method)
                        and packing["tokens"] <= spec["caps"]["prompt_tokens"], "packing graph, utility or cap differs")
                selected = packing["selected"]
                require(packing["method"] == method
                        and (packing["method"] == "sentence" or set(selected) == closure(selected, graph)),
                        "selected evidence violates the pack, graph or arm policy")
                if spec.get("certificate") or order:
                    tape = iter(attempt["packing_token_counts"])

                    def count(text):
                        entry = next(tape, None)
                        require(entry and entry[0] == digest(text.encode()) and
                                type(entry[1]) is int and entry[1] >= 0, "packing tokenizer input or count differs")
                        return entry[1]

                    expected = select_evidence(offer["question"], sources, atoms, graph, packing["utility"],
                                                spec["caps"]["prompt_tokens"], count, method)
                    require(next(tape, None) is None and all(expected[name] == packing[name] for name in (
                        "tokens", "selected", "status")) and encode(packing["atoms"]) == encode([asdict(atom) for atom in atoms]),
                        "canonical packing replay differs")
                packed = pack(sources, atoms, selected, coalesce=packing["method"] == "coalesced")
                selected = {row["label"]: citation(current[row["source_id"], row["version"]], row["start"], row["end"])
                            for row in packed}
                require(list(selected.values()) == attempt.get("packed_records", []), "captured packed spans differ")
            generated = attempt.get("reader", [])
            charges = attempt["charges"]
            paid_reader = [reply for reply in generated if "reused_sha256" not in reply]
            require(charges.get("reader_calls", 0) == len(paid_reader) + int("reader_error" in attempt)
                    and charges.get("output_tokens", 0) == sum(reply["output_tokens"] for reply in paid_reader),
                    "reader token or call charges differ")
            if generated:
                require(attempt["prompt_sha256"] == digest(attempt["prompt"].encode())
                        and attempt["prompt"] == prompt(offer["question"], packed) + INSTRUCTION
                        and generated[0]["prompt"] == attempt["prompt"]
                        and all(row["input_tokens"] <= spec["caps"]["prompt_tokens"] for row in generated),
                        "reader prompt digest or cap differs")
                expected = [parse_candidate(reply["text"], selected, terminal["id"], frontier) for reply in generated]
                require(attempt["candidates"] == expected, "candidates differ from retained generation")
            if v2 and "prompt" in attempt:
                reader_source = previous if reuse_policy in {"independent-v2", "reader-only-v2"} else reusable
                audit_generation(attempt, spec, offer, selected, spent, v2, reader_source)
            else:
                require("generation_v2" not in attempt and len(paid_reader) == len(generated),
                        "unexpected v2 generation evidence")
            control = spec["arm"].get("confirmation_control")
            decisions = attempt.get("confirmation_control")
            if decisions is not None:
                require(control in ("sham", "recheck") and [run["recheck"] for run in decisions] == [False, True]
                        and "confirmation" not in attempt, "matched confirmation decisions differ from the arm")
                selected_decision = decisions[1 if control == "recheck" else 0]
                selected_report = selected_decision["confirmation"]
                require(attempt["approved"] == selected_decision["approved"]
                        and attempt["reason"] == ("approved" if attempt["approved"] else
                                                  selected_report["reason"] or "verification_rejected"),
                        "matched confirmation arm released the wrong decision")
            else:
                require(not control or not generated, "matched confirmation is missing its decisions")
                decisions = [attempt] if attempt.get("confirmation") else []
            total = Counter()
            for decision in decisions:
                confirmation = decision["confirmation"]
                used = confirmation["used"]
                require(all(type(value) is int and value >= 0 for value in used.values())
                        and used["work"] == 2 * used["applications"] + used["verifications"] + used["primitives"]
                        and used["primitives"] == len(confirmation["observations"]), "confirmation charges differ")
                total.update(used)
                check_confirmation(dict(decision, candidates=attempt["candidates"]), current,
                                   spec.get("entailment_threshold", 0.5),
                                   lazy=v2 and v2["generation"] in {"lazy", "targeted"})
            require(all(charges.get(key) == value for key, value in total.items()), "paid confirmation totals differ")
            if artifact := attempt["approved"]:
                require((not spec.get("certificate") or attempt.get("confirmation", {}).get("approved") is True)
                        and artifact in attempt["candidates"] and artifact["citations"]
                        and all(valid_citation(span, current) and span in attempt["packed_records"] for span in artifact["citations"]),
                        "approved citation was absent from the captured pack")
            spent.update(charges)
            previous = attempt


def check_confirmation(attempt, current, threshold, *, lazy=False):
    report = attempt["confirmation"]
    candidates = attempt["candidates"]
    wires = [encode(row).decode() for row in candidates]
    if report["reason"] == "candidate_wire_limit":
        from ..native import WIRE_CAP
        require(any(len(wire.encode()) > WIRE_CAP for wire in wires) and not any(report["used"].values())
                and not report["observations"] and not report["applied_proposals"] and not report["approved"]
                and attempt["approved"] is None,
                "invalid native artifact capacity exit")
        return
    proposal = len(wires) == 2 and wires[0] != wires[1]
    setup = encode(dict(initial=wires[0], proposals=wires[1:] if proposal and not lazy else [],
                        diagnostics=DIAGNOSTICS, finals=FINALS))
    paid = report["used"]
    require(paid["applications"] == len(report["applied_proposals"]) <= 2, "incorrect proposal count")
    require(paid["bytes"] == 0 or report["setup_bytes"] == len(setup), "invalid confirmation setup")
    byte_cost = len(setup) if paid["bytes"] else 0
    observations = report["observations"]
    i, calls, last_approved = 0, 0, None
    for operation in report["applied_proposals"]:
        parent, child = operation["parent"], operation["candidate"]
        require(proposal and {parent, child} == {0, 1} and 0 <= operation["observation_index"] <= len(observations),
                "unpaid candidate application")
        action = dict(name="reader-1", target=0, source=wires[child])
        byte_cost += len(encode(dict(proposal=action, source=wires[parent]))) + len(encode(wires[child]))
    while i < len(observations):
        first = observations[i]
        tests = FINALS if first["final"] else DIAGNOSTICS
        suite = observations[i:i + len(tests)]
        key = first["candidate"]
        require(type(key) is int and 0 <= key < len(wires) and [row["obligation"] for row in suite] == tests
                and all(row["candidate"] == key and row["final"] is first["final"] for row in suite),
                "confirmation verifier suite differs")
        artifact = candidates[key]
        expected_citations = artifact["answer"] != "UNKNOWN" and bool(artifact["citations"]) and all(
            valid_citation(span, current) for span in artifact["citations"])
        for observation in suite:
            obligation = observation["obligation"]
            if obligation == "joint_entailment":
                probabilities = observation["probabilities"]
                require(len(probabilities) == len(artifact["claims"]) + 1
                        and all(0 <= probability <= 1 for probability in probabilities), "invalid retained entailment outputs")
                expected = (all(probability >= threshold for probability in probabilities)
                            and any(normalize(artifact["answer"]) in normalize(claim) for claim in artifact["claims"]))
                if lazy and not expected:
                    failure = "entailment" if any(normalize(artifact["answer"]) in normalize(claim)
                                                  for claim in artifact["claims"]) else "attribution"
                    require(observation.get("failure") == failure, "verifier repair reason differs")
            else:
                expected = True if obligation == "identity" else expected_citations
            require(observation["clean"] is expected and observation["passed"] is expected,
                    "verifier operation differs from retained evidence")
        outcomes = [item["passed"] for item in suite]
        byte_cost += len(encode(dict(source=wires[key], tests=tests))) + len(encode(outcomes))
        if first["final"] and all(outcomes):
            last_approved = artifact
        i += len(suite)
        calls += 1
    require(calls == paid["verifications"] and byte_cost == paid["bytes"] and attempt["approved"] == last_approved
            and report["approved"] is (last_approved is not None), "confirmation result or serialized bytes differ")


def audit_generation(attempt, spec, offer, selected, prior, v2, previous=None):
    """Rebuild the generation decisions from paid verifications and the admission samples."""
    generation = attempt["generation_v2"]
    mode = v2["generation"]
    candidates = attempt["candidates"]
    replies = attempt["reader"]
    decisions = generation["admission"]
    diagnostics = generation["diagnostics"]
    caps = spec["caps"]
    base = attempt["prompt"]
    error = attempt.get("reader_error")
    if error:
        require(v2.get("journal_reader") and error["index"] == len(replies) == len(decisions) - 1
                and type(error["exception"]) is str and bool(error["exception"]), "invalid failed reader dispatch")
    require(attempt["prompt_sha256"] == digest(base.encode())
            and type(spec["reader_output_cap"]) is int and spec["reader_output_cap"] > 0
            and 1 <= len(decisions) <= 2 and len(diagnostics) == len(replies) == len(candidates),
            "invalid v2 reader configuration or admissions")
    remaining_tokens = caps["output_tokens"] - prior["output_tokens"]
    paid_calls = prior["reader_calls"]
    policy = v2.get("reuse_policy")
    for i, entry in enumerate(decisions):
        estimate = v2["min_reader_ns"] if i and mode in {"lazy", "targeted"} else 0
        tick, tokens, output_cap = entry["tick"], entry["prompt_tokens"], entry["output_cap"]
        require(type(tick) is int and tick == attempt["phase_times"][f"reader_admission_{i}"]
                and (not i or tick >= decisions[0]["tick"]) and type(tokens) is int and tokens >= 0
                and (i or tokens == attempt["packing"]["tokens"])
                and output_cap == min(spec["reader_output_cap"], remaining_tokens),
                "invalid v2 reader admission sample")
        binding = None
        reused = None
        exact = policy in {"independent-v2", "reader-only-v2"} and tokens <= caps["prompt_tokens"]
        legacy = v2["strict_reuse"] and not policy
        if exact or legacy:
            reason = generation.get("first_rejection") if i else None
            text = (base if not i else alternate_prompt(base, mode, reason) if mode in {"lazy", "targeted"}
                    else base + ALTERNATE)
            if legacy:
                binding = reader_binding(text, output_cap, tokens, attempt["packed_records"], spec.get("model"))
                reused = reused_reply(previous, i, binding)
            else:
                binding = exact_reader_binding(offer, text, output_cap, tokens, entry.get("token_ids"),
                                               attempt["packed_records"], spec.get("model"), i, reason)
                source = previous.get("reader", []) if previous else []
                if not previous:
                    disposition = "initial_attempt"
                elif i >= len(source):
                    disposition = "source_call_absent"
                elif source[i].get("stop") not in {"eos", "token_limit"}:
                    disposition = "source_call_incomplete"
                elif source[i].get("binding") != binding:
                    disposition = "changed_dependencies"
                else:
                    disposition = "hit"
                    reused = {key: source[i][key] for key in ("text", "prompt", "input_tokens", "output_tokens", "binding", "stop")}
                    reused["reused_sha256"] = digest(encode(source[i]))
                require(entry.get("binding") == binding and entry.get("reuse_decision") == disposition,
                        "exact reader dependencies differ from the source call")
        if not exact:
            require(not {"token_ids", "binding", "reuse_decision"} & entry.keys(), "unexpected exact reader evidence")
        expected = ("prompt_budget" if tokens > caps["prompt_tokens"] else
                    "reader_budget" if not reused and (output_cap == 0 or paid_calls >= caps["reader_calls"]) else
                    "reader_slack" if tick + (0 if reused else estimate) >= offer["deadline"] else
                    "stale_before_reader" if entry.get("accepted", attempt["frontier"]) != attempt["frontier"] else None)
        failed = bool(error and error["index"] == i)
        require(entry["denial"] == expected and (i < len(replies) or failed) == (expected is None),
                "reader call or denial differs from available resources")
        if expected:
            require(i == len(decisions) - 1, "reader work followed a denial")
        elif not failed:
            reply = replies[i]
            require(reply["input_tokens"] == tokens and type(reply["output_tokens"]) is int
                    and 0 <= reply["output_tokens"] <= output_cap
                    and diagnostics[i] == diagnosis(reply, selected, output_cap), "v2 reader observation differs")
            require(reply.get("binding") == binding and (reply == reused if reused else "reused_sha256" not in reply),
                    "reused reader output or input binding differs")
            if not reused:
                paid_calls += 1
                remaining_tokens -= reply["output_tokens"]
    if not replies:
        require(len(decisions) == 1 and generation["decision"] == (decisions[0]["denial"] or "reader_error") == attempt["reason"]
                and generation["winner"] is None and "confirmation" not in attempt,
                "unpaid first-reader disposition differs")
        return
    report = attempt["confirmation"]
    require(generation["winner"] == (report["selected"] if report["approved"] else None),
            "reported winner differs from approval")
    if mode in {"one", "eager"}:
        require(len(decisions) == (2 if mode == "eager" else 1)
                and generation["decision"] == (decisions[-1]["denial"] or
                    ("reader_error" if error else "eager" if mode == "eager" else "one_only"))
                and (len(replies) == 1 or replies[1]["prompt"] == base + ALTERNATE),
                "eager or one-only reader schedule differs")
        return

    initial = encode(candidates[0]).decode()
    available = {key: caps[key] - prior[key] for key in Usage.keys}
    observations = report["observations"]
    applications = report["applied_proposals"]
    spent = Counter()
    cursor = 0
    error = ""

    def spend(cost):
        nonlocal error
        reasons = dict(work="work", applications="actions", verifications="verifiers",
                       primitives="primitives", bytes="bytes")
        for key in Usage.keys:
            if cost.get(key, 0) > available[key] - spent[key]:
                error = reasons[key]
                return False
        spent.update(cost)
        return True

    def reserve(capacity):
        nonlocal error
        if capacity > available["bytes"] - spent["bytes"]:
            error = "bytes_reservation"
            return False
        return True

    def gate(wire, index, final=False):
        nonlocal cursor
        tests = FINALS if final else DIAGNOSTICS
        length = len(encode(dict(source=wire, tests=tests)))
        bound = 1 + 6 * len(tests) if final else 64
        if not reserve(length + bound) or not spend(dict(work=1 + len(tests), verifications=1, primitives=len(tests))):
            return False
        suite = observations[cursor:cursor + len(tests)]
        require([(row["candidate"], row["final"], row["obligation"]) for row in suite]
                == [(index, final, name) for name in tests], "deferred confirmation suite order differs")
        cursor += len(tests)
        passed = [row["passed"] for row in suite]
        require(spend(dict(bytes=length + len(encode(passed)))), "confirmation exceeded its reserved response")
        return all(passed)

    rejection = None
    winner = None
    expected_applications = []
    if len(initial.encode()) > WIRE_CAP:
        expected_decision = "candidate_wire_limit"
    else:
        setup = len(encode(dict(initial=initial, proposals=[], diagnostics=DIAGNOSTICS, finals=FINALS)))
        if spend(dict(bytes=setup)):
            ready = gate(initial, 0)
            if not ready and not error and spec["arm"]["recheck"] and not v2["efficient"]:
                ready = gate(initial, 0)
            if ready and gate(initial, 0, final=True):
                winner = 0
        if error or winner is not None:
            expected_decision = error or "first_approved"
        else:
            rejection = repair_reason(diagnostics[0], observations[:cursor])
            left = {key: available[key] - spent[key] for key in Usage.keys}
            if rejection not in REPAIR:
                expected_decision = rejection
            elif not can_reserve_alternate(left, candidates[0], DIAGNOSTICS, FINALS):
                expected_decision = "confirmation_budget"
            else:
                require(len(decisions) == 2, "affordable repair admission was skipped")
                expected_decision = decisions[1]["denial"] or ("reader_error" if attempt.get("reader_error") else None)
                if expected_decision is None:
                    require(replies[1]["prompt"] == alternate_prompt(base, mode, rejection), "repair prompt differs")
                    wire = encode(candidates[1]).decode()
                    if len(wire.encode()) > WIRE_CAP:
                        expected_decision = "alternate_wire_limit"
                    elif wire == initial:
                        expected_decision = "duplicate_alternate"
                    else:
                        expected_decision = "alternate"
                        action = dict(name="reader-1", target=0, source=wire)
                        size = len(encode(dict(proposal=action, source=initial))) + len(encode(wire))
                        if reserve(size + 64) and spend(dict(work=2, applications=1, bytes=size)):
                            expected_applications.append(dict(parent=0, candidate=1, observation_index=cursor))
                            if gate(wire, 1) and gate(wire, 1, final=True):
                                winner = 1
                require(generation["decision"] == expected_decision, "deferred reader disposition differs")
    if expected_decision not in {"alternate", "alternate_wire_limit", "duplicate_alternate",
                                 "prompt_budget", "reader_budget", "reader_slack", "stale_before_reader", "reader_error"}:
        require(len(decisions) == 1, "reader work was recorded despite a skipped repair")
    require(generation["decision"] == expected_decision and generation.get("first_rejection") == rejection
            and cursor == len(observations) and expected_applications == applications
            and dict.fromkeys(Usage.keys, 0) | spent == report["used"] and generation["winner"] == winner
            and report["exhausted"] is bool(error) and report["reason"] ==
            ("candidate_wire_limit" if expected_decision == "candidate_wire_limit" else error),
            "deferred confirmation did not reproduce")


def score_cell(path, records, label_for, *, persist=True):
    path = Path(path)
    _, spec, trace, _ = _read_verified_cell(path, records)
    score = score_trace(trace, spec["demands"], spec["events"], records, label_for,
                        reader_output_cap=spec.get("reader_output_cap"),
                        common_history=spec.get("profile") == "development-v2")
    existing = path / "score.json"
    if existing.exists():
        require(existing.read_bytes() == encode(score), "existing offline score differs from regenerating it")
    elif persist:
        write_json(existing, score)
    return score


def primary_grid(prepared, registration):
    require(registration["status"] == "frozen" and registration["primary"]["contrast"] == ["C", "B"],
            "held-out execution needs a frozen primary registration")
    prepared = Path(prepared)
    files = ("corpus.public.json", "final.public.json")
    for name in files:
        require(file_hash(prepared / name) == registration["data"][name], f"frozen held-out bytes changed: {name}")
    corpus = read_json((prepared / files[0]).read_bytes())
    public = read_json((prepared / files[1]).read_bytes())
    config = registration["primary"]
    units = select_units(public, config["count"])
    grid = primary_specs(units, config, registration["caps"])
    corpus_hash = digest(encode(corpus))
    reg_hash = digest(encode(registration))
    for spec in grid:
        spec.update(corpus_sha256=corpus_hash, registration_sha256=reg_hash)
    return grid, corpus


def primary_specs(units, config, caps):
    """Build identical deterministic schedules for different input populations."""
    blocks = primary_blocks(units, config["deadline_ns"], config["rate"], count=config["count"], block_size=config["block_size"])
    arms = {key: ARMS[key] for key in ("A", "B", "C", "D")}
    arms["B"] = arms["B"] | {"retrieval": config["fixed"]}
    if config["fixed"] != "full100":
        arms["Full100"] = ARMS["Full100"]
    grid = []
    for repeat, seed in enumerate(SEEDS):
        for block in blocks:
            block_number = int(block["id"])
            rotation = sorted(arms)
            Random(SEEDS[0] + block_number).shuffle(rotation)
            first = rotation[repeat]
            rest = [name for name in sorted(arms) if name != first]
            Random(seed + block_number).shuffle(rest)
            order = [first, *rest]
            for name in order:
                key = f"{block['id']}-{seed}-{name}"
                grid.append(dict(key=key, block=block["id"], seed=seed, arm_name=name, arm=arms[name],
                                 demands=block["demands"], events=block["events"], caps=caps))
    return grid


def primary_cell(path, spec, score):
    return dict(key=spec["key"], block=spec["block"], seed=spec["seed"], arm=spec["arm_name"],
                strict_successes=score["successes"], offered=score["offered"], goodput=score["goodput_per_second"],
                seal_sha256=file_hash(path / "sealed.json"), rows=score["rows"])


def run_primary(prepared, registration, out, serving):
    require(serving.worker.provenance == registration["model"], "running model differs from registration")
    grid, corpus = primary_grid(prepared, registration)
    truth = Path(prepared) / "final.truth.json"
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    planned = out / "grid.json"
    if planned.exists():
        require(planned.read_bytes() == encode(grid), "existing primary grid differs from registration")
    else:
        write_json(planned, grid)
    for ordinal, spec in enumerate(grid, 1):
        print(f"Progress {ordinal}/{len(grid)} {spec['key']}", flush=True)
        path = out / spec["key"]
        materialize_cell(path, spec, corpus, serving)
    require(file_hash(truth) == registration["data"][truth.name], "frozen held-out truth changed")
    label = wiki_labels(truth)
    rows = [primary_cell(out / spec["key"], spec, score_cell(out / spec["key"], corpus, label)) for spec in grid]
    seal(out, "receipt.json", dict(status="complete/audited", cells=rows))
    return dict(cells=len(rows), offers=sum(row["offered"] for row in rows))
