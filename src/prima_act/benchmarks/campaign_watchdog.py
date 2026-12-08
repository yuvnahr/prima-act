"""Enforce the operator wall cap around the entire Windows campaign controller."""
import argparse
import os
from pathlib import Path
from time import perf_counter_ns
from uuid import uuid4

from .paired_inventory import durable_json
from .quick_process import NS, monotonic_clock, run_owned


def supervise(command, directory, entered, budget, *, clock=perf_counter_ns):
    directory.mkdir(parents=True, exist_ok=True)
    tag = uuid4().hex[:12]
    log, receipt = (directory / (tag + suffix) for suffix in (".log", ".json"))
    deadline = entered + budget * NS
    reserve = min(NS, budget * NS // 10)
    usage = {}
    result, state = None, "launch-failed"
    durable_json(receipt, dict(schema=1, state="starting", budget_seconds=budget, log=log.name))
    try:
        result = run_owned(command, deadline - reserve, log, clock=clock, usage=usage)
        if usage.get("remaining_job_processes") != 0:
            state = "cleanup-unverified"
        elif clock() >= deadline:
            state = "cleanup-exceeded-cap"
        else:
            state = "hard-deadline" if result is None else "exited"
    finally:
        durable_json(receipt, dict(schema=1, state=state, budget_seconds=budget, log=log.name,
                                   elapsed_ns=clock() - entered, exit_code=result, process_tree=usage))
        print(f"Campaign watchdog receipt {receipt}", flush=True)
    if state in {"cleanup-unverified", "launch-failed"}:
        return 1
    return 124 if state != "exited" else result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controller", type=Path, required=True)
    parser.add_argument("--run-path", type=Path, required=True)
    parser.add_argument("--entered-ns", type=int, required=True)
    parser.add_argument("--boot-tick", type=int, required=True)
    parser.add_argument("--budget-seconds", type=int, required=True)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if os.name != "nt" or args.budget_seconds < 1 or args.arguments[:1] != ["--"]:
        parser.error("the timed campaign watchdog requires Windows and bounded controller arguments")
    entered = args.entered_ns
    clock = monotonic_clock(entered, args.boot_tick)
    command = [args.controller, "-B", "-m", "prima_act.benchmarks.campaign", *args.arguments[1:]]
    return supervise(command, args.run_path.resolve().with_name(args.run_path.name + ".watchdog"), entered,
                     args.budget_seconds, clock=clock)


if __name__ == "__main__":
    raise SystemExit(main())
