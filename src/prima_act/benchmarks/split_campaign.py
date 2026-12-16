"""Two-VM front door. Measured work still enters the Windows campaign watchdog."""

from base64 import b64decode, b64encode
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, monotonic_ns, sleep

from ..project import project_root
from ..wire import encode, read_json, require
from . import approved_campaign, campaign, datasets
from .data import file_hash, write_json
from .local_preflight import require_storage, storage_probe, storage_volumes
from .named_custody import path_pin
from .paired_inventory import path_pair
from .paired_registration import host_identity, installation_sha256
from .paired_study import study_lock
from .quick_process import (JOB_CLEANUP_NS, NS, PARENT_STOP, QUALIFICATION_DISPATCH_NS, minimum_qualification_total,
                            parent_deadline, provider_deadline, qualification_reserve_ns, watchdog_reserve_ns)
from .resource_profile import destinations, observed_resources
from .split_balance import SIDES
from .split_display import AttemptDisplay, Display, active_snapshot, display_folder, table_lines, timetable
from .split_inventory import EXECUTION_CONTRACT, build, hash_json, load_plan, pin, source_state
from .split_paired import CONTEXT, capture_key, capture_terms
from .split_progress import CHANNEL, replace
from .split_receipts import (Reservations, allocation, assigned, binding, canonical_work, decision_scope, initialize_reservations, pinned,
                             reconcile, retry_directory, side_receipt)


LEGACY = {"Inventory", "Plan", "Request", "InitializeAnchor", "Run", "Status", "Stop", "Verify", "Resume",
          "CloseAndScore", "Export", "Reproduce", "Merge"}
EXTRA = {"CompileSplit", "BuildSplit", "Prepare", "ApplyDecision", "AuthorizeRetry", "ResolveOrphan", "SealSide", "Reconcile"}
PATHS = {"Config", "RunPath", "Destination", "Bundle", "ControllerPython", "SplitPlan", "SideConfig",
         "PeerReceipt", "SplitInputs", "PublicSchedule", "Registration", "CaptureClosure", "SessionPath", "ObservationPath",
         "CaptureArchive", "VerificationArchive", "Truth", "RestrictedDestination"}
SWITCHES = {"EnableFiveHour", "EnableFinalMeasurement", "DownloadAssets", "Watch", "FullTimetable", "EnableVmQualification"}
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


def original(root, powershell, kwargs, context=None, *, measured=False, progress=None, deadline=None):
    command = b64encode(CHILD.encode("utf-16le")).decode("ascii")
    arguments = kwargs | {"ControllerPython": sys.executable}
    payload = b64encode(encode(dict(launcher=str(root / "Run-PrimaAct.ps1"), bound=arguments))).decode("ascii")
    env = os.environ | {"PRIMA_SPLIT_CHILD": payload}
    env.pop(CONTEXT, None)
    env.pop(CHANNEL, None)
    env.pop(campaign.SPLIT_TIMING, None)
    if measured and kwargs.get("Profile") == campaign.QUALIFICATION:
        env[campaign.SPLIT_TIMING] = "1"
    if context:
        env[CONTEXT] = encode(context).decode("utf-8")
    argv = [powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", command]
    if not measured:
        return subprocess.run(argv, env=env, check=False).returncode
    env["PYTHONIOENCODING"] = "utf-8"
    if progress is not None:
        env[CHANNEL] = str(progress)
    if deadline is not None:
        env[PARENT_STOP] = str(deadline)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags) as child:
        cancelled = False
        while True:
            try:
                if cancelled:
                    request_stop(kwargs)
                return child.wait(timeout=1 if cancelled else None)
            except KeyboardInterrupt:
                cancelled = True
            except subprocess.TimeoutExpired:
                pass


def request_stop(child):
    out = Path(child["RunPath"])
    try:
        if child.get("Phase") == "D" and not child.get("Operation"):
            from .paired_study import request_study_stop

            request_study_stop(out)
        elif (out / "status.json").is_file():
            (out / "stop.request").touch(exist_ok=True)
    except (OSError, ValueError):
        pass


def owned(plan, side, key):
    require(key in assigned(plan, side), "selected work is not assigned to this side; see the split inventory")
    unit = plan["units"][key]
    require(not unit["alias"], f"{unit['label']} shares the execution receipt for {unit['alias']}")
    if not unit["route"] and unit["phase"] == "D" and "component" in unit["coordinates"]:
        owner = capture_key(plan, side)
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
    return actual


def prepare(plan, side, local, *, download, seconds, work=None):
    keys = plan["feasibility"].get("forecast", {}).get("hosts", {}).get(side, {}).get("assets")
    require(keys is not None, "assigned asset list needs a feasible cost and ownership plan")
    if work is not None:
        selected = [work]
        if "component" in plan["units"][work]["coordinates"]:
            selected = [key for key in assigned(plan, side) if "component" in plan["units"][key]["coordinates"]]
        keys = sorted(set(plan["profiles"][side]["common_assets"]).union(*(plan["units"][key]["assets"] for key in selected)))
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
            if key in plan["profiles"][side]["cache"]:
                results[key] = "verified cache assumption failed; re-admit acquisition first"
                continue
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
            require(not staging.exists(), "previous staging attempt requires custody and network accounting review")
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
    if plan.get("execution_contract", 1) >= 4 and (custody / "000000000.json").exists():
        identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
        ledger = Reservations(custody, identity, local["head_sha256"], observe=True)
        scope = decision_scope(plan, ledger, terms["operations"], retained_head=local["head_sha256"])
        local["_scope"] = scope
        return out, custody, scope["operations"], scope["eligibility"]
    return out, custody, terms["operations"], eligibility_pin


def config_digest(path):
    config = read_json(Path(path).read_bytes())
    config.get("paired", {}).pop("execution_anchor_sha256", None)
    return hash_json(config)


def check_time(profile, settings, seconds, entered=None):
    start, stop = (datetime.fromisoformat(profile[key]) for key in ("start_utc", "stop_utc"))
    require(start.utcoffset() == stop.utcoffset() == timezone.utc.utcoffset(None) and start < stop,
            "side profile needs an ordered bounded UTC execution window")
    now = datetime.now(timezone.utc)
    elapsed = 0 if entered is None else (monotonic_ns() - entered) / NS
    require(start <= now and (stop - now).total_seconds() >= max(0, seconds - elapsed),
            "work does not fit the remaining approved UTC window")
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


def dispatch_slack(seconds, deadline, now, required_ns):
    return deadline - now - required_ns - watchdog_reserve_ns(seconds) - JOB_CLEANUP_NS


def qualification_budget(work_ns, seconds, elapsed_ns, cutoff_ns, *, original=None):
    # Even the smallest targeted run exceeds ten seconds, so watchdog reserve is saturated.
    overhead = watchdog_reserve_ns(10) + JOB_CLEANUP_NS
    spent = elapsed_ns + overhead
    minimum = minimum_qualification_total(work_ns, spent_ns=spent)
    required = work_ns + spent + QUALIFICATION_DISPATCH_NS + qualification_reserve_ns(original or seconds)
    if original:
        minimum = (required + NS - 1) // NS
    needed = required
    if minimum and minimum > seconds and not original:
        needed += qualification_reserve_ns(minimum) - qualification_reserve_ns(seconds)
    limited = cutoff_ns is not None and needed > cutoff_ns
    admitted = not limited and required <= seconds * NS
    return dict(admitted=admitted, minimum_seconds=minimum, elapsed_preflight_ns=elapsed_ns,
                watchdog_and_cleanup_ns=overhead, work_ns=work_ns, required_ns=required,
                additional_seconds=None if limited or minimum is None else max(0, minimum - seconds),
                reason_code="admitted" if admitted else "parent_or_provider_cutoff" if limited else
                "insufficient_authorized_wall" if minimum else "exceeds_targeted_limit")


def scoped_qualification(root, unit, settings, out, seconds, child, *, dispatch=False, timing=None):
    coords = unit["coordinates"]
    if "stress_level" in coords:
        require(settings.get("certificate_stress_indices") == [coords["stress_level"]],
                "configure the one owned stress level and all its controls")
    if "timing_protocol" in coords:
        sweep = settings.get("beir_sweep", {})
        require(sweep.get("protocol") == coords["timing_protocol"] and sweep.get("corpora") == [coords["corpus"]],
                "configure the exact owned BEIR corpus and timing protocol")
    if unit["route"] == campaign.BEIR_WIRE:
        require(settings.get("beir_wire_corpora", unit["variants"]["corpus"]) == unit["variants"]["corpus"],
                "wire parity must retain the registered all-corpus workload")
    preview = campaign.qualification_plan(root, out, settings, seconds, child["Route"], inspect_host=dispatch,
                                          split_task=True)
    if dispatch and unit["route"] == "B02" and unit.get("manifest", {}).get("schedule_sha256"):
        from .quick_work import verify_partition
        from .split_sources import pilot_cells, pilot_source

        base = verify_partition(settings["development_samples"]["development"], "baseline", public_only=True)
        require(unit["cells"] == pilot_cells(pilot_source(base / "development.public.json")),
                "actual development inputs differ from the split pilot roster")
    row = next(item for item in preview["rows"] if item["route"] == unit["route"])
    work_ns = campaign.duration_ns(preview["presently_executable_seconds"])
    if timing and row.get("command"):
        started, clock = timing
        stop = provider_deadline(settings.get("provider_stop_utc"), clock)
        cutoff = parent_deadline(stop if stop is not None else started + campaign.FIVE_HOURS * NS)
        return hash_json(row["command"]), qualification_budget(work_ns, seconds, clock() - started, cutoff - started)
    require(unit["route"] in preview["execution_order"] and row.get("command"), "owned route is deferred or lacks valid local inputs")
    if not dispatch:
        return hash_json(row["command"])
    require(unit["route"] in preview["launch_ready_order"] and preview["launch_readiness"] != "BLOCKED",
            "owned qualification needs its exact current resource profile")
    return hash_json(row["command"]), row["admission"].get("resource_estimates", ()), work_ns


def phase_evidence(local, plan, side, phase, *, references=None):
    references = local.get("phase_receipts", {}) if references is None else references
    receipt = references.get(phase)
    require(receipt and receipt.keys() == {"path", "sha256"}, f"waiting for independently pinned local Phase {phase} verification")
    report = pinned(local["_base"] / receipt["path"], receipt["sha256"])
    identity = (report["source_and_platform"] if phase == "A" else report["qualification"]["source_and_platform"])
    require(report["phase"] == phase and report["state"] == ("local-build-reproduced" if phase == "A" else "development-evidence-audited")
            and identity["host_sha256"] == plan["profiles"][side]["campaign_host_sha256"]
            and identity["revision"] == plan["source"]["revision"] and identity["tree"] == plan["source"]["tree"],
            "local phase receipt has a substituted host, source or verdict")
    if phase == "A":
        require(report.get("compact_release_sha256") == campaign.RELEASE_PIN
                and all(pin(report.get(field)) for field in ("native_library_sha256", "requirements_dev_sha256")),
                "Phase A lacks the verified build and release assets")
    else:
        prior = phase_evidence(local, plan, side, "A", references=references)
        qualification = report["qualification"]
        accepted = qualification["merged_evidence"]
        require(report.get("phase_a_sha256") == prior and identity.get("roster_sha256") == plan["inventory"]["roster_sha256"],
                "Phase B does not bind this host's verified Phase A and frozen roster")
        valid = campaign.REAL_QUALIFICATION | {"FIXTURE_ONLY", "NEGATIVE_GATE_ONLY"}
        required = [plan["units"][key] for key in assigned(plan, side)
                    if plan["units"][key]["route"] and plan["units"][key]["phase"] == "B"]
        protocols = qualification.get("beir_protocols", {})
        require(accepted and all(accepted.get(row["route"], {}).get("status") in valid
                or row["route"] == campaign.BEIR_SWEEP and protocols for row in required),
                "Phase B lacks audited receipts for the assigned development work")
        for row in required:
            coords = row["coordinates"]
            if not coords:
                continue
            if "timing_protocol" in coords and protocols:
                require(coords["corpus"] in protocols.get(coords["timing_protocol"], {}).get("coverage", ()),
                        "Phase B is missing an assigned BEIR corpus and protocol")
                continue
            evidence = accepted[row["route"]]
            variants = [part["tested_variant"] for part in evidence.get("parts", [evidence])]
            if "stress_level" in coords:
                require(any(coords["stress_level"] in variant.get("stress_indices", ()) for variant in variants),
                        "Phase B is missing an assigned stress level")
            if "timing_protocol" in coords:
                require(any(coords["corpus"] in variant.get("corpora", ()) and
                            coords["timing_protocol"] == variant.get("protocol") for variant in variants),
                        "Phase B is missing an assigned BEIR corpus and protocol")
    return receipt["sha256"]


def verify_report_sessions(plan, local, side, ledger):
    for phase, ref in local["phase_receipts"].items():
        report = pinned(local["_base"] / ref["path"], ref["sha256"])
        summary = report if phase == "A" else report["qualification"]
        sessions = {row["status_sha256"] for row in summary["sessions"]}
        for protocol in summary.get("beir_protocols", {}).values():
            require(hash_json(protocol["verification"]) == protocol["verification_sha256"],
                    "changed BEIR verification")
            sessions.update(row["status_sha256"] for row in protocol["verification"]["sessions"])
        for key in assigned(plan, side):
            unit = plan["units"][key]
            if unit["route"] and unit["phase"] == phase and not unit["alias"]:
                terminal = ledger.latest.get(key, {})
                require(terminal.get("state") == "complete" and terminal["evidence_sha256"] in sessions,
                        "phase report omits the committed local session")


def verified_reports(plan, local, side):
    peer = "B" if side == "A" else "A"
    other = local.get("availability", {}).get("peer_phases")
    require(other and local.get("phase_receipts") and all(ref.keys() == {"A", "B"} for ref in
            (other, local["phase_receipts"])), "waiting for the peer's independently retained Phase A and B reports")
    return {name: {"A": refs["A"]["sha256"], "B": phase_evidence(local, plan, name, "B", references=refs)}
            for name, refs in ((side, local["phase_receipts"]), (peer, other))}


def apply_decision(plan, side, local, args):
    require(plan.get("execution_contract") == EXECUTION_CONTRACT and not plan["gates"]
            and args.get("Bundle") and args.get("TrustedDigest") and len(args.get("SideHeadDigest", [])) == 2,
            "decision needs a current executable plan, pinned decision and both retained heads")
    decision = pinned(args["Bundle"], args["TrustedDigest"])
    require(decision.get("kind") != "split-retry", "use AuthorizeRetry for a deferred attempt")
    require(hash_json(decision) == args["TrustedDigest"] and decision["heads"] == dict(zip(SIDES, args["SideHeadDigest"])),
            "decision uses stale independently retained heads")
    _, custody, _, _ = approval_path(local, plan, side)
    initial, _ = allocation(plan, local_path(local, "allocation"), local["allocation_sha256"], side)
    identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
    with study_lock(custody):
        ledger = Reservations(custody, identity, local["head_sha256"])
        scope = decision_scope(plan, ledger, initial["operations"], decision)
        if scope["reports"]:
            require(verified_reports(plan, local, side) == scope["reports"], "decision substitutes A/B reports")
            verify_report_sessions(plan, local, side, ledger)
        if decision["kind"] == "calibration":
            key, = [key for key, row in plan["units"].items() if row["operation"] == "protected-calibration"]
            if key not in assigned(plan, side):
                peer = "B" if side == "A" else "A"
                report = side_receipt(plan, peer, args["PeerReceipt"], local["peer_sha256"])
                row = report["evidence"][key]
                require(report["head_sha256"] == decision["heads"][peer]
                        and report["allocation_sha256"] == local["allocation_sha256"]
                        and report["decisions"] == scope["decisions"][:-1] and row["state"] == "complete"
                        and row["verification_sha256"] == scope["calibration"], "peer calibration evidence differs")
        ledger.append("decision", decision=decision)
        return emit(dict(state="decision-retained", head_sha256=ledger.head, decision_sha256=args["TrustedDigest"]),
                    args.get("Destination"))


def require_dependencies(plan, local, side, unit, ledger, peer_path):
    peer = "B" if side == "A" else "A"
    canonical = canonical_work(plan)
    peer_receipt = None
    verified = {}
    for dep in unit["depends"]:
        info = plan["units"][dep]
        if info["label"] in {"verify:A", "verify:B", "eligibility:C"}:
            continue  # Verified by the original phase and design checks before reservation.
        key = canonical[dep]
        if key in assigned(plan, side):
            row = ledger.latest.get(key, {})
            require(row.get("kind") == "terminal" and row["state"] == "complete",
                    f"waiting for the original verified local receipt for {info['label']}")
            verified_pin = row["evidence_sha256"]
        else:
            require(peer_path and local.get("peer_sha256"), f"waiting for the independently pinned peer receipt for {info['label']}")
            if peer_receipt is None:
                peer_receipt = side_receipt(plan, peer, peer_path, local["peer_sha256"])
                require(peer_receipt["schema"] == 2 or plan["synthetic"], "peer prerequisite needs a verified side archive")
                if plan.get("execution_contract", 1) >= 4:
                    require(peer_receipt["allocation_sha256"] == local["allocation_sha256"]
                            and local["_scope"]["decisions"][:len(peer_receipt["decisions"])] == peer_receipt["decisions"],
                            "peer receipt has a different allocation or decision history")
            record = peer_receipt["evidence"].get(key, {})
            require(peer_receipt["binding"] == binding(plan, peer) and key in assigned(plan, peer)
                    and record.get("state") == "complete" and pin(record.get("verification_sha256")),
                    f"peer receipt does not verify the allocated prerequisite {info['label']}")
            verified_pin = record["verification_sha256"]
        if info["operation"] == "protected-calibration":
            require(local["_scope"]["calibration"] == verified_pin,
                "calibration decision differs from the verified result or frozen registration")
        verified[key] = verified_pin
    return verified


def paired_evidence(plan, side, settings, out, *, before=False):
    from .paired_study import verify_execution
    from .research_assurance import open_attestation

    paired = settings["paired"]
    public, registration = (read_json(paired[name].read_bytes()) for name in ("public", "registration"))
    require(hash_json(public) == plan["paired"]["public_sha256"]
            and hash_json(registration) == plan["paired"]["registration_sha256"],
            "paired execution differs from the frozen registration or schedule")
    approval = paired["study_attestation_sha256"]
    attested, _ = open_attestation(paired["study_attestation"], approval, plan["source"]["revision"])
    action = attested["plan"]["operations"]["paired-study"]
    whole = plan["paired_mode"] == "whole"
    approved_terms = action["whole_split" if whole else "two_host"]
    split = capture_terms(plan, side, public, registration, out, paired["execution_anchor"],
                          wall_seconds=approved_terms["wall_seconds"])
    require(split[1] == approved_terms, "paired operation approval differs from the child grid and bindings")
    grid = split[0]
    head = paired["execution_anchor_sha256"]
    anchor = paired["execution_anchor"]
    if not before:
        history = sorted(anchor.glob("*.json"))
        require(history and any(file_hash(path) == head for path in history),
                "terminal capture does not extend the independently pinned paired checkpoint")
        head = file_hash(history[-1])
    report = verify_execution(public, registration, out, approval, anchor, head, split=None if whole else split)
    if before:
        require(not report["scoring_closed"] and report["status"] != "complete", "paired work is complete or closed")
    return grid, report


def execute(root, powershell, plan, side, key, unit, args, child, local, *, entered=None):
    if entered is None:
        entered = monotonic_ns()
    require(plan.get("execution_contract") == EXECUTION_CONTRACT, "rebuild and reapprove the split for the current execution contract")
    require(not plan["gates"], "launch pending: " + ", ".join(plan["gates"]))
    out, custody, operations, eligibility_pin = approval_path(local, plan, side)
    require(key in operations, "waiting for an independently approved exact operation allocation")
    plan_out = out / local.get("_scope", {}).get("directories", {}).get(key, key)
    require(Path(child["RunPath"]) == plan_out and child.get("Config"), "set the exact allocated run path and private config")
    terms = operations[key]
    seconds = child.get("BudgetSeconds", campaign.FIVE_HOURS)
    require(seconds <= terms["max_seconds"] and config_digest(child["Config"]) == terms["config_sha256"],
            "requested budget or private config differs from the independent allocation")
    if args["Mode"] == "Run":
        require(seconds >= unit.get("task_seconds", {}).get(side, 0),
                "approved time must cover the split task including its 20% margin")
    executing_host = verify_host(root, plan, side, local, child["Config"])
    settings = campaign.config(Path(child["Config"]))
    require("_scope" in local, "initialize the independently pinned side custody before execution")
    profile = local["_scope"]["profile"]
    check_time(profile, settings, seconds, entered)
    require(prepare(plan, side, local, download=False, seconds=seconds, work=key)["ready"], "assigned assets are missing or differ")
    stop = provider_deadline(settings["provider_stop_utc"], monotonic_ns)
    cutoff = parent_deadline(stop)
    deadline = min(entered + seconds * NS, cutoff)
    floor = settings.get("minimum_output_free_bytes", 1)
    resources = ()
    required_ns = 0
    phase_pin = None
    scientific_pin = None
    original_seconds = None
    if unit["phase"] != "A":
        phase_pin = phase_evidence(local, plan, side, "A")
    if child["Profile"] == campaign.FINAL:
        require(child.get("EnableFinalMeasurement"), "provide explicit -EnableFinalMeasurement after independent approval")
        require(eligibility_pin and verified_reports(plan, local, side) == local["_scope"]["reports"],
                "independent eligibility decision differs from the split design")
    elif seconds > 900:
        require(child.get("EnableFiveHour"), "provide explicit -EnableFiveHour after owner approval")
    context = None
    if unit["operation"]:
        from .__main__ import protected_operation_binding

        configured = settings.get("final_operations", {})
        require(unit["operation"] in configured, "waiting for exact named operation inputs")
        admission = approved_campaign.preflight(unit["phase"], unit["operation"], configured[unit["operation"]],
                                                plan_out, campaign.merge_identity(root))
        operation_sha = hash_json(admission)
        _, parsed = approved_campaign.operation_command(unit["phase"], unit["operation"], configured[unit["operation"]], plan_out)
        from .split_sources import calibration_frame, frame_cells, named_input_pin

        scientific_pin = named_input_pin(unit["operation"], protected_operation_binding(parsed, root))
        if unit["operation"] == "protected-calibration" and unit.get("manifest", {}).get("schedule_sha256"):
            require(unit["cells"] == frame_cells(unit, calibration_frame(parsed.prepared / "calibration.public.json")),
                    "calibration inputs differ from the assigned schedule")
        require(seconds <= admission["wall_seconds"], "named operation exceeds approved wall reservation")
        profiles, _ = campaign.resource_evidence(settings)
        anchor = approved_campaign.operation_anchor(configured[unit["operation"]], plan_out)
        _, cap = approved_campaign.named_allowance(admission["wall_seconds"])
        resources = [observed_resources(profiles, unit["operation"], identity=campaign.merge_identity(root),
                     workload=dict(phase=unit["phase"], operation=unit["operation"]),
                     inputs={"attestation_sha256": admission["attestation_sha256"]},
                     paths=destinations(plan_out, admission["argv"], custody=anchor), cap_ns=cap)]
        wall = approved_campaign.named_admission(unit["operation"], admission["wall_seconds"], seconds,
                                                 entered_ns=entered, now_ns=monotonic_ns(), stop_ns=deadline)
        require(wall["admitted"], "named operation cannot fit before the effective stop")
        required_ns = wall["required_ns"]
    elif unit["route"]:
        if args["Mode"] == "Resume":
            from .campaign_watchdog import qualification_history

            original_seconds, spent_ns, previous = qualification_history(
                plan_out.with_name(plan_out.name + ".watchdog"), child.get("TrustedDigest"))
            require(original_seconds <= 900 or child.get("EnableFiveHour"), "resume needs explicit -EnableFiveHour")
            require(file_hash(plan_out / "status.json") == previous.get("status_sha256"),
                    "qualification status differs from the previous watchdog checkpoint")
            cutoff = min(cutoff, entered + (original_seconds - (spent_ns + NS - 1) // NS) * NS)
            deadline = min(deadline, cutoff)
        preview_child = child | {"Route": ["B01" if unit["route"] == "B00" else unit["route"]]}
        operation_sha, resources, required_ns = scoped_qualification(root, unit, settings, plan_out, original_seconds or seconds,
                                                                   preview_child, dispatch=True)
        scientific_pin = operation_sha
        if plan_out != out / key:
            scientific_pin = scoped_qualification(root, unit, settings, out / key, seconds, preview_child)
            require(scientific_pin == next(grant["operation_sha256"] for directory, grant in
                    local["_scope"]["runs"].values() if directory == key), "retry changes the original workload")
    else:
        require(unit["phase"] == "D", "no approved capture adapter")
        context = paired_context(plan, side, args)
        argv = campaign.paired_command(settings, args_namespace(child))
        from .__main__ import parse_operation, protected_operation_binding

        _, parsed = parse_operation(argv[3:])
        operation_sha = hash_json(protected_operation_binding(parsed, root, split=context is not None))
        scientific_pin = operation_sha
        grid, _ = paired_evidence(plan, side, settings, plan_out, before=True)
        from .paired_study import block_allowance_ns, paired_admission
        from .models import CALLBACK_SECONDS

        profiles, _ = campaign.resource_evidence(settings)
        registration = read_json(settings["paired"]["registration"].read_bytes())
        reserve = min(600 * NS, max(2 * NS, seconds * NS // 10))
        pending = grid
        if args["Mode"] == "Resume":
            from .paired_study import completed_cells

            captured = {spec["key"] for spec, _ in completed_cells(plan_out, grid)}
            pending = [spec for spec in grid if spec["key"] not in captured]
        require(pending, "no pending registered paired work")
        floor = max(floor, registration["execution"]["minimum_output_free_bytes"])
        for block in dict.fromkeys(spec["block"] for spec in pending):
            specs = [spec for spec in pending if spec["block"] == block]
            resources = (*resources, observed_resources(
                profiles, f"paired-study/{block}", identity=executing_host, workload=specs,
                inputs=dict(registration_sha256=hash_json(registration)),
                paths=destinations(plan_out, (), custody=settings["paired"]["execution_anchor"]),
                cap_ns=registration["execution"]["wall_seconds"] * NS - reserve, safety_floor_ns=block_allowance_ns(specs)))
        startup = CALLBACK_SECONDS * NS
        first = resources[0]
        require(first.get("predicted_work_after_startup_ns") is not None,
                "paired resource profile needs a separate cold startup measurement")
        wall = paired_admission(pending, now_ns=monotonic_ns(), authorized_stop_ns=entered + seconds * NS,
                                stop_ns=deadline, reserve_ns=reserve, startup_ns=startup,
                                cold_upper_ns=max(first["predicted_ns"], startup + first["predicted_work_after_startup_ns"]))
        require(wall["admitted"], "the next entire paired block cannot fit before the effective stop")
        required_ns = wall["required_ns"]
    require(terms["operation_sha256"] == operation_sha, "original operation bytes differ from the custodian's allocation")
    frozen_operation = unit.get("manifest", {}).get("operation_sha256")
    require(not frozen_operation or frozen_operation == scientific_pin,
            "selected command or protected input binding differs from the independently reviewed workload")
    require(all(item["reason_code"] == "priced" for item in resources), "missing or stale exact resource profile")
    locations = [(role, Path(path), size) for item in resources for role, path, size in item["required_incremental_bytes"]]
    if not locations:
        locations = [("output", plan_out, 0)]
    require_storage(storage_volumes(locations, output_floor=floor, probe=True))
    identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
    plan_out.parent.mkdir(parents=True, exist_ok=True)
    with gpu_lock(plan["profiles"][side]["identity_sha256"]), study_lock(custody):
        ledger = Reservations(custody, identity, local["head_sha256"])
        prerequisites = require_dependencies(plan, local, side, unit, ledger, args.get("PeerReceipt"))
        for dep in unit["depends"]:
            label = plan["units"][dep]["label"]
            if label == "verify:A" and phase_pin:
                prerequisites[dep] = phase_pin
            elif label == "eligibility:C" and child["Profile"] == campaign.FINAL:
                prerequisites[dep] = eligibility_pin
        spent = sum(record.get("charged_ms", record["budget_ms"]) for record in ledger.attempts.values())
        require(spent + 1000 * seconds <= profile["reservation_ms"], "external cumulative reservation is exhausted")
        billed = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(profile["start_utc"])).total_seconds() * 1000))
        billed += max(0, 1000 * seconds - (monotonic_ns() - entered) // 1_000_000) + profile["shutdown_ms"]
        require(billed <= profile["wall_ms"] and billed * profile["rate_micros_per_hour"] <= profile["budget_micros"] * 3_600_000,
                "requested dispatch and shutdown exceed this account's authorized wall or spend")
        resume = args["Mode"] == "Resume"
        prior = ledger.latest.get(key)
        if ledger.retry_pending(key):
            directory, prior_grant = local["_scope"]["runs"][prior["attempt"]]
            verify_deferral(root, out / directory, unit, prior, prior_grant)
            require(not resume and not plan_out.exists() and not plan_out.with_name(plan_out.name + ".watchdog").exists(),
                    "approved retry requires Run with fresh output and watchdog paths")
        require(not resume or prior and prior["evidence_sha256"] and prior["evidence_sha256"] == child.get("TrustedDigest"),
                "resume requires the independently retained prior watchdog or execution checkpoint")
        require_storage(storage_volumes(locations, output_floor=floor))
        checkpoint = settings["paired"]["execution_anchor_sha256"] if context else None
        if context and resume:
            paired_attempts(plan_out, settings["paired"]["execution_anchor"], ledger, key)
            require(prior.get("inner_head") == checkpoint, "resume changes the last verified paired checkpoint")
        now = monotonic_ns()
        if unit["route"]:
            quote = qualification_budget(required_ns, seconds, now - entered, cutoff - entered, original=original_seconds)
            if not quote["admitted"]:
                emit(dict(state="deferred-before-reservation", work=key, budget=quote))
                return 3
        else:
            slack = dispatch_slack(seconds, deadline, now, required_ns)
            require(slack >= 0, "child dispatch and cleanup exceed the effective stop")
            emit(dict(work=key, elapsed_preflight_ns=now - entered, remaining_dispatch_ns=slack))
        start = ledger.start(key, seconds, resume, prerequisites=prerequisites, checkpoint=checkpoint, scope=terms)
        observer = None
        result = "unresolved"
        try:
            try:
                folder = display_folder(out, custody, side)
                folder.mkdir(exist_ok=True)
                observer = AttemptDisplay(plan, side, key, start, ledger.latest, folder,
                                          Display(args.get("ProgressMode", "Auto")), seconds)
                observer.thread.start()
            except (OSError, RuntimeError, ValueError):
                observer = None
            emit(dict(state="reserved", work=key, attempt=start["attempt"], head_sha256=ledger.head))
            sys.stdout.flush()
            code = original(root, powershell, child, None if context is None else context | {"head_sha256": ledger.head},
                            measured=True, progress=observer.path if observer else None, deadline=deadline)
            details = {}
            if context:
                _, report = paired_evidence(plan, side, settings, plan_out)
                result, evidence, elapsed_ms, details = paired_attempts(
                    plan_out, settings["paired"]["execution_anchor"], ledger, key, code)
                require(details["inner_head"] == report["head_sha256"] and
                        (result == "complete") == (report["status"] == "complete"), "paired terminal mismatch")
            else:
                result, evidence, elapsed_ms = terminal_result(root, plan_out, unit, code, child)
            ledger.append("terminal", work=key, attempt=start["attempt"], state=result, budget_ms=1000 * seconds,
                          evidence_sha256=evidence, returncode=code, elapsed_ms=elapsed_ms,
                          charged_ms=min(elapsed_ms, 1000 * seconds) if elapsed_ms is not None and result != "unresolved"
                          else 1000 * seconds, **details)
            emit(dict(state=result, work=key, head_sha256=ledger.head, exit_code=code))
            return code
        finally:
            if observer:
                observer.finish(result if ledger.latest[key]["kind"] == "terminal" else "unresolved", ledger.latest)


def terminal_result(root, out, unit, code, child):
    status = out / "status.json"
    evidence = file_hash(status) if status.is_file() else None
    previous = child.get("TrustedDigest")
    receipts = []
    for path in out.with_name(out.name + ".watchdog").glob("*.json"):
        record = read_json(path.read_bytes())
        if child.get("reservation_sha256") and record.get("reservation_sha256") != child["reservation_sha256"]:
            continue
        if (record.get("state") in {"exited", "hard-deadline"} and 0 <= record.get("elapsed_ns", -1) <= record["budget_seconds"] * NS
                and record.get("process_tree", {}).get("remaining_job_processes") == 0
                and (not unit["route"] or record.get("qualification", {}).get("previous_sha256") == previous)):
            receipts.append((path, record))
    if len(receipts) != 1:
        return "unresolved", None, None
    watchdog, record = receipts[0]
    elapsed = (record["elapsed_ns"] + 999_999) // 1_000_000
    if code == 124 and ((record["state"] == "hard-deadline" and record.get("exit_code") is None)
                        or (record["state"] == "exited" and record.get("exit_code") == 124)):
        return "interrupted", file_hash(watchdog), elapsed
    if record["state"] != "exited" or record["exit_code"] != code:
        return "unresolved", file_hash(watchdog), elapsed
    try:
        if code in {0, 3} and unit["route"] and evidence and record.get("status_sha256") == evidence:
            if record.get("qualification"):
                from .campaign_watchdog import qualification_history

                qualification_history(watchdog.parent, file_hash(watchdog))
            verified = campaign.verify_qualification(root, out, evidence)
            row = next(row for row in verified["rows"] if row["route"] == unit["route"])
            if row["status"] in campaign.REAL_QUALIFICATION | {"FIXTURE_ONLY", "NEGATIVE_GATE_ONLY"}:
                if child.get("execution_contract", EXECUTION_CONTRACT) >= 10 and unit.get("manifest", {}).get("schedule_sha256"):
                    from .split_sources import executed_frame, frame_cells

                    blocks = executed_frame(out, unit)
                    if blocks is not None:
                        require(unit["cells"] == frame_cells(unit, blocks),
                                "executed controls or offers differ from the assigned schedule")
                if (unit["route"] == "B02" and child.get("execution_contract", EXECUTION_CONTRACT) >= 8
                        and unit.get("manifest", {}).get("schedule_sha256")):
                    from .split_sources import pilot_cells, pilot_source

                    require(unit["cells"] == pilot_cells(pilot_source(out / "B02/inputs/development.public.json")),
                            "verified pilot differs from the assigned histories")
                if unit["route"] == campaign.BEIR_SWEEP and child.get("execution_contract", EXECUTION_CONTRACT) >= 7:
                    from .split_inventory import sweep_cells

                    coords, variant = unit["coordinates"], row["tested_variant"]
                    require(variant["corpora"] == [coords["corpus"]] and variant["protocol"] == coords["timing_protocol"]
                            and variant["projected"] == 18 and variant["timed"] == 9
                            and unit["cells"] == sweep_cells(coords), "verified sweep differs from the assigned roster")
                return "complete", evidence, elapsed
            if (code == 3 and previous is None and record.get("qualification") and verified["state"] == "incomplete"
                    and row["status"] in {"BLOCKED", "NOT_RUN", "OMITTED_BUDGET"}
                    and all(not ({"resources", "exit_code", "receipt", "elapsed_ns"} & item.keys())
                            for item in verified["rows"])
                    and all(path.name in {"status.json", "plan.json", "study.lock"} for path in out.iterdir())):
                return "deferred", evidence, elapsed
        elif unit["operation"] and evidence and code in {0, 3}:
            terminal = approved_campaign.verify(out, unit["phase"], evidence, require_watchdog=True)
            if terminal["exit_code"] == 0 and terminal["operation"] == unit["operation"]:
                if (unit["operation"] == "protected-calibration" and child.get("execution_contract", EXECUTION_CONTRACT) >= 10
                        and unit.get("manifest", {}).get("schedule_sha256")):
                    from .registration import calibration_report
                    from .split_sources import calibration_frame, frame_cells

                    folder = out / "evidence"
                    report = calibration_report(folder)
                    require(report["status"] == "complete/audited" and report["full_cohort"]
                            and unit["cells"] == frame_cells(unit, calibration_frame(folder / "inputs/calibration.public.json")),
                            "calibration receipt differs from the assigned schedule")
                return "complete", evidence, elapsed
    except (OSError, ValueError, KeyError, StopIteration):
        return "failed", file_hash(watchdog), elapsed
    return ("unresolved" if code in {0, 3} else "failed"), file_hash(watchdog), elapsed


def paired_attempts(out, anchor, ledger, key, code=None):
    """Join the verified inner inventory to outer reservations in chain order."""
    starts = [row for row in ledger.history if row["kind"] == "start" and row["work"] == key]
    folder = out.with_name(out.name + ".watchdog")
    paths = list(folder.glob("*.json"))
    require(starts and len(paths) == len(starts) and all(not p.is_symlink() and not p.is_junction() for p in paths)
            and len(list(anchor.glob("*.json"))) == 1 + 2 * len(starts), "unbound paired watchdog or session")
    parent = file_hash(anchor / "000000000.json")
    for index, start in enumerate(starts):
        event = ledger.attempts[start["attempt"]]
        active = event["kind"] == "start"
        require(not active or index == len(starts) - 1 and type(code) is int, "unresolved paired reservation")
        status = code if active else event["returncode"]
        head = hash_json(start)
        _, watchdog, elapsed = terminal_result(None, out, {"route": None, "operation": None}, status,
                                               {"reservation_sha256": head})
        require(watchdog and elapsed, "missing or ambiguous paired watchdog timing")
        proof = next(read_json(p.read_bytes()) for p in paths if file_hash(p) == watchdog)
        first = anchor / f"{2 * index + 1:09d}.json"
        last = anchor / f"{2 * index + 2:09d}.json"
        opening, closing = read_json(first.read_bytes()), read_json(last.read_bytes())
        worker = closing["receipt"]
        session = worker["session"]
        require(start["checkpoint"] == parent == opening["prior"] and closing["prior"] == file_hash(first)
                and opening["kind"] == "start" and closing["kind"] == "terminal"
                and opening["receipt"]["reservation_sha256"] == worker["reservation_sha256"] == head
                and opening["receipt"]["session"] == session and worker["remaining_job_processes"] == 0
                and file_hash(out / "executions" / f"{session}.json") == hash_json(worker)
                and proof["budget_seconds"] * 1000 == start["budget_ms"] == worker["seconds"] * 1000
                and type(proof["elapsed_ns"]) is int and 0 <= worker["elapsed_ns"] <= proof["elapsed_ns"]
                and proof["state"] == "exited" and proof["exit_code"] == status
                and (124 if worker["exit_code"] is None else worker["exit_code"]) == status,
                "paired worker, checkpoint, cleanup or watchdog differs from reservation")
        parent = file_hash(last)
        details = dict(watchdog_sha256=watchdog, inner_head=parent, session=session)
        stopped = status == 124 or status == 3 and worker["reason"] in {"deferred-before-block", "deferred-before-dispatch"}
        state = "interrupted" if stopped else "complete" if status == 0 else "failed"
        evidence = file_hash(out / "measurement.json") if state == "complete" else watchdog
        if state == "complete":
            require(read_json((out / "measurement.json").read_bytes())["session"] == session,
                    "completion belongs to a different paired session")
        if active:
            return state, evidence, elapsed, details
        require(all(event.get(k) == v for k, v in details.items()) and event["state"] == state
                and event["evidence_sha256"] == evidence and event["elapsed_ms"] == elapsed
                and event["charged_ms"] == (start["budget_ms"] if "recovery_sha256" in event else elapsed),
                "retained paired result or charge differs from verified attempt")


def verify_deferral(root, run, unit, prior, grant):
    require(prior.get("state") == "deferred" and prior.get("returncode") == 3
            and prior.get("elapsed_ms") is not None and pin(prior.get("evidence_sha256"))
            and terminal_result(root, run, unit, 3, {}) == ("deferred", prior["evidence_sha256"], prior["elapsed_ms"]),
            "retry needs audited zero-exposure evidence and cleanup")
    rows = read_json((run / "plan.json").read_bytes())["rows"]
    commands = [row["command"] for row in rows if row["route"] == unit["route"]]
    require(len(commands) == 1 and hash_json(commands[0]) == grant["operation_sha256"],
            "deferred operation differs from its original grant")


def authorize_retry(root, plan, side, key, local, args):
    unit = owned(plan, side, key)
    require(unit["route"] and plan.get("execution_contract") == EXECUTION_CONTRACT and not plan["gates"]
            and args.get("Bundle") and args.get("TrustedDigest"), "retry needs a pinned independent qualification grant")
    approval = pinned(args["Bundle"], args["TrustedDigest"])
    require(approval["kind"] == "split-retry" and approval["work"] == key
            and hash_json(approval) == args["TrustedDigest"], "retry approval has different work or encoding")
    out, custody, operations, _ = approval_path(local, plan, side)
    identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
    with study_lock(custody):
        ledger = Reservations(custody, identity, local["head_sha256"])
        initial, _ = allocation(plan, local_path(local, "allocation"), local["allocation_sha256"], side)
        scope = decision_scope(plan, ledger, initial["operations"], approval)
        run = out / local["_scope"]["directories"].get(key, key)
        verify_deferral(root, run, unit, ledger.latest.get(key, {}), operations[key])
        fresh = out / scope["directories"][key]
        require(not fresh.exists() and not fresh.with_name(fresh.name + ".watchdog").exists(),
                "retry needs a fresh output path")
        ledger.append("retry", approval=approval)
        return emit(dict(state="retry-authorized", work=key, head_sha256=ledger.head, directory=fresh.name),
                    args.get("Destination"))


def resolve_orphan(root, plan, side, key, local, args):
    unit = owned(plan, side, key)
    require(plan.get("execution_contract") == EXECUTION_CONTRACT and args.get("Config") and args.get("Bundle")
            and args.get("TrustedDigest"), "orphan resolution needs the exact side config and independently approved decision")
    out, custody, operations, _ = approval_path(local, plan, side)
    require(key in operations and config_digest(args["Config"]) == operations[key]["config_sha256"],
            "orphan resolution cannot change the original allocated inputs")
    verify_host(root, plan, side, local, args["Config"])
    run = out / local["_scope"]["directories"].get(key, key)
    require(Path(args["RunPath"]).resolve() == run, "orphan resolution applies only to the allocated side work directory")
    decision = pinned(args["Bundle"], args["TrustedDigest"])
    identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
    with gpu_lock(identity["host"]), study_lock(custody):
        ledger = Reservations(custody, identity, local["head_sha256"])
        start = ledger.latest.get(key, {})
        require(start.get("kind") == "start" and decision == dict(schema=1, kind="split-orphan-resolution",
                binding=binding(plan, side), work=key, attempt=start["attempt"], head_sha256=ledger.head,
                watchdog_sha256=decision.get("watchdog_sha256")) and pin(decision.get("watchdog_sha256")),
                "orphan decision does not bind the active attempt and current independent head")
        watchdog = [path for path in run.with_name(run.name + ".watchdog").glob("*.json")
                    if not path.is_symlink() and not path.is_junction() and file_hash(path) == decision["watchdog_sha256"]]
        require(len(watchdog) == 1, "orphan cleanup lacks its independently retained original watchdog")
        proof = pinned(watchdog[0], decision["watchdog_sha256"])
        require(proof["state"] in {"exited", "hard-deadline"} and proof["process_tree"]["remaining_job_processes"] == 0,
                "orphan process cleanup is unresolved")
        code = 124 if proof["state"] == "hard-deadline" else proof["exit_code"]
        details = {}
        if "component" in unit["coordinates"]:
            settings = campaign.config(Path(args["Config"]))
            _, report = paired_evidence(plan, side, settings, out / key)
            state, evidence, elapsed, details = paired_attempts(
                out / key, settings["paired"]["execution_anchor"], ledger, key, code)
            require(details["watchdog_sha256"] == decision["watchdog_sha256"]
                    and details["inner_head"] == report["head_sha256"], "orphan paired checkpoint mismatch")
        else:
            state, evidence, elapsed = terminal_result(root, run, unit, code, {
                "TrustedDigest": proof.get("qualification", {}).get("previous_sha256")
            })
        require(elapsed is not None, "cleanup does not match the original bounded attempt")
        ledger.append("terminal", work=key, attempt=start["attempt"], state=state, budget_ms=start["budget_ms"],
                      elapsed_ms=elapsed, charged_ms=start["budget_ms"], evidence_sha256=evidence, returncode=code,
                      recovery_sha256=args["TrustedDigest"], **details)
        return emit(dict(state=state, work=key, head_sha256=ledger.head, original_exit_code=code), args.get("Destination"))


def args_namespace(child):
    from argparse import Namespace

    return Namespace(mode="run", run_path=Path(child["RunPath"]), budget_seconds=child.get("BudgetSeconds", 18000),
                     entered_ns=None, boot_tick=None)


def paired_context(plan, side, args):
    return dict(path=args["SplitPlan"], digest=plan["digest"], side=side, side_config=args["SideConfig"])


def visible_checks(plan, side, local):
    checked = {}
    for phase in ("A", "B"):
        try:
            phase_evidence(local, plan, side, phase)
        except (OSError, ValueError, KeyError):
            continue
        for key in assigned(plan, side):
            if plan["units"][key]["label"] == f"verify:{phase}":
                checked[key] = dict(kind="terminal", state="complete")
    return checked


def observe_history(plan, side, local):
    try:
        out, custody, _, _ = approval_path(local, plan, side)
        identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
        ledger = Reservations(custody, identity, local["head_sha256"], observe=True)
        return ledger, display_folder(out, custody, side)
    except (OSError, ValueError, KeyError):
        return None, None


def show_table(plan, side, args, local=None):
    ledger, folder = observe_history(plan, side, local) if local else (None, None)
    latest = visible_checks(plan, side, local) if local else {}
    if ledger:
        latest.update(ledger.latest)
    view = timetable(plan, side, latest, active_snapshot(folder, plan, side, ledger.latest) if folder else None)
    display = Display(args.get("ProgressMode", "Auto"))
    try:
        display.write(table_lines(view, compact=not args.get("FullTimetable")))
    finally:
        display.close()
    return view


def inspect_queue(plan, side, args, local):
    display = Display(args.get("ProgressMode", "Auto"))
    ledger, folder = observe_history(plan, side, local)
    checked = visible_checks(plan, side, local)
    view, active = timetable(plan, side), None
    try:
        while True:
            active = active_snapshot(folder, plan, side, ledger.latest) if folder else None
            view = timetable(plan, side, checked | (ledger.latest if ledger else {}), active)
            if not args.get("Watch"):
                display.write(table_lines(view, compact=not args.get("FullTimetable")))
                break
            display.render(view)
            sleep(1)
            if ledger:
                try:
                    ledger.refresh()
                except (OSError, ValueError, KeyError):
                    ledger, folder = None, None
    except KeyboardInterrupt:
        pass
    finally:
        display.close()
    queue = plan["feasibility"].get("forecast", {}).get("hosts", {}).get(side, {}).get("queue", [])
    selected = next((row for row in view["rows"] if row["work"] == args.get("WorkId")), None)
    waiting = None
    if folder:
        try:
            candidate = read_json((folder / "queue.json").read_bytes())
            if candidate["binding"] == binding(plan, side) and candidate["head_sha256"] == ledger.head:
                waiting = candidate
        except (OSError, ValueError, KeyError):
            pass
    return emit(dict(binding=binding(plan, side), state=selected["state"] if selected else
                     "running" if active else "waiting" if waiting else "finished" if view["total"] is not None
                     and not view["outstanding"] else "queue",
                     queue=queue, timetable=view, gates=plan["gates"], waiting=waiting,
                     head_sha256=ledger.head if ledger else None,
                     independently_retained=bool(ledger and ledger.head == local["head_sha256"])),
                args.get("Destination"))


def run_queue(root, powershell, side, args, plan, local, started):
    view = show_table(plan, side, args, local)
    units = plan["units"]
    queue = [row["work"] for row in sorted((row for row in view["rows"] if row["timed"]), key=lambda row: row["number"])]
    requested = set(args.get("Route", ()))
    if requested:
        require(len(requested) == len(args["Route"]) and requested <= {units[work]["route"] for work in assigned(plan, side)},
                "queue contains a duplicate or unowned route")
        if "B01" in requested:
            requested.add("B00")
    queue = [key for key in queue if (not requested or units[key]["route"] in requested)
             and args.get("Phase") in {None, units[key]["phase"]}
             and args.get("Operation") in {None, units[key]["operation"]}
             and args.get("Profile") in {None, campaign.QUALIFICATION if units[key]["route"] else campaign.FINAL}]
    end = started + args.get("BudgetSeconds", campaign.FIVE_HOURS) * NS
    ledger = None
    waiting = list(plan["gates"])
    next_key = None
    folder = None
    last_code = 0
    resume = args["Mode"] == "Resume"
    if not waiting and args.get("Config"):
        out, custody, operations, _ = approval_path(local, plan, side)
        identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
        try:
            folder = display_folder(out, custody, side)
        except ValueError:
            pass
        while True:
            ledger = Reservations(custody, identity, local["head_sha256"], observe=True)
            pending = [key for key in queue if ledger.latest.get(key, {}).get("state") != "complete"]
            if not pending:
                return emit(dict(binding=binding(plan, side), state="finished", timetable=timetable(plan, side, ledger.latest)),
                            args.get("Destination")) or last_code
            next_key = pending[0]
            if ledger.head != local["head_sha256"]:
                waiting = ["custodian must independently retain the current side head and update the side config"]
                break
            incomplete = {key: row for key, row in ledger.latest.items()
                          if row.get("state") != "complete" and not ledger.retry_pending(key)}
            if resume:
                eligible = [key for key, row in incomplete.items() if key in pending and row.get("state") == "interrupted"
                            and row.get("evidence_sha256") == args.get("TrustedDigest") and args.get("TrustedDigest")]
                if len(eligible) != 1 or len(incomplete) != 1:
                    waiting = ["resume needs one eligible interrupted attempt and its independently retained watchdog digest"]
                    break
                pending = eligible
                next_key = pending[0]
            elif incomplete:
                next_key = next(iter(incomplete))
                issue = incomplete[next_key].get("state", "orphaned")
                waiting = ["verified deferral needs an independently pinned fresh retry grant" if issue == "deferred"
                           else f"{issue} attempt requires its own recovery before queue dispatch"]
                break
            selected_start = monotonic_ns()
            remaining = (end - selected_start) // NS
            if remaining < 1:
                waiting = ["invocation budget elapsed before dispatch"]
                break
            waiting = []
            key = None
            config_sha = config_digest(args["Config"])
            for candidate in pending:
                unit = units[candidate]
                if candidate not in operations or operations[candidate]["config_sha256"] != config_sha:
                    waiting.append(f"{unit['label']}: exact config and independent operation allocation")
                    continue
                seconds = min(remaining, operations[candidate]["max_seconds"])
                if not resume and seconds < unit.get("task_seconds", {}).get(side, 0):
                    waiting.append(f"{unit['label']}: insufficient time for the approved task and 20% margin")
                    continue
                if (not unit["route"] and not args.get("EnableFinalMeasurement") or unit["route"]
                        and seconds > 900 and not args.get("EnableFiveHour")):
                    waiting.append(f"{unit['label']}: explicit owner enablement missing")
                    continue
                try:
                    require_dependencies(plan, local, side, unit, ledger, args.get("PeerReceipt"))
                    if unit["phase"] != "A":
                        phase_evidence(local, plan, side, "A")
                except (OSError, ValueError, KeyError) as error:
                    waiting.append(f"{unit['label']}: {error}" if isinstance(error, ValueError)
                                   else f"{unit['label']}: prerequisite evidence unavailable")
                    continue
                key = candidate
                break
            if not key:
                break
            unit = units[key]
            selected = {name: value for name, value in args.items() if name not in {
                "Route", "Destination", "EnableFinalMeasurement" if unit["route"] else "EnableFiveHour"
            }}
            if unit["route"]:
                selected.pop("Phase", None)
            directory = local["_scope"]["directories"].get(key, key)
            selected.update(WorkId=key, RunPath=str(out / directory), BudgetSeconds=seconds)
            last_code = dispatch(root, powershell, side, selected, entered=selected_start)
            if resume or last_code not in {0, 3}:
                return last_code
            if last_code == 3 and Reservations(custody, identity, ledger.head, observe=True).head == ledger.head:
                return last_code  # No reservation was made. Repeating preflight can only reduce the budget.
            # Only an external actor can update the independent pin between dispatches.
            local = local_config(args["SideConfig"], plan, side)
            _, _, operations, _ = approval_path(local, plan, side)
    view = timetable(plan, side, ledger.latest if ledger else None)
    directory = local.get("_scope", {}).get("directories", {}).get(next_key, next_key)
    command = (f".\\Run-PrimaAct-{side}.ps1 @common -Mode {args['Mode']} -WorkId {next_key} "
               f"-RunPath (Join-Path $runRoot '{directory}') -Config $operatorConfig -BudgetSeconds $approvedSeconds"
               if next_key else None)
    if command:
        row = ledger.latest.get(next_key)
        if row and row.get("state") == "deferred" and not ledger.retry_pending(next_key):
            command = (f".\\Run-PrimaAct-{side}.ps1 @common -Mode AuthorizeRetry -WorkId {next_key} "
                       "-Bundle $retryDecision -TrustedDigest $retryDigest")
        elif row and row.get("state") == "interrupted":
            command = command.replace("-Mode Run ", "-Mode Resume ") + " -TrustedDigest $watchdogPin"
        elif row and not ledger.retry_pending(next_key):
            command = None
        if command and not units[next_key]["route"]:
            command += " -EnableFinalMeasurement -PeerReceipt $peerCheckpoint"
    report = dict(binding=binding(plan, side), state="waiting", timetable=view, queue=queue,
                  head_sha256=ledger.head if ledger else None, waiting=waiting or ["scoped private config and exact authorization"],
                  next_work=next_key, next_command=command)
    if folder:
        try:
            folder.mkdir(exist_ok=True)
            replace(folder / "queue.json", {key: value for key, value in report.items() if key != "timetable"})
        except (OSError, ValueError):
            pass
    return emit(report, args.get("Destination")) or 3


def merge_beir(root, plan, side, paths, pins):
    from collections import defaultdict
    from .quick_panels import BEIR_SWEEP_CAPS

    by_protocol = defaultdict(list)
    for path, trusted in zip(paths, pins, strict=True):
        out = Path(path)
        status = pinned(out / "status.json", trusted)
        rows = [item for item in status["rows"] if item["route"] == campaign.BEIR_SWEEP
                and item["status"] in campaign.REAL_QUALIFICATION]
        if not rows:
            return None
        require(len(rows) == 1, "duplicate BEIR timing route")
        by_protocol[rows[0]["tested_variant"]["protocol"]].append((out, trusted))
    result = {}
    allowed = {tuple(plan["units"][key]["coordinates"].get(field) for field in ("timing_protocol", "corpus"))
               for key in assigned(plan, side) if plan["units"][key]["route"] == campaign.BEIR_SWEEP}
    for protocol, sessions in sorted(by_protocol.items()):
        require(protocol in BEIR_SWEEP_CAPS, "unregistered BEIR timing protocol")
        runs, digests = zip(*sessions, strict=True)
        merged = campaign.merge_qualification(root, runs, digests, allow_single=True)
        identity = merged["source_and_platform"]
        variant = merged["merged_evidence"][campaign.BEIR_SWEEP]["tested_variant"]
        require(identity["host_sha256"] == plan["profiles"][side]["campaign_host_sha256"]
                and identity["revision"] == plan["source"]["revision"] and identity["tree"] == plan["source"]["tree"]
                and variant["protocol"] == protocol and all((protocol, corpus) in allowed for corpus in variant["corpora"]),
                "BEIR timing evidence differs from the frozen host, source, protocol or corpus allocation")
        result[protocol] = dict(coverage=variant["corpora"], verification_sha256=hash_json(merged), verification=merged)
    return dict(schema=1, kind="prima-act-beir-coverage", binding=binding(plan, side), protocols=result)


def verify_phase_b(root, plan, side, child, destination):
    paths, pins = child.get("SessionPath", []), child.get("SessionDigest", [])
    require(child.get("Bundle") and child.get("TrustedDigest") and paths and len(paths) == len(pins),
            "Phase B needs the pinned local Phase A and qualification sessions")
    settings = campaign.config(Path(child["Config"]))
    timing, other = [], []
    for path, trusted in zip(paths, pins, strict=True):
        status = pinned(Path(path) / "status.json", trusted)
        timed = any(row["route"] == campaign.BEIR_SWEEP and row["status"] in campaign.REAL_QUALIFICATION
                    for row in status["rows"])
        (timing if timed else other).append((Path(path), trusted))
    require(other, "Phase B needs assigned development evidence beyond the BEIR timing sweep")
    runs, digests = zip(*other, strict=True)
    report = campaign.verify_feasibility(root, Path(child["Bundle"]), child["TrustedDigest"],
                                         runs, digests, settings.get("native_library"))
    if timing:
        require(all(read_json((out / "plan.json").read_bytes()).get("native_library_sha256")
                    == file_hash(settings["native_library"]) for out, _ in timing),
                "BEIR timing session differs from the verified target native asset")
        evidence = merge_beir(root, plan, side, *zip(*timing, strict=True))
        report["qualification"]["beir_protocols"] = evidence["protocols"]
    return emit(report, destination)


def verify_side_archives(root, plan, paths, pins, args, scratch_parent):
    if plan["synthetic"]:
        return None
    from .split_side_evidence import reconstruct

    retained = args.get("VerificationArchive", [])
    heads = args.get("SideHeadDigest", [])
    require(len(retained) == len(heads) == 2 and plan["source"] == source_state(root),
            "reconciliation requires both independently retained side archives and heads, and the frozen source")
    verified = {}
    with TemporaryDirectory(prefix="prima-split-verify-", dir=scratch_parent) as temporary:
        for side, archive, head in zip(SIDES, retained, heads, strict=True):
            manifest = side_receipt(plan, side, paths[side], pins[side])
            require(manifest["schema"] == 2 and manifest["head_sha256"] == head,
                    "side archive differs from the independently retained head or schema")
            verified[side] = reconstruct(root, plan, side, Path(archive), manifest["archive_sha256"], head,
                                         manifest["allocation_sha256"], args.get("StorageBytes", 2 * 1024**3),
                                         Path(temporary) / side)
    return verified


def dispatch(root, powershell, side, args, *, entered=None):
    invocation_started = monotonic_ns() if entered is None else entered
    require(side in SIDES and args.keys() <= ORIGINAL | PATHS | SWITCHES | {
        "SplitDigest", "WorkId", "CaptureClosureDigest", "ObservationDigest", "ProgressMode", "SideHeadDigest"
    }, "unknown split launcher option")
    mode = next((name for name in LEGACY | EXTRA if name.casefold() == args["Mode"].casefold()), None)
    require(mode and (not args.get("DownloadAssets") or mode == "Prepare") and (not args.get("Watch") or mode == "Status")
            and (mode in {"Run", "Resume"} or not any(args.get(key) for key in
                 ("EnableFiveHour", "EnableFinalMeasurement"))), "unsupported split launcher mode or switch")
    args = args | {"Mode": mode}
    if "ProgressMode" in args:
        args["ProgressMode"] = args["ProgressMode"].capitalize()
        require(args["ProgressMode"] in {"Auto", "Plain", "Off"}, "unknown progress display mode")
    if "Phase" in args:
        args["Phase"] = args["Phase"].upper()
    if "Profile" in args:
        args["Profile"] = args["Profile"].lower()
        from . import vm_qualification

        if args["Profile"] == vm_qualification.PROFILE:
            try:
                return vm_qualification.dispatch(root, side, args, invocation_started)
            except KeyboardInterrupt:
                return 130
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                failed = mode in {"Reconcile", "Verify", "Export"} and isinstance(error, ValueError)
                emit(dict(state="FAILED" if failed else "BLOCKED", protected_authorized=False,
                          reason=str(error) if isinstance(error, ValueError) else type(error).__name__))
                return 1 if failed else 2
    require(not args.get("EnableVmQualification"), "select the separate vm-qualification-v1 profile")
    destination = args.get("Destination")
    if mode in {"CompileSplit", "BuildSplit"}:
        require(args.get("SplitInputs") and destination, "provide redacted split inputs and a new destination")
        path = Path(args["SplitInputs"])
        public, registration = (read_json(Path(args[key]).read_bytes()) if args.get(key) else None
                                for key in ("PublicSchedule", "Registration"))
        require(not args.get("Config"), "BuildSplit uses frozen redacted manifests, without a local operator config")
        inputs = read_json(path.read_bytes())
        trusted_inputs = args.get("TrustedDigest")
        require(trusted_inputs is None or trusted_inputs == hash_json(inputs),
                "workload input bytes differ from the independently retained canonical digest")
        sources = read_json(Path(args["Bundle"]).read_bytes()) if args.get("Bundle") else None
        pins = args.get("ObservationDigest", [])
        require(not pins or sources is not None and pins == [hash_json(sources)],
                "source manifest differs from the retained observation digest")
        if mode == "CompileSplit":
            from .split_sources import compile_inputs

            require("work" not in inputs and not inputs.get("synthetic"), "compile a fresh redacted input template")
            compiled, missing = compile_inputs(root, inputs, sources or {}, public, registration)
            report = build(root, compiled, public=public, registration=registration, sources=sources,
                           trusted_sources=pins[0] if pins else None, trusted_inputs=hash_json(compiled))
            write_json(destination, compiled)
            return emit(dict(input_sha256=hash_json(compiled), sources_sha256=hash_json(sources or {}),
                             missing=sorted(set(missing + report["gates"] + report["feasibility"].get("missing", [])))))
        result = build(root, inputs, public=public, registration=registration, trusted_inputs=trusted_inputs,
                       sources=sources, trusted_sources=pins[0] if pins else None)
        return emit(result, destination)
    require(args.get("SplitPlan") and args.get("SplitDigest"), "provide the frozen -SplitPlan and independently retained -SplitDigest")
    plan = load_plan(args["SplitPlan"], args["SplitDigest"])
    if mode == "Reconcile":
        paths, pins = args.get("SessionPath", []), args.get("SessionDigest", [])
        require(len(paths) == len(pins) == 2 and destination, "Reconcile requires both side manifests and digests in A,B order")
        paths, pins = dict(zip(SIDES, paths)), dict(zip(SIDES, pins))
        verified = verify_side_archives(root, plan, paths, pins, args, Path(destination).parent)
        report = reconcile(plan, paths, pins, closure=args.get("CaptureClosure"),
                           closure_sha256=args.get("CaptureClosureDigest"), verified=verified)
        archives = args.get("CaptureArchive", [])
        if archives:
            from .split_capture_archive import close_and_score

            participants = [name for name in SIDES if any("component" in plan["units"][key]["coordinates"]
                                                          for key in assigned(plan, name))]
            require(len(archives) == len(participants) and all(args.get(key) for key in
                    ("Truth", "RestrictedDestination", "CaptureClosure", "PublicSchedule", "Registration")),
                    "protected scoring needs each participating capture archive, closure, frozen inputs and a private destination")
            require(plan["source"] == source_state(root), "independent reproduction requires the exact authorized source")
            require(not subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=root, timeout=10),
                    "independent reproduction requires the clean authorized source")
            public, registration = (read_json(Path(args[key]).read_bytes()) for key in ("PublicSchedule", "Registration"))
            closure = pinned(args["CaptureClosure"], args.get("CaptureClosureDigest"))
            report["paired_reproduction"] = close_and_score(
                plan, dict(zip(participants, map(Path, archives))), closure, report, paths,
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
                         timetable=show_table(plan, side, args),
                         feasibility=plan["feasibility"]["status"], pending=plan["feasibility"].get("missing", [])), destination)
    if mode == "Prepare":
        local = local_config(args.get("SideConfig"), plan, side)
        download = args.get("DownloadAssets", False)
        if key:
            owned(plan, side, key)
            require(not download, "scoped preparation verifies already staged files only")
            return emit(prepare(plan, side, local, download=False, seconds=0, work=key), destination)
        seconds = args.get("BudgetSeconds", 900)
        if download:
            require(not plan["gates"] and args.get("Config"), "network staging needs a launchable independently authorized side")
            approval_path(local, plan, side)
            verify_host(root, plan, side, local, args["Config"])
            check_time(local.get("_scope", {}).get("profile", plan["profiles"][side]), campaign.config(Path(args["Config"])), seconds)
            with gpu_lock(plan["profiles"][side]["identity_sha256"]):
                return emit(prepare(plan, side, local, download=True, seconds=seconds), destination)
        return emit(prepare(plan, side, local, download=download, seconds=seconds), destination)
    local = local_config(args.get("SideConfig"), plan, side)
    if mode == "ApplyDecision":
        return apply_decision(plan, side, local, args)
    if mode == "AuthorizeRetry":
        require(key, "select the exact deferred -WorkId")
        return authorize_retry(root, plan, side, key, local, args)
    if mode == "ResolveOrphan":
        require(key, "select the exact orphaned -WorkId")
        return resolve_orphan(root, plan, side, key, local, args)
    if mode == "SealSide":
        from .split_side_evidence import seal_side

        require(destination and args.get("Bundle") and not key and len(args.get("CaptureArchive", ())) <= 1,
                "SealSide needs a new manifest and private verification archive destination")
        require(plan["source"] == source_state(root), "side sealing requires the frozen source")
        out, custody, _, _ = approval_path(local, plan, side)
        require(all(not Path(destination).resolve().is_relative_to(parent) for parent in (out, custody)),
                "manifest destination must be outside run and custody roots")
        archive = args.get("CaptureArchive")
        return emit(seal_side(root, plan, side, local, out, custody, Path(args["Bundle"]), Path(archive[0]) if archive else None,
                              args.get("StorageBytes", 2 * 1024**3)), destination)
    if mode == "Status":
        if key:
            owned(plan, side, key)
        return inspect_queue(plan, side, args, local)
    if mode == "Merge":
        require(destination and not args.get("Phase") and not args.get("Operation") and not args.get("Route"),
                "Merge needs same-side evidence; use Reconcile for two-host evidence")
        paths, pins = args.get("SessionPath", []), args.get("SessionDigest", [])
        require(paths and len(paths) == len(pins) and
                all(Path(path).is_relative_to(local_path(local, "run_root")) for path in paths),
                "qualification merge inputs must belong to this side")
        if args.get("Profile", campaign.QUALIFICATION) == campaign.QUALIFICATION:
            beir = merge_beir(root, plan, side, paths, pins)
            if beir is not None:
                return emit(beir, destination)
        return original(root, powershell, {name: val for name, val in args.items() if name in ORIGINAL})
    if not key:
        if mode in {"Run", "Resume"}:
            return run_queue(root, powershell, side, args, plan, local, invocation_started)
        if mode == "InitializeAnchor":
            require(plan.get("execution_contract") == EXECUTION_CONTRACT and not plan["gates"],
                    "initial allocation requires an executable current split")
            out, custody, _, _ = approval_path(local, plan, side)
            identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
            return emit(initialize_reservations(custody, out, identity, local["head_sha256"]))
        raise ValueError("select an owned -WorkId for this operation")
    unit = owned(plan, side, key)
    child = legacy_arguments(plan, unit, args)
    task_seconds = unit.get("task_seconds", {}).get(side)
    if "RunPath" in child:
        directory = key
        if unit["route"] and local.get("allocation") and local.get("head_sha256"):
            approval_path(local, plan, side)
            directory = local.get("_scope", {}).get("directories", {}).get(key, key)
            if mode == "Plan":
                ledger, _ = observe_history(plan, side, local)
                prior = ledger.latest.get(key, {}) if ledger else {}
                if prior.get("state") == "deferred":
                    directory = retry_directory(key, prior["attempt"])
        require(Path(child["RunPath"]).resolve() == local_path(local, "run_root") / directory,
                "run path must be the selected side's work directory")
    if mode == "Verify" and unit["label"] == "verify:B":
        require(child.get("Config"), "Phase B needs the local operator config")
        return verify_phase_b(root, plan, side, child, destination)
    if mode in {"Run", "Resume"}:
        require(child.get("RunPath"), "execution requires the exact side work directory")
        show_table(plan, side, args, local)
        try:
            return execute(root, powershell, plan, side, key, unit, args, child, local, entered=invocation_started)
        except (OSError, ValueError, KeyError, TypeError):
            Display(args.get("ProgressMode", "Auto")).write([f"VM {side} {key[:12]} blocked or unresolved"])
            raise
    if mode == "Stop":
        approval_path(local, plan, side)
        require(plan["profiles"][side]["identity_sha256"] == installation_sha256(),
                "stop applies only to the VM bound to this side")
    if mode == "CloseAndScore":
        require(plan["paired_mode"] == "whole", "two-host capture needs independent global verification and reconciliation")
        require(args.get("CaptureClosure") and args.get("PeerReceipt"), "waiting for trusted global capture closure and peer verification")
        peer = "B" if side == "A" else "A"
        manifests = {side: local_path(local, "local_receipt"), peer: args["PeerReceipt"]}
        pins = {side: local["local_receipt_sha256"], peer: local["peer_sha256"]}
        require(args.get("CaptureArchive"), "the whole-study truth join needs its independently retained capture archive")
        return dispatch(root, powershell, side, args | {"Mode": "Reconcile", "SessionPath": [manifests[name] for name in SIDES],
                                                        "SessionDigest": [pins[name] for name in SIDES]})
    if mode in {"InitializeAnchor", "CloseAndScore", "Export", "Reproduce"}:
        require(not plan["synthetic"] and plan["source"] == source_state(root),
                "custody and release require the exact live source")
    if mode == "Reproduce" and unit["label"] == "release:independent":
        require(installation_sha256() not in {plan["profiles"][name]["identity_sha256"] for name in SIDES},
                "independent reproduction requires an installation distinct from both execution hosts")
    if mode == "Plan" and unit["route"]:
        require(child.get("Config") and child.get("RunPath"), "scoped qualification plan needs private config and its allocated path")
        settings = campaign.config(Path(child["Config"]))
        table = show_table(plan, side, args, local)
        fingerprint, budget = scoped_qualification(root, unit, settings, Path(child["RunPath"]),
                                                   child.get("BudgetSeconds", 18000), child,
                                                   timing=(invocation_started, monotonic_ns))
        return emit(dict(work=key, eligible=unit["eligible"], operation_sha256=fingerprint, timetable=table, budget=budget,
                         task_seconds=task_seconds,
                         config_sha256=config_digest(child["Config"])), destination)
    if mode == "Plan" and unit["operation"]:
        settings = campaign.config(Path(child["Config"]))
        approved = approved_campaign.preflight(unit["phase"], unit["operation"],
                                               settings["final_operations"][unit["operation"]],
                                               Path(child["RunPath"]), campaign.merge_identity(root))
        cap = approved["wall_seconds"]
        require(cap >= (task_seconds or 0), "named wall must cover the split task including its 20% margin")
        named = approved_campaign.named_admission(unit["operation"], cap, cap, entered_ns=0, now_ns=0, stop_ns=cap * NS)
        ceiling = dispatch_slack(cap, cap * NS, 0, named["required_ns"])
        return emit(dict(work=key, eligible=unit["eligible"], operation_sha256=hash_json(approved),
                         maximum_combined_preflight_ns=ceiling, task_seconds=task_seconds,
                         timetable=show_table(plan, side, args, local),
                         config_sha256=config_digest(child["Config"]), wall_seconds=approved["wall_seconds"]), destination)
    context = paired_context(plan, side, args) if unit["phase"] == "D" and "component" in unit["coordinates"] else None
    if unit["phase"] == "D" and "component" in unit["coordinates"] and mode in {"Request", "Plan"}:
        settings = campaign.config(Path(child["Config"]))
        out = Path(child["RunPath"])
        paired = settings["paired"]
        public, registration = (read_json(paired[name].read_bytes()) for name in ("public", "registration"))
        require(hash_json(registration) == plan["paired"]["registration_sha256"]
                and hash_json(public) == plan["paired"]["public_sha256"], "paired request differs from the frozen inputs")
        wall = (registration["execution"]["wall_seconds"] if plan["paired_mode"] == "whole"
                else child.get("BudgetSeconds", campaign.FIVE_HOURS))
        require(wall >= (task_seconds or 0), "capture wall must cover the split task including its 20% margin")
        _, terms = capture_terms(plan, side, public, registration, out, paired["execution_anchor"], wall_seconds=wall)
        from .__main__ import parse_operation, protected_operation_binding

        fields = {"execution_anchor_sha256", "study_attestation_sha256"} - paired.keys()
        preview = settings | {"paired": paired | dict.fromkeys(fields, "0" * 64)
                              | {"study_attestation": paired.get("study_attestation", Path("pending-attestation.json"))}}
        _, parsed = parse_operation(campaign.paired_command(preview, args_namespace(child))[3:])
        operation = protected_operation_binding(parsed, root, split=True)
        return emit(dict(state="pending independent approval", work=key, operation_sha256=hash_json(operation),
                         task_seconds=task_seconds,
                         config_sha256=config_digest(child["Config"]),
                         timetable=show_table(plan, side, args, local),
                         operations={"paired-study": operation | {
                             "whole_split" if plan["paired_mode"] == "whole" else "two_host": terms}}), destination)
    return original(root, powershell, child, context)


def main():
    try:
        side = sys.argv[1]
        payload = read_json(b64decode(os.environ.pop("PRIMA_SPLIT_WRAPPER"), validate=True))
        entered = payload["entered_ns"]
        require(type(entered) is int and 0 < entered <= monotonic_ns(), "invalid split wrapper start time")
        return dispatch(project_root(), payload["powershell"], side, payload["bound"], entered=entered)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        message = str(error) if isinstance(error, ValueError) else f"local controller failure ({type(error).__name__})"
        print(f"Split campaign: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
