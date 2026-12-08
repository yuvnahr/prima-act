"""Run the fixed-cap packing diagnostic on one already exposed paired train group."""

import argparse
import json
from pathlib import Path
from subprocess import check_output
import sys
from time import perf_counter_ns

from prima_act._vendor.selector import prompt
from prima_act.benchmarks.__main__ import add_worker_arguments, serving_worker
from prima_act.benchmarks.cells import seal
from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.musique import musique_panel, musique_report, paired_musique, retained_train
from prima_act.benchmarks.quick_process import run_owned
from prima_act.benchmarks.replay import NS
from prima_act.benchmarks.serve import INSTRUCTION, LIMITS, Serving
from prima_act.native import Native
from prima_act.wire import digest, encode, read_json, require

from measure_development_v2 import verify_execution_manifest


PROJECT = Path(__file__).resolve().parents[1]
PLAN = PROJECT / "configs/final-packing-v1.json"


def run(args, plan, rows):
    with serving_worker(args) as worker:
        engine = Serving(worker, Native(args.library))
        report = []
        for name in plan["arms"]:
            engine.prepare_cell([])
            path = args.out / name
            musique_panel(args.data, path, engine, count=plan["groups"], development_rows=rows,
                          candidate_order=None if name == "legacy" else name, deadline_ns=plan["deadline_seconds"] * NS)
            losses = []
            metrics = musique_report(path, losses=losses)
            report.append(dict(arm=name, metrics=metrics, support=losses, receipt_sha256=file_hash(path / "receipt.json")))
        answerable, = [row for row in rows if row["answerable"]]
        paragraphs = [row for row in answerable["paragraphs"] if row["is_supporting"]]
        evidence = [dict(label=f"E{i + 1}", text=row["paragraph_text"]) for i, row in enumerate(paragraphs)]
        reader_prompt = prompt(answerable["question"], evidence) + INSTRUCTION
        tokens = worker.count(reader_prompt)
        sufficient = dict(kind="offline_sufficient_context_reader", input_tokens=tokens, reader_call=False)
        if tokens <= LIMITS["prompt_tokens"]:
            reply = worker.generate(reader_prompt, engine.output_cap)
            sufficient.update(reader_call=True, reply=reply)
        seal(args.out, "report.json", dict(plan_sha256=file_hash(PLAN), arms=report, oracle_context=sufficient))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retained", "data", "library", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--execution-manifest", type=Path)
    parser.add_argument("--qualification", action="store_true")
    parser.add_argument("--owned-child", action="store_true", help=argparse.SUPPRESS)
    add_worker_arguments(parser)
    args = parser.parse_args()
    plan = read_json(PLAN.read_bytes())
    require(plan["schema"] == 1 and plan["purpose"] == "development_only" and plan["groups"] == 1
            and 0 < plan["reserve_seconds"] < plan["model_wall_seconds"] <= 900 and args.device == "cuda"
            and file_hash(args.models) == plan["models_sha256"]
            and file_hash(args.retained / "gold-subset.jsonl") == plan["retained_gold_sha256"]
            and file_hash(args.retained / "receipt.json") == plan["retained_receipt_sha256"], "packing profile or input pin differs")
    records = paired_musique(retained_train(args.retained), plan["groups"])
    require(not check_output(["git", "status", "--porcelain=v1"], cwd=PROJECT), "packing requires clean committed source")
    context = dict(schema=1, purpose=plan["purpose"], profile=plan["id"],
                   source_revision=check_output(["git", "rev-parse", "HEAD"], cwd=PROJECT, text=True).strip(),
                   source_tree=check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=PROJECT, text=True).strip(),
                   plan_sha256=file_hash(PLAN), model_sha256=file_hash(args.models),
                   library_sha256=file_hash(args.library), worker_sha256=file_hash(PROJECT / "tools/model_worker.py"),
                   group_sha256=digest(encode([row["id"] for row in records])), planned_offers=len(records) * len(plan["arms"]),
                   cap_seconds=plan["model_wall_seconds"], device=args.device,
                   retained_gold_sha256=plan["retained_gold_sha256"], retained_receipt_sha256=plan["retained_receipt_sha256"])
    if args.plan_only:
        if args.execution_manifest:
            context["execution_sha256"] = verify_execution_manifest(args.execution_manifest, context)
        print(json.dumps(context, indent=2))
        return 0
    execution = verify_execution_manifest(args.execution_manifest, context)
    if args.owned_child:
        run(args, plan, records)
        return 0
    args.out.mkdir(parents=True, exist_ok=False)
    seal(args.out, "planned.json", dict(offers=context["planned_offers"], arms=plan["arms"], execution_sha256=execution))
    start = perf_counter_ns()
    usage = {}
    code = run_owned([sys.executable, __file__, *sys.argv[1:], "--owned-child"],
                     start + (plan["model_wall_seconds"] - plan["reserve_seconds"]) * NS, args.out / "execution.log", usage=usage)
    seal(args.out, "execution.json", dict(context, execution_sha256=execution, exit_code=code,
                                           elapsed_ns=perf_counter_ns() - start, **usage))
    if args.qualification and code == 0:
        from final_packing_evidence import export

        plan_copy = args.out / "qualification-execution-manifest.json"
        with plan_copy.open("xb") as stream:
            stream.write(args.execution_manifest.read_bytes())
        seal(args.out, "qualification-audit.json", export(args.out, plan_copy))
    return 124 if code is None else code


if __name__ == "__main__":
    raise SystemExit(main())
