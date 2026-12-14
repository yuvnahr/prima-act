"""Enforce the operator wall cap around the entire Windows campaign controller."""
import argparse
import os
from pathlib import Path
import sys
from time import perf_counter_ns
from uuid import uuid4

from ..wire import digest, read_json, require
from .data import file_hash
from .paired_inventory import durable_json
from .paired_study import study_lock
from .quick_process import (JOB_CLEANUP_NS, NS, PARENT_STOP, monotonic_clock, parent_deadline,
                            provider_deadline, run_owned, watchdog_reserve_ns)


def qualification_history(directory, head):
    receipts = {}
    for path in directory.glob("*.json"):
        raw = path.read_bytes()
        pin = digest(raw)
        require(pin not in receipts, "duplicate qualification watchdog receipt")
        receipts[pin] = read_json(raw)
    require(head in receipts, "qualification recovery needs the independently retained watchdog digest")
    chain = []
    while head is not None:
        require(head in receipts, "qualification watchdog history is broken or forked")
        row = receipts.pop(head)
        chain.append(row)
        head = row["qualification"]["previous_sha256"]
    require(not receipts, "qualification watchdog history has an unbound attempt")
    original = chain[-1]["qualification"]["original_budget_seconds"]
    require(type(original) is int and 0 < original <= 18000 and chain[-1]["budget_seconds"] == original,
            "invalid original qualification budget")
    spent = 0
    for row in reversed(chain):
        session = row["qualification"]
        cap, elapsed = row["budget_seconds"], row["elapsed_ns"]
        require(session["original_budget_seconds"] == original and session["prior_elapsed_ns"] == spent
                and type(cap) is int and 0 < cap * NS <= original * NS - spent
                and type(elapsed) is int and 0 <= elapsed <= cap * NS
                and row["state"] in {"exited", "hard-deadline"}
                and row["process_tree"]["remaining_job_processes"] == 0,
                "qualification watchdog history does not verify cumulative wall and cleanup")
        spent += elapsed
    return original, spent, chain[0]


def supervise(command, directory, entered, budget, *, clock=perf_counter_ns, qualification=None, run=None,
              provider_stop=None, cancelled=None, progress=None):
    directory.mkdir(parents=True, exist_ok=True)
    tag = uuid4().hex[:12]
    log, receipt = (directory / (tag + suffix) for suffix in (".log", ".json"))
    deadline = parent_deadline(entered + budget * NS)
    if provider_stop is not None:
        deadline = min(deadline, provider_stop)
    reserve = watchdog_reserve_ns(budget)
    usage = {}
    result, state = None, "launch-failed"
    record = dict(schema=1, budget_seconds=budget, log=log.name)
    if "PRIMA_PAIRED_TWO_HOST" in os.environ:
        record["reservation_sha256"] = read_json(os.environ["PRIMA_PAIRED_TWO_HOST"])["head_sha256"]
    if qualification is not None:
        record["qualification"] = qualification
        command = [*command, "--watchdog-receipt", str(receipt)]
    durable_json(receipt, dict(record, state="starting"))
    try:
        worker_end = deadline - reserve
        # Publish a conservative bound including the Job Object's maximum cleanup reserve.
        env = os.environ | {PARENT_STOP: str(worker_end - JOB_CLEANUP_NS)}
        if progress:
            from .split_progress import CHANNEL

            env[CHANNEL] = str(progress)
        try:
            result = run_owned(command, worker_end, log, clock=clock, usage=usage, env=env,
                               **({"cancelled": cancelled} if cancelled else {}))
        except KeyboardInterrupt:
            if cancelled is None:
                raise
            result = None
        if usage.get("remaining_job_processes") != 0:
            state = "cleanup-unverified"
        elif clock() >= deadline:
            state = "cleanup-exceeded-cap"
        else:
            state = "hard-deadline" if result is None else "exited"
    finally:
        if run is not None and (run / "status.json").is_file():
            record["status_sha256"] = file_hash(run / "status.json")
        durable_json(receipt, dict(record, state=state, elapsed_ns=clock() - entered, exit_code=result, process_tree=usage))
        print(f"Campaign watchdog receipt {receipt}", flush=True)
    if state in {"cleanup-unverified", "launch-failed"}:
        return 1
    return 124 if state != "exited" else result


def supervise_qualification(command, run, entered, budget, *, previous=None, resume=False, clock=perf_counter_ns,
                            provider_stop=None):
    directory = run.with_name(run.name + ".watchdog")
    directory.mkdir(parents=True, exist_ok=True)
    with study_lock(directory):
        if resume:
            original, spent, prior = qualification_history(directory, previous)
            status = run / "status.json"
            require(status.is_file() and file_hash(status) == prior.get("status_sha256"),
                    "qualification status differs from the previous watchdog checkpoint")
            budget = min(budget, (original * NS - spent) // NS)
        else:
            require(previous is None and not run.exists() and not list(directory.glob("*.json")),
                    "new qualification needs a fresh output and watchdog directory")
            original, spent, prior = budget, 0, {}
        require(budget > 0, "qualification has no time left in the original budget")
        session = dict(original_budget_seconds=original, prior_elapsed_ns=spent, previous_sha256=previous,
                       previous_status_sha256=prior.get("status_sha256"))
        return supervise(command, directory, entered, budget, clock=clock, qualification=session, run=run,
                         provider_stop=provider_stop)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controller", type=Path, required=True)
    parser.add_argument("--run-path", type=Path, required=True)
    parser.add_argument("--entered-ns", type=int, required=True)
    parser.add_argument("--boot-tick", type=int, required=True)
    parser.add_argument("--budget-seconds", type=int, required=True)
    parser.add_argument("--qualification", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--previous-watchdog")
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if os.name != "nt" or args.budget_seconds < 1 or args.arguments[:1] != ["--"]:
        parser.error("the timed campaign watchdog requires Windows and bounded controller arguments")
    entered = args.entered_ns
    clock = monotonic_clock(entered, args.boot_tick)
    command = [args.controller, "-B", "-m", "prima_act.benchmarks.campaign", *args.arguments[1:]]
    try:
        config_arg = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        config_arg.add_argument("--config", type=Path)
        cfg, _ = config_arg.parse_known_args(args.arguments[1:])
        stop = provider_deadline(read_json(cfg.config.read_bytes()).get("provider_stop_utc"), clock) if cfg.config else None
        if args.qualification:
            return supervise_qualification(command, args.run_path.resolve(), entered, args.budget_seconds,
                                           previous=args.previous_watchdog, resume=args.resume, clock=clock, provider_stop=stop)
        run = args.run_path.resolve()
        return supervise(command, run.with_name(run.name + ".watchdog"), entered, args.budget_seconds,
                         clock=clock, run=run, provider_stop=stop)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
