"""Regenerate descriptive operating exhibits from the released observations."""

import argparse
from pathlib import Path
from xml.etree import ElementTree

from prima_act.benchmarks.data import write_json
from prima_act.wire import digest, encode, read_json, require

from final_evidence import csv_bytes


OBSERVATIONS = "operating-observations.json"
DATA = "operating-observations.csv"
FIGURE = "operating-exhibits.svg"
MEMBERS = {OBSERVATIONS, DATA, FIGURE}
CHECKS = "benchmark-readiness/20261204-acquisition/checks.json"
PROSPECTIVE = "benchmark-readiness/20261204-prospective/"
SUPPORT_STAGES = ("corpus", "dense", "candidates", "top_ten", "atomized", "packed")


def observations(project, release):
    sources = {
        "bounded development": ("repository", CHECKS),
        "unsigned schedule": ("repository", PROSPECTIVE + "secondary-grids.json"),
        "opportunity scenarios": ("repository", PROSPECTIVE + "power.json"),
        "packing": ("release", "packing-observations.json"),
        "independent reuse": ("release", "development/observations.json"),
    }
    roots = {"repository": project, "release": release}
    raw = {name: (roots[base] / path).read_bytes() for name, (base, path) in sources.items()}
    inputs = {name: read_json(value) for name, value in raw.items()}
    historical = inputs["bounded development"]
    rows = []
    loads = set()
    for cell in historical["secondary"]["cards"]["B09"]["cells"]:
        load = cell["load"]
        require(cell["audited"] is True and len(cell["rows"]) == load["offered"] > 0
                and all(type(row["success"]) is bool for row in cell["rows"])
                and load["successes"] == sum(row["success"] for row in cell["rows"])
                and load["strict_delivery_fraction"] == load["successes"] / load["offered"],
                "operating cell differs from its audited offers")
        factor = cell["settings"]["load_multiple"], cell["settings"]["deadline_multiple"]
        loads.add(factor)
        rows.append(dict(endpoint="open_loop", status="observed", source="bounded development", source_id=cell["seal_sha256"],
            arm=cell["arm"], session=cell["session"], load_multiple=factor[0], deadline_multiple=factor[1],
            offered=load["offered"], strict=load["successes"], offered_edits=load["offered_edits"],
            accepted_edits=load["accepted_edits"], deadline_misses=load["misses"],
            observation_ns=load["observation_window_ns"], queue_p95_ns=load["queue_p95_ns"]))
    plan = inputs["unsigned schedule"]["grids"]["B09"]["cells"]
    future = {(cell["settings"]["load_multiple"], cell["settings"]["deadline_multiple"]) for cell in plan}
    rows.extend(dict(endpoint="open_loop", status="unsigned template only", source="unsigned schedule",
                     load_multiple=load, deadline_multiple=deadline) for load, deadline in sorted(future - loads))
    for cell in historical["extensions"]["completed"]["stress"]["cells"]:
        rows.append(dict(endpoint="edit_stress", status="observed", source="bounded development", source_id=cell["seal_sha256"],
            arm=cell["arm"], offered=cell["planned"], strict=cell["endpoints"]["global_strict"],
            published=cell["publications"], semantic_harm=cell["harmful"], scheduled_edits=cell["scheduled_edits"],
            accepted_edits=cell["accepted_edits"], observation_ns=cell["observation_ns"]))
    for arm in inputs["packing"]["arms"]:
        for offer in arm["offers"]:
            if not offer["answerable"]:
                continue
            support = offer["support_paragraphs"]
            for i, absent in enumerate(offer["missing_support_by_stage"], 1):
                for stage in SUPPORT_STAGES:
                    missing = absent.get(stage)
                    require(missing is None or type(missing) is int and 0 <= missing <= support, "support retention differs from its denominator")
                    rows.append(dict(endpoint="support", status="observed" if missing is not None else "unavailable",
                        source="packing", source_id=offer["trace_sha256"], arm=arm["arm"], stage=stage,
                        attempt=i, offered=support, retained=None if missing is None else support - missing))
    measured = inputs["independent reuse"]["observations"]
    restart = {row["block"]: row for row in measured if row["arm"] == "restart"}
    for candidate in measured:
        if candidate["arm"] == "restart":
            continue
        reference = restart[candidate["block"]]
        complete = candidate["status"] == reference["status"] == "complete/audited"
        cost = candidate["reader_cuda_ns"], reference["reader_cuda_ns"]
        rows.append(dict(endpoint="work", status="observed" if complete else "unavailable", source="independent reuse",
            arm=candidate["arm"], controlled_history=candidate["block"], offered=1,
            source_id=candidate.get("trace_sha256"), reference_sha256=reference.get("trace_sha256"),
            reader_cuda_ns_saved=cost[1] - cost[0] if complete and None not in cost else None,
            reranker_pairs_saved=reference["pairs"] - candidate["pairs"] if complete else None))
    for case in inputs["opportunity scenarios"]["opportunity_sensitivity"]:
        rows.append(dict(endpoint="opportunity", status="scenario", source="opportunity scenarios", **case))
    return dict(schema=1, scope="descriptive development and separately marked planning scenarios",
                sources={name: {"base": base, "path": path, "sha256": digest(raw[name])}
                         for name, (base, path) in sources.items()}, rows=rows)


def render(path, payload):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    rows = payload["rows"]
    summary = {topic: [row for row in rows if row["endpoint"] == topic]
               for topic in ("open_loop", "edit_stress", "support", "work", "opportunity")}
    with plt.rc_context({"svg.hashsalt": "prima-act-operating-v1", "font.family": "DejaVu Sans", "font.size": 9}):
        fig, panels = plt.subplots(2, 3, figsize=(13.5, 8), layout="constrained")
        fig.suptitle("PRIMA-ACT development operating observations", fontsize=15, fontweight="bold")
        load, availability, stress, support, work, opportunity = panels.flat
        measured = [row for row in summary["open_loop"] if row["status"] == "observed"]
        styles = {"original": "o", "recovery": "^"}
        colors = {"B": "#173b65", "C": "#aa4c22"}
        for arm in colors:
            for session, marker in styles.items():
                group = [row for row in measured if row["arm"] == arm and row["session"] == session]
                if group:
                    load.scatter([row["load_multiple"] for row in group], [100 * row["strict"] / row["offered"] for row in group],
                                 color=colors[arm], marker=marker, facecolors="none" if arm == "B" else colors[arm],
                                 s=75 if arm == "B" else 22, label=f"{arm}, {session}")
        load.set(title="Open-loop delivery at the 1× deadline", xlabel="Load / reference capacity",
                 ylabel="Strict deliveries per offer (%)", ylim=(-4, 104))
        sizes = ", ".join(str(size) for size in sorted({r["offered"] for r in measured}))
        load.text(.04, .94, f"{sizes} offers per arm and load", transform=load.transAxes, va="top")
        load.legend(loc="upper right", fontsize=7, ncols=2, bbox_to_anchor=(1, .83))

        future = [row for row in summary["open_loop"] if row["status"] != "observed"]
        availability.scatter([r["load_multiple"] for r in future], [r["deadline_multiple"] for r in future],
                             color="#7c8188", marker="x", label="Unsigned, no measurement")
        availability.scatter([r["load_multiple"] for r in measured], [r["deadline_multiple"] for r in measured],
                             color="#173b65", label="Observed in both arms")
        availability.set(title="Measured and template conditions", xlabel="Load / reference capacity", ylabel="Deadline / reference")
        availability.legend(loc="best", fontsize=7)

        cells = summary["edit_stress"]
        for i, row in enumerate(cells):
            stress.scatter(i, 100 * row["published"] / row["offered"], color="#173b65", marker="o", s=65)
            stress.scatter(i, 100 * row["semantic_harm"] / row["offered"], color="#aa4c22", marker="x", s=32)
        stress.set(title="Coverage and harm under edit stress", ylabel="Percent of all offers", ylim=(-4, 104),
                   xticks=range(len(cells)), xticklabels=("B opt.", "B reuse", "B cert.", "C opt."))
        edits = ", ".join(str(count) for count in sorted({r["accepted_edits"] for r in cells}))
        n = ", ".join(str(count) for count in sorted({r["offered"] for r in cells}))
        published = sum(r["published"] for r in cells)
        stress.text(.04, .94, f"{edits} accepted edits, {n} offers per arm\n{published} publications in this workload",
                    transform=stress.transAxes, va="top")
        stress.legend(handles=[plt.Line2D([], [], color="#173b65", marker="o", linestyle="none", label="Published"),
                               plt.Line2D([], [], color="#aa4c22", marker="x", linestyle="none", label="Harmful")],
                      loc="upper right", fontsize=7, bbox_to_anchor=(1, .76))

        retained = [row for row in summary["support"] if row["attempt"] == 1]
        for arm in sorted({row["arm"] for row in retained}):
            group = [row for row in retained if row["arm"] == arm]
            support.plot(range(len(group)), [100 * row["retained"] / row["offered"] if row["retained"] is not None else float("nan")
                         for row in group], marker="o", linewidth=1.4, label=arm)
        support.set(title="MuSiQue support retention", ylabel="Required paragraphs retained (%)", ylim=(-5, 105),
                    xticks=range(len(SUPPORT_STAGES)), xticklabels=("Corpus", "Dense", "Candidate", "Top 10", "Atoms", "Packed"))
        support.tick_params(axis="x", labelrotation=20)
        support.text(.04, .92, "One exposed answerable offer\nTwo required paragraphs", transform=support.transAxes, va="top")
        support.legend(loc="lower left", fontsize=7)

        cases = ("unrelated", "separating", "changing")
        for i, arm in enumerate(sorted({row["arm"] for row in summary["work"]})):
            group = {row["controlled_history"]: row for row in summary["work"] if row["arm"] == arm}
            val = [group[key]["reader_cuda_ns_saved"] for key in cases]
            work.bar([j + (i - 1.5) * .19 for j in range(3)], [v / 1e9 if v is not None else float("nan") for v in val],
                     width=.18, label=arm)
        work.axhline(0, color="#555555", linewidth=.7)
        work.set(title="Physical reader work vs restart", ylabel="Reader CUDA seconds saved",
                 xticks=range(3), xticklabels=("Unrelated edit", "Same reader", "Changed answer"))
        work.legend(loc="best", fontsize=7, ncols=2)

        for loss in sorted({row["spillover_loss"] for row in summary["opportunity"]}):
            group = [row for row in summary["opportunity"] if row["spillover_loss"] == loss]
            opportunity.plot([100 * row["opportunity"] for row in group], [100 * row["upper_gain"] for row in group],
                             label=f"{100 * loss:g} pp spillover")
        opportunity.axhline(3, color="#555555", linewidth=.8, linestyle="--", label="Original 3 pp target")
        opportunity.set(title="Opportunity sensitivity scenario", xlabel="Beneficial opportunity share (%)",
                        ylabel="Maximum possible yield gain (pp)")
        opportunity.legend(loc="best", fontsize=7)
        for axis in panels.flat:
            axis.spines[["top", "right"]].set_visible(False)
            axis.grid(axis="y", color="#eceff2", linewidth=.7)
            axis.set_axisbelow(True)
        try:
            metadata = {"Date": None, "Title": "PRIMA-ACT development operating observations",
                        "Description": digest(encode(payload))} if path.suffix == ".svg" else None
            if path.suffix == ".svg":
                from prima_act.benchmarks.plots import save_svg

                save_svg(fig, path, metadata)
            else:
                fig.savefig(path)
        finally:
            plt.close(fig)


def verify(root, project):
    payload = observations(project, root)
    require((root / OBSERVATIONS).read_bytes() == encode(payload)
            and (root / DATA).read_bytes() == csv_bytes(payload["rows"]), "operating exhibit data does not reproduce")
    svg = ElementTree.parse(root / FIGURE)
    require(svg.findtext(".//{http://purl.org/dc/elements/1.1/}description") == digest(encode(payload)),
            "operating figure does not bind its table")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    payload = observations(project, args.release.resolve())
    args.out.mkdir(parents=True, exist_ok=False)
    write_json(args.out / OBSERVATIONS, payload)
    (args.out / DATA).write_bytes(csv_bytes(payload["rows"]))
    render(args.out / FIGURE, payload)
    print(f"Generated {len(payload['rows'])} evidence and scenario rows")


if __name__ == "__main__":
    main()
