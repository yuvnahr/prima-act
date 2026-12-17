"""Prepare, run and inspect PRIMA-ACT research benchmarks."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
from time import process_time_ns
from uuid import uuid4

from ..native import Native
from ..project import project_root
from ..wire import digest, encode, read_json, require
from .cells import run_primary, score_cell, seal, verify_cell
from .components import BEIR_PROFILES, beir_inputs, correction_panel, hotpot_panel, retrieval_panel
from .correction_io import open_correction_import
from .data import COUNTS, file_hash, prepare_wiki
from .datasets import acquire, verify_cache
from .models import Worker, record_stage_resources
from .musique import musique_panel, musique_report, retained_train
from .packing import ORDERS
from .paired_archive import export_study
from .paired_exposure import verify_paired_exposure
from .paired_registration import host_identity, require_pins
from .paired_study import (audit_study, initialize_execution, run_study, study_grid, study_lock, study_preflight,
                           supervise_study, verify_execution)
from .natural import natural_panel
from .natural_review import REVIEW_MANIFEST, replay_settings_sha256, verify_study_natural
from .pilot import PUBLIC_OUTPUT_CAP, delivery_check, model_check, pilot, wiki_labels
from .pilot_audit import archive_pilot_inputs, archive_pilot_library, audit_pilot, import_pilot
from .provision import acquire_alternate, acquire_models
from .races import run_races
from .registration import (CALIBRATION_GROUPS, WIKI_OPERATIONS, calibration, calibration_report, freeze,
                           verify_wiki_schedule, wiki_exposure_commitment)
from .research_assurance import attested_stage, open_attestation
from .research_reservations import BEIR_PANELS, MUSIQUE_PANEL, WIKI_PANEL, campaign_exclusions, verify_exposure_registry
from .report import campaign_report
from .secondary import alternate_factor, cell_corpus, cell_labels, run_secondary
from .serve import Serving
from .transfer import history_panel, transfer_schedule, versionqa_panel
from .wikimedia import collect


def add_worker_arguments(parser, *, required=True):
    parser.add_argument("--worker-python", required=required, type=Path)
    parser.add_argument("--models", required=required, type=Path)
    parser.add_argument("--device", choices=("cpu", "cuda"), required=required)


def add_study_attestation_arguments(parser):
    parser.add_argument("--study-attestation", type=Path)
    parser.add_argument("--study-attestation-sha256")


def add_transfer_exposure_arguments(parser):
    parser.add_argument("--exposure-registry", type=Path)
    parser.add_argument("--development-use-journal", type=Path)


def authorize_protected(args):
    name = args.command
    cohorts = {"beir": "B04", "hotpot": "B05", "musique": "B05", "primary": "B07", "paired-study": "B07", "freeze": "B07",
               "versionqa": "B08a", "history": "B08b", "secondary": getattr(args, "card", "B09"),
               "natural": "B12", "calibrate": "Calibration"}
    if name not in cohorts or name == "musique" and args.retained_train or name == "paired-study" and args.plan_only:
        return
    project = project_root()
    source = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=project), "protected work requires clean source")
    approved, root = open_attestation(args.study_attestation, args.study_attestation_sha256, source)
    stage = "approval to execute"
    attested_stage(approved, root, stage, portable_sha256=None)
    require(cohorts[name] in approved["scope"] and name in approved["plan"]["operations"], "operation is outside the authorized study scope")
    identity = attested_stage(approved, root, "protected replay and exclusions", portable_sha256=None)
    if name == "paired-study":
        require(approved["mode"] == "estimation", "paired-strict study needs its own estimation authorization")
        registration = read_json(args.registration.read_bytes())
        require(registration.get("study_scope") != "previously exposed engineering rehearsal",
                "exposed rehearsal registration is ineligible for protected paired estimation")
        public = read_json(args.public.read_bytes())
        grid = study_grid(public, registration)
        if registration.get("design_schema") == 1:
            verify_paired_exposure(args.exposure_registry, identity["identity_frame_sha256"], args.development_use_journal,
                                   public, grid, approved["plan"]["id"])
        from .split_paired import CONTEXT, authorize_capture
        action = approved["plan"]["operations"][name]
        if "two_host" in action or "whole_split" in action or CONTEXT in os.environ:
            projection = authorize_capture(args, action, public, registration)
            if "whole_split" in action:
                args.whole_split = projection
            else:
                args.split_execution = projection
        if args.wall_seconds is not None and getattr(args, "split_execution", None) is None:
            require(registration.get("design_schema") == 1 and registration.get("host") and args.library,
                    "measured paired estimation requires a crossed registration built for the exact host")
            host = registration["host"]
            require_pins(host, host_identity(args, include_installation="installation_sha256" in host),
                         "measured host differs from the registration")
    if name == "primary":
        registration = read_json(args.registration.read_bytes())
        require((registration["inference"] == "estimation_only") == (approved["mode"] == "estimation"),
                "historical primary registration and authorization modes differ")
    if name == "freeze":
        require(args.estimation_only == (approved["mode"] == "estimation"), "freeze and authorization modes differ")
    reviewed_natural_freeze = name == "freeze" and ("B12" in approved["scope"] or any(
        (args.natural_public, args.natural_truth, args.natural_review_manifest_sha256)))
    if name in {"freeze", "primary", "paired-study", "secondary", "hotpot", "versionqa", "history", "natural"}:
        attested_stage(approved, root, "independent semantic reviews", portable_sha256=None)
    if reviewed_natural_freeze:
        require("B12" in approved["scope"] and args.natural_public and args.natural_truth and args.natural_review_manifest_sha256,
                "B12 freeze needs the independently authorized natural review import and matching scope")
    if name == "natural":
        registration = read_json(args.registration.read_bytes())
        freeze_pin = registration.get("natural_review_sha256")
        manifest = verify_study_natural(args.public, args.truth, args.natural_review_manifest_sha256, approved["mode"])
        require(registration["status"] == "frozen" and registration["study"] == approved["plan"]["id"]
                and freeze_pin == args.natural_review_manifest_sha256
                and registration["natural"] == {"public_sha256": manifest["files"][args.public.name],
                                                "truth_sha256": manifest["files"][args.truth.name]}
                and replay_settings_sha256(registration) == manifest["replay_settings_sha256"],
                "B12 review import differs from the frozen study or replay settings")
        if args.source_manifest:
            require(file_hash(args.source_manifest) == manifest["files"]["development-attribution.json"],
                    "B12 source manifest differs from the authorized review import")
    if name in {"freeze", "primary"} and approved["mode"] == "confirmation":
        portable = file_hash(project / "benchmark-readiness/20261204-acquisition/manifest.json")
        design = attested_stage(approved, root, "prospective power and design", portable_sha256=portable)
        fields = ("decision_rule", "minimum_independent_blocks", "available_independent_blocks", "simulation_sha256")
        design_support = {key: design[key] for key in fields}
        approved = dict(approved, verified_decision_support=design_support)
        if name == "primary":
            attested_stage(approved, root, "independent host replay", portable_sha256=portable)
            require(registration["primary"].get("decision_support") == design_support,
                    "primary registration differs from the independently attested power design")
    action = approved["plan"]["operations"][name]
    use_registered_truth_pin = (getattr(args, "split_execution", None) is not None or
                                getattr(args, "whole_split", None) is not None and not args.audit_only)
    binding = protected_operation_binding(args, project, split=use_registered_truth_pin)
    require(all(action[key] == value for key, value in binding.items()),
            "protected input bytes or operation parameters differ from the authorized plan")
    return approved, identity["identity_frame_sha256"]


def protected_operation_binding(args, project, *, split=False):
    """Derive the exact operation input pins both approval and admission use."""
    name = args.command
    paths = {}
    parameters = {}
    for key in ("registration", "dataset", "models", "library", "worker_python", "annotations", "transfer_schedule", "exposure", "oracle", "alternate_models", "versionrag_results",
                "public", "truth", "source_manifest", "calibration", "race_gate", "natural_public", "natural_truth",
                "development_reservations", "reservation_lock_identities", "exposure_registry"):
        path = getattr(args, key, None)
        if path is not None:
            if key == "dataset" and name == "versionqa":
                paths.update({filename: path / filename for filename in ("evaluation.csv", "chunks.parquet", "final_labels.csv", "audit_sample.csv")})
            else:
                paths[key] = path
    if hasattr(args, "prepared"):
        required = ["census.json", "corpus.public.json"]
        if name in {"primary", "secondary", "freeze"}:
            required.extend(("final.public.json", "final.truth.json"))
        if name in {"calibrate", "freeze"}:
            required.append("calibration.public.json")
        paths.update({filename: args.prepared / filename for filename in required})
    if hasattr(args, "pilot"):
        paths["pilot_plan"] = args.pilot / "pilot.json"
    if name in {"hotpot", "musique", "primary", "paired-study", "versionqa", "history", "secondary", "natural"}:
        require(args.library is not None, "protected serving needs an explicit pinned native library")
    if name != "freeze":
        paths["worker_script"] = project / "tools/model_worker.py"
    if name == "musique":
        paths["dataset"] = args.dataset_root / "musique/release.zip"
    for key in ("count", "device", "card", "legal", "name", "matched", "live_stride", "study", "approved_by",
                "design_effect", "estimation_only", "candidate_order"):
        if hasattr(args, key):
            parameters[key] = getattr(args, key)
    if name == "beir" and getattr(args, "timing_profile", "legacy-v1") != "legacy-v1":
        parameters["timing_profile"] = args.timing_profile
    if name == "natural" or name == "freeze" and args.natural_review_manifest_sha256:
        parameters["natural_review_manifest_sha256"] = args.natural_review_manifest_sha256
    if split:
        require(name == "paired-study", "two-host input binding is only available for the paired study")
        paths.pop("truth")
        truth = read_json(args.registration.read_bytes())["data"]["truth_sha256"]
        return dict(inputs={key: file_hash(path) for key, path in paths.items()} | {"truth": truth}, parameters=parameters)
    return dict(inputs={key: file_hash(path) for key, path in paths.items()}, parameters=parameters)


def protected_transfer(args, authorization):
    wiki = args.command in WIKI_OPERATIONS
    if (not wiki and args.command not in {"beir", "hotpot", "musique", "versionqa", "history"}) or authorization is None:
        return None, None
    approved, registry_pin = authorization
    plan = approved["plan"]
    sources = plan.get("transfer_exposure_sources", {})
    cards = ({"HotpotQA": "B05", MUSIQUE_PANEL: "B05", "VersionQA Software": "B08a", "VersionQA Legal": "B08a", "LongMemEval": "B08b"}
             | dict.fromkeys(BEIR_PANELS, "B04"))
    transfers = sources.keys() - {WIKI_PANEL}
    require(transfers <= cards.keys() and all(cards[panel] in approved["scope"] for panel in transfers)
            and (WIKI_PANEL not in sources or {"B07", "B09", "B10", "B11", "Calibration"}.intersection(approved["scope"])),
            "transfer exposure roster is outside the authorized scope")
    if wiki:
        require(WIKI_PANEL in sources, "protected WikiFactDiff operation needs an authenticated exposure registry")
        require(args.reservation_data is not None, "protected WikiFactDiff operation needs the pinned dataset root")
        data = args.reservation_data
    if args.command == "freeze":
        required = set(approved["scope"]) & {"B08a", "B08b"}
        if {"hotpot", "musique"}.intersection(plan["operations"]):
            required.add("B05")
        if "beir" in plan["operations"]:
            required.add("B04")
        require(required == {cards[panel] for panel in transfers}, "freeze is missing required protected transfer histories")
        require(not args.development_reservations and not args.reservation_lock_identities,
                "protected freeze requires one authenticated exposure registry")
        require(plan["id"] == args.study, "transfer registry belongs to another study")
    elif not wiki:
        if args.command == "beir":
            panel = f"BEIR {args.name}"
        elif args.command == "musique":
            panel = MUSIQUE_PANEL
        else:
            panel = ({"hotpot": "HotpotQA", "history": "LongMemEval"}.get(args.command)
                     or ("VersionQA Legal" if args.legal else "VersionQA Software"))
        require(panel in sources and (args.command in {"beir", "musique"} or args.registration is not None),
                "protected transfer needs a registered exposure frame and cohort")
        if args.command == "musique":
            raw = args.dataset_root / "musique/release.zip"
        else:
            raw = args.dataset / "evaluation.csv" if args.command == "versionqa" else args.dataset
        data = raw.parent.parent
    binding = verify_exposure_registry(data, args.exposure_registry, registry_pin, args.development_use_journal,
                                       study=plan["id"], purpose=approved["mode"], panel_sources=sources)
    if wiki:
        if args.command == "freeze":
            rosters = [("calibration", CALIBRATION_GROUPS, 29), ("final", args.count, 17)]
            if "secondary" in plan["operations"]:
                rosters.append(("final", min(128, args.count), 29))
        elif args.command == "calibrate":
            rosters = [("calibration", CALIBRATION_GROUPS, 29)]
        else:
            registration = read_json(args.registration.read_bytes())
            require(registration["status"] == "frozen" and registration["study"] == plan["id"]
                    and registration.get("transfer_development") == binding,
                    "protected WikiFactDiff operation differs from its frozen exposure registry")
            primary = args.command == "primary"
            rosters = [("final", registration["primary" if primary else "secondary"]["count"], 17 if primary else 29)]
        verify_wiki_schedule(args.prepared, binding, rosters)
        return binding, None
    if args.command in {"beir", "musique"}:
        campaign_exclusions({"transfer_development": binding}, panel, raw)
        locked = binding["panels"][panel]["locked_ids"]
        require(args.command == "beir" or len(locked) == args.count, "MuSiQue group count differs from the locked cohort")
        return binding, locked
    registration = read_json(args.registration.read_bytes())
    require(registration["status"] == "frozen" and registration["study"] == plan["id"]
            and registration.get("transfer_development") == binding, "protected transfer differs from its frozen exposure registry")
    excluded = campaign_exclusions(registration, panel, raw)
    verified_panel = binding["panels"][panel]
    locked = verified_panel["locked_ids"]
    if args.command == "hotpot":
        require(args.count == len(locked), "HotpotQA offer count differs from the locked cohort")
        if args.exposure:
            require(set(read_json(args.exposure.read_bytes())) <= excluded, "HotpotQA exposure is outside the frozen registry")
        return binding, locked
    schedule = transfer_schedule(args.transfer_schedule)
    require(schedule.keys() == set(locked), "public transfer schedule differs from the independently locked cohort")
    for key, case in schedule.items():
        family = verified_panel["locked_groups"][key]
        require(case.get("group", family) == family, "public transfer schedule splits a protected family")
        case["group"] = family
    return binding, schedule


def inference_scope(args, binding, name):
    panel = binding["panels"][name]
    return dict(attestation_sha256=args.study_attestation_sha256, source_sha256=panel["source_sha256"],
                frame_sha256=panel["frame_sha256"], registry_sha256=binding["registry_sha256"],
                journal_sha256=binding["journal_sha256"])


def transfer_exposure_receipt(args, binding):
    return dict(schema=1, study_attestation_sha256=args.study_attestation_sha256,
                registry_sha256=binding["registry_sha256"], journal_sha256=binding["journal_sha256"],
                frames={name: panel["frame_sha256"] for name, panel in binding["panels"].items()})


def freeze_registered_inputs(args, approval, binding, *, output=None):
    return freeze(args.prepared, args.pilot, args.calibration, output or args.out, study=args.study, approved_by=args.approved_by,
                  code_revision=approval["source_revision"], count=args.count, design_effect=args.design_effect,
                  estimation_only=args.estimation_only, race_gate=args.race_gate,
                  alternate_models=args.alternate_models, natural_public=args.natural_public, natural_truth=args.natural_truth,
                  transfer_development=binding, natural_review_sha256=args.natural_review_manifest_sha256,
                  decision_support=approval.get("verified_decision_support"))


def serving_worker(args, manifest=None, *, script=None, log=None):
    script = script or project_root() / "tools/model_worker.py"
    log = log or args.out.with_suffix(f".{uuid4().hex[:8]}.worker.log")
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


def with_model(commands, name, description, *, offline_plan=False):
    command = commands.add_parser(name, help=description)
    command.add_argument("--out", type=Path, required=not offline_plan)
    command.add_argument("--library", type=Path)
    add_worker_arguments(command, required=not offline_plan)
    add_study_attestation_arguments(command)
    return command


def parse_operation(argv=None):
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
    report.add_argument("--primary-inputs", type=Path, help="authorized frozen B07 corpus and scoring truth for independent replay")
    report.add_argument("--historical-analysis", action="store_true", help="regenerate the preserved v1 decision rule")
    report.add_argument("--claim-approval", type=Path, help="verify the independently approved decision receipt")
    report.add_argument("--claim-approval-sha256", help="trusted digest of the exact independent approval")
    prepare = commands.add_parser("prepare-wiki", help="census and split pinned WikiFactDiff Parquet or JSONL")
    prepare.add_argument("--raw", type=Path, required=True)
    prepare.add_argument("--out", type=Path, required=True)
    prepare.add_argument("--release", required=True)
    prepare.add_argument("--exposure", required=True, type=Path)
    prepare.add_argument("--cache", action="store_true", help="reuse the verified split keyed by its inputs under --out")
    prepare.add_argument("--expanded-public", action="store_true", help="append disjoint exploratory groups after all original splits")
    race = commands.add_parser("race", help="run and independently audit B03")
    race.add_argument("--out", type=Path, required=True)
    race.add_argument("--stress-offers", type=int, default=2048)
    experiment = with_model(commands, "pilot", "measure B02 on development lineages")
    experiment.add_argument("--public-vm", action="store_true")
    experiment.add_argument("--cold-only", action="store_true", help="stop after the audited cold memory block")
    experiment.add_argument("--prepared", type=Path, required=True)
    experiment.add_argument("--count", type=int, default=128)
    pilot_check = commands.add_parser("audit-pilot", help="replay the B02 pilot from retained artifacts without inference")
    pilot_check.add_argument("--prepared", type=Path, help="override the run's archived inputs for an older pilot")
    pilot_check.add_argument("--run", type=Path, required=True)
    pilot_check.add_argument("--require-full", action="store_true", help="require all 128 development groups and all measured blocks")
    pilot_check.add_argument("--historical-plan-sha256", help="trusted digest for replay of an older plan with different source fingerprints")
    pilot_import = commands.add_parser("import-pilot", help="bring sealed B02 measurements into a new run")
    pilot_import.add_argument("--prepared", type=Path, required=True)
    pilot_import.add_argument("--checkpoint", type=Path, required=True)
    pilot_import.add_argument("--out", type=Path, required=True)
    pilot_import.add_argument("--models", type=Path, required=True)
    pilot_import.add_argument("--device", choices=("cpu", "cuda"), required=True)
    model_test = with_model(commands, "check-models", "exercise all pinned worker callbacks on real development data")
    model_test.add_argument("--public-vm", action="store_true")
    model_test.add_argument("--prepared", type=Path, required=True)
    beir = with_model(commands, "beir", "run B04 official BEIR retrieval judgments")
    beir.add_argument("--name", choices=("scifact", "nfcorpus", "fiqa"), required=True)
    beir.add_argument("--dataset", type=Path, required=True)
    beir.add_argument("--matched", default="fixed64")
    beir.add_argument("--live-stride", type=int, default=10)
    beir.add_argument("--timing-profile", choices=BEIR_PROFILES, default="legacy-v1")
    add_transfer_exposure_arguments(beir)
    hotpot = with_model(commands, "hotpot", "run B05 HotpotQA packing and answer panels")
    hotpot.add_argument("--dataset", type=Path, required=True)
    hotpot.add_argument("--count", type=int, default=200)
    hotpot.add_argument("--exposure", type=Path)
    hotpot.add_argument("--registration", type=Path, help="enforce the frozen development separation for fresh claims")
    add_transfer_exposure_arguments(hotpot)
    musique = with_model(commands, "musique", "run the B05 MuSiQue-Full paired sufficiency benchmark")
    musique.add_argument("--dataset-root", type=Path, required=True)
    musique.add_argument("--count", type=int, default=100)
    musique.add_argument("--retained-train", type=Path, help="use only audited, already exposed MuSiQue train groups")
    musique.add_argument("--candidate-order", choices=sorted(ORDERS))
    add_transfer_exposure_arguments(musique)
    musique_loss = commands.add_parser("musique-loss", help="reconstruct offline support retention from audited MuSiQue traces")
    musique_loss.add_argument("--run", type=Path, required=True)
    correction = with_model(commands, "correction", "run B06 paired confirmation experiments")
    correction.add_argument("--prepared", type=Path, required=True)
    correction.add_argument("--count", type=int, default=200)
    correction.add_argument("--natural", type=Path, help="authenticated B06 review import directory")
    correction.add_argument("--natural-import-sha256")
    primary = with_model(commands, "primary", "run and score B07 registered primary replay")
    primary.add_argument("--prepared", type=Path, required=True)
    primary.add_argument("--registration", type=Path, required=True)
    paired = with_model(commands, "paired-study", "run the versioned paired strict-reuse estimation study", offline_plan=True)
    paired.add_argument("--public", type=Path)
    paired.add_argument("--truth", type=Path)
    paired.add_argument("--registration", type=Path, required=True)
    paired_mode = paired.add_mutually_exclusive_group()
    paired_mode.add_argument("--plan-only", action="store_true")
    paired_mode.add_argument("--audit-only", action="store_true")
    paired_mode.add_argument("--init-execution-anchor", action="store_true")
    paired_mode.add_argument("--verify-execution", action="store_true")
    paired_mode.add_argument("--export-archive", type=Path, help="write a trusted private paired-study archive to a new path")
    paired_mode.add_argument("--wall-seconds", type=int)
    paired.add_argument("--campaign-clock", nargs=2, type=int, help=argparse.SUPPRESS)
    paired.add_argument("--archive-storage-bytes", type=int, default=2 * 1024**3)
    paired.add_argument("--execution-anchor", type=Path, help="execution ledger independently retained outside the run directory")
    paired.add_argument("--execution-anchor-sha256", help="latest head digest obtained from the independent custodian")
    add_transfer_exposure_arguments(paired)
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
    lock.add_argument("--natural-review-manifest-sha256", help="trusted SHA-256 of the purpose-specific B12 import")
    lock.add_argument("--reservation-data", type=Path)
    lock.add_argument("--development-reservations", type=Path)
    lock.add_argument("--reservation-lock-identities", type=Path)
    add_study_attestation_arguments(lock)
    add_transfer_exposure_arguments(lock)
    versionqa = with_model(commands, "versionqa", "run B08a versioned document transfer")
    versionqa.add_argument("--dataset", type=Path, required=True)
    versionqa.add_argument("--legal", action="store_true")
    versionqa.add_argument("--annotations", type=Path)
    versionqa.add_argument("--transfer-schedule", type=Path, required=True)
    versionqa.add_argument("--versionrag-results", type=Path, help="compare a pinned upstream VersionRAG run offline")
    versionqa.add_argument("--count", type=int)
    versionqa.add_argument("--registration", type=Path, required=True)
    add_transfer_exposure_arguments(versionqa)
    history = with_model(commands, "history", "run B08b native LongMemEval history transfer")
    history.add_argument("--dataset", type=Path, required=True)
    history.add_argument("--oracle", type=Path, help="retain the matched offline oracle session bound")
    history.add_argument("--exposure", type=Path)
    history.add_argument("--annotations", type=Path)
    history.add_argument("--transfer-schedule", type=Path, required=True)
    history.add_argument("--count", type=int, default=200)
    history.add_argument("--registration", type=Path, required=True)
    add_transfer_exposure_arguments(history)
    secondary = with_model(commands, "secondary", "run B09, B10 or B11 paired experiment cells")
    secondary.add_argument("--card", choices=("B09", "B10", "B11"), required=True)
    secondary.add_argument("--prepared", type=Path, required=True)
    secondary.add_argument("--registration", type=Path, required=True)
    secondary.add_argument("--alternate-models", type=Path)
    for command in (primary, calibrate, secondary):
        command.add_argument("--reservation-data", type=Path)
        add_transfer_exposure_arguments(command)
    natural = with_model(commands, "natural", "run optional B12 natural and accelerated paired edit traces")
    natural.add_argument("--public", required=True, type=Path)
    natural.add_argument("--truth", required=True, type=Path)
    natural.add_argument("--registration", required=True, type=Path)
    natural.add_argument("--source-manifest", type=Path, help="archive the attribution manifest pinned by the collector")
    natural.add_argument("--natural-review-manifest-sha256", help="trusted SHA-256 of the purpose-specific B12 import")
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
    args = parser.parse_args(argv)
    if args.command == "paired-study" and not args.plan_only and any(getattr(args, key) is None for key in (
        "public", "truth", "out", "worker_python", "models", "device"
    )):
        parser.error("paired execution or audit needs --public, --truth, --out, --worker-python, --models and --device")
    if args.command == "paired-study" and not any((args.plan_only, args.audit_only, args.init_execution_anchor,
                                                   args.verify_execution, args.export_archive, args.wall_seconds is not None)):
        parser.error("select an explicit paired-study operation")
    if args.command == "paired-study" and args.campaign_clock is not None and args.wall_seconds is None:
        parser.error("campaign clock requires a wall-bounded paired execution")
    return parser, args


def main(*, paired_session=None, paired_anchor_head=None):
    from .named_custody import require_active

    parser, args = parse_operation()
    try:
        authorization = authorize_protected(args)
        require_active(args, authorization)
        transfer_binding, schedule = protected_transfer(args, authorization)
        reviewed_correction = None
        if args.command == "correction" and (args.natural or args.natural_import_sha256):
            reviewed_correction = open_correction_import(args.natural, args.natural_import_sha256)
            require(reviewed_correction[0], "B06 review import contains no adjudicated proposals")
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
            result = campaign_report(args.run, args.out, args.registration, historical_analysis=args.historical_analysis,
                                     claim_approval=args.claim_approval, claim_approval_sha256=args.claim_approval_sha256,
                                     primary_inputs=args.primary_inputs)
        elif args.command == "audit-calibration":
            result = calibration_report(args.run)
        elif args.command == "audit-pilot":
            result = audit_pilot(args.prepared or args.run / "inputs", args.run, require_full=args.require_full,
                                 historical_plan_sha256=args.historical_plan_sha256)
        elif args.command == "import-pilot":
            result = import_pilot(args.prepared, args.checkpoint, args.out, args.models, args.device)
        elif args.command == "prepare-wiki":
            counts = COUNTS | {"extra_diagnostic": 512, "extra_comparison": 1024} if args.expanded_public else COUNTS
            prepared = prepare_wiki(args.raw, args.out, args.release, read_json(args.exposure.read_bytes()),
                                    counts=counts, cache=args.cache)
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
            result = freeze_registered_inputs(args, authorization[0], transfer_binding)
        elif args.command == "secondary":
            args.out.parent.mkdir(parents=True, exist_ok=True)
            result = secondary_run(args)
        elif args.command == "paired-study" and args.plan_only:
            result = study_preflight(args)
        elif args.command == "paired-study" and paired_session is None:
            public = read_json(args.public.read_bytes())
            registration = read_json(args.registration.read_bytes())
            approval, anchor, head = args.study_attestation_sha256, args.execution_anchor, args.execution_anchor_sha256
            split = getattr(args, "split_execution", None)
            if args.audit_only:
                result = audit_study(public, registration, args.truth, args.out, approval=approval, anchor=anchor, trusted_head=head)
            elif args.init_execution_anchor:
                result = initialize_execution(public, registration, args.out, approval, anchor, split=split)
            elif args.verify_execution:
                require(anchor and (anchor / "study.lock").is_file() and (args.out / "study.lock").is_file(),
                        "execution status requires an initialized output and anchor")
                with study_lock(args.out), study_lock(anchor):
                    result = verify_execution(public, registration, args.out, approval, anchor, head, split=split)
            elif args.export_archive:
                whole_split = getattr(args, "whole_split", None)
                if split is None and whole_split is None:
                    result = export_study(args)
                else:
                    from .split_capture_archive import export_capture

                    result = export_capture(args, public, registration, split or whole_split, whole=whole_split is not None)
            else:
                from .local_preflight import native_probe

                native_probe(args.library, project_root())
                result = supervise_study(public, registration, args.out, args.wall_seconds,
                                         approval, sys.argv[1:], anchor=anchor, trusted_head=head, campaign_clock=args.campaign_clock,
                                         split=split, executing_host=getattr(args, "executing_host", None))
        elif args.command == "beir":
            protected_scope = inference_scope(args, transfer_binding, f"BEIR {args.name}")
            inputs = beir_inputs(args.dataset, args.name, defer_qrels=True, selected_ids=schedule,
                                 expected_sha256=protected_scope["source_sha256"])
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with serving_worker(args) as worker:
                receipt = retrieval_panel(*inputs, worker, args.out, matched=args.matched,
                                          live_stride=args.live_stride, profile=args.timing_profile, protected_scope=protected_scope)
            result = {key: receipt[key] for key in ("queries", "corpus", "fixtures")}
        else:
            worker_log = None
            if args.command == "paired-study":
                registration = read_json(args.registration.read_bytes())
                require(paired_session is not None and paired_anchor_head is not None, "paired worker requires its owned execution session")
                verify_execution(read_json(args.public.read_bytes()), registration, args.out, args.study_attestation_sha256,
                                 args.execution_anchor, paired_anchor_head, active_session=paired_session,
                                 split=getattr(args, "split_execution", None))
                worker_log = args.out / "executions" / f"{paired_session}.worker.log"
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with (serving_worker(args, log=worker_log) if worker_log else serving_worker(args)) as worker:
                if args.command == "calibrate":
                    receipt = calibration(args.prepared, args.out, worker, wiki_exposure=wiki_exposure_commitment(transfer_binding))
                    result = {key: receipt[key] for key in ("groups", "harms", "upper95", "gate_passed")}
                else:
                    native = Native(args.library)
                    if args.command == "paired-study":
                        registration = read_json(args.registration.read_bytes())
                        serving = Serving(worker, native, output_cap=registration["reader_output_cap"])
                    elif getattr(args, "public_vm", False):
                        serving = Serving(worker, native, output_cap=PUBLIC_OUTPUT_CAP)
                    else:
                        serving = Serving(worker, native)
                    if args.command == "pilot":
                        archive_pilot_inputs(args.prepared, args.out)
                        archive_pilot_library(serving.native.lib._name, args.out)
                        result = pilot(args.prepared, args.out, serving, count=args.count, cold_only=args.cold_only)
                    elif args.command == "check-models":
                        result = model_check(args.prepared, args.out, serving)
                        if args.public_vm:
                            delivery_check(args.prepared, args.out, serving)
                    elif args.command == "hotpot":
                        registration = read_json(args.registration.read_bytes())
                        require(registration["model"] == worker.provenance, "HotpotQA model differs from the frozen campaign")
                        panel = transfer_binding["panels"]["HotpotQA"]
                        receipt = hotpot_panel(args.dataset, args.out, serving, count=args.count,
                                              external=panel["excluded_ids"], panel_ids=schedule, protected_panel=panel)
                        result = {key: receipt[key] for key in ("offered", "metrics")}
                    elif args.command == "musique":
                        require(not args.candidate_order or args.retained_train,
                                "experimental candidate ordering requires audited train evidence")
                        retained = retained_train(args.retained_train) if args.retained_train else None
                        result = musique_panel(args.dataset_root, args.out, serving, count=args.count,
                                               development_rows=retained, candidate_order=args.candidate_order, locked_ids=schedule,
                                               use_journal=(args.development_use_journal or args.out / "development-use")
                                               if retained is not None else None,
                                               protected_scope=inference_scope(args, transfer_binding, MUSIQUE_PANEL) if transfer_binding else None)
                    elif args.command == "correction":
                        receipt = correction_panel(args.prepared, args.out, serving, count=args.count,
                                                   reviewed_natural=reviewed_correction)
                        result = {key: receipt[key] for key in ("cases", "natural_cases", "totals")}
                    else:
                        registration = read_json(args.registration.read_bytes())
                        require(registration["status"] == "frozen", "serving requires a frozen campaign registration")
                        require_pins(registration["model"], worker.provenance, "model differs from the frozen campaign")
                        if args.command == "primary":
                            result = run_primary(args.prepared, registration, args.out, serving)
                        elif args.command == "paired-study":
                            result = run_study(read_json(args.public.read_bytes()), registration, args.out, serving, paired_session,
                                               split=getattr(args, "split_execution", None))
                        elif args.command == "versionqa":
                            receipt = versionqa_panel(args.dataset, args.out, serving, registration, legal=args.legal,
                                                      annotations=args.annotations, count=args.count,
                                                      versionrag_results=args.versionrag_results,
                                                      public_schedule=schedule)
                            result = {key: receipt[key] for key in ("domain", "queries", "strict_labeled")}
                        elif args.command == "history":
                            exposure = read_json(args.exposure.read_bytes()) if args.exposure else []
                            receipt = history_panel(args.dataset, args.out, serving, registration, count=args.count,
                                                    upstream=exposure, annotations=args.annotations, oracle=args.oracle,
                                                    public_schedule=schedule)
                            result = {"histories": receipt["histories"]}
                        elif args.command == "natural":
                            result = natural_panel(args.public, args.truth, registration, args.out, serving,
                                                   source_manifest=args.source_manifest,
                                                   review_manifest=args.public.parent / REVIEW_MANIFEST)
        if args.command in {"hotpot", "versionqa", "history"}:
            seal(args.out, "exposure.json", transfer_exposure_receipt(args, transfer_binding))
    except TimeoutError as exc:
        parser.exit(124, f"{args.command} timed out: {exc}\n")
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        parser.exit(1, f"{args.command} failed: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    finally:
        record_stage_resources(controller_cpu_ns=process_time_ns())
