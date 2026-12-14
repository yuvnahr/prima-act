"""Additive Phase D execution views and full-denominator offline analysis."""

import os
from pathlib import Path

from ..wire import read_json, require
from .named_custody import path_pin
from .paired_registration import host_identity
from .paired_study import depth_by_reuse, paired_estimates, study_grid
from .split_balance import SIDES, uint
from .split_inventory import hash_json, load_plan, paired_contract
from .split_receipts import assigned, binding, pinned


CONTEXT = "PRIMA_PAIRED_TWO_HOST"


def child_views(plan, public, registration):
    """Validate the global study first, then project a side's original grid positions."""
    contract = paired_contract(public, registration)
    require(contract == plan["paired"], "paired inputs differ from the complete frozen grid")
    grid = study_grid(public, registration)
    views = {}
    for side in SIDES:
        tasks = [plan["units"][key] for key in assigned(plan, side) if "component" in plan["units"][key]["coordinates"]]
        for task in tasks:
            require(task["cells"] == contract["components"][task["coordinates"]["component"]],
                    "assigned component changes the immutable grid")
        positions = sorted(cell["index"] for task in tasks for cell in task["cells"])
        views[side] = [(index, grid[index]) for index in positions]
    require(sorted(index for view in views.values() for index, _ in view) == list(range(len(grid))),
            "side views overlap or omit original grid positions")
    require(plan["paired_mode"] != "two-host-candidate" or all(views.values()),
            "split capture needs two nonempty side views; request whole-study capture on an eligible installation")
    return grid, views


def capture_terms(plan, side, public, registration, out, anchor, *, wall_seconds):
    parent, views = child_views(plan, public, registration)
    grid = [cell for _, cell in views[side]]
    require(plan["paired_mode"] != "whole" or (len(grid) == len(parent)
            and wall_seconds == registration["execution"]["wall_seconds"]),
            "whole-study capture must own the complete grid and bind the registered cumulative wall")
    require(grid and uint(wall_seconds) and 0 < wall_seconds <= registration["execution"]["wall_seconds"],
            "side needs assigned cells and an independently authorized cumulative window")
    terms = binding(plan, side) | dict(schema=1, parent_grid_sha256=plan["paired"]["grid_sha256"],
                                      registration_sha256=plan["paired"]["registration_sha256"],
                                      child_grid_sha256=hash_json(grid), custody_path_sha256=path_pin(anchor),
                                      run_path_sha256=path_pin(out), wall_seconds=wall_seconds)
    return grid, terms


def capture_key(plan, side):
    return min(key for key in assigned(plan, side) if "component" in plan["units"][key]["coordinates"])


def authorize_capture(args, action, public, registration):
    context = os.environ.get(CONTEXT)
    require(context, "paired split capture needs a pinned plan and explicit execution authorization")
    context = read_json(context)
    plan, side = load_plan(context["path"], context["digest"]), context["side"]
    whole = plan["paired_mode"] == "whole"
    approval = action.get("whole_split" if whole else "two_host")
    require(side in SIDES and os.name == "nt" and not plan["synthetic"] and not plan["gates"] and approval,
            "paired capture plan or independent approval is ineligible")
    require(not args.audit_only, "split capture requires independently verified reconciliation before the truth join")
    require(args.out and args.execution_anchor and args.library and registration.get("design_schema") == 1,
            "capture needs the crossed registration, explicit native library, run and independent anchor")
    grid, terms = capture_terms(plan, side, public, registration, args.out, args.execution_anchor,
                                wall_seconds=approval["wall_seconds"])
    require(terms == approval and (args.wall_seconds is None or args.wall_seconds <= terms["wall_seconds"]),
            "capture approval differs from the exact operation, anchor or grid")
    actual = host_identity(args)
    runtime = {key: actual[key] for key in ("assets", "controller", "worker", "device", "runtime_environment", "tokenizer_sha256")}
    require(actual["installation_sha256"] == terms["host"] and hash_json(runtime) == plan["profiles"][side]["runtime_sha256"]
            and actual["source_revision"] == plan["source"]["revision"] and actual["source_tree"] == plan["source"]["tree"],
            "capture runtime, native library, installation or source differs")
    if args.wall_seconds is not None:
        from .split_campaign import approval_path, local_config
        from .split_receipts import Reservations

        local = local_config(context["side_config"], plan, side)
        out, custody, operations, _ = approval_path(local, plan, side)
        key = capture_key(plan, side)
        identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
        chain = Reservations(custody, identity, context["head_sha256"])
        active = chain.latest.get(key)
        require(args.out.resolve() == out / key and active and active["kind"] == "start"
                and active["budget_ms"] == 1000 * args.wall_seconds
                and key in operations and args.wall_seconds <= operations[key]["max_seconds"],
                "phase D side capture has no active global allocation reservation")
        args.executing_host = actual
    return grid, terms


def paired_estimation(plan, public, registration, combined, manifests, pins):
    """Recompute original estimators from independently committed synthetic observations."""
    require(plan["synthetic"], "split protected truth joins require independent execution and release approval")
    require(combined["capture_closure"], "independent global capture closure is required before scoring")
    grid, views = child_views(plan, public, registration)
    scored, seen = {}, set()
    ids = {cell["index"]: cell for entries in plan["paired"]["components"].values() for cell in entries}
    for side in SIDES:
        record = pinned(manifests[side], pins[side])
        require(record.keys() == {"kind", "binding", "grid_sha256", "side_receipt_sha256", "observations"}
                and record["kind"] == "synthetic-paired-observations" and record["binding"] == binding(plan, side)
                and record["grid_sha256"] == plan["paired"]["grid_sha256"]
                and record["side_receipt_sha256"] == combined["side_receipts"][side],
                "observations have substituted source, side, or terminal evidence")
        owned_cells = {ids[index]["id"]: (ids[index], spec) for index, spec in views[side]}
        for row in record["observations"]:
            require(row.keys() == {"cell", "offer", "strict", "operational", "semantic_harm", "reader_cuda_ns"},
                    "invalid redacted scoring projection")
            require(row["cell"] in owned_cells, "observation belongs to the other host or an unexpected cell")
            cell, spec = owned_cells[row["cell"]]
            matches = [index for index, offer in enumerate(cell["offers"]) if offer["id"] == row["offer"]]
            require(len(matches) == 1, "observation does not name an original offer occurrence")
            key = (spec["key"], spec["demands"][matches[0]]["id"])
            require(key not in scored and (row["reader_cuda_ns"] is None or uint(row["reader_cuda_ns"]))
                    and all(row[field] is None or type(row[field]) is bool for field in
                            ("strict", "operational", "semantic_harm")), "duplicate or invalid observation")
            scored[key] = {field: row[field] for field in ("strict", "operational", "semantic_harm", "reader_cuda_ns")}
            seen.add(row["offer"])
    require(seen == set(combined["synthetic_observed_offers"]),
            "observed and unresolved offers disagree with the trusted terminal closure")
    weights = registration.get("mixture")
    draws, seed = registration.get("analysis_draws", 1000), registration.get("analysis_seed", 20261201)
    result = dict(estimates=paired_estimates(grid, scored, weights=weights, draws=draws, seed=seed),
                  scheduled_offers=sum(len(spec["demands"]) for spec in grid), audited_offers=len(scored))
    if public["schema"] == 2:
        result["depth_by_reuse"] = depth_by_reuse(grid, scored, weights=weights, draws=draws, seed=seed)
    return result
