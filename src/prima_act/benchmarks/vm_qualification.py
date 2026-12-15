"""Time and evidence boundary for the short, non-production Windows rehearsal."""
from pathlib import Path
import re
from time import monotonic_ns, time_ns

from ..wire import read_json, require
from .data import file_hash
from .quick_process import NS, parent_deadline, utc_stop_ns
from .split_inventory import hash_json


PROFILE = "vm-qualification-v1"
STAGES = (("environment", 300), ("storage", 300), ("worker", 900), ("science", 600),
          ("recovery", 600), ("exchange", 600), ("cleanup", 300))


def plan(session, side):
    session = {"limit_seconds": 3600} | session
    require(session.keys() == {"schema", "study", "start_utc", "limit_seconds", "skew_ms"}
            and type(session["schema"]) is int and session["schema"] == 1
            and re.fullmatch(r"vm-qualification-[a-zA-Z0-9_-]{1,80}", session["study"])
            and side in ("A", "B"), "invalid VM qualification session")
    seconds, skew = session["limit_seconds"], session["skew_ms"]
    require(type(seconds) is int and 1 <= seconds <= 7200 and type(skew) is int and 0 <= skew <= 5000,
            "qualification needs 1 to 7200 seconds and a measured clock uncertainty up to 5000 ms")
    start = utc_stop_ns(session["start_utc"])
    stages = [dict(number=i, global_number=i * 2 - (side == "A"), name=name, ceiling_seconds=cap)
              for i, (name, cap) in enumerate(STAGES, 1)]
    return dict(profile=PROFILE, side=side, session_sha256=hash_json(session), limit_seconds=seconds,
                start_utc_ns=start, cutoff_utc_ns=start + seconds * NS, stages=stages, protected_authorized=False,
                prerequisites=["OS and driver", "controller and worker environments", "local authorized sample assets"])


class Window:
    def __init__(self, session, entered, *, prior=None, provider_ns=None, clock=monotonic_ns, wall=time_ns):
        self.session = session
        spec = plan(session, "A")
        self.pin = spec["session_sha256"]
        self.start = spec["start_utc_ns"]
        self.stop = spec["cutoff_utc_ns"]
        self.clock, self.wall = clock, wall
        self.skew = session["skew_ms"] * 1_000_000
        now = clock()
        utc = wall()
        require(0 <= entered <= now, "invalid monotonic wrapper clock")
        used = 0
        if prior is not None:
            require(prior["session_sha256"] == self.pin, "different qualification window")
            require(utc >= prior["observed_utc_ns"], "clock rollback since the retained checkpoint")
            self.stop = min(self.stop, prior["cutoff_utc_ns"])
            used = prior["consumed_ns"]
        require(utc - self.skew >= self.start, "shared session has not started or clock skew is too large")
        if provider_ns is not None:
            self.stop = min(self.stop, provider_ns)
        self.deadline = parent_deadline(min(entered + self.stop - self.start - used - self.skew,
                                            now + self.stop - utc - self.skew))
        self.observed = utc

    def remaining(self):
        now, utc = self.clock(), self.wall()
        require(utc >= self.observed, "qualification clock moved backwards")
        self.observed = utc
        self.deadline = min(self.deadline, now + self.stop - utc - self.skew)
        return max(0, self.deadline - now)

    def snapshot(self):
        left = self.remaining()
        return dict(session_sha256=self.pin, observed_utc_ns=self.observed, cutoff_utc_ns=self.stop,
                    consumed_ns=max(0, self.stop - self.start - self.skew - left))


def display(spec, verified, args, remaining, imported=0, start=None, progress=None):
    from .split_display import Display, live_lines, read_event

    side, done = spec["side"], len(verified)
    rows = [dict(stage, work=stage["name"], total=len(STAGES), phase="qualification",
                 variant={}, child_number=None, planned_ms=1000 * stage["ceiling_seconds"])
            for stage in spec["stages"]]
    row = rows[min(done, len(rows) - 1)]
    started_ms = start["started_ms"] if start else None
    active = dict(work=row["name"], stage=f"G {row['global_number']:03}", completed=int(done == len(rows)),
                  total=1, unit="check", imported=imported, offers=None,
                  state="complete" if done == len(rows) else "running" if started_ms else "queued",
                  elapsed_ms=max(0, time_ns() // 1_000_000 - started_ms) if started_ms else 0,
                  age_ms=0, hard_left_ms=max(0, remaining // 1_000_000), eta="unknown", finish=None)
    if start:
        active["hard_left_ms"] = min(active["hard_left_ms"], max(0, start["budget_ms"] - active["elapsed_ms"]))
        active["age_ms"] = active["elapsed_ms"]
        if progress and (event := read_event(progress, start["attempt"], 0, monotonic_ns())):
            active.update({key: event[key] for key in ("total", "completed", "unit", "offers")})
            active["stage"] += " " + event["stage"]
            active["age_ms"] = (monotonic_ns() - event["updated_ns"]) // 1_000_000
        if active["age_ms"] > 30000:
            active["eta"] = "stale, unknown"
        if not active["hard_left_ms"]:
            active["state"] = "overdue"
    view = dict(binding=dict(side=side), rows=rows, active=active, total=len(rows), verified=done,
                next=rows[done]["name"] if done < len(rows) else None, outstanding=len(rows) - done,
                conditional_ms=sum(r["planned_ms"] for r in rows[done:]), finish=None)
    try:
        renderer = Display(args.get("ProgressMode", "Auto"))
        if args.get("FullTimetable"):
            renderer.write([f"G {r['global_number']:03} {side} {r['number']:03} {r['name']} cap {r['ceiling_seconds']}s"
                            for r in rows])
        renderer.write(live_lines(view))
        renderer.close()
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        pass


def watch(spec, ledger, args, out, config):
    from time import sleep
    from .split_campaign import emit
    from .split_display import display_folder

    while True:
        verified, prior = history(out, ledger)
        last = ledger.history[-1]
        live = last["kind"] == "start"
        complete = len(verified) == len(STAGES)
        state = "SEALED" if complete else "RUNNING" if live else "INCOMPLETE"
        if last.get("state") == "failed":
            state = "FAILED"
        now = time_ns()
        remaining = min(spec["cutoff_utc_ns"], utc_stop_ns(config["provider_stop_utc"])) - now
        if live and now // 1_000_000 >= last["started_ms"] + last["budget_ms"]:
            state = "OVERDUE"
        try:
            folder = display_folder(out, ledger.folder, spec["side"])
            display(spec, verified, args, remaining, start=last if live else None,
                    progress=folder / (last["attempt"] + ".json") if live else None)
        except (OSError, ValueError, RuntimeError):
            pass
        if (not args.get("Watch") or state in {"FAILED", "SEALED", "OVERDUE"} or remaining <= 0
                or last.get("state") == "interrupted" or not live and (out / "stop.request").exists()):
            return emit(status(spec, ledger, verified, state), args.get("Destination"))
        try:
            sleep(min(1, remaining / NS))
            ledger.refresh()
        except KeyboardInterrupt:
            return 130


def stage_key(identity, name):
    return hash_json([identity, name])


def history(out, ledger):
    """Recompute the verified prefix and reject missing, switched or unbound terminals."""
    verified = {}
    prior = None
    for event in ledger.history[1:]:
        require(len(verified) < len(STAGES), "unexpected event after qualification")
        name, cap = STAGES[len(verified)]
        require(event.get("work") == stage_key(ledger.identity, name) and event["budget_ms"] == cap * 1000
                and re.fullmatch("[0-9a-f]{32}", event["attempt"]), "invalid qualification order or stage cap")
        if event["kind"] == "start":
            continue
        folder = out / event["attempt"]
        proof, = (folder / "watchdog").glob("*.json")
        require(file_hash(proof) == event["evidence_sha256"], "qualification watchdog changed")
        receipt = read_json(proof.read_bytes())
        require(receipt["process_tree"]["remaining_job_processes"] == 0 and receipt["budget_seconds"] == cap
                and 0 <= receipt["elapsed_ns"] <= cap * NS, "qualification cleanup or timing unverified")
        snapshot = event["window"]
        require(snapshot["session_sha256"] == ledger.identity["session_sha256"]
                and (not prior or snapshot["consumed_ns"] >= prior["consumed_ns"]
                     and snapshot["cutoff_utc_ns"] <= prior["cutoff_utc_ns"]), "qualification window changed")
        prior = snapshot
        if event["state"] == "complete":
            require(receipt["state"] == "exited" and receipt["exit_code"] == 0
                    and file_hash(folder / "status.json") == receipt["status_sha256"], "stage result differs")
            payload = read_json((folder / "status.json").read_bytes())
            require(payload["stage"] == name and payload["side"] == ledger.identity["side"]
                    and payload["evidence_class"] == "qualification-only"
                    and payload["config_sha256"] == ledger.identity["config_sha256"], "stage belongs to another run")
            if name != "environment":
                require(payload["result"]["runtime_sha256"] == verified["environment"]["result"]["runtime_sha256"],
                        "stage runtime differs from sealed environment")
            verified[name] = dict(attempt=event["attempt"], result=payload["result"], elapsed_ns=receipt["elapsed_ns"],
                                  resources=receipt["process_tree"])
        else:
            require(event["state"] in {"interrupted", "failed"}, "unknown VM check result")
    return verified, prior


def run_stage(config_path, config, out, ledger, verified, timer, stop, spec, args, imported):
    import contextlib
    import sys
    from threading import Event, Thread
    from .campaign_watchdog import supervise
    from .split_display import display_folder

    name, cap = STAGES[len(verified)]
    key = stage_key(ledger.identity, name)
    prior = ledger.latest.get(key)
    require(not prior or prior.get("state") == "interrupted", "failed or orphaned stage requires investigation")
    # Retain a minute for operator packaging and independent verification even on the last check.
    if stop.exists() or timer.remaining() < (cap + 60) * NS:
        return 3
    start = ledger.start(key, cap, bool(prior), checkpoint=timer.snapshot())
    folder = out / start["attempt"]
    folder.mkdir()
    science = verified.get("science", {}).get("attempt", "-")
    command = [sys.executable, "-B", "-m", "prima_act.benchmarks.vm_checks", name, str(config_path),
               ledger.identity["config_sha256"], str(folder), config["side"], science,
               verified["environment"]["result"]["runtime_sha256"] if verified else "-"]

    def cancelled():
        return stop.exists() or timer.remaining() <= NS

    finished = Event()
    progress = None

    def refresh():
        while not finished.is_set():
            display(spec, verified, args, timer.deadline - monotonic_ns(), imported, start, progress)
            finished.wait(1 if args.get("ProgressMode") == "Auto" else 10)

    try:
        directory = display_folder(out, ledger.folder, config["side"])
        directory.mkdir(exist_ok=True)
        progress = directory / (start["attempt"] + ".json")
        if args.get("ProgressMode") != "Off":
            Thread(target=refresh, daemon=True).start()
    except (OSError, ValueError, RuntimeError):
        progress = None
    try:
        with contextlib.redirect_stdout(sys.stderr):
            code = supervise(command, folder / "watchdog", monotonic_ns(), cap, provider_stop=timer.deadline,
                             run=folder, cancelled=cancelled, progress=progress)
    finally:
        finished.set()
    proof, = (folder / "watchdog").glob("*.json")
    receipt = read_json(proof.read_bytes())
    require(receipt["process_tree"].get("remaining_job_processes") == 0, "watchdog could not verify cleanup")
    result = "complete" if code == 0 else "interrupted" if code == 124 else "failed"
    ledger.append("terminal", work=key, attempt=start["attempt"], state=result, budget_ms=cap * 1000,
                  returncode=code, evidence_sha256=file_hash(proof), elapsed_ms=receipt["elapsed_ns"] // 1_000_000,
                  window=timer.snapshot())
    return code


def status(spec, ledger, verified, state, *, reason=None):
    command = f".\\Run-PrimaAct-{spec['side']}.ps1 @vm -Mode "
    action = ("Verify" if state == "SEALED" else "Resume -EnableVmQualification"
              if state == "INCOMPLETE" else "Status")
    if action != "Status":
        action += " -TrustedDigest " + ledger.head
    return dict(profile=PROFILE, side=spec["side"], session_sha256=spec["session_sha256"],
                next_command=command + action,
                head_sha256=ledger.head, state=state, sealed=len(verified), total=len(STAGES),
                next_stage=STAGES[len(verified)][0] if len(verified) < len(STAGES) else None,
                reason=reason, offline_demo=ledger.identity["offline_demo"], protected_authorized=False,
                full_run_eligible=False, vm_qualified=False)


def operate(config_path, config, spec, args, entered):
    from .paired_inventory import path_pair
    from .paired_registration import installation_sha256
    from .paired_study import study_lock
    from .split_campaign import emit, gpu_lock
    from .split_receipts import Reservations, initialize_reservations

    mode, side = args["Mode"], spec["side"]
    pin = hash_json(config)
    require(config["side"] == side and pin == args.get("SplitDigest") and type(config["offline_demo"]) is bool,
            "retain the correct side bootstrap digest from Plan")
    out, custody = path_pair(Path(config["run_root"]), Path(config["custody"]))
    require(out.name == custody.name == config["session"]["study"], "use separate roots named after the qualification study")
    host = installation_sha256()
    identity = dict(profile=PROFILE, side=side, config_sha256=pin, session_sha256=spec["session_sha256"],
                    host=host, offline_demo=config["offline_demo"])
    genesis = hash_json(Reservations.genesis(identity))
    stop = out / "stop.request"
    if mode in {"Status", "Stop"}:
        ledger = Reservations(custody, identity, genesis, observe=True)
        if mode == "Stop":
            require(out.is_dir(), "no active rehearsal")
            stop.touch(exist_ok=True)
            return emit(dict(state="stop requested", head_sha256=ledger.head))
        return watch(spec, ledger, args, out, config)
    require(mode in {"Run", "Resume", "Verify", "Export"}, "unsupported VM qualification operation")
    if mode in {"Run", "Resume"}:
        require(args.get("EnableVmQualification") is True, "use -EnableVmQualification for a bounded rehearsal")
        if not config["offline_demo"]:
            missing = [key for key in ("worker_python", "models", "library", "sample")
                       if not config.get(key) or not Path(config[key]).is_file()]
            if missing or not config.get("sample_sha256"):
                emit(dict(state="BLOCKED", missing=missing + ([] if config.get("sample_sha256") else ["sample_sha256"]),
                          reason="stage authorized small sample and runtime before starting the shared window"))
                return 2
    if mode == "Run":
        require(not out.exists() and not custody.exists(), "new qualification requires fresh private roots")
        timer = Window(config["session"], entered, provider_ns=utc_stop_ns(config["provider_stop_utc"]))
        if timer.remaining() < (STAGES[0][1] + 60) * NS:
            emit(dict(state="INCOMPLETE", reason="environment check and cleanup cannot fit"))
            return 3
        custody.mkdir(parents=True)
        initialize_reservations(custody, out, identity, genesis)
        out.mkdir(parents=True)
    with study_lock(custody):
        ledger = Reservations(custody, identity, genesis if mode == "Run" else args.get("TrustedDigest"))
        verified, prior = history(out, ledger)
        if mode != "Run":
            timer = Window(config["session"], entered, prior=prior, provider_ns=utc_stop_ns(config["provider_stop_utc"]))
        if mode in {"Verify", "Export"}:
            from .vm_archive import verify_side

            return verify_side(out, custody, ledger, verified, spec, args, timer)
        imported = len(verified)
        if mode == "Resume":
            require(imported < len(STAGES) and timer.remaining(), "session completed or expired")
            if stop.is_file():
                stop.rename(out / (ledger.head + ".stopped"))
        with gpu_lock(host):
            while len(verified) < len(STAGES):
                code = run_stage(config_path, config, out, ledger, verified, timer, stop, spec, args, imported)
                verified, _ = history(out, ledger)
                if code:
                    reason = "inspect the restricted check log" if code == 1 else (
                        "operator stop" if stop.exists() else "stage or remaining session limit")
                    emit(status(spec, ledger, verified, "FAILED" if code == 1 else "INCOMPLETE", reason=reason))
                    return code
        display(spec, verified, args, timer.remaining(), imported)
        return emit(status(spec, ledger, verified, "SEALED"))


def dispatch(root, side, args, entered):
    from .split_campaign import emit

    config = read_json(Path(args["Config"]).read_bytes())
    config["session"].setdefault("limit_seconds", 3600)
    session = config["session"]
    require(not any(args.get(key) for key in ("EnableFiveHour", "EnableFinalMeasurement", "Truth", "DownloadAssets")),
            "production switches and inputs cannot enter VM qualification")
    spec = plan(session, side)
    require(args.get("BudgetSeconds", min(3600, spec["limit_seconds"])) == spec["limit_seconds"],
            "budget must match the shared window, specify extended time explicitly before launch")
    if args["Mode"] == "Plan":
        if config.get("offline_demo") is False and config.get("models") and Path(config["models"]).is_file():
            from .provision import validate_manifest

            validate_manifest(read_json(Path(config["models"]).read_bytes()), "cuda")
        return emit(spec | dict(config_sha256=hash_json(config)), args.get("Destination"))
    if args["Mode"] == "Reconcile":
        from .vm_archive import reconcile

        return reconcile(config, args, entered)
    return operate(Path(args["Config"]), config, spec, args, entered)
