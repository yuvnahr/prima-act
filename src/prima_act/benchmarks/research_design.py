"""Build unsigned secondary grids and prospective power scenarios without model calls."""
import argparse
from fractions import Fraction
from itertools import product
from math import ceil, sqrt
from pathlib import Path
from random import Random
from statistics import NormalDist, mean, variance

from ..wire import digest, encode, read_json, require
from .data import file_hash
from .pilot import SEEDS, select_units
from .quick_process import atomic_json
from .quick_work import verify_partition
from .secondary import experiment_specs
from .statistics import binomial_upper, power


CARDS = ("B09", "B10", "B11")
DEADLINE = 59_041_512_225


def prospective_grids(development, pilot):
    partition = verify_partition(development, "comparison")
    public = read_json((partition / "development.public.json").read_bytes())
    require(pilot["primary_deadline_ns"] == DEADLINE and pilot["selected_fixed"] == "full100",
            "prospective grid needs the audited Run 2 reference point")
    count = 8
    units = select_units(public, count * len(CARDS), seed=17)
    require(len(units) == count * len(CARDS), "insufficient distinct public development groups")
    settings = dict(primary=dict(deadline_ns=DEADLINE, fixed=pilot["selected_fixed"], rate=pilot["primary_rate"]),
                    reference_rate=pilot["service_rate"], caps=pilot["caps"], seeds=SEEDS)
    grids = {}
    for card, offset in zip(CARDS, range(0, len(units), count), strict=True):
        selected = units[offset:offset + count]
        grid = experiment_specs(card, selected, settings, count, alternate=True)
        cases = []
        for row in grid:
            schedule = [[offer["arrival"], offer["deadline"]] for offer in row["demands"]]
            cases.append(dict(arm=row["arm_name"], seed=row["seed"], settings=row["settings"], worker=row["worker"],
                              schedule_ns=schedule, observation_window_ns=max(deadline for _, deadline in schedule),
                              edit_arrivals_ns=[event["arrival"] for event in row["events"]], caps=row["caps"],
                              public_inputs_sha256=digest(encode(row))))
        grids[card] = dict(cells=cases, offered=sum(len(cell["schedule_ns"]) for cell in cases),
                           group_sha256=[digest(encode(unit["group"])) for unit in selected])
    points = {(cell["settings"]["load_multiple"], cell["settings"]["deadline_multiple"]) for cell in grids["B09"]["cells"]}
    require(points == set(product((0.3, 0.7, 1.2), (0.5, 1, 2))), "incomplete load and deadline grid")
    require({cell["arm"] for cell in grids["B10"]["cells"]} == {f"{number:03b}" for number in range(8)}
            | {"no_graph", "matched_sham", "matched_recheck"}, "incomplete B10 factorial or controls")
    require(any(cell["worker"] == "alternate" for cell in grids["B11"]["cells"]), "missing alternate reader contrast")
    return grids


def simulated_power(discordance, delta, blocks, block_size, correlation, *, draws=500, family=1, seed=17):
    require(0 <= delta <= discordance <= 1 and 0 <= correlation <= 1 and blocks > 1 and block_size > 0
            and draws > 0 and family > 0, "invalid paired power assumptions")
    random = Random(seed)
    critical = NormalDist().inv_cdf(1 - 0.05 / (2 * family))
    loss, win = (discordance - delta) / 2, (discordance + delta) / 2

    def draw():
        u = random.random()
        return -1 if u < loss else 1 if u < loss + win else 0

    positive, degenerate = 0, 0
    for _ in range(draws):
        outcomes = [draw() if random.random() < correlation else sum(draw() for _ in range(block_size)) / block_size
                    for _ in range(blocks)]
        se = sqrt(variance(outcomes) / blocks)
        degenerate += se == 0
        positive += bool(se and mean(outcomes) - critical * se > 0)
    return dict(discordance=discordance, delta=delta, blocks=blocks, block_size=block_size, correlation=correlation,
                multiplicity=family, draws=draws, rejections=positive, degenerate=degenerate, power=positive / draws)


def power_plan(elapsed_seconds, measured_offers):
    require(elapsed_seconds > 0 and measured_offers > 0, "invalid measured runtime for cost forecast")
    block_size = 8
    pairs = (512, 1024, 1744, 3072)
    scenario = [simulated_power(discordance, delta, count // block_size, block_size, correlation, family=family)
                for discordance, delta, count, correlation, family in product(
                    (0.125, 0.2), (0.02, 0.03, 0.05), pairs, (0.0, 0.15), (1, 4))]
    minimum = []
    for count, discordance, correlation, family in product(pairs, (0.125, 0.2), (0.0, 0.15), (1, 4)):
        viable = [row["delta"] for row in scenario if row["blocks"] * block_size == count and row["discordance"] == discordance
                  and row["correlation"] == correlation and row["multiplicity"] == family and row["power"] >= 0.8]
        minimum.append(dict(pairs=count, discordance=discordance, correlation=correlation, multiplicity=family,
                            smallest_tested_detectable_effect=min(viable) if viable else None))
    overlap = []
    for eligible, loss in product(("0", "0.01", "0.03", "0.05", "0.10", "0.25"), ("0", "0.01", "0.02")):
        e, harm = Fraction(eligible), Fraction(loss)
        needed = (Fraction("0.03") + harm) / e if e else None
        overlap.append(dict(opportunity=float(e), spillover_loss=float(harm), upper_gain=float(e - harm),
                            conditional_rescue_needed=float(needed) if needed is not None else None,
                            attainable=needed is not None and needed <= 1))
    return dict(status="unsigned estimation design", trials=scenario, minimum_tested_effects=minimum,
                historical_discordance=dict(run2_pairs=8, discordant=1, scope="descriptive"),
                calibration=dict(historical_harms=0, historical_groups=4, upper95=binomial_upper(0, 4),
                                 required_groups=512, target_upper=0.01),
                illustration=power(0.2, 1737), opportunity_sensitivity=overlap,
                wall_hours=[dict(pairs=n, arms=2, relative_throughput=ratio,
                                 hours=ceil(2 * n * elapsed_seconds / (measured_offers * ratio) / 36) / 100)
                            for n, ratio in product(pairs, (0.5, 1.0, 2.0))],
                scope="Scenario assumptions and measured job wall time per matched arm-offer; throughput ratios are hypothetical")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", type=Path, required=True)
    parser.add_argument("--pilot", type=Path, required=True)
    parser.add_argument("--matched-execution", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    grids = prospective_grids(args.development, read_json(args.pilot.read_bytes()))
    measured = read_json(args.matched_execution.read_bytes())
    require(measured["phase"] == "matched" and measured["exit_code"] == 0, "matched runtime receipt incomplete")
    args.out.mkdir(parents=True, exist_ok=True)
    atomic_json(args.out / "secondary-grids.json", dict(schema=1, status="unsigned prospective grids", base_deadline_ns=DEADLINE,
                                                      pilot_sha256=file_hash(args.pilot), grids=grids))
    atomic_json(args.out / "power.json", power_plan(measured["elapsed_ns"] / 10**9, 12))
    print({card: {"cells": len(grid["cells"]), "offered": grid["offered"]} for card, grid in grids.items()})


if __name__ == "__main__":
    main()
