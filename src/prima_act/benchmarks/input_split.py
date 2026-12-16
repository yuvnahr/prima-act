"""Stage one independently authorized split transition at a time."""
import argparse
from pathlib import Path
import sys
import time

from ..wire import read_json, require
from . import split_campaign as split
from .input_store import ROOT, Store, pin, private, save, sha
from .prepare_inputs import invoke, release, setup, stage, utc, validate

CONTROL = {"split.json", "allocation.json", "profile.json", "operator.json"}
AUX = {"peer.json", "decision.json", "phase-A.json", "phase-B.json", "local.json"}
TRANSITIONS = {"ApplyDecision", "AuthorizeRetry", "ResolveOrphan", "SealSide", "InitializeAnchor",
               "Verify", "Export", "Run", "Resume", "Stop"}


def required(plan, side, key):
    keys = set(plan["profiles"][side]["common_assets"])
    if key:
        unit = split.owned(plan, side, key)
        selected = [key]
        if "component" in unit["coordinates"]:
            selected = [k for k in split.assigned(plan, side) if "component" in plan["units"][k]["coordinates"]]
        for work in selected:
            keys.update(plan["units"][work]["assets"])
    return keys


def authorize(plan, side, cfg, files, operations):
    require(plan["execution_contract"] == split.EXECUTION_CONTRACT and not plan["synthetic"]
            and plan["source"] == split.source_state(ROOT) and not plan["gates"], "need feasible approved live split")
    action = cfg["action"]
    mode, key = action["Mode"], action.get("WorkId")
    require(mode in TRANSITIONS, "unsupported transition")
    if mode in ("Run", "Resume", "Stop", "Verify", "Export", "AuthorizeRetry", "ResolveOrphan"):
        require(key, "select exactly one assigned WorkId")
    if key and plan["units"][key].get("scope") == "protected-capture":
        require(key in operations, "protected inputs require a current operation grant")
    if mode in ("Run", "Resume"):
        require(key in operations, "obtain current independent operation grant")
        seconds = action["BudgetSeconds"]
        require(all(type(action.get(k, False)) is bool for k in ("EnableFiveHour", "EnableFinalMeasurement")),
                "enablement must be an explicit boolean")
        require(type(seconds) is int and 0 < seconds <= operations[key]["max_seconds"]
                and time.time() + seconds <= utc(cfg["expires"]), "expired or insufficient operation grant")
        if plan["units"][key]["route"]:
            require(seconds <= 900 or action.get("EnableFiveHour") is True, "explicit longer qualification approval required")
            require("EnableFinalMeasurement" not in action, "wrong measurement profile")
        else:
            require(action.get("EnableFinalMeasurement") is True and "EnableFiveHour" not in action,
                    "final measurement authorization required")
    keys = required(plan, side, key)
    payload = {name: row for name, row in files.items() if name not in CONTROL | AUX}
    require(all(name.startswith(("assets/", "development/")) for name in payload)
            and {row["sha256"] for row in payload.values()} == keys, "asset closure differs from current assignment")
    for name, row in payload.items():
        require(row["source"] == plan["assets"][row["sha256"]]["source_sha256"], "asset source differs")
        require("truth" not in name.lower() or name == "development/development.truth.json",
                "no scoring truth on runners")
        require(row["release"] == "runner-" + side, "missing side-specific release")
    return payload


def dispatch(side, cfg, common, plan, local, folder, out, custody):
    action = cfg["action"]
    require(action.keys() <= {"Mode", "WorkId", "BudgetSeconds", "EnableFiveHour", "EnableFinalMeasurement",
                              "TrustedDigest", "SideHeadDigest", "StorageBytes", "Destination", "Bundle",
                              "SessionPath", "SessionDigest", "CaptureArchive"}, "unsupported action option")
    mode, key = action["Mode"], action.get("WorkId")
    args = common | action
    if key:
        unit = split.owned(plan, side, key)
        if mode in ("Run", "Resume", "Stop", "Verify", "Export", "InitializeAnchor"):
            args.update(Profile="qualification-v3" if unit["route"] else "final-campaign-v1",
                        Config=str(folder / "operator.json"))
            if not unit["route"]:
                args["Phase"] = unit["phase"]
                if unit["operation"]:
                    args["Operation"] = unit["operation"]
            if mode in ("Run", "Resume", "Stop", "Export", "InitializeAnchor") or unit["phase"] not in ("A", "B") or unit["route"]:
                args["RunPath"] = str(out / local.get("_scope", {}).get("directories", {}).get(key, key))
            if (folder / "peer.json").exists():
                args["PeerReceipt"] = str(folder / "peer.json")
    if mode in ("ApplyDecision", "AuthorizeRetry", "ResolveOrphan"):
        args["Bundle"] = str(folder / "decision.json")
    identity = local["binding"] | dict(allocation_sha256=local["allocation_sha256"])
    if not (custody / "000000000.json").exists():
        require(mode in ("Run", "InitializeAnchor") and not out.exists(), "inspect missing custody before proceeding")
        custody.mkdir(parents=True, exist_ok=True)
        invoke(side, common | dict(Mode="InitializeAnchor"), stream=True)
    ledger = split.Reservations(custody, identity, local["head_sha256"])
    if mode == "InitializeAnchor" and not key:
        return
    if mode == "Run":
        require(ledger.latest.get(key, {}).get("state") != "complete", "already complete, retain head and advance")
    require(time.time() < utc(cfg["expires"]), "expired approval")
    invoke(side, args, stream=True, codes=(0, 3) if mode in ("Run", "Resume") else (0,))
    if mode in ("Run", "Resume"):
        after = split.Reservations(custody, identity, local["head_sha256"], observe=True)
        require(after.latest.get(key, {}).get("state") == "complete",
                "incomplete transition, inspect Status, retain the new head and obtain the applicable decision")
    print("Retain the new head independently before the next transition")


def run(args):
    side = args.side
    ref = read_json(private(args.reference).read_bytes())["benchmark"]
    home = private(ref["home"])
    folder = private(home / "packages" / pin(ref["manifest_sha256"]))
    path = private(folder / "manifest.json")
    require(sha(path) == ref["manifest_sha256"], "manifest changed")
    manifest = read_json(path.read_bytes())
    cfg = validate(manifest, "benchmark", side, release()) | {"expires": manifest["expires"]}
    files = manifest["files"]
    store = Store(ref["store"], args.offline)
    floor = cfg["minimum_free_bytes"]
    require(CONTROL <= files.keys() and ref["split_digest"] == cfg["split_digest"]
            and ref["allocation_sha256"] == files["allocation.json"]["sha256"], "check independent split and allocation")
    stage(store, folder, {k: files[k] for k in CONTROL | AUX if k in files}, floor)
    plan = split.load_plan(folder / "split.json", ref["split_digest"])
    require(plan["profiles"][side]["identity_sha256"] == split.installation_sha256(), "wrong installation")
    local = dict(schema=1, binding=split.binding(plan, side), run_root=str(private(cfg["run_root"])),
                 custody=str(private(cfg["custody"])), allocation="allocation.json", profile_path="profile.json",
                 allocation_sha256=ref["allocation_sha256"], head_sha256=pin(ref["head_sha256"]),
                 phase_receipts=cfg.get("phase_receipts", {}))
    if "peer.json" in files:
        local["peer_sha256"] = files["peer.json"]["sha256"]
    if "local.json" in files:
        local.update(local_receipt="local.json", local_receipt_sha256=files["local.json"]["sha256"])
    out, custody, operations, _ = split.approval_path(local | {"_base": folder}, plan, side)
    if (custody / "000000000.json").exists():
        identity = local["binding"] | dict(allocation_sha256=local["allocation_sha256"])
        split.Reservations(custody, identity, local["head_sha256"])
    else:
        identity = local["binding"] | dict(allocation_sha256=local["allocation_sha256"])
        require(split.hash_json(split.Reservations.genesis(identity)) == local["head_sha256"],
                "missing custody or incorrect genesis pin")
    payload = authorize(plan, side, cfg, files, operations)
    action = cfg["action"]
    key = action.get("WorkId")
    if action["Mode"] in ("Run", "Resume"):
        require(split.config_digest(folder / "operator.json") == operations[key]["config_sha256"],
                "operator config differs from allocation")
        profile = plan["profiles"][side]
        if plan["units"][key]["phase"] != "A":
            split.phase_evidence(local | {"_base": folder}, plan, side, "A")
        if (custody / "000000000.json").exists():
            state = local | {"_base": folder}
            split.approval_path(state, plan, side)
            profile = state["_scope"]["profile"]
            ledger = split.Reservations(custody, identity, local["head_sha256"])
            prior = ledger.latest.get(key)
            if action["Mode"] == "Resume":
                require(prior and prior.get("state") == "interrupted"
                        and action.get("TrustedDigest") == prior.get("evidence_sha256"), "invalid resume checkpoint")
            else:
                require(not prior or ledger.retry_pending(key), "existing attempt needs independent recovery")
            split.require_dependencies(plan, local | {"_base": folder}, side, plan["units"][key],
                                       ledger, folder / "peer.json" if "peer.json" in files else None)
        else:
            require(action["Mode"] == "Run", "missing custody for resume")
        settings = split.campaign.config(folder / "operator.json")
        stop = min(utc(settings["provider_stop_utc"]), utc(profile["stop_utc"]), utc(cfg["expires"]))
        require(time.time() + action["BudgetSeconds"] <= stop, "not enough authorized time left")
    cache = private(home / "inputs")
    stage(store, cache, payload, floor, plan["profiles"][side]["cache"])
    local["assets"] = {row["sha256"]: str(cache / name) for name, row in payload.items()}
    config = save(folder / ("side-" + ref["head_sha256"] + ".json"), local)
    common = dict(ControllerPython=sys.executable, SplitPlan=str(folder / "split.json"),
                  SplitDigest=ref["split_digest"], SideConfig=str(config), ProgressMode="Plain")
    local = split.local_config(config, plan, side)
    split.approval_path(local, plan, side)
    print("Side config", config)
    if key:
        result = invoke(side, common | dict(Mode="Prepare", WorkId=key))
        require(result["ready"] is True, "assigned assets not ready")
    if action["Mode"] in ("Run", "Resume"):
        if "production_receipt" in cfg:
            receipt = split.pinned(private(cfg["production_receipt"]), cfg["receipt_sha256"])
            require(receipt["status"] == "ready" and not receipt["dirty"] and receipt["revision"] == release()
                    and receipt["exit_code"] == 0 and receipt["inputs"]["callback_contract"] == "model_callbacks_verified",
                    "need current production CUDA readiness")
        else:
            require(all("development/" + name in payload for name in
                        ("census.json", "development.public.json", "development.truth.json")),
                    "provide pinned production setup or admit the development partition")
            receipt = setup(home, cache, cfg, args.offline, False)
        require(Path(receipt["controller"]["executable"]).resolve() == Path(sys.executable).resolve(),
                "controller differs from setup")
        split.verify_host(ROOT, plan, side, local, folder / "operator.json")
        require(time.time() + action["BudgetSeconds"] <= stop, "preparation consumed approved window")
    if args.start:
        dispatch(side, cfg, common, plan, local, folder, out, custody)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("side", choices=("A", "B"))
    parser.add_argument("reference")
    parser.add_argument("--start", action="store_true")
    parser.add_argument("--offline", action="store_true")
    try:
        run(parser.parse_args())
    except (ValueError, KeyError, OSError, TypeError) as error:
        print("BLOCKED", str(error) if type(error) is ValueError else type(error).__name__)
        raise SystemExit(2)
