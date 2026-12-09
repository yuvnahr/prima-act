"""Reserve one named measurement in the independently kept custody directory."""

import os
from pathlib import Path

from ..wire import digest, encode, read_json, require
from .data import file_hash
from .paired_inventory import durable_json
from .paired_study import study_lock
from .research_assurance import PIN


START = "custody-start.json"
TERMINAL = "custody-terminal.json"


def path_pin(path):
    return digest(encode(os.path.normcase(str(path.resolve()))))


def anchor_path(path, out):
    anchor = path.resolve()
    require(path.is_dir() and not path.is_symlink() and not path.is_junction()
            and not any(left.is_relative_to(right) for tree in (out, out.with_name(out.name + ".watchdog"))
                        for left, right in ((anchor, tree), (tree, anchor))),
            "named execution needs an existing custody directory separate from its run and watchdog")
    return anchor


def filenames(anchor, plan):
    approval = plan["attestation_sha256"]
    require(PIN.fullmatch(approval), "named execution needs an authenticated approval digest")
    key = digest(encode([approval, plan["phase"], plan["operation"]]))
    return anchor / (key + ".start.json"), anchor / (key + ".terminal.json")


def reserve(out, plan, seconds, anchor):
    anchor = anchor_path(anchor, out)
    require(plan["custody_path_sha256"] == path_pin(anchor), "named execution custody differs from the approved plan")
    start, terminal = filenames(anchor, plan)
    record = dict(schema=1, phase=plan["phase"], operation=plan["operation"], attestation_sha256=plan["attestation_sha256"],
                  plan_sha256=digest(encode(plan)), output_path_sha256=path_pin(out), budget_seconds=seconds)
    with study_lock(anchor):
        require(not os.path.lexists(start) and not os.path.lexists(terminal),
                "this named approval has already reserved its execution allowance")
        durable_json(start, record)
    return start, terminal, record


def close(out, terminal, reservation):
    record = dict(schema=1, start_sha256=reservation, status_sha256=file_hash(out / "status.json"))
    with study_lock(terminal.parent):
        require(not os.path.lexists(terminal), "named execution terminal custody already exists")
        durable_json(terminal, record)
    durable_json(out / TERMINAL, record)


def verify_start(out, plan, receipt):
    path = out / START
    require(not path.is_symlink() and not path.is_junction(), "linked named custody receipt")
    raw = path.read_bytes()
    pin = digest(raw)
    started = read_json(raw)
    fields = ("phase", "operation", "plan_sha256", "budget_seconds")
    require(receipt["custody_start_sha256"] == pin and started["schema"] == 1
            and all(started[key] == receipt[key] for key in fields) and PIN.fullmatch(started["output_path_sha256"])
            and started["attestation_sha256"] == plan["attestation_sha256"],
            "named custody receipts differ from the reserved operation")
    return pin


def verify(out, plan, receipt, status_pin):
    pin = verify_start(out, plan, receipt)
    terminal = out / TERMINAL
    require(not terminal.is_symlink() and not terminal.is_junction()
            and terminal.read_bytes() == encode(dict(schema=1, start_sha256=pin, status_sha256=status_pin)),
            "named custody receipts differ from the terminal operation")


def require_active(args, authorized):
    if authorized is None:
        return
    operation = authorized[0]["plan"].get("operations", {}).get(args.command, {})
    action = operation.get("campaign_execution", {})
    if "custody_path_sha256" not in action:
        return
    receipt = os.environ.get("PRIMA_OPERATION_RESERVATION")
    require(receipt, "named operation requires its owned custody reservation")
    start = Path(receipt)
    out = args.out.parents[1] if args.command == "freeze" else args.out.parent
    raw = (out / "plan.json").read_bytes()
    plan = read_json(raw)
    expected_start, terminal = filenames(start.parent, plan)
    require(start == expected_start and not os.path.lexists(terminal) and path_pin(start.parent) == action["custody_path_sha256"]
            and not start.is_symlink() and not start.is_junction() and plan["attestation_sha256"] == args.study_attestation_sha256
            and all(plan[key] == action[key] for key in ("phase", "operation", "wall_seconds", "custody_path_sha256")),
            "named execution is outside its authorized custody reservation")
    body = start.read_bytes()
    started = read_json(body)
    require(started["plan_sha256"] == digest(raw) and started["output_path_sha256"] == path_pin(out)
            and body == (out / START).read_bytes(), "named execution reservation differs from the authorized run")
