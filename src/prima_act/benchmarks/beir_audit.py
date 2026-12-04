"""Rescore measured B04 rankings against the pinned development judgments."""
import argparse
from collections import Counter, defaultdict
from math import isclose, log2
from pathlib import Path

from ..wire import digest, encode, read_json, require
from .data import connected_groups, file_hash, normalize
from .quick_panels import beir_development
from .quick_process import atomic_json
from .retrieval import FIXED
from .statistics import bootstrap_cluster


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


def verify(data, directory, corpus, count=8):
    path, split, documents, queries, qrels = beir_development(data, corpus, {"panels": None}, count)
    quick = read_json((directory / "quick-receipt.json").read_bytes())
    receipt = read_json((directory / "receipt.json").read_bytes())
    index = quick["prepared_dense_index"]
    require(split == quick["split"] == "train" and set(quick["query_ids"]) == queries.keys()
            and file_hash(path) == quick["source_sha256"] and index["encoded_documents"] == 0
            and index["restored_shards"] == index["shards"] and index["documents"] == len(documents)
            and receipt["queries"] == len(queries), "B04 receipt is missing a full restored index or selected queries")
    cases = {row["query"]: row["metrics"] for row in receipt["rows"]}
    require(len(cases) == len(receipt["rows"]) == len(queries) and cases.keys() == queries.keys(), "B04 metric coverage differs")
    expected_arms = {*FIXED, "prefix", "probe68", "random68", "dense", "bm25", "rrf", "depth_matched", "dense_tail"}
    require(receipt["fixtures"].keys() == expected_arms, "B04 arm set differs")
    live = defaultdict(dict)
    for row in receipt["live"]:
        require(row["query"] not in live[row["arm"]], "duplicate live BEIR offer")
        live[row["arm"]][row["query"]] = row
    require(live.keys() == {*FIXED, "prefix", "probe68", "random68"}, "missing live reranking arms")
    results, measured = {}, {}
    for arm, published in receipt["fixtures"].items():
        ranking = trec(directory / f"{arm}.trec", arm, qrels)
        values = {query: scores(result, qrels[query]) for query, result in ranking.items()}
        measured[arm] = values
        for query, observed in values.items():
            require(all(isclose(value, cases[query][arm][metric], abs_tol=1e-12)
                        for metric, value in zip(("recall", "ndcg"), observed)), "saved per-query score differs from independent scoring")
        rates = {metric: sum(row[i] for row in values.values()) / len(values) for i, metric in enumerate(("recall", "ndcg"))}
        require(all(isclose(rate, published[metric], abs_tol=1e-12) for metric, rate in rates.items()),
                "B04 aggregate differs from independent scoring")
        result = results[arm] = rates | {"pairs_per_query": published["pairs"]}
        if arm in live:
            require(live[arm].keys() == queries.keys(), "incomplete live B04 timing coverage")
            durations = []
            for query, row in sorted(live[arm].items()):
                ranked = [doc for doc, _ in row["receipt"]["ranking"]]
                actual = scores(ranked, qrels[query])
                require(all(isclose(value, row["conditional"][metric], abs_tol=1e-12)
                            for metric, value in zip(("recall", "ndcg"), actual))
                        and row["pairs"] == row["receipt"]["pairs"], "live B04 metrics or pair ledger differs")
                require(not row["replay_equal"] or (ranked == ranking[query] and row["pairs"] == cases[query][arm]["pairs"]),
                        "B04 live result claims parity with a different replay")
                durations.append(row["dense_ns"] + row["rerank_and_tail_ns"])
            result.update(live_queries=len(live[arm]), live_pairs=sum(row["pairs"] for row in live[arm].values()),
                          completed=sum(row["completed"] for row in live[arm].values()),
                          replay_mismatches=sum(not row["replay_equal"] for row in live[arm].values()),
                          p50_live_ns=published["p50_live_ns"], p95_live_ns=published["p95_live_ns"],
                          min_live_ns=min(durations), max_live_ns=max(durations))
    groups = connected_groups(list(queries), ((key, ["q:" + normalize(queries[key]), *(
        "d:" + doc for doc, grade in truth.items() if grade > 0)]) for key, truth in qrels.items()))
    group_order = {group: i for i, group in enumerate(sorted(set(groups.values())))}
    offers = []
    for query in sorted(queries):
        metrics = {arm: {"recall": value[query][0], "ndcg": value[query][1], "pairs": cases[query][arm]["pairs"]}
                   for arm, value in measured.items()}
        timing = {arm: {key: rows[query][key] for key in ("pairs", "completed", "dense_ns", "rerank_and_tail_ns", "replay_equal")}
                  for arm, rows in live.items()}
        offers.append(dict(query_sha256=digest(encode(query)), group_sha256=digest(encode(groups[query])), group_order=group_order[groups[query]],
                           metrics=metrics, live=timing))
    paired = {}
    for arm in ("fixed32", "fixed64", "fixed68", "prefix", "probe68"):
        if arm not in measured:
            continue
        endpoints = {}
        for i, metric in enumerate(("recall", "ndcg")):
            values = {query: measured[arm][query][i] - measured["full100"][query][i] for query in queries}
            directions = Counter(int(delta > 1e-12) - int(delta < -1e-12) for delta in values.values())
            interval = bootstrap_cluster([dict(block=groups[query], delta=delta, weight=1) for query, delta in values.items()])
            if arm in ("prefix", "probe68"):
                require(isclose(interval["lower95"], receipt["fixtures"][arm][f"{metric}_lower95"], abs_tol=1e-12),
                        "BEIR paired quality lower bound differs on independent scores")
            endpoints[metric] = dict(wins=directions[1], losses=directions[-1], ties=directions[0], **interval)
        paired[arm] = endpoints
    return dict(corpus=corpus, queries=len(queries), normalized_query_groups=len({normalize(query) for query in queries.values()}),
                independent_groups=len(group_order), paired_quality_vs_full100=paired, offers=offers,
                query_ids_sha256=digest(encode(sorted(queries))), documents=len(documents), index=index, split=split,
                lexical_prepare_ns=receipt["lexical_index_build_ns"], worker_prepare_ns=receipt["dense_index_build_ns"],
                metrics=results, receipt_sha256=file_hash(directory / "receipt.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--recovered", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = {name: verify(args.data, completed_corpus(args.run, args.recovered, name), name)
              for name in ("scifact", "nfcorpus", "fiqa")}
    atomic_json(args.out, {"schema": 1, "scope": "bounded train-only diagnostics", "corpora": result})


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
    main()
