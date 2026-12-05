"""Replay the retained MuSiQue extension and same-session edit-active stress block."""
import argparse
from collections import Counter
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from prima_act.benchmarks.certificate_panel import regenerate
from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.datasets import MUSIQUE_SCORER, checksum, sources
from prima_act.benchmarks.musique import musique_report, paired_musique
from prima_act.benchmarks.pilot import wiki_labels
from prima_act.benchmarks.quick_process import atomic_json
from prima_act.benchmarks.quick_work import verify_partition
from prima_act.wire import digest, encode, read_json, require


def read(path):
    return read_json(path.read_bytes())


def jsonl(path):
    return [read_json(line) for line in path.read_bytes().splitlines()]


def audit_musique(root, args, plan):
    history = args.historical_musique / "gold-subset.jsonl"
    archive = args.data / "musique/release.zip"
    scorer = args.data / "musique/scorer"
    require(file_hash(history) == plan["historical_musique_gold_sha256"]
            and file_hash(archive) == sources()["musique/release.zip"][2]
            and all(checksum(scorer / name, "git_blob") == pin for name, pin in MUSIQUE_SCORER.items()),
            "MuSiQue history, training release or evaluator differs from its pin")
    excluded = {row["id"] for row in jsonl(history)}
    gold_path = root / "gold-subset.jsonl"
    measured = jsonl(gold_path)
    with ZipFile(archive) as zipped, zipped.open("data/musique_full_v1.0_train.jsonl") as stream:
        rows = (read_json(line) for line in stream if line.strip())
        expected = paired_musique((row for row in rows if row["id"] not in excluded), plan["musique"]["train_groups"])
    require(measured == expected and digest(encode(sorted({row["id"] for row in expected}))) == plan["musique"]["group_ids_sha256"],
            "MuSiQue measured groups differ from the precommitment")
    scored = musique_report(root)
    receipt_path = root / "receipt.json"
    receipt = read(receipt_path)
    official = read_json(subprocess.check_output([sys.executable, "-B", "-X", "utf8", str(scorer / "evaluate_v1.0.py"),
                                                  str(root / "predictions.jsonl"), str(gold_path)]))
    require(official == receipt["metrics"], "independent official MuSiQue scorer disagrees")
    funnel = Counter()
    for item, link in zip(measured, receipt["ledger"], strict=True):
        terminal, = read(root / "traces" / link["trace"])["trace"]["rows"]
        funnel[terminal["outcome"]] += 1
        support = {str(row["idx"]) for row in item["paragraphs"] if row["is_supporting"]}
        for attempt in terminal["attempts"]:
            if item["answerable"]:
                funnel["answerable_full_dense_support"] += support <= {key for key, _ in attempt["dense_pool"]}
                funnel["answerable_full_packed_sources"] += support <= {span["source_id"] for span in attempt.get("packed_records", [])}
            funnel["reader_calls"] += len(attempt.get("reader", []))
            funnel["non_unknown_proposals"] += sum(row["answer"].strip().casefold() not in ("unknown", "")
                                                   for row in attempt.get("candidates", []))
    return dict(scored=scored, funnel=dict(funnel), receipt_sha256=file_hash(receipt_path),
                hop_offers=dict(Counter(str(len(row["question_decomposition"])) for row in measured)))


def audit_stress(root, args, plan):
    partition = verify_partition(args.development, "comparison")
    records = read(partition / "corpus.public.json")
    result = regenerate(root, records, wiki_labels(partition / "development.truth.json"))
    grid_path = root / "grid.json"
    grid = read(grid_path)
    require(len(grid) == len(result["cells"]) == 4 and not result["integrity"]["unverified_cells"]
            and all(spec["block"] == f'{plan["stress"]["index"]:02d}' and spec["comparison"] == "stress" for spec in grid),
            "edit-active stress grid contains unverified cells or differs from its plan")
    baseline = {row["source_id"]: row["sha256"] for row in records}
    cells = []
    for spec, row in zip(grid, result["cells"], strict=True):
        if row["status"] != "complete/audited":
            cells.append({key: row[key] for key in ("arm", "planned", "status")})
            continue
        trace = read(root / row["key"] / "trace.json")
        events = {event["id"]: event["record"] for event in spec["events"]}
        accepted = [(item["time"], events[item["event"]]) for item in trace["history"] if item["kind"] == "accepted"]
        demand = {item["id"]: item for item in spec["demands"]}
        scores = {item["id"]: item for item in read(root / row["key"] / "score.json")["rows"]}
        offers = []
        for terminal in trace["rows"]:
            key = terminal["id"]
            planned, score = demand[key], scores[key]
            lineage = planned["lineage"]
            overlaps = changed = cuda_ns = service_ns = 0
            for attempt in terminal["attempts"]:
                during = [event for tick, event in accepted if attempt["started_at"] <= tick < attempt["checked_at"]]
                overlaps += bool(during)
                changed += any(event["source_id"] == lineage and event["sha256"] != baseline[lineage] for event in during)
                cuda_ns += attempt.get("compute", {}).get("reader_cuda_stream_ns", 0)
                service_ns += attempt["checked_at"] - attempt["started_at"]
            offers.append(dict(offer_sha256=digest(encode(key)), group_sha256=digest(encode(planned["group"])),
                               seed=spec["seed"], stratum=planned["stratum"], outcome=terminal["outcome"],
                               published=score["published"], harmful=score["harmful"],
                               strict=score["success"], validated=score["validated_success"],
                               application=score["application_success"], resources=score["used"],
                               queue_ns=score["queue_ns"], terminal_ns=score["terminal_ns"], service_ns=service_ns,
                               reader_cuda_ns=cuda_ns, attempt_overlaps=overlaps, changed_lineage_overlaps=changed,
                               retries=max(0, len(terminal["attempts"]) - 1)))
        fields = ("arm", "planned", "status", "endpoints", "publications", "harmful", "failures", "resources", "compute",
                  "scheduled_edits", "elapsed_ns", "index_prepare_ns", "observation_ns", "goodput", "probe_p50_ns",
                  "probe_p95_ns", "reuse_pairs", "reuse_reader_calls", "queue_p50_ns", "deadline_misses")
        cells.append({key: row[key] for key in fields} | dict(accepted_edits=len(accepted), offers=offers,
                     seal_sha256=file_hash(root / row["key"] / "sealed.json")))
    return dict(grid_sha256=file_hash(grid_path), cells=cells, contrasts=result["contrasts"], integrity=result["integrity"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "data", "development", "historical-musique", "plan", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    execution = read(args.run / "execution.json")
    plan = read(args.plan)
    require(execution["plan_sha256"] == file_hash(args.plan)
            and file_hash(args.development / "manifest.json") == plan["development_sha256"]
            and set(execution["stages"]) == {"musique", "stress"}, "extension plan or input receipt differs")
    result = dict(execution=execution, completed={})
    for name, operation in (("musique", audit_musique), ("stress", audit_stress)):
        stage = execution["stages"][name]
        require(stage["cap_seconds"] == plan[name]["cap_seconds"] and stage["remaining_job_processes"] == 0,
                "extension stage has no clean terminal receipt")
        if stage["exit_code"] == 0:
            audited = operation(args.run / name, args, plan)
            require(name != "stress" or not audited["integrity"]["incomplete_cells"],
                    "successful stress process left incomplete cells")
            result["completed"][name] = audited
        elif name == "stress" and (args.run / name / "grid.json").is_file():
            result["stress_partial"] = operation(args.run / name, args, plan)
    atomic_json(args.out, result)
    print({name: row["exit_code"] for name, row in execution["stages"].items()})


if __name__ == "__main__":
    main()
