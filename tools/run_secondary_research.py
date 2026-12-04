"""Execute committed representative B09–B11 diagnostics under separate limits."""
import argparse
from pathlib import Path
from subprocess import check_output
import sys
from time import perf_counter_ns

from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.quick_process import NS, atomic_json, run_owned
from prima_act.wire import read_json, require


RECOVERY_SECONDS = 1440


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("out", "development", "library", "model-check", "models", "worker-python", "alternate-models"):
        parser.add_argument(f"--{field}", type=Path, required=True)
    parser.add_argument("--retry-expired", type=Path, help="prior secondary output directory")
    args = parser.parse_args()
    path = Path("configs/research-secondary-live.json").resolve()
    config = read_json(path.read_bytes())
    selected = list(config["stages"])
    prior_execution = None
    if args.retry_expired:
        prior_execution = args.retry_expired / "execution.json"
        previous = read_json(prior_execution.read_bytes())
        require(previous["plan_sha256"] == file_hash(path), "secondary retry plan differs")
        selected = [card for card in selected if previous["stages"][card]["exit_code"] is None
                    and previous["stages"][card]["remaining_job_processes"] == 0]
        require(selected, "no expired secondary stages to retry")
    require(file_hash(args.development / "manifest.json") == config["development_sha256"], "development input differs from the committed plan")
    require(not check_output(["git", "status", "--porcelain"]), "execute the plan from a clean commit")
    revision = check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    args.out.mkdir(parents=True, exist_ok=False)
    results = {}
    for card in selected:
        plan = config["stages"][card]
        print(f"Starting {card}", flush=True)
        command = [sys.executable, "-B", "-m", "prima_act.benchmarks.quick_work", card, "--out", args.out / card,
                   "--development", args.development, "--library", args.library, "--model-check", args.model_check,
                   "--models", args.models, "--worker-python", args.worker_python, "--device", "cuda",
                   "--count", plan["count"], "--index", plan["index"], "--historical-schedule", path]
        if card == "B11":
            command += ["--alternate-models", args.alternate_models]
        cap = plan["seconds"]
        if prior_execution:
            cap = RECOVERY_SECONDS
            previous = args.retry_expired / card
            if (previous / "grid.json").is_file():
                command += ["--previous-grid", previous]
        started, usage = perf_counter_ns(), {}
        code = run_owned(command, started + cap * NS, args.out / f"{card}.log", usage=usage)
        results[card] = dict(exit_code=code, elapsed_ns=perf_counter_ns() - started, cap_seconds=cap, **usage)
        atomic_json(args.out / "execution.json", dict(source_revision=revision, plan_sha256=file_hash(path), stages=results,
                                                      prior_execution_sha256=file_hash(prior_execution) if prior_execution else None))
    return 0 if all(row["exit_code"] == 0 for row in results.values()) else 2


if __name__ == "__main__":
    raise SystemExit(main())
