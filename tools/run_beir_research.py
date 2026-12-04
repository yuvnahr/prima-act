"""Run the committed B04 training diagnostic with a bound on each corpus."""
import argparse
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.quick_panels import beir_development
from prima_act.benchmarks.quick_process import NS, atomic_json, run_owned
from prima_act.wire import digest, encode, read_json, require


PLAN = {
    "scifact": (9, "bc777059c54f9629c29c082681f6f652a965e70b2b3690e524a33da37b8b75d3"),
    "nfcorpus": (8, "2a6ab32e9e57330907bcbf533a86a22a701d5286ab328e0f4de94d3ff79be627"),
    "fiqa": (8, "8298bc487b77b5a21d5fb486a614eaedda7ccc9e56b3ba5f43d7626b7e365e70"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("data", "out", "model-check", "models", "worker-python", "pilot"):
        parser.add_argument(f"--{field}", type=Path, required=True)
    parser.add_argument("--retry-expired", type=Path, help="execution receipt whose timed-out corpora need recovery")
    args = parser.parse_args()
    selected = list(PLAN)
    if args.retry_expired:
        prior = read_json(args.retry_expired.read_bytes())
        require(prior["stages"].keys() == PLAN.keys(), "retry requires the terminal three-corpus execution receipt")
        require(all(row["exit_code"] in (0, None) and row["remaining_job_processes"] == 0 for row in prior["stages"].values()),
                "only expired, reaped processes can be retried")
        selected = [name for name in PLAN if prior["stages"][name]["exit_code"] is None]
        require(selected, "no expired corpora to retry")
    for name in selected:
        count, commitment = PLAN[name]
        _, split, _, queries, _ = beir_development(args.data, name, {"panels": None}, 8)
        require(split == "train" and len(queries) == count and digest(encode(sorted(queries))) == commitment,
                f"{name} training membership differs from the precommitted plan")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"]), "execute the plan from a clean commit")
    args.out.mkdir(parents=True, exist_ok=False)
    preflight = args.out / "preflight.json"
    atomic_json(preflight, {"data": str(args.data.resolve()), "panels": None})
    results = {}
    for name in selected:
        print(f"Starting {name}", flush=True)
        started = perf_counter_ns()
        usage = {}
        seconds = 1440 if args.retry_expired else 480
        code = run_owned([sys.executable, "-B", "-m", "prima_act.benchmarks.quick_work", f"B04-{name}",
                          "--count", 8, "--beir-live-all", "--out", args.out / name,
                          "--preflight", preflight, "--pilot", args.pilot, "--model-check", args.model_check,
                          "--models", args.models, "--worker-python", args.worker_python, "--device", "cuda"],
                         started + seconds * NS, args.out / f"{name}.log", usage=usage)
        results[name] = dict(exit_code=code, elapsed_ns=perf_counter_ns() - started, cap_seconds=seconds, **usage)
        atomic_json(args.out / "execution.json", dict(source_revision=revision, stages=results,
                                                      prior_execution_sha256=file_hash(args.retry_expired) if args.retry_expired else None))
    return 0 if all(row["exit_code"] == 0 for row in results.values()) else 2


if __name__ == "__main__":
    raise SystemExit(main())
