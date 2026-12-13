"""Dispatch explicitly selected campaign operations through the protected CLI."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys

from ..wire import digest, encode, read_json, require
from .__main__ import (authorize_protected, freeze_registered_inputs, inference_scope, parse_operation, protected_operation_binding,
                       protected_transfer, transfer_exposure_receipt)
from . import named_custody
from .data import file_hash, write_json
from .local_preflight import native_probe, require_storage, storage_probe, storage_volumes
from .paired_inventory import durable_json
from .quick_process import NS, PARENT_STOP, owned_work_stop, parent_deadline, run_owned, whole_unit_admission
from .research_assurance import PIN


APPROVAL = {"study_attestation", "study_attestation_sha256"}
ANCHOR = "execution_anchor"
WORKER = {"worker_python", "models", "library", "device"}
EXPOSURE = {"exposure_registry", "development_use_journal"}
WIKI = EXPOSURE | {"prepared", "reservation_data"}


@dataclass(frozen=True)
class Operation:
    phase: str
    command: str
    options: set
    fixed: tuple = ()
    confirmation: bool = False


OPERATIONS = {
    "protected-calibration": Operation("C", "calibrate", WORKER | WIKI),
    **{card: Operation("E", "secondary", WORKER | WIKI | {"registration", "alternate_models"}, (f"--card={card}",))
       for card in ("B09", "B10", "B11")},
    **{f"B04-{corpus}": Operation("F", "beir", WORKER | EXPOSURE | {"dataset", "matched", "live_stride", "timing_profile"},
                                (f"--name={corpus}",)) for corpus in ("scifact", "nfcorpus", "fiqa")},
    "B05": Operation("F", "hotpot", WORKER | EXPOSURE | {"dataset", "count", "exposure", "registration"}),
    "B05-MuSiQue": Operation("F", "musique", WORKER | EXPOSURE | {"dataset_root", "count", "candidate_order"}),
    **{f"B08a-{domain}": Operation("F", "versionqa", WORKER | EXPOSURE |
                                    {"dataset", "annotations", "transfer_schedule", "versionrag_results", "count", "registration"},
                                   flags) for domain, flags in (("Software", ()), ("Legal", ("--legal",)))},
    "B08b": Operation("F", "history", WORKER | EXPOSURE |
                     {"dataset", "oracle", "exposure", "annotations", "transfer_schedule", "count", "registration"}),
    "B12": Operation("F", "natural", WORKER |
                    {"public", "truth", "registration", "source_manifest", "natural_review_manifest_sha256"}),
    "historical-freeze": Operation("G", "freeze", WIKI |
                                  {"pilot", "calibration", "race_gate", "study", "approved_by", "count", "design_effect",
                                   "alternate_models", "natural_public", "natural_truth", "natural_review_manifest_sha256"},
                                  confirmation=True),
    "historical-primary": Operation("G", "primary", WORKER | WIKI | {"registration"}, confirmation=True),
}
OFFLINE_REPLAY = {"protected-calibration", "B04-scifact", "B04-nfcorpus", "B04-fiqa",
                  "B05", "B05-MuSiQue", "B08a-Software", "B08a-Legal", "B08b", "B09", "B10", "B11", "B12",
                  "historical-freeze", "historical-primary"}


def bindings(value, base):
    require(type(value) is dict and value.keys() <= OPERATIONS.keys(), "unknown final campaign operation")
    configured = {}
    for name, options in value.items():
        spec = OPERATIONS[name]
        require(type(options) is dict and options.keys() <= spec.options | APPROVAL | {ANCHOR}
                and all(type(item) in {str, int, float} and str(item).strip() for item in options.values())
                and (ANCHOR not in options or type(options[ANCHOR]) is str),
                f"invalid options for final campaign operation {name}")
        configured[name] = (base, options)
    return configured


def command(name, spec, binding, out):
    base, options = binding
    options = {key: value for key, value in options.items() if key != ANCHOR}

    def argv(params):
        return [spec.command, *spec.fixed, "--out", str(out),
                *[f"--{key.replace('_', '-')}={value}" for key, value in sorted(params.items())]]

    try:
        _, parsed = parse_operation(argv(options))
    except SystemExit as error:
        raise ValueError(f"{name} options do not satisfy the protected CLI") from error
    resolved = {key: (base / value).resolve() if isinstance(getattr(parsed, key), Path) else value
                for key, value in options.items()}
    arguments = argv(resolved)
    _, parsed = parse_operation(arguments)
    return [sys.executable, "-B", "-m", "prima_act.benchmarks", *arguments], parsed


def operation_command(phase, name, binding, out):
    spec = OPERATIONS[name]
    require(spec.phase == phase, f"{name} belongs to phase {spec.phase}")
    target = out / "evidence"
    if spec.command == "freeze":
        target /= "registration.json"
    return command(name, spec, binding, target)


def operation_anchor(binding, out):
    base, options = binding
    if anchor := options.get(ANCHOR):
        return named_custody.anchor_path(base / anchor, out)


def execution_terms(phase, name, seconds, identity, *, anchor=None):
    require(identity is not None and type(seconds) is int and seconds > 1,
            "campaign approval needs a clean target host and a positive wall cap")
    terms = dict(phase=phase, operation=name, wall_seconds=seconds, host_sha256=identity["host_sha256"],
                 controller_sha256=identity["controller_sha256"])
    if anchor is not None:
        terms["custody_path_sha256"] = named_custody.path_pin(anchor)
    return terms


def request(root, phase, name, binding, out, seconds, identity):
    _, parsed = operation_command(phase, name, binding, out)
    terms = execution_terms(phase, name, seconds, identity, anchor=operation_anchor(binding, out))
    action = protected_operation_binding(parsed, root)
    return dict(schema=1, status="pending independent approval", source_revision=identity["revision"],
                phase=phase, operation=name,
                operations={parsed.command: dict(action, campaign_execution=terms)})


def preflight(phase, name, binding, out, identity=None):
    spec = OPERATIONS[name]
    argv, parsed = operation_command(phase, name, binding, out)
    try:
        authorization = authorize_protected(parsed)
        require(authorization is not None, "final campaign operation must pass protected admission")
        protected_transfer(parsed, authorization)
    except subprocess.SubprocessError as error:
        raise ValueError("final campaign needs the clean, approved source revision") from error
    approved, _ = authorization
    require(not spec.confirmation or approved["mode"] == "confirmation",
            "historical confirmation requires its separately approved confirmation protocol")
    allowance = approved["plan"]["operations"][spec.command].get("campaign_execution")
    anchor = operation_anchor(binding, out)
    require(type(allowance) is dict and identity is not None and identity["revision"] == approved["source_revision"]
            and allowance == execution_terms(phase, name, allowance.get("wall_seconds"), identity, anchor=anchor),
            "approved plan must bind the exact campaign phase, operation, host and wall cap")
    custody = {"custody_path_sha256": allowance["custody_path_sha256"]} if anchor is not None else {}
    return dict(schema=1, phase=phase, operation=name, argv=argv, wall_seconds=allowance["wall_seconds"],
                source_revision=approved["source_revision"], attestation_sha256=parsed.study_attestation_sha256,
                scope=approved["scope"], purpose=approved["mode"], **custody)


def inventory(out):
    require(not out.is_symlink() and not out.is_junction(), "linked final campaign evidence directory")
    result = {}
    for path in sorted(out.rglob("*")):
        require(not path.is_symlink() and not path.is_junction(), "linked output in final campaign evidence")
        if path.is_file():
            result[path.relative_to(out).as_posix()] = file_hash(path)
    return result


def diagnostic_inventory(out):
    paths = [out / "operation.log", out / "stage-resources.jsonl", *out.glob("evidence.*.worker.log")]
    require(all(not path.is_symlink() and not path.is_junction() for path in paths), "linked operation diagnostics")
    return {path.name: file_hash(path) for path in paths if path.is_file()}


def named_allowance(seconds):
    cap = seconds * NS
    reserve = min(600 * NS, max(NS, cap // 10))
    dispatch = min(15 * NS, max(2 * NS, cap // 10), (cap - reserve) // 2)
    return reserve, cap - reserve - dispatch


def named_admission(operation, approved_seconds, requested_seconds, *, entered_ns, now_ns, stop_ns,
                    before_preflight=False):
    require(type(approved_seconds) is int and type(requested_seconds) is int and
            1 < requested_seconds <= approved_seconds, "requested time exceeds the independently approved wall cap")
    reserve, _ = named_allowance(requested_seconds)
    approved_reserve, work = named_allowance(approved_seconds)
    preflight = approved_seconds * NS - approved_reserve - work if before_preflight else 0
    return whole_unit_admission(operation, now_ns=now_ns, authorized_stop_ns=entered_ns + requested_seconds * NS,
                                effective_stop_ns=stop_ns, components_ns=dict(
                                    remaining_preflight=preflight, bundled_startup_capture_cleanup=work,
                                    audit_and_seal=reserve))


def run(entered, root, out, plan, seconds, *, clock, launch=run_owned, anchor=None, deadline=None, minimum_free=None,
        resource_estimate=None):
    from .split_progress import publish

    require(1 < seconds <= plan["wall_seconds"], "requested time exceeds the independently approved wall cap")
    end = parent_deadline(entered + seconds * NS)
    deadline = min(end, deadline) if deadline is not None else end
    reserve, _ = named_allowance(seconds)
    require(not out.exists(), "named operation requires a new run directory")
    require((anchor is not None) == ("custody_path_sha256" in plan), "named execution custody differs from the approved plan")
    locations = []
    if resource_estimate is not None:
        if resource_estimate["reason_code"] != "priced":
            print(json.dumps(resource_estimate | dict(state="deferred-before-reservation", worker_dispatched=False,
                                                       reservation_created=False)), file=sys.stderr)
            return 3
        locations = [(role, Path(target), size) for role, target, size in resource_estimate["required_incremental_bytes"]]
    library = next((str(item).partition("=")[2] for item in plan["argv"] if str(item).startswith("--library=")), None)
    if library is not None:
        native_probe(library, root)
    def check_storage(probe=False):
        if locations:
            require_storage(storage_volumes(locations, output_floor=minimum_free or 0, probe=probe))
        elif probe:
            storage_probe(out, minimum_free)
            if anchor is not None:
                storage_probe(anchor)

    try:
        check_storage(probe=True)
    except (OSError, ValueError) as failure:
        print(json.dumps(dict(work_id=plan["operation"], reason_code="storage_unavailable", reason=str(failure),
                              state="deferred-before-reservation", worker_dispatched=False, reservation_created=False)),
              file=sys.stderr)
        return 3
    admission = named_admission(plan["operation"], plan["wall_seconds"], seconds, entered_ns=entered,
                                now_ns=clock(), stop_ns=parent_deadline(deadline))
    if not admission["admitted"]:
        print(json.dumps(admission | dict(state="deferred-before-reservation", worker_dispatched=False,
                                          reservation_created=False)), file=sys.stderr)
        return 3
    start, terminal, reserved = named_custody.reserve(out, plan, seconds, anchor) if anchor is not None else (None, None, None)
    out.mkdir(parents=True)
    if plan["operation"] == "historical-freeze":
        (out / "evidence").mkdir()
    write_json(out / "plan.json", plan)
    status = out / "status.json"
    record = dict(schema=1, plan_sha256=file_hash(out / "plan.json"), phase=plan["phase"],
                  operation=plan["operation"], budget_seconds=seconds)
    if reserved is not None:
        durable_json(out / named_custody.START, reserved)
        record["custody_start_sha256"] = file_hash(out / named_custody.START)
    durable_json(status, dict(record, state="running"))
    stop = parent_deadline(deadline) - reserve
    usage = {}
    error = None
    env = os.environ | {"PRIMA_STAGE_RESOURCES": str(out / "stage-resources.jsonl"),
                        PARENT_STOP: str(owned_work_stop(stop, clock()))}
    if start is not None:
        env["PRIMA_OPERATION_RESERVATION"] = str(start)
    dispatched = False
    try:
        check_storage()
        admission = named_admission(plan["operation"], plan["wall_seconds"], seconds, entered_ns=entered,
                                    now_ns=clock(), stop_ns=stop + reserve)
        if (out / "stop.request").is_file():
            code = 124
        elif not admission["admitted"]:
            code = 3
        else:
            dispatched = True
            publish("capturing")
            code = launch(plan["argv"], stop, out / "operation.log", clock=clock, cwd=root, usage=usage, env=env,
                          cancelled=(out / "stop.request").is_file)
    except (OSError, ValueError) as failure:
        code, error = None, str(failure)
    cleaned = not dispatched or usage.get("remaining_job_processes") == 0
    result = (1 if error is not None or not cleaned else
              124 if code in (None, 124) or clock() >= deadline else 3 if code == 3 and not dispatched
              else 1 if code != 0 else 0)
    state = {0: "measured-awaiting-independent-audit", 1: "failed", 3: "deferred-before-dispatch", 124: "interrupted"}[result]
    if result == 0 and plan["operation"] == "historical-freeze":
        state = "frozen-awaiting-independent-audit"
    files = diagnostics = None
    if cleaned:
        try:
            publish("audit")
            files = inventory(out / "evidence") if dispatched else {}
            diagnostics = diagnostic_inventory(out)
            if result == 0 and not files:
                state, result = "failed", 1
        except (OSError, ValueError) as failure:
            state, result, error = "failed", 1, str(failure)
    if result == 0 and clock() >= deadline:
        state, result, error = "interrupted", 124, "evidence inventory reached the effective wall deadline"
    diagnostic = {"error": error} if error is not None else {}
    if not dispatched:
        diagnostic.update(admission=admission, worker_dispatched=False, reservation_created=reserved is not None)
    durable_json(status, dict(record, state=state, elapsed_ns=clock() - entered, resources=usage,
                             process_exit=code, exit_code=result, evidence=files,
                             diagnostics=diagnostics, **diagnostic))
    if terminal is not None:
        named_custody.close(out, terminal, record["custody_start_sha256"])
    return 124 if clock() >= deadline else result


def operation_watchdog(out, receipt, status_pin):
    directory = out.with_name(out.name + ".watchdog")
    require(not directory.is_symlink() and not directory.is_junction(), "linked final operation watchdog directory")
    matched = []
    for path in directory.glob("*.json"):
        require(not path.is_symlink() and not path.is_junction(), "linked final operation watchdog receipt")
        observed = read_json(path.read_bytes())
        if (observed.get("status_sha256") == status_pin and observed["state"] == "exited"
                and observed["exit_code"] == receipt["exit_code"] and observed["budget_seconds"] == receipt["budget_seconds"]
                and receipt["elapsed_ns"] <= observed["elapsed_ns"] <= receipt["budget_seconds"] * NS
                and observed["process_tree"]["remaining_job_processes"] == 0):
            matched.append(path)
    require(len(matched) == 1, "final operation lacks a matching terminal watchdog receipt")
    return matched[0]


def verify(out, phase, trusted=None, *, require_watchdog=False):
    raw = (out / "status.json").read_bytes()
    receipt = read_json(raw)
    require(trusted is None or digest(raw) == trusted, "final operation status differs from its trusted digest")
    plan_path = out / "plan.json"
    plan = read_json(plan_path.read_bytes())
    require(receipt["phase"] == phase == plan["phase"] and receipt["operation"] == plan["operation"]
            and receipt["plan_sha256"] == file_hash(plan_path) and receipt["state"] != "running"
            and receipt["resources"].get("remaining_job_processes") == 0
            and 0 <= receipt["elapsed_ns"] <= receipt["budget_seconds"] * NS <= plan["wall_seconds"] * NS
            and receipt["evidence"] == inventory(out / "evidence"), "final operation inventory or wall accounting changed")
    if "diagnostics" in receipt:
        require(receipt["diagnostics"] == diagnostic_inventory(out), "final operation log or resource evidence changed")
    if "custody_path_sha256" in plan:
        named_custody.verify(out, plan, receipt, digest(raw))
    if require_watchdog:
        operation_watchdog(out, receipt, digest(raw))
    return receipt


def reproduce_calibration(out, args, exposure):
    from .registration import calibration_report, wiki_exposure_commitment

    plan = read_json((out / "plan.json").read_bytes())
    require(plan["data"] == {name: file_hash(args.prepared / name)
                             for name in ("calibration.public.json", "corpus.public.json")}
            and plan["wiki_exposure"] == wiki_exposure_commitment(exposure)
            and plan["model"]["manifest_sha256"] == file_hash(args.models) and plan["model"]["device"] == args.device,
            "calibration capture differs from the approved source, model or exposure")
    return calibration_report(out)


def reproduce_musique(out, args, exposure, locked, *, complete=True):
    from zipfile import ZipFile

    from .datasets import MUSIQUE_SCORER, checksum
    from .musique import MUSIQUE_PANEL, musique_prefix, musique_report, official_metrics, paired_musique, public_musique

    scope = inference_scope(args, exposure, MUSIQUE_PANEL)
    if complete:
        receipt = read_json((out / "receipt.json").read_bytes())
        require(receipt["protected_scope"] == scope and receipt["groups"] == args.count
                and file_hash(out / "inference.json") == receipt["inference_sha256"],
                "MuSiQue capture differs from the approved cohort or protected scope")
    approved = set(locked)
    archive_path = args.dataset_root / "musique/release.zip"
    require(len(locked) == len(approved) == args.count and file_hash(archive_path) == scope["source_sha256"],
            "MuSiQue group count or release differs from the approved cohort")
    with ZipFile(archive_path) as archive, archive.open("data/musique_full_v1.0_dev.jsonl") as stream:
        rows = (read_json(line) for line in stream if line.strip())
        rows = (row for row in rows if row["id"] in approved)
        original = paired_musique(rows if complete else map(public_musique, rows), args.count, public=not complete)
    require({row["id"] for row in original} == approved, "MuSiQue retained group count differs from the approved cohort")
    if not complete:
        return dict(status="partial/audited", **musique_prefix(out, original, scope))

    scorer = args.dataset_root / "musique/scorer"
    require(all(checksum(scorer / name, "git_blob") == pin for name, pin in MUSIQUE_SCORER.items()),
            "MuSiQue evaluator differs from the pinned upstream code")
    gold = out / "gold-subset.jsonl"
    require(original == [read_json(line) for line in gold.read_bytes().splitlines()],
            "MuSiQue retained gold differs from the pinned release cohort")
    result = musique_report(out)
    require(official_metrics(scorer, out / "predictions.jsonl", gold) == receipt["metrics"],
            "MuSiQue official scoring differs from the retained result")
    return dict(status="complete/audited", **result)


def reproduce_transfer(out, args, exposure, schedule, scratch, *, complete=True):
    from tempfile import TemporaryDirectory

    from .transfer import history_panel, scoped_transfer_pairs, versionqa_panel

    receipt = out / "exposure.json"
    if complete or receipt.is_file():
        require(read_json(receipt.read_bytes()) == transfer_exposure_receipt(args, exposure),
                "transfer evidence differs from the authenticated exposure receipt")
    settings = read_json(args.registration.read_bytes())

    def panel(destination, *, partial=False):
        options = dict(count=args.count, annotations=args.annotations, public_schedule=schedule, replay=out, partial=partial)
        if args.command == "versionqa":
            return versionqa_panel(args.dataset, destination, None, settings, legal=args.legal,
                                   versionrag_results=args.versionrag_results, **options)
        upstream = read_json(args.exposure.read_bytes()) if args.exposure else []
        return history_panel(args.dataset, destination, None, settings, upstream=upstream, oracle=args.oracle, **options)

    if not complete:
        return dict(status="partial/audited", **panel(None, partial=True))
    expected = inventory(out)
    expected.pop("exposure.json")
    with TemporaryDirectory(prefix="prima-transfer-audit-", dir=scratch) as folder:
        replay = Path(folder) / "evidence"
        result = panel(replay)
        require(inventory(replay) == expected, "offline transfer outputs differ from the sealed measurement")
    return dict(status="complete/audited", cases=len(schedule), cells=len(result["rows"]),
                strict_offers=result["strict_offers"], pairs=list(scoped_transfer_pairs(result["rows"])),
                inference_sha256=result["inference_sha256"])


def reproduce_beir(out, args, exposure, locked, scratch, *, complete=True):
    from tempfile import TemporaryDirectory

    from .beir_audit import audit_capture_prefix, audit_rankings
    from .components import beir_inputs, score_beir_capture, verify_beir_capture

    scope = inference_scope(args, exposure, f"BEIR {args.name}")
    records, queries, qrels = beir_inputs(args.dataset, args.name, defer_qrels=True, selected_ids=locked,
                                         expected_sha256=scope["source_sha256"])
    if not complete:
        prefix = audit_capture_prefix(out, records, queries, profile=args.timing_profile, stride=args.live_stride)
        seal = out / "inference.json"
        if seal.is_file():
            capture = read_json(seal.read_bytes())
            require(capture == dict(schema=1, profile=args.timing_profile, matched=args.matched, live_stride=args.live_stride,
                                    offered=sorted(queries), cached_sha256=prefix["cached_sha256"],
                                    ranking_sha256=prefix["capture_sha256"], protected_scope=scope)
                    and prefix["retained_projected"] == len(queries), "interrupted BEIR inference seal differs from its capture")
        return dict(status="partial/audited", corpus=args.name, inference_sha256=file_hash(seal) if seal.is_file() else None,
                    **prefix)
    receipt = read_json((out / "receipt.json").read_bytes())
    capture = verify_beir_capture(out, receipt)
    require(capture is not None and capture["protected_scope"] == scope and capture["offered"] == sorted(locked)
            and (capture["matched"], capture["live_stride"], capture["profile"])
            == (args.matched, args.live_stride, args.timing_profile), "BEIR capture differs from the approved cohort or controls")
    if args.live_stride:
        audit_rankings(out, receipt, queries)
    with TemporaryDirectory(prefix="prima-beir-audit-", dir=scratch) as folder:
        replay = Path(folder)
        result = score_beir_capture(records, queries, qrels, out, replay, receipt, check_rankings=True)
        require(encode(result) == encode(receipt), "offline BEIR scores or timing ledger differ from the sealed measurement")
        for path in replay.glob("*.trec"):
            require(path.read_text(encoding="utf-8") == (out / path.name).read_text(encoding="utf-8"),
                    "offline BEIR rankings differ from the sealed measurement")
    return dict(status="complete/audited", corpus=args.name, offered=result["queries"], metrics=result["fixtures"],
                inference_sha256=result["inference_sha256"])


def reproduce_hotpot(out, args, exposure, locked, *, complete=True):
    from .components import hotpot_cohort
    from .report import hotpot_prefix, hotpot_report

    receipt = out / "exposure.json"
    if complete or receipt.is_file():
        require(read_json(receipt.read_bytes()) == transfer_exposure_receipt(args, exposure),
                "Hotpot evidence differs from the authenticated exposure receipt")
    panel = exposure["panels"]["HotpotQA"]
    cohort = hotpot_cohort(args.dataset.read_bytes(), count=args.count, external=panel["excluded_ids"], panel_ids=locked,
                           protected_panel=panel)
    if not complete:
        return dict(status="partial/audited", **hotpot_prefix(out, cohort))
    result = hotpot_report(out, approved_cohort=cohort)
    return dict(status="complete/audited", offered=args.count, cells=len(result["evidence"]),
                arms=result["evidence_arms"], comparisons=result["evidence_comparisons"])


def reproduce_natural(out, args, *, complete):
    from .cells import score_cell
    from .natural import attribution_pin, natural_grid, natural_label, natural_tables
    from .report import scored_receipt

    frozen = read_json(args.registration.read_bytes())
    public = args.public.read_bytes()
    require(frozen["natural"]["public_sha256"] == digest(public)
            and (out / "source-public.json").read_bytes() == public
            and (out / "source-registration.json").read_bytes() == encode(frozen),
            "natural capture does not use the approved public trace and registration")
    require(file_hash(out / "source-review.json") == frozen["natural_review_sha256"] == args.natural_review_manifest_sha256,
            "natural review import differs from the frozen digest")
    dataset = read_json(public)
    if pin := attribution_pin(dataset):
        require(file_hash(out / "source-manifest.json") == pin, "natural attribution differs from the approved public trace")
    grid, records = natural_grid(dataset, None, frozen, digest(public))
    require((out / "grid.json").read_bytes() == encode(grid), "natural capture has a different approved offer grid")
    truth = args.truth.read_bytes()
    require(digest(truth) == frozen["natural"]["truth_sha256"], "natural truth differs from the frozen registration")
    labels = read_json(truth)
    natural_grid(dataset, labels, frozen, digest(public))
    label = natural_label(labels)
    if complete:
        require((out / "source-truth.json").read_bytes() == truth, "natural capture has different reviewed truth")
    verified, tracks = {}, {}
    for spec in grid:
        path = out / spec["key"]
        track = tracks.setdefault(spec["mode"], dict(planned_offers=0, audited_offers=0, strict_successes=0))
        track["planned_offers"] += len(spec["demands"])
        seal_path = path / "sealed.json"
        if not seal_path.is_file() and not complete:
            continue
        require((path / "inputs.json").read_bytes() == encode(spec), "natural cell input differs from the frozen grid")
        score = (read_json((path / "score.json").read_bytes()) if complete else
                 score_cell(path, records[spec["block"]], label, persist=False))
        verified[spec["key"]] = (spec, score, file_hash(seal_path))
        track["audited_offers"] += score["offered"]
        track["strict_successes"] += score["successes"]
    result = dict(status="complete/audited" if complete else "partial/audited", cells=len(verified),
                  grid_sha256=file_hash(out / "grid.json"), tracks=tracks)
    if complete:
        rows, comparisons = natural_tables(out, scored_receipt(out / "receipt.json", verified), verified, frozen)
        result.update(arms=rows, comparisons=comparisons)
    return result


def reproduce_secondary(out, args, *, complete):
    from .pilot import wiki_labels
    from .secondary import FACTORIAL_ANALYSIS, alternate_factor, reference_prompts, secondary_factorial, secondary_grid, secondary_score
    from .terminal_audit import partial_terminal_rows

    settings = read_json(args.registration.read_bytes())
    grid_path = out / "grid.json"
    captured = read_json(grid_path.read_bytes())
    alternate = role = None
    if args.alternate_models:
        alternate = next((row["model"] for row in captured if row["worker"] == "alternate"), None)
        role = alternate_factor(read_json(args.models.read_bytes()), read_json(args.alternate_models.read_bytes()))
        require(alternate and alternate["manifest_sha256"] == file_hash(args.alternate_models)
                and alternate["worker_sha256"] == settings["model"]["worker_sha256"]
                and alternate["device"] == settings["model"]["device"], "secondary alternate capture differs from the approved assets")
    grid, corpus = secondary_grid(args.card, args.prepared, settings, alternate_model=alternate, alternate_role=role)
    require(encode(grid) == grid_path.read_bytes(), "secondary grid differs from the approved schedule or model")
    truth = args.prepared / "final.truth.json"
    require(file_hash(truth) == settings["data"][truth.name], "secondary truth differs from the frozen schedule")
    labels = wiki_labels(truth)
    planned, audited = defaultdict(Counter), []
    factorial = []
    for spec in grid:
        path = out / spec["key"]
        inputs = path / "inputs.json"
        if complete or inputs.is_file():
            require(inputs.read_bytes() == encode(spec), "secondary cell inputs differ from the approved grid")
        arm = planned[spec["arm_name"]]
        arm["planned_offers"] += len(spec["demands"])
        if complete or (path / "sealed.json").is_file():
            cell = secondary_score(path, spec, corpus, labels, persist=False)
            audited.append(cell)
            arm["audited_offers"] += cell["offered"]
            if args.card == "B10":
                factorial.append(cell)
        else:
            terminals = partial_terminal_rows(path, spec)
            arm["unsealed_terminals"] += len(terminals)
            if args.card == "B10":
                rows = [dict(id=demand["id"], group=demand["group"], used=None,
                             success=False if demand["id"] in terminals and terminals[demand["id"]]["artifact"] is None else None)
                        for demand in spec["demands"]]
                factorial.append(dict(arm=spec["arm_name"], block=spec["block"], seed=spec["seed"], rows=rows))
    result = dict(status="complete/audited" if complete else "partial/audited", cells=len(audited), planned_cells=len(grid),
                  grid_sha256=file_hash(grid_path), arms={name: dict(counts) for name, counts in planned.items()})
    if args.card == "B10":
        effects, interaction = secondary_factorial(factorial, settings)
        result.update(factorial_analysis=FACTORIAL_ANALYSIS, toggle_effects=effects, retrieval_x_retry=interaction)
    if complete:
        receipt = read_json((out / "receipt.json").read_bytes())
        require(receipt["card"] == args.card and receipt["cells"] == audited, "secondary receipt differs from rebuilt scores and timing")
        if args.card == "B10":
            for key in ("factorial_analysis", "toggle_effects", "retrieval_x_retry"):
                require(encode(receipt[key]) == encode(result[key]), "secondary factorial contrast differs from the independently rebuilt grid")
        if role == "reader":
            tokenizer = receipt["tokenizer"]
            require(tokenizer["alternate_manifest_sha256"] == alternate["manifest_sha256"], "secondary tokenizer differs from the approved model")
            counts = {}
            for row, (reference, _) in zip(tokenizer["rows"], reference_prompts(out, audited), strict=True):
                tokens = row["alternate_tokens"]
                require(type(tokens) is int and tokens > 0 and row == reference | {"alternate_tokens": tokens}
                        and counts.setdefault(reference["prompt_sha256"], tokens) == tokens,
                        "secondary tokenizer evidence differs from the captured reference prompt")
            result["alternate_tokenizer"] = dict(retained_observations=len(tokenizer["rows"]), distinct_prompts=len(counts))
        else:
            require("tokenizer" not in receipt, "secondary receipt claims an unregistered tokenizer comparison")
    return result


def reproduce_historical_freeze(out, args, approval, exposure, scratch):
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(prefix="prima-confirmation-audit-", dir=scratch) as folder:
        output = Path(folder) / "registration.json"
        rebuilt = freeze_registered_inputs(args, approval, exposure, output=output)
        require((out / "registration.json").read_bytes() == output.read_bytes(),
                "historical confirmation registration differs from the approved inputs")
    return dict(status="frozen/audited", study=rebuilt["study"], registration_sha256=rebuilt["sha256"], power=rebuilt["power"])


def reproduce_historical_primary(out, args, *, complete):
    from .cells import primary_cell, primary_grid, score_cell
    from .pilot import wiki_labels
    from .report import primary_observations
    from .statistics import PRIMARY_ANALYSIS, paired_primary
    from .terminal_audit import partial_terminal_rows

    settings = read_json(args.registration.read_bytes())
    grid, corpus = primary_grid(args.prepared, settings)
    grid_path = out / "grid.json"
    require(grid_path.read_bytes() == encode(grid), "historical confirmation capture differs from the frozen grid")
    truth = args.prepared / "final.truth.json"
    require(file_hash(truth) == settings["data"][truth.name], "historical confirmation truth differs from the frozen inputs")
    labels = wiki_labels(truth)
    audited, verified, missing = [], {}, []
    for spec in grid:
        key = spec["key"]
        path = out / key
        inputs = path / "inputs.json"
        if complete or inputs.is_file():
            require(inputs.read_bytes() == encode(spec), "historical confirmation cell differs from the frozen grid")
        if complete or (path / "sealed.json").is_file():
            score = score_cell(path, corpus, labels, persist=False)
            cell = primary_cell(path, spec, score)
            verified[key] = (spec, score, cell["seal_sha256"])
            audited.append(cell)
        else:
            terminals = partial_terminal_rows(path, spec)
            rows = []
            for demand in spec["demands"]:
                failure = demand["id"] in terminals and terminals[demand["id"]]["artifact"] is None
                rows.append(dict(id=demand["id"], group=demand["group"], stratum=demand["stratum"], missing=not failure,
                                 success=False if failure else None, published=False, fresh=None, timely=None,
                                 reader_cuda_stream_ns=None))
            missing.append(dict(key=key, arm=spec["arm_name"], block=spec["block"], seed=spec["seed"], rows=rows))
    if complete:
        receipt = read_json((out / "receipt.json").read_bytes())
        require(encode(receipt) == encode(dict(status="complete/audited", cells=audited)),
                "historical confirmation receipt differs from the rebuilt scores")
    config = settings["primary"]
    support = config.get("decision_support", {})
    observations = primary_observations(out, audited, verified, measure_cuda=settings["model"]["device"] == "cuda")
    analysis = support.get("decision_rule", PRIMARY_ANALYSIS) if complete else PRIMARY_ANALYSIS
    statistics = paired_primary(observations + missing, draws=config.get("bootstrap_draws", 10_000),
                                seed=config.get("bootstrap_seed", 20261201), mixture=config.get("mixture"),
                                point_gain=config.get("point_gain", 0.03), efficiency=config.get("efficiency"),
                                analysis=analysis, decision_support=support, claim_resolution=False)
    return dict(status="complete/audited" if complete else "partial/audited", cells=len(audited), planned_cells=len(grid),
                grid_sha256=file_hash(grid_path), analysis=analysis, statistics=statistics)


def replay_authority(out, phase, name, binding):
    require(name in OFFLINE_REPLAY, "offline replay needs a supported operation")
    _, parsed = operation_command(phase, name, binding, out)
    authorization = authorize_protected(parsed)
    require(authorization is not None, "offline replay requires the exact original protected approval")
    approved, _ = authorization
    exposure, locked = protected_transfer(parsed, authorization)
    return parsed, approved, exposure, locked


def verify_retained_scope(plan, phase, name, authority):
    parsed, approved, _, _ = authority
    spec = OPERATIONS[name]
    allowance = approved["plan"]["operations"][spec.command].get("campaign_execution", {})
    require((plan["operation"], plan["phase"]) == (name, phase)
            and (not spec.confirmation or approved["mode"] == "confirmation")
            and plan["source_revision"] == approved["source_revision"] and plan["scope"] == approved["scope"]
            and plan["purpose"] == approved["mode"] and plan["attestation_sha256"] == parsed.study_attestation_sha256
            and plan.get("custody_path_sha256") == allowance.get("custody_path_sha256")
            and (allowance.get("phase"), allowance.get("operation"), allowance.get("wall_seconds"))
            == (phase, name, plan["wall_seconds"]), "retained run differs from the approved operation")


def retained_operation(out, phase, name, authority, trusted):
    require(trusted, "offline replay needs a trusted status digest")
    receipt = verify(out, phase, trusted, require_watchdog=True)
    plan = read_json((out / "plan.json").read_bytes())
    verify_retained_scope(plan, phase, name, authority)
    complete = "frozen-awaiting-independent-audit" if name == "historical-freeze" else "measured-awaiting-independent-audit"
    require(receipt["state"] == {0: complete, 1: "failed", 124: "interrupted"}.get(receipt["exit_code"]),
            "retained run differs from the terminal operation")
    return receipt, plan


def replay_retained(out, phase, name, authority, trusted, *, scratch=None):
    parsed, approved, exposure, locked = authority
    spec = OPERATIONS[name]
    receipt, plan = retained_operation(out, phase, name, authority, trusted)
    require(receipt["exit_code"] != 1 and (spec.command != "freeze" or receipt["exit_code"] == 0),
            "retained operation lacks a closed or interrupted inference capture")
    evidence = out / "evidence"
    if name == "protected-calibration":
        result = reproduce_calibration(evidence, parsed, exposure)
        if receipt["exit_code"] == 0:
            require(result["status"] == "complete/audited" and result["full_cohort"],
                    "complete protected calibration lacks its full audited cohort")
    elif spec.command == "natural":
        result = reproduce_natural(evidence, parsed, complete=receipt["exit_code"] == 0)
    elif spec.command == "secondary":
        result = reproduce_secondary(evidence, parsed, complete=receipt["exit_code"] == 0)
    elif spec.command == "freeze":
        result = reproduce_historical_freeze(evidence, parsed, approved, exposure, scratch)
    elif spec.command == "primary":
        result = reproduce_historical_primary(evidence, parsed, complete=receipt["exit_code"] == 0)
    elif spec.command == "beir":
        result = reproduce_beir(evidence, parsed, exposure, locked, scratch, complete=receipt["exit_code"] == 0)
    elif spec.command == "hotpot":
        result = reproduce_hotpot(evidence, parsed, exposure, locked, complete=receipt["exit_code"] == 0)
    elif spec.command == "musique":
        result = reproduce_musique(evidence, parsed, exposure, locked, complete=receipt["exit_code"] == 0)
    else:
        result = reproduce_transfer(evidence, parsed, exposure, locked, scratch, complete=receipt["exit_code"] == 0)
    inputs = approved["plan"]["operations"][spec.command]["inputs"]
    registration = file_hash(evidence / "registration.json") if spec.command == "freeze" else inputs.get("registration")
    return dict(schema=1, phase=phase, operation=name, source_revision=plan["source_revision"],
                study=approved["plan"]["id"], purpose=plan["purpose"], scope=plan["scope"], registration_sha256=registration,
                originating_state=receipt["state"],
                originating_status_sha256=trusted, attestation_sha256=plan["attestation_sha256"],
                mode="offline-score-replay", result=result)


def reproduce(out, phase, name, binding, trusted, *, scratch=None):
    require(trusted, "offline replay needs a trusted status digest")
    authority = replay_authority(out, phase, name, binding)
    return replay_retained(out, phase, name, authority, trusted, scratch=scratch)


def merge_replays(paths, pins):
    require(len(paths) == len(pins) >= 2 and len(set(pins)) == len(pins),
            "named campaign merge requires distinct replay reports and their independently retained digests")
    identity = registration = None
    operations, retained = {}, set()
    for path, pin in zip(paths, pins, strict=True):
        raw = path.read_bytes()
        require(digest(raw) == pin, "named replay differs from its trusted digest")
        row = read_json(raw)
        name = row["operation"]
        state = row["originating_state"]
        outcome = row["result"]["status"]
        require(type(row["schema"]) is int and row["schema"] == 1 and row["mode"] == "offline-score-replay"
                and name in OFFLINE_REPLAY and row["phase"] == OPERATIONS[name].phase
                and row["purpose"] in {"estimation", "confirmation"} and type(row["study"]) is str and row["study"]
                and (not OPERATIONS[name].confirmation or row["purpose"] == "confirmation")
                and type(row["source_revision"]) is str and row["source_revision"] and type(row["scope"]) is list and row["scope"]
                and all(PIN.fullmatch(row[key]) for key in ("originating_status_sha256", "attestation_sha256"))
                and (state == "measured-awaiting-independent-audit" and outcome == "complete/audited"
                     or state == "frozen-awaiting-independent-audit" and name == "historical-freeze" and outcome == "frozen/audited"
                     or state == "interrupted" and name != "historical-freeze"
                     and outcome in {"incomplete", "partial/audited", "complete/audited"}),
                "named campaign merge needs an audited operation with a valid originating state")
        observed = {key: row[key] for key in ("study", "purpose", "source_revision")}
        if identity is None:
            identity = observed
        require(observed == identity, "named replay reports differ in study, purpose or source revision")
        if key := row["registration_sha256"]:
            require(PIN.fullmatch(key) and registration in {None, key}, "named replay reports differ in frozen registration")
            registration = key
        status_pin = row["originating_status_sha256"]
        require(name not in operations and status_pin not in retained, "named replay reports overlap on an operation or originating run")
        retained.add(status_pin)
        operations[name] = dict(phase=row["phase"], scope=row["scope"], originating_state=state,
                                audit_status="partial/audited" if state == "interrupted" else outcome,
                                report_sha256=pin, originating_status_sha256=status_pin, attestation_sha256=row["attestation_sha256"])
    return dict(schema=1, status="named-replays-indexed", study=identity, registration_sha256=registration,
                operations=operations, unrepresented_operations=sorted(OFFLINE_REPLAY - operations.keys()))
