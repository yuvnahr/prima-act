"""Paired B09 load, B10 interaction and B11 portability cells."""
from collections import defaultdict
from itertools import product
from pathlib import Path
from random import Random

from ..wire import digest, encode, read_json, require
from .cells import materialize_cell, primary_blocks, score_cell, seal
from .data import file_hash
from .pilot import SEEDS, quantile, select_units, wiki_labels
from .serve import ARMS
from .statistics import bootstrap_cluster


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
    else:
        require(card == "B11", "invalid secondary benchmark card")
        policies.append(("reference", ARMS["C"], primary["rate"], 1, caps, "registered", {}))
        if alternate:
            policies.append(("second_model", ARMS["C"], primary["rate"], 1, caps, "alternate", {}))
        policies.append(("reduced_context", ARMS["C"], primary["rate"], 1,
                         caps | {"prompt_tokens": caps["prompt_tokens"] // 2}, "registered", {}))
    specs = []
    for seed in SEEDS:
        ordered = list(policies)
        Random(seed).shuffle(ordered)
        for label, arm, rate, multiplier, budget, worker, settings in ordered:
            blocks = primary_blocks(units, round(primary["deadline_ns"] * multiplier), rate, count=count,
                                    block_size=count if card == "B09" else 8)
            for block in blocks:
                key = f"{label}-{rate:.9g}-{multiplier}-{seed}-{block['id']}"
                specs.append(dict(key=key, arm_name=label, arm=arm, block=block["id"], seed=seed,
                                  demands=block["demands"], events=block["events"], caps=budget,
                                  worker=worker, settings=settings))
    return specs


def run_secondary(card, prepared, registration, out, serving, *, alternate=None):
    require(registration["status"] == "frozen", "secondary evaluation requires frozen registration")
    require(serving.worker.provenance == registration["model"], "running model differs from registration")
    prepared, out = Path(prepared), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    public_path = prepared / "final.public.json"
    truth_path = prepared / "final.truth.json"
    corpus_path = prepared / "corpus.public.json"
    for path in (public_path, truth_path, corpus_path):
        require(file_hash(path) == registration["data"][path.name], f"frozen input changed: {path.name}")
    corpus = read_json(corpus_path.read_bytes())
    count = registration["secondary"]["count"]
    units = select_units(read_json(public_path.read_bytes()), count, seed=29)
    specs = experiment_specs(card, units, registration, count, alternate)
    corpus_hash = digest(encode(corpus))
    for spec in specs:
        spec["corpus_sha256"] = corpus_hash
        spec["model"] = (alternate if spec["worker"] == "alternate" else serving).worker.provenance
    grid_path = out / "grid.json"
    if grid_path.exists():
        require(grid_path.read_bytes() == encode(specs), "secondary expected grid changed")
    else:
        seal(out, "grid.json", specs)
    label = wiki_labels(truth_path)
    results = []
    for spec in specs:
        print(spec["key"], flush=True)
        path = out / spec["key"]
        engine = alternate if spec["worker"] == "alternate" else serving
        materialize_cell(path, spec, corpus, engine)
        score = score_cell(path, corpus, label)
        rows = score["rows"]
        queue = [row["queue_ns"] for row in rows]
        terminal = [row["terminal_ns"] for row in rows]
        results.append(dict(key=spec["key"], arm=spec["arm_name"], settings=spec["settings"], seed=spec["seed"], block=spec["block"],
                            rows=rows, successes=score["successes"], offered=score["offered"], goodput=score["goodput_per_second"],
                            queue_p50_ns=quantile(queue, 0.50), queue_p95_ns=quantile(queue, 0.95),
                            terminal_p50_ns=quantile(terminal, 0.50), terminal_p95_ns=quantile(terminal, 0.95),
                            producer_admission_lag_ns=score["producer_admission_lag_ns"],
                            failure_counts=score["failure_counts"], sha256=file_hash(path / "sealed.json")))
    receipt = dict(card=card, cells=results)
    if card == "B10":
        by_case = defaultdict(dict)
        for result in results:
            if len(result["arm"]) != 3:
                continue
            for row in result["rows"]:
                by_case[result["block"], result["seed"], row["id"]][result["arm"]] = int(row["success"])
        rows = []
        for (block, _, _), values in by_case.items():
            require(len(values) == 8, "incomplete factorial interaction pair")
            delta = sum(values[f"1{r}1"] - values[f"0{r}1"] - values[f"1{r}0"] + values[f"0{r}0"]
                        for r in (0, 1)) / 2
            rows.append(dict(block=block, delta=delta, weight=1))
        receipt["retrieval_x_retry"] = bootstrap_cluster(rows)
    seal(out, "receipt.json", receipt)
    return dict(card=card, cells=len(results), offered=sum(row["offered"] for row in results))
