"""Validate attested study evidence and derive scope-specific readiness without inference."""

from pathlib import Path
import re

from ..wire import digest, encode, read_json, require
from .statistics import PRIMARY_DECISION_RULES


PIN = re.compile(r"[0-9a-f]{64}")
PREPARED_WIKI_CARDS = ("B02", "B06", "B07", "B09", "B10", "B11", "Calibration")
PRIVATE_DEVELOPMENT_CARDS = ("B02", "B07")
STAGE_REQUIREMENTS = {
    "independent semantic reviews": "Ask the independent review coordinator for an authenticated coverage receipt.",
    "protected replay and exclusions": "Ask the custodian to recheck the frozen identity frame and the complete exposure history.",
    "independent host replay": "Regenerate the sealed exhibits and run the fixture paths on a second authorized host.",
    "prospective power and design": "Run the prespecified simulation and bind its verified prospective design.",
    "approval to execute": "Obtain an independent authorization for this exact study plan and source.",
    "audited run": "Replay the sealed grid and verify the independent audit on the authorized retained evidence.",
    "powered campaign evidence": "Regenerate audited campaign decisions after a separately authorized run.",
}


def open_attestation(path, expected_sha256, source_revision, *, allow_fixture=False):
    if path is None:
        require(expected_sha256 is None, "expected evidence digest needs its attestation file")
        return None, None
    require(type(expected_sha256) is str and PIN.fullmatch(expected_sha256), "attestation needs a trusted SHA-256")
    raw = path.read_bytes()
    require(digest(raw) == expected_sha256, "study attestation differs from the trusted digest")
    evidence = read_json(raw)
    require(type(evidence["schema"]) is int and evidence["schema"] == 1
            and evidence["namespace"] == ("fixture" if allow_fixture else "production")
            and evidence["source_revision"] == source_revision and PIN.fullmatch(evidence["scope_sha256"])
            and evidence["mode"] in {"estimation", "confirmation"} and type(evidence["scope"]) is list
            and evidence["scope"] and len(set(evidence["scope"])) == len(evidence["scope"])
            and evidence["scope_sha256"] == digest(encode(evidence["plan"]))
            and evidence["plan"]["scope"] == evidence["scope"] and evidence["plan"]["mode"] == evidence["mode"]
            and evidence["receipts"].keys() <= STAGE_REQUIREMENTS.keys(), "invalid study attestation and scope")
    return evidence, path.absolute().parent


def attested_stage(attestation, directory, name, *, portable_sha256):
    if attestation is None or name not in attestation["receipts"]:
        raise FileNotFoundError(STAGE_REQUIREMENTS[name])
    link = attestation["receipts"][name]
    relative = Path(link["path"])
    target = directory / relative
    require(not relative.is_absolute() and not target.is_symlink() and target.resolve().is_relative_to(directory.resolve())
            and PIN.fullmatch(link["sha256"]), "attested study receipt changed")
    raw = target.read_bytes()
    require(digest(raw) == link["sha256"], "attested study receipt changed")
    row = read_json(raw)
    require(type(row["schema"]) is int and row["schema"] == 1 and row["stage"] == name
            and row["source_revision"] == attestation["source_revision"] and row["scope_sha256"] == attestation["scope_sha256"]
            and row["scope"] == attestation["scope"], "stage receipt is from a different study scope")
    observed, required = row["observed"], row["required"]
    require(type(observed) is int and type(required) is int and required > 0 and observed == required,
            "incomplete evidence at the attested stage")
    if name == "independent semantic reviews":
        require(type(row["unresolved"]) is int and row["unresolved"] == 0 and row["independent_coordinator_verified"] is True,
                "semantic review independence or coverage is unresolved")
    elif name == "protected replay and exclusions":
        require(row["unresolved_exposures"] == [] and row["intersections"] == [] and PIN.fullmatch(row["identity_frame_sha256"]),
                "protected exposure verification is incomplete")
    elif name == "independent host replay":
        require(row["executing_host_sha256"] != row["origin_host_sha256"] and PIN.fullmatch(row["executing_host_sha256"])
                and PIN.fullmatch(row["origin_host_sha256"]) and row["portable_sha256"] == portable_sha256,
                "distinct independent host replay or exact portable digest missing")
    elif name == "prospective power and design":
        require(row["decision_rule"] in PRIMARY_DECISION_RULES
                and type(row["minimum_independent_blocks"]) is int and row["minimum_independent_blocks"] >= 3
                and type(row["available_independent_blocks"]) is int and row["available_independent_blocks"] >= row["minimum_independent_blocks"]
                and PIN.fullmatch(row["simulation_sha256"]),
                "prospective power and realized independent group availability are insufficient")
    elif name == "approval to execute":
        require(row["allowed_purpose"] == attestation["mode"] and row["authorized"] is True,
                "study execution authorization is missing")
    elif name == "audited run":
        require(PIN.fullmatch(row["sealed_schedule_sha256"]) and PIN.fullmatch(row["independent_audit_sha256"])
                and type(row["audited_cells"]) is int and row["audited_cells"] == observed,
                "independent grid audit did not cover the scheduled cells")
    elif name == "powered campaign evidence":
        require(type(row["observed_harm"]) is int and row["observed_harm"] == 0 and type(row["missing_pairs"]) is int
                and row["missing_pairs"] == 0 and row["decision"] in {"gain", "efficiency"}
                and PIN.fullmatch(row["audited_decision_sha256"]), "audited campaign does not support the registered claim")
    receipt = dict(receipt_sha256=link["sha256"], scope=attestation["scope"], observed=observed, required=required,
                   evidence="authenticated independent attestation")
    if name == "protected replay and exclusions":
        receipt["identity_frame_sha256"] = row["identity_frame_sha256"]
    if name == "prospective power and design":
        for key in ("decision_rule", "minimum_independent_blocks", "available_independent_blocks", "simulation_sha256"):
            receipt[key] = row[key]
    return receipt


def study_state(stages, mode, *, cards=None):
    require(mode in {"estimation", "confirmation"}, "invalid study readiness mode")

    def state(names):
        missing = [name for name in names if stages.get(name, {}).get("status") != "PASS"]
        failed = [name for name in missing if stages.get(name, {}).get("status") == "FAIL"]
        return dict(status="FAIL" if failed else "BLOCKED" if missing else "PASS", required=list(names), missing=missing)

    if cards is None:
        inputs = ("portable bundle", "prepared WikiFactDiff", "model bytes")
        needs_private_kit = True
    else:
        selected = set(cards)
        require(selected, "scoped readiness requires selected cards")
        inputs = ("portable bundle",)
        if selected.intersection(PREPARED_WIKI_CARDS):
            inputs += ("prepared WikiFactDiff",)
        if selected - {"B00", "B01"}:
            inputs += ("model bytes",)
        if "attested panel coverage" in stages:
            inputs += ("attested panel coverage",)
        needs_private_kit = bool(selected.intersection(PRIVATE_DEVELOPMENT_CARDS))
    if "public release pins" in stages:
        inputs += ("public release pins",)
    development = inputs + (("private development kit",) if needs_private_kit else ())
    freeze = (*development, "protected replay and exclusions", "independent semantic reviews")
    if mode == "confirmation":
        freeze += ("prospective power and design",)
    approval = (*freeze, "approval to execute")
    if mode == "confirmation":
        approval += ("independent host replay",)
    audited = (*approval, "audited run")
    return dict(inputs_verified=state(inputs), development_available=state(development), eligible_to_freeze=state(freeze),
                approved_to_run=state(approval), run_audited=state(audited), claim_supported=(state((*audited, "powered campaign evidence"))
                    if mode == "confirmation" else {"status": "OUT OF SCOPE", "required": [], "missing": []}))


def verify_claim_approval(path, expected_sha256, subject):
    if path is None:
        require(expected_sha256 is None, "claim approval digest requires its authenticated receipt")
        return None
    raw = path.read_bytes()
    require(type(expected_sha256) is str and PIN.fullmatch(expected_sha256) and digest(raw) == expected_sha256,
            "claim approval differs from the independently supplied digest")
    approval = read_json(raw)
    require(approval.keys() == {"schema", "namespace", "reviewer", "subject", "disposition"}
            and type(approval["schema"]) is int and approval["schema"] == 1 and approval["namespace"] == "production"
            and type(approval["reviewer"]) is str and approval["reviewer"].strip()
            and approval["subject"] == subject and approval["disposition"] == "approved",
            "claim approval does not match the recomputed decision and evidence")
    return expected_sha256
