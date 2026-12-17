"""B02 measured development-only reference and draft timing registration."""
from collections import Counter
from functools import cache
from math import ceil
from pathlib import Path
from platform import node, processor
from random import Random
from time import perf_counter_ns

from ..wire import digest, encode, read_json, require
from .data import file_hash, write_json
from .replay import NS
from .serve import ARMS, LIMITS

SEEDS = (17, 29, 43)
PUBLIC_OUTPUT_CAP = 96
FIXED = ("full100", "fixed32", "fixed64", "fixed68")
PILOT_ARMS = {policy: ARMS["B"] | {"retrieval": policy} for policy in FIXED} | {
    "prefix": ARMS["C"], "probe68": ARMS["D"],
}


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


def model_check(prepared, out, serving, *, cpu_readiness=False):
    prepared, out = Path(prepared), Path(out)
    out.mkdir(parents=True)
    corpus = read_json((prepared / "corpus.public.json").read_bytes())
    unit, = select_units(read_json((prepared / "development.public.json").read_bytes()), 1)
    records = [unit["initial"], *[record for record in corpus if record["source_id"] != unit["id"]][:127]]
    selected = {(record["source_id"], record["revision"]): record for record in records}
    caps = dict(LIMITS, reader_calls=1, output_tokens=8) if cpu_readiness else LIMITS
    trace = serving.attempt(dict(id=unit["id"], question=unit["question"]), selected, 0,
                            ARMS["B"] | {"retrieval": "fixed32"}, caps, Counter())
    require(trace["retrieval"]["pairs"] == 32 and trace["reader"], "model check needs paid scores and actual reader output")
    text = records[0]["text"]
    probabilities = serving.worker.entailment(text, [text])
    require(len(probabilities) == 1 and 0 <= probabilities[0] <= 1, "verifier worker is unavailable")
    status = "cpu_readiness_callbacks_verified" if cpu_readiness else "model_callbacks_verified"
    receipt = dict(status=status, model=serving.worker.provenance, attempts=[trace],
                   verifier_probabilities=probabilities, compute=dict(serving.worker.compute))
    write_json(out / "receipt.json", receipt)
    return dict(status=receipt["status"], model=serving.worker.provenance, resource_usage=trace["charges"],
                peak_gpu_bytes=max((row.get("peak_gpu_bytes") or 0 for row in trace["reader"]), default=0))


def delivery_check(prepared, out, serving):
    """Run actual isolated, stable development requests after model_check warmed the worker."""
    from .cells import materialize_cell, score_cell, seal
    from .certificate import configuration
    from .certificate_panel import CAPS
    from .paired_study import policy_arm

    units = select_units(read_json((prepared / "development.public.json").read_bytes()), 128)
    require(len(units) == 128, "delivery check needs the 128 development groups")
    records = [u["initial"] for u in units]
    seal(out, "delivery-corpus.json", records)
    policies = {"fixed32": ARMS["B"] | {"retrieval": "fixed32"},
                "independent": policy_arm("fixed32", "independent", 0)}
    samples = []
    # Exclude the callback warm-up question. Give every request its own empty queue.
    for name, arm in policies.items():
        for index, unit in enumerate(units[1:5]):
            path = out / f"delivery-{name}-{index}"
            demand = dict(id=unit["id"], lineage=unit["id"], group=unit["group"], question=unit["question"],
                          stratum="stable", arrival=0, deadline=300 * NS)
            spec = dict(demands=[demand], events=[], arm=arm, caps=LIMITS, drain=False,
                        corpus_sha256=digest(encode(records)), reader_output_cap=serving.output_cap,
                        purpose="development_only", profile="development-v2")
            if name == "independent":
                spec.update(caps=CAPS, model=serving.worker.provenance, certificate=configuration(arm, CAPS))
            print(f"Delivery check {name} {index + 1}/4", flush=True)
            materialize_cell(path, spec, records, serving)
            samples.append((name, path))
    label = wiki_labels(prepared / "development.truth.json")
    results = []
    for name, path in samples:
        row, = score_cell(path, records, label)["rows"]
        results.append(dict(policy=name, cell=path.name, **row))
    successes = {name: sum(r["success"] for r in results if r["policy"] == name) for name in policies}
    receipt = dict(purpose="development_only", rows=results, successes=successes, passed=all(successes.values()),
                   reader_output_cap=serving.output_cap, p90_ns=quantile([r["terminal_ns"] for r in results], 0.90))
    seal(out, "delivery.json", receipt)
    print(f"Strict development deliveries out of four each: {successes}", flush=True)
    require(receipt["passed"], "zero strict deliveries in a development check. See ModelCheck/delivery.json")
    return receipt


def pilot_trace(index, units, seed, interval):
    """Assign revisions before shuffling so all arms and repeats use the same truth."""
    ordered = sorted(units, key=lambda unit: (len(unit["initial"]["text"]), unit["id"]))
    edited = {unit["id"] for unit in ordered[1::2]}
    records = index | {unit["id"]: unit["edit"] for unit in units if unit["id"] in edited}
    schedule = list(units)
    Random(seed).shuffle(schedule)
    demands = []
    for i, unit in enumerate(schedule):
        arrival = i * interval
        demands.append(dict(id=unit["id"], lineage=unit["id"], group=unit["group"], question=unit["question"],
                            stratum="edited" if unit["id"] in edited else "stable",
                            arrival=arrival, deadline=arrival + 24 * 3600 * NS))
    return list(records.values()), demands


def pilot_measurement(trace, score, interval):
    costs, compute, durations, low_load = Counter(), Counter(), [], []
    peak_gpu_bytes = 0
    last_terminal_at = -1
    require(score is not None or interval == 0, "unscored pilot timings cannot select answerable low-load offers")
    scored = score["rows"] if score is not None else [None] * len(trace["rows"])
    for terminal, row in zip(trace["rows"], scored, strict=True):
        require(row is None or terminal["id"] == row["id"], "pilot trace and score differ")
        for attempt in terminal["attempts"]:
            costs.update(attempt["stages_ns"])
            costs["encoding"] += attempt["encoding_ns"]
            compute.update(attempt["compute"])
            peak_gpu_bytes = max(peak_gpu_bytes, max((reply.get("peak_gpu_bytes") or 0
                                                      for reply in attempt.get("reader", ())), default=0))
        if terminal["attempts"]:
            first = terminal["attempts"][0]
            elapsed = first["checked_at"] - first["started_at"]
            durations.append(elapsed)
            if interval > 0 and row["answerable"] and last_terminal_at <= row["scheduled_at"]:
                low_load.append(first["checked_at"] - row["scheduled_at"])
        last_terminal_at = terminal["terminal_at"]
    return dict(stage_totals=dict(costs), compute_ns=dict(compute), service_ns=durations, low_load_ns=low_load,
                peak_gpu_bytes=peak_gpu_bytes, index_prepare_ns=trace["index_prepare_ns"])


def pilot(prepared, out, serving, *, count=128, caps=LIMITS, cold_only=False):
    from .cells import materialize_cell, score_cell, seal
    from .split_progress import publish

    prepared, out = Path(prepared), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    corpus_file = prepared / "corpus.public.json"
    public_file = prepared / "development.public.json"
    truth_file = prepared / "development.truth.json"
    corpus = read_json(corpus_file.read_bytes())
    census = read_json((prepared / "census.json").read_bytes())
    for path in (corpus_file, public_file):
        require(file_hash(path) == census["hashes"][path.name], f"prepared development data changed: {path.name}")
    units = select_units(read_json(public_file.read_bytes()), count)
    require(len(units) == count, "insufficient disjoint development lineages for requested pilot")
    record_index = {record["source_id"]: record for record in corpus}
    require(len(record_index) == len(corpus) and len(corpus) >= 100, "pilot requires a unique real 100-document corpus")
    data = {path.name: census["hashes"][path.name] for path in (corpus_file, public_file, truth_file)}
    model = serving.worker.provenance
    implementation = {name: file_hash(Path(__file__).with_name(name)) for name in
                      ("pilot.py", "replay.py", "serve.py", "retrieval.py", "cells.py", "trace_audit.py", "scoring.py")}
    plan = dict(schema=2, count=count, data=data, model=model, caps=caps, seeds=SEEDS, arms=PILOT_ARMS,
                host={"name": node(), "cpu": processor()}, implementation=implementation,
                library_sha256=file_hash(serving.native.lib._name))
    if getattr(serving, "output_cap", 48) == PUBLIC_OUTPUT_CAP:
        plan.update(public_vm=True, reader_output_cap=PUBLIC_OUTPUT_CAP)
    plan_path = out / "pilot-plan.json"
    if plan_path.exists():
        require(plan_path.read_bytes() == encode(plan), "pilot plan changed before resume")
    else:
        write_json(plan_path, plan)

    worker_warm = False
    sealed = imported = offers = 0
    total = 1 if cold_only else 21

    def capture_block(policy, name, seed, block, interval, instrument=True):
        nonlocal worker_warm, sealed, imported, offers
        publish("capturing", completed=sealed, total=total, unit="blocks", imported=imported, offers=offers)
        records, demands = pilot_trace(record_index, block, seed, interval)
        path = out / "cells" / f"{policy}-{name}"
        new_block = not (path / "sealed.json").exists()
        if new_block and name != "cold" and not worker_warm:
            serving.prepare_cell(records)
            warmup = serving.attempt(demands[0], {(r["source_id"], r["revision"]): r for r in records},
                                     0, PILOT_ARMS[policy], caps, Counter())
            seal(out, "resume-warmup.json", warmup)
        spec = dict(demands=demands, events=[], arm=PILOT_ARMS[policy], caps=caps, drain=False,
                    corpus_sha256=digest(encode(records)), plan_sha256=digest(encode(plan)), instrumentation=instrument)
        receipt = materialize_cell(path, spec, records, serving, instrument=instrument)
        worker_warm |= new_block
        sealed += 1
        imported += not new_block
        offers += len(demands)
        publish("capturing", completed=sealed, total=total, unit="blocks", imported=imported, offers=offers)
        return path, records, spec["arm"], receipt, interval

    @cache
    def labels():
        require(file_hash(truth_file) == data[truth_file.name], "prepared development truth changed after capture")
        return wiki_labels(truth_file)

    def score_block(path, records, arm, receipt, interval):
        score = score_cell(path, records, labels())
        trace = read_json((path / "trace.json").read_bytes())
        measurement = pilot_measurement(trace, score, interval)
        seal(out, f"{path.name}.json", dict(score=score, measurement=measurement, arm=arm,
                                                seal_sha256=digest(encode(receipt))))
        return trace, measurement, score

    short_long = sorted(units, key=lambda unit: (len(unit["initial"]["text"]), unit["id"]))
    lower, upper = min(16, (count + 1) // 2), min(16, count // 2)
    cold_units = short_long[:lower] + short_long[len(short_long) - upper:]
    print("Progress 1/21 full100 cold", flush=True)
    cold_capture = capture_block("full100", "cold", 0, cold_units, 0)
    if cold_only:
        _, cold, cold_score = score_block(*cold_capture)
        return dict(status="cold_block_audited", distinct_units=len(units), cold_offers=cold_score["offered"],
                    peak_gpu_bytes=cold["peak_gpu_bytes"], plan_sha256=file_hash(plan_path))
    cold_trace = read_json((cold_capture[0] / "trace.json").read_bytes())
    public_timings = pilot_measurement(cold_trace, None, 0)["service_ns"]
    cold_service = public_timings[1:] or public_timings
    interval = max(1, ceil(1.25 * quantile(cold_service, 0.90)))

    captures = {policy: [] for policy in PILOT_ARMS}
    ordinal = 1
    for seed in SEEDS:
        policies = list(PILOT_ARMS)
        Random(seed).shuffle(policies)
        for policy in policies:
            ordinal += 1
            print(f"Progress {ordinal}/21 {policy} warm-{seed}", flush=True)
            captures[policy].append(capture_block(policy, f"warm-{seed}", seed, units, interval))
    score_block(*cold_capture)
    measurements = {policy: [score_block(*capture)[1:] for capture in blocks] for policy, blocks in captures.items()}
    result = {}
    for policy, blocks in measurements.items():
        latencies = [ns for measured, _ in blocks for ns in measured["low_load_ns"]]
        totals = Counter()
        for measured, _ in blocks:
            totals.update(measured["stage_totals"])
        result[policy] = dict(paid_stages_ns=dict(totals), low_load_offers=len(latencies),
                              p75_reference_ns=quantile(latencies, 0.75) if latencies else None,
                              successful=sum(score["successes"] for _, score in blocks),
                              offered=sum(score["offered"] for _, score in blocks))
    # Full100 stays visible as its own reference even if another completed fixed depth wins.
    eligible = [policy for policy in FIXED if result[policy]["low_load_offers"]]
    require(eligible, "no low-load fixed reference measurement")
    chosen = max(eligible,
                 key=lambda key: (result[key]["successful"], -result[key]["p75_reference_ns"], key))
    reference = result[chosen]
    print(f"Progress 20/21 {chosen} saturated load reference", flush=True)
    saturated, _, _ = score_block(*capture_block(chosen, "saturated", 0, cold_units, 0))
    reference_rate = len(saturated["rows"]) * NS / saturated["elapsed_ns"]
    print(f"Progress 21/21 {chosen} without event journal", flush=True)
    _, light, _ = score_block(*capture_block(chosen, "without-journal", SEEDS[0], units, interval, instrument=False))
    publish("sealing", completed=sealed, total=total, unit="blocks", imported=imported, offers=offers)
    detailed = measurements[chosen][0][0]["service_ns"]
    draft = dict(schema=2, status="development_draft", selected_fixed=chosen, results=result, caps=caps, seeds=SEEDS,
                 plan_sha256=file_hash(plan_path),
                 primary_deadline_ns=reference["p75_reference_ns"], primary_rate=0.7 * reference_rate,
                 service_rate=reference_rate, rate_reference="selected fixed depth saturated warm block",
                 warm_offer_interval_ns=interval, data=data, model=model, distinct_units=len(units),
                 instrumentation=dict(detailed_p50_ns=quantile(detailed, 0.50),
                                      without_journal_p50_ns=quantile(light["service_ns"], 0.50)))
    seal(out, "pilot.json", draft)
    return draft
