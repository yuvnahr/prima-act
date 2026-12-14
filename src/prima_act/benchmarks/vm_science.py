"""Disjoint synthetic rehearsal using the registered paired execution and scoring adapters."""
from . import paired_study
from .cells import score_cell, seal
from .certificate import with_certificate
from .data import write_json
from .serve import Serving
from .split_inventory import hash_json
from .trace_audit import audit_trace
from .vm_fixture import CAPS, FIXED, RECORDS, controlled, crossed_fixture, edit
from ..native import Native
from ..wire import read_json, require


def design():
    public, registration, labels, reader = crossed_fixture()
    first, = public["blocks"]
    offer, = first["demands"]
    group = hash_json("qualification-group-B")
    other = offer | dict(id=hash_json("qualification-offer-B"), group=group, question="Identify the service profile.")
    public["blocks"].append(first | dict(id=hash_json("qualification-stream-B"), source_families=[group],
                                         demands=[other], order=first["order"][::-1], seed=29))
    labels["cases"][other["id"]] = labels["cases"][offer["id"]] | {
        "demand_sha256": hash_json([group, other["question"]])}
    registration.update(independent_groups=2, execution=dict(minimum_output_free_bytes=1),
                        data=dict(public_sha256=hash_json(public), truth_sha256=hash_json(labels)))
    return public, registration, labels, reader, paired_study.study_grid(public, registration)


def controls(library):
    event = edit()
    fields = ("source_id", "revision", "sha256", "effective_at")
    base = RECORDS[0]
    authority = dict(version=1, complete=True, mode="guard", scopes={"offer": "synthetic"}, records=[
        {key: base[key] for key in fields} | dict(scope="synthetic", kind="authority"),
        {key: event["record"][key] for key in fields} | dict(
            scope="synthetic", kind="correction", supersedes=[base["source_id"], base["revision"]])])
    arm = with_certificate(FIXED)
    from .vm_fixture import Model

    results = {}
    for case, tick, guard in (("unsafe", 89, None), ("guard", 89, authority), ("equal", 90, None)):
        def barrier(name, number, stream, clock):
            if name == "certificate_round_done":
                clock[0] = tick

        trace, demands = controlled([event], arm, authority=guard, on_phase=barrier, engine=Serving(Model(), Native(library)))
        results[case] = audit_trace(trace, demands, [event], arm, CAPS, records=RECORDS)["certified_releases"]
        if guard:
            require(trace["rows"][0]["artifact"] is None, "guard released an amended answer")
    require(results == {"unsafe": 1, "guard": 0, "equal": 0}, "authority or deadline control changed")
    edits = [edit(i) for i in range(1, 9)]
    trace, demands = controlled(edits, arm, engine=Serving(Model(), Native(library)))
    checked = audit_trace(trace, demands, edits, arm, CAPS, records=RECORDS)
    require(checked["certified_releases"] == 1 and trace["rows"][0]["attempts"][0]["accepted"] == 8,
            "synthetic stress control did not certify eight irrelevant changes")
    results["irrelevant_edits"] = 8
    return results


def capture(folder, side, library):
    public, registration, _, reader, grid = design()
    view = grid[:9] if side == "A" else grid[9:]
    session = hash_json(["rehearsal", side])[:32]
    seal(folder, "grid.json", view)
    (folder / "executions").mkdir()
    seal(folder / "executions", session + ".json", dict(session=session, grid_sha256=hash_json(view)))
    paired_study.run_study(public, registration, folder, Serving(reader(), Native(library)), session, split=(view,))
    return verify(folder, side) | dict(controls=controls(library))


def verify(folder, side):
    public, _, truth, _, grid = design()
    view = grid[:9] if side == "A" else grid[9:]
    require(read_json((folder / "grid.json").read_bytes()) == view, "wrong synthetic paired view")
    labels = paired_study.study_labels(truth, grid)
    completed = list(paired_study.completed_cells(folder, view))
    require(len(completed) == 9, "incomplete nine-arm block")
    scores = [score_cell(path, public["initial"], labels, persist=False) for _, path in completed]
    strict = sum(row["endpoints"]["global_strict"] for row in scores)
    require(strict == 9, "synthetic support, timing or strict credit failed")
    return dict(group=view[0]["group"], grid_sha256=hash_json(grid), offered=9, strict=strict,
                scores_sha256=hash_json(scores))


def combine(folders, scratch):
    public, registration, labels, _, grid = design()
    rows = [verify(folders[side], side) for side in "AB"]
    require(rows[0]["group"] != rows[1]["group"], "qualification histories overlap")
    completed = [item for side in "AB" for item in paired_study.completed_cells(folders[side], grid)]
    require([spec for spec, _ in completed] == grid, "global qualification denominator differs")
    path = scratch / "synthetic-labels.json"
    write_json(path, labels)
    report = paired_study.score_verified_cells(public, registration, path, scratch, grid, completed,
                                               {"status": "qualification-only"})
    require(report["audited_cells"] == report["offered_cells"] == 18
            and all(row["ties"] == 2 for row in report["estimates"]), "independent paired reconstruction differs")
    return dict(offers=18, strict=sum(row["strict"] for row in rows), analysis_sha256=hash_json(report))
