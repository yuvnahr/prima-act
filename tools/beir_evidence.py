"""Export compact BEIR training evidence from terminal private receipts."""

import argparse
from pathlib import Path

from prima_act.benchmarks.data import file_hash
from prima_act.wire import digest, encode, read_json, require


CORPORA = {"scifact", "nfcorpus", "fiqa"}
TIMED_FIELDS = ("live_queries", "live_pairs", "completed", "replay_mismatches", "p50_live_ns", "p95_live_ns",
                "observed_paired_ranges")


def read(path):
    return read_json(path.read_bytes())


def measured(run):
    path = run / "execution.json"
    receipt = read(path)
    stages = {}
    for corpus, row in receipt["stages"].items():
        stage = {key: row[key] for key in ("exit_code", "elapsed_ns", "cap_seconds", "remaining_job_processes")}
        if row.get("status") == "operator_stop":
            stage["status"] = "operator_stop"
        stages[corpus] = stage
    result = dict(source_revision=receipt["source_revision"], execution_sha256=file_hash(path), stages=stages)
    if receipt.get("prior_execution_sha256"):
        result["prior_execution_sha256"] = receipt["prior_execution_sha256"]
    return receipt, result


def compact(parity_runs, timing_run, audit_path):
    attempts = []
    for run in parity_runs:
        receipt, attempt = measured(run)
        attempt["method"] = receipt["index_parity"]
        for corpus, stage in attempt["stages"].items():
            if stage["exit_code"] in (0, 2):
                path = run / f"{corpus}.json"
                row = read(path)["ranking_parity"]
                stage["parity"] = dict(receipt_sha256=file_hash(path), exact=row["exact"],
                    sample_documents=row["cold_documents"], corpus_documents=row["corpus_documents"],
                    full_index_all_vectors_cold=row["full_index_all_vectors_cold"], shards=row["cold_shards"],
                    queries=len(row["queries"]), sample_exact=sum(q["cold_sample_exact"] for q in row["queries"]),
                    refreshed_full_exact=sum(q["mixed_full_exact"] for q in row["queries"]))
        attempts.append(attempt)
    execution, timing = measured(timing_run)
    audit = read(audit_path)
    require(execution["timing_profile"] == audit["timing_profile"] == "counterbalanced-v2"
            and audit["execution_sha256"] == timing["execution_sha256"]
            and audit["planned_offers"] == execution["offers"], "BEIR audit differs from the terminal execution")
    timing.update(profile=audit["timing_profile"], planned=audit["planned_offers"], audit_sha256=file_hash(audit_path),
                  corpora={})
    for corpus, stage in timing["stages"].items():
        path = timing_run / corpus / "public-ranking.jsonl"
        raw = path.read_bytes() if path.is_file() else b""
        committed, _, _ = raw.rpartition(b"\n")
        if committed:
            committed += b"\n"
        captures = [read_json(line) for line in committed.splitlines()]
        require(len({row["query"] for row in captures}) == len(captures), "duplicate durable BEIR query")
        stage["durable"] = dict(projected=len(captures), timed=sum(bool(row["live"]) for row in captures),
                                ranking_prefix_sha256=digest(committed))
    for corpus, row in audit["corpora"].items():
        fields = ("recall", "ndcg", "pairs_per_query", *TIMED_FIELDS)
        timing["corpora"][corpus] = dict(queries=row["queries"], independent_groups=row["independent_groups"],
            query_ids_sha256=row["query_ids_sha256"], paired_quality_vs_full100=row["paired_quality_vs_full100"],
            receipt_sha256=row["receipt_sha256"], metrics={arm: {key: rate[key] for key in fields if key in rate}
                                                         for arm, rate in row["metrics"].items()})
    total = sum(stage["elapsed_ns"] for attempt in (*attempts, timing) for stage in attempt["stages"].values())
    result = dict(schema=1, purpose="development_only", parity_attempts=attempts, timing=timing, model_wall_ns=total)
    verify_evidence(result)
    return result


def verify_evidence(result):
    require(result["schema"] == 1 and result["purpose"] == "development_only", "BEIR evidence scope differs")
    timing = result["timing"]
    require(timing["profile"] == "counterbalanced-v2" and timing["planned"].keys() == CORPORA
            and timing["corpora"].keys() == {name for name, row in timing["stages"].items() if row["exit_code"] == 0},
            "BEIR timing completion and audit coverage differ")
    total = 0
    prior_runs = {}
    for attempt in (*result["parity_attempts"], timing):
        require(attempt["stages"].keys() <= CORPORA, "unknown BEIR corpus")
        if prior_sha := attempt.get("prior_execution_sha256"):
            prior = prior_runs.get(prior_sha)
            require(prior is not None, "missing earlier BEIR parity execution")
            expired = {name for name, row in prior["stages"].items() if row["exit_code"] is None and "status" not in row}
            require(prior.get("method") == attempt.get("method") == "wire-batches-top100"
                    and len(expired) == 1 and attempt["stages"].keys() == expired,
                    "BEIR parity recovery differs from its sole earlier expiry")
        require(attempt["execution_sha256"] not in prior_runs, "duplicate BEIR execution")
        prior_runs[attempt["execution_sha256"]] = attempt
        for stage in attempt["stages"].values():
            elapsed, cap = stage["elapsed_ns"], stage["cap_seconds"]
            require(type(cap) is int and 0 < cap <= 800 and type(elapsed) is int and 0 <= elapsed <= (cap + 1) * 10**9
                    and stage["remaining_job_processes"] == 0, "BEIR terminal model allocation differs")
            total += elapsed
            if "method" in attempt and stage["exit_code"] in (0, 2):
                require("parity" in stage, "BEIR terminal parity result is absent")
            if "parity" in stage:
                parity = stage["parity"]
                queries = parity["queries"]
                exact = all(row["vectors_exact"] for row in parity["shards"]) and (
                    parity["sample_exact"] == parity["refreshed_full_exact"] == queries)
                require(stage["exit_code"] in (0, 2) and parity["exact"] == exact == (stage["exit_code"] == 0)
                        and 0 < queries <= 3 and 0 <= parity["sample_exact"] <= queries
                        and 0 <= parity["refreshed_full_exact"] <= queries
                        and parity["sample_documents"] == sum(row["documents"] for row in parity["shards"]),
                        "BEIR cold vector and ranking parity counts differ")
    require(total == result["model_wall_ns"], "BEIR recorded model wall time differs")
    for name, offer in timing["planned"].items():
        require(offer["projected"] == 18 and offer["timed"] == 9, "BEIR planned cohort differs")
        if name in timing["stages"]:
            durable = timing["stages"][name]["durable"]
            require(0 <= durable["timed"] <= min(offer["timed"], durable["projected"])
                    and 0 <= durable["projected"] <= offer["projected"], "BEIR durable coverage exceeds the plan")
        if name not in timing["corpora"]:
            continue
        row = timing["corpora"][name]
        require(row["queries"] == offer["projected"] and row["query_ids_sha256"] == offer["roster_sha256"]
                and all(durable[key] == offer[key] for key in ("projected", "timed"))
                and 0 < row["independent_groups"] <= row["queries"], "BEIR audited cohort differs")
        for arm in ("full100", "fixed68", "probe68", "random68", "random68-seed29", "random68-seed43"):
            metrics = row["metrics"][arm]
            depth = 100 if arm == "full100" else 68
            require(metrics["live_queries"] == offer["timed"] and metrics["pairs_per_query"] == depth
                    and metrics["live_pairs"] == depth * offer["timed"]
                    and metrics["observed_paired_ranges"]["saved_pairs"] == [100 - depth] * 2,
                    "BEIR fixed-depth physical work differs from the planned comparison")
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parity", action="append", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = compact(args.parity, args.run, args.audit)
    with args.out.open("xb") as stream:
        stream.write(encode(result) + b"\n")


if __name__ == "__main__":
    main()
