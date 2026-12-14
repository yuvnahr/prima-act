"""Own and bound every descendant, independently of the research controllers."""
import argparse
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter_ns, sleep, time_ns
from uuid import uuid4


NS = 1_000_000_000
EXTENDED_LIMITS = 9
KILL_ON_CLOSE = 0x2000
CREATE_SUSPENDED = 0x4
PARENT_STOP = "PRIMA_CAMPAIGN_PARENT_STOP_NS"
QUALIFICATION_MAX_SECONDS = 18_000
QUALIFICATION_DISPATCH_NS = 15 * NS
JOB_CLEANUP_NS = 250_000_000


def watchdog_reserve_ns(seconds):
    return min(NS, seconds * NS // 10)


def duration_ns(seconds):
    return int((Decimal(str(seconds)) * NS).to_integral_value(rounding="ROUND_CEILING"))


def available_ns(seconds):
    return int((Decimal(str(seconds)) * NS).to_integral_value(rounding="ROUND_FLOOR"))


def shortfall_seconds(required_ns, available_ns):
    return (max(0, required_ns - available_ns) + NS - 1) // NS


def qualification_reserve_ns(total_seconds):
    return min(600, max(2, total_seconds // 10)) * NS


def qualification_work_ns(total_seconds, *, stop_ns=None, spent_ns=0, dispatch_ns=QUALIFICATION_DISPATCH_NS):
    horizon = total_seconds * NS
    if stop_ns is not None:
        horizon = min(horizon, stop_ns)
    return horizon - qualification_reserve_ns(total_seconds) - spent_ns - dispatch_ns


def minimum_qualification_total(required_ns, *, current=1, spent_ns=0, dispatch_ns=QUALIFICATION_DISPATCH_NS):
    """Invert the wall equation for fixed work. Scheduler selections are outside this calculation."""
    lower, upper = max(1, current), QUALIFICATION_MAX_SECONDS
    if lower > upper or required_ns > qualification_work_ns(upper, spent_ns=spent_ns, dispatch_ns=dispatch_ns):
        return None
    while lower < upper:
        candidate = (lower + upper) // 2
        if required_ns <= qualification_work_ns(candidate, spent_ns=spent_ns, dispatch_ns=dispatch_ns):
            upper = candidate
        else:
            lower = candidate + 1
    return lower


def whole_unit_admission(work_id, *, now_ns, authorized_stop_ns, effective_stop_ns, components_ns):
    """Price one fixed unit, including every component charged to its effective stop."""
    required = sum(components_ns.values())
    stop = min(authorized_stop_ns, effective_stop_ns)
    extra = shortfall_seconds(required, stop - now_ns)
    return dict(work_id=work_id, admitted=extra == 0, components_ns=components_ns, required_ns=required,
                remaining_ns=max(0, stop - now_ns), additional_work_seconds=extra,
                reason_code=("admitted" if not extra else "parent_or_provider_cutoff"
                             if stop < authorized_stop_ns else "insufficient_authorized_wall"))


def utc_stop_ns(value):
    stop = datetime.fromisoformat(value)
    if stop.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("provider_stop_utc requires an explicit UTC offset or Z")
    return (stop - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1) * 1000


def provider_deadline(value, clock, wall=time_ns):
    earlier = clock()
    return earlier + (utc_stop_ns(value) - wall()) if value is not None else None


def parent_deadline(deadline):
    inherited = os.environ.get(PARENT_STOP)
    return min(deadline, int(inherited)) if inherited is not None else deadline


def owned_work_stop(deadline, now):
    return deadline - min(JOB_CLEANUP_NS, max(0, deadline - now) // 10)


def monotonic_clock(entered, boot_tick):
    boot_milliseconds = c.WinDLL("kernel32").GetTickCount64
    boot_milliseconds.restype = c.c_uint64

    def now():
        boot_elapsed = (boot_milliseconds() - boot_tick) & 0xFFFFFFFF
        return max(perf_counter_ns(), entered + boot_elapsed * 1_000_000)

    return now


def atomic_json(path, data):
    atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def atomic_text(path, text):
    pending = path.with_name(f".{path.name}.{uuid4().hex}.partial")
    pending.write_text(text, encoding="utf-8")
    replace_pending(pending, path)


def replace_pending(pending, path):
    # A Windows status reader can temporarily deny replacement.
    for attempt in range(8):
        try:
            pending.replace(path)
            return
        except PermissionError as exc:
            if attempt == 7 or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            sleep(0.015 * (attempt + 1))


class JobLimits(c.Structure):
    _fields_ = [("user_process_time", c.c_int64), ("user_job_time", c.c_int64),
                ("flags", w.DWORD), ("working_set_min", c.c_size_t), ("working_set_max", c.c_size_t),
                ("process_count", w.DWORD), ("affinity", c.c_size_t), ("priority", w.DWORD),
                ("scheduling", w.DWORD), ("io_counters", c.c_uint64 * 6),
                ("process_memory", c.c_size_t), ("job_memory", c.c_size_t),
                ("peak_process_memory", c.c_size_t), ("peak_job_memory", c.c_size_t)]


class JobAccounting(c.Structure):
    _fields_ = [("time", c.c_int64 * 4), ("faults", w.DWORD), ("total", w.DWORD),
                ("active", w.DWORD), ("terminated", w.DWORD)]


def run_owned(argv, deadline_ns, log, *, env=None, usage=None, clock=perf_counter_ns, cancelled=lambda: False,
              error_log=None, cwd=None):
    """Assign the suspended process before it can spawn a child or load a model."""
    import _winapi as win
    import msvcrt

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (c.c_void_p, w.LPCWSTR)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = (w.HANDLE, c.c_int, c.c_void_p, w.DWORD)
    kernel.QueryInformationJobObject.argtypes = (w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p)
    kernel.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    kernel.TerminateJobObject.argtypes = (w.HANDLE, w.UINT)
    kernel.ResumeThread.argtypes = (w.HANDLE,)
    kernel.ResumeThread.restype = w.DWORD
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    limits = JobLimits(flags=KILL_ON_CLOSE)
    stop_work = owned_work_stop(deadline_ns, clock())
    try:
        if not kernel.SetInformationJobObject(job, EXTENDED_LIMITS, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())
        if clock() >= stop_work or cancelled():
            return None
        from contextlib import ExitStack

        with ExitStack() as streams:
            sink = streams.enter_context(Path(log).open("ab", buffering=0))
            errors = streams.enter_context(Path(error_log).open("ab", buffering=0)) if error_log else sink
            stdin = streams.enter_context(open(os.devnull, "rb", buffering=0))
            input_fd, output_fd, error_fd = (msvcrt.get_osfhandle(stream.fileno()) for stream in (stdin, sink, errors))
            handles = list(dict.fromkeys((input_fd, output_fd, error_fd)))
            startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESTDHANDLES,
                                             hStdInput=input_fd, hStdOutput=output_fd, hStdError=error_fd,
                                             lpAttributeList={"handle_list": handles})
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            process, thread, _, _ = win.CreateProcess(
                str(argv[0]), subprocess.list2cmdline([str(arg) for arg in argv]), None, None, True,
                CREATE_SUSPENDED | subprocess.CREATE_NO_WINDOW, env, str(cwd) if cwd else None, startup)
            try:
                if not kernel.AssignProcessToJobObject(job, process):
                    error = c.get_last_error()
                    win.TerminateProcess(process, 1)
                    raise c.WinError(error)
                if clock() >= stop_work or cancelled():
                    return None
                if kernel.ResumeThread(thread) == 0xFFFFFFFF:
                    raise c.WinError(c.get_last_error())
                while (remaining := stop_work - clock()) > 0 and not cancelled():
                    if win.WaitForSingleObject(process, min(100, remaining // 1_000_000)) == win.WAIT_OBJECT_0:
                        return win.GetExitCodeProcess(process)
                return None
            finally:
                win.CloseHandle(thread)
                win.CloseHandle(process)
    finally:
        try:
            if usage is not None and kernel.QueryInformationJobObject(
                    job, EXTENDED_LIMITS, c.byref(limits), c.sizeof(limits), None):
                usage["peak_job_commit_bytes"] = limits.peak_job_memory
            accounting = JobAccounting()
            kernel.TerminateJobObject(job, 124)
            observed = False
            while kernel.QueryInformationJobObject(job, 1, c.byref(accounting), c.sizeof(accounting), None):
                observed = True
                if not accounting.active or clock() >= deadline_ns:
                    break
                sleep(0.005)
            if usage is not None and observed:
                usage["remaining_job_processes"] = accounting.active
                usage["process_tree_cpu_ns"] = (accounting.time[0] + accounting.time[1]) * 100
        finally:
            win.CloseHandle(job)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("entered", "frequency", "boot-tick", "budget"):
        parser.add_argument("--" + name, required=True, type=int)
    for name in ("controller", "run", "root", "data"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("worker-python", "prepared", "wheelhouse", "library", "panels", "alternate-models", "development-approval",
                 "protected-registration", "development-use-journal", "correction-import"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--development-approval-sha256")
    parser.add_argument("--natural-review-manifest-sha256")
    parser.add_argument("--correction-import-sha256")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--profile", choices=("legacy-v1", "development-v2"), default="legacy-v1")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--fixtures-only", action="store_true", help="run the complete B00/B01/B03 gate with no model work")
    parser.add_argument("--include-certificates", action="store_true", help="run the retrieval-invariance development panel")
    return parser


def supervise(argv):
    parser = arguments()
    args = parser.parse_args(argv)
    if os.name != "nt" or not 1 <= args.budget <= 18000 or args.frequency <= 0:
        parser.error("quick benchmarks require Windows and a budget from 1 to 18000 seconds")
    if args.profile == "development-v2" and not args.include_certificates:
        parser.error("development-v2 requires the certificate panel")
    if args.fixtures_only and (args.include_certificates or args.profile != "legacy-v1"):
        parser.error("fixtures-only cannot be combined with a development profile or certificate work")
    entered = args.entered * NS // args.frequency
    clock = monotonic_clock(entered, args.boot_tick)
    deadline = parent_deadline(entered + args.budget * NS)
    margin = min(NS, args.budget * NS // 10)
    args.run.mkdir(parents=True, exist_ok=False)
    summary_path = args.run / "summary.json"
    atomic_json(summary_path, dict(purpose="development_only", status="starting", budget_seconds=args.budget))
    atomic_json(args.run / "matrix.json", [])
    reason = None
    try:
        end = deadline - margin
        env = os.environ | {PARENT_STOP: str(end - 250_000_000)}
        code = run_owned([args.controller, "-B", "-m", "prima_act.benchmarks.quick", *argv],
                         end, args.run / "controller.log", clock=clock, env=env)
        if code == 0:
            return int(json.loads(summary_path.read_bytes()).get("status") in {
                "partial_report", "partial_development", "partial_fixtures"})
        reason = "deadline" if code is None else f"controller exit {code}"
    except KeyboardInterrupt:
        reason = "operator interrupt"
    except OSError as exc:
        reason = f"launch failed: {exc}"
    previous = json.loads(summary_path.read_bytes())
    elapsed = (clock() - entered) / NS
    matrix_path = args.run / "matrix.json"
    rows = json.loads(matrix_path.read_bytes())
    for row in rows:
        if row["status"] == "running":
            row.update(status="partial", reason=reason)
    atomic_json(matrix_path, rows)
    atomic_json(summary_path, dict(previous, status="interrupted", reason=reason, elapsed_seconds=elapsed,
                                   remaining_seconds=max(0, args.budget - elapsed), timings=rows))
    return 124 if reason == "deadline" else 1


if __name__ == "__main__":
    import sys

    raise SystemExit(supervise(sys.argv[1:]))
