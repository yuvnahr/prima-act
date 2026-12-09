"""Paired B09 load, B10 interaction and B11 portability cells."""
from collections import Counter, defaultdict
from itertools import product
from math import isclose
from pathlib import Path
from random import Random

from ..wire import digest, encode, read_json, require
from .cells import materialize_cell, primary_blocks, score_cell, seal
from .data import citation, connected_groups, file_hash, source
from .pilot import SEEDS, quantile, select_units, wiki_labels
from .replay import NS
from .scoring import strict_observation
from .serve import ARMS
from .statistics import bootstrap_cluster

UNICODE_PREFIX = 'Révision «🧭» avec "quotes", backslash \\ et séparateur\u2028'
LONG_SUPPORT_PREFIX = "The following reference records the applicable scope and administrative context. " * 45
CORPUS_CONTROLS = {"unicode_support", "long_support", "duplicate_passages", "version_twins", "decisive_tail"}
FACTORIAL_ANALYSIS = "factorial-connected-v2"


def robustness_record(record, control):
    prefix = UNICODE_PREFIX if control == "unicode_support" else LONG_SUPPORT_PREFIX
    return source(record["source_id"], record["revision"], prefix + record["text"], record["effective_at"])


def cell_corpus(spec, corpus):
    control = spec.get("settings", {}).get("control")
    if control not in CORPUS_CONTROLS:
        return corpus
    demands = {demand["lineage"]: demand for demand in spec["demands"]}
    selected = {record["source_id"]: record for record in corpus if record["source_id"] in demands}
    require(selected.keys() == demands.keys(), "robustness corpus lacks the frozen input evidence")
    if control in ("unicode_support", "long_support"):
        return [robustness_record(record, control) if record["source_id"] in selected else record for record in corpus]
    extras = []
    for identity, demand in sorted(demands.items()):
        record = selected[identity]
        if control == "decisive_tail":
            extras.extend(source(f"stress-tail:{identity}:{ordinal}", "1",
                                 f"{demand['question']} Look-up entry {ordinal}. No current answer listed.",
                                 record["effective_at"]) for ordinal in range(72))
        else:
            text = record["text"] if control == "duplicate_passages" else "Archived copy. " + record["text"]
            extras.append(source(f"stress-{control}:{identity}", "1", text, record["effective_at"]))
    return [*corpus, *extras]


def cell_labels(spec, label_for):
    control = spec.get("settings", {}).get("control")
    if control not in ("unicode_support", "long_support"):
        return label_for
    prefix = UNICODE_PREFIX if control == "unicode_support" else LONG_SUPPORT_PREFIX

    def label(demand, latest, eligible):
        base = label_for(demand, latest, eligible)
        support = []
        for spans in base["support_sets"]:
            mapped = []
            for span in spans:
                require(span["source_id"] == demand["lineage"], "robustness support refers outside the planned source")
                record = eligible[span["source_id"], span["revision"]]
                offset = len(prefix)
                shifted = citation(record, offset + span["start"], offset + span["end"])
                require(record["text"].startswith(prefix) and shifted["text"] == span["text"],
                        "robustness stress text changed the original support")
                if control == "long_support":
                    require(span["start"] == 0 and shifted["end"] == len(record["text"]),
                            "long-support stress needs an intact original authority record")
                    shifted = citation(record)
                mapped.append(shifted)
            support.append(mapped)
        return dict(base, support_sets=support)

    return label


def reference_prompts(directory, cells):
    for cell in cells:
        if cell["arm"] != "reference":
            continue
        path = directory / cell["key"]
        spec = read_json((path / "inputs.json").read_bytes())
        cap = spec["caps"]["prompt_tokens"]
        trace = read_json((path / "trace.json").read_bytes())
        for row in trace["rows"]:
            for number, attempt in enumerate(row["attempts"], 1):
                for proposal, reply in enumerate(attempt.get("reader", ()), 1):
                    prompt, tokens = reply["prompt"], reply["input_tokens"]
                    require(type(tokens) is int and 0 < tokens <= cap, "reference tokenizer count exceeds the frozen cap")
                    yield (dict(cell=cell["key"], demand=row["id"], attempt=number, proposal=proposal,
                                prompt_sha256=digest(prompt.encode("utf-8")), reference_tokens=tokens, cap=cap), prompt)


def alternate_factor(reference, alternate):
    require({key: value for key, value in reference.items() if key != "models"}
            == {key: value for key, value in alternate.items() if key != "models"}
            and reference["models"].keys() == alternate["models"].keys(), "alternate changes the runtime configuration")
    left, right = ({role: {key: value for key, value in spec.items() if key != "directory"}
                    for role, spec in manifest["models"].items()} for manifest in (reference, alternate))
    changed = [role for role in left if left[role] != right[role]]
    require(changed in (["reader"], ["reranker"]), "alternate must change exactly the reader or reranker")
    role, = changed
    original_weights, new_weights = ({name: value for name, value in model[role]["files"].items()
                                     if name.endswith(".safetensors")} for model in (left, right))
    require(original_weights and new_weights and original_weights != new_weights
            and all(left[role].get(key) == right[role].get(key) for key in ("device", "dtype", "quantization")),
            "alternate needs different model weights with the same device, dtype and quantization")
    return role


def latency_quantiles(values, name):
    return {f"{name}_p{percent}_ns": quantile(values, percent / 100) if values else None
            for percent in (50, 95)}


def load_metrics(spec, score, trace):
    queue = peak = arrivals = last_offer_queue = 0
    offered_edits, accepted_edits = {}, {}
    edit_visibility = []
    for event in trace["history"]:
        kind = event["kind"]
        if kind in ("offer", "retry"):
            queue += 1
            peak = max(peak, queue)
            if kind == "offer":
                arrivals += 1
                last_offer_queue = queue
        elif kind == "dequeue":
            queue -= 1
            require(queue >= 0, "dequeue without a pending demand")
        elif kind == "edit_offered":
            offered_edits[event["event"]] = event["time"]
        elif kind == "accepted":
            accepted_edits[event["event"]] = event["time"]
        elif kind == "applied":
            edit_visibility.append(event["time"] - offered_edits[event["event"]])
    rows = score["rows"]
    require(queue == 0 and arrivals == len(rows), "load trace does not account for every queued demand")
    terminal = {row["id"]: row for row in trace["rows"]}
    require(len(terminal) == len(trace["rows"]) == len(rows) and terminal.keys() == {row["id"] for row in rows},
            "load trace does not reconcile terminal demands")
    service = [sum(attempt["checked_at"] - attempt["started_at"] for attempt in row["attempts"])
               for row in terminal.values() if row["attempts"]]
    end = trace["observation_window_ns"]
    missed = len(rows) - score["successes"]
    return dict(arm=spec["arm_name"], seed=spec["seed"], **spec["settings"], offered=len(rows),
                successes=score["successes"], strict_delivery_fraction=score["successes"] / len(rows),
                goodput=score["successes"] * NS / end, observation_window_ns=end,
                misses=missed, competing_outcomes=missed, unobserved_terminals=0,
                terminal_after_observation=sum(row["terminal_at"] > end for row in terminal.values()),
                expired_before_start=sum(row["outcome"] == "expired_in_queue" and not row["attempts"]
                                         for row in terminal.values()),
                admitted=arrivals, admission_drops=len(rows) - arrivals,
                queue_peak=peak, queue_at_last_offer=last_offer_queue,
                offered_edits=len(offered_edits), accepted_edits=len(accepted_edits), visible_edits=len(edit_visibility),
                **latency_quantiles([row["offer_lag_ns"] for row in rows], "offer_lag"),
                **latency_quantiles([row["queue_ns"] for row in rows], "queue"),
                **latency_quantiles([row["terminal_ns"] for row in rows], "terminal"),
                **latency_quantiles([row["terminal_ns"] for row in rows if row["success"]], "success_terminal"),
                **latency_quantiles(service, "service"), **latency_quantiles(edit_visibility, "edit_visibility"),
                **latency_quantiles(score["producer_admission_lag_ns"], "edit_admission"),
                **{f"failure_{name}": count for name, count in score["failure_counts"].items()})


def factorial_estimate(entries, draws, seed):
    group_sizes = Counter(block for block, _ in entries)
    deltas, lo, hi, block_lo, block_hi = [], 0, 0, 0.0, 0.0
    for block, terms in entries:
        known = sum(coefficient * value for coefficient, value in terms if value is not None)
        missing = [coefficient for coefficient, value in terms if value is None]
        lower, upper = known + sum(min(0, k) for k in missing), known + sum(max(0, k) for k in missing)
        lo, hi = lo + lower, hi + upper
        block_weight = 1 / (len(group_sizes) * group_sizes[block])
        block_lo, block_hi = block_lo + block_weight * lower, block_hi + block_weight * upper
        if not missing:
            deltas.append(dict(block=block, delta=known, weight=1))
    complete = len(deltas) == len(entries)
    interval = (bootstrap_cluster(deltas, draws=draws, seed=seed) if complete else
                dict(point=None, ci95=None, lower95=None, upper95=None, leave_one_out_range=None, undefined_draws=0))
    ci = interval["ci95"]
    if len(group_sizes) < 3 or ci is None or isclose(*ci, rel_tol=1e-12, abs_tol=1e-12):
        interval.update(ci95=None, lower95=None, upper95=None)
    result = interval | dict(clusters=len(group_sizes), draws=draws, seed=seed, observed=len(deltas), offered=len(entries),
                             bootstrap_draws_run=draws if complete else 0,
                             bounds=[lo / len(entries), hi / len(entries)], equal_block_bounds=[block_lo, block_hi])
    return result, Counter(item["delta"] for item in deltas)


def connected_factorial(groups, comparisons, draws, seed):
    histories = defaultdict(set)
    for (block, _seed, _offer), values in groups.items():
        histories[block].update(row["group"] for row in values.values())
    components = connected_groups(histories, histories.items())
    effects = []
    for name, contrasts in comparisons.items():
        entries = [(components[block], values[base], values[target]) for (block, _, _), values in sorted(groups.items())
                   for base, target in contrasts]
        observations = [(block, strict_observation(base), strict_observation(target)) for block, base, target in entries]
        interval, transitions = factorial_estimate([(block, [(-1, base), (1, target)])
                                                   for block, base, target in observations], draws, seed)
        base, target = zip(*[(base, target) for _, base, target in observations], strict=True)
        costs = Counter()
        cost_pairs = 0
        for _, first, second in entries:
            if first["used"] is not None and second["used"] is not None:
                costs.update(second["used"])
                costs.subtract(first["used"])
                cost_pairs += 1
        ci = interval["ci95"] or (None, None)
        effects.append(dict(toggle=name, pairs=len(entries), audited_pairs=interval["observed"],
                            wins=transitions[1], losses=transitions[-1], ties=transitions[0],
                            yield_off=sum(base) / len(base) if None not in base else None,
                            yield_on=sum(target) / len(target) if None not in target else None,
                            yield_delta=interval["point"], ci95_lower=ci[0], ci95_upper=ci[1], clusters=interval["clusters"],
                            yield_delta_bounds=interval["bounds"], equal_block_bounds=interval["equal_block_bounds"],
                            leave_one_out_range=interval["leave_one_out_range"], cost_audited_pairs=cost_pairs,
                            **{f"cost_delta_per_offer_{key}": value / len(entries) if cost_pairs == len(entries) else None
                               for key, value in costs.items()}))
    interaction = [(components[block], [(sign / 2, strict_observation(values[key])) for r in (0, 1)
                   for key, sign in ((f"1{r}1", 1), (f"0{r}1", -1), (f"1{r}0", -1), (f"0{r}0", 1))])
                   for (block, _, _), values in sorted(groups.items())]
    return effects, factorial_estimate(interaction, draws, seed)[0]


def factorial_contrasts(cells, *, draws=10_000, seed=20261201, analysis="historical-v1"):
    require(analysis in {"historical-v1", FACTORIAL_ANALYSIS}, "unknown factorial analysis version")
    require(type(draws) is int and draws > 0 and type(seed) is int, "invalid factorial bootstrap configuration")
    design = [f"{a}{v}{r}" for a, v, r in product((0, 1), repeat=3)]
    controls = {"matched_sham", "matched_recheck"}
    groups = defaultdict(dict)
    for cell in cells:
        for row in cell["rows"]:
            pairs = groups[cell["block"], cell["seed"], row["id"]]
            require(cell["arm"] not in pairs, "duplicate factorial pair")
            pairs[cell["arm"]] = row
    has_controls = any(cell["arm"] in controls for cell in cells)
    expected_arms = set(design) | {"no_graph"} | (controls if has_controls else set())
    require(groups and all(values.keys() == expected_arms
                           and len({row["group"] for row in values.values()}) == 1 for values in groups.values()),
            "incomplete factorial pairing")
    comparisons = {name: [(key, key[:i] + "1" + key[i + 1:]) for key in design if key[i] == "0"]
                   for i, name in enumerate(("adaptive_retrieval", "correction_recheck", "strict_retry"))}
    comparisons["no_graph"] = [("111", "no_graph")]
    if has_controls:
        comparisons["matched_verification"] = [("matched_sham", "matched_recheck")]
    if analysis == FACTORIAL_ANALYSIS:
        return connected_factorial(groups, comparisons, draws, seed)
    effects = []
    for name, contrasts in comparisons.items():
        entries = [(block, values[base], values[target]) for (block, _, _), values in sorted(groups.items())
                   for base, target in contrasts]
        differences = [int(target["success"]) - int(base["success"]) for _, base, target in entries]
        transitions = Counter(differences)
        sample = [dict(block=block, delta=delta, weight=1) for (block, _, _), delta in zip(entries, differences, strict=True)]
        interval = bootstrap_cluster(sample, draws=draws, seed=seed)
        cost_delta = Counter()
        for _, base, target in entries:
            cost_delta.update(target["used"])
            cost_delta.subtract(base["used"])
        effects.append(dict(toggle=name, pairs=len(entries), wins=transitions[1], losses=transitions[-1], ties=transitions[0],
                            yield_off=sum(base["success"] for _, base, _ in entries) / len(entries),
                            yield_on=sum(target["success"] for _, _, target in entries) / len(entries),
                            yield_delta=interval["point"], ci95_lower=interval["ci95"][0], ci95_upper=interval["ci95"][1],
                            clusters=interval["clusters"],
                            **{f"cost_delta_per_offer_{key}": value / len(entries) for key, value in cost_delta.items()}))
    interaction = []
    for (block, _, _), values in sorted(groups.items()):
        success = {key: int(row["success"]) for key, row in values.items()}
        delta = sum(success[f"1{r}1"] - success[f"0{r}1"] - success[f"1{r}0"] + success[f"0{r}0"]
                    for r in (0, 1)) / 2
        interaction.append(dict(block=block, delta=delta, weight=1))
    return effects, bootstrap_cluster(interaction, draws=draws, seed=seed)


def experiment_specs(card, units, registration, count, alternate=None):
    primary = registration["primary"]
    caps = registration["caps"]
    baseline = ARMS["B"] | {"retrieval": primary["fixed"]}
    policies = []
    if card == "B09":
        for load, deadline in product((0.3, 0.7, 1.2), (0.5, 1, 2)):
            policies.extend((label, arm, load * registration["reference_rate"], deadline, caps, "registered",
                             {"load_multiple": load, "deadline_multiple": deadline})
                            for label, arm in (("B", baseline), ("C", ARMS["C"])))
    elif card == "B10":
        for adaptive, recheck, retry in product((False, True), repeat=3):
            label = f"{int(adaptive)}{int(recheck)}{int(retry)}"
            arm = dict(ARMS["C"], retrieval="prefix" if adaptive else primary["fixed"], recheck=recheck, retry=retry)
            policies.append((label, arm, primary["rate"], 1, caps, "registered",
                             dict(adaptive=adaptive, recheck=recheck, retry=retry)))
        policies.append(("no_graph", dict(ARMS["C"], packing="sentence"), primary["rate"], 1, caps, "registered", {}))
        for mode in ("sham", "recheck"):
            control = dict(baseline, retry=False, confirmation_control=mode)
            policies.append((f"matched_{mode}", control, primary["rate"], 1, caps, "registered", {}))
    else:
        require(card == "B11", "invalid secondary benchmark card")
        policies.append(("reference", ARMS["C"], primary["rate"], 1, caps, "registered", {}))
        if alternate:
            policies.append(("second_model", ARMS["C"], primary["rate"], 1, caps, "alternate", {}))
        policies.append(("reduced_context", ARMS["C"], primary["rate"], 1,
                         caps | {"prompt_tokens": caps["prompt_tokens"] // 2}, "registered", {}))
        policies.append(("paraphrase", ARMS["C"], primary["rate"], 1, caps, "registered", {"control": "paraphrase"}))
        policies.append(("update_burst", ARMS["C"], primary["rate"], 1, caps, "registered", {"control": "update_burst"}))
        policies.extend((control, ARMS["C"], primary["rate"], 1, caps, "registered", {"control": control})
                        for control in sorted(CORPUS_CONTROLS | {"sparse_changes"}))
    specs = []
    for seed in registration.get("seeds", SEEDS):
        ordered = list(policies)
        Random(seed).shuffle(ordered)
        for label, arm, rate, multiplier, budget, worker, settings in ordered:
            blocks = primary_blocks(units, round(primary["deadline_ns"] * multiplier), rate, count=count,
                                    block_size=count if card == "B09" else 8)
            control = settings.get("control")
            if control == "sparse_changes":
                relevant = sorted(event["id"] for block in blocks for event in block["events"]
                                  if event["id"] == "edit:" + event["record"]["source_id"])
                replacements = set(relevant).difference(relevant[::4])
            for block in blocks:
                if control == "paraphrase":
                    for demand in block["demands"]:
                        demand["question"] = "Identify " + demand["question"].removeprefix("What is ").rstrip("?") + "."
                elif control == "update_burst":
                    for demand in block["demands"]:
                        for i in range(3):
                            key = f"{demand['id']}:{i}"
                            edit_record = source(f"burst:{key}", "1", 'Housekeeping note: "Café \u2028🧭".', "2023-02-27")
                            block["events"].append(dict(id=f"burst:{key}", record=edit_record,
                                                        arrival=demand["arrival"] + primary["deadline_ns"] // 3))
                elif control in ("unicode_support", "long_support"):
                    lineages = {demand["lineage"] for demand in block["demands"]}
                    for event in block["events"]:
                        if event["record"]["source_id"] in lineages:
                            event["record"] = robustness_record(event["record"], control)
                elif control == "sparse_changes":
                    for event in block["events"]:
                        if event["id"] in replacements:
                            event["record"] = source(f"stress-sparse:{event['id']}", "1", "Catalog formatting updated.",
                                                     event["record"]["effective_at"])
                key = f"{label}-{rate:.9g}-{multiplier}-{seed}-{block['id']}"
                specs.append(dict(key=key, arm_name=label, arm=arm, block=block["id"], seed=seed,
                                  demands=block["demands"], events=block["events"], caps=budget,
                                  worker=worker, settings=settings))
    return specs


def secondary_grid(card, prepared, registration, *, alternate_model=None, alternate_role=None):
    require(registration["status"] == "frozen", "secondary evaluation requires frozen registration")
    if alternate_model:
        require(card == "B11" and alternate_role in ("reader", "reranker")
                and alternate_model["manifest_sha256"] == registration["secondary"]["alternate_manifest_sha256"],
                "alternate model does not match the frozen B11 plan")
    prepared = Path(prepared)
    public_path = prepared / "final.public.json"
    corpus_path = prepared / "corpus.public.json"
    for path in (public_path, corpus_path):
        require(file_hash(path) == registration["data"][path.name], f"frozen input changed: {path.name}")
    corpus = read_json(corpus_path.read_bytes())
    count = registration["secondary"]["count"]
    units = select_units(read_json(public_path.read_bytes()), count, seed=29)
    specs = experiment_specs(card, units, registration, count, alternate_model)
    specs.sort(key=lambda spec: spec["worker"] != "registered")
    corpus_hash = digest(encode(corpus))
    stress_hashes = {}
    registration_hash = digest(encode(registration))
    for spec in specs:
        control = spec["settings"].get("control")
        if control in CORPUS_CONTROLS:
            key = control, spec["block"]
            if key not in stress_hashes:
                stress_hashes[key] = digest(encode(cell_corpus(spec, corpus)))
            spec["corpus_sha256"] = stress_hashes[key]
        else:
            spec["corpus_sha256"] = corpus_hash
        spec["registration_sha256"] = registration_hash
        if spec["worker"] == "alternate":
            spec["model"] = alternate_model
            spec["settings"]["changed_role"] = alternate_role
        else:
            spec["model"] = registration["model"]
    return specs, corpus


def secondary_score(path, spec, corpus, label, *, persist=True):
    score = score_cell(path, cell_corpus(spec, corpus), cell_labels(spec, label), persist=persist)
    rows = score["rows"]
    queue = [row["queue_ns"] for row in rows]
    terminal = [row["terminal_ns"] for row in rows]
    return dict(key=spec["key"], arm=spec["arm_name"], settings=spec["settings"], seed=spec["seed"], block=spec["block"],
                rows=rows, successes=score["successes"], offered=score["offered"], goodput=score["goodput_per_second"],
                queue_p50_ns=quantile(queue, 0.50), queue_p95_ns=quantile(queue, 0.95),
                terminal_p50_ns=quantile(terminal, 0.50), terminal_p95_ns=quantile(terminal, 0.95),
                producer_admission_lag_ns=score["producer_admission_lag_ns"],
                failure_counts=score["failure_counts"], sha256=file_hash(path / "sealed.json"))


def secondary_factorial(results, registration):
    primary = registration["primary"]
    return factorial_contrasts(results, draws=primary.get("bootstrap_draws", 10_000),
                               seed=primary.get("bootstrap_seed", 20261201), analysis=FACTORIAL_ANALYSIS)


def run_secondary(card, prepared, registration, out, serving, *, alternate_model=None, alternate_role=None,
                  start_alternate=None):
    require(serving.worker.provenance == registration["model"], "running model differs from registration")
    require(not alternate_model or start_alternate is not None, "running alternate model is unavailable")
    specs, corpus = secondary_grid(card, prepared, registration, alternate_model=alternate_model, alternate_role=alternate_role)
    truth_path = Path(prepared) / "final.truth.json"
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    grid_path = out / "grid.json"
    if grid_path.exists():
        require(grid_path.read_bytes() == encode(specs), "secondary expected grid changed")
    else:
        seal(out, "grid.json", specs)
    alternate = None
    for ordinal, spec in enumerate(specs, 1):
        print(f"Progress {ordinal}/{len(specs)} {spec['key']}", flush=True)
        path = out / spec["key"]
        if spec["worker"] == "alternate" and alternate is None:
            alternate = start_alternate()
            require(alternate.worker.provenance == alternate_model, "alternate runtime changed after planning")
        engine = alternate if spec["worker"] == "alternate" else serving
        materialize_cell(path, spec, cell_corpus(spec, corpus), engine)
    require(file_hash(truth_path) == registration["data"][truth_path.name], "frozen secondary truth changed")
    label = wiki_labels(truth_path)
    results = [secondary_score(out / spec["key"], spec, corpus, label) for spec in specs]
    receipt = dict(card=card, cells=results)
    if card == "B10":
        receipt["factorial_analysis"] = FACTORIAL_ANALYSIS
        receipt["toggle_effects"], receipt["retrieval_x_retry"] = secondary_factorial(results, registration)
    elif card == "B11":
        receipt["coverage_reason"] = "second model and tokenizer measurements unavailable"
        if alternate and alternate_role == "reader":
            counts, prompts = {}, []
            for item, prompt in reference_prompts(out, results):
                sha = item["prompt_sha256"]
                if sha not in counts:
                    counts[sha] = alternate.worker.count(prompt)
                    require(type(counts[sha]) is int and counts[sha] > 0, "invalid alternate tokenizer count")
                prompts.append(dict(item, alternate_tokens=counts[sha]))
            receipt["tokenizer"] = dict(alternate_manifest_sha256=alternate_model["manifest_sha256"], rows=prompts)
            receipt["coverage_reason"] = None if prompts else "no reference reader prompt reached tokenization"
        elif alternate:
            receipt["coverage_reason"] = "alternate reranker measured; second reader tokenizer unavailable"
    seal(out, "receipt.json", receipt)
    return dict(card=card, cells=len(results), offered=sum(row["offered"] for row in results))
