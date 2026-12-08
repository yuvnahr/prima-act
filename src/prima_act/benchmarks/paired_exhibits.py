"""Produce a redacted paired-study manuscript package from independently replayed numbers."""
import argparse
from collections import Counter
import csv
from pathlib import Path

from ..wire import digest, encode, read_json, require
from .data import file_hash, write_json
from .paired_design import NINE_ARMS, contrast_registration
from .plots import save_svg
from .research_assurance import PIN, verify_claim_approval


def projection(report, rows):
    require(report["analysis"] == "cluster-estimation-v4" and report["execution"]["scoring_closed"] is True
            and report["execution"]["status"] in {"complete", "interrupted"}
            and report["offered_rows_sha256"] == digest(encode(rows)), "paired publication requires the closed audited offer table")
    totals = {name: Counter() for name in NINE_ARMS}
    for row in rows:
        require(row["arm"] in totals, "unknown input arm in the publication projection")
        count = totals[row["arm"]]
        count["scheduled"] += 1
        if row["observation_status"] == "audited":
            count.update(audited=1, strict=int(row["strict"] == 1), unknown=int(row["strict"] is None),
                         operational=int(row["operational"]), harm=int(row["semantic_harm"] is True),
                         harm_unknown=int(row["semantic_harm"] is None), reader_hits=row["reader_hits"],
                         retrieval_hits=row["retrieval_hits"], stale_attempts=row["stale_attempts"],
                         pairs=row["used"].get("pairs", 0), reader_calls=row["used"].get("reader_calls", 0))
    contrasts = report["independent_reference"]["contrasts"]
    require([[row["candidate"], row["reference"]] for row in contrasts] == contrast_registration(),
            "paired publication requires the exact oriented contrast roster")
    contrasts = [{key: row[key] for key in ("candidate", "reference", "wins", "losses", "ties", "unknown", "offered", "bounds")}
                 for row in contrasts]
    for row, estimate in zip(contrasts, report["estimates"], strict=True):
        interval = estimate["bootstrap"]
        row["nominal_mixture_ci95"] = interval.get("ci95") if interval else None
    columns = ("scheduled", "audited", "strict", "unknown", "operational", "harm", "harm_unknown", "reader_hits",
               "retrieval_hits", "stale_attempts", "pairs", "reader_calls")
    arms = [dict(arm=name, **{field: value[field] if field in {"scheduled", "audited"} or value["audited"] else None
                              for field in columns}, missing=value["scheduled"] - value["audited"])
            for name, value in totals.items()]
    return dict(schema=1, analysis=report["analysis"], source_sha256=digest(encode(report)), coverage=report["execution"]["status"],
                contrasts=contrasts, interaction=report["independent_reference"]["interaction"], arms=arms)


def figure(out, contrasts):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    with plt.rc_context({"svg.hashsalt": "prima-paired-estimation-v1", "font.family": "DejaVu Sans"}):
        fig, ax = plt.subplots(figsize=(9, 6), layout="constrained")
        for index, row in enumerate(contrasts):
            lo, hi = row["bounds"]["mixture"]
            primary = row["candidate"] == "fixed32-independent" and row["reference"] in {"fixed32-restart", "fixed32-reader"}
            ax.plot([100 * lo, 100 * hi], [index, index], "o-", linewidth=1.4, markersize=3,
                    color="#007178" if primary else "#5f7185")
        ax.axvline(0, color="#333333", linewidth=0.8)
        ax.set(yticks=range(len(contrasts)), yticklabels=[f"{row['candidate']} − {row['reference']}" for row in contrasts],
               xlabel="Attainable strict-delivery effect under the registered mixture (percentage points)")
        ax.invert_yaxis()
        try:
            save_svg(fig, out, {"Date": None, "Title": "Paired delivery bounds"})
        finally:
            plt.close(fig)


def render(out, values):
    out.mkdir(parents=True)
    write_json(out / "estimates.json", values)
    with (out / "arms.csv").open("x", encoding="utf-8", newline="") as stream:
        sheet = csv.DictWriter(stream, fieldnames=values["arms"][0].keys())
        sheet.writeheader()
        sheet.writerows(values["arms"])
    figure(out / "contrasts.svg", values["contrasts"])
    rows = ["# Crossed strict-reuse estimation", "", f"Execution provenance is {values['coverage']}.", "",
            "| Candidate minus reference | Scheduled | Observed | Mixture bounds (pp) |",
            "| --- | ---: | ---: | --- |"]
    order = [values["contrasts"][0], next(row for row in values["contrasts"] if
             (row["candidate"], row["reference"]) == ("fixed32-independent", "fixed32-reader"))]
    for row in order + [item for item in values["contrasts"] if item not in order]:
        lo, hi = row["bounds"]["mixture"]
        rows.append(f"| {row['candidate']} minus {row['reference']} | {row['offered']} | {row['offered'] - row['unknown']} | "
                    f"[{100 * lo:.2f}, {100 * hi:.2f}] |")
    rows += ["", "| Claim or proof needed | Evidence required | Observed evidence | Remaining gap |",
             "| --- | --- | --- | --- |",
             "| Strict delivery | All scheduled offers and independently supported timely delivery | Paired estimates and bounds above | Retain unresolved and missing cases in the bound |",
             "| Increment over reader caching | Matched independent versus reader-only comparison | Second row above and arm resource totals | Assess whether the residual work changes latency and delivery |",
             "| Practical transfer | Independently adjudicated natural cohorts and matched external methods | Unavailable in this paired-study export | Transfer and natural prevalence require their own audited panels |",
             "| Operating surfaces and cloud charges | Audited per-condition timing and provider billing evidence | Unavailable in this paired-study export | Preserve the independently approved operating and cost panels |",
             "", "Private source histories, outcomes per offer, custody records and system logs remain in the restricted archive. Each compact estimate resolves to the audited report hash in `estimates.json`."]
    (out / "report.md").write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    write_json(out / "manifest.json", dict(schema=1, kind="paired-compact-exhibits", source_sha256=values["source_sha256"],
                                           files={path.name: file_hash(path) for path in sorted(out.iterdir())}))


def verify_release_replay(receipt, report_sha256):
    require(receipt["status"] == "paired-reproduction-verified" and receipt["report_sha256"] == report_sha256,
            "independent replay does not reproduce the publication report")
    pins = [receipt.get(name) for name in ("archive_sha256", "origin_host_sha256", "replay_host_sha256")]
    require(all(type(pin) is str and PIN.fullmatch(pin) for pin in pins)
            and receipt.get("distinct_host") is True and pins[1] != pins[2],
            "release requires an independently reproduced report from a distinct authorized host")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("report", "offers", "independent-receipt", "publication-approval", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--independent-receipt-sha256", required=True)
    parser.add_argument("--publication-approval-sha256", required=True)
    args = parser.parse_args()
    raw_receipt, raw_report = args.independent_receipt.read_bytes(), args.report.read_bytes()
    require(digest(raw_receipt) == args.independent_receipt_sha256, "independent replay receipt differs from its trusted digest")
    receipt = read_json(raw_receipt)
    verify_release_replay(receipt, digest(raw_report))
    values = projection(read_json(raw_report), read_json(args.offers.read_bytes()))
    verify_claim_approval(args.publication_approval, args.publication_approval_sha256,
                          dict(kind="paired-compact-publication", projection_sha256=digest(encode(values)),
                               replay_receipt_sha256=args.independent_receipt_sha256))
    render(args.out, values)


if __name__ == "__main__":
    main()
