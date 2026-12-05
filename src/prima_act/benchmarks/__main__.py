"""Prepare, run and inspect PRIMA-ACT research benchmarks."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
from time import process_time_ns
from uuid import uuid4

from ..native import Native
from ..wire import digest, read_json, require
from .cells import run_primary, score_cell, verify_cell
from .components import beir_inputs, correction_panel, hotpot_panel, retrieval_panel
from .data import prepare_wiki
from .datasets import acquire, verify_cache
from .models import Worker, record_stage_resources
from .musique import musique_panel, musique_report, retained_train
from .packing import ORDERS
from .natural import natural_panel
from .pilot import model_check, pilot, wiki_labels
from .pilot_audit import archive_pilot_inputs, archive_pilot_library, audit_pilot, import_pilot
from .provision import acquire_alternate, acquire_models
from .races import run_races
from .registration import calibration, calibration_report, freeze
from .research_reservations import campaign_exclusions
from .report import campaign_report
from .secondary import alternate_factor, cell_corpus, cell_labels, run_secondary
from .serve import Serving
from .transfer import history_panel, versionqa_panel
from .wikimedia import collect


def add_worker_arguments(parser):
    parser.add_argument("--worker-python", required=True, type=Path)
    parser.add_argument("--models", required=True, type=Path)
    parser.add_argument("--device", choices=("cpu", "cuda"), required=True)


def serving_worker(args, manifest=None):
    script = Path(__file__).resolve().parents[3] / "tools" / "model_worker.py"
    log = args.out.with_suffix(f".{uuid4().hex[:8]}.worker.log")
    return Worker(args.worker_python.resolve(), script, manifest or args.models, log, args.device)


def secondary_run(args):
    registration = read_json(args.registration.read_bytes())
    native = Native(args.library)
    model = role = None
    if args.alternate_models:
        require(args.card == "B11", "the alternate model is available only for B11")
        alternate = args.alternate_models.read_bytes()
        require(digest(alternate) == registration["secondary"].get("alternate_manifest_sha256"),
                "alternate model manifest differs from the frozen registration")
        role = alternate_factor(read_json(args.models.read_bytes()), read_json(alternate))
        with serving_worker(args, args.alternate_models) as probe:
            model = probe.provenance
            require(model["manifest_sha256"] == digest(alternate), "alternate model manifest changed after validation")
    with ExitStack() as workers:
        reference = workers.enter_context(serving_worker(args))

        def start_alternate():
            workers.close()
            return Serving(workers.enter_context(serving_worker(args, args.alternate_models)), native)

        return run_secondary(args.card, args.prepared, registration, args.out, Serving(reference, native),
                             alternate_model=model, alternate_role=role, start_alternate=start_alternate)


def with_model(commands, name, description):
    command = commands.add_parser(name, help=description)
    command.add_argument("--out", type=Path, required=True)
    command.add_argument("--library", type=Path)
    add_worker_arguments(command)
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    cache = commands.add_parser("datasets", help="acquire or verify the shared public dataset cache")
    cache.add_argument("--root", type=Path, required=True)
    cache.add_argument("--verify-only", action="store_true")
    models = commands.add_parser("models", help="prepare the pinned local model cache")
    models.add_argument("--root", type=Path, required=True)
    models.add_argument("--device", choices=("cuda", "cpu"), required=True)
    models.add_argument("--alternate", action="store_true", help="prepare the pinned B11 alternate reader")
    report = commands.add_parser("report", help="regenerate campaign tables from retained files")
    report.add_argument("--run", type=Path, required=True)
    report.add_argument("--out", type=Path, required=True)
    report.add_argument("--registration", type=Path)
    report.add_argument("--historical-analysis", action="store_true", help="regenerate the preserved v1 decision rule")
    prepare = commands.add_parser("prepare-wiki", help="census and split pinned WikiFactDiff Parquet or JSONL")
    prepare.add_argument("--raw", type=Path, required=True)
    prepare.add_argument("--out", type=Path, required=True)
    prepare.add_argument("--release", required=True)
    prepare.add_argument("--exposure", required=True, type=Path)
    prepare.add_argument("--cache", action="store_true", help="reuse the verified split keyed by its inputs under --out")
    race = commands.add_parser("race", help="run and independently audit B03")
    race.add_argument("--out", type=Path, required=True)
    race.add_argument("--stress-offers", type=int, default=2048)
    experiment = with_model(commands, "pilot", "measure B02 on development lineages")
    experiment.add_argument("--cold-only", action="store_true", help="stop after the audited cold memory block")
    experiment.add_argument("--prepared", type=Path, required=True)
    experiment.add_argument("--count", type=int, default=128)
    pilot_check = commands.add_parser("audit-pilot", help="replay the B02 pilot from retained artifacts without inference")
    pilot_check.add_argument("--prepared", type=Path, help="override the run's archived inputs for an older pilot")
    pilot_check.add_argument("--run", type=Path, required=True)
    pilot_check.add_argument("--require-full", action="store_true", help="require all 128 development groups and all measured blocks")
    pilot_import = commands.add_parser("import-pilot", help="bring sealed B02 measurements into a new run")
    pilot_import.add_argument("--prepared", type=Path, required=True)
    pilot_import.add_argument("--checkpoint", type=Path, required=True)
    pilot_import.add_argument("--out", type=Path, required=True)
    pilot_import.add_argument("--models", type=Path, required=True)
    pilot_import.add_argument("--device", choices=("cpu", "cuda"), required=True)
    model_test = with_model(commands, "check-models", "exercise all pinned worker callbacks on real development data")
    model_test.add_argument("--prepared", type=Path, required=True)
    beir = with_model(commands, "beir", "run B04 official BEIR retrieval judgments")
    beir.add_argument("--name", choices=("scifact", "nfcorpus", "fiqa"), required=True)
    beir.add_argument("--dataset", type=Path, required=True)
    beir.add_argument("--matched", default="fixed64")
    beir.add_argument("--live-stride", type=int, default=10)
    hotpot = with_model(commands, "hotpot", "run B05 HotpotQA packing and answer panels")
    hotpot.add_argument("--dataset", type=Path, required=True)
    hotpot.add_argument("--count", type=int, default=200)
    hotpot.add_argument("--exposure", type=Path)
    hotpot.add_argument("--registration", type=Path, help="enforce the frozen development separation for fresh claims")
    musique = with_model(commands, "musique", "run the B05 MuSiQue-Full paired sufficiency benchmark")
    musique.add_argument("--dataset-root", type=Path, required=True)
    musique.add_argument("--count", type=int, default=100)
    musique.add_argument("--retained-train", type=Path, help="use only audited, already exposed MuSiQue train groups")
    musique.add_argument("--candidate-order", choices=sorted(ORDERS))
    musique_loss = commands.add_parser("musique-loss", help="reconstruct offline support retention from audited MuSiQue traces")
    musique_loss.add_argument("--run", type=Path, required=True)
    correction = with_model(commands, "correction", "run B06 paired confirmation experiments")
    correction.add_argument("--prepared", type=Path, required=True)
    correction.add_argument("--count", type=int, default=200)
    correction.add_argument("--natural", type=Path)
    primary = with_model(commands, "primary", "run and score B07 registered primary replay")
    primary.add_argument("--prepared", type=Path, required=True)
    primary.add_argument("--registration", type=Path, required=True)
    calibrate = with_model(commands, "calibrate", "check PrefixRisk harm on disjoint calibration groups")
    calibrate.add_argument("--prepared", type=Path, required=True)
    audit_calibration = commands.add_parser("audit-calibration", help="replay PrefixRisk calibration without model inference")
    audit_calibration.add_argument("--run", required=True, type=Path)
    lock = commands.add_parser("freeze", help="freeze power, observations, policies and held-out hashes before serving")
    lock.add_argument("--prepared", type=Path, required=True)
    lock.add_argument("--pilot", type=Path, required=True)
    lock.add_argument("--calibration", type=Path, required=True)
    lock.add_argument("--race-gate", type=Path, required=True)
    lock.add_argument("--out", type=Path, required=True)
    lock.add_argument("--study", required=True)
    lock.add_argument("--approved-by", required=True)
    lock.add_argument("--count", type=int, default=1024)
    lock.add_argument("--design-effect", type=float, default=1)
    lock.add_argument("--estimation-only", action="store_true")
    lock.add_argument("--alternate-models", type=Path, help="pin a B11 reader or reranker manifest")
    lock.add_argument("--natural-public", type=Path, help="pin the B12 revision traces")
    lock.add_argument("--natural-truth", type=Path, help="pin the independent B12 labels")
    lock.add_argument("--reservation-data", type=Path)
    lock.add_argument("--development-reservations", type=Path)
    lock.add_argument("--reservation-lock-identities", type=Path)
    versionqa = with_model(commands, "versionqa", "run B08a versioned document transfer")
    versionqa.add_argument("--dataset", type=Path, required=True)
    versionqa.add_argument("--legal", action="store_true")
    versionqa.add_argument("--annotations", type=Path)
    versionqa.add_argument("--versionrag-results", type=Path, help="compare a pinned upstream VersionRAG run offline")
    versionqa.add_argument("--count", type=int)
    versionqa.add_argument("--registration", type=Path, required=True)
    history = with_model(commands, "history", "run B08b native LongMemEval history transfer")
    history.add_argument("--dataset", type=Path, required=True)
    history.add_argument("--oracle", type=Path, help="retain the matched offline oracle session bound")
    history.add_argument("--exposure", type=Path)
    history.add_argument("--annotations", type=Path)
    history.add_argument("--count", type=int, default=200)
    history.add_argument("--registration", type=Path, required=True)
    secondary = with_model(commands, "secondary", "run B09, B10 or B11 paired experiment cells")
    secondary.add_argument("--card", choices=("B09", "B10", "B11"), required=True)
    secondary.add_argument("--prepared", type=Path, required=True)
    secondary.add_argument("--registration", type=Path, required=True)
    secondary.add_argument("--alternate-models", type=Path)
    natural = with_model(commands, "natural", "run optional B12 natural and accelerated paired edit traces")
    natural.add_argument("--public", required=True, type=Path)
    natural.add_argument("--truth", required=True, type=Path)
    natural.add_argument("--registration", required=True, type=Path)
    natural.add_argument("--source-manifest", type=Path, help="archive the attribution manifest pinned by the collector")
    collection = commands.add_parser("natural-collect", help="cache a predeclared Wikimedia revision window for B12")
    collection.add_argument("--frame", required=True, type=Path)
    collection.add_argument("--out", required=True, type=Path)
    collection.add_argument("--user-agent", required=True, help="identify this collection and provide a contact")
    audit = commands.add_parser("audit-cell", help="independently replay a sealed campaign cell with no models")
    audit.add_argument("--cell", required=True, type=Path)
    audit.add_argument("--corpus", required=True, type=Path)
    score = commands.add_parser("score-cell", help="rescore an audited WikiFactDiff cell using offline truth")
    score.add_argument("--cell", required=True, type=Path)
    score.add_argument("--corpus", required=True, type=Path)
    score.add_argument("--truth", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "datasets":
            receipt = verify_cache(args.root) if args.verify_only else acquire(args.root)
            result = dict(root=str(args.root.resolve()), files=len(receipt["files"]))
        elif args.command == "models":
            acquire_model_profile = acquire_alternate if args.alternate else acquire_models
            result = {"manifest": str(acquire_model_profile(args.root, args.device).resolve())}
        elif args.command == "musique-loss":
            losses = []
            result = dict(summary=musique_report(args.run, losses=losses), offers=losses)
        elif args.command == "report":
            result = campaign_report(args.run, args.out, args.registration, historical_analysis=args.historical_analysis)
        elif args.command == "audit-calibration":
            result = calibration_report(args.run)
        elif args.command == "audit-pilot":
            result = audit_pilot(args.prepared or args.run / "inputs", args.run, require_full=args.require_full)
        elif args.command == "import-pilot":
            result = import_pilot(args.prepared, args.checkpoint, args.out, args.models, args.device)
        elif args.command == "prepare-wiki":
            prepared = prepare_wiki(args.raw, args.out, args.release, read_json(args.exposure.read_bytes()), cache=args.cache)
            result = prepared if args.cache else prepared["counts"]
        elif args.command == "race":
            result = run_races(args.out, stress_offers=args.stress_offers)
        elif args.command == "natural-collect":
            result = collect(args.frame, args.out, args.user_agent)
        elif args.command in ("audit-cell", "score-cell"):
            spec = read_json((args.cell / "inputs.json").read_bytes())
            corpus = cell_corpus(spec, read_json(args.corpus.read_bytes()))
            if args.command == "audit-cell":
                result = verify_cell(args.cell, corpus)
            else:
                result = score_cell(args.cell, corpus, cell_labels(spec, wiki_labels(args.truth)))
        elif args.command == "freeze":
            code = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
            result = freeze(args.prepared, args.pilot, args.calibration, args.out, study=args.study, approved_by=args.approved_by,
                            code_revision=code, count=args.count, design_effect=args.design_effect,
                            estimation_only=args.estimation_only, race_gate=args.race_gate,
                            alternate_models=args.alternate_models, natural_public=args.natural_public,
                            natural_truth=args.natural_truth, reservation_data=args.reservation_data,
                            development_reservations=args.development_reservations,
                            reservation_lock_identities=args.reservation_lock_identities)
        elif args.command == "secondary":
            args.out.parent.mkdir(parents=True, exist_ok=True)
            result = secondary_run(args)
        else:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with serving_worker(args) as worker:
                if args.command == "beir":
                    inputs = beir_inputs(args.dataset, args.name)
                    receipt = retrieval_panel(*inputs, worker, args.out, matched=args.matched, live_stride=args.live_stride)
                    result = {key: receipt[key] for key in ("queries", "corpus", "fixtures")}
                elif args.command == "calibrate":
                    receipt = calibration(args.prepared, args.out, worker)
                    result = {key: receipt[key] for key in ("groups", "harms", "upper95", "gate_passed")}
                else:
                    serving = Serving(worker, Native(args.library))
                    if args.command == "pilot":
                        archive_pilot_inputs(args.prepared, args.out)
                        archive_pilot_library(serving.native.lib._name, args.out)
                        result = pilot(args.prepared, args.out, serving, count=args.count, cold_only=args.cold_only)
                    elif args.command == "check-models":
                        result = model_check(args.prepared, args.out, serving)
                    elif args.command == "hotpot":
                        exposure = read_json(args.exposure.read_bytes()) if args.exposure else []
                        if args.registration:
                            registration = read_json(args.registration.read_bytes())
                            require(registration["status"] == "frozen" and registration["model"] == worker.provenance,
                                    "HotpotQA model or registration differs from the frozen campaign")
                            exposure = set(exposure) | campaign_exclusions(registration, "HotpotQA", args.dataset)
                        receipt = hotpot_panel(args.dataset, args.out, serving, count=args.count, external=exposure)
                        result = {key: receipt[key] for key in ("offered", "metrics")}
                    elif args.command == "musique":
                        require(not args.candidate_order or args.retained_train,
                                "experimental candidate ordering requires audited train evidence")
                        retained = retained_train(args.retained_train) if args.retained_train else None
                        result = musique_panel(args.dataset_root, args.out, serving, count=args.count,
                                               development_rows=retained, candidate_order=args.candidate_order)
                    elif args.command == "correction":
                        receipt = correction_panel(args.prepared, args.out, serving, count=args.count, natural_path=args.natural)
                        result = {key: receipt[key] for key in ("cases", "natural_cases", "totals")}
                    else:
                        registration = read_json(args.registration.read_bytes())
                        if registration["status"] != "frozen" or registration["model"] != worker.provenance:
                            raise ValueError("model or registration differs from the frozen campaign")
                        if args.command == "primary":
                            result = run_primary(args.prepared, registration, args.out, serving)
                        elif args.command == "versionqa":
                            receipt = versionqa_panel(args.dataset, args.out, serving, registration, legal=args.legal,
                                                      annotations=args.annotations, count=args.count,
                                                      versionrag_results=args.versionrag_results)
                            result = {key: receipt[key] for key in ("domain", "queries", "strict_labeled")}
                        elif args.command == "history":
                            exposure = read_json(args.exposure.read_bytes()) if args.exposure else []
                            receipt = history_panel(args.dataset, args.out, serving, registration, count=args.count,
                                                    upstream=exposure, annotations=args.annotations, oracle=args.oracle)
                            result = {"histories": receipt["histories"]}
                        elif args.command == "natural":
                            result = natural_panel(args.public, args.truth, registration, args.out, serving,
                                                   source_manifest=args.source_manifest)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        parser.exit(1, f"{args.command} failed: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    finally:
        record_stage_resources(controller_cpu_ns=process_time_ns())
