"""Build local reviewer packets from pinned identities and sealed development proposals."""
import argparse
import csv
from pathlib import Path

from ..wire import digest, encode, read_json, require
from .components import hotpot_context
from .data import file_hash
from .quick_process import atomic_json
from .research_reservations import PANELS, pinned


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
    cases = {}
    for name in ("B07", "B07-001"):
        for sealed in sorted((raw / name).rglob("sealed.json")):
            directory = sealed.parent
            hashes = file_data(sealed)["files"]
            require(all(file_hash(directory / key) == hashes[key] for key in ("inputs.json", "trace.json")), "correction trace binding differs")
            spec, trace = (file_data(directory / filename) for filename in ("inputs.json", "trace.json"))
            demands = {row["id"]: row for row in spec["demands"]}
            for row in trace["rows"]:
                for attempt in row["attempts"]:
                    candidates = attempt.get("candidates", [])
                    packed = attempt.get("packed_records", [])
                    if candidates and packed:
                        key = digest(encode([candidates, packed]))
                        cases[key] = dict(proposal_sha256=key, question=demands[row["id"]]["question"],
                                          proposal=candidates, visible_evidence=packed)
    return [cases[key] for key in sorted(cases)[:12]]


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
    correction = correction_cases(raw)
    atomic_json(out / "correction.json", {"schema": 1, "scope": "blinded sealed proposals", "cases": correction})
    index["correction"] = dict(cases=len(correction), sha256=file_hash(out / "correction.json"), reviewers=0)
    atomic_json(out / "index.json", index)
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "candidates", "raw", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    print({name: item["cases"] for name, item in build(args.data, args.candidates, args.raw, args.out).items()})


if __name__ == "__main__":
    main()
