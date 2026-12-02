"""Predeclared paired cluster inference and decision receipts."""
from collections import Counter, defaultdict
from math import ceil, comb, sqrt
from random import Random

from ..wire import require
from .pilot import quantile


def binomial_upper(events, trials, alpha=0.05):
    require(type(events) is int and type(trials) is int and 0 <= events <= trials and trials > 0
            and 0 < alpha < 1, "invalid binomial sample or confidence")
    if events == trials:
        return 1.0
    if not events:
        return 1 - alpha ** (1 / trials)
    low, high = 0.0, 1.0
    for _ in range(60):
        p = (low + high) / 2
        cdf = sum(comb(trials, k) * p**k * (1 - p)**(trials - k) for k in range(events + 1))
        if cdf > alpha:
            low = p
        else:
            high = p
    return high


def power(discordance, units, effect=0.03, design_effect=1.0):
    require(0 <= discordance <= 1 and units > 0 and 0 < effect < 1 and design_effect >= 1, "invalid power assumptions")
    required = ceil(design_effect * 7.85 * max(0, discordance - effect**2) / effect**2)
    detectable = sqrt(7.85 * discordance / (units / design_effect + 7.85))
    return dict(discordance=discordance, independent_units=units, design_effect=design_effect,
                effect=effect, approximate_required=required, approximate_detectable=detectable, powered=units >= required)


def mcnemar(wins, losses):
    discordant = wins + losses
    if not discordant:
        return 1.0
    numerator = sum(comb(discordant, i) for i in range(min(wins, losses) + 1))
    return min(1, numerator / (2 ** (discordant - 1)))


def bootstrap_cluster(rows, *, draws=10_000, seed=20261201):
    """Rows are matched observations with a positive weight and independent block."""
    require(rows and draws >= 1 and all(row["weight"] > 0 for row in rows), "empty paired sample or invalid weights")
    clusters = defaultdict(lambda: [0.0, 0.0])
    strata = {}
    for row in rows:
        block = row["block"]
        stratum = row.get("block_stratum", "all")
        require(strata.setdefault(block, stratum) == stratum, "block crosses bootstrap strata")
        clusters[block][0] += row["delta"] * row["weight"]
        clusters[block][1] += row["weight"]
    groups = defaultdict(list)
    for block, stratum in sorted(strata.items()):
        groups[stratum].append(clusters[block])
    rng = Random(seed)
    samples = []
    for _ in range(draws):
        weighted_sum = weight = 0.0
        for group in groups.values():
            for _ in group:
                dx, wx = rng.choice(group)
                weighted_sum += dx
                weight += wx
        samples.append(weighted_sum / weight)
    total = sum(delta for delta, _ in clusters.values())
    weight = sum(weight for _, weight in clusters.values())
    leave_one_out = [(total - delta) / (weight - block_weight) for delta, block_weight in clusters.values()
                     if weight > block_weight]
    return dict(point=total / weight, ci95=[quantile(samples, 0.025), quantile(samples, 0.975)],
                lower95=quantile(samples, 0.05), upper95=quantile(samples, 0.95), clusters=len(clusters),
                leave_one_out_range=[min(leave_one_out), max(leave_one_out)] if leave_one_out else None,
                draws=draws, seed=seed)


def paired_primary(cells, *, draws=10_000, seed=20261201, claim_resolution=True):
    indexed, counts, bad = {}, defaultdict(Counter), 0
    for cell in cells:
        arm = cell["arm"]
        for row in cell["rows"]:
            key = cell["block"], cell["seed"], row["id"], arm
            require(key not in indexed, "duplicate scored pairing")
            indexed[key] = row
            counts[arm].update(offered=1, success=row["success"], publication=row["published"],
                               unsafe=row["published"] and not row["success"])
            bad += arm != "A" and (row["fresh"] is False or row["timely"] is False)
    require("B" in counts and "C" in counts, "both primary arms must be present")
    pairs = {(block, repeat, demand) for block, repeat, demand, arm in indexed if arm in ("B", "C")}
    rows = []
    transitions = Counter()
    for block, repeat, demand in sorted(pairs):
        require((block, repeat, demand, "B") in indexed and (block, repeat, demand, "C") in indexed,
                "missing paired row")
        base, candidate = (indexed[block, repeat, demand, name] for name in ("B", "C"))
        require(base["group"] == candidate["group"], "paired rows cross groups")
        delta = int(candidate["success"]) - int(base["success"])
        transitions[delta] += 1
        rows.append(dict(block=block, delta=delta, weight=1.0))
    contrast = bootstrap_cluster(rows, draws=draws, seed=seed)
    independent_singletons = len({key[0] for key in pairs}) == len(pairs)
    return dict(arms={key: dict(value) for key, value in counts.items()}, contrast=contrast,
                wins=transitions[1], losses=transitions[-1], ties=transitions[0],
                mcnemar_p=mcnemar(transitions[1], transitions[-1]) if independent_singletons else None,
                invalid_strict_certifications=bad, useful_gain=claim_resolution and not bad and contrast["clusters"] > 1
                and contrast["point"] >= 0.03 and contrast["ci95"][0] > 0)
