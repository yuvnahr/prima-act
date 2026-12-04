"""Run the sealed-history MuSiQue extension and edit-active stress block in sequence."""
import argparse
from pathlib import Path
from subprocess import check_output
import sys
from time import perf_counter_ns

from prima_act.benchmarks.certificate import PANEL
from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.quick_plan import V2
from prima_act.benchmarks.quick_process import NS, atomic_json, run_owned
from prima_act.wire import digest, encode, read_json, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("out", "data", "development", "library", "model-check", "models", "worker-python", "historical-musique"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    plan = Path("configs/research-extensions-live.json").resolve()
    config = read_json(plan.read_bytes())
    require(file_hash(args.development / "manifest.json") == config["development_sha256"]
            and file_hash(args.historical_musique / "gold-subset.jsonl") == config["historical_musique_gold_sha256"],
            "extension input differs from the precommitted plan")
    require(not check_output(["git", "status", "--porcelain"]), "execute the extension plan from a clean commit")
    revision = check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    args.out.mkdir(parents=True)
    preflight = args.out / "preflight.json"
    atomic_json(preflight, {"data": str(args.data.resolve()), "panels": None})
    stages = {
        "musique": ["B05-MuSiQue", "--preflight", preflight, "--musique-exclude", args.historical_musique,
                    "--count", str(config["musique"]["train_groups"])],
        "stress": [PANEL, "--certificate-unit", "stress", "--historical-schedule", plan, "--profile", V2,
                   "--index", str(config["stress"]["index"])]
    }
    execution = {}
    for name, stage in stages.items():
        print(f"Starting {name}", flush=True)
        cmd = [sys.executable, "-B", "-m", "prima_act.benchmarks.quick_work", *stage, "--out", args.out / name,
               "--development", args.development, "--library", args.library, "--model-check", args.model_check,
               "--models", args.models, "--worker-python", args.worker_python, "--device", "cuda"]
        cap = config[name]["cap_seconds"]
        start, usage = perf_counter_ns(), {}
        status = run_owned(cmd, start + cap * NS, args.out / f"{name}.log", usage=usage)
        elapsed = perf_counter_ns() - start
        if name == "musique" and status == 0:
            rows = (read_json(line) for line in (args.out / name / "gold-subset.jsonl").read_bytes().splitlines())
            require(digest(encode(sorted({row["id"] for row in rows}))) == config[name]["group_ids_sha256"],
                    "measured MuSiQue cohort differs from the precommitted groups")
        execution[name] = dict(exit_code=status, elapsed_ns=elapsed, cap_seconds=cap, **usage)
        atomic_json(args.out / "execution.json", dict(source_revision=revision, stages=execution, plan_sha256=file_hash(plan)))
    return 0 if all(row["exit_code"] == 0 for row in execution.values()) else 2


if __name__ == "__main__":
    raise SystemExit(main())
