"""Two-VM front door. Measured work still enters the Windows campaign watchdog."""

from base64 import b64decode, b64encode
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

from ..project import project_root
from ..wire import encode, read_json, require
from . import approved_campaign, campaign, datasets
from .data import file_hash, write_json
from .local_preflight import storage_probe
from .named_custody import path_pin
from .paired_inventory import path_pair
from .paired_registration import host_identity, installation_sha256
from .paired_study import study_lock
from .split_balance import SIDES
from .split_inventory import build, hash_json, load_plan, pin, source_state
from .split_paired import CONTEXT, capture_key, capture_terms
from .split_receipts import Reservations, allocation, assigned, binding, initialize_reservations, pinned, reconcile


LEGACY = {"Inventory", "Plan", "Request", "InitializeAnchor", "Run", "Status", "Stop", "Verify", "Resume",
          "CloseAndScore", "Export", "Reproduce", "Merge"}
EXTRA = {"BuildSplit", "Prepare", "Reconcile"}
PATHS = {"Config", "RunPath", "Destination", "Bundle", "ControllerPython", "SplitPlan", "SideConfig",
         "PeerReceipt", "SplitInputs", "PublicSchedule", "Registration", "CaptureClosure", "SessionPath", "ObservationPath",
         "CaptureArchive", "Truth", "RestrictedDestination"}
SWITCHES = {"EnableFiveHour", "EnableFinalMeasurement", "DownloadAssets"}
ORIGINAL = {"Mode", "Profile", "Config", "RunPath", "Phase", "Destination", "Bundle", "TrustedDigest",
            "StorageBytes", "ControllerPython", "Route", "SessionPath", "SessionDigest", "Operation",
            "BudgetSeconds", "EnableFiveHour", "EnableFinalMeasurement"}

# Only the fixed program is parsed by PowerShell. Paths, flags and arrays travel as JSON values.
CHILD = """
$ErrorActionPreference = 'Stop'
$payload = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:PRIMA_SPLIT_CHILD)) | ConvertFrom-Json
Remove-Item Env:PRIMA_SPLIT_CHILD
$bound = @{}
foreach ($property in $payload.bound.PSObject.Properties) {
    $bound[$property.Name] = $property.Value
}
foreach ($name in @('Route', 'SessionPath', 'SessionDigest')) {
    if ($bound.ContainsKey($name)) { $bound[$name] = [string[]]@($bound[$name]) }
}
& $payload.launcher @bound
exit $LASTEXITCODE
"""


def emit(result, destination=None):
    if destination:
        write_json(Path(destination), result)
    sys.stdout.buffer.write(encode(result) + b"\n")
    return 0


def original(root, powershell, kwargs, context=None):
    command = b64encode(CHILD.encode("utf-16le")).decode("ascii")
    arguments = kwargs | {"ControllerPython": sys.executable}
    payload = b64encode(encode(dict(launcher=str(root / "Run-PrimaAct.ps1"), bound=arguments))).decode("ascii")
    env = os.environ | {"PRIMA_SPLIT_CHILD": payload}
    env.pop(CONTEXT, None)
    if context:
        env[CONTEXT] = encode(context).decode("utf-8")
    return subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                          env=env, check=False).returncode


def owned(plan, side, key):
    require(key in assigned(plan, side), "selected work is not assigned to this side; see the split inventory")
    unit = plan["units"][key]
    require(not unit["alias"], f"{unit['label']} shares the execution receipt for {unit['alias']}")
    if not unit["route"] and unit["phase"] == "D" and "component" in unit["coordinates"]:
        owner = unit["ownership_id"] if plan["paired_mode"] == "whole" else capture_key(plan, side)
        require(key == owner, f"use the single Phase D capture selection {owner}")
    return unit


def legacy_arguments(plan, unit, args):
    mode = args["Mode"]
    final = unit["route"] is None
    phase, name = unit["phase"], unit["operation"]
    profile = campaign.FINAL if final else campaign.QUALIFICATION
    require(args.get("Profile", profile) == profile and args.get("Phase", phase if final else None) == (phase if final else None)
            and args.get("Operation", name) == name,
            "profile, phase or operation differs from the selected owned work")
    route = unit["route"]
    require(not args.get("Route") or (not final and mode in {"Run", "Plan"} and args["Route"] == [route]),
            "route selection differs from the selected owned route")
    allowed = {"Plan", "Run", "Status", "Stop", "Verify", "Resume"}
    if final:
        if phase in "AB":
            allowed = {"Verify"}
        elif name:
            allowed = {"Plan", "Request", "Run", "Status", "Stop", "Verify", "Export", "Reproduce"}
        elif phase == "D" and "component" in unit["coordinates"]:
            allowed |= {"InitializeAnchor", "CloseAndScore", "Export", "Request"}
        elif unit["label"] == "release:independent":
            allowed = {"Reproduce"}
        else:
            allowed = set()
    require(mode in allowed, f"{mode} is unsupported for {unit['label']}")
    evidence = final and phase in "AB" and mode == "Verify"
    require(not (args.get("SessionPath") or args.get("SessionDigest")) or
            evidence and len(args.get("SessionPath", ())) == len(args.get("SessionDigest", ())),
            "session paths and digests must be paired and scoped to Phase A or B verification")
    require(not args.get("EnableFiveHour") or not final and mode in {"Run", "Resume"},
            "five-hour enablement applies only to qualification execution")
    require(not args.get("EnableFinalMeasurement") or final and mode in {"Run", "Resume"},
            "final measurement enablement applies only to protected execution")
    child = {key: val for key, val in args.items() if key in ORIGINAL and key not in
             {"ControllerPython", "Route", "Profile", "Phase", "Operation"}}
    child["Profile"] = profile
    if final:
        child["Phase"] = phase
        if name:
            child["Operation"] = name
    elif mode in {"Run", "Plan"}:
        child["Route"] = ["B01" if route == "B00" else route]
    return child


def local_config(path, plan, side):
    require(path, "provide the private side config")
    path = Path(path)
    local = read_json(path.read_bytes())
    require(local.keys() <= {"schema", "binding", "run_root", "custody", "head_sha256", "allocation",
                             "allocation_sha256", "assets", "sources", "phase_receipts", "peer_sha256",
                             "local_receipt", "local_receipt_sha256", "profile_path", "availability"}
            and local["schema"] == 1 and local["binding"] == binding(plan, side), "side config binds a different host or split")
    local["_base"] = path.parent
    return local


def local_path(local, name):
    return (local["_base"] / local[name]).resolve()


def verify_host(root, plan, side, local, config):
    profile = plan["profiles"][side]
    require(os.name == "nt" and profile["identity_sha256"] == installation_sha256()
            and plan["source"] == source_state(root), "this Windows installation or source differs from the split")
    identity = campaign.merge_identity(root)
    require(identity and identity["host_sha256"] == profile["campaign_host_sha256"],
            "clean campaign source, controller or host fingerprint differs")
    observed = pinned(local_path(local, "profile_path"), profile["profile_sha256"])
    from argparse import Namespace

    declarations = campaign.config(Path(config))
    worker = declarations.get("paired", {})
    if not {"models", "worker_python", "library", "device"} <= worker.keys():
        raise ValueError("bind the comparison runtime in the original config's paired section")
    actual = host_identity(Namespace(**worker))
    require(actual == observed["host"], "current interpreter, native library, model or hardware differs from the measured profile")
    runtime = {key: actual[key] for key in ("assets", "controller", "worker", "device", "runtime_environment", "tokenizer_sha256")}
    require(hash_json(runtime) == profile["runtime_sha256"], "runtime differs from the shared equivalent profile")


def prepare(plan, side, local, *, download, seconds):
    keys = plan["feasibility"].get("forecast", {}).get("hosts", {}).get(side, {}).get("assets")
    require(keys is not None, "assigned asset list needs a feasible cost and ownership plan")
    material = local.get("assets", {})
    sources = local.get("sources", {})
    catalog = datasets.sources()
    results = {}
    start = monotonic()
    for key in keys:
        asset = plan["assets"][key]
        if key not in material:
            results[key] = "missing-local-mapping"
            continue
        declared = local["_base"] / material[key]
        require(not declared.is_symlink() and not declared.is_junction(), "asset mapping cannot point to a symbolic link")
        target = declared.resolve()
        if not target.exists() and download:
            source = sources.get(key)
            require(asset["kind"] == "public-data" and source in catalog
                    and (source.endswith("/chunks.parquet") or source.endswith("/README.md")),
                    f"asset {key} requires separately authorized staging; ordinary setup cannot fetch evaluation data")
            url, method, upstream, provenance = catalog[source]
            require(asset["source_sha256"] == hash_json([source, method, upstream, provenance]),
                    "acquisition source or license differs from the frozen approved catalog")
            require(method != "sha256" or upstream == key, "source pin differs from the assigned asset")
            storage_probe(target.parent, asset["download_bytes"])
            # Check SHA-256 before using the final assigned location, even for upstream Git blob pins.
            staging = target.with_name(target.name + "." + key + ".staging")
            datasets.fetch(staging, url, method, upstream, max_bytes=asset["download_bytes"], deadline=start + seconds)
            require(file_hash(staging) == key, "download SHA-256 differs from the assigned asset")
            try:
                staging.rename(target)
            except FileExistsError:
                require(file_hash(target) == key, "concurrent staged asset differs")
            staging.unlink(missing_ok=True)
        results[key] = ("missing" if not target.is_file() else "verified" if file_hash(target) == key else "checksum-mismatch")
    return dict(schema=1, kind="prima-act-side-preparation", binding=binding(plan, side), dry_run=not download,
                assets=results, ready=all(result == "verified" for result in results.values()))


def approval_path(local, plan, side):
    terms, eligibility_pin = allocation(plan, local_path(local, "allocation"), local["allocation_sha256"], side)
    out, custody = path_pair(local_path(local, "run_root"), local_path(local, "custody"))
    require(terms["output_path_sha256"] == path_pin(out) and terms["custody_path_sha256"] == path_pin(custody),
            "side root or independent custody path differs from the approved allocation")
    return out, custody, terms["operations"], eligibility_pin


def config_digest(path):
    config = read_json(Path(path).read_bytes())
    config.get("paired", {}).pop("execution_anchor_sha256", None)
    return hash_json(config)


def check_time(profile, settings, seconds):
    start, stop = (datetime.fromisoformat(profile[key]) for key in ("start_utc", "stop_utc"))
    require(start.utcoffset() == stop.utcoffset() == timezone.utc.utcoffset(None) and start < stop,
            "side profile needs an ordered bounded UTC execution window")
    now = datetime.now(timezone.utc)
    require(start <= now and (stop - now).total_seconds() >= seconds, "work does not fit the remaining approved UTC window")
    require(settings.get("provider_stop_utc") and datetime.fromisoformat(settings["provider_stop_utc"]) <= stop,
            "original watchdog must be bound to the same or earlier provider stop")


@contextmanager
def gpu_lock(host):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    for method in (kernel.ReleaseMutex, kernel.CloseHandle):
        method.argtypes = (wintypes.HANDLE,)
        method.restype = wintypes.BOOL
    wait = kernel.WaitForSingleObject
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    handle = create(None, False, "Global\\PRIMA-ACT-campaign-" + host)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    state = wait(handle, 0)
    try:
        require(state == 0, "another campaign owns this VM's GPU or its previous launcher was abandoned")
        yield
    finally:
        if state in {0, 0x80}:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def scoped_qualification(root, unit, settings, out, seconds, child):
    coords = unit["coordinates"]
    if "stress_level" in coords:
        require(settings.get("certificate_stress_indices") == [coords["stress_level"]],
                "configure the one owned stress level and all its controls")
    if "timing_protocol" in coords:
        sweep = settings.get("beir_sweep", {})
        require(sweep.get("protocol") == coords["timing_protocol"] and sweep.get("corpora") == [coords["corpus"]],
                "configure the exact owned BEIR corpus and timing protocol")
    preview = campaign.qualification_plan(root, out, settings, seconds, child["Route"])
    row = next(item for item in preview["rows"] if item["route"] == unit["route"])
    require(unit["route"] in preview["execution_order"] and row.get("command"), "owned route is deferred or lacks valid local inputs")
    return hash_json(row["command"])


def phase_evidence(local, plan, side, phase):
    receipt = local.get("phase_receipts", {}).get(phase)
    require(receipt and receipt.keys() == {"path", "sha256"}, f"waiting for independently pinned local Phase {phase} verification")
    report = pinned(local["_base"] / receipt["path"], receipt["sha256"])
    identity = (report["source_and_platform"] if phase == "A" else report["qualification"]["source_and_platform"])
    require(report["phase"] == phase and report["state"] == ("local-build-reproduced" if phase == "A" else "development-evidence-audited")
            and identity["host_sha256"] == plan["profiles"][side]["campaign_host_sha256"]
            and identity["revision"] == plan["source"]["revision"] and identity["tree"] == plan["source"]["tree"],
            "local phase receipt has a substituted host, source or verdict")


def require_dependencies(plan, local, side, unit, ledger, peer_path):
    peer = "B" if side == "A" else "A"
    labels = {row["label"]: key for key, row in plan["units"].items()}
    for dep in unit["depends"]:
        info = plan["units"][dep]
        if info["label"] in {"verify:A", "verify:B", "eligibility:C"}:
            continue  # Verified by the original phase and design checks before reservation.
        key = labels[info["alias"]] if info["alias"] else dep
        if key in assigned(plan, side):
            row = ledger.latest.get(key, {})
            require(row.get("kind") == "terminal" and row["state"] == "complete",
                    f"waiting for the original verified local receipt for {info['label']}")
        else:
            require(peer_path and local.get("peer_sha256"), f"waiting for the independently pinned peer receipt for {info['label']}")
            peer_receipt = pinned(peer_path, local["peer_sha256"])
            record = peer_receipt["evidence"].get(key, {})
            require(peer_receipt["binding"] == binding(plan, peer) and key in assigned(plan, peer)
                    and record.get("state") == "complete" and pin(record.get("verification_sha256")),
                    f"peer receipt does not verify the allocated prerequisite {info['label']}")


def execute(root, powershell, plan, side, key, unit, args, child, local):
    require(not plan["gates"], "launch pending: " + ", ".join(plan["gates"]))
    out, custody, operations, eligibility_pin = approval_path(local, plan, side)
    require(key in operations, "waiting for an independently approved exact operation allocation")
    plan_out = out / key
    require(Path(child["RunPath"]) == plan_out and child.get("Config"), "set the exact allocated run path and private config")
    terms = operations[key]
    seconds = child.get("BudgetSeconds", campaign.FIVE_HOURS)
    require(seconds <= terms["max_seconds"] and config_digest(child["Config"]) == terms["config_sha256"],
            "requested budget or private config differs from the independent allocation")
    verify_host(root, plan, side, local, child["Config"])
    settings = campaign.config(Path(child["Config"]))
    check_time(plan["profiles"][side], settings, seconds)
    storage_probe(plan_out, max(settings.get("minimum_output_free_bytes", 1),
                               plan["feasibility"]["forecast"]["hosts"][side]["peak_bytes"]))
    require(prepare(plan, side, local, download=False, seconds=seconds)["ready"], "assigned assets are missing or differ")
    if unit["phase"] != "A":
        phase_evidence(local, plan, side, "A")
    if child["Profile"] == campaign.FINAL:
        require(child.get("EnableFinalMeasurement"), "provide explicit -EnableFinalMeasurement after independent approval")
        phase_evidence(local, plan, side, "B")
        receipt = local.get("availability", {}).get("eligibility")
        require(receipt, "waiting for the independently issued eligibility decision")
        decision = pinned(local["_base"] / receipt, eligibility_pin)
        require(decision == dict(schema=1, kind="eligibility-accepted", plan=plan["digest"],
                                 registration_sha256=plan["paired"]["registration_sha256"]),
                "independent eligibility decision differs from the split design")
    elif seconds > 900:
        require(child.get("EnableFiveHour"), "provide explicit -EnableFiveHour after owner approval")
    context = None
    if unit["operation"]:
        configured = settings.get("final_operations", {})
        require(unit["operation"] in configured, "waiting for exact named operation inputs")
        admission = approved_campaign.preflight(unit["phase"], unit["operation"], configured[unit["operation"]],
                                                plan_out, campaign.merge_identity(root))
        operation_sha = hash_json(admission)
        require(seconds <= admission["wall_seconds"], "named operation exceeds approved wall reservation")
    elif unit["route"]:
        preview_child = child | {"Route": ["B01" if unit["route"] == "B00" else unit["route"]]}
        operation_sha = scoped_qualification(root, unit, settings, plan_out, seconds, preview_child)
    else:
        require(unit["phase"] == "D", "no approved capture adapter")
        context = paired_context(plan, side, args)
        argv = campaign.paired_command(settings, args_namespace(child))
        from .__main__ import parse_operation, protected_operation_binding

        _, parsed = parse_operation(argv[3:])
        operation_sha = hash_json(protected_operation_binding(parsed, root, split=context is not None))
    require(terms["operation_sha256"] == operation_sha, "original operation bytes differ from the custodian's allocation")
    identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
    plan_out.parent.mkdir(parents=True, exist_ok=True)
    with gpu_lock(plan["profiles"][side]["identity_sha256"]), study_lock(custody):
        ledger = Reservations(custody, identity, local["head_sha256"])
        require_dependencies(plan, local, side, unit, ledger, args.get("PeerReceipt"))
        spent = sum(record["budget_ms"] for record in ledger.attempts.values())
        require(spent + 1000 * seconds <= plan["profiles"][side]["reservation_ms"], "external cumulative reservation is exhausted")
        resume = args["Mode"] == "Resume"
        prior = ledger.latest.get(key)
        require(not resume or prior and prior["evidence_sha256"] and prior["evidence_sha256"] == child.get("TrustedDigest"),
                "resume requires the independently retained prior watchdog or execution checkpoint")
        start = ledger.start(key, seconds, resume)
        emit(dict(state="reserved", work=key, attempt=start["attempt"], head_sha256=ledger.head))
        sys.stdout.flush()
        code = original(root, powershell, child, None if context is None else context | {"head_sha256": ledger.head})
        status_file = plan_out / "status.json"
        result = "failed"
        evidence = file_hash(status_file) if status_file.is_file() else None
        try:
            if code in {0, 3} and unit["route"] and evidence:
                verified = campaign.verify_qualification(root, plan_out, evidence)
                row = next(row for row in verified["rows"] if row["route"] == unit["route"])
                if row["status"] in campaign.REAL_QUALIFICATION | {"FIXTURE_ONLY", "NEGATIVE_GATE_ONLY"}:
                    result = "complete"
            elif code == 0 and unit["operation"] and evidence:
                terminal = approved_campaign.verify(plan_out, unit["phase"], evidence, require_watchdog=True)
                if terminal["exit_code"] == 0 and terminal["operation"] == unit["operation"]:
                    result = "complete"
            elif code == 0 and unit["phase"] == "D":
                evidence = file_hash(plan_out / "measurement.json")
                result = "complete"
            elif code == 124:
                result = "interrupted"
                evidence = None
                receipts = list(plan_out.with_name(plan_out.name + ".watchdog").glob("*.json"))
                if receipts:
                    latest = max(receipts, key=lambda path: path.stat().st_mtime_ns)
                    record = read_json(latest.read_bytes())
                    if record.get("process_tree", {}).get("remaining_job_processes") == 0:
                        evidence = file_hash(latest)
        finally:
            ledger.append("terminal", work=key, attempt=start["attempt"], state=result, budget_ms=1000 * seconds,
                          evidence_sha256=evidence, returncode=code)
        emit(dict(state=result, work=key, head_sha256=ledger.head, exit_code=code))
        return code


def args_namespace(child):
    from argparse import Namespace

    return Namespace(mode="run", run_path=Path(child["RunPath"]), budget_seconds=child.get("BudgetSeconds", 18000),
                     entered_ns=None, boot_tick=None)


def paired_context(plan, side, args):
    if plan["paired_mode"] == "two-host-candidate":
        return dict(path=args["SplitPlan"], digest=plan["digest"], side=side, side_config=args["SideConfig"])
    return None


def dispatch(root, powershell, side, args):
    require(side in SIDES and args.keys() <= ORIGINAL | PATHS | SWITCHES | {
        "SplitDigest", "WorkId", "CaptureClosureDigest", "ObservationDigest"
    }, "unknown split launcher option")
    mode = next((name for name in LEGACY | EXTRA if name.casefold() == args["Mode"].casefold()), None)
    require(mode and (not args.get("DownloadAssets") or mode == "Prepare")
            and (mode in {"Run", "Resume"} or not any(args.get(key) for key in
                 ("EnableFiveHour", "EnableFinalMeasurement"))), "unsupported split launcher mode or switch")
    args = args | {"Mode": mode}
    if "Phase" in args:
        args["Phase"] = args["Phase"].upper()
    if "Profile" in args:
        args["Profile"] = args["Profile"].lower()
    destination = args.get("Destination")
    if mode == "BuildSplit":
        require(args.get("SplitInputs") and destination, "BuildSplit requires frozen split inputs and a new destination")
        path = Path(args["SplitInputs"])
        public, registration = (read_json(Path(args[key]).read_bytes()) if args.get(key) else None
                                for key in ("PublicSchedule", "Registration"))
        require(not args.get("Config"), "BuildSplit uses frozen redacted manifests, without a local operator config")
        result = build(root, read_json(path.read_bytes()), public=public, registration=registration)
        return emit(result, destination)
    require(args.get("SplitPlan") and args.get("SplitDigest"), "provide the frozen -SplitPlan and independently retained -SplitDigest")
    plan = load_plan(args["SplitPlan"], args["SplitDigest"])
    if mode == "Reconcile":
        paths, pins = args.get("SessionPath", []), args.get("SessionDigest", [])
        require(len(paths) == len(pins) == 2 and destination, "Reconcile requires both side manifests and digests in A,B order")
        report = reconcile(plan, dict(zip(SIDES, paths)), dict(zip(SIDES, pins)), closure=args.get("CaptureClosure"),
                           closure_sha256=args.get("CaptureClosureDigest"))
        archives = args.get("CaptureArchive", [])
        if archives:
            from .split_capture_archive import close_and_score

            require(len(archives) == 2 and all(args.get(key) for key in
                    ("Truth", "RestrictedDestination", "CaptureClosure", "PublicSchedule", "Registration")),
                    "protected scoring needs both capture archives, the global closure, full frozen inputs and a private destination")
            require(plan["source"] == source_state(root), "independent reproduction requires the exact authorized source")
            require(not subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=root, timeout=10),
                    "independent reproduction requires the clean authorized source")
            public, registration = (read_json(Path(args[key]).read_bytes()) for key in ("PublicSchedule", "Registration"))
            closure = pinned(args["CaptureClosure"], args.get("CaptureClosureDigest"))
            report["paired_reproduction"] = close_and_score(
                plan, dict(zip(SIDES, map(Path, archives))), closure, report, dict(zip(SIDES, paths)),
                truth=Path(args["Truth"]), destination=Path(args["RestrictedDestination"]),
                storage_bytes=args.get("StorageBytes", 2 * 1024**3), public=public, registration=registration)
        observations, observed_pins = args.get("ObservationPath", []), args.get("ObservationDigest", [])
        if observations or observed_pins:
            from .split_paired import paired_estimation

            require(len(observations) == len(observed_pins) == 2 and args.get("PublicSchedule") and args.get("Registration"),
                    "analysis requires the full frozen schedule, registration and two pinned observation projections")
            public, registration = (read_json(Path(args[key]).read_bytes()) for key in ("PublicSchedule", "Registration"))
            report["paired_estimation"] = paired_estimation(plan, public, registration, report,
                                                            dict(zip(SIDES, observations)), dict(zip(SIDES, observed_pins)))
            report["analysis"] = "synthetic original full-grid estimators"
        return emit(report, destination)
    key = args.get("WorkId")
    if mode == "Inventory" or mode == "Plan" and not key:
        require(not args.get("Route") and not args.get("Operation"), "use -WorkId with a scoped route or operation")
        assignment = plan["feasibility"]["assignments"]
        selection = {key: unit | {"owners": assignment.get(key, [])} for key, unit in plan["units"].items()
                     if not assignment.get(key) or side in assignment[key]}
        return emit(dict(binding=binding(plan, side), units=selection, gates=plan["gates"],
                         feasibility=plan["feasibility"]["status"], pending=plan["feasibility"].get("missing", [])), destination)
    if mode == "Prepare":
        local = local_config(args.get("SideConfig"), plan, side)
        download = args.get("DownloadAssets", False)
        seconds = args.get("BudgetSeconds", 900)
        if download:
            require(not plan["gates"] and args.get("Config"), "network staging needs a launchable independently authorized side")
            approval_path(local, plan, side)
            verify_host(root, plan, side, local, args["Config"])
            check_time(plan["profiles"][side], campaign.config(Path(args["Config"])), seconds)
        return emit(prepare(plan, side, local, download=download, seconds=seconds), destination)
    local = local_config(args.get("SideConfig"), plan, side)
    if mode == "Merge":
        require(destination and not args.get("Phase") and not args.get("Operation") and not args.get("Route"),
                "Merge needs same-side evidence; use Reconcile for two-host evidence")
        paths, pins = args.get("SessionPath", []), args.get("SessionDigest", [])
        require(paths and len(paths) == len(pins) and
                all(Path(path).is_relative_to(local_path(local, "run_root")) for path in paths),
                "qualification merge inputs must belong to this side")
        return original(root, powershell, {name: val for name, val in args.items() if name in ORIGINAL})
    if not key:
        if mode in {"Run", "Status"}:
            queue = plan["feasibility"].get("forecast", {}).get("hosts", {}).get(side, {}).get("queue", [])
            if args.get("Route"):
                requested = set(args["Route"])
                require(len(requested) == len(args["Route"]) and requested <= {
                    plan["units"][work]["route"] for work in assigned(plan, side)
                }, "queue contains a duplicate or unowned route")
                queue = [entry for entry in queue if plan["units"][entry["id"]]["route"] in requested]
            waiting = list(plan["gates"])
            if mode == "Run" and not waiting and args.get("Config"):
                out, custody, operations, _ = approval_path(local, plan, side)
                identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
                with study_lock(custody):
                    ledger = Reservations(custody, identity, local["head_sha256"])
                    for entry in queue:
                        work = entry["id"]
                        if work not in operations or work in ledger.latest or config_digest(args["Config"]) != operations[work]["config_sha256"]:
                            continue
                        unit = plan["units"][work]
                        if unit["alias"]:
                            continue
                        try:
                            require_dependencies(plan, local, side, unit, ledger, args.get("PeerReceipt"))
                            if unit["phase"] != "A":
                                phase_evidence(local, plan, side, "A")
                            if unit["scope"] in {"protected-capture", "custody"}:
                                phase_evidence(local, plan, side, "B")
                        except ValueError as reason:
                            waiting.append(str(reason))
                            continue
                        key = work
                        break
                if key:
                    selected = {name: value for name, value in args.items() if name not in {"Route", "Destination"}}
                    return dispatch(root, powershell, side, selected | {"WorkId": key, "RunPath": str(out / key)})
            emit(dict(binding=binding(plan, side), state="waiting" if mode == "Run" else "queue",
                      queue=queue, waiting=waiting or ["scoped private config, exact authorization and current custody receipts"]),
                 destination)
            return 3 if mode == "Run" else 0
        if mode == "InitializeAnchor":
            out, custody, _, _ = approval_path(local, plan, side)
            identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
            return emit(initialize_reservations(custody, out, identity, local["head_sha256"]))
        raise ValueError("select an owned -WorkId for this operation")
    unit = owned(plan, side, key)
    child = legacy_arguments(plan, unit, args)
    if "RunPath" in child:
        require(Path(child["RunPath"]).resolve() == local_path(local, "run_root") / key, "run path must be the selected side's work directory")
    if mode in {"Run", "Resume"}:
        require(child.get("RunPath"), "execution requires the exact side work directory")
        return execute(root, powershell, plan, side, key, unit, args, child, local)
    if mode == "Stop":
        approval_path(local, plan, side)
        require(plan["profiles"][side]["identity_sha256"] == installation_sha256(),
                "stop applies only to the VM bound to this side")
    if mode == "CloseAndScore":
        require(args.get("CaptureClosure") and args.get("PeerReceipt"), "waiting for trusted global capture closure and peer verification")
        peer = "B" if side == "A" else "A"
        manifests = {side: local_path(local, "local_receipt"), peer: args["PeerReceipt"]}
        pins = {side: local["local_receipt_sha256"], peer: local["peer_sha256"]}
        reconcile(plan, manifests, pins, closure=args["CaptureClosure"], closure_sha256=args.get("CaptureClosureDigest"))
    if mode in {"InitializeAnchor", "CloseAndScore", "Export", "Reproduce"}:
        require(not plan["synthetic"] and plan["source"] == source_state(root),
                "custody and release require the exact live source")
    if mode == "Plan" and unit["route"]:
        require(child.get("Config") and child.get("RunPath"), "scoped qualification plan needs private config and its allocated path")
        settings = campaign.config(Path(child["Config"]))
        fingerprint = scoped_qualification(root, unit, settings, Path(child["RunPath"]),
                                           child.get("BudgetSeconds", 18000), child)
        return emit(dict(work=key, eligible=unit["eligible"], operation_sha256=fingerprint,
                         config_sha256=config_digest(child["Config"])), destination)
    if mode == "Plan" and unit["operation"]:
        settings = campaign.config(Path(child["Config"]))
        approved = approved_campaign.preflight(unit["phase"], unit["operation"],
                                               settings["final_operations"][unit["operation"]],
                                               Path(child["RunPath"]), campaign.merge_identity(root))
        return emit(dict(work=key, eligible=unit["eligible"], operation_sha256=hash_json(approved),
                         config_sha256=config_digest(child["Config"]), wall_seconds=approved["wall_seconds"]), destination)
    context = paired_context(plan, side, args) if unit["phase"] == "D" and "component" in unit["coordinates"] else None
    if context and mode == "CloseAndScore":
        raise ValueError("two-host capture needs independent global verification and a two-host archive")
    if context and mode in {"Request", "Plan"}:
        settings = campaign.config(Path(child["Config"]))
        out = Path(child["RunPath"])
        paired = settings["paired"]
        public, registration = (read_json(paired[name].read_bytes()) for name in ("public", "registration"))
        _, terms = capture_terms(plan, side, public, registration, out, paired["execution_anchor"],
                                 wall_seconds=child.get("BudgetSeconds", campaign.FIVE_HOURS))
        from .__main__ import parse_operation, protected_operation_binding

        fields = {"execution_anchor_sha256", "study_attestation_sha256"} - paired.keys()
        preview = settings | {"paired": paired | dict.fromkeys(fields, "0" * 64)
                              | {"study_attestation": paired.get("study_attestation", Path("pending-attestation.json"))}}
        _, parsed = parse_operation(campaign.paired_command(preview, args_namespace(child))[3:])
        operation = protected_operation_binding(parsed, root, split=True)
        return emit(dict(state="pending independent approval", work=key, operation_sha256=hash_json(operation),
                         config_sha256=config_digest(child["Config"]),
                         operations={"paired-study": operation | {"two_host": terms}}), destination)
    return original(root, powershell, child, context)


def main():
    try:
        side = sys.argv[1]
        payload = read_json(b64decode(os.environ.pop("PRIMA_SPLIT_WRAPPER"), validate=True))
        return dispatch(project_root(), payload["powershell"], side, payload["bound"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Split campaign: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
