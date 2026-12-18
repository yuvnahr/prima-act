"""Verify and package one private copy of the exploratory VM run."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
from shutil import disk_usage

from ..wire import require
from .data import file_hash
from .paired_design import NINE_ARMS
from .pilot import PUBLIC_OUTPUT_CAP, SEEDS
from .quick_process import atomic_json
from .report import audit_stage_artifacts, budget_stop, read
from .research_archive import write_archive


def blocks(name, count):
    return [name, *(f"{name}-{i}" for i in range(1, count))]


# Each entry is one category of the sequential suite, not a held-out result.
CORE = {
    "B00": ["B00"], "B01": ["B01"], "B02": ["B02", "B02-Audit"], "B03": ["B03"],
    **{name: ["Dev-" + name] for name in (
        "B04-scifact", "B04-nfcorpus", "B04-fiqa", "B05", "B05-MuSiQue",
        "B08b")},
    "B06": ["B06-Controlled", "Controlled-Audit"],
    "B07": blocks("Dev-B07", 16),
    "B08a-Software": blocks("Dev-B08a-Software", 4), "B08a-Legal": blocks("Dev-B08a-Legal", 3),
    **{card: blocks("Dev-" + card, len(SEEDS)) for card in ("B09", "B10", "B11")},
}
CERT = "Dev-certificate-dev-v1-"
REUSE = blocks("Dev-Reuse", 16)
EXTRA = {"Development", "DevelopmentSources", "Dev-Calibration", "ModelCheck", "Models-Alternate", "Report",
         "Delivery-Check", *REUSE,
         *(CERT + unit for unit in ("core", "gate", "depth", "admission", "refresh", "drift", "policies", "corpus")),
         *blocks(CERT + "stress", 6)}
EXPECTED = EXTRA.union(*CORE.values())
COUNTS = {"B02": ("distinct_units", 128), "B06-Controlled": ("cases", 640), "Dev-Calibration": ("groups", 512),
          "Dev-B04-scifact": ("queries", 302), "Dev-B04-nfcorpus": ("queries", 323),
          "Dev-B04-fiqa": ("queries", 648), "Dev-B05": ("offered", 200), "Dev-B05-MuSiQue": ("groups", 100),
          "Dev-B08b": ("histories", 413),
          **{stage: ("queries", n) for domain, sizes in (("Software", (198, 105, 179, 78)), ("Legal", (105, 198, 198)))
             for stage, n in zip(CORE["B08a-" + domain], sizes, strict=True)}}


def verify_grids(artifacts):
    primary_groups = None
    for card in ("B07", "Reuse", "B09", "B10", "B11"):
        counts = defaultdict(Counter)
        planned = REUSE if card == "Reuse" else CORE[card]
        stages = [s for s in planned if s in artifacts]
        if not stages:
            require(card not in ("B07", "Reuse"), "missing main comparison")
            continue
        require(stages == planned[:len(stages)], f"{card} has missing intermediate shards")
        for stage in stages:
            result = read(artifacts[stage])
            grid = read(artifacts[stage].parent / "grid.json")
            cells = result["cells"]
            require(grid and len({s["key"] for s in grid}) == len(grid) and
                    [(c["key"], c["arm"], c["seed"], c["offered"]) for c in cells] ==
                    [(s["key"], s["arm_name"], s["seed"], len(s["demands"])) for s in grid],
                    f"{stage} incomplete grid")
            if card == "B11":
                require(result.get("alternate_model"), "B11 alternate reader did not run")
            for spec in grid:
                arm = spec["arm_name"]
                if card == "B09":
                    arm = (arm, spec["settings"]["load_multiple"], spec["settings"]["deadline_multiple"])
                counts[spec["seed"], arm].update(row["group"] for row in spec["demands"])
        arms = {arm for _, arm in counts}
        if card == "B07":
            expected = {"A", "B", "C", "D"}
            if read(artifacts["B02"])["selected_fixed"] != "full100":
                expected.add("Full100")
            require(arms == expected, "incomplete primary arms")
        elif card == "Reuse":
            require(arms == NINE_ARMS.keys(), "incomplete reuse policies")
        else:
            require(len(arms) == (18 if card == "B09" else 11), f"incomplete {card} controls")
        groups = next(iter(counts.values()))
        primary = card in ("B07", "Reuse")
        seeds = SEEDS if primary else SEEDS[:len(stages)]
        require(len(groups) == (64 * len(stages) if primary else 128) and set(groups.values()) == {1}
                and set(counts) == {(seed, arm) for seed in seeds for arm in arms}
                and all(group == groups for group in counts.values()), f"{card} group or repeat coverage differs")
        if card == "B07":
            primary_groups = groups
        if card == "Reuse":
            require(groups == primary_groups, "reuse and primary populations differ")


def verify_run(run, rows):
    require(not (run / "logs/launcher-error.log").exists(), "PowerShell launcher failed")
    require(len({r["id"] for r in rows}) == len(rows), "duplicate stage IDs")
    artifacts = audit_stage_artifacts(run, rows)
    complete = {r["id"] for r in rows if r["status"] == "complete/audited" and r["id"] in artifacts}
    missing = EXPECTED - complete
    # Only a documented budget stop can yield a limited archive. An arbitrary
    # missing receipt, failed stage or unpaired main comparison is an error.
    stopped = {r["id"] for r in rows if budget_stop(r) or
               (r["status"], r.get("reason")) == ("deferred", "insufficient time for another pair")}
    allowed = {s for s in stopped if s.startswith("Dev-") or s == "DevelopmentSources"}
    require(missing <= allowed, "missing or unfinished stages: " + ", ".join(sorted(missing)))
    require(all(r["status"] in ("complete/audited", "deferred") or r["id"] in allowed for r in rows),
            "unfinished setup or run stage")
    artifacts = {key: path for key, path in artifacts.items() if key in complete}
    pilot = read(artifacts["B02"])
    delivery = read(artifacts["Delivery-Check"])
    require(delivery["passed"] and delivery["reader_output_cap"] == PUBLIC_OUTPUT_CAP
            and all(delivery["successes"][k] > 0 for k in ("fixed32", "independent")),
            "delivery preflight did not pass")
    require(pilot["distinct_units"] == (16 if delivery["p90_ns"] > 30e9 else 32 if delivery["p90_ns"] > 8e9 else 128),
            "VM pilot size differs from measured delivery time")
    require(pilot["results"][pilot["selected_fixed"]]["successful"] > 0, "pilot did not deliver")
    for name, (field, count) in COUNTS.items():
        if name in missing or name == "B02":
            continue
        require(read(artifacts[name])[field] == count, f"{name} expected {count} {field}")
    for name in EXPECTED - missing:
        if not name.startswith("Dev-"):
            continue
        result = read(artifacts[name])
        require(result["purpose"] == "development_only", f"{name} scope mismatch")
        if name.startswith(CERT):
            require(result["integrity"]["incomplete_cells"] == 0, f"{name} incomplete cells")
        if name.startswith("Dev-B04-"):
            require(result["timed_queries"] == result["queries"], f"{name} timing incomplete")
    for card, size in (("B08a-Software", 560), ("B08a-Legal", 501), ("B08b", 413)):
        stages = [stage for stage in CORE[card] if stage in complete]
        ids = [key for stage in stages for key in read(artifacts[stage])["ids"]]
        require(len(set(ids)) == len(ids) == sum(COUNTS[s][1] for s in stages) <= size,
                f"{card} repeated or missing questions")
    # A deadline in the last reuse batch cannot invalidate earlier matched batches.
    # Never count the unpaired historical tail or accept an interrupted first pair.
    timed_out = {r["id"] for r in rows if budget_stop(r)}
    for i, stage in enumerate(REUSE[1:], 1):
        if stage in timed_out and CORE["B07"][i] in artifacts:
            require(not complete.intersection(REUSE[i+1:] + CORE["B07"][i+1:]), "interrupted nonterminal pair")
            del artifacts[CORE["B07"][i]]
    verify_grids(artifacts)
    report = read(artifacts["Report"])
    require(report["scope"] == "exploratory_development" and report["independent_review"] is False,
            "unexpected report scope")
    require({"development_panels.csv", "development_cells.csv", "development_methods.csv", "development_pairs.csv",
             "stages.csv"} <= report["exhibit_sha256"].keys(),
            "missing analysis tables")
    for name, pin in report["exhibit_sha256"].items():
        require(Path(name).name == name and file_hash(run / "report/exhibits" / name) == pin,
                f"report exhibit changed: {name}")
    return sorted(missing)


def export(run):
    run = run.resolve()
    rows = read(run / "matrix.json")
    problem, missing = None, []
    try:
        missing = verify_run(run, rows)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        problem = str(exc)
    status = "incomplete" if problem is not None else "limited" if missing else "complete"
    destination = run.with_name(run.name + (".zip" if status == "complete" else f".{status}.zip"))
    require(not destination.exists(), f"archive already exists: {destination}")
    done = {row["id"] for row in rows if row["status"] == "complete/audited"}
    atomic_json(run / "completion.json", dict(status=status, scope="exploratory_development", independent_review=False,
                                              categories=CORE, unfinished=sorted(EXPECTED - done),
                                              paired_groups=64 * sum(a in done and b in done for a, b in zip(CORE["B07"], REUSE)),
                                              reason=problem))
    files = {}
    for directory, dirs, names in run.walk(on_error=raise_walk_error):
        if directory == run / "fixtures":
            # Disposable Python environment and extracted copies of the two retained source ZIPs.
            dirs[:] = [name for name in dirs if name != "venv" and not (
                name in ("candidate", "baseline") and (directory / f"{name}.zip").is_file())]
        for name in dirs + names:
            path = directory / name
            require(not path.is_symlink() and not path.is_junction(), "external link in run directory")
        for name in names:
            path = directory / name
            files[path.relative_to(run).as_posix()] = path
    sha, count = write_archive(destination, run.name, files, disk_usage(run.parent).free)
    checksum = destination.with_suffix(".zip.sha256")
    checksum.write_text(f"{sha}  {destination.name}\n", encoding="ascii")
    print(f"Verified {count} files in {destination}\nSHA-256: {checksum}", flush=True)
    if problem is not None:
        print(f"Incomplete run: {problem}", flush=True)
    return problem is None


def raise_walk_error(error):
    raise error


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    raise SystemExit(0 if export(parser.parse_args().run) else 1)
