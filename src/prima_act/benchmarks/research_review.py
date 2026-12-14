"""Build local reviewer packets from pinned identities and sealed development proposals."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timezone
from pathlib import Path
import re

from ..wire import digest, encode, read_json, require
from .components import hotpot_context
from .correction_io import CORRECTION_RECEIPT, FRAME, check_frame, write_correction_import
from .data import file_hash, normalize, valid_citation
from .quick_process import atomic_json
from .quick_work import verify_partition
from .research_reservations import PANELS, pinned, record_observed_use, verify_panel
from .secondary import cell_corpus


def file_data(path):
    return read_json(path.read_bytes())


def selected_ids(entry):
    return {id for ids in entry["groups"].values() for id in ids}


def hotpot(raw, ids):
    cases = []
    for row in file_data(raw):
        if row["_id"] in ids:
            _, table = hotpot_context(row)
            cases.append(dict(id=row["_id"], question=row["question"], sentence_coordinates=table))
    return cases


def versionqa(raw, ids):
    cases = []
    with raw.open(encoding="utf-8-sig", newline="") as file:
        for index, raw_row in enumerate(csv.DictReader(file), 1):
            row = {key.casefold(): value for key, value in raw_row.items() if key.casefold() in {"question", "type"}}
            identity = digest(encode([index, row["type"], row["question"]]))
            if identity in ids:
                cases.append(dict(id=identity, row=index, question=row["question"], category=row["type"]))
    return cases


def correction_cases(raw, *, version=1, all_cases=False):
    """Keep captured proposal bytes with visible evidence and omit outcomes and arm labels."""
    reference = file_data(verify_partition(raw / "development", "comparison", public_only=True) / "corpus.public.json")
    cases = {}
    occurrences = defaultdict(list)
    for name in ("B07", "B07-001"):
        for sealed in sorted((raw / name).rglob("sealed.json")):
            directory = sealed.parent
            hashes = file_data(sealed)["files"]
            require(all(file_hash(directory / key) == hashes[key] for key in ("inputs.json", "trace.json")), "correction trace binding differs")
            spec, trace = (file_data(directory / filename) for filename in ("inputs.json", "trace.json"))
            demands = {row["id"]: row for row in spec["demands"]}
            baseline = cell_corpus(spec, reference)
            require(digest(encode(baseline)) == spec["corpus_sha256"], "correction case corpus differs")
            events = {row["id"]: row["record"] for row in spec["events"]}
            applied = [events[row["event"]] for row in trace["history"] if row["kind"] == "applied"]
            for row in trace["rows"]:
                for ordinal, attempt in enumerate(row["attempts"], 1):
                    candidates = attempt.get("candidates", [])
                    packed = attempt.get("packed_records", [])
                    if candidates and packed:
                        key = digest(encode([candidates, packed]))
                        visible = {record["source_id"]: record for record in (*baseline, *applied[:attempt["frontier"]])}
                        by_revision = {(identity, record["revision"]): record for identity, record in visible.items()}
                        demand = demands[row["id"]]
                        require(all(valid_citation(span, by_revision) for span in packed),
                                "correction proposal cites an unavailable source span")
                        case = dict(proposal_sha256=key, question=demand["question"], group=demand["group"],
                                    proposal=candidates, visible_evidence=packed)
                        sources = dict.fromkeys(span["source_id"] for span in packed)
                        cases[key] = case, [visible[identity] for identity in sources]
                        if version == 2:
                            context = dict(dataset_sha256=spec["corpus_sha256"], cell_seal_sha256=file_hash(sealed),
                                           demand=row["id"], attempt=ordinal, snapshot=attempt["frontier"],
                                           governing_sample_ns=attempt["checked_at"], effective_as_of=demand.get("as_of"))
                            identity = digest(encode(["correction-review-v2", context, key]))
                            occurrences[key].append((dict(case, case_id=identity, context=context), cases[key][1]))
    selected = sorted(cases) if all_cases else sorted(cases)[:12]
    if version == 2:
        result = [value for key in selected for value in sorted(occurrences[key], key=lambda row: row[0]["case_id"])]
        require(len({case["case_id"] for case, _ in result}) == len(result), "captured proposal occurrence is duplicated")
        return result
    return [cases[key] for key in selected]


def correction_consensus(packet, packet_sha, reviews, deadline_ns, sources):
    require(type(deadline_ns) is int and deadline_ns > 0, "an approved positive correction deadline is required")
    cases = {item["proposal_sha256"]: item for item in packet["cases"]}
    decisions, reviewers = defaultdict(list), {}
    for review in reviews:
        reviewer = review["reviewer"]
        require(isinstance(reviewer, str) and reviewer.strip() and normalize(reviewer) not in reviewers
                and review["packet_sha256"] == packet_sha and review["reviewed_utc"]
                and review["decisions"].keys() <= cases.keys(), "correction review identity or packet differs")
        reviewers[normalize(reviewer)] = reviewer
        for key, row in review["decisions"].items():
            require(isinstance(row, list) and len(row) == len(cases[key]["proposal"])
                    and all(value is None or type(value) is bool for value in row), "invalid correction decisions")
            if all(type(value) is bool for value in row):
                decisions[key].append((reviewer, row))
    approved, pending = [], {}
    for key, case in cases.items():
        rows = decisions[key]
        if len(rows) < 2 or any(row != rows[0][1] for _, row in rows):
            pending[key] = "disagreement" if len(rows) >= 2 else "needs independent reviews"
            continue
        approved.append(dict(id=key, group=case["group"], question=case["question"], deadline_ns=deadline_ns,
                             candidates=case["proposal"], records=sources[key], correct=rows[0][1],
                             provenance={"packet_sha256": packet_sha, "annotators": [reviewer for reviewer, _ in rows]}))
    return approved, pending


def correction_assignments(cases, declared, adjudicators):
    require(type(declared) is dict and declared.keys() == cases.keys() and type(adjudicators) is dict
            and adjudicators.keys() <= cases.keys(), "correction assignments differ from blinded case occurrences")
    for case, reviewers in declared.items():
        require(type(reviewers) is list and len(reviewers) == 2, "each case needs two independent blind assignments")
        names = reviewers + ([adjudicators[case]] if case in adjudicators else [])
        require(all(type(name) is str and normalize(name) for name in names)
                and len({normalize(name) for name in names}) == len(names), "correction review needs distinct assigned people")


def correction_handout(packet, packet_sha, assignments, reviewer, out):
    require(packet["schema"] == 2, "individual correction handouts require an occurrence-bound packet")
    cases = {row["case_id"]: row for row in packet["cases"]}
    require(len(cases) == len(packet["cases"]), "duplicate review occurrence")
    declared, adjudicators = assignments["assignments"], assignments.get("adjudicators", {})
    correction_assignments(cases, declared, adjudicators)
    assigned = {}
    for case, record in cases.items():
        adjudicator = reviewer == adjudicators.get(case)
        if reviewer in declared[case] or adjudicator:
            assigned[case] = {key: record[key] for key in ("question", "proposal", "visible_evidence")} | {
                "role": "adjudicator" if adjudicator else "reviewer"}
    require(assigned, "reviewer has no assigned correction cases")
    out.mkdir(parents=True)
    atomic_json(out / "review-cases.json", dict(schema=1, packet_sha256=packet_sha, cases=assigned))
    with (out / "review-form.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("reviewer", "packet_sha256", "reviewed_utc", "case_id", "proposal", "decision"))
        for case, values in assigned.items():
            for index in range(1, len(values["proposal"]) + 1):
                writer.writerow((reviewer, packet_sha, "", case, index, ""))
    return dict(cases=len(assigned), proposals=sum(len(case["proposal"]) for case in assigned.values()), packet_sha256=packet_sha)


def correction_adjudication(packet, packet_sha, review_paths, approval_path, expected_sha256, deadline_ns, sources):
    require(type(deadline_ns) is int and deadline_ns > 0, "an approved positive correction deadline is required")
    pin = re.compile(r"[0-9a-f]{64}")
    require(expected_sha256 and pin.fullmatch(expected_sha256) and file_hash(approval_path) == expected_sha256,
            "independent review approval differs from the trusted digest")
    approvals = file_data(approval_path)
    require(type(approvals["schema"]) is int and approvals["schema"] == 1 and approvals["task"] == "correction-v2"
            and approvals["packet_sha256"] == packet_sha and approvals["deadline_ns"] == deadline_ns,
            "approved packet, task or deadline differs")
    author = approvals["task_owner_sha256"]
    reviewers = approvals["reviewers"]
    require(pin.fullmatch(author) and len(reviewers) >= 2, "missing independent author and reviewer commitments")
    people = [row["person_sha256"] for row in reviewers.values()]
    require(all(pin.fullmatch(value) for value in people) and len(set(people)) == len(people) and author not in people,
            "reviewers must identify distinct people independent of the task owner")
    by_id = {row["case_id"]: row for row in packet["cases"]}
    require(len(by_id) == len(packet["cases"]), "duplicate review occurrence")
    declared = approvals["assignments"]
    adjudicators = approvals.get("adjudicators", {})
    correction_assignments(by_id, declared, adjudicators)
    require(all(name in reviewers and reviewers[name]["role"] == "review" for names in declared.values() for name in names),
            "each case needs two independent blind assignments")
    require(all(name in reviewers and reviewers[name]["role"] == "adjudicate"
            for name in adjudicators.values()), "adjudication requires a separate assigned reviewer")
    receipts = {}
    for path in review_paths:
        review = correction_response(path)
        name = review["reviewer"]
        expected = reviewers.get(name, {})
        checked = datetime.fromisoformat(review["reviewed_utc"]) if type(review["reviewed_utc"]) is str else None
        require(name not in receipts and review["packet_sha256"] == packet_sha
                and checked is not None and checked.utcoffset() == timezone.utc.utcoffset(None)
                and expected.get("response_sha256") == file_hash(path), "duplicate or unauthenticated reviewer response")
        for case_id, decisions in review["decisions"].items():
            require(case_id in by_id and (name in declared[case_id] or name == adjudicators.get(case_id))
                    and type(decisions) is list and len(decisions) == len(by_id[case_id]["proposal"])
                    and all(decision is None or type(decision) is bool for decision in decisions),
                    "response includes an unassigned case or invalid proposal judgments")
        receipts[name] = review["decisions"]
    resolved, pending, comparisons, agreement = [], {}, 0, 0
    for case_id, case in by_id.items():
        names = declared[case_id]
        pairs = [receipts.get(name, {}).get(case_id) for name in names]
        if any(row is None or None in row for row in pairs):
            pending[case_id] = "needs_independent_review"
            continue
        comparisons += len(pairs[0])
        agreement += sum(a == b for a, b in zip(*pairs, strict=True))
        selected = pairs[0]
        adjudicator = None
        if pairs[0] != pairs[1]:
            adjudicator = adjudicators.get(case_id)
            selected = receipts.get(adjudicator, {}).get(case_id)
            if selected is None or None in selected:
                pending[case_id] = "needs_adjudication"
                continue
        require(len({digest(encode(proposal)) for proposal in case["proposal"]}) ==
                len({(digest(encode(proposal)), decision) for proposal, decision in zip(case["proposal"], selected, strict=True)}),
                "identical blinded proposal bytes received contradictory judgments")
        resolved.append(dict(id=case_id, group=case["group"], question=case["question"], deadline_ns=deadline_ns,
                             candidates=case["proposal"], records=sources[case_id], correct=selected,
                             provenance=dict(packet_sha256=packet_sha, approval_sha256=expected_sha256,
                                             annotators=names, adjudicator=adjudicator, context=case["context"])))
    return resolved, pending, dict(agreed=agreement, comparisons=comparisons,
                                   agreement=agreement / comparisons if comparisons else None)


def correction_response(path):
    if path.suffix.lower() != ".csv":
        return file_data(path)
    header = ("reviewer", "packet_sha256", "reviewed_utc", "case_id", "proposal", "decision")
    choices = {"correct": True, "incorrect": False, "": None}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        table = csv.DictReader(stream)
        require(tuple(table.fieldnames or ()) == header, "review CSV columns differ")
        identity, by_case = None, defaultdict(dict)
        for row in table:
            values = tuple(row[field] for field in header[:3])
            identity = values if identity is None else identity
            position, case_id = int(row["proposal"]), row["case_id"]
            decision = row["decision"].casefold().strip()
            require(None not in row and identity == values and case_id and position > 0
                    and position not in by_case[case_id] and decision in choices, "invalid or duplicate review CSV row")
            by_case[case_id][position] = choices[decision]
    require(identity and all(set(rows) == set(range(1, len(rows) + 1)) for rows in by_case.values()), "incomplete CSV proposal order")
    return dict(zip(header, identity)) | dict(decisions={key: [rows[i] for i in sorted(rows)] for key, rows in by_case.items()})


def build(data, candidates, raw, out, *, correction_version=1, use_journal=None, all_cases=False):
    approved = file_data(candidates)
    require(approved["kind"] == "prima-act-development-reservations" and approved["seed"] == 17,
            "invalid candidate envelope")
    out.mkdir(parents=True, exist_ok=False)
    index = {}
    for name, (path, _) in PANELS.items():
        source = pinned(data, path)
        entry = approved["panels"][name]
        require(entry["source_sha256"] == file_hash(source), "candidate reviewer packet has wrong input pin")
        ids = selected_ids(entry)
        if ids:
            _, frame = verify_panel(data, name, entry)
            record_observed_use(use_journal or out / "development-use", name, entry["source_sha256"], frame, ids, "review_packet")
        review = [] if name == "LongMemEval" else (hotpot(source, ids) if name == "HotpotQA" else versionqa(source, ids))
        require({row["id"] for row in review} == ids, "candidate packet did not find each selected ID")
        key = Path(path).parts[0]
        packet = dict(schema=1, scope="blinded unapproved development candidates", track=name,
                      source_sha256=entry["source_sha256"], cases=review)
        if name.startswith("VersionQA"):
            packet["coordinates_sha256"] = file_hash(source.parent / "original-coordinates.json")
        if name == "LongMemEval":
            packet["missing"] = "There is no disjoint candidate. Review whole session provenance before requesting a new split."
        atomic_json(out / f"{key}.json", packet)
        index[key] = dict(cases=len(review), sha256=file_hash(out / f"{key}.json"), reviewers=0)
    correction = [case for case, _ in correction_cases(raw, version=correction_version, all_cases=all_cases)]
    packet = {"schema": correction_version, "scope": "blinded sealed proposals", "cases": correction}
    if all_cases:
        packet["selection"] = "all-sealed-v1"
    atomic_json(out / "correction.json", packet)
    index["correction"] = dict(cases=len(correction), sha256=file_hash(out / "correction.json"), reviewers=0)
    atomic_json(out / "correction-form.json", dict(reviewer=None, reviewed_utc=None,
                packet_sha256=index["correction"]["sha256"], decisions={
                    row["case_id" if correction_version == 2 else "proposal_sha256"]: [None] * len(row["proposal"]) for row in correction}))
    if correction_version == 2:
        with (out / "correction-form.csv").open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("reviewer", "packet_sha256", "reviewed_utc", "case_id", "proposal", "decision"))
            for row in correction:
                for position in range(1, len(row["proposal"]) + 1):
                    writer.writerow(("", index["correction"]["sha256"], "", row["case_id"], position, ""))
    atomic_json(out / "index.json", index)
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("raw", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    for name in ("data", "candidates", "correction-packet"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--review", type=Path, action="append")
    parser.add_argument("--deadline-ns", type=int)
    parser.add_argument("--correction-v2", action="store_true", help="prepare case-bound review and spreadsheet forms")
    parser.add_argument("--all-correction-cases", action="store_true")
    parser.add_argument("--family-frame", type=Path)
    parser.add_argument("--family-frame-sha256")
    parser.add_argument("--review-approval", type=Path)
    parser.add_argument("--review-approval-sha256")
    parser.add_argument("--development-use-journal", type=Path)
    parser.add_argument("--assignments", type=Path, help="private provisional assignments for one blinded handout")
    parser.add_argument("--reviewer-id", help="participant ID from the private assignment file")
    args = parser.parse_args()
    if args.all_correction_cases and (not args.correction_v2 or args.correction_packet):
        parser.error("all cases requires new v2 packet preparation")
    handout = args.assignments is not None or args.reviewer_id is not None
    if handout:
        if not (args.correction_packet and args.assignments and args.reviewer_id) or any(
            (args.review, args.deadline_ns, args.review_approval, args.review_approval_sha256)
        ):
            parser.error("a correction handout needs its packet, assignments and one reviewer ID")
    if args.correction_packet:
        if not handout and (not args.review or not args.deadline_ns):
            parser.error("correction import needs --review forms and an approved --deadline-ns")
        packet = file_data(args.correction_packet)
        version = packet["schema"]
        require(type(version) is int and version in (1, 2), "unsupported correction review packet")
        full = packet.get("selection") == "all-sealed-v1"
        require(not full or version == 2, "expanded correction review requires v2")
        retained = correction_cases(args.raw, version=version, all_cases=full)
        require(packet["cases"] == [case for case, _ in retained], "correction packet differs from sealed evidence")
        if handout:
            print(correction_handout(packet, file_hash(args.correction_packet), file_data(args.assignments), args.reviewer_id, args.out))
            return
        metrics = {}
        if version == 2:
            require(args.review_approval and args.review_approval_sha256, "v2 review import requires custodian approval and trusted digest")
            rows, pending, metrics = correction_adjudication(packet, file_hash(args.correction_packet), args.review,
                args.review_approval, args.review_approval_sha256, args.deadline_ns, {case["case_id"]: records for case, records in retained})
        else:
            rows, pending = correction_consensus(packet, file_hash(args.correction_packet), list(map(file_data, args.review)),
                                                 args.deadline_ns, {case["proposal_sha256"]: records for case, records in retained})
        if full or args.family_frame or args.family_frame_sha256:
            require(version == 2 and args.family_frame and args.family_frame_sha256,
                    "expanded review needs a pinned B06 family frame")
            metrics["independence"] = check_frame(rows, file_hash(args.correction_packet), args.family_frame,
                                                  args.family_frame_sha256)
        args.out.mkdir(parents=True, exist_ok=False)
        if "independence" in metrics:
            (args.out / FRAME).write_bytes(args.family_frame.read_bytes())
            require(file_hash(args.out / FRAME) == args.family_frame_sha256, "frame changed during copy")
            print(metrics["independence"])
        atomic_json(args.out / "correction-review-census.json", {"approved": len(rows), "pending": pending} | metrics)
        if version == 2:
            write_correction_import(args.out, rows, file_hash(args.correction_packet), args.review_approval_sha256)
            print(f"Correction import SHA-256 {file_hash(args.out / CORRECTION_RECEIPT)}")
        elif rows:
            atomic_json(args.out / "development-correction-natural.json", rows)
        print(f"Verified {len(rows)} correction cases, with {len(pending)} pending")
        return
    if not args.data or not args.candidates or args.review or args.deadline_ns:
        parser.error("packet preparation needs --data and --candidates")
    print({name: item["cases"] for name, item in build(args.data, args.candidates, args.raw, args.out,
        correction_version=2 if args.correction_v2 else 1, use_journal=args.development_use_journal,
        all_cases=args.all_correction_cases).items()})


if __name__ == "__main__":
    main()
