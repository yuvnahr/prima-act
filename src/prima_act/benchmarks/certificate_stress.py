"""Run and verify indivisible four-arm qualification stress levels."""
import argparse
from math import ceil
import os
from pathlib import Path
import sys
from time import perf_counter_ns

from ..wire import digest, encode, read_json, require
from .certificate import PANEL
from .certificate_panel import qualification_audit
from .data import file_hash
from .local_preflight import partition_storage
from .paired_inventory import durable_json
from .quick_plan import V2, V2_STRESS_ARMS, V2_STRESS_LEVELS, V2_STRESS_OFFERS
from .quick_process import NS, parent_deadline, run_owned, shortfall_seconds


REFERENCE_SHA256 = "6be500c5e26a238198e3ea3ac7ca3a6df31ba0bd692bf2f7757229ac9e8b8a10"


def read(path):
    return read_json(path.read_bytes())


def levels(reference):
    settings = read(reference)
    require(digest(encode(settings)) == REFERENCE_SHA256, "historical stress reference changed")
    schedule = settings["historical_schedule"]
    prior_index = settings["stress"]["index"]
    require(prior_index == 2, "historical stress reference must identify its measured level")
    layouts = []
    for index, (edits, deadline, load) in enumerate(V2_STRESS_LEVELS):
        window = V2_STRESS_ARMS * (deadline * schedule["primary_deadline_ns"] / NS
                                 + (V2_STRESS_OFFERS - 1) / (load * schedule["service_rate"]))
        cap = settings["stress"]["cap_seconds"] if index == prior_index else ceil(window * 1.25 + 120)
        layouts.append(dict(index=index, edits=edits, deadline_multiple=deadline, load=load, stage_seconds=cap,
                            offers=V2_STRESS_ARMS * V2_STRESS_OFFERS))
    return layouts


def checked_indices(indices):
    require(type(indices) is list and indices and all(type(i) is int and 0 <= i < len(V2_STRESS_LEVELS) for i in indices)
            and indices == sorted(set(indices)), "stress indices must be ordered unique registered levels")
    return indices


def verify(out, reference, variant, *, partial=False):
    indices = checked_indices(variant["stress_indices"])
    path = out / "stress-execution.json"
    plan = read(path)
    available = levels(reference)
    roster = [available[i] for i in indices]
    rate = read(reference)["historical_schedule"]["service_rate"]
    completed = plan["completed"]
    require(plan["reference_sha256"] == file_hash(reference) and plan["submitted"] == roster
            and (len(completed) <= len(roster) if partial else len(completed) == len(roster))
            and plan["model_check_sha256"] == variant["model_check_sha256"]
            and plan["engine_assets_sha256"] == variant["engine_assets_sha256"],
            "stress qualification differs from its authorized level and callback roster")
    model = None
    verified = []
    for layout, result in zip(roster[:len(completed)], completed, strict=True):
        index = layout["index"]
        require(result["level"] == index and result["remaining_job_processes"] == 0
                and type(result["elapsed_ns"]) is int and result["elapsed_ns"] > 0,
                "stress qualification terminal record differs from its allocated level or cleanup")
        code = result["exit_code"]
        if code != 0:
            require(partial and (code is None or type(code) is int) and "quick_receipt_sha256" not in result,
                    "unfinished stress level has no admissible completed evidence")
            continue
        raw = out / f"level-{index:02d}"
        receipt = read(raw / "quick-receipt.json")
        model = receipt["model"] if model is None else model
        require(type(code) is int and result["elapsed_ns"] <= layout["stage_seconds"] * NS
                and result["quick_receipt_sha256"] == file_hash(raw / "quick-receipt.json")
                and receipt["model"] == model and model["device"] == "cuda" and receipt["purpose"] == "development_only"
                and receipt["comparison"] == "stress" and receipt["offered"] == layout["offers"]
                and receipt["grid_sha256"] == file_hash(raw / "grid.json")
                and receipt["qualification_audit_sha256"] == file_hash(raw / "qualification-audit.json"),
                "stress qualification lacks a completed bounded level and its original evidence")
        for cell in read(raw / "grid.json"):
            options = cell["settings"]
            require(options["edits_per_window"] == layout["edits"] and len(cell["events"]) == layout["edits"] * V2_STRESS_OFFERS
                    and options["rate"] == layout["load"] * rate
                    and abs(options["deadline_multiple"] - layout["deadline_multiple"]) < 1e-9,
                    "stress timing, edit schedule or factor differs from its registered level")
        require(qualification_audit(raw, "stress", model, stress_index=index)["integrity"] == receipt["integrity"],
                "stress outcomes do not independently replay")
        verified.append(index)
    return path, verified


def main():
    from .split_progress import publish

    parser = argparse.ArgumentParser(description=__doc__)
    inputs = ("development", "library", "model-check", "models", "worker-python", "historical-schedule", "embedding-cache")
    for name in (*inputs, "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("development-sha256", "model-check-sha256"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--index", action="append", type=int, required=True)
    args = parser.parse_args()
    schedule = args.historical_schedule
    available = levels(schedule)
    roster = [available[index] for index in checked_indices(args.index)]
    require(file_hash(args.model_check) == args.model_check_sha256, "stress callback evidence changed")
    args.out.mkdir()
    results = []
    receipt = args.out / "stress-execution.json"
    record = dict(schema=1, reference_sha256=file_hash(schedule), model_check_sha256=args.model_check_sha256,
                  engine_assets_sha256={"library": file_hash(args.library), "worker_python": file_hash(args.worker_python)},
                  submitted=roster, completed=results)
    durable_json(receipt, record)
    final = 0
    completed = 0
    cancelled = (args.out / "stop.request").is_file
    for layout in roster:
        publish("capturing", completed=completed, total=len(roster), unit="levels")
        if cancelled():
            return 124
        index = layout["index"]
        raw = args.out / f"level-{index:02d}"
        command = [sys.executable, "-B", "-m", "prima_act.benchmarks.quick_work", PANEL, "--out", str(raw),
                   "--device", "cuda", "--profile", V2, "--certificate-unit", "stress", "--index", str(index),
                   "--stage-seconds", str(layout["stage_seconds"])]
        for name in (*inputs, "development-sha256", "model-check-sha256"):
            command.extend(("--" + name, str(getattr(args, name.replace("-", "_")))))
        free = partition_storage(args.out, index)
        usage, start = {}, perf_counter_ns()
        deadline = start + layout["stage_seconds"] * NS
        required = deadline + 2 * NS
        extra = shortfall_seconds(required, parent_deadline(required))
        if extra or free:
            durable_json(receipt, record | {"deferred": dict(levels=[item["index"] for item in roster[len(results):]],
                                                           minimum_additional_seconds=extra, additional_free_bytes=free)})
            return final or 3
        exit_code = run_owned(command, deadline, args.out / f"level-{index:02d}.log", usage=usage, cancelled=cancelled)
        result = dict(level=index, exit_code=exit_code, elapsed_ns=perf_counter_ns() - start, **usage)
        if exit_code == 0:
            result["quick_receipt_sha256"] = file_hash(raw / "quick-receipt.json")
        results.append(result)
        durable_json(receipt, record)
        if usage.get("remaining_job_processes") != 0:
            return 1
        if exit_code == 0:
            completed += 1
            publish("sealing", completed=completed, total=len(roster), unit="levels")
        if cancelled():
            return 124
        if exit_code != 0:
            final = 124 if exit_code in (None, 124) else final or 1
    return final


if __name__ == "__main__":
    raise SystemExit(main())
