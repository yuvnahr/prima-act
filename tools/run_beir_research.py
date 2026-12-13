"""Run the committed B04 training diagnostic with a bound on each corpus."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

from prima_act.benchmarks.beir_index import QUALIFICATION_WIRE_CAPS, verify_qualification_wire
from prima_act.benchmarks.beir_audit import qualification_spot, qualification_sweep
from prima_act.benchmarks.components import BEIR_PROFILES
from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.local_preflight import partition_storage
from prima_act.benchmarks.quick_panels import (BEIR_SPOT, BEIR_SPOTS, BEIR_SWEEP_CAPS, BEIR_SWEEP_OFFERS,
                                             beir_development, historical_beir_model, sweep_corpora)
from prima_act.benchmarks.quick_process import NS, atomic_json, parent_deadline, run_owned, shortfall_seconds
from prima_act.wire import digest, encode, read_json, require


PLAN = {
    "scifact": (9, "bc777059c54f9629c29c082681f6f652a965e70b2b3690e524a33da37b8b75d3"),
    "nfcorpus": (8, "2a6ab32e9e57330907bcbf533a86a22a701d5286ab328e0f4de94d3ff79be627"),
    "fiqa": (8, "8298bc487b77b5a21d5fb486a614eaedda7ccc9e56b3ba5f43d7626b7e365e70"),
}
COUNTERBALANCED_PLAN = {name: (row["projected"], row["roster_sha256"]) for name, row in BEIR_SWEEP_OFFERS.items()}


def parity_recovery(prior, model_check_sha, worker_sha):
    require(prior["index_parity"] == "wire-batches-top100" and prior["prior_execution_sha256"] is None
            and prior["stages"].keys() == PLAN.keys() and prior["model_check_sha256"] == model_check_sha
            and prior["historical_worker_sha256"] == worker_sha
            and all(row["exit_code"] in (0, None) and row["remaining_job_processes"] == 0
                    and row["cap_seconds"] == 200 and "status" not in row
                    and (row["exit_code"] == 0 or 199 * NS <= row["elapsed_ns"] <= 201 * NS)
                    for row in prior["stages"].values()),
            "parity recovery must match a terminal first wire-batch run")
    selected = [name for name, row in prior["stages"].items() if row["exit_code"] is None]
    require(len(selected) == 1, "the recovery allocation covers exactly one expired corpus")
    return selected


def main():
    from prima_act.benchmarks.split_progress import publish

    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("data", "out", "model-check", "models", "worker-python"):
        parser.add_argument(f"--{field}", type=Path, required=True)
    parser.add_argument("--pilot", type=Path)
    parser.add_argument("--retry-expired", type=Path, help="execution receipt whose timed-out corpora need recovery")
    parser.add_argument("--timing-profile", choices=BEIR_PROFILES, default="legacy-v1")
    parser.add_argument("--index-parity", action="store_true", help="verify cold-versus-restored top-100 parity only")
    parser.add_argument("--bounded-parity", action="store_true", help="encode the boundary batches of each sampled shard")
    parser.add_argument("--qualification-wire", action="store_true",
                        help="run the complete bounded wire-batch diagnostic under the qualification launcher")
    parser.add_argument("--recover-parity-expired", type=Path, help="run one reaped wire-batch expiry under a separate cap")
    parser.add_argument("--historical-worker", type=Path, help="use precisely the worker verified for the saved index")
    parser.add_argument("--spot-check", nargs="?", const="nfcorpus", choices=BEIR_SPOTS,
                        help="run the selected separately committed disjoint training spot check")
    parser.add_argument("--qualification-spot", action="store_true", help="retain the independently scored spot-check audit")
    parser.add_argument("--qualification-sweep", choices=BEIR_SWEEP_CAPS)
    parser.add_argument("--sweep-corpus", action="append", choices=BEIR_SWEEP_OFFERS)
    parser.add_argument("--wire-corpus", action="append", choices=QUALIFICATION_WIRE_CAPS)
    parser.add_argument("--plan-only", action="store_true", help="verify the public offer roster without opening a worker")
    args = parser.parse_args()
    counterbalanced = args.timing_profile == "counterbalanced-v2"
    if args.qualification_wire:
        if not args.historical_worker or args.recover_parity_expired or args.spot_check:
            parser.error("wire qualification requires the historical worker and a fresh three-corpus diagnostic")
        args.index_parity = args.bounded_parity = True
    if not (args.index_parity or args.pilot):
        parser.error("BEIR timing requires --pilot")
    if args.qualification_spot and not args.spot_check:
        parser.error("spot qualification requires a prespecified --spot-check")
    if args.sweep_corpus and not args.qualification_sweep:
        parser.error("corpus partitions require a named sweep qualification plan")
    if args.wire_corpus and not args.qualification_wire:
        parser.error("wire corpus partitions require a wire qualification plan")
    if args.qualification_sweep:
        require(counterbalanced and not (args.index_parity or args.spot_check or args.retry_expired) and args.historical_worker
                and file_hash(args.model_check) == BEIR_SPOT["model_check_sha256"]
                and file_hash(args.pilot) == BEIR_SPOT["pilot_sha256"],
                "sweep qualification needs the original counterbalanced roster, pilot and verified worker")
    if args.index_parity and (counterbalanced or args.retry_expired):
        parser.error("--index-parity is a separate bounded diagnostic")
    if args.bounded_parity and not args.index_parity:
        parser.error("--bounded-parity requires --index-parity")
    if args.recover_parity_expired and not (args.bounded_parity and args.historical_worker):
        parser.error("parity recovery requires bounded parity and the verified historical worker")
    if args.historical_worker:
        check = historical_beir_model(args.model_check, args.historical_worker, args.models)
    if counterbalanced and args.retry_expired:
        parser.error("the bounded counterbalanced plan has no recovery allocation")
    spot = BEIR_SPOTS.get(args.spot_check)
    if spot:
        require(counterbalanced and not args.index_parity and args.historical_worker
                and file_hash(args.model_check) == spot["model_check_sha256"] and file_hash(args.pilot) == spot["pilot_sha256"],
                "spot check needs its committed timing profile, pilot and verified worker")
        plan, groups, skip = {spot["corpus"]: (spot["groups"], spot["roster_sha256"])}, spot["groups"], spot["skip"]
    else:
        plan, groups, skip = (COUNTERBALANCED_PLAN, 18, 8) if counterbalanced else (PLAN, 8, 0)
    selected = list(plan)
    if args.sweep_corpus:
        selected = sweep_corpora(args.sweep_corpus)
    if args.wire_corpus:
        selected = sweep_corpora(args.wire_corpus)
    if args.recover_parity_expired:
        prior = read_json(args.recover_parity_expired.read_bytes())
        selected = parity_recovery(prior, file_hash(args.model_check), check["model"]["worker_sha256"])
    if args.retry_expired:
        prior = read_json(args.retry_expired.read_bytes())
        require(prior.get("timing_profile", "legacy-v1") == args.timing_profile and prior["stages"].keys() == PLAN.keys(),
                "retry requires the terminal legacy three-corpus execution receipt")
        require(all(row["exit_code"] in (0, None) and row["remaining_job_processes"] == 0 for row in prior["stages"].values()),
                "only expired, reaped processes can be retried")
        selected = [name for name in PLAN if prior["stages"][name]["exit_code"] is None]
        require(selected, "no expired corpora to retry")
    for name in selected:
        count, commitment = plan[name]
        _, split, _, queries, _ = beir_development(args.data, name, {"panels": None}, groups, defer_qrels=True,
                                                   skip_groups=skip)
        require(split == "train" and len(queries) == count and digest(encode(sorted(queries))) == commitment,
                f"{name} training membership differs from the precommitted plan")
    if args.plan_only:
        print(encode(dict(offers={name: plan[name] for name in selected}, timing_profile=args.timing_profile,
                          worker_started=False)).decode())
        return 0
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"]), "execute the plan from a clean commit")
    args.out.mkdir(parents=True, exist_ok=False)
    preflight = args.out / "preflight.json"
    atomic_json(preflight, {"data": str(args.data.resolve()), "panels": None,
                            "development_use_journal": str(args.out.resolve() / "development-use")})
    results = {}
    earlier = args.retry_expired or args.recover_parity_expired
    execution = dict(source_revision=revision, timing_profile=args.timing_profile, stages=results,
                     prior_execution_sha256=file_hash(earlier) if earlier else None)
    if args.index_parity:
        execution["index_parity"] = "wire-batches-top100" if args.bounded_parity else "diverse-top100"
    if args.qualification_wire:
        execution["wire_corpora"] = selected
    if args.historical_worker:
        execution["historical_worker_sha256"] = check["model"]["worker_sha256"]
        execution["model_check_sha256"] = file_hash(args.model_check)
    if counterbalanced:
        execution["offers"] = {name: dict(projected=plan[name][0], timed=plan[name][0] // 2, roster_sha256=plan[name][1])
                               for name in selected}
    if spot:
        execution["spot_check"] = spot["id"]
        if args.qualification_spot:
            execution["pilot_sha256"] = file_hash(args.pilot)
    if args.qualification_sweep:
        execution.update(sweep_profile=args.qualification_sweep, pilot_sha256=file_hash(args.pilot))
    if counterbalanced or args.index_parity:
        atomic_json(args.out / "execution.json", execution)
    stop_requested = (args.out / "stop-requested").is_file
    completed = 0
    for name in selected:
        if stop_requested():
            execution["stopped_before"] = name
            atomic_json(args.out / "execution.json", execution)
            break
        print(f"Starting {name}", flush=True)
        publish("indexing", completed=completed, total=len(selected), unit="corpora")
        usage = {}
        seconds = (360 if args.recover_parity_expired else 200 if args.bounded_parity else 300) if args.index_parity else (
                  spot["cap_seconds"] if spot else 800 if counterbalanced else 1440 if args.retry_expired else 480)
        if args.qualification_wire:
            seconds = QUALIFICATION_WIRE_CAPS[name]
        if args.qualification_spot:
            seconds = spot.get("qualification_cap_seconds", seconds)
        if args.qualification_sweep:
            seconds = BEIR_SWEEP_CAPS[args.qualification_sweep][name]
        if counterbalanced or args.index_parity:
            results[name] = dict(status="running", exit_code=None, cap_seconds=seconds)
            atomic_json(args.out / "execution.json", execution)
        timing = (["--beir-live-stride", "2", "--beir-timing-profile", args.timing_profile] if counterbalanced
                  else ["--beir-live-all"])
        if args.index_parity:
            stage = ["prima_act.benchmarks.beir_index", name, "--data", args.data,
                     "--verify-only", "--parity", execution["index_parity"],
                     "--log", args.out / f"{name}.worker.log", "--out", args.out / f"{name}.json"]
            if args.historical_worker:
                stage.extend(["--worker-script", args.historical_worker, "--model-check", args.model_check])
        else:
            stage = ["prima_act.benchmarks.quick_work", f"B04-{name}", "--count", groups, *timing,
                     "--out", args.out / name, "--preflight", preflight, "--pilot", args.pilot,
                     "--model-check", args.model_check]
            if args.historical_worker:
                stage.extend(["--beir-worker-script", args.historical_worker])
            if spot:
                stage.append("--beir-spot-check")
        free = partition_storage(args.out, name)
        started = perf_counter_ns()
        deadline = started + seconds * NS
        required = deadline + 2 * NS
        extra = shortfall_seconds(required, parent_deadline(required))
        if extra or free:
            results.pop(name, None)
            execution["deferred"] = dict(corpora=selected[selected.index(name):],
                                         minimum_additional_seconds=extra, additional_free_bytes=free)
            atomic_json(args.out / "execution.json", execution)
            break
        code = run_owned([sys.executable, "-B", "-m", *stage, "--models", args.models,
                          "--worker-python", args.worker_python, "--device", "cuda"], deadline,
                         args.out / f"{name}.log", usage=usage, cancelled=stop_requested)
        results[name] = dict(exit_code=code, elapsed_ns=perf_counter_ns() - started, cap_seconds=seconds, **usage)
        if args.qualification_wire and code == 0:
            results[name]["receipt_sha256"] = file_hash(args.out / f"{name}.json")
        if stop_requested() and code is None:
            results[name]["status"] = "operator_stop"
        atomic_json(args.out / "execution.json", execution)
        if usage.get("remaining_job_processes") != 0:
            return 1 if args.qualification_sweep or args.qualification_wire or args.qualification_spot else 2
        if code == 0:
            completed += 1
            publish("audit", completed=completed, total=len(selected), unit="corpora")
    if stop_requested():
        return 124
    if args.qualification_sweep:
        audit = qualification_sweep(args.out, args.qualification_sweep, selected)
        atomic_json(args.out / "qualification-audit.json", audit)
        if audit["complete"]:
            return 0
        if any(row["exit_code"] in (None, 124) for row in results.values()):
            return 124
        return 3 if "deferred" in execution and all(row["exit_code"] == 0 for row in results.values()) else 1
    if "deferred" in execution and all(row["exit_code"] == 0 for row in results.values()):
        return 3
    if (args.qualification_spot or args.qualification_wire) and any(
            row["exit_code"] in (None, 124) for row in results.values()):
        return 124
    if len(results) != len(selected) or not all(row["exit_code"] == 0 for row in results.values()):
        return 1 if args.qualification_wire or args.qualification_spot else 2
    if args.qualification_wire:
        verify_qualification_wire(args.out, selected)
    if args.qualification_spot:
        atomic_json(args.out / "qualification-audit.json", qualification_spot(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
