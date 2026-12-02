"""B02 measured development-only reference and draft timing registration."""
from collections import Counter
from math import ceil
from pathlib import Path
from random import Random
from time import perf_counter_ns

from ..wire import digest, encode, read_json, require
from .data import file_hash, write_json
from .replay import NS, run_trace
from .scoring import score_trace
from .serve import ARMS, LIMITS
from .trace_audit import audit_trace

SEEDS = (17, 29, 43)


def quantile(values, probability):
    require(values and 0 <= probability <= 1, "cannot compute quantile")
    return sorted(values)[max(0, ceil(probability * len(values)) - 1)]


def select_units(public, count, seed=17):
    items = sorted(public["units"], key=lambda item: (digest(encode([seed, item["group"], item["id"]])), item["id"]))
    unique = {}
    for item in items:
        unique.setdefault(item["group"], item)
    return list(unique.values())[:count]


def wiki_labels(path):
    units = read_json(Path(path).read_bytes())["units"]
    truth = {unit["id"]: unit for unit in units}
    require(len(truth) == len(units), "duplicate offline lineage truth")

    def label(demand, latest, _archive):
        unit = truth[demand["lineage"]]
        revision = latest[demand["lineage"]]["revision"]
        return unit["labels"][int(revision) - 1] | {"provenance": unit["provenance"]}

    return label


def pilot(prepared, out, serving, *, count=128, caps=LIMITS):
    prepared, out = Path(prepared), Path(out)
    out.mkdir(parents=True)
    corpus_file = prepared / "corpus.public.json"
    public_file = prepared / "development.public.json"
    truth_file = prepared / "development.truth.json"
    corpus = read_json(corpus_file.read_bytes())
    census = read_json((prepared / "census.json").read_bytes())
    for path in (corpus_file, public_file, truth_file):
        require(file_hash(path) == census["hashes"][path.name], f"prepared development data changed: {path.name}")
    units = select_units(read_json(public_file.read_bytes()), count)
    require(len(units) == count, "insufficient disjoint development lineages for requested pilot")
    labels = wiki_labels(truth_file)
    record_index = {record["source_id"]: record for record in corpus}
    require(len(record_index) == len(corpus) and len(corpus) >= 100, "pilot requires a unique real 100-document corpus")
    result = {}
    for policy in ("full100", "fixed32", "fixed64", "fixed68", "prefix", "probe68"):
        arm = ARMS["B"] | {"retrieval": policy}
        stage_totals, latencies, successes, offers = Counter(), [], 0, 0
        blocks = [("cold", 0, units[:32]), *((f"warm-{seed}", seed, units) for seed in SEEDS)]
        for name, seed, block in blocks:
            schedule = list(block)
            Random(seed).shuffle(schedule)
            cold = name == "cold"
            if cold and hasattr(serving.worker, "call"):
                serving.worker.call("reset")
                serving.worker.indexed.clear()
                serving.count.cache_clear()
            demands, events, initial = [], [], record_index.copy()
            for i, unit in enumerate(schedule):
                # Stable and pre-edited data exercise both values without timing-dependent labels.
                if i % 2:
                    initial[unit["id"]] = unit["edit"]
                demands.append(dict(id=unit["id"], lineage=unit["id"], group=unit["group"], question=unit["question"],
                                    arrival=0, deadline=24 * 3600 * NS))
            records = list(initial.values())
            start = perf_counter_ns()
            trace = run_trace(records, demands, events, serving.attempt, arm, caps, drain=False, ready_delay_ns=0)
            measured = perf_counter_ns() - start
            trace.update(observation_window_ns=trace["elapsed_ns"])
            audit_trace(trace, demands, events, arm, caps)
            score = score_trace(trace, demands, events, records, labels)
            write_json(out / f"{policy}-{name}.json", dict(trace=trace, score=score, arm=arm, host_elapsed_ns=measured))
            if not cold:
                for row in trace["rows"]:
                    for attempt in row["attempts"]:
                        stage_totals.update(attempt["stages_ns"])
                        stage_totals["encoding"] += attempt["encoding_ns"]
                        latencies.append(attempt["checked_at"] - attempt["started_at"])
                successes += score["successes"]
                offers += score["offered"]
        require(latencies, f"no measured pilot attempt for {policy}")
        result[policy] = dict(paid_stages_ns=dict(stage_totals), p75_reference_ns=quantile(latencies, 0.75),
                              service_rate_per_s=len(latencies) * NS / sum(latencies),
                              successful=successes, offered=offers)
    # Full100 stays visible as its own reference even if another completed fixed depth wins.
    chosen = max(("full100", "fixed32", "fixed64", "fixed68"),
                 key=lambda key: (result[key]["successful"], -result[key]["p75_reference_ns"], key))
    reference = result[chosen]
    draft = dict(schema=1, status="development_draft", selected_fixed=chosen, results=result, caps=caps, seeds=SEEDS,
                 primary_deadline_ns=reference["p75_reference_ns"], primary_rate=0.7 * reference["service_rate_per_s"],
                 service_rate=reference["service_rate_per_s"],
                 data={path.name: file_hash(path) for path in (corpus_file, public_file, truth_file)},
                 model=getattr(serving.worker, "provenance", {}), distinct_units=len(units))
    write_json(out / "pilot.json", draft)
    return draft
