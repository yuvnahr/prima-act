"""Return a complete or interrupted named operation to a private replay host."""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..wire import digest, read_json, require
from . import approved_campaign, named_custody
from .data import file_hash, write_json
from .quick_process import NS
from .research_archive import import_archive, write_archive


def binding_metadata(plan, authority, status_hash, watchdog_hash=None):
    approved = authority[1]
    command = approved_campaign.OPERATIONS[plan["operation"]].command
    return dict(schema=1, kind="named-operation-private-return", phase=plan["phase"], operation=plan["operation"],
                status_sha256=status_hash, watchdog_sha256=watchdog_hash,
                source_revision=plan["source_revision"], attestation_sha256=plan["attestation_sha256"],
                external_input_pins=approved["plan"]["operations"][command]["inputs"])


def hard_deadline_capture(out, phase, name, authority, trusted):
    directory = out.with_name(out.name + ".watchdog")
    require(not directory.is_symlink() and not directory.is_junction(), "linked named watchdog directory")
    for path in directory.glob("*.json"):
        require(not path.is_symlink() and not path.is_junction(), "linked named watchdog receipt")
        raw = path.read_bytes()
        if digest(raw) != trusted:
            continue
        outer = read_json(raw)
        status = (out / "status.json").read_bytes()
        receipt, status_pin = read_json(status), digest(status)
        plan_raw = (out / "plan.json").read_bytes()
        plan = read_json(plan_raw)
        require(outer["state"] == "hard-deadline" and outer["exit_code"] is None and outer["status_sha256"] == status_pin
                and outer["budget_seconds"] == receipt["budget_seconds"] and outer["process_tree"]["remaining_job_processes"] == 0
                and 0 < outer["elapsed_ns"] <= receipt["budget_seconds"] * NS <= plan["wall_seconds"] * NS
                and receipt["phase"] == phase and receipt["operation"] == name and receipt["plan_sha256"] == digest(plan_raw)
                and "custody_path_sha256" in plan, "named watchdog does not verify a contained, reserved hard deadline")
        approved_campaign.verify_retained_scope(plan, phase, name, authority)
        named_custody.verify_start(out, plan, receipt)
        return receipt, plan, path, status_pin


def export_operation(out, phase, name, binding, trusted, destination, storage_bytes):
    require(trusted, "named operation return requires the trusted originating status digest")
    watchdog_dir = out.with_name(out.name + ".watchdog")
    require(not any(destination.is_relative_to(tree) for tree in (out, watchdog_dir)),
            "named operation return must be outside the run and watchdog")
    authority = approved_campaign.replay_authority(out, phase, name, binding)
    unsealed = hard_deadline_capture(out, phase, name, authority, trusted)
    if unsealed:
        receipt, plan, watchdog, status_pin = unsealed
        files = approved_campaign.inventory(out / "evidence")
    else:
        receipt, plan = approved_campaign.retained_operation(out, phase, name, authority, trusted)
        status_pin = trusted
        watchdog = approved_campaign.operation_watchdog(out, receipt, status_pin)
        files = receipt["evidence"]
    outer = read_json(watchdog.read_bytes())
    members = {"run/status.json": out / "status.json", "run/plan.json": out / "plan.json",
               f"run.watchdog/{watchdog.name}": watchdog}
    members.update({f"run/evidence/{entry}": out / "evidence" / entry for entry in files})
    diagnostics = approved_campaign.diagnostic_inventory(out)
    members.update({f"run/{entry}": out / entry for entry in diagnostics})
    if "log" in outer:
        log = watchdog.with_suffix(".log")
        require(outer["log"] == log.name and not log.is_junction() and not log.is_symlink(), "invalid watchdog log reference")
        members[f"run.watchdog/{log.name}"] = log
    expected = {"run/status.json": status_pin, "run/plan.json": receipt["plan_sha256"]}
    expected.update({f"run/evidence/{entry}": sha for entry, sha in files.items()})
    expected.update({f"run/{entry}": sha for entry, sha in diagnostics.items()})
    if "custody_path_sha256" in plan:
        members[f"run/{named_custody.START}"] = out / named_custody.START
        if not unsealed or (out / named_custody.TERMINAL).is_file():
            members[f"run/{named_custody.TERMINAL}"] = out / named_custody.TERMINAL
        expected[f"run/{named_custody.START}"] = receipt["custody_start_sha256"]
    if unsealed:
        expected[f"run.watchdog/{watchdog.name}"] = trusted
    with TemporaryDirectory(prefix="prima-operation-export-", dir=destination.parent) as scratch:
        metadata = Path(scratch) / "operation-return.json"
        write_json(metadata, binding_metadata(plan, authority, status_pin, trusted if unsealed else None))
        members[metadata.name] = metadata
        identity = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
        checksum, count = write_archive(destination, identity, members, storage_bytes, expected_pins=expected)
    return dict(status="restricted-return-created", archive_sha256=checksum, members=count, operation=name,
                originating_status_sha256=status_pin, run_state="watchdog-deadline-unsealed" if unsealed else receipt["state"])


def restore_operation(archive, trusted, destination, phase, name, binding, storage_bytes):
    require(trusted, "named operation return requires the trusted archive digest")
    authority = approved_campaign.replay_authority(destination, phase, name, binding)
    payload, members = import_archive(archive, trusted, destination, storage_bytes)
    metadata = read_json((payload / "operation-return.json").read_bytes())
    run = payload / "run"
    status_pin = metadata["status_sha256"]
    if watchdog_pin := metadata.get("watchdog_sha256"):
        stopped = hard_deadline_capture(run, phase, name, authority, watchdog_pin)
        require(stopped is not None, "named return lacks the trusted hard-deadline watchdog receipt")
        _, plan, _, observed_status_pin = stopped
        require(metadata == binding_metadata(plan, authority, observed_status_pin, watchdog_pin),
                "private return differs from the approved hard-deadline operation")
        return dict(status="verified-diagnostic-return", archive_sha256=trusted, archive_members=members,
                    operation=name, originating_status_sha256=status_pin, run_state="watchdog-deadline-unsealed")
    receipt, plan = approved_campaign.retained_operation(run, phase, name, authority, status_pin)
    require(metadata.get("watchdog_sha256") is None and metadata | {"watchdog_sha256": None} == binding_metadata(plan, authority, status_pin),
            "private return differs from the approved operation")
    if receipt["state"] == "failed" or receipt["exit_code"] != 0 and (not receipt["evidence"] or name == "historical-freeze"):
        return dict(status="verified-diagnostic-return", archive_sha256=trusted, archive_members=members, operation=name,
                    originating_status_sha256=status_pin, run_state=receipt["state"])
    audit = approved_campaign.replay_retained(run, phase, name, authority, status_pin, scratch=destination)
    report = destination / "offline-replay.json"
    write_json(report, audit)
    return dict(status="named-operation-reproduction-verified", archive_sha256=trusted, archive_members=members,
                operation=name, originating_status_sha256=status_pin, report_sha256=file_hash(report), result=audit["result"])
