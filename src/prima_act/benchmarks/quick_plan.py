"""Outcome-blind admission and comparable elapsed-time forecasts."""
from dataclasses import asdict, dataclass, replace
from math import isfinite

from .certificate import PANEL


SEED = 17
SHORT_LIMIT = 900
V2 = "development-v2"
V2_POLICY = dict(generation="lazy", efficient=True, min_reader_ns=0, strict_reuse=False, early_exit=True,
                 journal_reader=True)
V2_MANDATORY = ("B00", "B01", "B03", "Development", "Model", "B02", f"{PANEL}-core", f"{PANEL}-refresh")
V2_STRESS_LEVELS = ((0, 1, .3), (1, 1, .7), (4, 1, .7), (8, 1, .7), (8, .5, 1.2), (8, 2, 1.2))
V2_STRESS_OFFERS = 3
V2_STRESS_ARMS = 4


@dataclass(frozen=True)
class Stage:
    id: str
    dependencies: tuple[str, ...]
    full_size: int
    unit_size: int
    paid_calls: int
    setup_seconds: int
    full_seconds: int
    unit: str


# Provisional whole-workload estimates are superseded only by audited full timings.
# Sample forecasts include cold stage setup plus a conservative cost per paid offer.
MODEL = ("Model",)
WIKI = ("Model", "Development")
STAGES = (
    Stage("B00", ("Git", "Compiler", "Controller"), 1, 1, 0, 0, 480, "clean export and fixture gate"),
    Stage("B01", ("B00",), 1, 1, 0, 0, 0, "independent scoring in the same export"),
    Stage("B03", ("Controller",), 2048, 128, 0, 35, 25, "stress offers plus 270 races and nine controls"),
    Stage("B02", WIKI, 128, 1, 21, 75, 10800, "lineages across six policies and three warm repeats"),
    Stage("Calibration", WIKI, 512, 4, 4, 65, 5400, "development diagnostic lineages"),
    Stage("B04-scifact", MODEL + ("SciFact",), 300, 4, 12, 110, 7200, "native corpus and matched queries"),
    Stage("B04-nfcorpus", MODEL + ("NFCorpus",), 323, 4, 12, 140, 7200, "native corpus and matched queries"),
    Stage("B04-fiqa", MODEL + ("FiQA",), 648, 4, 12, 550, 7200, "native corpus and matched queries"),
    Stage("B05", MODEL + ("HotpotQA",), 200, 1, 6, 180, 14400, "questions across two tracks and three packers"),
    Stage("B05-MuSiQue", MODEL + ("MuSiQue",), 100, 3, 6, 110, 10800, "answerable/insufficient pairs across hop strata"),
    Stage("B06", WIKI, 128, 1, 8, 100, 10800, "controlled lineages, plus independently labeled natural cases"),
    Stage("B07", WIKI, 1024, 4, 8, 90, 118800, "offers per arm in a matched B/C block"),
    Stage("B08a-Software", MODEL + ("VersionQA Software",), 100, 1, 10, 190, 14400, "version questions, static and stream"),
    Stage("B08a-Legal", MODEL + ("VersionQA Legal",), 100, 1, 10, 190, 14400, "version questions, static and stream"),
    Stage("B08b", MODEL + ("LongMemEval",), 200, 3, 24, 170, 10800, "histories, static and stream"),
    Stage("B09", WIKI, 128, 2, 12, 90, 36000, "offers per arm at three loads"),
    Stage("B10", WIKI, 128, 1, 11, 90, 36000, "offers per arm in the complete toggle set"),
    Stage("B11", WIKI, 128, 1, 11, 140, 36000, "offers per arm across portability and stress slices"),
    Stage("B12", MODEL + ("Natural",), 100, 1, 24, 110, 14400, "independently labeled source blocks"),
)


CERT_STAGES = (
    Stage(f"{PANEL}-core", WIKI, 2, 2, 8, 130, 3000, "two natural offers per arm in one complete four-arm block"),
    Stage(f"{PANEL}-gate", WIKI, 5, 5, 6, 160, 1250, "paid forced safe, unsafe, tie, amendment and fresh rerun"),
    Stage(f"{PANEL}-depth", WIKI, 1, 1, 4, 100, 1250, "B and fixed32 matched protection depths"),
    Stage(f"{PANEL}-admission", WIKI, 1, 1, 2, 135, 900, "adaptive always-probe and admission pair"),
    Stage(f"{PANEL}-refresh", WIKI, 1, 1, 3, 100, 900, "forced strict retry and paid full dense refresh pair"),
    Stage(f"{PANEL}-drift", WIKI, 1, 1, 4, 100, 1250, "legacy and canonical B/C without edits"),
    Stage(f"{PANEL}-stress", WIKI, 10, 2, 8, 125, 9600, "whole matched stress units over edit and deadline levels"),
)


V2_STAGES = tuple(
    replace(stage, unit_size=3, paid_calls=63, unit="three-lineage pilot") if stage.id == "B02" else
    replace(stage, full_size=3, unit_size=3, paid_calls=15, full_seconds=2000,
            unit="three distinct open-loop blocks across five arms") if stage.id == f"{PANEL}-core" else
    replace(stage, paid_calls=5, full_seconds=1250, unit="same-block strict restart, reuse, cert100 and full refresh")
    if stage.id == f"{PANEL}-refresh" else
    replace(stage, full_size=len(V2_STRESS_LEVELS) * V2_STRESS_OFFERS, unit_size=V2_STRESS_OFFERS,
            paid_calls=V2_STRESS_ARMS * V2_STRESS_OFFERS) if stage.id == f"{PANEL}-stress" else stage
    for stage in STAGES + CERT_STAGES
) + (Stage(f"{PANEL}-policies", WIKI, 1, 1, 4, 75, 1250, "eager, one-only, lazy and targeted readers"),
     Stage(f"{PANEL}-corpus", WIKI, 2, 2, 4, 75, 1250, "genuine distractor corpus-size sensitivity"))


def forecast(stage, prior, seconds_per_offer=None, retrieval_seconds=None, verification_seconds=None):
    measured = prior.get(stage.id)
    known = type(measured) in (int, float) and isfinite(measured) and measured >= 0
    full = max(stage.full_seconds, measured) if known else stage.full_seconds
    short = full < SHORT_LIMIT
    full_coverage = short or stage.full_size == stage.unit_size
    if full_coverage:
        selected, estimate = stage.full_size, full
    else:
        selected = stage.unit_size
        if stage.id.startswith("B04-") or stage.id == "Calibration":
            measured_rate = retrieval_seconds
        elif stage.id == "B06":
            measured_rate = verification_seconds
        else:
            measured_rate = seconds_per_offer
        rate = max(2, (measured_rate or 12) * 1.35)
        estimate = stage.setup_seconds + stage.paid_calls * rate
    return dict(asdict(stage), full_seconds=full, projected_seconds=estimate, selected_size=selected,
                timing_source="comparable audited full run" if known else "provisional whole-workload estimate",
                sample_timing=("measured callback with margin" if seconds_per_offer else "provisional per-offer estimate"),
                coverage="full" if full_coverage else "sampled", short=short,
                reason=("whole workload below 900 seconds" if short else
                        "indivisible benchmark" if full_coverage else "representative matched unit"))


def trace_window_seconds(row, deadline, reference_rate, *, v2_stress_index=None):
    count = row["selected_size"]
    rate = 0.7 * reference_rate
    if row["id"] == "B07":
        return 2 * (deadline + max(0, count - 1) / rate)
    if row["id"] == "B09":
        return sum(2 * (deadline + count / (multiple * reference_rate)) for multiple in (0.3, 0.7, 1.2))
    if row["id"] in {"B10", "B11"}:
        return row["paid_calls"] / row["unit_size"] * (deadline + count / rate)
    if row["id"].startswith(PANEL + "-"):
        unit = row["id"].removeprefix(PANEL + "-")
        if unit in {"gate", "drift", "depth", "refresh"}:
            return 0
        if unit == "stress" and v2_stress_index is not None:
            _, deadline_multiple, load = V2_STRESS_LEVELS[v2_stress_index]
            return V2_STRESS_ARMS * (deadline * deadline_multiple + (V2_STRESS_OFFERS - 1) / (load * reference_rate))
        return row["paid_calls"] * (deadline + (1 / rate if unit in {"core", "stress"} else 0)) / (
            2 if unit in {"core", "stress"} else 1)
    return 0


def allocation(row):
    if not row["projected_seconds"]:
        return 0
    return max(1, row["projected_seconds"] * 1.20)


def choose(rows, seconds, *, blocked=()):
    """Protect feasible short workloads before selecting one unit per long family."""
    eligible = [row for row in rows if row["id"] not in blocked]
    short = [row for row in eligible if row["short"]]
    long = [row for row in eligible if not row["short"]]
    conflict = sum(allocation(row) for row in short) > seconds
    admitted, omitted = [], []
    for row in short + long:
        charge = allocation(row)
        if charge <= seconds and not (conflict and not row["short"]):
            admitted.append(row["id"])
            seconds -= charge
        else:
            omitted.append(row["id"])
    return dict(admitted=admitted, omitted=omitted, short_conflict=conflict, seconds_remaining=seconds)


def compatible_timings(summaries, fingerprint):
    estimates = {}
    for summary in summaries:
        prior = summary.get("fingerprint")
        for row in summary.get("timings", ()):
            comparable = prior == fingerprint
            if not comparable and row["id"] in {"B00", "B01", "B03"} and isinstance(prior, dict) and isinstance(fingerprint, dict):
                comparable = all(prior.get(key) == fingerprint.get(key) for key in ("host", "code", "working_source_sha256"))
            if not comparable:
                continue
            elapsed = row.get("elapsed_seconds")
            if (row.get("status") == "complete/audited" and row.get("coverage") == "full"
                    and not row["id"].startswith(PANEL) and type(elapsed) in (int, float)
                    and isfinite(elapsed) and elapsed > 0):
                estimates[row["id"]] = max(estimates.get(row["id"], 0), elapsed)
    return estimates
