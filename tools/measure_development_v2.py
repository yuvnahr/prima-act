"""Execute the bounded matched blocks in docs/development-v2-design.md."""
import argparse
from pathlib import Path
import sys
from time import perf_counter_ns

from prima_act.benchmarks.__main__ import add_worker_arguments, serving_worker
from prima_act.benchmarks.cells import seal
from prima_act.benchmarks.certificate import PANEL, PROFILE, configuration
from prima_act.benchmarks.certificate_panel import CAPS, demand, regenerate
from prima_act.benchmarks.data import file_hash, source
from prima_act.benchmarks.pilot import wiki_labels
from prima_act.benchmarks.quick_process import run_owned
from prima_act.benchmarks.quick_work import execute_grid, verify_partition
from prima_act.benchmarks.serve import ARMS, Serving
from prima_act.native import Native
from prima_act.wire import digest, encode, read_json, require

PHASES = {"pilot": 300, "stable": 900, "retry": 960}
MANIFEST = "73beb595d0cb51c2887781d15cdb28233756d0c161f12af7d67b72c8033206b4"
MODELS = "25832c9c7b4840ce21616c48e00d212e4669a5168c086ce67f3f0736ed1b8c67"
PILOT = ("Q3820791/P1082", "Q4009458/P1082", "Q46784/P1082")
COMPARISON = ("Q81143/P1082", "Q661198/P1082")
NS = 1_000_000_000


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
    root = verify_partition(args.development, partition)
    records = read_json((root / "corpus.public.json").read_bytes())
    units = {row["id"]: row for row in read_json((root / "development.public.json").read_bytes())["units"]}
    labels = wiki_labels(root / "development.truth.json")
    with serving_worker(args) as worker:
        serving = Serving(worker, Native(args.library))
        if args.phase != "pilot":
            # Each comparison process begins with the same out-of-sample warm-up.
            pilot_root = verify_partition(args.development, "baseline")
            pilot_units = {row["id"]: row for row in read_json(
                (pilot_root / "development.public.json").read_bytes())["units"]}
            question = pilot_units[PILOT[0]]["question"]
            text = pilot_units[PILOT[0]]["initial"]["text"]
            worker.canonical_encode(question=question, texts=[text])
            worker.rerank(question, [text])
            worker.generate(question + "\nEvidence: " + text, 48)
            worker.entailment(text, [text, text])
        cases = specs(args.phase, units, records, serving)
        execute_grid(args.out, cases, lambda _: records, lambda _: labels, serving)
    contrasts = (("eager", "one"), ("eager", "lazy"), ("eager", "targeted"), ("restart", "reuse"))
    report = regenerate(args.out, records, labels, contrasts=contrasts)
    seal(args.out, "report.json", report)
    require(not report["integrity"]["unverified_cells"], "experimental cells did not all replay")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("--development", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--owned-child", action="store_true", help=argparse.SUPPRESS)
    add_worker_arguments(parser)
    args = parser.parse_args()
    require(args.device == "cuda" and file_hash(args.models) == MODELS
            and file_hash(args.development / "manifest.json") == MANIFEST, "experiment input pins differ")
    if args.owned_child:
        measured(args)
        return 0
    seconds = args.seconds if args.seconds is not None else PHASES[args.phase]
    require(0 < seconds <= PHASES[args.phase], "requested duration exceeds the fixed phase ceiling")
    args.out.mkdir(parents=True, exist_ok=args.resume)
    receipt = args.out / "execution.json"
    transcript = args.out / "execution.log"
    if args.resume:
        previous = read_json(receipt.read_bytes())
        require(previous["phase"] == args.phase and previous["exit_code"] != 0
                and previous["elapsed_ns"] + seconds * NS <= PHASES[args.phase] * NS
                and not (args.out / "execution-resume.json").exists(), "recovery would exceed its original phase cap")
        receipt = args.out / "execution-resume.json"
        transcript = args.out / "execution-resume.log"
    elapsed = perf_counter_ns()
    resources = {}
    code = run_owned([sys.executable, __file__, *sys.argv[1:], "--owned-child"],
                     elapsed + seconds * NS, transcript, usage=resources)
    seal(args.out, receipt.name, dict(phase=args.phase, cap_seconds=seconds, exit_code=code,
                                     elapsed_ns=perf_counter_ns() - elapsed, **resources))
    return 124 if code is None else code


if __name__ == "__main__":
    raise SystemExit(main())
