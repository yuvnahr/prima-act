"""Build local reviewer packets from pinned identities and sealed development proposals."""
import argparse
from collections import defaultdict
import csv
from pathlib import Path

from ..wire import digest, encode, read_json, require
from .components import hotpot_context
from .data import file_hash, normalize, valid_citation
from .quick_process import atomic_json
from .quick_work import verify_partition
from .research_reservations import PANELS, pinned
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


def correction_cases(raw):
    """Keep captured proposal bytes with visible evidence and omit outcomes and arm labels."""
    reference = file_data(verify_partition(raw / "development", "comparison") / "corpus.public.json")
    cases = {}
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
                for attempt in row["attempts"]:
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
    return [cases[key] for key in sorted(cases)[:12]]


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


def build(data, candidates, raw, out):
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
    correction = [case for case, _ in correction_cases(raw)]
    atomic_json(out / "correction.json", {"schema": 1, "scope": "blinded sealed proposals", "cases": correction})
    index["correction"] = dict(cases=len(correction), sha256=file_hash(out / "correction.json"), reviewers=0)
    atomic_json(out / "correction-form.json", dict(reviewer=None, reviewed_utc=None,
                packet_sha256=index["correction"]["sha256"], decisions={
                    row["proposal_sha256"]: [None] * len(row["proposal"]) for row in correction}))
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
    args = parser.parse_args()
    if args.correction_packet:
        if not args.review or not args.deadline_ns:
            parser.error("correction import needs --review forms and an approved --deadline-ns")
        packet = file_data(args.correction_packet)
        retained = correction_cases(args.raw)
        require(packet["cases"] == [case for case, _ in retained], "correction packet differs from sealed evidence")
        rows, pending = correction_consensus(packet, file_hash(args.correction_packet), list(map(file_data, args.review)),
                                             args.deadline_ns, {case["proposal_sha256"]: records for case, records in retained})
        args.out.mkdir(parents=True, exist_ok=False)
        atomic_json(args.out / "correction-review-census.json", {"approved": len(rows), "pending": pending})
        if rows:
            atomic_json(args.out / "development-correction-natural.json", rows)
        print(f"Verified {len(rows)} correction cases, with {len(pending)} pending")
        return
    if not args.data or not args.candidates or args.review or args.deadline_ns:
        parser.error("packet preparation needs --data and --candidates")
    print({name: item["cases"] for name, item in build(args.data, args.candidates, args.raw, args.out).items()})


if __name__ == "__main__":
    main()
