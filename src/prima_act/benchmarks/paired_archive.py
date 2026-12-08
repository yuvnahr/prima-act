"""Export and independently rescore a trusted private paired-study return."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
from shutil import copytree
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..project import project_root
from ..wire import digest, encode, read_json, require
from .data import file_hash, write_json
from .paired_exposure import verify_paired_exposure
from .paired_inventory import output_inventory, path_pair
from .paired_registration import installation_sha256
from .paired_study import SCORING_SEAL, audit_study, study_grid, study_lock, verify_execution
from .research_archive import import_archive, write_archive
from .research_assurance import PIN, attested_stage, open_attestation


def linked_files(parent, links):
    files = {}
    for link in links:
        path = parent / link["path"]
        require(path.resolve().is_relative_to(parent.resolve()) and not path.is_symlink() and not path.is_junction()
                and file_hash(path) == link["sha256"], "linked private evidence differs from its commitment")
        files[path.relative_to(parent).as_posix()] = path
    return files


def export_study(args):
    out, anchor = path_pair(args.out, args.execution_anchor)
    destination = args.export_archive.resolve()
    require(not destination.is_relative_to(out) and not destination.is_relative_to(anchor), "choose an archive outside its input trees")
    public, registration = (read_json(path.read_bytes()) for path in (args.public, args.registration))
    approval, head = args.study_attestation_sha256, args.execution_anchor_sha256
    with study_lock(out), study_lock(anchor):
        execution = verify_execution(public, registration, out, approval, anchor, head)
        attested, directory = open_attestation(args.study_attestation, approval, registration["host"]["source_revision"])
        frame = read_json(args.exposure_registry.read_bytes())
        paths = {f"run/{name}": out / name for name in output_inventory(out)}
        for filename in (SCORING_SEAL, "report.json", "partial-report.json", "offers.json"):
            if (path := out / filename).is_file():
                paths[f"run/{filename}"] = path
        paths.update({f"anchor/{path.name}": path for path in sorted(anchor.glob("*.json"))})
        paths.update({f"approval/{name}": path for name, path in linked_files(directory, attested["receipts"].values()).items()})
        paths.update({f"exposure/{name}": path for name, path in linked_files(args.exposure_registry.parent,
                                                                             frame["history"].values()).items()})
        paths.update({f"journal/{path.name}": path for path in sorted(args.development_use_journal.glob("*.json"))})
        paths.update({"public.json": args.public, "truth.json": args.truth, "registration.json": args.registration,
                      "approval/study-attestation.json": args.study_attestation, "exposure/frame.json": args.exposure_registry})
        with TemporaryDirectory(prefix="prima-paired-export-") as scratch:
            metadata = Path(scratch) / "paired-return.json"
            write_json(metadata, dict(schema=1, kind="paired-study-private-return", approval_sha256=approval,
                                      execution=execution, source_revision=attested["source_revision"],
                                      external_asset_pins=registration["host"]["assets"],
                                      scored=(out / "report.json").is_file() or (out / "partial-report.json").is_file()))
            paths[metadata.name] = metadata
            identity = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
            checksum, count = write_archive(destination, identity, paths, args.archive_storage_bytes)
    return dict(status="restricted-return-created", archive_sha256=checksum, members=count, execution=execution)


def reproduce(archive, archive_sha256, destination, approval_sha256, anchor_head, storage_bytes):
    payload, members = import_archive(archive, archive_sha256, destination, storage_bytes)
    metadata = read_json((payload / "paired-return.json").read_bytes())
    require(metadata["schema"] == 1 and metadata["kind"] == "paired-study-private-return"
            and metadata["approval_sha256"] == approval_sha256 and metadata["execution"]["head_sha256"] == anchor_head,
            "paired return differs from the independently supplied approval or execution checkpoint")
    root = project_root()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    require(revision == metadata["source_revision"] and not subprocess.check_output(
        ["git", "status", "--porcelain=v1"], cwd=root), "paired reproduction needs the exact clean authorized source revision")
    attested, approval_dir = open_attestation(payload / "approval/study-attestation.json", approval_sha256, revision)
    attested_stage(attested, approval_dir, "approval to execute", portable_sha256=None)
    attested_stage(attested, approval_dir, "independent semantic reviews", portable_sha256=None)
    identity = attested_stage(attested, approval_dir, "protected replay and exclusions", portable_sha256=None)
    require(attested["mode"] == "estimation" and "B07" in attested["scope"], "archive approval lacks the paired estimation scope")
    inputs = attested["plan"]["operations"]["paired-study"]["inputs"]
    filenames = {"public": "public.json", "truth": "truth.json", "registration": "registration.json",
                 "exposure_registry": "exposure/frame.json"}
    require(all(file_hash(payload / filename) == inputs[key] for key, filename in filenames.items()),
            "paired return does not carry the authorized input bytes")
    public, registration = (read_json((payload / name).read_bytes()) for name in ("public.json", "registration.json"))
    require(metadata["external_asset_pins"] == registration["host"]["assets"], "paired return changed external asset commitments")
    run, anchor = payload / "run", payload / "anchor"
    expected_report = run / ("report.json" if metadata["execution"]["status"] == "complete" else "partial-report.json")
    retained = expected_report.read_bytes() if expected_report.exists() else None
    require(bool(retained) == metadata["scored"], "paired return score availability differs")
    require(verify_execution(public, registration, run, approval_sha256, anchor, anchor_head) == metadata["execution"],
            "paired return execution differs from the retained projection")
    with TemporaryDirectory(prefix="prima-paired-audit-", dir=destination.resolve()) as scratch:
        scratch_path = Path(scratch)
        journal = payload / "journal"
        if not journal.exists():
            journal = scratch_path / "empty-journal"
            journal.mkdir()
        verify_paired_exposure(payload / "exposure/frame.json", identity["identity_frame_sha256"], journal, public,
                               study_grid(public, registration), attested["plan"]["id"])
        if not metadata["execution"]["scoring_closed"]:
            return dict(status="verified-preclosure-return", archive_members=members, execution=metadata["execution"])
        copied_run = copytree(run, scratch_path / "run")
        copied_anchor = copytree(anchor, scratch_path / "anchor")
        report = audit_study(public, registration, payload / "truth.json", copied_run, approval=approval_sha256, anchor=copied_anchor,
                             trusted_head=anchor_head)
    require(retained is None or encode(report) == retained, "independently recomputed paired results differ from the retained report")
    origin = registration["host"].get("installation_sha256")
    require(origin is None or type(origin) is str and PIN.fullmatch(origin), "archive has an invalid originating host pin")
    replay_host = installation_sha256() if origin else None
    return dict(status="paired-reproduction-verified", archive_sha256=archive_sha256, archive_members=members,
                report_sha256=digest(encode(report)), execution=report["execution"], origin_host_sha256=origin,
                replay_host_sha256=replay_host, distinct_host=bool(origin and replay_host != origin))


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trusted-digest", required=True)
    parser.add_argument("--approval-sha256", required=True)
    parser.add_argument("--execution-anchor-sha256", required=True)
    parser.add_argument("--storage-bytes", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(reproduce(args.archive, args.trusted_digest, args.out, args.approval_sha256,
                               args.execution_anchor_sha256, args.storage_bytes), indent=2))


if __name__ == "__main__":
    main()
