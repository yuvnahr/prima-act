"""Budgeted research work using development inputs and normal paid callbacks."""
import argparse
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from random import Random
import sys
from time import perf_counter, process_time_ns

from ..native import Native
from ..wire import digest, encode, require
from .__main__ import add_worker_arguments, serving_worker
from .cells import materialize_cell, primary_blocks, primary_specs, score_cell, seal, verify_cell
from .components import BEIR_PROFILES, audit_controlled_correction, correction_panel
from .correction_io import open_correction_import
from .data import file_hash, write_json
from .models import record_stage_resources
from .pilot import PUBLIC_OUTPUT_CAP, SEEDS, model_check, pilot, select_units, wiki_labels
from .pilot_audit import archive_pilot_inputs, archive_pilot_library, audit_pilot
from .quick_plan import SEED, V2
from .registration import calibration
from .replay import NS
from .report import read
from .secondary import FACTORIAL_ANALYSIS, alternate_factor, cell_corpus, cell_labels, experiment_specs, factorial_contrasts, load_metrics
from .serve import ARMS, LIMITS, Serving


PURPOSE = "development_only"


def public_timing(draft, delivery):
    """Fix one development schedule before comparing arms. Never tune it on scored comparisons."""
    require(delivery["passed"] and delivery["reader_output_cap"] == PUBLIC_OUTPUT_CAP and
            all(delivery["successes"][name] > 0 for name in ("fixed32", "independent")),
            "missing successful public delivery check")
    require(draft["results"][draft["selected_fixed"]]["successful"] > 0, "zero pilot successes")
    reference = max(NS, draft["primary_deadline_ns"], draft["warm_offer_interval_ns"], delivery["p90_ns"])
    return 2 * reference, min(draft["service_rate"], NS / reference)


@dataclass(frozen=True)
class DevelopmentDesign:
    fixed: str
    deadline_ns: int
    rate: float
    model: dict
    development_sha256: str | None
    pilot_provenance: dict | None = None

    def settings(self):
        value = dict(purpose=PURPOSE, primary=dict(fixed=self.fixed, deadline_ns=self.deadline_ns,
                                                  rate=0.7 * self.rate), caps=LIMITS, model=self.model,
                    reference_rate=self.rate, development_sha256=self.development_sha256, seeds=[SEED])
        if self.pilot_provenance is not None:
            value["pilot_provenance"] = self.pilot_provenance
        return value


def prepare_development(prepared, out, *, v2=False):
    """Read only allowlisted development files and retain genuine development records."""
    census = read(prepared / "census.json")
    names = ("development.public.json", "development.truth.json")
    pins = {name: file_hash(prepared / name) for name in names}
    require(all(census["hashes"][name] == sha for name, sha in pins.items()),
            "prepared development file differs from its census")
    public, truth = (read(prepared / name) for name in names)
    units = select_units(public, len(public["units"]), seed=SEED)
    require(len(units) >= 100 and len({row["id"] for row in units}) == len(units),
            "need 100 genuine distinct WikiFactDiff development lineages")
    by_id = {row["id"]: row for row in truth["units"]}
    require(len(by_id) == len(truth["units"]) and all(unit["id"] in by_id for unit in units),
            "development truth disagrees with public identities")
    first = len(units) // 4
    second = first * 2
    partitions = {"baseline": units[:first], "diagnostic": units[first:second], "comparison": units[second:]}
    if v2:
        by_group = {}
        for unit in public["units"]:
            by_group.setdefault(unit["group"], []).append(unit)
        partitions = {name: [unit for chosen in selected for unit in sorted(
            by_group[chosen["group"]], key=lambda row: (row["id"] != chosen["id"], row["id"]))]
            for name, selected in partitions.items()}
    records = sorted((unit["initial"] for selected in partitions.values() for unit in selected),
                     key=lambda row: row["source_id"])
    require(len(records) == len({row["source_id"] for row in records}), "duplicate development source")
    out.mkdir()
    partition_hashes = {}
    for partition, selected in partitions.items():
        directory = out / partition
        directory.mkdir()
        files = {"corpus.public.json": records, "development.public.json": {"units": selected},
                 "development.truth.json": {"units": [by_id[unit["id"]] for unit in selected]}}
        for name, payload in files.items():
            write_json(directory / name, payload)
        write_json(directory / "census.json", dict(purpose=PURPOSE, hashes={name: file_hash(directory / name) for name in files}))
        if v2:
            partition_hashes[partition] = file_hash(directory / "census.json")
    result = dict(schema=2 if v2 else 1, kind="prima-act-development", purpose=PURPOSE, seed=SEED, source=pins,
                  visible_records=len(records), groups={name: [unit["group"] for unit in selected]
                                                      for name, selected in partitions.items()})
    if v2:
        result["groups"] = {name: list(dict.fromkeys(groups)) for name, groups in result["groups"].items()}
        result["partition_census_sha256"] = partition_hashes
    write_json(out / "manifest.json", result)
    return result


def prepare_expanded(prepared, out):
    """Use the two extra splits only. Retain the original development inputs for certificates."""
    census = read(prepared / "census.json")
    pins, groups, partition_pins = {}, {}, {}

    def checked(name):
        path = prepared / name
        require(file_hash(path) == census["hashes"][name], f"expanded input changed: {name}")
        pins[name] = census["hashes"][name]
        return read(path)

    exposure = checked("exposure.json")
    corpus = checked("corpus.public.json")
    for name, split, count in (("baseline", "development", 128), ("diagnostic", "extra_diagnostic", 512),
                               ("comparison", "extra_comparison", 1024)):
        public, truth = (checked(f"{split}.{suffix}.json") for suffix in ("public", "truth"))
        ids = [row["id"] for row in public["units"]]
        groups[name] = sorted({row["group"] for row in public["units"]})
        require(len(groups[name]) == count and len(set(ids)) == len(ids)
                and ids == [row["id"] for row in truth["units"]]
                and all(exposure[row["id"]]["split"] == split and exposure[row["id"]]["group"] == row["group"]
                        for row in public["units"]), f"invalid expanded {name} group assignment")
        directory = out / name
        directory.mkdir(parents=True)
        files = {"corpus.public.json": corpus, "development.public.json": public, "development.truth.json": truth}
        for filename, payload in files.items():
            write_json(directory / filename, payload)
        write_json(directory / "census.json", dict(purpose=PURPOSE, hashes={f: file_hash(directory / f) for f in files}))
        partition_pins[name] = file_hash(directory / "census.json")
    reserved = {row["group"] for row in exposure.values() if row["split"] in ("calibration", "final", "replication")}
    combined = set().union(*groups.values())
    require(len(combined) == 1664 and combined.isdisjoint(reserved), "expanded groups overlap another split")
    write_json(out / "manifest.json", dict(schema=2, kind="prima-act-development", purpose=PURPOSE,
               expanded_public=True, seed=SEED, source=pins, visible_records=len(corpus), groups=groups,
               partition_census_sha256=partition_pins))


def verify_partition(development, partition, *, public_only=False):
    manifest = read(development / "manifest.json")
    require(manifest["kind"] == "prima-act-development" and manifest["purpose"] == PURPOSE
            and manifest["schema"] in (1, 2) and manifest["seed"] == SEED, "wrong development manifest")
    root = development / partition
    census = read(root / "census.json")
    names = {"corpus.public.json", "development.public.json", "development.truth.json"}
    require(census["purpose"] == PURPOSE and census["hashes"].keys() == names
            and all(file_hash(root / name) == pin for name, pin in census["hashes"].items()
                    if not public_only or not name.endswith("truth.json")),
            "archived development partition differs from its pins")
    if manifest["schema"] == 2:
        groups = manifest["groups"]
        require(groups.keys() == {"baseline", "diagnostic", "comparison"}
                and len(set().union(*map(set, groups.values()))) == sum(map(len, groups.values()))
                and manifest["partition_census_sha256"][partition] == file_hash(root / "census.json")
                and set(groups[partition]) == {row["group"] for row in read(root / "development.public.json")["units"]},
                "development v2 partition or group binding differs")
    return root


def matched_specs(card, units, design, index, size):
    settings = design.settings()
    stop = (index + 1) * size
    require(stop <= len(units), "development block exceeds its distinct lineage partition")
    selected = units[index * size:stop]
    if card == "B07":
        arms = ["B", "C"]
        if index >= 2 and index % 2 == 0:
            arms += ["A", "D"]
            if design.fixed != "full100":
                arms.append("Full100")
        block, = primary_blocks(selected, design.deadline_ns, 0.7 * design.rate,
                                count=size, block_size=size, seed=SEED + index)
        origin = min(row["arrival"] for row in block["demands"] + block["events"])
        for demand in block["demands"]:
            demand["deadline"] -= origin
            demand["arrival"] -= origin
        for event in block["events"]:
            event["arrival"] -= origin
        if index % 2:
            arms[:2] = reversed(arms[:2])
        return [
            dict(key=f"{index:03d}-{arm}", arm_name=arm, block=f"{index:03d}", seed=SEED + index,
                 arm=(ARMS[arm] | {"retrieval": design.fixed}) if arm == "B" else ARMS[arm],
                 demands=block["demands"], events=block["events"], caps=LIMITS, settings={}, worker="registered")
            for arm in arms
        ]
    settings["seeds"] = [SEED + index]
    specs = experiment_specs(card, selected, settings, size, alternate=card == "B11")
    if card == "B09":
        deadlines = (1, 0.5, 2)
        specs = [spec for spec in specs if spec["settings"]["deadline_multiple"] == deadlines[index % len(deadlines)]]
        specs.sort(key=lambda spec: (spec["settings"]["load_multiple"],
                                     (spec["arm_name"] == "B") == (index % 2 == 0)))
    if card == "B10" and size == 1:
        # Keep retry observable in the minimum factorial unit.
        for spec in specs:
            demand, = spec["demands"]
            demand["stratum"] = "in_flight"
            demand["deadline"] = design.deadline_ns
            demand["arrival"] = 0
            spec["events"] = [dict(id=f"edit:{demand['id']}", arrival=design.deadline_ns // 2, record=selected[0]["edit"])]
    return [dict(spec, block=f"{index:03d}-{spec['block']}") for spec in specs]


def expanded_specs(card, public, design, index, size, *, output_cap=48):
    settings = design.settings()
    settings["seeds"] = list(SEEDS)
    if card in ("B07", "Reuse"):
        require(0 <= index < 16 and size == 64, "expected sixteen 64-group primary shards")
        units = select_units(public, 1024)
        require(len(units) == 1024, "incomplete expanded comparison")
        config = dict(settings["primary"], count=1024, block_size=8)
        if card == "Reuse":
            from .certificate import configuration
            from .certificate_panel import CAPS
            from .paired_design import NINE_ARMS, orders
            from .paired_study import policy_arm
            blocks = primary_blocks(units, config["deadline_ns"], config["rate"], count=1024, block_size=8)
            arms = {key: policy_arm(depth, policy, 0) for key, (depth, policy) in NINE_ARMS.items()}
            return [dict(key=f"{block['id']}-{seed}-{name}", block=block["id"], seed=seed, arm_name=name,
                         arm=arms[name], demands=block["demands"], events=block["events"], caps=CAPS,
                         model=design.model, reader_output_cap=output_cap, certificate=configuration(arms[name], CAPS),
                         worker="registered", settings={"corpus_size": 128})
                    for seed in SEEDS for block, order in orders(blocks, seed)
                    if int(block["id"]) // 8 == index for name in order]
        return [dict(spec, worker="registered", settings={}) for spec in primary_specs(units, config, LIMITS)
                if int(spec["block"]) // 8 == index]
    require(card in ("B09", "B10", "B11") and 0 <= index < len(SEEDS) and size == 128, "invalid expanded secondary panel")
    settings["seeds"] = [SEEDS[index]]
    return experiment_specs(card, select_units(public, size, seed=29), settings, size, alternate=card == "B11")


def execute_grid(out, specs, corpus_for, labels_for, reference, *, start_alternate=None, previous_grid=None):
    if previous_grid:
        require((previous_grid / "grid.json").read_bytes() == encode(specs), "secondary retry has different grid inputs")
    seal(out, "grid.json", specs)
    captured = []
    for ordinal, spec in enumerate(specs, 1):
        if spec.get("development", {}).get("expanded_public"):
            print(f"Progress {ordinal}/{len(specs)} {spec['key']}", flush=True)
        path = out / spec["key"]
        records = corpus_for(spec)
        previous = previous_grid / spec["key"] if previous_grid else None
        if previous and (previous / "sealed.json").is_file():
            require((previous / "inputs.json").read_bytes() == encode(spec), "secondary prior seal input differs")
            verify_cell(previous, records)
            path = previous
        else:
            serving = reference if spec["worker"] == "registered" else start_alternate()
            materialize_cell(path, spec, records, serving)
        captured.append((spec, path))

    summaries = []
    for spec, path in captured:
        records = corpus_for(spec)
        score = score_cell(path, records, labels_for(spec))
        trace = read(path / "trace.json")
        summaries.append(dict(key=spec["key"], arm=spec["arm_name"], block=spec["block"], seed=spec["seed"],
                              offered=score["offered"], successes=score["successes"], rows=score["rows"],
                              load=load_metrics({"settings": {}} | spec, score, trace)))
    return summaries


def run_matched(args, design, serving):
    root = verify_partition(args.development, "comparison", public_only=True)
    records = read(root / "corpus.public.json")
    public = read(root / "development.public.json")
    expanded = read(args.development / "manifest.json").get("expanded_public", False)
    if expanded:
        specs = expanded_specs(args.card, public, design, args.index, args.count, output_cap=serving.output_cap)
        if args.card == "Reuse":
            # Bound canonical vector traces. Same 64 target sources and 64
            # fixed development distractors for all policies and repeats in a shard.
            base = verify_partition(args.development, "baseline", public_only=True)
            targets = {d["lineage"] for s in specs for d in s["demands"]}
            distractors = {u["id"] for u in select_units(read(base / "development.public.json"), 64)}
            records = [r for r in records if r["source_id"] in targets or r["source_id"] in distractors]
            require(len(records) == 128, "reuse corpus needs 64 target and 64 development records")
            records = sorted(records, key=lambda r: r["source_id"])
    else:
        units = select_units(public, len(public["units"]), seed=SEED)
        specs = matched_specs(args.card, units, design, args.index, args.count)
    alternate = None
    if args.card == "B11" and args.alternate_models:
        alternate = alternate_factor(read(args.models), read(args.alternate_models))
    specs = [spec for spec in specs if spec["worker"] == "registered" or alternate]
    specs.sort(key=lambda spec: spec["worker"] == "alternate")
    base_hash = digest(encode(records))
    for spec in specs:
        corpus = cell_corpus(spec, records)
        spec["corpus_sha256"] = base_hash if corpus is records else digest(encode(corpus))
        spec["development"] = design.settings()
        if expanded:
            spec["reader_output_cap"] = serving.output_cap
            repeats = list(SEEDS) if args.card in ("B07", "Reuse") else [SEEDS[args.index]]
            spec["development"].update(expanded_public=True, seeds=repeats)
        if args.profile == V2:
            spec["profile"] = V2

    alternate_serving = None

    def start_alternate():
        nonlocal alternate_serving
        if alternate_serving is None:
            args.workers.pop_all().close()
            worker = args.workers.enter_context(serving_worker(args, args.alternate_models))
            alternate_serving = Serving(worker, serving.native, output_cap=serving.output_cap)
            if expanded and getattr(args, "public_vm", False):
                model_check(args.development / "baseline", args.out / "alternate-warmup", alternate_serving)
        return alternate_serving

    @cache
    def labels():
        verify_partition(args.development, "comparison")
        return wiki_labels(root / "development.truth.json")

    args.out.mkdir()
    if args.card == "Reuse":
        write_json(args.out / "corpus.public.json", records)
    summaries = execute_grid(args.out, specs, lambda spec: cell_corpus(spec, records),
                             lambda spec: cell_labels(spec, labels()), serving, start_alternate=start_alternate,
                             previous_grid=args.previous_grid)
    result = dict(purpose=PURPOSE, cells=summaries, alternate=alternate)
    if expanded and args.card in ("B07", "Reuse"):
        result["deliveries"] = sum(c["successes"] for c in summaries)
        result["offered"] = sum(c["offered"] for c in summaries)
        write_json(args.out / "delivery-counts.json", {key: result[key] for key in ("deliveries", "offered")})
        print(f"Strict deliveries {result['deliveries']}/{result['offered']}", flush=True)
    if alternate_serving:
        result["alternate_model"] = alternate_serving.worker.provenance
    if args.card == "B10":
        analysis = FACTORIAL_ANALYSIS if args.profile == V2 else "historical-v1"
        result["toggle_effects"], result["retrieval_retry_interaction"] = factorial_contrasts(summaries, draws=500, analysis=analysis)
        if args.profile == V2:
            result["factorial_analysis"] = analysis
    if args.card == "B11":
        references = {(cell["block"], cell["seed"]): cell["rows"] for cell in summaries if cell["arm"] == "reference"}
        result["loss_witnesses"] = [
            dict(cell=cell["key"], demand=row["id"], failures=row["failures"]) for cell in summaries
            if cell["arm"] != "reference" for row in cell["rows"] if not row["success"] and
            any(reference["success"] and reference["id"] == row["id"] for reference in
                references[cell["block"], cell["seed"]])
        ]
    return result


def run_calibration(args, worker):
    root = verify_partition(args.development, "diagnostic", public_only=True)
    receipt = calibration(root, args.out, worker, count=args.count, diagnostic=True)
    return dict(purpose=PURPOSE, groups=receipt["groups"], harms=receipt["harms"],
                observations=receipt["rows"], eligibility="development diagnostic only",
                calibration_sha256=receipt["calibration_sha256"], corpus_sha256=receipt["corpus_sha256"])


def main():
    from contextlib import ExitStack
    from .certificate import PANEL
    from .certificate_panel import UNITS, run_panel as run_certificate_panel
    from .quick_panels import BEIR_SPOTS, run_panel

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("card")
    for name in ("out", "development", "library", "alternate-models", "model-check", "pilot", "preflight"):
        parser.add_argument("--" + name, type=Path, required=name == "out")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--public-vm", action="store_true")
    parser.add_argument("--index", type=int, default=0)
    parser.add_argument("--stage-seconds", type=float, default=0)
    parser.add_argument("--natural-mode", choices=("accelerated", "natural"), default="accelerated")
    parser.add_argument("--development-approval-sha256")
    parser.add_argument("--development-sha256")
    parser.add_argument("--model-check-sha256")
    parser.add_argument("--natural-review-manifest-sha256")
    parser.add_argument("--correction-import-sha256")
    parser.add_argument("--profile", choices=("legacy-v1", V2), default="legacy-v1")
    parser.add_argument("--embedding-cache", type=Path)
    parser.add_argument("--cpu-readiness", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--source-block")
    parser.add_argument("--certificate-unit", choices=UNITS)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--beir-live-all", action="store_true", help="time every selected BEIR query with a verified prepared index")
    parser.add_argument("--beir-live-stride", type=int, help="time every Nth selected BEIR offer on a prepared index")
    parser.add_argument("--beir-timing-profile", choices=BEIR_PROFILES, default="legacy-v1")
    parser.add_argument("--beir-worker-script", type=Path, help="historical B04 worker bound to the existing model check")
    parser.add_argument("--beir-spot-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--musique-exclude", type=Path, action="append",
                        help="exclude whole train groups from an audited MuSiQue panel; repeat for each panel")
    parser.add_argument("--historical-schedule", type=Path, help="use a separately committed secondary schedule anchor")
    parser.add_argument("--previous-grid", type=Path, help="rescore prior intact seals and time only missing secondary cells")
    add_worker_arguments(parser)
    args = parser.parse_args()
    if args.public_vm and (not args.preflight or not read(args.preflight).get("expanded_public")
                           or args.profile != V2 or not args.pilot):
        parser.error("VM panels require the public development plan and pilot")
    if args.development_sha256:
        require(args.development and file_hash(args.development / "manifest.json") == args.development_sha256,
                "development manifest differs from its qualification pin")
    if args.model_check_sha256:
        require(args.model_check and file_hash(args.model_check) == args.model_check_sha256,
                "model callback receipt differs from its qualification pin")
    if (args.card == PANEL) != bool(args.certificate_unit):
        parser.error(f"--certificate-unit is required for {PANEL} only")
    if args.cpu_readiness and (args.card != "Model" or args.device != "cpu"):
        parser.error("--cpu-readiness requires the CPU Model callback")
    if (args.beir_live_all or args.beir_live_stride is not None or args.beir_worker_script
            or args.beir_timing_profile != "legacy-v1") and not args.card.startswith("B04-"):
        parser.error("BEIR timing options require a B04 corpus")
    if args.beir_live_stride is not None and (args.beir_live_all or args.beir_live_stride < 1):
        parser.error("--beir-live-stride must be positive and cannot be combined with --beir-live-all")
    if args.beir_spot_check:
        spot = BEIR_SPOTS.get(args.card.removeprefix("B04-"))
        if (not spot or args.count != spot["groups"] or args.beir_timing_profile != "counterbalanced-v2"
                or args.beir_live_stride != spot["live_stride"]):
            parser.error("BEIR spot check requires its exact prespecified card, count and timing")
    if args.musique_exclude and args.card != "B05-MuSiQue":
        parser.error("historical MuSiQue exclusions require B05-MuSiQue")
    anchored = (args.card in {"B09", "B10", "B11"} or
                args.card == PANEL and (args.certificate_unit == "stress" or args.development_sha256))
    if args.historical_schedule and (not anchored or args.pilot):
        parser.error("a historical anchor requires a secondary or stress card without a current pilot")
    if args.previous_grid and not (args.historical_schedule and args.card in {"B09", "B10", "B11"}):
        parser.error("grid recovery requires a committed secondary schedule")
    approval_field = ("natural_review_manifest_sha256" if args.card == "B12" else
                      "development_approval_sha256" if args.card in {"B05", "B08a-Software", "B08a-Legal", "B08b"} else None)
    if approval_field:
        expected = getattr(args, approval_field)
        if not args.preflight or not expected or read(args.preflight).get(approval_field) != expected:
            parser.error("scoped development work requires the trusted approval digest separately from preflight")
    reviewed_correction = None
    if args.card == "B06":
        require(args.preflight or args.development_sha256, "B06 needs its preflight or pinned controlled development inputs")
        plan = read(args.preflight) if args.preflight else {}
        natural = plan.get("correction_import")
        if natural or args.correction_import_sha256:
            require(plan.get("correction_import_sha256") == args.correction_import_sha256,
                    "B06 needs the trusted import digest separately from preflight")
            reviewed_correction = open_correction_import(natural, args.correction_import_sha256)
            require(reviewed_correction[0], "B06 review import contains no adjudicated proposals")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    if args.beir_worker_script:
        check = read(args.model_check)
        require(check["status"] == "model_callbacks_verified" and
                file_hash(args.beir_worker_script) == check["model"]["worker_sha256"],
                "historical B04 worker differs from the verified callback receipt")
    with ExitStack() as args.workers:
        print(f"{args.card}: verify the pinned worker and model files", flush=True)
        worker = args.workers.enter_context(serving_worker(args, script=args.beir_worker_script)
                                            if args.beir_worker_script else serving_worker(args))
        print(f"{args.card}: worker profile ready on {worker.provenance['device']}", flush=True)
        if args.card != "Model":
            check = read(args.model_check)
            require(check["status"] == "model_callbacks_verified" and check["model"] == worker.provenance,
                    "paid runtime or model changed after callback verification")
        if args.card.startswith("B04-") or args.card == "Calibration":
            result = run_calibration(args, worker) if args.card == "Calibration" else run_panel(args, worker, None, None)
        else:
            # The drift arms deliberately lack serving-v2 and audit uncached canonical setup.
            cache = args.embedding_cache if args.profile == V2 and args.certificate_unit != "drift" else None
            serving = Serving(worker, Native(args.library), embedding_cache=cache,
                              output_cap=PUBLIC_OUTPUT_CAP if args.public_vm else 48)
            if args.card == "Model":
                result = model_check(args.development / "baseline", args.out, serving, cpu_readiness=args.cpu_readiness)
            elif args.card == "B02":
                base = verify_partition(args.development, "baseline")
                archive_pilot_inputs(base, args.out)
                archive_pilot_library(serving.native.lib._name, args.out)
                result = pilot(base, args.out, serving, count=args.count)
                write_json(args.out / "quick-audit.json", audit_pilot(base, args.out))
            elif args.card == "B06":
                diagnostic = verify_partition(args.development, "diagnostic")
                receipt = correction_panel(diagnostic, args.out, serving, count=args.count, reviewed_natural=reviewed_correction)
                result = dict(cases=receipt["cases"], natural_cases=receipt["natural_cases"],
                              blinded_reference="supplied" if reviewed_correction else "unavailable")
                if args.development_sha256 and not reviewed_correction:
                    archive_pilot_inputs(diagnostic, args.out)
                    audit_controlled_correction(args.out / "inputs", args.out, args.count)
                    result["correction_receipt_sha256"] = file_hash(args.out / "receipt.json")
            else:
                seconds = sum(check["attempts"][0]["stages_ns"].values()) / NS
                draft = read(args.pilot) if args.pilot and args.pilot.is_file() else {}
                require(not draft or draft["status"] == "development_draft" and draft["model"] == worker.provenance,
                        "pilot draft has a different development model")
                anchor = read(args.historical_schedule)["historical_schedule"] if args.historical_schedule else draft
                if args.historical_schedule:
                    require(set(anchor) == {"selected_fixed", "primary_deadline_ns", "service_rate"}
                            and anchor["primary_deadline_ns"] == 59_041_512_225 and anchor["service_rate"] > 0,
                            "invalid committed Run 2 reference schedule")
                manifest = args.development / "manifest.json"
                deadline = max(2 * NS, anchor.get("primary_deadline_ns") or round(1.5 * seconds * NS))
                rate = anchor.get("service_rate") or 1 / max(0.2, seconds)
                if args.public_vm:
                    delivery = read(args.model_check.parent / "delivery.json")
                    deadline, rate = public_timing(draft, delivery)
                    seconds = delivery["p90_ns"] / NS
                    # Each panel has a new worker. Pay model loading before opening the timed queue.
                    model_check(args.development / "baseline", args.out.with_name(args.out.name + "-warmup"), serving)
                design = DevelopmentDesign(anchor.get("selected_fixed", "full100"),
                                           deadline, rate, worker.provenance,
                                           file_hash(manifest) if manifest.is_file() else None,
                                           dict(source="historical_schedule" if args.historical_schedule else
                                                "development_pilot" if draft else "callback_fallback",
                                                receipt_sha256=file_hash(args.historical_schedule or
                                                                        (args.pilot if draft else args.model_check)),
                                                reader_estimate_ns=round(seconds * NS))
                                           if args.profile == V2 else None)
                if args.card == PANEL:
                    result = run_certificate_panel(args.out, args.development, design, serving,
                                                   args.certificate_unit, index=args.index, profile=args.profile,
                                                   retain_audit=bool(args.development_sha256))
                    if args.development_sha256:
                        archive_pilot_inputs(verify_partition(args.development, "comparison"), args.out)
                        result.update(grid_sha256=file_hash(args.out / "grid.json"),
                                      qualification_audit_sha256=file_hash(args.out / "qualification-audit.json"))
                elif args.card in {"B07", "B09", "B10", "B11", "Reuse"}:
                    result = run_matched(args, design, serving)
                else:
                    result = run_panel(args, worker, serving, design)
    args.out.mkdir(exist_ok=True)
    if args.full and not args.cpu_readiness and (not args.embedding_cache or args.card.startswith("B04-")
                                                 or args.card == "Calibration"):
        result["complete_observation"] = dict(stage=args.card, workload_size=args.count,
                                              protocol=args.profile, start_basis="cold")
    write_json(args.out / "quick-receipt.json", dict(result, purpose=PURPOSE, model=worker.provenance,
                                                    elapsed_seconds=perf_counter() - started))


if __name__ == "__main__":
    try:
        main()
    except TimeoutError as error:
        print(str(error), file=sys.stderr, flush=True)
        raise SystemExit(124) from error
    finally:
        record_stage_resources(controller_cpu_ns=process_time_ns())
