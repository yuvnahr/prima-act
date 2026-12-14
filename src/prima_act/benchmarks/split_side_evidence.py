"""Generate a side manifest from its external ledger and verify the retained package."""

from pathlib import Path
from tempfile import TemporaryDirectory

from ..wire import read_json, require
from . import campaign
from .data import file_hash
from .paired_study import study_lock
from .research_archive import import_archive, write_archive
from .split_inventory import hash_json, pin
from .split_receipts import Reservations, assigned, binding, canonical_work, decision_scope, pinned, retry_directory


SCHEMA = 2


def retained_files(root, prefix):
    files = {}
    if root.exists():
        for path in (root, *root.rglob("*")):
            require(not path.is_symlink() and not path.is_junction(), "linked member in side verification package")
            if path.is_file() and not path.name.endswith(".lock"):
                files[f"{prefix}/{path.relative_to(root).as_posix()}"] = path
    return files


def paired_capture(plan, side, archive, pins, scratch, storage_bytes):
    from .split_capture_archive import verify_capture
    from .split_paired import child_views

    package, _ = import_archive(archive, pins["archive_sha256"], scratch, storage_bytes)
    public, registration = (read_json((package / name).read_bytes()) for name in ("public.json", "registration.json"))
    grid, views = child_views(plan, public, registration)
    view = views[side]
    retained = verify_capture(plan, side, package, pins, grid, [spec for _, spec in view], public, registration)
    keys = {spec["key"] for spec, _ in retained}
    return {index for index, spec in view if spec["key"] in keys}, package / "anchor"


def project(root, plan, side, out, ledger, operations, phases, *, captured=None, byte_counts=None, runs=None):
    from .split_campaign import terminal_result, verify_deferral
    from .split_paired import capture_key

    byte_counts = byte_counts or {}
    units = plan["units"]
    canonical = canonical_work(plan)
    starts = {row["attempt"]: row for row in ledger.history if row["kind"] == "start"}
    owned = assigned(plan, side)
    evidence = {}
    component_key = capture_key(plan, side) if any("component" in units[key]["coordinates"] for key in owned) else None
    for start in starts.values():
        event = ledger.attempts[start["attempt"]]
        work = start["work"]
        require(work in owned and work in operations and not units[work]["alias"],
                "reservation chain contains unallocated work")
        directory, grant = runs[start["attempt"]] if runs is not None else (work, operations[work])
        require(start["budget_ms"] <= 1000 * grant["max_seconds"], "reservation exceeds approved wall")
        if plan.get("execution_contract", 1) >= 5 and event.get("state") == "deferred":
            verify_deferral(root, out / directory, units[work], event, grant)
        if event["kind"] == "terminal" and event["state"] != "unresolved":
            require(event.get("elapsed_ms") is not None and start.get("started_ms") is not None,
                    "verified terminal attempt is missing actual timings")
    for key in sorted(owned, key=lambda key: (canonical[key] != key, key)):
        unit = units[key]
        if unit["alias"]:
            evidence[key] = evidence[canonical[key]] | {"cells": {}}
            continue
        component = "component" in unit["coordinates"]
        work = component_key if component else key
        terminal = ledger.latest.get(work)
        receipt = None
        elapsed = started = ended = 0
        attempt = None
        state = "unresolved"
        if terminal:
            attempt = terminal["attempt"]
            state = terminal["state"] if terminal["kind"] == "terminal" else "unresolved"
            receipt = terminal.get("evidence_sha256")
            started = starts[attempt]["started_ms"]
            elapsed = terminal.get("elapsed_ms") or 0
            ended = started + elapsed
            if state == "complete":
                directory, grant = runs[attempt] if runs is not None else (work, operations[work])
                work_dir = out / directory
                if component:
                    require(captured is not None and file_hash(work_dir / "measurement.json") == receipt,
                            "paired capture lacks its verified restricted archive and terminal seal")
                else:
                    run_plan = read_json((work_dir / "plan.json").read_bytes())
                    if unit["route"]:
                        route = next(row for row in run_plan["rows"] if row["route"] == unit["route"])
                        command_sha = hash_json(route["command"])
                        original = hash_json([arg.replace(directory, work) for arg in route["command"]])
                        reviewed = unit.get("manifest", {}).get("operation_sha256", original)
                        require(command_sha == grant["operation_sha256"] and original == reviewed,
                                "qualification command differs from the approved operation")
                    else:
                        require(hash_json(run_plan) == grant["operation_sha256"],
                                "named operation differs from the approved operation")
                    result, actual, timing = terminal_result(root, work_dir, unit, terminal["returncode"], {
                        "execution_contract": plan.get("execution_contract", 1),
                        "TrustedDigest": ledger.attempts.get(starts[attempt]["resume_from"], {}).get("evidence_sha256")
                    })
                    require((result, actual, timing) == ("complete", receipt, elapsed),
                            "original adapter does not reproduce the committed terminal result")
        elif unit["label"] in phases:
            receipt = phases[unit["label"]]
            state = "complete"
        cell_states = {}
        for cell in unit["cells"] or ():
            cell_state = state
            if component:
                cell_state = "complete" if captured is not None and cell["index"] in captured else "unresolved"
                require(state != "complete" or cell_state == "complete", "completed paired cell absent from the verified capture")
            cell_states[cell["id"]] = {offer["id"]: cell_state for offer in cell["offers"]}
        evidence[key] = dict(state=state, attempt=attempt, terminal_sha256=hash_json(terminal) if terminal else receipt,
                             verification_sha256=receipt, cells=cell_states, started_ms=started, ended_ms=ended,
                             active_ms=elapsed, bytes=byte_counts.get(work, 0),
                             prerequisites=starts[attempt].get("prerequisites", {}) if attempt else {})
    totals = {}
    if plan.get("execution_contract", 1) >= 3:
        totals["attempt_timings"] = {
            attempt: dict(started_ms=start["started_ms"], elapsed_ms=event.get("elapsed_ms"),
                          charged_ms=event.get("charged_ms", start["budget_ms"]))
            for attempt, start in starts.items() for event in [ledger.attempts[attempt]]}
    return dict(schema=SCHEMA, kind="prima-act-side-verification", binding=binding(plan, side),
                evidence=evidence, head_sha256=ledger.head, allocation_sha256=ledger.identity["allocation_sha256"],
                attempts=list(starts), history_sha256=hash_json(ledger.history), **totals)


def reconstruct(root, plan, side, archive, archive_sha, head, allocation_sha, storage_bytes, scratch):
    from .split_campaign import phase_evidence, verify_report_sessions
    from .split_receipts import allocation

    identity = binding(plan, side) | {"allocation_sha256": allocation_sha}
    package, _ = import_archive(archive, archive_sha, scratch / "retained", storage_bytes)
    side_terms, eligibility_pin = allocation(plan, package / "allocation.json", allocation_sha, side)
    ledger = Reservations(package / "custody", identity, head)
    declarations = read_json((package / "checks.json").read_bytes())
    local = {"_base": package}
    phases = {}
    phase_refs = declarations.get("phase_receipts", {})
    if phase_refs:
        require(phase_refs.keys() <= {"A", "B"} and all(
            ref["path"] == f"phase-{name}.json" for name, ref in phase_refs.items()), "invalid packaged phase references")
        phases.update({f"verify:{name}": phase_evidence(local, plan, side, name, references=phase_refs) for name in phase_refs})
    extra = {}
    attempts = None
    if plan.get("execution_contract", 1) >= 4:
        scope = decision_scope(plan, ledger, side_terms["operations"])
        side_terms["operations"] = scope["operations"]
        attempts = scope["runs"]
        extra["decisions"] = scope["decisions"]
        require("eligibility" not in declarations, "legacy eligibility cannot authorize a staged allocation")
        if scope["eligibility"]:
            require(scope["reports"][side] == {name: phases.get(f"verify:{name}") for name in ("A", "B")},
                    "archived phase reports differ from approved eligibility")
            verify_report_sessions(plan, local | {"phase_receipts": phase_refs}, side, ledger)
            phases["eligibility:C"] = scope["eligibility"]
    elif "eligibility" in declarations:
        eligibility = pinned(package / "eligibility.json", eligibility_pin)
        require(eligibility["schema"] == 2 and eligibility["kind"] == "eligibility-accepted"
                and eligibility["plan"] == plan["digest"] and eligibility["phase_b_sha256"][side] == phases.get("verify:B")
                and eligibility["registration_sha256"] == plan["paired"]["registration_sha256"],
                "packaged eligibility decision does not bind the verified design")
        phases["eligibility:C"] = eligibility_pin
    captured = None
    if "paired" in declarations:
        captured, anchor = paired_capture(plan, side, package / "paired.zip", declarations["paired"], scratch / "paired", storage_bytes)
    counts = {}
    runs = package / "runs"
    if plan.get("execution_contract", 1) >= 3:
        from .split_campaign import paired_attempts

        for key in ledger.latest:
            if "component" in plan["units"][key]["coordinates"]:
                require(captured is not None, "paired reservations require the restricted capture archive")
                paired_attempts(runs / key, anchor, ledger, key)
    for key, directory in run_directories(ledger):
        counts[key] = counts.get(key, 0) + sum(path.stat().st_size for folder in (runs / directory, runs / f"{directory}.watchdog")
                                               if folder.is_dir() for path in folder.rglob("*") if path.is_file())
    return project(root, plan, side, runs, ledger, side_terms["operations"], phases,
                   captured=captured, byte_counts=counts, runs=attempts) | {"archive_sha256": archive_sha, **extra}


def run_directories(ledger):
    for key in ledger.latest:
        yield key, key
    for event in ledger.history:
        if event["kind"] == "retry":
            row = event["approval"]
            yield row["work"], retry_directory(row["work"], row["attempt"])


def seal_side(root, plan, side, local, out, custody, archive, capture, storage_bytes):
    from .split_campaign import local_path
    from .data import write_json
    from .split_receipts import allocation

    require(all(not archive.resolve().is_relative_to(path) for path in (out, custody)),
            "verification archive destination must be outside the run and custody roots")
    allocation_sha = local["allocation_sha256"]
    allocation_file = local_path(local, "allocation")
    _, eligibility_pin = allocation(plan, allocation_file, allocation_sha, side)
    identity = binding(plan, side) | {"allocation_sha256": allocation_sha}
    with study_lock(custody), TemporaryDirectory(prefix="prima-side-seal-", dir=archive.parent) as temporary:
        ledger = Reservations(custody, identity, local["head_sha256"])
        scratch = Path(temporary)
        identity_name = f"20000101-000000-{plan['digest'][:8]}"
        files = {"allocation.json": allocation_file}
        files.update({f"custody/{path.name}": path for path in custody.glob("*.json")})
        for _, directory in run_directories(ledger):
            files.update(retained_files(out / directory, f"runs/{directory}"))
            files.update(retained_files(out / f"{directory}.watchdog", f"runs/{directory}.watchdog"))
        checks = {}
        refs = local.get("phase_receipts", {})
        if refs:
            checks["phase_receipts"] = {}
            for name, ref in refs.items():
                require(name in {"A", "B"} and pin(ref["sha256"]), "invalid local phase reference")
                member = f"phase-{name}.json"
                files[member] = local["_base"] / ref["path"]
                checks["phase_receipts"][name] = dict(path=member, sha256=ref["sha256"])
        availability = local.get("availability", {})
        if availability.get("eligibility"):
            files["eligibility.json"] = local["_base"] / availability["eligibility"]
            checks["eligibility"] = eligibility_pin
        if capture:
            require(availability.get("paired_archive"), "retain the paired archive, approval and execution head independently")
            files["paired.zip"] = capture
            checks["paired"] = availability["paired_archive"]
        files["checks.json"] = scratch / "checks.json"
        write_json(files["checks.json"], checks)
        archive_sha, _ = write_archive(archive, identity_name, files, storage_bytes)
        return reconstruct(root, plan, side, archive, archive_sha, ledger.head, allocation_sha, storage_bytes, scratch)
