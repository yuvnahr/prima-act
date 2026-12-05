"""Export measured matched offers and verify a published research readiness bundle."""
import argparse
from collections import Counter
import json
from math import isclose
from pathlib import Path
import re

from ..wire import digest, encode, read_json, require
from .data import file_hash
from .datasets import sources
from .quick_process import atomic_json
from .research_history import portable
from .statistics import bootstrap_cluster


FILES = {"inventory.json", "checks.json", "task-ledger.json", "matched-offers.json", "matched-pairs.json"}
ENDPOINTS = ("global_strict", "validated", "application")
ARMS = ("Fixed32", "C", "Reuse")
SHA256 = re.compile(r"[0-9a-f]{64}")


def load(path):
    return read_json(path.read_bytes())


def matched_offers(run, plan):
    frozen = load(plan)
    execution = load(run / "execution.json")
    report = load(run / "report-offline.json")
    require((run / "report-offline.json").read_bytes() == (run / "report.json").read_bytes(), "offline matched report differs")
    require(execution["exit_code"] == 0 and execution["remaining_job_processes"] == 0
            and file_hash(plan) == execution["plan_sha256"], "matched execution did not cleanly finish the pinned plan")
    input_grid = {row["key"]: row for row in load(run / "grid.json")}
    require(len(input_grid) == len(report["cells"]) == sum(len(block["order"]) for block in frozen["blocks"]),
            "matched grid and report coverage differ")
    cells = []
    for cell in report["cells"]:
        require(cell["status"] == "complete/audited" and cell["planned"] == 1, "cannot export unaudited matched offer")
        spec = input_grid[cell["key"]]
        path = run / cell["key"]
        seal = load(path / "sealed.json")
        require(set(seal["files"]) == {"inputs.json", "trace.json", "audit.json"}
                and all(file_hash(path / name) == value for name, value in seal["files"].items())
                and load(path / "inputs.json") == spec, "matched seal does not bind the measured inputs")
        trace, = load(path / "trace.json")["rows"]
        require(trace["used"] == cell["resources"], "matched offer and replay ledgers differ")
        attempts = [dict(frontier=attempt["frontier"], accepted=attempt["accepted"], started_at_ns=attempt["started_at"],
                         checked_at_ns=attempt["checked_at"], outcome=attempt["outcome"], approved=attempt["approved"] is not None,
                         charges=attempt["charges"], reader_cuda_ns=attempt.get("compute", {}).get("reader_cuda_stream_ns", 0),
                         retrieval_target=attempt["retrieval"]["target"], reused_pairs=attempt.get("reuse", {}).get("reused_pairs", 0))
                    for attempt in trace["attempts"]]
        cells.append(dict(block=cell["block"], arm=cell["arm"], seed=spec["seed"],
                          group_sha256=digest(encode(spec["demands"][0]["group"])), seal_sha256=file_hash(path / "sealed.json"),
                          offered=1, completed=1, endpoints=cell["endpoints"], publications=cell["publications"], harm=cell["harmful"],
                          arrival_ns=trace["arrival"], deadline_ns=trace["deadline"], queue_ns=cell["queue_p50_ns"],
                          terminal_ns=trace["terminal_at"], window_ns=cell["observation_ns"],
                          index_prepare_ns=cell["index_prepare_ns"], probe_ns=cell["probe_p50_ns"], goodput=cell["goodput"],
                          reader_cuda_ns=cell["compute"]["reader_cuda_stream_ns"], resources=cell["resources"], attempts=attempts,
                          reused_reader_calls=cell["reuse_reader_calls"]))
    return dict(schema=1, scope="three controlled CUDA development blocks", source_revision=execution["source_revision"],
                plan_sha256=digest(encode(frozen)), execution=execution,
                report_sha256=file_hash(run / "report-offline.json"), offers=cells)


def paired(offers):
    blocks = {}
    for offer in offers:
        key = blocks.setdefault(offer["block"], {})
        require(offer["arm"] not in key, "duplicate matched arm")
        key[offer["arm"]] = offer
    results = []
    for candidate in ARMS:
        rows = []
        for block, cells in blocks.items():
            base, tested = (cells[name] for name in ("B", candidate))
            require(base["group_sha256"] == tested["group_sha256"] and base["seed"] == tested["seed"]
                    and base["deadline_ns"] == tested["deadline_ns"], "matched pair input bindings differ")
            delta = {name: tested["endpoints"][name] - base["endpoints"][name] for name in ENDPOINTS}
            rows.append(dict(block=block, group_sha256=base["group_sha256"], seed=base["seed"], delta=delta,
                             pairs_delta=tested["resources"]["pairs"] - base["resources"]["pairs"],
                             reader_calls_delta=tested["resources"]["reader_calls"] - base["resources"]["reader_calls"],
                             reader_cuda_ns=[base["reader_cuda_ns"], tested["reader_cuda_ns"]]))
        strict = Counter(row["delta"]["global_strict"] for row in rows)
        leave_one_out = [(strict[1] - strict[-1] - row["delta"]["global_strict"]) / (len(rows) - 1) for row in rows]
        results.append(dict(reference="B", candidate=candidate, planned=len(rows), audited=len(rows), wins=strict[1],
                            losses=strict[-1], ties=strict[0], cells=rows, leave_one_out_range=[min(leave_one_out), max(leave_one_out)],
                            inference="descriptive"))
    return results


def checksum_manifest(bundle):
    files = {name: dict(bytes=(bundle / name).stat().st_size, sha256=file_hash(bundle / name)) for name in sorted(FILES)}
    atomic_json(bundle / "manifest.json", {"schema": 1, "kind": "prima-act-research-readiness", "files": files})


def verify_beir(corpora):
    expected = {"scifact": (5183, 21, 9), "nfcorpus": (3633, 15, 8), "fiqa": (57638, 225, 8)}
    require(corpora.keys() == expected.keys(), "incomplete B04 corpus coverage")
    for name, (documents, shards, n) in expected.items():
        row = corpora[name]
        index = row["index"]
        offers = row["offers"]
        require(row["split"] == "train" and len(offers) == row["queries"] == n and row["documents"] == documents
                and index["restored_shards"] == index["shards"] == shards and index["encoded_documents"] == 0,
                "invalid B04 sample or index coverage")
        groups = {(offer["group_sha256"], offer["group_order"]) for offer in offers}
        require(len({offer["query_sha256"] for offer in offers}) == n and len(groups) == row["independent_groups"]
                and len({key for key, _ in groups}) == len(groups) and {order for _, order in groups} == set(range(len(groups))),
                "invalid B04 query or group coverage")
        for arm, totals in row["metrics"].items():
            for field, reported in (("recall", "recall"), ("ndcg", "ndcg"), ("pairs", "pairs_per_query")):
                require(isclose(sum(offer["metrics"][arm][field] for offer in offers) / n,
                                totals[reported], abs_tol=1e-12), "portable B04 aggregate differs")
            if "live_queries" in totals:
                live = [offer["live"][arm] for offer in offers]
                require(totals["live_queries"] == n and totals["completed"] == sum(x["completed"] for x in live)
                        and totals["live_pairs"] == sum(x["pairs"] for x in live)
                        and totals["replay_mismatches"] == sum(not x["replay_equal"] for x in live), "portable B04 live ledger differs")
        for arm, endpoints in row["paired_quality_vs_full100"].items():
            for field, endpoint in endpoints.items():
                values = [dict(block=offer["group_order"], weight=1,
                               delta=offer["metrics"][arm][field] - offer["metrics"]["full100"][field]) for offer in offers]
                directions = Counter(int(obs["delta"] > 1e-12) - int(obs["delta"] < -1e-12) for obs in values)
                interval = bootstrap_cluster(values)
                require((directions[1], directions[-1], directions[0]) == (endpoint["wins"], endpoint["losses"], endpoint["ties"])
                        and all(isclose(interval[key], endpoint[key], abs_tol=1e-12)
                                for key in ("point", "lower95", "upper95")), "portable B04 paired scores differ")


def verify_matched_offer(row):
    attempts, endpoints, resources = row["attempts"], row["endpoints"], row["resources"]
    fields = ("offered", "completed", "publications", "harm", "arrival_ns", "deadline_ns", "queue_ns", "terminal_ns",
              "window_ns", "index_prepare_ns", "reader_cuda_ns", "reused_reader_calls", "seed")
    require(all(type(row[field]) is int and row[field] >= 0 for field in fields)
            and row["offered"] == row["completed"] == 1 and SHA256.fullmatch(row["seal_sha256"])
            and set(endpoints) == set(ENDPOINTS) and all(type(n) is int and n in (0, 1) for n in endpoints.values()),
            "portable matched score schema differs")
    published = row["publications"]
    require(0 <= endpoints["global_strict"] <= endpoints["validated"] <= published <= 1
            and endpoints["application"] <= published and endpoints["global_strict"] + row["harm"] <= published,
            "portable matched endpoints contradict publication")
    require(row["arrival_ns"] <= row["deadline_ns"] and row["arrival_ns"] <= row["terminal_ns"] <= row["window_ns"]
            and row["queue_ns"] <= row["terminal_ns"] - row["arrival_ns"]
            and (row["probe_ns"] is None or (type(row["probe_ns"]) is int and row["probe_ns"] >= 0))
            and type(row["goodput"]) in (int, float) and row["window_ns"] > 0
            and isclose(row["goodput"], endpoints["validated"] * 10**9 / row["window_ns"], abs_tol=1e-12),
            "portable matched observation time or goodput differs")
    charges, gpu = Counter(), 0
    previous_time, previous_frontier = row["arrival_ns"], -1
    for i, attempt in enumerate(attempts):
        fields = ("frontier", "accepted", "started_at_ns", "checked_at_ns", "reader_cuda_ns", "retrieval_target", "reused_pairs")
        require(all(type(attempt[field]) is int and attempt[field] >= 0 for field in fields)
                and type(attempt["approved"]) is bool
                and previous_time <= attempt["started_at_ns"] <= attempt["checked_at_ns"] <= row["terminal_ns"]
                and previous_frontier < attempt["frontier"] <= attempt["accepted"],
                "portable matched attempt chronology or approval differs")
        previous_time, previous_frontier = attempt["checked_at_ns"], attempt["frontier"]
        if i + 1 < len(attempts):
            require(attempt["outcome"] == "stale_frontier" and attempt["frontier"] < attempt["accepted"]
                    and previous_time < row["deadline_ns"], "portable matched retry has no eligible disposition")
        require(all(type(value) is int and value >= 0 for value in attempt["charges"].values()),
                "portable matched attempt has an invalid charge")
        charges.update(attempt["charges"])
        gpu += attempt["reader_cuda_ns"]
    require(encode(dict(charges)) == encode(resources) and gpu == row["reader_cuda_ns"], "portable matched totals differ")
    require(published == int(bool(attempts and attempts[-1]["outcome"] == "published")),
            "portable matched terminal disposition contradicts publication")
    if published:
        last = attempts[-1]
        require(last["approved"] and last["frontier"] == last["accepted"] and last["checked_at_ns"] < row["deadline_ns"],
                "portable matched publication lacks timely current approval")


def verify_bundle(bundle, plan, historical, *, expected_sha256=None):
    if expected_sha256 is not None:
        require(SHA256.fullmatch(expected_sha256) and file_hash(bundle / "manifest.json") == expected_sha256,
                "readiness bundle differs from the trusted outer digest")
    manifest = load(bundle / "manifest.json")
    require(type(manifest["schema"]) is int and manifest["schema"] == 1 and manifest["kind"] == "prima-act-research-readiness"
            and manifest["files"].keys() == FILES and {p.name for p in bundle.iterdir()} == FILES | {"manifest.json"},
            "readiness bundle member list differs")
    for name, pin in manifest["files"].items():
        path = bundle / name
        require(path.is_file() and not path.is_symlink() and type(pin["bytes"]) is int and path.stat().st_size == pin["bytes"]
                and file_hash(path) == pin["sha256"], f"readiness payload differs: {name}")
    checks = load(bundle / "checks.json")
    if "beir" in checks:
        verify_beir(checks["beir"]["corpora"])
    if "secondary" in checks:
        from .secondary_audit import summarize

        cards = checks["secondary"]["cards"]
        require(cards.keys() == {"B09", "B10", "B11"}
                and all(summarize(card, row["cells"]) == row["summary"] for card, row in cards.items()),
                "portable secondary results do not regenerate")
    if "extensions" in checks:
        extensions = checks["extensions"]
        stress = extensions["completed"].get("stress") or extensions.get("stress_partial")
        if stress:
            for cell in stress["cells"]:
                if cell["status"] != "complete/audited":
                    continue
                offers = cell["offers"]
                require(len(offers) == cell["planned"] == len({row["offer_sha256"] for row in offers})
                        and cell["endpoints"] == {key: sum(row[field] for row in offers) for key, field in
                            (("global_strict", "strict"), ("validated", "validated"), ("application", "application"))}
                        and cell["publications"] == sum(row["published"] for row in offers)
                        and cell["harmful"] == sum(row["harmful"] for row in offers),
                        "portable edit-active stress aggregates do not regenerate")
    require(checks["run2_portable"] == portable(historical), "Run 2 portable census differs from the research checks")
    assets = load(bundle / "inventory.json")["public_release_files"]
    pins = sources()
    require(assets.keys() == pins.keys(), "public release input scope differs")
    for name, (url, method, expected, provenance) in pins.items():
        row = assets[name]
        require(row["url"] == url and all(row[key] == value for key, value in provenance.items()) and row["pin"] == {
            "method": method, "value": expected}, "inventory source binding differs")
        if row["hash_verified"] == "PASS":
            require(SHA256.fullmatch(row["sha256"]) and (method != "sha256" or row["sha256"] == expected),
                    "inventory records a pass without matching observed bytes")
    full = load(bundle / "matched-offers.json")
    frozen = load(plan)
    expected = [(block["id"], arm, block["seed"], block["group_sha256"], block["deadline_seconds"] * 10**9)
                for block in frozen["blocks"] for arm in block["order"]]
    observed = [(row["block"], row["arm"], row["seed"], row["group_sha256"], row["deadline_ns"]) for row in full["offers"]]
    require(type(full["schema"]) is int and full["schema"] == 1 and full["plan_sha256"] == digest(encode(frozen))
            and observed == expected and len({row["seal_sha256"] for row in full["offers"]}) == len(observed),
            "portable matched offer identities or order differ from the plan")
    for row in full["offers"]:
        verify_matched_offer(row)
    require(paired(full["offers"]) == load(bundle / "matched-pairs.json"), "portable matched tables do not regenerate")
    ledger = load(bundle / "task-ledger.json")
    require([row["number"] for row in ledger["prior_tasks"]] == list(range(1, 27)), "prior task ledger coverage differs")
    require(set(ledger["verdicts"]) == {"historical_recovery", "local_access", "collaborator_rebuild", "development_execution",
                                      "mechanism_attribution", "confirmatory_eligibility"}, "readiness verdict dimensions differ")
    require(ledger["verdicts"]["confirmatory_eligibility"] == "BLOCKED",
            "historical development release cannot attest to confirmatory eligibility")
    return dict(payloads=len(FILES), pinned_input_rows=len(assets), matched_offers=len(observed),
                prior_tasks=len(ledger["prior_tasks"]), byte_integrity="PASS", internal_consistency="PASS",
                outer_digest="PASS" if expected_sha256 else "UNVERIFIABLE", raw_replay="UNVERIFIABLE",
                fresh_inference="UNVERIFIABLE", independent_truth="UNVERIFIABLE")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export-matched", "seal", "verify"))
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--plan", type=Path, default=Path("configs/research-matched-v2.json"))
    parser.add_argument("--run", type=Path)
    parser.add_argument("--expected-sha256", help="trusted SHA-256 of the release manifest")
    parser.add_argument("--historical", type=Path, default=Path("benchmark-results/20261204-031138-d31a4b79"))
    args = parser.parse_args()
    if args.action == "export-matched":
        if args.run is None:
            parser.error("matched export needs --run and the exact --plan bytes from the tested checkout")
        args.bundle.mkdir(parents=True, exist_ok=True)
        compact = matched_offers(args.run, args.plan)
        atomic_json(args.bundle / "matched-offers.json", compact)
        atomic_json(args.bundle / "matched-pairs.json", paired(compact["offers"]))
    elif args.action == "seal":
        checksum_manifest(args.bundle)
    else:
        print(json.dumps(verify_bundle(args.bundle, args.plan, args.historical, expected_sha256=args.expected_sha256), indent=2))


if __name__ == "__main__":
    main()
