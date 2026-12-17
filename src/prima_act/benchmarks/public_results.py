"""Verify and package one private copy of the exploratory VM run."""
import argparse
from pathlib import Path
from shutil import disk_usage

from ..wire import require
from .data import file_hash
from .quick_process import atomic_json
from .report import audit_stage_artifacts, read
from .research_archive import write_archive


def blocks(name, count):
    return [name, *(f"{name}-{i}" for i in range(1, count))]


# Each entry is one category of the sequential suite, not a held-out result.
CORE = {
    "B00": ["B00"], "B01": ["B01"], "B02": ["B02", "B02-Audit"], "B03": ["B03"],
    **{name: ["Dev-" + name] for name in (
        "B04-scifact", "B04-nfcorpus", "B04-fiqa", "B05", "B05-MuSiQue",
        "B08a-Software", "B08a-Legal", "B10", "B11")},
    "B06": ["B06-Controlled", "Controlled-Audit"],
    "B07": blocks("Dev-B07", 4), "B09": blocks("Dev-B09", 3), "B08b": [],
}
CERT = "Dev-certificate-dev-v1-"
EXTRA = {"Development", "DevelopmentSources", "Dev-Calibration", "ModelCheck", "Models-Alternate", "Report",
         *(CERT + unit for unit in ("core", "gate", "depth", "admission", "refresh", "drift", "policies", "corpus")),
         *blocks(CERT + "stress", 6)}
EXPECTED = EXTRA.union(*CORE.values())
COUNTS = {"B02": ("distinct_units", 128), "B06-Controlled": ("cases", 640), "Dev-Calibration": ("groups", 32),
          "Dev-B04-scifact": ("queries", 302), "Dev-B04-nfcorpus": ("queries", 323),
          "Dev-B04-fiqa": ("queries", 648), "Dev-B05": ("offered", 200), "Dev-B05-MuSiQue": ("groups", 100),
          "Dev-B08a-Software": ("queries", 57), "Dev-B08a-Legal": ("queries", 105)}


def verify_run(run, rows):
    require(not (run / "logs/launcher-error.log").exists(), "PowerShell launcher failed")
    require(len({r["id"] for r in rows}) == len(rows), "duplicate stage IDs")
    artifacts = audit_stage_artifacts(run, rows)
    complete = {r["id"] for r in rows if r["status"] == "complete/audited" and r["id"] in artifacts}
    missing = EXPECTED - complete
    require(not missing, "missing or unfinished stages: " + ", ".join(sorted(missing)))
    require(all(r["status"] in ("complete/audited", "deferred") for r in rows), "unfinished setup or run stage")
    for name, (field, count) in COUNTS.items():
        require(read(artifacts[name])[field] == count, f"{name} expected {count} {field}")
    for name in EXPECTED:
        if not name.startswith("Dev-"):
            continue
        result = read(artifacts[name])
        require(result["purpose"] == "development_only", f"{name} scope mismatch")
        if name.startswith(CERT):
            require(result["integrity"]["incomplete_cells"] == 0, f"{name} incomplete cells")
        if name.startswith(("Dev-B07", "Dev-B09", "Dev-B10", "Dev-B11")):
            grid = read(artifacts[name].parent / "grid.json")
            cells = result["cells"]
            require(grid and len(cells) == len(grid) and
                    [(c["key"], c["offered"]) for c in cells] == [(s["key"], len(s["demands"])) for s in grid],
                    f"{name} incomplete grid")
            if name == "Dev-B11":
                require(result.get("alternate_model"), "B11 alternate reader did not run")
    report = read(artifacts["Report"])
    require(report["scope"] == "exploratory_development" and report["independent_review"] is False,
            "unexpected report scope")
    require({"development_panels.csv", "development_cells.csv", "stages.csv"} <= report["exhibit_sha256"].keys(),
            "missing analysis tables")
    for name, pin in report["exhibit_sha256"].items():
        require(Path(name).name == name and file_hash(run / "report/exhibits" / name) == pin,
                f"report exhibit changed: {name}")


def export(run):
    run = run.resolve()
    rows = read(run / "matrix.json")
    problem = None
    try:
        verify_run(run, rows)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        problem = str(exc)
    status = "complete" if problem is None else "incomplete"
    destination = run.with_name(run.name + (".zip" if problem is None else ".incomplete.zip"))
    require(not destination.exists(), f"archive already exists: {destination}")
    atomic_json(run / "completion.json", dict(status=status, scope="exploratory_development", independent_review=False,
                                              categories=CORE, reason=problem))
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
