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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("All", "Verify", "Resume", "Report"))
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--output", type=Path, default=Path("runs/research-acquisition"))
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--card", action="append", choices=sorted({card for cards in CARDS.values() for card in cards}))
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--storage-bytes", type=int, default=8 * 1024**3)
    options = parser.parse_args()
    if min(options.seconds, options.storage_bytes) < 0:
        parser.error("budgets must be nonnegative")
    output = options.output.resolve()
    path = output / "public-inputs.json"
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
    return 2 if any(row["hash_verified"] != "PASS" for row in rows.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
