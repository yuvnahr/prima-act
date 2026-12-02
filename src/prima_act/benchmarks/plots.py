"""Render paper exhibits from the exact release tables."""
from collections import defaultdict
import os


def render_tables(tables, path):
    os.environ.setdefault("MPLCONFIGDIR", str(path.parent / ".plot-cache"))
    try:
        import matplotlib
    except ImportError as exc:
        raise RuntimeError("install the report extra to render the paper figures: pip install -e .[report]") from exc
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    plt.rcParams.update({"svg.hashsalt": "prima-act-benchmark-v1", "font.family": "DejaVu Sans"})
    names = []

    def save(fig, name):
        filename = f"{name}.svg"
        fig.savefig(path / filename, metadata={"Date": None})
        plt.close(fig)
        names.append(filename)

    if rows := tables.get("load_deadline"):
        fig, ax = plt.subplots(figsize=(7.5, 4.5), layout="constrained")
        series = defaultdict(lambda: defaultdict(list))
        for row in rows:
            series[row["arm"], row["deadline_multiple"]][row["load_multiple"]].append(row)
        for (arm, deadline), groups in sorted(series.items()):
            x = sorted(groups)
            y = [sum(row["goodput"] for row in groups[v]) / len(groups[v]) for v in x]
            ax.plot(x, y, marker="o", linestyle="--" if arm == "B" else "-", label=f"{arm}, deadline {deadline:g}×")
        ax.set(xlabel="Offered load / reference capacity", ylabel="Successful deliveries per second")
        ax.legend(ncols=2)
        save(fig, "load-deadline")
        fig, axes = plt.subplots(2, 2, sharex=True, figsize=(9, 7), layout="constrained")
        for ax, (metric, label) in zip(axes.flat, (("queue_p50_ns", "Queue p50"), ("queue_p95_ns", "Queue p95"),
                                                   ("terminal_p50_ns", "Time to terminal p50"),
                                                   ("terminal_p95_ns", "Time to terminal p95")), strict=True):
            for (arm, deadline), groups in sorted(series.items()):
                x = sorted(groups)
                y = [sum(row[metric] for row in groups[v]) / (len(groups[v]) * 1_000_000) for v in x]
                ax.plot(x, y, marker="o", linestyle="--" if arm == "B" else "-", label=f"{arm}, deadline {deadline:g}×")
            ax.set(ylabel=f"{label} (ms)")
        fig.supxlabel("Offered load / reference capacity")
        fig.suptitle("Mean per-block latency quantiles for all offers")
        axes[0, 0].legend(ncols=2, fontsize="small")
        save(fig, "load-latency")

    if rows := tables.get("retrieval"):
        domains = sorted({row["dataset"] for row in rows})
        fig, axes = plt.subplots(2, len(domains), squeeze=False, figsize=(4.2 * len(domains), 7), layout="constrained")
        show = {"fixed32", "fixed64", "fixed68", "full100", "prefix", "probe68"}
        for column, domain in enumerate(domains):
            values = [row for row in rows if row["dataset"] == domain and row["arm"] in show]
            for y, field, label, scale in ((0, "pairs", "Physical reranker pairs per query", 1),
                                          (1, "p95_live_ns", "Live p95 latency (ms)", 1_000_000)):
                ax = axes[y][column]
                for item in values:
                    if item[field] is not None:
                        ax.scatter(item[field] / scale, item["recall"], label=item["arm"])
                ax.set(title=domain if not y else "", xlabel=label, ylabel="Recall@10")
                if y == 0:
                    ax.legend(fontsize="small", ncols=2)
        save(fig, "retrieval-quality-work")

    if rows := tables.get("evidence"):
        rows = [row for row in rows if row.get("packing", "closure") == "closure"]
        stages = [("required_coordinates", "Required"), ("retrieved_coordinates", "Retrieved")]
        if any("closed_coordinates" in row for row in rows):
            stages += [("unrestricted_coordinates", "Feasible without edges"), ("closed_coordinates", "Closure feasible")]
        stages += [("packed_coordinates", "Packed"), ("cited_coordinates", "Cited")]
        fig, ax = plt.subplots(figsize=(7.5, 4), layout="constrained")
        for name in sorted({row["track"] for row in rows}):
            track = [row for row in rows if row["track"] == name]
            rates = []
            for key, _ in stages:
                resolved = [row for row in track if row.get(key) is not None]
                denominator = sum(row["required_coordinates"] for row in resolved)
                rates.append(100 * sum(row[key] for row in resolved) / denominator if denominator else float("nan"))
            ax.plot([label for _, label in stages], rates, marker="o", label=name)
        ax.set(ylabel="Required coordinates retained (%)", ylim=(0, 105),
               xlabel="Feasibility rates use resolved cases")
        ax.tick_params(axis="x", labelrotation=15)
        ax.legend()
        save(fig, "evidence-survival")
    return names
