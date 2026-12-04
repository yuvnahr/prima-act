"""Verify the portable overnight bundle and, when authorized, its local raw seals."""
import argparse
from collections import Counter
import json
from pathlib import Path

from ..wire import read_json, require
from .cells import CELL_MEMBERS
from .data import file_hash
from .quick_results import load, verify


RUN = "20261204-031138-d31a4b79"
PORTABLE_CENSUS = dict(offers=101, trace_count=79, pairs=57, incomplete_pairs=6, deadlines=52,
                       verifier_rejections=15, authority_refusals=2, publications=32, strict=26, application=31)
RAW_CENSUS = dict(seals=100, pilot_seals=21, members=300)


def portable(bundle):
    meta = verify(bundle)
    require(meta["run_id"] == RUN, "historical evidence is from a different run")
    offers, pairs = (load(bundle / name) for name in ("offers.json", "pairs.json"))
    scores = [offer["score"] for offer in offers]
    outcomes = Counter(score["outcome"] for score in scores)
    observed = dict(offers=len(offers), trace_count=len({row["audited_trace"] for row in offers}), pairs=len(pairs),
                    incomplete_pairs=sum(row["base"] is None or row["candidate"] is None for row in pairs),
                    deadlines=outcomes["deadline"], verifier_rejections=outcomes["verification_rejected"],
                    authority_refusals=outcomes["authority_refused"], publications=sum(row["published"] for row in scores),
                    strict=sum(row["success"] for row in scores), application=sum(row["application_success"] for row in scores))
    require(observed == PORTABLE_CENSUS, f"historical offer census differs: {observed}")
    require({row["audited_trace"] for row in offers} == set(load(bundle / "raw-inventory.json")["cell_traces"]),
            "portable raw trace projection differs")
    return dict(run=RUN, manifest_sha256=file_hash(bundle / "manifest.json"), census=observed, outcomes=dict(outcomes))


def raw_seals(raw, bundle):
    summary = load(raw / "summary.json")
    require(raw.name == RUN and summary["run_id"] == RUN
            and file_hash(raw / "summary.json") == load(bundle / "raw-inventory.json")["summary_sha256"]
            and file_hash(raw / "plan.json") == load(bundle / "run.json")["plan_sha256"],
            "raw historical envelope differs from the tracked summary and plan")
    observed = dict(seals=0, pilot_seals=0, members=0)
    traces = set()
    for path in sorted(raw.rglob("sealed.json")):
        require(path.resolve().is_relative_to(raw.resolve()) and not path.is_symlink(), "invalid raw seal path")
        seal = read_json(path.read_bytes())
        hashes = seal["files"]
        require(seal["status"] == "complete/audited" and hashes.keys() == set(CELL_MEMBERS)
                and hashes["inputs.json"] == seal["inputs_sha256"], f"invalid cell envelope: {path.relative_to(raw)}")
        for name, expected in hashes.items():
            member = path.with_name(name)
            require(not member.is_symlink() and file_hash(member) == expected,
                    f"invalid sealed member: {member.relative_to(raw)}")
        traces.add(hashes["trace.json"])
        observed["seals"] += 1
        observed["pilot_seals"] += path.relative_to(raw).parts[0] == "B02"
        observed["members"] += len(hashes)
    require(observed == RAW_CENSUS and set(load(bundle / "raw-inventory.json")["cell_traces"]) <= traces,
            f"historical raw seal census or projection differs: {observed}")
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=Path("benchmark-results") / RUN)
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    result = portable(args.bundle)
    if args.raw:
        result["raw"] = raw_seals(args.raw, args.bundle)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
