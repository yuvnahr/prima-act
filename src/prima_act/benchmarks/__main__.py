"""Prepare, run and inspect PRIMA-ACT research benchmarks."""
import argparse
import json
from pathlib import Path

from ..native import Native
from ..wire import read_json
from .cells import run_primary, verify_cell
from .components import beir_inputs, correction_panel, hotpot_panel, retrieval_panel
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


def with_model(commands, name, description):
    command = commands.add_parser(name, help=description)
    command.add_argument("--out", type=Path, required=True)
    command.add_argument("--library", type=Path)
    add_worker_arguments(command)
    return command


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
    experiment = with_model(commands, "pilot", "measure B02 on development lineages")
    experiment.add_argument("--prepared", type=Path, required=True)
    experiment.add_argument("--count", type=int, default=128)
    beir = with_model(commands, "beir", "run B04 official BEIR retrieval judgments")
    beir.add_argument("--name", choices=("scifact", "nfcorpus", "fiqa"), required=True)
    beir.add_argument("--dataset", type=Path, required=True)
    beir.add_argument("--matched", default="fixed64")
    beir.add_argument("--live-stride", type=int, default=10)
    hotpot = with_model(commands, "hotpot", "run B05 HotpotQA packing and answer panels")
    hotpot.add_argument("--dataset", type=Path, required=True)
    hotpot.add_argument("--count", type=int, default=200)
    hotpot.add_argument("--exposure", type=Path)
    correction = with_model(commands, "correction", "run B06 paired confirmation experiments")
    correction.add_argument("--prepared", type=Path, required=True)
    correction.add_argument("--count", type=int, default=200)
    correction.add_argument("--natural", type=Path)
    primary = with_model(commands, "primary", "run and score B07 registered primary replay")
    primary.add_argument("--prepared", type=Path, required=True)
    primary.add_argument("--registration", type=Path, required=True)
    audit = commands.add_parser("audit-cell", help="independently replay a sealed campaign cell with no models")
    audit.add_argument("--cell", required=True, type=Path)
    audit.add_argument("--corpus", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare-wiki":
            prepare_wiki(args.raw, args.out, args.release, read_json(args.exposure.read_bytes()))
            result = read_json((args.out / "census.json").read_bytes())["counts"]
        elif args.command == "race":
            result = run_races(args.out)
        elif args.command == "audit-cell":
            result = verify_cell(args.cell, read_json(args.corpus.read_bytes()), persist=False)
        else:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with serving_worker(args) as worker:
                if args.command == "beir":
                    inputs = beir_inputs(args.dataset, args.name)
                    receipt = retrieval_panel(*inputs, worker, args.out, matched=args.matched, live_stride=args.live_stride)
                    result = {key: receipt[key] for key in ("queries", "corpus", "fixtures")}
                else:
                    serving = Serving(worker, Native(args.library))
                    if args.command == "pilot":
                        result = pilot(args.prepared, args.out, serving, count=args.count)
                    elif args.command == "hotpot":
                        exposure = read_json(args.exposure.read_bytes()) if args.exposure else []
                        receipt = hotpot_panel(args.dataset, args.out, serving, count=args.count, external=exposure)
                        result = {key: receipt[key] for key in ("offered", "metrics")}
                    elif args.command == "correction":
                        receipt = correction_panel(args.prepared, args.out, serving, count=args.count, natural_path=args.natural)
                        result = {key: receipt[key] for key in ("cases", "natural_cases", "totals")}
                    else:
                        result = run_primary(args.prepared, read_json(args.registration.read_bytes()), args.out, serving)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        parser.exit(1, f"{args.command} failed: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
