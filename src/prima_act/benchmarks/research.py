"""Acquire and reverify the public release inputs for PRIMA-ACT research."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from time import monotonic, perf_counter_ns, sleep
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from . import datasets
from .data import file_hash
from .quick_process import NS, atomic_json, atomic_text, run_owned


CARDS = {
    "beir/scifact.zip": ("B04",), "beir/nfcorpus.zip": ("B04",), "beir/fiqa.zip": ("B04",),
    "hotpotqa": ("B05",), "musique": ("B05",), "versionqa-software": ("B08a",),
    "versionqa-legal": ("B08a",), "longmemeval": ("B08b",),
    "wikifactdiff": ("B02", "B07", "B09", "B10", "B11", "Calibration"),
}


def capture(root, selected, *, online, seconds, storage_bytes, deadline=None, checkpoint=None):
    """Check every selected file against release pins, even after a per-file failure."""
    root = root.resolve()
    download_deadline = deadline if deadline is not None else monotonic() + seconds
    results = {}
    for name, (url, method, expected, provenance) in sorted(datasets.sources().items()):
        cards = CARDS.get(name) or CARDS[name.split("/", 1)[0]]
        if selected and not set(cards).intersection(selected):
            continue
        row = dict(cards=cards, url=url, **provenance, pin=dict(method=method, value=expected),
                   redistribution="upstream only in the readiness report", expected=1, present=0,
                   located="NOT RUN", acquired="NOT RUN", hash_verified="NOT RUN", bytes=None, sha256=None,
                   verified_utc=None, problem=None)
        results[name] = row
    if checkpoint:
        checkpoint(results)
    for name, row in results.items():
        if deadline is not None and monotonic() >= deadline:
            break
        path = root / name
        url, method, expected = row["url"], row["pin"]["method"], row["pin"]["value"]
        if checkpoint:
            row["hash_verified"] = "RUNNING"
            checkpoint(results)
        try:
            require(path.resolve().is_relative_to(root) and not path.is_symlink(), "asset path escapes its root")
            if online and not path.exists():
                require(storage_bytes > 0, "acquisition storage budget exhausted")
                root.mkdir(parents=True, exist_ok=True)
                for attempt in range(3):
                    try:
                        datasets.fetch(path, url, method, expected,
                                       max_bytes=min(storage_bytes, shutil.disk_usage(root).free), deadline=download_deadline)
                        break
                    except OSError:
                        if attempt == 2 or monotonic() + 2**attempt >= download_deadline:
                            raise
                        sleep(2**attempt)
                storage_bytes -= path.stat().st_size
            if not path.is_file():
                row.update(located="BLOCKED", acquired="BLOCKED", hash_verified="NOT RUN", problem="pinned release file is missing")
                continue
            row.update(located="PASS", acquired="PASS", present=1, bytes=path.stat().st_size)
            row["sha256"] = file_hash(path)
            observed = row["sha256"] if method == "sha256" else datasets.checksum(path, method)
            row["verified_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            require(observed == expected, "pinned release checksum differs")
            row["hash_verified"] = "PASS"
        except ValueError as exc:
            row.update(hash_verified="FAIL", problem=str(exc).split(":", 1)[0])
        except TimeoutError:
            row.update(hash_verified="PARTIAL", problem="acquisition deadline reached")
        except OSError as exc:
            row.update(hash_verified="FAIL", problem=f"{type(exc).__name__}, OS error {exc.errno}")
        finally:
            if checkpoint:
                checkpoint(results)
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


@contextmanager
def output_lease(output):
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".acquisition.lock").open("a+b") as lease:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BlockingIOError("another acquisition operation owns the output directory") from exc
        yield


def supervise(options, entered):
    directory = options.output.resolve() / "attempts" / uuid4().hex
    directory.mkdir(parents=True, exist_ok=False)
    manifest = directory / "execution.json"
    deadline = entered + options.seconds * NS
    record = dict(schema=1, mode=options.mode, selected_cards=options.card, hard_wall_seconds=options.seconds, deadline_ns=deadline)
    atomic_json(manifest, dict(record, status="running"))
    print(f"Acquisition attempt {directory}", flush=True)
    log, error_log = (directory / f"{name}.log" for name in ("stdout", "stderr"))
    stop = (directory / "stop-requested").is_file
    usage, code = {}, None
    try:
        code = run_owned([sys.executable, "-Bu", "-m", "prima_act.benchmarks.research", *sys.argv[1:],
                          "--watchdog-dir", directory], deadline, log,
                         error_log=error_log, env=os.environ | {"PYTHONIOENCODING": "utf-8"},
                         cancelled=stop, usage=usage)
        status = "exited" if code not in (None, 124) else "operator_stop" if stop() else "deadline"
    except KeyboardInterrupt:
        status = "operator_stop"
    except OSError as exc:
        status = "launch_failed"
        record["error"] = str(exc)
    if usage.get("remaining_job_processes") != 0 and status != "launch_failed":
        status = "cleanup_unverified"
    atomic_json(manifest, dict(record, status=status, exit_code=code, elapsed_ns=perf_counter_ns() - entered, **usage))
    if status in {"deadline", "operator_stop"}:
        for filename, field in (("public-inputs-progress.json", "hash_verified"), ("readiness-progress.json", "status")):
            path = directory / filename
            if path.is_file():
                rows = read_json(path.read_bytes())
                for row in rows.values():
                    if row[field] == "RUNNING":
                        row.update({field: "PARTIAL", "interruption": status})
                atomic_json(path, rows)
    for path, channel in ((log, sys.stdout), (error_log, sys.stderr)):
        if path.is_file():
            print(path.read_text(encoding="utf-8", errors="replace"), file=channel, end="")
    return code if status == "exited" else 124 if status == "deadline" else 1


def main():
    entered = perf_counter_ns()
    from .research_workflow import STAGES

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
    parser.add_argument("--watchdog-dir", type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if min(options.seconds, options.storage_bytes, options.preparation_seconds, options.model_seconds) < 0:
        parser.error("budgets must be nonnegative")
    if bool(options.archive) != bool(options.archive_sha256):
        parser.error("private archive import needs --archive and --archive-sha256")
    if bool(options.study_attestation) != bool(options.study_attestation_sha256):
        parser.error("scoped study verification needs its attestation and trusted digest")
    if bool(options.exposure_registry) != bool(options.development_use_journal):
        parser.error("protected transfer verification needs its registry and use journal")
    if os.name == "nt" and not options.watchdog_dir:
        return supervise(options, entered)
    remaining = options.seconds - (perf_counter_ns() - entered) / NS
    if options.watchdog_dir:
        request = read_json((options.watchdog_dir / "execution.json").read_bytes())
        remaining = min(remaining, (request["deadline_ns"] - perf_counter_ns()) / NS - 0.5)
    try:
        with output_lease(options.output):
            return execute(options, monotonic() + max(0, remaining))
    except BlockingIOError:
        parser.error("another acquisition operation owns the output directory")


def execute(options, deadline):
    from ..project import project_root
    from .research_assurance import open_attestation
    from .research_workflow import STAGES, assess

    project = project_root()
    output = options.output.resolve()
    path = output / "public-inputs.json"
    workflow = output / "readiness.json"
    progress = options.watchdog_dir or output
    history = output / "receipts"
    saved = None
    if not options.public_only and options.mode in {"Report", "Resume"} and workflow.exists():
        verified = read_json(workflow.read_bytes())
        require(verified["sha256"] == digest(encode(verified["record"])), "workflow receipt differs")
        saved = verified["record"]
    if options.mode != "Report" and options.study_attestation:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
        attestation, _ = open_attestation(options.study_attestation, options.study_attestation_sha256, revision)
        scope = attestation["scope"]
        require(set(scope) <= set(STAGES) and set(options.card or scope) <= set(scope),
                "readiness request includes panels outside the attested scope")
        options.card = options.card or scope
    if options.mode == "Report":
        if saved:
            expected = saved["public_input_sha256"]
            require(type(expected) is str and re.fullmatch("[0-9a-f]{64}", expected), "invalid workflow public input digest")
            snapshot = history / f"{expected}.json"
            rows = receipt(snapshot if snapshot.is_file() else path)
            require(expected == digest(encode(rows)), "workflow public input receipt differs")
        else:
            rows = receipt(path)
    else:
        if options.mode == "Resume" and saved and "checked_cards" in saved:
            require(options.device == saved["device"] and options.study_attestation_sha256 == saved["attestation_sha256"]
                    and (not options.card or set(options.card) == set(saved["checked_cards"])),
                    "resume inputs differ from the previous readiness scope")
            options.card = options.card or saved["checked_cards"]
        rows = refresh_inputs(options, path, progress, history, deadline)
    if rows is None:
        return 124
    report = render(rows)
    atomic_text(output / "public-inputs.md", report)
    print(report, end="")
    failed = not rows or any(row["hash_verified"] != "PASS" for row in rows.values())
    if options.public_only:
        return 2 if failed else 0
    if options.mode == "Report":
        require(saved is not None, "missing workflow receipt")
        record = saved
    else:
        record = assess(options, rows, project, deadline=deadline,
                        checkpoint=lambda stages: atomic_json(progress / "readiness-progress.json", stages))
        if monotonic() >= deadline:
            return 124
        value = dict(record=record, sha256=digest(encode(record)))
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
    atomic_text(output / "readiness.md", report)
    print(report, end="")
    return 2 if (failed and rows) or any(stage["status"] != "PASS" for stage in record["stages"].values()) else 0


def refresh_inputs(options, path, progress, history, deadline):
    if options.mode == "Resume" and path.is_file():
        receipt(path)
    online = options.mode in {"All", "Resume"} and not options.offline
    if not online:
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1")
    rows = capture(options.data, options.card, online=online, seconds=options.seconds,
                   storage_bytes=options.storage_bytes, deadline=deadline,
                   checkpoint=lambda rows: atomic_json(progress / "public-inputs-progress.json", rows))
    if monotonic() >= deadline:
        return None
    value = dict(schema=1, kind="public-release-inputs", files=rows, sha256=digest(encode(rows)))
    history.mkdir(exist_ok=True)
    atomic_json(history / f"{value['sha256']}.json", value)
    atomic_json(path, value)
    return rows


if __name__ == "__main__":
    raise SystemExit(main())
