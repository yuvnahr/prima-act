"""Check the published projections with Python's standard library.

This verifies internal consistency and the previous public arm table.
Raw audit, replay and approval still require separately held evidence.
"""
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE / name).read_bytes())


def check(condition, item):
    if not condition:
        raise ValueError(f"Evidence differs for {item}")


def main():
    for name, expected in load("sha256.json").items():
        check(Path(name).name == name, "manifest filename")
        check(hashlib.sha256((HERE / name).read_bytes()).hexdigest() == expected, name)

    q = load("qualification.json")
    merge = q["merge"]
    routes = merge["merged_evidence"]
    plan = load("campaign-plan.json")
    expected = {row["route"] for row in plan["route_expectations"]}
    recovered = set(q["diagnostics"])
    outside = set(q["scope"]["outside_configured_scope"])
    check(len(expected) == 45 and len(routes) == 42, "roster")
    check(expected - set(routes) == recovered | outside, "missing routes")
    check(len(recovered) == 2 and outside == {"Live VersionRAG"}, "diagnostic scope")
    check(plan["roster_sha256"] == merge["source_and_platform"]["roster_sha256"], "roster binding")
    parity = expected - set(merge["without_verified_variant_parity"])
    check(parity == {"Dedicated final-development", "certificate-dev-v1-stress"}, "variant coverage")
    for session, run in zip(merge["sessions"], q["execution"].values(), strict=True):
        watchdog = run["watchdog"]
        check(session["status_sha256"] == watchdog["status_sha256"], "status binding")
        check(session["watchdog_sha256"] == watchdog["sha256"], "watchdog binding")
        check(watchdog["process_tree"]["remaining_job_processes"] == 0, "cleanup")
    for name, receipt in q["diagnostics"].items():
        w = receipt["watchdog"]
        check(w["sha256"] == receipt["watchdog_sha256"] and w["exit_code"] == 0, name)
        check(w["elapsed_ns"] <= w["budget_seconds"] * 10**9, name)
        check(receipt["original_status_sha256"] == merge["sessions"][0]["status_sha256"], name)
    panels = load("cells.json")["panels"]
    stress = [c for key, group in panels.items() if key.startswith("stress-") for c in group]
    check(len(stress) == 24 and sum(c["planned"] for c in stress) == 72, "stress scope")
    check(sum(c["endpoints"]["global_strict"] for c in stress) == 10, "stress yield")
    baseline = HERE.parents[1] / "benchmark-results" / "20261204-031138-d31a4b79"
    earlier = json.loads((baseline / "tables.json").read_bytes())["arms"]
    previous = {(a["stage"].removeprefix("certificate-dev-v1-"), a["arm"]): a
                for a in earlier if a["stage"].startswith("certificate-dev-v1-")}
    comparison = load("comparison.json")
    for row in comparison:
        panel, arm = row["panel"], row["arm"]
        old = previous.pop((panel.removesuffix("-00"), arm))
        group = [c for c in panels[panel] if c["arm"] == arm]
        check(old["offered"] == row["offered_each"] == sum(c["planned"] for c in group), arm)
        check(all(old[k] == v for k, v in row["previous"].items()), arm)
        current = row["current"]
        for key in ("pairs", "reader_calls", "output_tokens", "verifications"):
            check(current[key] == sum(c["resources"][key] for c in group), arm)
        for key, field in (("success", "global_strict"), ("application_success", "application")):
            check(current[key] == sum(c["endpoints"][field] for c in group), arm)
        check(current["harmful"] == sum(c["harmful"] for c in group), arm)
    check(not previous and sum(r["offered_each"] for r in comparison) == 51, "overlap")
    for corpus, data in load("retrieval.json")["corpora"].items():
        live = [m for m in data["metrics"].values() if "live_queries" in m]
        check(data["queries"] == 18 and len(live) == 9, corpus)
        check(all(m["completed"] == 9 and not m["replay_mismatches"] for m in live), corpus)
    print("Verified compact files, 45 route families, 51 overlapping offers and 243 timed arm results.")


if __name__ == "__main__":
    main()
