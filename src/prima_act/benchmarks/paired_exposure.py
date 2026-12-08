"""Bind paired offers to independently authenticated, complete history families."""
from pathlib import Path
import re

from ..wire import digest, encode, read_json, require
from .data import COHORTS, connected_groups, normalize
from .research_reservations import verified_journal


PIN = re.compile(r"[0-9a-f]{64}")
TERM = re.compile(r"(?:family|question|source):[0-9a-f]{64}")


def term_set(values):
    require(type(values) is list and all(type(value) is str and TERM.fullmatch(value) for value in values)
            and len(set(values)) == len(values), "invalid canonical history terms")
    return set(values)


def verify_paired_exposure(path, expected_sha, journal, public, grid, study):
    require(path is not None and journal is not None, "paired estimation requires an authenticated exposure frame and use journal")
    raw = path.read_bytes()
    require(digest(raw) == expected_sha, "paired exposure frame differs from the independently attested digest")
    frame = read_json(raw)
    require(type(frame["schema"]) is int and frame["schema"] == 1 and frame["kind"] == "paired-exposure-frame"
            and frame["study"] == study and frame["public_sha256"] == digest(encode(public)) and frame["history"].keys() == COHORTS,
            "paired exposure frame differs from the approved roster or omits a sister-project history")
    entries, observed = verified_journal(journal)
    require(frame["journal_sha256"] == digest(encode(entries)), "private development use journal changed since frame approval")

    observed_ids = set().union(*observed.values())
    journal_bindings = frame["journal_bindings"]
    require(journal_bindings.keys() == observed_ids, "reviewed paired frame does not resolve every private journal identity")
    exposed_terms, used_ids = set(), set()
    for ids in journal_bindings.values():
        require(type(ids) is list and all(type(member) is str and PIN.fullmatch(member) for member in ids),
                "invalid reviewed journal-to-frame mapping")
        used_ids.update(ids)
    for source, link in frame["history"].items():
        relative = Path(link["path"])
        asset = path.parent / relative
        require(not relative.is_absolute() and not asset.is_symlink() and asset.resolve().is_relative_to(path.parent.resolve()),
                "invalid exposure history evidence path")
        material = asset.read_bytes()
        require(digest(material) == link["sha256"], "exposure history evidence bytes changed")
        evidence = read_json(material)
        require(evidence["schema"] == 1 and evidence["source"] == source and evidence["custodian_verified_complete"] is True
                and isinstance(evidence["coverage_reference"], str) and evidence["coverage_reference"].strip(),
                "unresolved exposure history cannot establish an empty history")
        exposed_terms.update(term_set(evidence["terms"]))
        used_ids.update(evidence["member_ids"])

    members = frame["members"]
    require(type(members) is dict and members and all(PIN.fullmatch(member) for member in members),
            "invalid paired frame member identities")
    terms = {}
    for member, entry in members.items():
        require(entry.keys() == {"partition", "terms"} and entry["partition"] in {"development", "calibration", "paired-final", "excluded"},
                "paired frame has an unclassified member")
        terms[member] = term_set(entry["terms"])
        require(any(term.startswith("family:") for term in terms[member]) and any(term.startswith("source:") for term in terms[member]),
                "paired frame is missing family or source lineage membership")
    require(all(member in terms for member in used_ids), "history or use journal contains an unmapped exposure identity")
    families = connected_groups(members, terms.items())
    by_family = {}
    for member, group in families.items():
        by_family.setdefault(group, set()).add(member)
    excluded = {families[member] for member in members if member in used_ids or exposed_terms & terms[member]
                or members[member]["partition"] != "paired-final"}

    # The independently reviewed alias map names the lineage of each public version, including edits.
    sources = frame["source_lineages"]
    visible = {row["source_id"] for row in public["initial"]} | {
        edit["record"]["source_id"] for block in public["blocks"] for edit in block["events"]}
    require(sources.keys() == visible and all(PIN.fullmatch(pin) for pin in sources.values()),
            "paired frame does not cover all public source lineages")
    assignments = frame["offers"]
    require(assignments.keys() == {offer["id"] for block in public["blocks"] for offer in block["demands"]}
            and set(assignments.values()) <= members.keys(), "public offers are not fully mapped to the reviewed frame")
    block_groups = {cell["block"]: cell["group"] for cell in grid}
    mapping, chosen = {}, set(assignments.values())
    for block in public["blocks"]:
        families_in_block = {"family:" + family for family in block["source_families"]}
        source_terms = {"source:" + sources[edit["record"]["source_id"]] for edit in block["events"]}
        for offer in block["demands"]:
            member = assignments[offer["id"]]
            wanted = families_in_block | {"family:" + offer["group"], "question:" + digest(normalize(offer["question"]).encode())}
            require(wanted <= terms[member] and source_terms <= terms[member],
                    "scheduled question, family or edited lineage differs from the reviewed frame")
            group = families[member]
            require(group not in excluded and by_family[group] <= chosen, "paired study includes an exposed, shared or partial family")
            require(mapping.setdefault(group, block_groups[block["id"]]) == block_groups[block["id"]],
                    "public design splits a connected source family")
    require(len(set(mapping.values())) == len(mapping), "public and reviewed connected histories differ")
    return dict(frame_sha256=expected_sha, journal_sha256=frame["journal_sha256"], member_ids=sorted(chosen))
