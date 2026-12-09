"""Return a complete or interrupted named operation to a private replay host."""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..wire import read_json, require
from . import approved_campaign
from .data import file_hash, write_json
from .research_archive import import_archive, write_archive


def binding_metadata(plan, authority, status_hash):
    approved = authority[1]
    command = approved_campaign.OPERATIONS[plan["operation"]].command
    return dict(schema=1, kind="named-operation-private-return", phase=plan["phase"], operation=plan["operation"],
                status_sha256=status_hash, source_revision=plan["source_revision"], attestation_sha256=plan["attestation_sha256"],
                external_input_pins=approved["plan"]["operations"][command]["inputs"])


def export_operation(out, phase, name, binding, trusted, destination, storage_bytes):
    require(trusted, "named operation return requires the trusted originating status digest")
    watchdog_dir = out.with_name(out.name + ".watchdog")
    require(not any(destination.is_relative_to(tree) for tree in (out, watchdog_dir)),
            "named operation return must be outside the run and watchdog")
    authority = approved_campaign.replay_authority(out, phase, name, binding)
    receipt, plan = approved_campaign.retained_operation(out, phase, name, authority, trusted)
    watchdog = approved_campaign.operation_watchdog(out, receipt, trusted)
    outer = read_json(watchdog.read_bytes())
    members = {"run/status.json": out / "status.json", "run/plan.json": out / "plan.json",
               f"run.watchdog/{watchdog.name}": watchdog}
    members.update({f"run/evidence/{entry}": out / "evidence" / entry for entry in receipt["evidence"]})
    diagnostics = approved_campaign.diagnostic_inventory(out)
    members.update({f"run/{entry}": out / entry for entry in diagnostics})
    if "log" in outer:
        log = watchdog.with_suffix(".log")
        require(outer["log"] == log.name and not log.is_junction() and not log.is_symlink(), "invalid watchdog log reference")
        members[f"run.watchdog/{log.name}"] = log
    expected = {"run/status.json": trusted, "run/plan.json": receipt["plan_sha256"]}
    expected.update({f"run/evidence/{entry}": sha for entry, sha in receipt["evidence"].items()})
    expected.update({f"run/{entry}": sha for entry, sha in diagnostics.items()})
    with TemporaryDirectory(prefix="prima-operation-export-", dir=destination.parent) as scratch:
        metadata = Path(scratch) / "operation-return.json"
        write_json(metadata, binding_metadata(plan, authority, trusted))
        members[metadata.name] = metadata
        identity = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
        checksum, count = write_archive(destination, identity, members, storage_bytes, expected_pins=expected)
    return dict(status="restricted-return-created", archive_sha256=checksum, members=count, operation=name,
                originating_status_sha256=trusted, run_state=receipt["state"])


def restore_operation(archive, trusted, destination, phase, name, binding, storage_bytes):
    require(trusted, "named operation return requires the trusted archive digest")
    authority = approved_campaign.replay_authority(destination, phase, name, binding)
    payload, members = import_archive(archive, trusted, destination, storage_bytes)
    metadata = read_json((payload / "operation-return.json").read_bytes())
    run = payload / "run"
    status_pin = metadata["status_sha256"]
    receipt, plan = approved_campaign.retained_operation(run, phase, name, authority, status_pin)
    require(metadata == binding_metadata(plan, authority, status_pin), "private return differs from the approved operation")
    if receipt["state"] == "failed" or receipt["exit_code"] != 0 and (not receipt["evidence"] or name == "historical-freeze"):
        return dict(status="verified-diagnostic-return", archive_sha256=trusted, archive_members=members, operation=name,
                    originating_status_sha256=status_pin, run_state=receipt["state"])
    audit = approved_campaign.replay_retained(run, phase, name, authority, status_pin, scratch=destination)
    report = destination / "offline-replay.json"
    write_json(report, audit)
    return dict(status="named-operation-reproduction-verified", archive_sha256=trusted, archive_members=members,
                operation=name, originating_status_sha256=status_pin, report_sha256=file_hash(report), result=audit["result"])
