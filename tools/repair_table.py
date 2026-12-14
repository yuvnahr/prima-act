"""Rebuild the public comparison from pinned summaries. NA means unavailable."""
from collections import Counter, defaultdict
import csv
from pathlib import Path

from prima_act.benchmarks.data import file_hash
from prima_act.wire import read_json, require


ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / "benchmark-readiness/20261212-local-qualification"
OUT = ROOT / "benchmark-readiness/20261214-repairs"


def load(path):
    return read_json(path.read_bytes())


def rows():
    manifest = ROOT / "configs/repair-comparison-v1.json"
    require(file_hash(OLD / "sha256.json") == load(manifest)["retained_manifest_sha256"], "inventory changed")
    for name, pin in load(OLD / "sha256.json").items():
        require(file_hash(OLD / name) == pin, "retained evidence changed")
    grouped = defaultdict(list)
    for panel, cells in load(OLD / "cells.json")["panels"].items():
        for cell in cells:
            require(cell["status"] == "complete/audited", "incomplete cell")
            grouped[panel, cell["arm"]].append(cell)
    pairs = {(p["panel"], p["arm"]): p for p in load(OLD / "comparison.json")}
    require(len(pairs) == 31 and pairs.keys() <= grouped.keys(), "historical overlap differs")
    for key, cells in sorted(grouped.items()):
        panel, arm = key
        identity = dict(workload=panel, arm=arm)
        n = sum(c["planned"] for c in cells)
        if key in pairs:
            pair = pairs[key]
            before = pair["previous"]
            require(pair["offered_each"] == n, "unmatched denominator")
            yield dict(**identity, series="historical-Dec04", offered=n, strict=before["success"],
                       application=before["application_success"], harmful=before["harmful"], pairs=before["pairs"],
                       reader_calls=before["reader_calls"], reader_cuda_ns=before["reader_cuda_stream_ns"],
                       published=before["published"])
        else:
            yield dict(**identity, series="no-matched-Dec04")
        failures = Counter()
        for c in cells:
            failures.update(c["failures"])
        wall = sum(c["elapsed_ns"] for c in cells)
        result = dict(**identity, series="historical-Dec10-12", offered=n, completed=n,
                      strict=sum(c["endpoints"]["global_strict"] for c in cells),
                      application=sum(c["endpoints"]["application"] for c in cells),
                      harmful=sum(c["harmful"] for c in cells), published=sum(c["publications"] for c in cells),
                      deadline_misses=sum(c["deadline_misses"] for c in cells),
                      causes=" ".join(f"{k}={v}" for k, v in sorted(failures.items())) or "none",
                      pairs=sum(c["resources"]["pairs"] for c in cells),
                      reader_calls=sum(c["resources"]["reader_calls"] for c in cells),
                      charged_bytes=sum(c["resources"]["bytes"] for c in cells),
                      cpu_ns=sum(v for c in cells for k, v in c["compute"].items() if k.endswith("_cpu_ns")),
                      reader_cuda_ns=sum(c["compute"].get("reader_cuda_stream_ns", 0) for c in cells),
                      wall_ns=wall, offers_per_second=round(n * 1e9 / wall, 6))
        if key in pairs:
            for column, field in dict(strict="success", application="application_success", harmful="harmful",
                                      reader_calls="reader_calls", pairs="pairs", published="published",
                                      reader_cuda_ns="reader_cuda_stream_ns").items():
                require(result[column] == pair["current"][field], f"overlap differs {key} {column}")
        yield result

    dev = load(OLD / "development.json")
    for arm in dev["packing"]["arms"]:
        for offer in arm["offers"]:
            yield dict(workload="packing-" + ("answerable" if offer["answerable"] else "unanswerable"),
                       series="historical-development", arm=arm["arm"], offered=1, completed=1,
                       reader_calls=offer["reader_calls"], reader_cuda_ns=offer["reader_cuda_ns"],
                       prompt_tokens=offer["prompt_tokens"], causes=offer["terminal"],
                       support=(offer["first_measurable_loss"] or "retained") if offer["answerable"] else "NA")
    for arm, result in dev["B06"]["totals"].items():
        yield dict(workload="B06-controlled", series="historical-development", arm=arm, offered=result["offered"],
                   completed=result["offered"], wall_ns=result["elapsed_ns"], charged_bytes=result["used"]["bytes"])
    a, b = [load(OUT / f"confirmation-{phase}.json") for phase in ("before", "after")]
    require(a["manifest_sha256"] == file_hash(manifest) and a["serving_sha256"] != b["serving_sha256"]
            and all(a[k] == b[k] for k in ("manifest_sha256", "native_sha256", "probe_sha256", "inputs_sha256",
                                           "outputs_sha256", "per_cycle", "completed_per_batch", "offered_per_batch")),
            "confirmation comparison changed")
    for phase, result in zip(("before", "after"), (a, b)):
        yield dict(workload="verification", arm="native-confirmation", series="synthetic-" + phase,
                   offered=result["offered_per_batch"], completed=result["completed_per_batch"],
                   cpu_ns=result["median_cpu_ns"], wall_ns=result["median_wall_ns"],
                   peak_python_bytes=result["peak_python_bytes"], offers_per_second=result["confirmations_per_second"])


if __name__ == "__main__":
    data = list(rows())
    columns = ("series workload arm offered completed published strict application harmful stale_credit deadline_misses "
               "causes support prompt_tokens pairs reader_calls cpu_ns reader_cuda_ns wall_ns offers_per_second "
               "peak_python_bytes peak_ram_bytes peak_vram_bytes charged_bytes incremental_disk_bytes").split()
    with (OUT / "comparison.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, columns, restval="NA", lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    print(len(data), "rows")
