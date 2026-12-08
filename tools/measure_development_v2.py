"""Execute the bounded matched blocks in docs/development-v2-design.md."""
import argparse
from functools import cache
import json
from pathlib import Path
import re
from shutil import disk_usage
from subprocess import check_output
import sys
from time import perf_counter_ns

from prima_act.benchmarks.__main__ import add_worker_arguments, serving_worker
from prima_act.benchmarks.cells import seal, verify_cell
from prima_act.benchmarks.certificate import PANEL, PROFILE, configuration, dot, latest, vector
from prima_act.benchmarks.certificate_panel import CAPS, demand, regenerate
from prima_act.benchmarks.data import file_hash, source
from prima_act.benchmarks.models import Worker
from prima_act.benchmarks.pilot import select_units, wiki_labels
from prima_act.benchmarks.quick_plan import V2, V2_POLICY
from prima_act.benchmarks.quick_process import run_owned
from prima_act.benchmarks.quick_work import execute_grid, verify_partition
from prima_act.benchmarks.retrieval import rerank
from prima_act.benchmarks.serve import ARMS, Serving
from prima_act.benchmarks.terminal_audit import partial_terminals
from prima_act.native import Native
from prima_act.wire import digest, encode, read_json, require

PHASES = {"pilot": 300, "stable": 900, "retry": 960, "adaptive": 240, "matched": 4500, "final-development": 3450}
MANIFEST = "73beb595d0cb51c2887781d15cdb28233756d0c161f12af7d67b72c8033206b4"
MODELS = "25832c9c7b4840ce21616c48e00d212e4669a5168c086ce67f3f0736ed1b8c67"
PILOT = ("Q3820791/P1082", "Q4009458/P1082", "Q46784/P1082")
COMPARISON = ("Q81143/P1082", "Q661198/P1082")
NS = 1_000_000_000
MATCHED_PLAN = Path(__file__).resolve().parents[1] / "configs/research-matched-v2.json"
MATCHED_CONTRASTS = (("B", "Fixed32"), ("B", "C"), ("B", "Reuse"))
FINAL_PLAN = MATCHED_PLAN.with_name("final-development-v1.json")
FINAL_CONTRASTS = tuple(("restart", name) for name in ("coupled", "independent", "reader", "retrieval")) + (
    ("reader", "independent"), ("coupled", "independent"))


def final_arms():
    reference = dict(ARMS["B"], retrieval="fixed32", scoring_profile=PROFILE,
                     serving_v2=dict(V2_POLICY, min_reader_ns=35 * NS))
    return {"restart": reference, "coupled": dict(reference, serving_v2=dict(reference["serving_v2"], strict_reuse=True))} | {
        arm: dict(reference, serving_v2=dict(reference["serving_v2"], strict_reuse=True, reuse_policy=policy))
        for arm, policy in (("independent", "independent-v2"), ("reader", "reader-only-v2"), ("retrieval", "retrieval-only-v2"))}


def final_cases(plan, units):
    blocks = plan["blocks"]
    require(plan["schema"] == 1 and plan["purpose"] == "development_only" and plan["reference"] == "fixed32"
            and [block["id"] for block in blocks] == ["separating", "unrelated", "changing"], "invalid final development profile")
    chosen = select_units({"units": list(units.values())}, len(blocks), seed=plan["selection_seed"])
    for block, unit in zip(blocks, chosen, strict=True):
        require(block["group_sha256"] == digest(encode(unit["group"])) and block["deadline_seconds"] > 0
                and len(block["order"]) == len(final_arms()) and set(block["order"]) == final_arms().keys(),
                "changed development lineage, deadline or arm roster")
    return list(zip(blocks, chosen, strict=True))


def final_specs(plan, units, records, serving, out):
    arms = final_arms()
    result = []
    witness_path = out / "separating-edit.json"
    for block, unit in final_cases(plan, units):
        name = block["id"]
        if name == "separating":
            # Choose the intervention using public dense rank only.
            if witness_path.is_file():
                witness = read_json(witness_path.read_bytes())
                require(witness["model"] == serving.worker.provenance and witness["group"] == block["group_sha256"],
                        "separating intervention differs from the resumed setup")
                record = witness["edit"]
            else:
                start = perf_counter_ns()
                canonical = serving.prepare_canonical(records, arms["restart"])
                ranked, _ = canonical.rank(unit["question"], records, 100)
                rank, prior = next((i, records[j]) for i, (j, _) in reversed(list(enumerate(ranked[10:32], 11)))
                                   if records[j]["source_id"] != unit["initial"]["source_id"])
                record = source(prior["source_id"], "controlled-v2", prior["text"], "9998-01-01")
                seal(out, witness_path.name, dict(model=serving.worker.provenance, group=block["group_sha256"],
                                                  rank=rank, edit=record, setup_ns=perf_counter_ns() - start))
        else:
            record = unit["edit"] if name == "changing" else source(
                "final-development-housekeeping", "1", "Housekeeping: an unrelated entry was reformatted.", unit["edit"]["effective_at"])
        for arm_name in block["order"]:
            arm = arms[arm_name]
            result.append(dict(key=f"{name}-{arm_name}", block=name, seed=block["seed"], arm_name=arm_name,
                               arm=arm, panel=PANEL, profile=V2, comparison=plan["id"],
                               development=plan["development_sha256"], plan_sha256=file_hash(FINAL_PLAN),
                               caps=CAPS, model=serving.worker.provenance, reader_output_cap=serving.output_cap,
                               certificate=configuration(arm, CAPS), corpus_sha256=digest(encode(records)), settings={},
                               worker="registered", demands=[demand(unit, 0, block["deadline_seconds"] * NS, name)],
                               events=[dict(id="controlled-edit", arrival=0, record=record)],
                               phase_edits="during_encode", drain=False))
    return result


def matched_specs(plan, units, records, serving, plan_sha256):
    blocks = plan["blocks"]
    require([block["id"] for block in blocks] == ["stable", "unrelated", "changing"], "matched edit strata changed")
    chosen = select_units({"units": list(units.values())}, len(blocks), seed=plan["selection_seed"])
    require(len(chosen) == len(blocks), "too few eligible matched lineages")
    settings = dict(V2_POLICY, min_reader_ns=35 * NS)
    reference = dict(ARMS["B"], retrieval=plan["reference"], scoring_profile=PROFILE, serving_v2=settings)
    arms = {"Fixed32": dict(reference, retrieval="fixed32"), "B": reference,
            "C": dict(ARMS["C"], scoring_profile=PROFILE, serving_v2=settings),
            "Reuse": dict(reference, serving_v2=dict(settings, strict_reuse=True))}
    result = []
    for block, unit in zip(blocks, chosen, strict=True):
        require(block["group_sha256"] == digest(encode(unit["group"])), "matched lineage commitment differs")
        stratum, deadline, order = block["id"], block["deadline_seconds"], block["order"]
        require(len(order) == len(arms) and set(order) == arms.keys() and deadline == (120 if stratum == "stable" else 240),
                "matched arm membership or deadline changed")
        events = []
        if stratum != "stable":
            record = unit["edit"] if stratum == "changing" else source(
                "acquisition-housekeeping", "1", "Housekeeping: a historical catalog entry was reformatted.",
                unit["edit"]["effective_at"])
            events = [dict(id="controlled-edit", arrival=0, record=record)]
        for name in order:
            arm = arms[name]
            result.append(dict(key=f"{stratum}-{name}", block=stratum, seed=block["seed"], arm_name=name,
                               arm=arm, panel=PANEL, profile=V2, comparison="acquisition-matched",
                               development=plan["development_sha256"], plan_sha256=plan_sha256, worker="registered",
                               caps=CAPS, model=serving.worker.provenance, reader_output_cap=serving.output_cap,
                               certificate=configuration(arm, CAPS), corpus_sha256=digest(encode(records)), settings={},
                               demands=[demand(unit, 0, deadline * NS, stratum)], events=events,
                               phase_edits="during_encode" if events else None, drain=False))
    return result


def specs(phase, units, records, serving):
    engine = dict(ARMS["B"], retrieval="fixed64", scoring_profile=PROFILE)
    ids = PILOT if phase == "pilot" else COMPARISON
    modes = {
        "pilot": ("pilot",),
        "stable": ("eager", "one", "lazy", "targeted"),
        "retry": ("restart", "reuse"),
    }[phase]
    result = []
    for i, id in enumerate(ids):
        unit = units[id]
        events = []
        if phase == "retry":
            record = (unit["edit"] if i else
                      source("experiment-housekeeping", "1", "Housekeeping: a historical catalog entry was reformatted.",
                             unit["edit"]["effective_at"]))
            events = [dict(id="controlled-edit", arrival=0, record=record)]
        for name in modes if i % 2 == 0 else reversed(modes):
            arm = dict(engine, serving_v2=dict(generation=name if phase == "stable" else "lazy",
                                                efficient=name != "eager", min_reader_ns=35 * NS,
                                                strict_reuse=name == "reuse"))
            result.append(dict(key=f"{i}-{name}", block=str(i), seed=17 + i, arm_name=name, arm=arm,
                               panel=PANEL, comparison=phase, development=MANIFEST,
                               caps=CAPS, model=serving.worker.provenance, worker="registered",
                               reader_output_cap=serving.output_cap, certificate=configuration(arm, CAPS),
                               corpus_sha256=digest(encode(records)), settings={},
                               demands=[demand(unit, 0, (240 if events else 120) * NS, phase)],
                               events=events, phase_edits="during_encode" if events else None, drain=False))
    return result


def measured(args):
    partition = "baseline" if args.phase == "pilot" else "comparison"
    final = args.phase == "final-development"
    root = verify_partition(args.development, partition, public_only=True)
    records = read_json((root / "corpus.public.json").read_bytes())
    units = {row["id"]: row for row in read_json((root / "development.public.json").read_bytes())["units"]}
    plan_path = FINAL_PLAN if final else MATCHED_PLAN
    plan = read_json(plan_path.read_bytes()) if args.phase in {"matched", "final-development"} else None
    with serving_worker(args) as worker:
        serving = Serving(worker, Native(args.library))
        if args.phase != "pilot":
            # Each comparison process begins with the same out-of-sample warm-up.
            pilot_root = verify_partition(args.development, "baseline", public_only=True)
            pilot_units = {row["id"]: row for row in read_json(
                (pilot_root / "development.public.json").read_bytes())["units"]}
            sample = (select_units({"units": list(pilot_units.values())}, 1, seed=plan["warmup_seed"])[0]
                      if plan else pilot_units[PILOT[0]])
            question, text = sample["question"], sample["initial"]["text"]
            worker.canonical_encode(question=question, texts=[text])
            worker.rerank(question, [text])
            worker.generate(question + "\nEvidence: " + text, 48)
            worker.entailment(text, [text, text])
        cases = (final_specs(plan, units, records, serving, args.out) if final else
                 matched_specs(plan, units, records, serving, file_hash(MATCHED_PLAN)) if plan else
                 specs(args.phase, units, records, serving))
        if final and (args.out / "grid.json").is_file():
            require((args.out / "grid.json").read_bytes() == encode(cases), "resume grid differs from the original intervention and arms")

        @cache
        def offline_labels():
            verify_partition(args.development, partition)
            return wiki_labels(root / "development.truth.json")

        execute_grid(args.out, cases, lambda _: records, lambda _: offline_labels(), serving)
    contrasts = FINAL_CONTRASTS if final else MATCHED_CONTRASTS if plan else (("eager", "one"), ("eager", "lazy"),
                                                                           ("eager", "targeted"), ("restart", "reuse"))
    report = regenerate(args.out, records, offline_labels(), contrasts=contrasts)
    seal(args.out, "report.json", report)
    require(not report["integrity"]["unverified_cells"], "experimental cells did not all replay")
    if plan:
        require(not report["integrity"]["incomplete_cells"], "matched diagnostic did not seal every cell")


def adaptive(args):
    historical = args.historical_run
    prior = read_json((args.historical_supplemental / "offline-adaptive.json").read_bytes())
    supplemental = read_json((args.historical_supplemental / "offline-vectors.json").read_bytes())
    root = verify_partition(args.development, "comparison")
    records = read_json((root / "corpus.public.json").read_bytes())
    retained = {row["id"]: row for row in read_json((root / "development.public.json").read_bytes())["units"]}
    cases = []
    chosen = set()
    report = read_json((historical / "certificate-report.json").read_bytes())["stages"]
    blobs = dict(supplemental)
    for stage, block in report.items():
        for row in block["cells"]:
            if row["status"] == "complete/audited":
                current = read_json((historical / stage / row["key"] / "trace.json").read_bytes())
                for key, value in current.get("canonical_evidence", {}).get("documents", {}).items():
                    require(blobs.setdefault(key, value) == value, "inconsistent historical vector")
    with Worker(args.worker_python.resolve(), args.historical_worker.resolve(), args.models,
                args.out / "adaptive.worker.log", args.device) as worker:
        require(worker.provenance == prior["model"], "offline rerank needs the exact historical runtime")
        engine = Serving(worker, Native(args.library), embedding_cache=args.out / "canonical-setup")
        arm = dict(ARMS["B"], retrieval="fixed64", scoring_profile=PROFILE, serving_v2={})
        cold = engine.prepare_canonical(records, arm)
        cold_cost = engine.embedding_setup
        warm = engine.prepare_canonical(list(reversed(records)), arm)
        warm_cost = engine.embedding_setup
        sample = sorted({row["sha256"]: row["text"] for row in records}.items(), reverse=True)[:8]
        regenerated = worker.canonical_encode(texts=[text for _, text in sample])
        require(cold.evidence == warm.evidence and regenerated == [warm.evidence["documents"][key] for key, _ in sample],
                "ordered cache and independent regeneration disagree")
        for case in prior["cases"]:
            if case["result"] != "unobserved_logits" or case["demand"] in chosen:
                continue
            target = historical / case["stage"] / case["cell"]
            require(file_hash(target / "sealed.json") == case["seal_sha256"], "historical adaptive cell is unbound")
            verify_cell(target, records)
            spec, trace = (read_json((target / member).read_bytes()) for member in ("inputs.json", "trace.json"))
            row = next(row for row in trace["rows"] if row["id"] == case["demand"])
            attempt = row["attempts"][case["attempt"] - 1]
            bound = {item["id"]: item for item in spec["events"]}
            accepted = [bound[item["event"]] for item in trace["history"] if item["kind"] == "accepted"]
            current = latest(records, accepted[:attempt["accepted"]])
            query = vector(trace["canonical_evidence"]["queries"][attempt["canonical"]["query"]])
            require(all(item["sha256"] in blobs for item in current.values()), "offline full ranking lacks vectors")
            rank = sorted(((key, dot(query, vector(blobs[item["sha256"]]))) for key, item in current.items()),
                          key=lambda item: (-item[1], item[0]))[:100]
            pool, scores = zip(*rank, strict=True)
            question = retained[case["demand"]]["question"]
            paid = rerank(scores, pool, "full100", 100,
                          lambda batch: worker.rerank(question, [current[pool[i]]["text"] for i in batch]))
            policy = rerank(scores, pool, "prefix", 100, lambda batch: [paid["logits"][i] for i in batch])
            cases.append(dict(stage=case["stage"], cell=case["cell"], demand=case["demand"], accepted=case["accepted"],
                              historical_stop=attempt["retrieval"]["pairs"], rerun_stop=policy["pairs"],
                              full_comparisons=paid["pairs"], decisions=policy["decisions"]))
            chosen.add(case["demand"])
            if len(chosen) == 2:
                break
        text = sample[0][1]
        joint = worker.entailment(text, [text, text])
        singleton = worker.entailment(text, [text])
        seal(args.out, "report.json", dict(historical=prior["totals"], resolved=cases, cold=cold_cost, warm=warm_cost,
                                           regenerated=len(sample), verifier_joint=joint, verifier_singleton=singleton,
                                           runtime=worker.provenance))


def final_preflight(args, plan, seconds):
    repository = FINAL_PLAN.parents[1]

    def git(*argv):
        return check_output(["git", *argv], cwd=repository, text=True).strip()

    require(not git("status", "--porcelain=v1"), "final development requires clean committed source")
    root = verify_partition(args.development, "comparison", public_only=True)
    units = {row["id"]: row for row in read_json((root / "development.public.json").read_bytes())["units"]}
    cases = final_cases(plan, units)
    verify_partition(args.development, "baseline", public_only=True)
    parent = next(path for path in (args.out.resolve(), *args.out.resolve().parents) if path.is_dir())
    require(disk_usage(parent).free >= plan["minimum_output_free_bytes"], "output volume lacks the planned free space")
    context = dict(schema=1, profile=plan["id"], purpose="development_only", source_revision=git("rev-parse", "HEAD"),
                   source_tree=git("rev-parse", "HEAD^{tree}"), plan_sha256=file_hash(FINAL_PLAN),
                   development_sha256=plan["development_sha256"], models_sha256=plan["models_sha256"],
                   device=args.device, native_sha256=file_hash(args.library), worker_sha256=file_hash(repository / "tools/model_worker.py"),
                   worker_python_sha256=file_hash(args.worker_python), controller_sha256=file_hash(Path(sys.executable)),
                   seconds=seconds, finalization_reserve_seconds=plan["finalization_reserve_seconds"],
                   estimated_seconds=sum((block["deadline_seconds"] + plan["seconds_per_cell_setup_forecast"])
                                         * len(block["order"]) for block, _ in cases)
                   + plan["warmup_seconds_forecast"] + plan["finalization_reserve_seconds"],
                   controlled_histories=len(cases), planned_offers=sum(len(block["order"]) for block, _ in cases),
                   caps=CAPS, arms=final_arms(), contrasts=FINAL_CONTRASTS)
    return read_json(encode(context))


def verify_execution_manifest(path, current):
    require(path is not None, "final diagnostic needs a committed execution manifest")
    repository = FINAL_PLAN.parents[1]
    relative = path.resolve().relative_to(repository).as_posix()
    raw = path.read_bytes()
    require(check_output(["git", "show", f"HEAD:{relative}"], cwd=repository) == raw,
            "execution manifest differs from the committed copy")
    planned = read_json(raw)
    revision, tree = planned["source_revision"], planned["source_tree"]
    require(re.fullmatch(r"[0-9a-f]{40}", revision)
            and check_output(["git", "rev-list", "-1", "--parents", "HEAD"], cwd=repository, text=True).split()[1:] == [revision],
            "execution manifest must be a direct manifest-only child of the tested source")
    require(check_output(["git", "rev-parse", f"{revision}^{{tree}}"], cwd=repository, text=True).strip() == tree,
            "execution manifest source tree differs")
    changes = check_output(["git", "diff", "--name-only", revision, "HEAD"], cwd=repository, text=True).splitlines()
    require(changes == [relative] and planned == dict(current, source_revision=revision, source_tree=tree),
            "current code or environment differs from the frozen execution manifest")
    return file_hash(path)


def report_only(args, plan_path, final):
    root = verify_partition(args.development, "comparison", public_only=True)
    records = read_json((root / "corpus.public.json").read_bytes())
    grid = read_json((args.out / "grid.json").read_bytes())
    require(grid and all(cell["plan_sha256"] == file_hash(plan_path) for cell in grid), "matched plan bytes differ from the grid")
    if final:
        coverage = []
        for spec in grid:
            key = spec["key"]
            require(key == f"{spec['block']}-{spec['arm_name']}" and key.isascii()
                    and all(part.isalnum() for part in key.split("-")), "invalid final diagnostic cell key")
            target = args.out / key
            status = "PARTIAL" if target.exists() else "NOT RUN"
            if (target / "sealed.json").is_file():
                require((target / "inputs.json").read_bytes() == encode(spec), "final diagnostic cell differs from the grid")
                verify_cell(target, records)
                status = "AUDITED"
            coverage.append(dict(key=key, offered=len(spec["demands"]), status=status, **partial_terminals(target, spec)))
        if any(cell["status"] != "AUDITED" for cell in coverage):
            seal(args.out, "report-partial.json", dict(truth_status="UNJOINED", cells=coverage,
                                                       offered=sum(cell["offered"] for cell in coverage)))
            return 2
    verify_partition(args.development, "comparison")
    labels = wiki_labels(root / "development.truth.json")
    report = regenerate(args.out, records, labels, contrasts=FINAL_CONTRASTS if final else MATCHED_CONTRASTS)
    seal(args.out, "report-offline.json", report)
    return 2 if report["integrity"]["incomplete_cells"] else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("--development", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--execution-manifest", type=Path)
    for item in ("historical-run", "historical-supplemental", "historical-worker"):
        parser.add_argument("--" + item, type=Path)
    parser.add_argument("--owned-child", action="store_true", help=argparse.SUPPRESS)
    add_worker_arguments(parser)
    args = parser.parse_args()
    final = args.phase == "final-development"
    plan_path = FINAL_PLAN if final else MATCHED_PLAN
    plan = read_json(plan_path.read_bytes()) if args.phase in {"matched", "final-development"} else None
    require(args.device == (plan["device"] if plan else "cuda")
            and file_hash(args.models) == (plan["models_sha256"] if plan else MODELS)
            and file_hash(args.development / "manifest.json") == (plan["development_sha256"] if plan else MANIFEST),
            "experiment input pins differ")
    if args.report_only:
        require(plan and not args.resume and not args.owned_child, "offline report requires the matched phase")
        return report_only(args, plan_path, final)
    seconds = args.seconds if args.seconds is not None else PHASES[args.phase]
    require(0 < seconds <= PHASES[args.phase], "requested duration exceeds the fixed phase ceiling")
    context = None
    if final:
        context = final_preflight(args, plan, plan["model_wall_seconds"])
        if args.plan_only:
            require(not args.resume and seconds == context["seconds"], "preflight uses the frozen plan ceiling")
            if args.execution_manifest:
                context["execution_sha256"] = verify_execution_manifest(args.execution_manifest, context)
            print(json.dumps(context, indent=2))
            return 0
        require(args.resume or seconds == context["seconds"], "diagnostic must begin with its frozen wall ceiling")
        context["execution_sha256"] = verify_execution_manifest(args.execution_manifest, context)
    else:
        require(not args.plan_only and not args.execution_manifest, "new preflight options require final-development")
    if args.owned_child:
        if args.phase == "adaptive":
            require(all((args.historical_run, args.historical_supplemental, args.historical_worker)),
                    "adaptive replay requires the recovered run, supplemental vectors and pinned worker")
            adaptive(args)
        else:
            measured(args)
        return 0
    if plan and not args.resume:
        planned = sum(block["deadline_seconds"] + plan["seconds_per_cell_setup_forecast"]
                      for block in plan["blocks"] for _ in block["order"])
        require(planned + plan["warmup_seconds_forecast"] + plan["finalization_reserve_seconds"]
                <= seconds <= plan["model_wall_seconds"], "budget cannot admit all matched blocks and finalization")
    provenance = {}
    if plan:
        repository = MATCHED_PLAN.parents[1]
        require(not check_output(["git", "status", "--porcelain=v1"], cwd=repository), "matched run needs a clean committed source tree")
        provenance = context if final else dict(
            source_revision=check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip(),
            plan_sha256=file_hash(MATCHED_PLAN))
    args.out.mkdir(parents=True, exist_ok=args.resume)
    receipt = args.out / "execution.json"
    transcript = args.out / "execution.log"
    if args.resume:
        previous = read_json(receipt.read_bytes())
        require(previous["phase"] == args.phase and previous["exit_code"] != 0
                and previous["elapsed_ns"] + seconds * NS <= PHASES[args.phase] * NS
                and not (args.out / "execution-resume.json").exists(), "recovery would exceed its original phase cap")
        require(not final or all(previous[key] == value for key, value in provenance.items()),
                "recovery would change execution provenance")
        receipt = args.out / "execution-resume.json"
        transcript = args.out / "execution-resume.log"
    if final and not args.resume:
        seal(args.out, "planned.json", dict(plan_sha256=context["plan_sha256"], execution_sha256=context["execution_sha256"],
             offers=[dict(block=block["id"], group_sha256=block["group_sha256"], arm=arm,
                          planned=1, deadline_ns=NS * block["deadline_seconds"]) for block in plan["blocks"] for arm in block["order"]]))
    elapsed = perf_counter_ns()
    resources = {}
    reserve = plan["finalization_reserve_seconds"] if final else 0
    require(seconds > reserve, "no work fits after reserving finalization time")
    code = run_owned([sys.executable, __file__, *sys.argv[1:], "--owned-child"],
                     elapsed + (seconds - reserve) * NS, transcript, usage=resources)
    if final:
        resources["model_job_elapsed_ns"] = perf_counter_ns() - elapsed
    if final and (args.out / "grid.json").is_file():
        report_args = [sys.executable, __file__, args.phase, "--development", args.development, "--out", args.out,
                       "--library", args.library, "--models", args.models, "--worker-python", args.worker_python,
                       "--device", args.device, "--report-only"]
        resources["offline_exit_code"] = run_owned(report_args, elapsed + seconds * NS, args.out / "report-offline.log")
        if code == 0 and resources["offline_exit_code"] != 0:
            code = 1
    seal(args.out, receipt.name, dict(phase=args.phase, cap_seconds=seconds, exit_code=code,
                                     elapsed_ns=perf_counter_ns() - elapsed, **resources, **provenance))
    return 124 if code is None else code


if __name__ == "__main__":
    raise SystemExit(main())
