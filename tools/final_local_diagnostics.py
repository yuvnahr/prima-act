"""Summarize audited development timings and compact qualification evidence."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from prima_act.benchmarks.certificate_panel import cell_records
from prima_act.benchmarks.cells import _read_verified_cell
from prima_act.benchmarks.data import file_hash
from prima_act.wire import encode, read_json, require


def read(path):
    return read_json(path.read_bytes())


def offer_timing(terminal, trace, arm):
    attempts = terminal["attempts"]
    dequeued = [event["time"] for event in trace["history"]
                if event["kind"] == "dequeue" and event["demand"] == terminal["id"]]
    require(dequeued, "missing first queue departure")
    result = Counter(offers=1, queue_ns=dequeued[0] - terminal["offered_at"],
                     terminal_wall_ns=terminal["terminal_at"] - terminal["arrival"])
    for previous, departure in zip(attempts, dequeued[1:]):
        result["retry_queue_ns"] += departure - previous["checked_at"]
    floor = arm.get("serving_v2", {}).get("min_reader_ns", 0)
    mode = arm.get("serving_v2", {}).get("generation")
    if floor and mode in {"lazy", "targeted"}:
        result["impossible_paid_alternate"] += floor >= terminal["deadline"] - terminal["arrival"]
    for i, attempt in enumerate(attempts):
        if i:
            result["retry_attempt_wall_ns"] += attempt["checked_at"] - attempt["started_at"]
        stages = attempt["stages_ns"]
        result["reader_wall_ns"] += stages.get("reader", 0)
        result["reader_cuda_ns"] += attempt.get("compute", {}).get("reader_cuda_stream_ns", 0)
        result["rerank_wall_ns"] += stages.get("rerank", 0)
        verification = stages.get("verification", 0)
        admissions = attempt.get("generation_v2", {}).get("admission", ())
        result["alternate_slack_denials"] += sum(item["denial"] == "reader_slack" for item in admissions[1:])
        # The lazy supplier runs inside verification. Old traces aggregate both reader calls and pack counts.
        nested = (sum(value for key, value in stages.items() if key in {"reader", "packing"}
                      or key.startswith("reuse_reader_")) if len(admissions) > 1 and mode in {"lazy", "targeted"} else 0)
        result["verification_exclusive_lower_ns"] += max(0, verification - nested)
        result["verification_exclusive_upper_ns"] += verification
    return result, terminal["deadline"] - terminal["checked_at"]


def deadline_panel(directory, corpus):
    records = read(corpus)
    grid = read(directory / "grid.json")
    totals, slack, floors = defaultdict(Counter), defaultdict(list), defaultdict(set)
    require(grid and len({spec["key"] for spec in grid}) == len(grid), "missing or duplicate certificate cells")
    for spec in grid:
        key, arm = spec["key"], spec["arm_name"]
        require(Path(key).name == key and key not in {".", ".."}, "invalid certificate cell path")
        visible = cell_records(spec["settings"], spec["demands"], records)
        _, frozen, trace, _ = _read_verified_cell(directory / key, visible)
        require(frozen == spec and trace["clock"] == "perf_counter_ns", "timing panel needs its sealed wall-clock cell")
        floors[arm].add(spec["arm"].get("serving_v2", {}).get("min_reader_ns", 0))
        for terminal in trace["rows"]:
            result, remaining = offer_timing(terminal, trace, spec["arm"])
            totals[arm].update(result)
            slack[arm].append(remaining)
    return dict(grid_sha256=file_hash(directory / "grid.json"),
                arms={name: dict(total, reader_floor_ns=sorted(floors[name]), minimum_slack_ns=min(slack[name]),
                                 maximum_slack_ns=max(slack[name]), signed_slack_ns=sorted(slack[name]))
                      for name, total in sorted(totals.items())})


def compact_evidence(folder):
    pins = read(folder / "sha256.json")
    for name in ("cells.json", "retrieval.json"):
        require(file_hash(folder / name) == pins[name], f"{name} differs from its public inventory")
    panels = read(folder / "cells.json")["panels"]
    stress = {}
    for level in range(6):
        cells = panels[f"stress-{level:02d}"]
        failures = Counter()
        for cell in cells:
            failures.update(cell["failures"])
        stress[level] = dict(offers=sum(cell["planned"] for cell in cells),
                             strict=sum(cell["endpoints"]["global_strict"] for cell in cells), failures=dict(failures))
    require([row["strict"] for row in stress.values()] == [8, 1, 1, 0, 0, 0]
            and all(row["offers"] == 12 for row in stress.values()), "public stress results differ")
    retrieval = {}
    for corpus, row in read(folder / "retrieval.json")["corpora"].items():
        timed = [metric for metric in row["metrics"].values() if "live_queries" in metric]
        require(len(timed) == 9 and all(metric["completed"] == 9 and not metric["replay_mismatches"] for metric in timed),
                "timed retrieval scope differs")
        retrieval[corpus] = dict(projected_queries=row["queries"], timed_queries=9,
                                 timed_arm_executions=sum(metric["completed"] for metric in timed))
    require(len(retrieval) == 3, "retrieval corpus scope differs")
    return dict(stress=stress, retrieval=retrieval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", type=Path, required=True)
    parser.add_argument("--panel", type=Path, nargs=2, action="append", default=[], metavar=("CAPTURE", "CORPUS"))
    args = parser.parse_args()
    output = compact_evidence(args.public)
    output["deadline_panels"] = [deadline_panel(directory, corpus) for directory, corpus in args.panel]
    print(encode(dict(schema=1, scope="development only", **output)).decode())


if __name__ == "__main__":
    main()
