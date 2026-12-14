"""Return private side captures and verify the original full grid before truth."""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..wire import read_json, require
from .data import file_hash, write_json
from .paired_archive import linked_files
from .paired_exposure import verify_paired_exposure
from .paired_inventory import output_inventory, path_pair
from .paired_registration import installation_sha256
from .paired_study import completed_cells, score_verified_cells, study_lock, verify_execution
from .research_archive import import_archive, write_archive
from .research_assurance import attested_stage, open_attestation
from .split_balance import SIDES
from .split_inventory import hash_json
from .split_paired import child_views
from .split_receipts import binding, side_receipt


def export_capture(args, public, registration, split, *, whole=False):
    out, anchor = path_pair(args.out, args.execution_anchor)
    destination = args.export_archive.resolve()
    require(not any(destination.is_relative_to(folder) for folder in (out, anchor)),
            "capture archive must be outside the run and independent anchor")
    grid, terms = split
    approval, head = args.study_attestation_sha256, args.execution_anchor_sha256
    attested, directory = open_attestation(args.study_attestation, approval, registration["host"]["source_revision"])
    with study_lock(out), study_lock(anchor), TemporaryDirectory(prefix="prima-side-capture-") as scratch:
        verified = verify_execution(public, registration, out, approval, anchor, head, split=None if whole else split)
        paths = {f"run/{name}": out / name for name in output_inventory(out)}
        paths.update({f"anchor/{path.name}": path for path in sorted(anchor.glob("*.json"))})
        paths.update({f"approval/{name}": path for name, path in linked_files(directory, attested["receipts"].values()).items()})
        frame = read_json(args.exposure_registry.read_bytes())
        paths.update({f"exposure/{name}": path for name, path in linked_files(args.exposure_registry.parent,
                                                                             frame["history"].values()).items()})
        paths.update({f"journal/{path.name}": path for path in sorted(args.development_use_journal.glob("*.json"))})
        paths.update({"public.json": args.public, "registration.json": args.registration,
                      "approval/study-attestation.json": args.study_attestation, "exposure/frame.json": args.exposure_registry})
        metadata = Path(scratch) / "side-capture.json"
        write_json(metadata, dict(schema=1, kind="prima-act-paired-side-capture", terms=terms, approval_sha256=approval,
                                  execution=verified, cells=len(grid)))
        paths[metadata.name] = metadata
        archive_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
        checksum, count = write_archive(destination, archive_id, paths, args.archive_storage_bytes)
        restore_bytes = sum(path.stat().st_size for path in paths.values())
    return dict(status="restricted-side-capture-created", archive_sha256=checksum, members=count, execution=verified,
                archive_bytes=destination.stat().st_size, restore_bytes=restore_bytes)


def verify_capture(plan, side, package, pins, grid, view, public, registration):
    metadata = read_json((package / "side-capture.json").read_bytes())
    terms = metadata["terms"]
    require(metadata["schema"] == 1 and metadata["kind"] == "prima-act-paired-side-capture"
            and all(terms[key] == value for key, value in binding(plan, side).items())
            and terms["parent_grid_sha256"] == plan["paired"]["grid_sha256"]
            and terms["registration_sha256"] == plan["paired"]["registration_sha256"]
            and terms["child_grid_sha256"] == hash_json(view)
            and metadata["approval_sha256"] == pins["approval_sha256"]
            and metadata["execution"]["head_sha256"] == pins["head_sha256"],
            "side capture approval, grid or checkpoint differs from global closure")
    attested, directory = open_attestation(package / "approval/study-attestation.json",
                                           pins["approval_sha256"], plan["source"]["revision"])
    attested_stage(attested, directory, "approval to execute", portable_sha256=None)
    attested_stage(attested, directory, "independent semantic reviews", portable_sha256=None)
    frame = attested_stage(attested, directory, "protected replay and exclusions", portable_sha256=None)
    action = attested["plan"]["operations"]["paired-study"]
    whole = plan["paired_mode"] == "whole"
    require(attested["mode"] == "estimation" and "B07" in attested["scope"]
            and action["whole_split" if whole else "two_host"] == terms,
            "archived approval is not for this exact split capture")
    inputs = action["inputs"]
    require(all(inputs[key] == file_hash(package / filename) for key, filename in (
        ("public", "public.json"), ("registration", "registration.json"), ("exposure_registry", "exposure/frame.json")))
        and read_json((package / "public.json").read_bytes()) == public
        and read_json((package / "registration.json").read_bytes()) == registration
        and inputs["truth"] == registration["data"]["truth_sha256"], "retained scientific inputs were substituted")
    journal = package / "journal"
    journal.mkdir(exist_ok=True)
    verify_paired_exposure(package / "exposure/frame.json", frame["identity_frame_sha256"], journal, public,
                           grid, attested["plan"]["id"])
    run, anchor = package / "run", package / "anchor"
    actual = verify_execution(public, registration, run, pins["approval_sha256"], anchor, pins["head_sha256"],
                              split=None if whole else (view, terms))
    require(actual == metadata["execution"], "capture archives do not reproduce their terminal verification")
    return list(completed_cells(run, view))


def close_and_score(plan, archives, closure, index, manifests, *, truth, destination, storage_bytes, public, registration):
    require(not plan["synthetic"] and index["capture_closure"] and "captures" in closure,
            "protected truth join requires the independently pinned global capture closure and both restricted archives")
    host = installation_sha256()
    require(host not in {plan["profiles"][side]["identity_sha256"] for side in SIDES},
            "independent reproduction must occur on an installation distinct from both captures")
    grid, views = child_views(plan, public, registration)
    captured = {}
    with TemporaryDirectory(prefix="prima-two-host-audit-", dir=destination.parent) as temporary:
        folder = Path(temporary)
        for side in (name for name in SIDES if views[name]):
            pins = closure["captures"][side]
            payload, _ = import_archive(archives[side], pins["archive_sha256"], folder / side, storage_bytes)
            complete = verify_capture(plan, side, payload, pins, grid, [spec for _, spec in views[side]], public, registration)
            actual = {spec["key"]: cell for spec, cell in complete}
            expected = side_receipt(plan, side, manifests[side], closure["side_receipts"][side])
            cell_states = {cell: states for key, evidence in expected["evidence"].items() if
                           "component" in plan["units"][key]["coordinates"]
                           for cell, states in evidence["cells"].items()}
            position = {cell["index"]: cell["id"] for rows in plan["paired"]["components"].values() for cell in rows}
            require(actual.keys() == {spec["key"] for index, spec in views[side]
                                      if set(cell_states[position[index]].values()) == {"complete"}},
                    "completed captures differ from independently closed cell and offer outcomes")
            require(not actual.keys() & captured.keys(), "capture archives overlap")
            captured.update(actual)
        destination.mkdir()
        completed = [(spec, captured[spec["key"]]) for spec in grid if spec["key"] in captured]
        report = score_verified_cells(public, registration, truth, destination, grid, completed,
                                      dict(status="complete" if len(completed) == len(grid) else "interrupted",
                                           capture_closure_sha256=index["capture_closure"], distinct_replay_host=host))
    return dict(report_sha256=hash_json(report), audited_cells=len(completed), offered_cells=len(grid),
                release="pending independent approval")
