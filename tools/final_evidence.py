"""Project audited final-development observations into a portable release."""

import argparse
from collections import defaultdict
import csv
from io import StringIO
import json
from pathlib import Path
import re
from shutil import copyfile
from subprocess import check_output
from tempfile import TemporaryDirectory

from prima_act.benchmarks.certificate_panel import regenerate
from prima_act.benchmarks.cells import CELL_MEMBERS
from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.pilot import wiki_labels
from prima_act.benchmarks.quick_work import verify_partition
from prima_act.wire import digest, encode, read_json, require

from measure_development_v2 import FINAL_CONTRASTS, FINAL_PLAN


FILES = {"observations.json", "tables.json", "offers.csv", "pairs.csv", "reader-work.svg", "report.md"}
PIN = re.compile(r"[0-9a-f]{64}")
ENDPOINTS = ("strict_publication", "global_strict_success", "application_success", "semantic_harm")


def read(path):
    return read_json(path.read_bytes())


def forecast(plan):
    return [(block["id"], arm) for block in plan["blocks"] for arm in block["order"]]


def project(run, development, execution_manifest):
    executed = read(run / "execution.json")
    frozen = read(execution_manifest)
    require(re.fullmatch(r"[0-9a-f]{40}", frozen["source_revision"]), "invalid tested source revision")
    plan_raw = check_output(["git", "show", f"{frozen['source_revision']}:configs/{FINAL_PLAN.name}"], cwd=FINAL_PLAN.parents[1])
    plan = read_json(plan_raw)
    require(plan == read(FINAL_PLAN), "local profile has different semantics from the executed plan")
    schedule = read(run / "planned.json")
    execution_sha = file_hash(execution_manifest)
    require(schedule["execution_sha256"] == executed["execution_sha256"] == execution_sha
            and schedule["plan_sha256"] == executed["plan_sha256"] == frozen["plan_sha256"] == digest(plan_raw)
            and file_hash(development / "manifest.json") == frozen["development_sha256"]
            and all(executed[name] == frozen[name] for name in ("native_sha256", "models_sha256", "worker_sha256", "device"))
            and executed.get("remaining_job_processes") == 0,
            "execution does not match the frozen artifacts or did not release its process tree")
    root = verify_partition(development, "comparison")
    records = read(root / "corpus.public.json")
    labels = wiki_labels(root / "development.truth.json")
    expected = forecast(plan)
    require([(row["block"], row["arm"]) for row in schedule["offers"]] == expected,
            "executed planned-offer ledger differs from the profile")
    if (run / "grid.json").is_file():
        report = regenerate(run, records, labels, contrasts=FINAL_CONTRASTS)
        if (run / "report-offline.json").is_file():
            require(encode(report) == (run / "report-offline.json").read_bytes(), "independent regeneration differs")
        verified = {(row["block"], row["arm"]): row for row in report["cells"]}
        require(list(verified) == expected and not report["integrity"]["unverified_cells"], "invalid measured grid or replay")
        scores = {}
        for pair in report["paired"]:
            for arm, side in zip(pair["compare"], ("base", "candidate"), strict=True):
                if pair[side] is not None:
                    scores[pair["block"], arm] = pair[side]
    else:
        verified, scores = {}, {}
    observations = []
    for block, arm in expected:
        cell = verified.get((block, arm), {})
        common = dict(block=block, arm=arm, status=cell.get("status", "omitted"), offered=1)
        score = scores.get((block, arm))
        if score is None:
            observations.append(common | dict.fromkeys(ENDPOINTS + ("pairs", "reader_calls", "reader_cuda_ns")))
            continue
        path = run / cell["key"]
        terminal, = read(path / "trace.json")["rows"]
        approved = terminal["outcome"] == "published"
        ambiguous = approved and score["ambiguous"]
        semantic_harm = approved and (score["correct"] is False or score["complete"] is False)
        attempts = terminal["attempts"]
        physical_calls = sum("reused_sha256" not in reply for attempt in attempts for reply in attempt.get("reader", ()))
        cuda = None if physical_calls != terminal["used"].get("reader_calls", 0) else score["reader_cuda_stream_ns"]
        observations.append(common | dict(strict_publication=int(approved), global_strict_success=None if ambiguous else int(score["success"]),
                    application_success=None if ambiguous else int(score["application_success"]),
                    semantic_harm=None if ambiguous else int(semantic_harm), pairs=terminal["used"].get("pairs", 0),
                    reader_calls=terminal["used"].get("reader_calls", 0), reader_cuda_ns=cuda,
                    edits=cell["observed_edits"], stale_attempts=sum(outcome == "stale_frontier" for outcome in score["attempt_outcomes"]),
                    reused_pairs=score["reused_pairs"], reused_reader_calls=score["reused_reader_calls"],
                    terminal=terminal["outcome"], trace_sha256=file_hash(path / "trace.json"),
                    seal_sha256=file_hash(path / "sealed.json")))
    return dict(schema=1, purpose="exposed-controlled-development-only", source_execution_commit=executed["source_revision"],
                tested_source_commit=frozen["source_revision"], execution_sha256=execution_sha, model_wall_ns=executed["model_job_elapsed_ns"],
                status="complete" if all(row["status"] == "complete/audited" for row in observations) else "partial",
                observations=observations)


def tables(package, plan):
    observations = package["observations"]
    require(type(package["schema"]) is int and package["schema"] == 1 and package["purpose"] == "exposed-controlled-development-only"
            and type(package["model_wall_ns"]) is int and 0 <= package["model_wall_ns"] <= plan["model_wall_seconds"] * 10**9
            and [(row["block"], row["arm"]) for row in observations] == forecast(plan), "invalid development release or offer coverage")
    by_arm, indexed = defaultdict(list), {}
    for row in observations:
        require(type(row["offered"]) is int and row["offered"] == 1, "invalid offered count")
        cells = ENDPOINTS + ("pairs", "reader_calls", "reader_cuda_ns")
        if row["status"] == "complete/audited":
            require(all(row[key] is None or type(row[key]) is int and row[key] in (0, 1) for key in ENDPOINTS)
                    and type(row["strict_publication"]) is int and PIN.fullmatch(row["trace_sha256"])
                    and PIN.fullmatch(row["seal_sha256"]) and all(
                        (row[key] or 0) <= row["strict_publication"] for key in ENDPOINTS), "endpoint contradicts publication")
            require(all(type(row[key]) is int and row[key] >= 0 for key in ("pairs", "reader_calls", "reused_pairs", "reused_reader_calls"))
                    and (row["reader_cuda_ns"] is None or type(row["reader_cuda_ns"]) is int and row["reader_cuda_ns"] >= 0),
                    "physical work must be nonnegative")
        else:
            require(row["status"] in {"partial", "omitted"} and all(row[key] is None for key in cells),
                    "incomplete offers cannot contribute measured outcomes")
        by_arm[row["arm"]].append(row)
        indexed[row["block"], row["arm"]] = row
    arms = []
    for name, rows in sorted(by_arm.items()):
        arms.append(dict(arm=name, offered=len(rows), audited=sum(row["status"] == "complete/audited" for row in rows),
                         **{key: dict(observed=sum(row[key] is not None for row in rows),
                                      total=sum(row[key] for row in rows if row[key] is not None)) for key in cells}))
    pairs = []
    for before, after in FINAL_CONTRASTS:
        matched = [(indexed[block["id"], before], indexed[block["id"], after]) for block in plan["blocks"]]
        endpoints = [(a["global_strict_success"], b["global_strict_success"]) for a, b in matched]
        changes = [y - x for x, y in endpoints if x is not None and y is not None]
        costs = [(a["reader_cuda_ns"], b["reader_cuda_ns"]) for a, b in matched]
        complete_costs = all(a is not None and b is not None for a, b in costs)
        n = len(matched)
        pairs.append(dict(reference=before, candidate=after, offered_pairs=n, complete_pairs=len(changes),
                          wins=changes.count(1), losses=changes.count(-1), ties=changes.count(0),
                          delta=sum(changes) / len(changes) if changes else None,
                          lower=sum((y or 0) - (x if x is not None else 1) for x, y in endpoints) / n,
                          upper=sum((y if y is not None else 1) - (x or 0) for x, y in endpoints) / n,
                          reader_cuda_delta_ns=sum(b - a for a, b in costs) if complete_costs else None,
                          reader_cuda_ratio=sum(b for a, b in costs) / sum(a for a, b in costs)
                          if complete_costs and any(a for a, _ in costs) else None))
    return dict(arms=arms, pairs=pairs, decision="descriptive only; previously exposed controlled histories")


def csv_bytes(rows):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=sorted({key for row in rows for key in row}), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def render_plot(path, arms):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    with plt.rc_context({"svg.hashsalt": "final-development-v1", "svg.fonttype": "none", "font.family": "DejaVu Sans"}):
        fig, ax = plt.subplots(figsize=(7.2, 3.5), layout="constrained")
        labels = [f"{row['arm']} ({row['reader_cuda_ns']['observed']}/{row['offered']} observed)" for row in arms]
        seconds = [row["reader_cuda_ns"]["total"] / 10**9 if row["reader_cuda_ns"]["observed"] else 0 for row in arms]
        ax.barh(labels, seconds, color="#245a76")
        ax.invert_yaxis()
        ax.set_xlabel("Observed physical reader GPU time (seconds)")
        ax.set_title("Controlled development histories · sums of observed offers")
        ax.grid(axis="x", alpha=0.25)
        fig.savefig(path, metadata={"Date": None})
        plt.close(fig)
    path.write_bytes(b"\n".join(line.rstrip() for line in path.read_bytes().splitlines()) + b"\n")


def exhibit(out, package, plan):
    summary = tables(package, plan)
    (out / "observations.json").write_bytes(encode(package))
    (out / "tables.json").write_bytes(encode(summary))
    (out / "offers.csv").write_bytes(csv_bytes(package["observations"]))
    (out / "pairs.csv").write_bytes(csv_bytes(summary["pairs"]))
    render_plot(out / "reader-work.svg", summary["arms"])
    report = ["# Bounded strict-retry development results", "", f"Decision remains **{summary['decision']}**.",
              "", "Every planned offer remains in the denominator. CUDA totals use physical reader work with an available measurement.",
              "", "| Arm | Audited / offered | Strict publication | Global strict support | Physical reader calls | Reader CUDA s |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for row in summary["arms"]:
        report.append(f"| {row['arm']} | {row['audited']}/{row['offered']} | {row['strict_publication']['total']}/{row['strict_publication']['observed']} | "
                      f"{row['global_strict_success']['total']}/{row['global_strict_success']['observed']} | {row['reader_calls']['total']} | "
                      f"{row['reader_cuda_ns']['total'] / 10**9:.3f} |")
    report += ["", "[Offer observations and trace commitments](observations.json) · [Paired estimates and bounds](pairs.csv) · [Reader work figure](reader-work.svg)", ""]
    (out / "report.md").write_bytes("\n".join(report).encode())


def verify(out, expected=None):
    manifest = read(out / "manifest.json")
    require((not expected or file_hash(out / "manifest.json") == expected) and manifest["schema"] == 1
            and set(manifest["files"]) == FILES and {path.name for path in out.iterdir()} == FILES | {"manifest.json"},
            "portable release scope or authenticated digest differs")
    require(all(not (out / name).is_symlink() and file_hash(out / name) == pin for name, pin in manifest["files"].items()),
            "portable release file digest differs")
    package = read(out / "observations.json")
    with TemporaryDirectory() as scratch:
        path = Path(scratch)
        exhibit(path, package, read(FINAL_PLAN))
        for name, pin in manifest["files"].items():
            require(file_hash(path / name) == pin, f"sealed output does not regenerate: {name}")
    return dict(status=package["status"], outer_digest="PASS" if expected else "UNVERIFIABLE",
                independent_truth="UNVERIFIABLE", raw_trace_replay="UNVERIFIABLE")


def qualification(run, development, execution_manifest, observations, out):
    capture = out / "capture"
    partition = out / "development"
    value = project(run or capture, development or partition, execution_manifest)
    executed = read((run or capture) / "execution.json")
    require(value["status"] == "complete" and len(value["observations"]) == 15
            and executed["exit_code"] == executed["offline_exit_code"] == 0
            and 0 < value["model_wall_ns"] <= executed["elapsed_ns"] <= 3450 * 10**9
            and encode(value) == observations.read_bytes(), "dedicated qualification differs from the published audited observations")
    receipt = out / "qualification-replay.json"
    if run is None:
        require(encode(value) == receipt.read_bytes(), "dedicated qualification receipt changed")
        return
    out.mkdir()
    files = ["execution.json", "planned.json", "grid.json", "report-offline.json"]
    for row in value["observations"]:
        files.extend(f"{row['block']}-{row['arm']}/{name}" for name in (*CELL_MEMBERS, "sealed.json", "score.json"))
    inputs = ["manifest.json", *(f"comparison/{name}" for name in
                                 ("census.json", "corpus.public.json", "development.public.json", "development.truth.json"))]
    for origin, target, members in ((run, capture, files), (development, partition, inputs)):
        for name in members:
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            copyfile(origin / name, path)
    with receipt.open("xb") as stream:
        stream.write(encode(value))
    qualification(None, None, execution_manifest, observations, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify", action="store_true")
    group.add_argument("--run", type=Path)
    group.add_argument("--verify-qualification", action="store_true")
    parser.add_argument("--development", type=Path)
    parser.add_argument("--execution-manifest", type=Path)
    parser.add_argument("--published-observations", type=Path)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args()
    if args.published_observations or args.verify_qualification:
        require(args.execution_manifest and args.published_observations and (args.verify_qualification or args.run and args.development),
                "qualification replay needs its published execution manifest and observation pins")
        qualification(args.run, args.development, args.execution_manifest, args.published_observations, args.out)
        return
    if args.run:
        require(args.development and args.execution_manifest, "export requires authorized raw, development and execution inputs")
        package = project(args.run, args.development, args.execution_manifest)
        args.out.mkdir(parents=True, exist_ok=False)
        exhibit(args.out, package, read(FINAL_PLAN))
        (args.out / "manifest.json").write_bytes(encode(dict(schema=1, files={name: file_hash(args.out / name) for name in FILES})))
    print(json.dumps(verify(args.out, args.expected_sha256), indent=2))


if __name__ == "__main__":
    main()
