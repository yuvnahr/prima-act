"""Acquire and reverify the public release inputs for PRIMA-ACT research."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
from time import monotonic, sleep

from ..wire import digest, encode, read_json, require
from . import datasets
from .data import file_hash
from .quick_process import atomic_json


CARDS = {
    "beir/scifact.zip": ("B04",), "beir/nfcorpus.zip": ("B04",), "beir/fiqa.zip": ("B04",),
    "hotpotqa": ("B05",), "musique": ("B05",), "versionqa-software": ("B08a",),
    "versionqa-legal": ("B08a",), "longmemeval": ("B08b",),
    "wikifactdiff": ("B02", "B07", "B09", "B10", "B11", "Calibration"),
}


def capture(root, selected, *, online, seconds, storage_bytes):
    """Check every selected file against release pins, even after a per-file failure."""
    root = root.resolve()
    deadline = monotonic() + seconds
    results = {}
    for name, (url, method, expected, provenance) in sorted(datasets.sources().items()):
        cards = CARDS.get(name) or CARDS[name.split("/", 1)[0]]
        if selected and not set(cards).intersection(selected):
            continue
        path = root / name
        row = dict(cards=cards, url=url, **provenance, pin=dict(method=method, value=expected),
                   redistribution="upstream only in the readiness report", expected=1, present=0,
                   located="NOT RUN", acquired="NOT RUN", hash_verified="NOT RUN", bytes=None, sha256=None,
                   verified_utc=None, problem=None)
        results[name] = row
        try:
            require(path.resolve().is_relative_to(root) and not path.is_symlink(), "asset path escapes its root")
            if online and not path.exists():
                require(storage_bytes > 0, "acquisition storage budget exhausted")
                root.mkdir(parents=True, exist_ok=True)
                for attempt in range(3):
                    try:
                        datasets.fetch(path, url, method, expected,
                                       max_bytes=min(storage_bytes, shutil.disk_usage(root).free), deadline=deadline)
                        break
                    except OSError:
                        if attempt == 2 or monotonic() + 2**attempt >= deadline:
                            raise
                        sleep(2**attempt)
                storage_bytes -= path.stat().st_size
            if not path.is_file():
                row.update(located="BLOCKED", acquired="BLOCKED", problem="pinned release file is missing")
                continue
            row.update(located="PASS", acquired="PASS", present=1, bytes=path.stat().st_size)
            row["sha256"] = file_hash(path)
            observed = row["sha256"] if method == "sha256" else datasets.checksum(path, method)
            row["verified_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            require(observed == expected, "pinned release checksum differs")
            row["hash_verified"] = "PASS"
        except ValueError as exc:
            row.update(hash_verified="FAIL", problem=str(exc).split(":", 1)[0])
        except OSError as exc:
            row.update(hash_verified="FAIL", problem=f"{type(exc).__name__}, OS error {exc.errno}")
    return results


def render(rows):
    verified = sum(item["hash_verified"] == "PASS" for item in rows.values())
    lines = ["# Public release input verification", "", f"{verified}/{len(rows)} selected files match release pins.", "",
             "Checks read file bytes. Eligibility, content parsing, live execution and scientific readiness are separate gates.",
             "", "| Asset | Present | Pin | Detail |", "| --- | --- | --- | --- |"]
    lines.extend(f"| {name} | {row['present']}/{row['expected']} | {row['hash_verified']} | {row['problem'] or ''} |"
                 for name, row in sorted(rows.items()))
    return "\n".join(lines) + "\n"


def receipt(path):
    value = read_json(path.read_bytes())
    require(value["schema"] == 1 and value["kind"] == "public-release-inputs"
            and value["sha256"] == digest(encode(value["files"])), "public asset receipt differs")
    return value["files"]


def main():
    from .research_workflow import STAGES, assess

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("All", "Verify", "Resume", "Report"))
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--output", type=Path, default=Path("runs/research-acquisition"))
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--card", action="append", choices=STAGES)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--storage-bytes", type=int, default=8 * 1024**3)
    parser.add_argument("--preparation-seconds", type=int, default=600)
    parser.add_argument("--model-seconds", type=int, default=1500)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--worker-python", type=Path, default=Path(".model-venv/Scripts/python.exe"))
    parser.add_argument("--run-root", type=Path, default=Path("runs"))
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--archive-sha256")
    parser.add_argument("--public-only", action="store_true")
    parser.add_argument("--study-attestation", type=Path)
    parser.add_argument("--study-attestation-sha256")
    parser.add_argument("--exposure-registry", type=Path)
    parser.add_argument("--development-use-journal", type=Path)
    options = parser.parse_args()
    if min(options.seconds, options.storage_bytes, options.preparation_seconds, options.model_seconds) < 0:
        parser.error("budgets must be nonnegative")
    if bool(options.archive) != bool(options.archive_sha256):
        parser.error("private archive import needs --archive and --archive-sha256")
    if bool(options.study_attestation) != bool(options.study_attestation_sha256):
        parser.error("scoped study verification needs its attestation and trusted digest")
    if bool(options.exposure_registry) != bool(options.development_use_journal):
        parser.error("protected transfer verification needs its registry and use journal")
    output = options.output.resolve()
    path = output / "public-inputs.json"
    workflow = output / "readiness.json"
    saved = None
    if not options.public_only and options.mode in {"Report", "Resume"} and workflow.exists():
        verified = read_json(workflow.read_bytes())
        require(verified["sha256"] == digest(encode(verified["record"])), "workflow receipt differs")
        saved = verified["record"]
    if options.mode == "Report":
        rows = receipt(path)
    else:
        if options.mode == "Resume" and path.is_file():
            receipt(path)
        online = options.mode in {"All", "Resume"} and not options.offline
        if not online:
            os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1")
        rows = capture(options.data, options.card, online=online, seconds=options.seconds,
                       storage_bytes=options.storage_bytes)
        output.mkdir(parents=True, exist_ok=True)
        value = dict(schema=1, kind="public-release-inputs", files=rows, sha256=digest(encode(rows)))
        history = output / "receipts"
        history.mkdir(exist_ok=True)
        atomic_json(history / f"{value['sha256']}.json", value)
        atomic_json(path, value)
    report = render(rows)
    (output / "public-inputs.md").write_text(report, encoding="utf-8", newline="\n")
    print(report, end="")
    failed = not rows or any(row["hash_verified"] != "PASS" for row in rows.values())
    if options.public_only:
        return 2 if failed else 0
    if options.mode == "Report":
        require(saved is not None and saved["public_input_sha256"] == digest(encode(rows)),
                "missing workflow receipt or its public input receipt differs")
        record = saved
    else:
        record = assess(options, rows, Path(__file__).resolve().parents[3])
        value = dict(record=record, sha256=digest(encode(record)))
        history = output / "receipts"
        atomic_json(history / f"workflow-{value['sha256']}.json", value)
        atomic_json(workflow, value)
    lines = ["# Acquisition workflow", "", "| Stage | Status |", "| --- | --- |"]
    lines.extend(f"| {name} | {stage['status']} |" for name, stage in record["stages"].items())
    if "scoped_study" in record:
        if "checked_cards" in record:
            lines.extend(["", "Checked cards are " + ", ".join(record["checked_cards"]) + "."])
        if record.get("attested_cards"):
            lines.extend(["", "The independent study covers " + ", ".join(record["attested_cards"]) + "."])
        lines.extend(["", "Verification mode is " + ("saved historical snapshot" if options.mode == "Report" else "fresh verification"),
                      "", "| Study state | Status |", "| --- | --- |"])
        lines.extend(f"| {name} | {state['status']} |" for name, state in record["scoped_study"].items())
    report = "\n".join(lines) + "\n"
    (output / "readiness.md").write_text(report, encoding="utf-8", newline="\n")
    print(report, end="")
    return 2 if (failed and rows) or any(stage["status"] != "PASS" for stage in record["stages"].values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
