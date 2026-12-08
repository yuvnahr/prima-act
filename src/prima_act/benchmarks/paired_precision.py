"""Project precision for the nine-arm estimation design using shared histories."""
import argparse
from collections import defaultdict
from math import isfinite
from pathlib import Path
from random import Random
from statistics import mean

from ..wire import digest, encode, read_json, require
from .data import write_json
from .final_power import monte_carlo
from .paired_design import INTERACTION, NINE_ARMS, contrast_registration, positive
from .pilot import quantile


TERMS = {f"{candidate} minus {base}": ((candidate, 1), (base, -1)) for candidate, base in contrast_registration()}
TERMS["depth by reuse interaction"] = INTERACTION


def probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def project(protocol):
    require(protocol["schema"] == 1 and protocol["kind"] == "crossed-precision-planning" and
            protocol["provenance"] in {"synthetic", "disjoint-development"}, "invalid crossed precision protocol")
    seed, campaigns, draws, sizes = (protocol[key] for key in ("seed", "campaigns", "bootstrap_draws", "group_counts"))
    require(type(seed) is int and type(campaigns) is int and campaigns > 1 and type(draws) is int and draws >= 39
            and sizes and all(type(size) is int and size >= 3 for size in sizes) and sizes == sorted(set(sizes)),
            "invalid simulation seeds, hypothesis counts or resamples")
    strata = protocol["strata"]
    require(strata and all(positive(row["weight"]) and type(row["offers_per_group"]) is int and row["offers_per_group"] > 0
                           for row in strata.values()) and abs(sum(row["weight"] for row in strata.values()) - 1) < 1e-9,
            "invalid prospective precision mixture")
    rng = Random(seed)
    scenarios = protocol["scenarios"]
    require(scenarios and len({s["id"] for s in scenarios}) == len(scenarios), "empty or duplicate precision scenarios")
    report = []
    for scenario in scenarios:
        results = {size: simulate(rng, size, campaigns, draws, strata, scenario) for size in sizes}
        report.append(dict(id=scenario["id"], points=[dict(groups=size, **results[size]) for size in sizes]))
    return dict(schema=1, kind="synthetic-precision-planning", scope=protocol["provenance"],
                protocol_sha256=digest(encode(protocol)), seed=seed, campaigns=campaigns, bootstrap_draws=draws,
                nominal_marginal_coverage=0.95, confidence_method="shared connected-history percentile resampling",
                simultaneous_decision="none registered", projections=report)


def simulate(rng, groups, campaigns, draws, strata, scenario):
    base, sd, opportunity, missing, group_dropout, common = (scenario[key] for key in (
        "baseline", "group_probability_shift", "opportunity", "missing", "group_dropout", "common_control"))
    effects, seconds = scenario["arm_shifts"], scenario["seconds_per_offer"]
    require(all(probability(value) for value in (base, sd, opportunity, missing, group_dropout, common))
            and effects.keys() == seconds.keys() == NINE_ARMS.keys() and all(positive(value) for value in seconds.values())
            and all(type(shift) in (float, int) and isfinite(shift) and 0 <= base - sd + min(shift, 0)
                    <= base + sd + max(shift, 0) <= 1 for shift in effects.values()), "invalid simulated arm assumptions")
    require(all(positive(scenario[key]) for key in ("fixed_seconds", "available_seconds", "hourly_price")),
            "simulate costs only with explicit time and price assumptions")
    truth = {name: opportunity * sum(effects[arm] * sign for arm, sign in terms) for name, terms in TERMS.items()}
    counts = defaultdict(lambda: [0, 0, 0])
    widths, missing_widths = defaultdict(list), defaultdict(list)
    joint_covered = joint_defined = 0
    for _ in range(campaigns):
        history = []
        for _ in range(groups):
            signals = dict.fromkeys(TERMS, (0.0, 0.0))
            shift = sd if rng.random() < 0.5 else -sd
            group_missing = rng.random() < group_dropout
            for stratum in strata.values():
                size = stratum["offers_per_group"]
                weight = stratum["weight"] / size
                for _ in range(size):
                    event, shared_draw = rng.random() < opportunity, rng.random()
                    endpoints = {}
                    for arm in NINE_ARMS:
                        draw = shared_draw if rng.random() < common else rng.random()
                        known = not group_missing and rng.random() >= missing
                        endpoints[arm] = int(draw < base + shift + effects[arm] * event) if known else None
                    for name, terms in TERMS.items():
                        lo, hi = signals[name]
                        for arm, sign in terms:
                            outcome = endpoints[arm]
                            lo += weight * (min(sign, 0) if outcome is None else outcome * sign)
                            hi += weight * (max(sign, 0) if outcome is None else outcome * sign)
                        signals[name] = lo, hi
            history.append(signals)
        valid = [name for name in TERMS if all(abs(row[name][1] - row[name][0]) < 1e-12 for row in history)]
        samples = defaultdict(list)
        for _ in range(draws) if valid else ():
            chosen = rng.choices(history, k=groups)
            for name in valid:
                samples[name].append(mean(row[name][0] for row in chosen))
        joint_hits = 0
        for name in TERMS:
            missing_widths[name].append(mean(row[name][1] - row[name][0] for row in history))
            if name not in valid:
                continue
            lo, hi = quantile(samples[name], 0.025), quantile(samples[name], 0.975)
            hit = lo - 1e-12 <= truth[name] <= hi + 1e-12
            joint_hits += hit
            counts[name][0] += 1
            counts[name][1] += hit
            counts[name][2] += abs(truth[name]) < 1e-12 and not hit
            widths[name].append(hi - lo)
        joint_defined += len(valid) == len(TERMS)
        joint_covered += joint_hits == len(TERMS)
    offers = groups * sum(row["offers_per_group"] for row in strata.values())
    wall = scenario["fixed_seconds"] + offers * sum(seconds.values())
    return dict(offers=offers, arm_offers=offers * len(NINE_ARMS), projected_wall_seconds=wall,
                projected_compute_cost=wall / 3600 * scenario["hourly_price"], fits_time_budget=wall <= scenario["available_seconds"],
                joint_defined=joint_defined, joint_coverage=monte_carlo(joint_covered, joint_defined) if joint_defined else None,
                contrasts={name: dict(expected=truth[name], defined=counts[name][0],
                                      coverage=monte_carlo(counts[name][1], counts[name][0]) if counts[name][0] else None,
                                      null_exclusion_rate=monte_carlo(counts[name][2], counts[name][0])
                                      if counts[name][0] and abs(truth[name]) < 1e-12 else None,
                                      mean_interval_width=mean(widths[name]) if widths[name] else None,
                                      mean_missingness_width=mean(missing_widths[name])) for name in TERMS})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    write_json(args.out, project(read_json(args.protocol.read_bytes())))


if __name__ == "__main__":
    main()
