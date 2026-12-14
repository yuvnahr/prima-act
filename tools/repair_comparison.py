"""Matched synthetic confirmation probe. No model, dataset or study access."""
from pathlib import Path
from statistics import median
from time import perf_counter_ns, process_time_ns
import tracemalloc

from prima_act.benchmarks.data import citation, file_hash, source
from prima_act.benchmarks.serve import LIMITS, Serving
from prima_act.native import Native, Usage
from prima_act.wire import digest, encode, read_json, require


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "benchmark-readiness/20261212-local-qualification"
MANIFEST = ROOT / "configs/repair-comparison-v1.json"


class SyntheticEntailment:
    def entailment(self, premise, claims):
        return [float(claim in premise) for claim in claims]


def cases():
    record = source("synthetic", "1", "Profile Δ is active. " * 32, "2022-01-01")
    records = {(record["source_id"], record["revision"]): record}
    valid = dict(request="synthetic", frontier=0, answer="Δ", claims=["Profile Δ is active."],
                 citations=[citation(record)])
    unknown = valid | dict(answer="UNKNOWN", claims=[], citations=[])
    invalid = valid | dict(citations=[citation(record) | dict(end=1)])
    return records, [("supported", [valid]), ("abstain", [unknown]), ("bad-span", [invalid]),
                     ("repair", [invalid, valid]), ("duplicate", [valid, valid])]


def run():
    frozen = read_json(MANIFEST.read_bytes())
    pins = EVIDENCE / "sha256.json"
    require(file_hash(pins) == frozen["retained_manifest_sha256"] and all(
        file_hash(EVIDENCE / name) == pin for name, pin in read_json(pins.read_bytes()).items()),
        "retained evidence changed")
    native = Native()
    engine = Serving(SyntheticEntailment(), native)
    records, roster = cases()
    caps = {key: LIMITS[key] for key in Usage.keys}
    require([name for name, _ in roster] == frozen["cases"] and caps == frozen["caps"], "comparison changed")

    def cycle():
        return [engine.confirm("Which profile?", candidates, records, dict(recheck=True), caps)
                for _, candidates in roster]

    expected = cycle()
    require([answer is not None for answer, _ in expected] == frozen["approved"], "unexpected control outcome")
    wall, cpu = [], []
    for _ in range(frozen["batches"]):
        start, start_cpu = perf_counter_ns(), process_time_ns()
        for _ in range(frozen["cycles"]):
            require(cycle() == expected, "unstable confirmation output")
        cpu.append(process_time_ns() - start_cpu)
        wall.append(perf_counter_ns() - start)
    tracemalloc.start()
    cycle()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    count = frozen["cycles"] * len(roster)
    return dict(evidence="synthetic-native-confirmation", manifest_sha256=file_hash(MANIFEST),
                probe_sha256=file_hash(Path(__file__)), native_sha256=file_hash(Path(native.lib._name)),
                serving_sha256=file_hash(ROOT / "src/prima_act/benchmarks/serve.py"),
                inputs_sha256=digest(encode(roster)), outputs_sha256=digest(encode(expected)),
                per_cycle=[dict(case=name, approved=answer is not None, reason=result["reason"], used=result["used"])
                           for (name, _), (answer, result) in zip(roster, expected, strict=True)],
                offered_per_batch=count, completed_per_batch=count, median_wall_ns=median(wall),
                median_cpu_ns=median(cpu), range_wall_ns=[min(wall), max(wall)],
                confirmations_per_second=round(count * 1e9 / median(wall), 2), peak_python_bytes=peak)


if __name__ == "__main__":
    print(encode(run()).decode())
