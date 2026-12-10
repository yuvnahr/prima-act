"""Rescore measured B04 rankings against the pinned development judgments."""
import argparse
from collections import Counter, defaultdict
from math import isclose, isfinite, log2
from pathlib import Path
from shutil import copyfile

from ..wire import digest, encode, read_json, require
from .components import beir_arms, beir_timing_order, verify_beir_capture
from .data import connected_groups, file_hash, normalize
from .pilot import quantile
from .quick_panels import BEIR_SPOT, BEIR_SPOTS, BEIR_SWEEP_CAPS, BEIR_SWEEP_OFFERS, beir_development, sweep_corpora
from .quick_process import atomic_json
from .retrieval import rerank
from .statistics import bootstrap_cluster


HISTORICAL_TRAIN = {
    "scifact": ("measured", "ba1c02bcbeaa26e40619f3dda1571b0915c6481f9301cab4032691e6bc6bbb30",
                "db7b40c46f29334ff517d302974c8d297ba931c62cb398b220a96f8604de3a05"),
    "nfcorpus": ("recovery", "c51e9a6ac3bc24ee15c5ca367bdce72e780facf85d449a868490d60fca073041",
                 "fee4bcb18fa06fd5072a25376f0abf2dd3de02dd60eb84e0231229e7bd757895"),
    "fiqa": ("recovery", "b17f12ecabeea1b898e47542e92fdf9d4ee6120102feca372c21be314a8109b7",
             "a4fcf64e4f156858c8aca6a809474d52f453141b35db143afb3d6ba769146b1b"),
}
HISTORICAL_EXECUTION = {
    "measured": "bf515563e7c5b537d6c28b31039377edad09ea0902fcd2d69fa29f8ca93a4a71",
    "recovery": "6d64cf00ca550dccd5ef21040b209b86a82acf529dab2b6b2e38c2ba3e12dd9b",
}
ORIGINAL_SWEEP_PIN = "149138f9a72ca37acd815ab55d04649b692ae0a4158cb8ffb984984011904970"


def scores(ranking, judgments):
    top = ranking[:10]
    relevant = {doc for doc, grade in judgments.items() if grade > 0}
    actual = [judgments.get(doc, 0) for doc in top]
    ideal = sorted(judgments.values(), reverse=True)[:10]
    discounts = [1 / log2(rank + 1) for rank in range(1, 11)]
    gain = sum(grade * weight for grade, weight in zip(actual, discounts))
    ceiling = sum(grade * weight for grade, weight in zip(ideal, discounts))
    return (len(relevant.intersection(top)) / len(relevant) if relevant else 0,
            gain / ceiling if ceiling else 0)


def trec(path, arm, qrels):
    rankings = defaultdict(list)
    for row in path.read_text(encoding="utf-8").splitlines():
        query, slot, doc, rank, _, recorded_arm = row.split()
        require(query in qrels and slot == "Q0" and recorded_arm == arm
                and int(rank) == len(rankings[query]) + 1 and doc not in rankings[query], "invalid TREC rank, query or arm")
        rankings[query].append(doc)
    require(rankings.keys() == qrels.keys(), f"TREC query coverage differs: {arm}")
    return rankings


def audit_rankings(directory, receipt, queries):
    capture = verify_beir_capture(directory, receipt)
    arms = beir_arms(capture["profile"] if capture else "legacy-v1")
    cache = directory / "logits.jsonl"
    with cache.open("rb") as stream:
        rows = [read_json(line) for line in stream]
    roster = sorted(queries)
    require([row["query"] for row in rows] == roster, "B04 cached ranking roster differs")
    stride = 1
    if capture:
        stride = capture["live_stride"]
        require(capture["offered"] == roster and stride > 0, "B04 research audit requires a timed offer roster")
        with (directory / "public-ranking.jsonl").open("rb") as stream:
            public_rows = [read_json(line) for line in stream]
        require([row["query"] for row in public_rows] == roster, "B04 public ranking roster differs")
        sealed = []
        for ordinal, row in enumerate(public_rows):
            order = beir_timing_order(arms, ordinal // stride, capture["profile"]) if ordinal % stride == 0 else []
            require([item["arm"] for item in row["live"]] == order,
                    "B04 timing order differs from the registered profile")
            sealed.extend(dict(item, query=row["query"], dense_ns=row["dense_ns"]) for item in row["live"])
        require(len(sealed) == len(receipt["live"]), "B04 live roster differs from the seal")
        for raw, scored in zip(sealed, receipt["live"], strict=True):
            require(all(scored[key] == value for key, value in raw.items()), "B04 scored work differs from the seal")
    replays, dense_pools = {}, {}
    for row in rows:
        pool = [tuple(key) for key in row["pool"]]
        dense_pools[row["query"]] = pool
        replays[row["query"]] = {name: rerank(row["dense"], pool, policy, 100,
            lambda batch: [row["logits"][i] for i in batch], tail=row["tail"], seed=seed)
            for name, (policy, seed) in arms.items()}
    return capture, arms, replays, set(roster[::stride]), dense_pools


def verify(data, directory, corpus, count=None, *, spot_check=False):
    quick = read_json((directory / "quick-receipt.json").read_bytes())
    receipt = read_json((directory / "receipt.json").read_bytes())
    counterbalanced = receipt.get("timing_profile") == "counterbalanced-v2"
    skip_groups = BEIR_SPOTS[corpus]["skip"] if spot_check else 8 if counterbalanced else 0
    count = quick.get("requested_training_groups", 8) if count is None else count
    require(quick.get("skipped_training_groups", 0) == skip_groups, "B04 disjoint training groups differ")
    path, split, documents, queries, qrels = beir_development(data, corpus, {"panels": None}, count,
                                                             skip_groups=skip_groups)
    index = quick["prepared_dense_index"]
    require(split == quick["split"] == "train" and set(quick["query_ids"]) == queries.keys()
            and file_hash(path) == quick["source_sha256"] and index["encoded_documents"] == 0
            and index["restored_shards"] == index["shards"] and index["documents"] == len(documents)
            and receipt["queries"] == len(queries), "B04 receipt is missing a full restored index or selected queries")
    cases = {row["query"]: row["metrics"] for row in receipt["rows"]}
    require(len(cases) == len(receipt["rows"]) == len(queries) and cases.keys() == queries.keys(), "B04 metric coverage differs")
    capture, paid_arms, replays, timed_queries, dense_pools = audit_rankings(directory, receipt, queries)
    expected_arms = {*paid_arms, "dense", "bm25", "rrf", "depth_matched", "dense_tail"}
    require(receipt["fixtures"].keys() == expected_arms, "B04 arm set differs")
    live = defaultdict(dict)
    for row in receipt["live"]:
        require(row["query"] not in live[row["arm"]], "duplicate live BEIR offer")
        live[row["arm"]][row["query"]] = row
    require(live.keys() == paid_arms.keys(), "missing live reranking arms")
    matched = capture["matched"] if capture else "full100"
    results, measured = {}, {}
    for arm, published in receipt["fixtures"].items():
        ranking = trec(directory / f"{arm}.trec", arm, qrels)
        values = {query: scores(result, qrels[query]) for query, result in ranking.items()}
        measured[arm] = values
        for query, observed in values.items():
            replay_name = {"dense_tail": "fixed68", "depth_matched": matched}.get(arm, arm)
            replay = replays[query].get(replay_name)
            require(cases[query][arm]["pairs"] == (replay["pairs"] if replay else 0)
                    and (replay is None or ranking[query] == [doc for doc, _ in replay["ranking"]]),
                    "B04 projected ranking or paid pair count differs from the logits")
            require(all(isclose(value, cases[query][arm][metric], abs_tol=1e-12)
                        for metric, value in zip(("recall", "ndcg"), observed)), "saved per-query score differs from independent scoring")
        rates = {metric: sum(row[i] for row in values.values()) / len(values) for i, metric in enumerate(("recall", "ndcg"))}
        require(all(isclose(rate, published[metric], abs_tol=1e-12) for metric, rate in rates.items()),
                "B04 aggregate differs from independent scoring")
        pairs = sum(cases[query][arm]["pairs"] for query in queries) / len(queries)
        require(pairs == published["pairs"], "B04 aggregate paid work differs")
        result = results[arm] = rates | {"pairs_per_query": pairs}
        if arm in live:
            require(live[arm].keys() == timed_queries, "incomplete live B04 timing coverage")
            durations = []
            for query, row in sorted(live[arm].items()):
                physical = row["receipt"]
                replay = replays[query][arm]
                ranked = [doc for doc, _ in physical["ranking"]]
                actual = scores(ranked, qrels[query])
                positions = physical["positions"]
                policy, seed = paid_arms[arm]
                require(row.get("seed", 17) == seed and row["pairs"] == len(positions) == len(set(positions)) == len(physical["logits"])
                        and physical["batches"] == [positions[i:i + 32] for i in range(0, len(positions), 32)]
                        and all(type(i) is int and 0 <= i < 100 for i in positions)
                        and row["completed"] == (row["pairs"] == physical["target"]) == (not physical["incomplete"])
                        and (policy == "prefix" and positions == list(range(len(positions)))
                             or policy != "prefix" and positions == replay["positions"][:row["pairs"]])
                        and all(type(row[key]) is int and row[key] >= 0 for key in ("dense_ns", "rerank_and_tail_ns")),
                        "B04 physical paid ledger differs from its policy")
                pool = dense_pools[query]
                paid_rank = sorted(zip(positions, physical["logits"], strict=True),
                                   key=lambda item: (-item[1], pool[item[0]]))[:10]
                require([tuple(key) for key in physical["ranking"]] == [pool[position] for position, _ in paid_rank],
                        "B04 ranking differs from physical paid logits")
                require(all(isclose(value, row["conditional"][metric], abs_tol=1e-12)
                            for metric, value in zip(("recall", "ndcg"), actual))
                        and row["pairs"] == row["receipt"]["pairs"], "live B04 metrics or pair ledger differs")
                require(all(isclose(value if row["completed"] else 0, row["delivered"][metric], abs_tol=1e-12)
                            for metric, value in zip(("recall", "ndcg"), actual)), "B04 delivered scores differ")
                parity = ranked == ranking[query] and all(physical[key] == replay[key]
                    for key in ("pairs", "target", "incomplete", "positions", "batches"))
                require(row["replay_equal"] == parity,
                        "B04 live result claims parity with a different replay")
                durations.append(row["dense_ns"] + row["rerank_and_tail_ns"])
            require(published["p50_live_ns"] == quantile(durations, 0.50) and
                    published["p95_live_ns"] == quantile(durations, 0.95), "B04 live timing quantiles differ")
            result.update(live_queries=len(live[arm]), live_pairs=sum(row["pairs"] for row in live[arm].values()),
                          completed=sum(row["completed"] for row in live[arm].values()),
                          replay_mismatches=sum(not row["replay_equal"] for row in live[arm].values()),
                          p50_live_ns=published["p50_live_ns"], p95_live_ns=published["p95_live_ns"],
                          min_live_ns=min(durations), max_live_ns=max(durations))
            if counterbalanced:
                pairs = [(live["full100"][query], row) for query, row in live[arm].items()]

                def observed_range(values):
                    return [min(values), max(values)]

                result["observed_paired_ranges"] = {
                    "saved_pairs": observed_range([ref["pairs"] - row["pairs"] for ref, row in pairs]),
                    "saved_rerank_and_tail_ns": observed_range([ref["rerank_and_tail_ns"] - row["rerank_and_tail_ns"]
                                                               for ref, row in pairs]),
                    **{f"delivered_{metric}_delta": observed_range([row["delivered"][metric] - ref["delivered"][metric]
                                                                    for ref, row in pairs]) for metric in ("recall", "ndcg")}}
    groups = connected_groups(list(queries), ((key, ["q:" + normalize(queries[key]), *(
        "d:" + doc for doc, grade in truth.items() if grade > 0)]) for key, truth in qrels.items()))
    group_order = {group: i for i, group in enumerate(sorted(set(groups.values())))}
    offers = []
    for query in sorted(queries):
        metrics = {arm: {"recall": value[query][0], "ndcg": value[query][1], "pairs": cases[query][arm]["pairs"]}
                   for arm, value in measured.items()}
        timing = {arm: {key: rows[query][key] for key in ("pairs", "completed", "dense_ns", "rerank_and_tail_ns", "replay_equal")}
                  for arm, rows in live.items() if query in rows}
        offers.append(dict(query_sha256=digest(encode(query)), group_sha256=digest(encode(groups[query])), group_order=group_order[groups[query]],
                           metrics=metrics, live=timing))
    paired = {}
    controls = ("fixed32", "fixed64", "fixed68", "prefix", "probe68")
    for arm in (*controls, *(name for name in paid_arms if capture and capture["profile"] == "counterbalanced-v2"
                            and name.startswith("random68"))):
        if arm not in measured:
            continue
        endpoints = {}
        for i, metric in enumerate(("recall", "ndcg")):
            values = {query: measured[arm][query][i] - measured["full100"][query][i] for query in queries}
            directions = Counter(int(delta > 1e-12) - int(delta < -1e-12) for delta in values.values())
            interval = bootstrap_cluster([dict(block=groups[query], delta=delta, weight=1) for query, delta in values.items()])
            if f"{metric}_lower95" in receipt["fixtures"][arm]:
                saved = receipt["fixtures"][arm][f"{metric}_lower95"]
                lo, hi = interval["ci95"]
                require(saved is None if counterbalanced and hi == lo else
                        saved is not None and isclose(interval["lower95"], saved, abs_tol=1e-12),
                        "BEIR paired quality lower bound differs on independent scores")
            if counterbalanced:
                interval["observed_delta_range"] = [min(values.values()), max(values.values())]
                if interval["ci95"][0] == interval["ci95"][1]:
                    interval.update(ci95=None, lower95=None, upper95=None)
            endpoints[metric] = dict(wins=directions[1], losses=directions[-1], ties=directions[0], **interval)
        paired[arm] = endpoints
    return dict(corpus=corpus, queries=len(queries), normalized_query_groups=len({normalize(query) for query in queries.values()}),
                independent_groups=len(group_order), paired_quality_vs_full100=paired, offers=offers,
                query_ids_sha256=digest(encode(sorted(queries))), documents=len(documents), index=index, split=split,
                lexical_prepare_ns=receipt["lexical_index_build_ns"], worker_prepare_ns=receipt["dense_index_build_ns"],
                metrics=results, receipt_sha256=file_hash(directory / "receipt.json"))


def qualification_spot(run):
    execution_path = run / "execution.json"
    execution = read_json(execution_path.read_bytes())
    name, = execution["offers"]
    design = BEIR_SPOTS[name]
    stage = execution["stages"][name]
    caps = {design["cap_seconds"], design.get("qualification_cap_seconds", design["cap_seconds"])}
    planned = dict(projected=design["groups"], timed=1, roster_sha256=design["roster_sha256"])
    require(execution["timing_profile"] == "counterbalanced-v2" and execution["spot_check"] == design["id"]
            and execution["offers"][name] == planned and execution["stages"].keys() == {name}
            and execution["prior_execution_sha256"] is None and stage["cap_seconds"] in caps
            and stage["exit_code"] == stage["remaining_job_processes"] == 0
            and 0 < stage["elapsed_ns"] <= stage["cap_seconds"] * 10**9
            and execution["model_check_sha256"] == design["model_check_sha256"]
            and execution["pilot_sha256"] == design["pilot_sha256"],
            "BEIR qualification spot differs from its pinned terminal workload")
    data = Path(read_json((run / "preflight.json").read_bytes())["data"])
    audited = verify(data, run / name, name, count=design["groups"], spot_check=True)
    require(audited["queries"] == planned["projected"] and audited["query_ids_sha256"] == planned["roster_sha256"]
            and audited["metrics"]["full100"]["live_queries"] == planned["timed"],
            "BEIR qualification spot has missing projected or timed offers")
    return dict(schema=1, corpus=name, execution_sha256=file_hash(execution_path), audit=audited)


def audit_capture_prefix(directory, records, queries, *, profile, stride):
    """Reconcile durable paired rows without opening judgments or filling missing work."""
    roster = sorted(queries)

    def complete_lines(name):
        path = directory / name
        if not path.is_file():
            return [], None
        raw = path.read_bytes()
        return [read_json(line) for line in raw.splitlines(keepends=True) if line.endswith(b"\n")], digest(raw)

    cached, cache_pin = complete_lines("logits.jsonl")
    capture, capture_pin = complete_lines("public-ranking.jsonl")
    require(0 <= len(cached) - len(capture) <= 1 and [row["query"] for row in cached] == roster[:len(cached)]
            and [row["query"] for row in capture] == roster[:len(capture)],
            "partial BEIR retained lines are not an exact paired prefix")
    policies = beir_arms(profile)
    sources = {(row["source_id"], row["revision"]) for row in records}
    planned_timed = len(roster[::stride]) if stride else 0
    arms = {name: dict(planned_offers=planned_timed, retained_offers=0, completed_offers=0, paid_pairs=0,
                      rerank_and_tail_ns=0, replay_mismatches=0) for name in policies}
    timed, dense_ns = 0, 0
    for ordinal, reference in enumerate(cached):
        pool = [tuple(key) for key in reference["pool"]]
        dense, logits, tail, lengths, cap = (reference[key] for key in
            ("dense", "logits", "tail", "reranker_lengths", "reranker_max_length"))
        require(len(set(pool)) == len(dense) == len(logits) == len(lengths) == len(pool) == 100 and set(pool) <= sources
                and all(type(value) in (int, float) and isfinite(value) for value in [*dense, *logits])
                and all(a >= b for a, b in zip(dense, dense[1:])) and type(cap) is int and cap > 0
                and all(type(n) is int and n > 0 for n in lengths) and len(tail) == len(set(tail)) == 4
                and all(type(i) is int and 64 <= i < 100 for i in tail), "invalid partial BEIR cached offer")
        if ordinal == len(capture):
            break
        observed = capture[ordinal]
        order = beir_timing_order(policies, ordinal // stride, profile) if stride and ordinal % stride == 0 else []
        lexical = [tuple(key) for key in observed["lexical"]]
        require([arm["arm"] for arm in observed["live"]] == order and len(lexical) == len(set(lexical)) == 100
                and set(lexical) <= sources and type(observed["dense_ns"]) is int and observed["dense_ns"] >= 0,
                "invalid partial BEIR offer or comparator roster")
        timed += bool(order)
        dense_ns += observed["dense_ns"]
        for arm in observed["live"]:
            policy, seed = policies[arm["arm"]]
            saved = arm["receipt"]
            duration = arm["rerank_and_tail_ns"]
            require(arm["seed"] == seed and type(duration) is int and duration >= 0,
                    "invalid partial BEIR timing or comparator seed")
            physical = dict(zip(saved["positions"], saved["logits"], strict=True))
            reproduced = rerank(dense, pool, policy, 100, lambda batch: [physical.get(i, float("nan")) for i in batch],
                                 tail=tail, seed=seed)
            require(encode(saved) == encode(reproduced), "partial BEIR paid ledger differs from its retained logits")
            projected = rerank(dense, pool, policy, 100, lambda batch: [logits[i] for i in batch], tail=tail, seed=seed)
            summary = arms[arm["arm"]]
            summary["replay_mismatches"] += any(encode(saved[key]) != encode(projected[key]) for key in
                                               ("pairs", "target", "incomplete", "positions", "batches", "ranking"))
            summary["paid_pairs"] += reproduced["pairs"]
            summary["rerank_and_tail_ns"] += duration
            summary["retained_offers"] += 1
            summary["completed_offers"] += not reproduced["incomplete"]
    return dict(planned_projected=len(roster), retained_projected=len(capture), planned_timed=planned_timed,
                retained_timed=timed, replay_mismatches=sum(arm["replay_mismatches"] for arm in arms.values()),
                retained_cache_offers=len(cached), retained_cache_pairs=100 * len(cached), observed_dense_ns=dense_ns,
                cached_sha256=cache_pin, capture_sha256=capture_pin, observed_arms=arms, scoring="unscored partial capture")


def sweep_prefix(data, directory, corpus):
    plan = BEIR_SWEEP_OFFERS[corpus]
    _, split, records, queries, _ = beir_development(data, corpus, {"panels": None}, plan["projected"],
                                                    defer_qrels=True, skip_groups=8)
    require(split == "train" and len(queries) == plan["projected"] and digest(encode(sorted(queries))) == plan["roster_sha256"],
            "partial BEIR evidence differs from the frozen offer roster")
    result = audit_capture_prefix(directory, records, queries, profile="counterbalanced-v2", stride=2)
    return {key: result[key] for key in ("retained_projected", "retained_timed", "replay_mismatches", "cached_sha256",
                                        "capture_sha256", "scoring")}


def qualification_sweep(run, protocol, corpora, *, data=None):
    corpora = sweep_corpora(corpora)
    execution_path = run / "execution.json"
    raw = execution_path.read_bytes()
    execution = read_json(raw)
    legacy = protocol == "original-wall-v2" and digest(raw) == ORIGINAL_SWEEP_PIN
    require(execution["timing_profile"] == "counterbalanced-v2" and execution["prior_execution_sha256"] is None
            and execution["offers"] == {name: BEIR_SWEEP_OFFERS[name] for name in corpora}
            and execution["stages"].keys() <= set(corpora)
            and execution["model_check_sha256"] == BEIR_SPOT["model_check_sha256"]
            and (legacy or execution.get("sweep_profile") == protocol and execution["pilot_sha256"] == BEIR_SPOT["pilot_sha256"]),
            "BEIR sweep differs from the approved roster, callbacks or timing plan")
    if data is None:
        data = Path(read_json((run / "preflight.json").read_bytes())["data"])
    complete, partial = {}, {}
    for name in corpora:
        stage = execution["stages"].get(name)
        if stage is None:
            partial[name] = dict(status="not-started", planned=BEIR_SWEEP_OFFERS[name])
            continue
        require(stage["remaining_job_processes"] == 0 and stage["cap_seconds"] == BEIR_SWEEP_CAPS[protocol][name]
                and 0 < stage["elapsed_ns"] <= stage["cap_seconds"] * 10**9, "BEIR sweep exceeded wall or cleanup requirements")
        if stage["exit_code"] == 0:
            result = verify(data, run / name, name)
            require(BEIR_SWEEP_OFFERS[name] == dict(projected=result["queries"], roster_sha256=result["query_ids_sha256"],
                                                   timed=result["metrics"]["full100"]["live_queries"]),
                    "a completed BEIR sweep corpus has missing planned offers")
            complete[name] = result
        else:
            partial[name] = dict(status="unsealed", planned=BEIR_SWEEP_OFFERS[name], **sweep_prefix(data, run / name, name))
    return dict(schema=1, protocol=protocol, timing_profile="counterbalanced-v2", execution_sha256=digest(raw),
                requested=corpora, complete=not partial, corpora=complete, partial=partial,
                planned_projected=18 * len(corpora), planned_timed=9 * len(corpora))


def qualification_train(run, corpus):
    kind, quick_pin, receipt_pin = HISTORICAL_TRAIN[corpus]
    directory = run / corpus
    execution = run / "execution.json"
    require(file_hash(execution) == HISTORICAL_EXECUTION[kind]
            and file_hash(directory / "quick-receipt.json") == quick_pin and file_hash(directory / "receipt.json") == receipt_pin,
            "BEIR offline qualification requires the exact frozen training capture and wall receipt")
    stage = read_json(execution.read_bytes())["stages"][corpus]
    require(stage["exit_code"] == stage["remaining_job_processes"] == 0
            and 0 < stage["elapsed_ns"] <= stage["cap_seconds"] * 10**9, "BEIR training run lacked clean terminal evidence")
    data = Path(read_json((run / "data-binding.json").read_bytes())["data"])
    return dict(schema=1, corpus=corpus, scope="historical BEIR training replay", capture_elapsed_ns=stage["elapsed_ns"],
                audit=verify(data, directory, corpus), execution_sha256=HISTORICAL_EXECUTION[kind])


def retain_qualification_train(data, source, corpus, out):
    root = source / HISTORICAL_TRAIN[corpus][0]
    directory = out / corpus
    directory.mkdir(parents=True)
    copyfile(root / "execution.json", out / "execution.json")
    source_panel = root / corpus
    for path in (*source_panel.glob("*.trec"), *(source_panel / name for name in
                 ("quick-receipt.json", "receipt.json", "logits.jsonl"))):
        copyfile(path, directory / path.name)
    atomic_json(out / "data-binding.json", dict(data=str(data.resolve())))
    atomic_json(out / "qualification-replay.json", qualification_train(out, corpus))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--recovered", type=Path)
    parser.add_argument("--qualification-replay", choices=tuple(HISTORICAL_TRAIN))
    parser.add_argument("--sweep-audit", choices=BEIR_SWEEP_CAPS)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.sweep_audit:
        execution = read_json((args.run / "execution.json").read_bytes())
        result = qualification_sweep(args.run, args.sweep_audit, list(execution["offers"]), data=args.data)
        require(not args.out.exists(), "BEIR sweep audit needs a new destination")
        atomic_json(args.out, result)
        return 0 if result["complete"] else 2
    if args.qualification_replay:
        require(args.recovered is None and not args.out.exists(), "BEIR qualification replay requires a new output path")
        retain_qualification_train(args.data, args.run, args.qualification_replay, args.out)
        return 0
    execution_path = args.run / "execution.json"
    execution = read_json(execution_path.read_bytes())
    counterbalanced = execution.get("timing_profile") == "counterbalanced-v2"
    spot = "spot_check" in execution
    if spot:
        require(len(execution["offers"]) == 1, "a BEIR spot check covers one frozen corpus")
        name, = execution["offers"]
        design = BEIR_SPOTS.get(name)
        require(counterbalanced and design and execution["spot_check"] == design["id"]
                and execution["offers"] == {name: dict(projected=design["groups"], timed=1, roster_sha256=design["roster_sha256"])},
                "BEIR spot check receipt differs from the committed roster")
    names = (name,) if spot else ("scifact", "nfcorpus", "fiqa")
    if counterbalanced and args.recovered:
        parser.error("the bounded counterbalanced plan has no recovery allocation")
    result, missing = {}, {}
    for name in names:
        try:
            directory = completed_corpus(args.run, args.recovered, name)
        except FileNotFoundError:
            if not counterbalanced:
                raise
            missing[name] = execution["stages"].get(name, {"status": "not_started"})
            continue
        result[name] = verify(args.data, directory, name, spot_check=spot)
        if counterbalanced:
            planned = execution["offers"][name]
            observed = result[name]
            require(planned == dict(projected=observed["queries"], roster_sha256=observed["query_ids_sha256"],
                                    timed=observed["metrics"]["full100"]["live_queries"]),
                    f"{name} audited coverage differs from the committed execution roster")
    audit = {"schema": 1, "scope": "bounded train-only diagnostics", "corpora": result}
    if counterbalanced:
        audit.update(timing_profile="counterbalanced-v2", planned_corpora=len(names), missing_corpora=missing,
                     planned_offers=execution["offers"], execution_sha256=file_hash(execution_path))
    atomic_json(args.out, audit)
    return 2 if missing else 0


def completed_corpus(primary, recovered, name):
    receipt = primary / "execution.json"
    prior = read_json(receipt.read_bytes())["stages"].get(name)
    if prior is None:
        raise FileNotFoundError(f"{name} has no terminal execution receipt")
    if prior["exit_code"] == 0 and prior["remaining_job_processes"] == 0:
        return primary / name
    if recovered is None:
        raise FileNotFoundError(f"{name} has no completed measurement")
    recovered_receipt = read_json((recovered / "execution.json").read_bytes())
    retry = recovered_receipt["stages"].get(name)
    require(prior["exit_code"] is None and prior["remaining_job_processes"] == 0
            and recovered_receipt["prior_execution_sha256"] == file_hash(receipt)
            and retry and retry["exit_code"] == 0 and retry["remaining_job_processes"] == 0,
            f"{name} recovery is not bound to a reaped expiration")
    return recovered / name


if __name__ == "__main__":
    raise SystemExit(main())
