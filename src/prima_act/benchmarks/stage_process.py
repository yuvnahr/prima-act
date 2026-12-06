"""Run a Windows campaign stage under the shared Job Object watchdog."""

import argparse
from pathlib import Path

from ..wire import digest, read_json, require
from .quick_process import NS, atomic_json, monotonic_clock, run_owned


def execute(request_path):
    raw = request_path.read_bytes()
    request = read_json(raw)
    require(request.keys() == {"schema", "argv", "entered", "frequency", "boot_tick", "seconds"}
            and type(request["schema"]) is int and request["schema"] == 1
            and type(request["argv"]) is list and request["argv"] and request["argv"][0]
            and all(type(value) is str for value in request["argv"])
            and all(type(request[key]) is int for key in ("entered", "frequency", "boot_tick", "seconds"))
            and request["entered"] >= 0 and request["frequency"] > 0 and 0 < request["seconds"] <= 172800,
            "invalid owned stage request")
    prefix = request_path.stem
    folder = request_path.parent
    result = folder / f"{prefix}.execution.json"
    cancel = (folder / f"{prefix}.stop-requested").is_file
    entered = request["entered"] * NS // request["frequency"]
    clock = monotonic_clock(entered, request["boot_tick"])
    record = dict(schema=1, request_sha256=digest(raw), hard_wall_seconds=request["seconds"])
    atomic_json(result, dict(record, status="running"))
    usage = {}
    code = None
    try:
        code = run_owned(request["argv"], entered + request["seconds"] * NS, folder / f"{prefix}.stdout.log",
                         error_log=folder / f"{prefix}.stderr.log", usage=usage, clock=clock, cancelled=cancel)
        if usage.get("remaining_job_processes") != 0:
            status = "cleanup_unverified"
        elif code is None:
            status = "operator_stop" if cancel() else "deadline"
        else:
            status = "exited"
    except OSError as error:
        status = "launch_failed"
        record["error"] = str(error)
    atomic_json(result, dict(record, status=status, exit_code=code, elapsed_ns=clock() - entered, **usage))
    return code if status == "exited" else 124 if status == "deadline" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    return execute(parser.parse_args().request)


if __name__ == "__main__":
    raise SystemExit(main())
