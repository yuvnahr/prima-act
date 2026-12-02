"""Prepare, run and inspect PRIMA-ACT research benchmarks."""
import argparse
import json
from pathlib import Path

from ..native import Native
from ..wire import read_json
from .data import prepare_wiki
from .models import Worker
from .pilot import pilot
from .races import run_races
from .serve import Serving


def add_worker_arguments(parser):
    parser.add_argument("--worker-python", required=True, type=Path)
    parser.add_argument("--models", required=True, type=Path)
    parser.add_argument("--device", choices=("cpu", "cuda"), required=True)


def serving_worker(args):
    script = Path(__file__).resolve().parents[3] / "tools" / "model_worker.py"
    return Worker(args.worker_python.resolve(), script, args.models, args.out.with_suffix(".worker.log"), args.device)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare-wiki", help="census and split pinned WikiFactDiff JSONL")
    prepare.add_argument("--raw", type=Path, required=True)
    prepare.add_argument("--out", type=Path, required=True)
    prepare.add_argument("--release", required=True)
    prepare.add_argument("--exposure", required=True, type=Path)
    race = commands.add_parser("race", help="run and independently audit B03")
    race.add_argument("--out", type=Path, required=True)
    experiment = commands.add_parser("pilot", help="measure B02 on development lineages")
    experiment.add_argument("--prepared", type=Path, required=True)
    experiment.add_argument("--out", type=Path, required=True)
    experiment.add_argument("--count", type=int, default=128)
    experiment.add_argument("--library", type=Path)
    add_worker_arguments(experiment)
    args = parser.parse_args()
    try:
        if args.command == "prepare-wiki":
            prepare_wiki(args.raw, args.out, args.release, read_json(args.exposure.read_bytes()))
            result = read_json((args.out / "census.json").read_bytes())["counts"]
        elif args.command == "race":
            result = run_races(args.out)
        else:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with serving_worker(args) as worker:
                result = pilot(args.prepared, args.out, Serving(worker, Native(args.library)), count=args.count)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        parser.exit(1, f"{args.command} failed: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
