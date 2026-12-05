"""Synthetic paired simulation of the guarded primary decision and the historical detection illustration."""

import argparse
from collections import Counter
from math import ceil, log, sqrt
from random import Random
from statistics import NormalDist, mean, variance

from ..wire import encode, require
from .statistics import binomial_upper, paired_primary


EFFICIENCY = dict(measure="reader_cuda_stream_ns", yield_margin=-0.01, ratio_ceiling=0.85)


def sampled_pairs(rng, groups, block_size, discordance, effect, correlation):
    loss, win = (discordance - effect) / 2, (discordance + effect) / 2

    def draw():
        u = rng.random()
        if u < loss:
            return True, False
        if u < loss + win:
            return False, True
        return (True, True) if u < discordance + (1 - discordance) / 2 else (False, False)

    for _ in range(groups):
        shared = draw() if correlation and rng.random() < correlation else None
        yield [shared if shared is not None else draw() for _ in range(block_size)]


def detection_reference(*, draws, seed, effect, correlation, groups=218, block_size=8, discordance=0.2):
    rng = Random(seed)
    z = NormalDist().inv_cdf(0.975)
    counts = Counter()
    for _ in range(draws):
        values = [sum(int(b) - int(a) for a, b in group) / block_size
                  for group in sampled_pairs(rng, groups, block_size, discordance, effect, correlation)]
        estimate = mean(values)
        radius = z * sqrt(variance(values) / groups)
        detect = bool(radius and estimate - radius > 0)
        counts.update(detect=detect, joint=detect and estimate >= 0.03,
                      coverage=bool(radius and estimate - radius <= effect <= estimate + radius))
    return {key: binomial_mc(value, draws) for key, value in counts.items()}


def binomial_mc(events, draws):
    proportion = events / draws
    return dict(events=events, draws=draws, fraction=proportion, mc_standard_error=sqrt(proportion * (1 - proportion) / draws))


def full_rule(*, groups, block_size, discordance, effect, correlation, cost_ratio, harm, missing, draws, bootstrap, seed):
    require(groups > 2 and block_size >= 2 and draws > 0 and bootstrap > 0 and abs(effect) <= discordance <= 1
            and all(0 <= p <= 1 for p in (correlation, harm, missing)) and cost_ratio > 0, "invalid simulation assumptions")
    rng = Random(seed)
    counts = Counter()
    for trial in range(draws):
        cells = []
        omitted = False
        for index, group in enumerate(sampled_pairs(rng, groups, block_size, discordance, effect, correlation)):
            arms = {"B": [], "C": []}
            for i, (before, after) in enumerate(group):
                if missing and rng.random() < missing:
                    omitted = True
                    continue
                baseline = rng.randint(10_000, 100_000)
                for arm, good in (("B", before), ("C", after)):
                    unsafe = arm == "C" and not good and harm > 0 and rng.random() < harm
                    published = good or unsafe
                    lineage = f"{index}:{i}"
                    price = baseline if arm == "B" else round(baseline * cost_ratio * rng.uniform(0.8, 1.2))
                    arms[arm].append(dict(id=lineage, group=lineage, stratum="even" if i % 2 == 0 else "odd",
                                          success=good, published=published, fresh=True if published else None,
                                          timely=True if published else None, correct=False if unsafe else good if published else None,
                                          reader_cuda_stream_ns=price))
            for arm, rows in arms.items():
                cells.append(dict(block=str(index), seed=17, arm=arm, rows=rows))
        if not {row["stratum"] for cell in cells for row in cell["rows"]} == {"even", "odd"}:
            counts.update(missing=omitted, undefined=1)
            continue
        result = paired_primary(cells, draws=bootstrap, seed=seed + trial, claim_resolution=not omitted,
                                mixture={"even": 0.5, "odd": 0.5}, efficiency=EFFICIENCY,
                                decision_support={"minimum_independent_blocks": groups})
        interval = result["contrast"]["ci95"]
        counts.update(gain=result["useful_gain"], efficiency=result["efficiency"]["supported"],
                      coverage=bool(interval and interval[0] <= effect <= interval[1]), missing=omitted,
                      undefined=interval is None, harm=bool(result["semantic_harm"]))
    return {key: binomial_mc(counts[key], draws) for key in ("gain", "efficiency", "coverage", "missing", "undefined", "harm")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draws", type=int, default=32)
    parser.add_argument("--bootstrap", type=int, default=199)
    parser.add_argument("--illustrative-draws", type=int, default=500)
    parser.add_argument("--blocks", type=int, default=32)
    parser.add_argument("--seed", type=int, default=17)
    args = parser.parse_args()
    design = dict(groups=args.blocks, block_size=8, discordance=0.2, seed=args.seed, draws=args.draws, bootstrap=args.bootstrap)
    scenarios = [dict(effect=effect, correlation=correlation, harm=harm, missing=missing, cost_ratio=ratio,
                      outcomes=full_rule(**design, effect=effect, correlation=correlation, cost_ratio=ratio, harm=harm, missing=missing))
                 for effect, correlation, ratio, harm, missing in ((0, 0, 1, 0, 0), (0.03, 0, 0.8, 0, 0),
                 (0.05, 0.15, 0.8, 0, 0), (0.05, 0.15, 0.8, 0.01, 0.02), (-0.02, 0.15, 0.8, 0, 0))]
    historical = [dict(effect=effect, correlation=correlation,
                       outcomes=detection_reference(draws=args.illustrative_draws, seed=args.seed, effect=effect, correlation=correlation))
                  for effect in (0, 0.03, 0.05, -0.02) for correlation in (0, 0.15)]
    print(encode(dict(schema=1, scope="synthetic planning only", full_rule_design=design, full_rule=scenarios,
                      historical_reference=historical, historical_offered_pairs=1744,
                      calibration=dict(zero_in_four=binomial_upper(0, 4), zero_in_512=binomial_upper(0, 512),
                                       independent_zero_event_groups_for_one_percent=ceil(log(0.05) / log(0.99))))).decode())


if __name__ == "__main__":
    main()
