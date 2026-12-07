"""Predeclared paired cluster inference and decision receipts."""
from collections import Counter, defaultdict
from math import ceil, comb, isfinite, sqrt
from random import Random

from ..wire import require
from .data import connected_groups
from .pilot import quantile
from .scoring import strict_observation


PRIMARY_ANALYSIS = "guarded-v3"
PRIMARY_DECISION_RULES = {"guarded-v2", PRIMARY_ANALYSIS}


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
    assumptions = dict(discordance=discordance, independent_units=units, design_effect=design_effect, effect=effect)
    if discordance < effect:
        reason = "no_observed_disagreement" if discordance == 0 else "target_exceeds_assumed_discordance"
        return dict(assumptions, status="inconclusive", reason=reason, powered=False,
                    approximate_required=None, approximate_detectable=None)
    required = ceil(design_effect * 7.85 * (discordance - effect**2) / effect**2)
    detectable = sqrt(7.85 * discordance / (units / design_effect + 7.85))
    return dict(assumptions, status="projected", approximate_required=required, powered=units >= required,
                approximate_detectable=detectable if detectable <= discordance else None)


def mcnemar(wins, losses):
    discordant = wins + losses
    if not discordant:
        return 1.0
    numerator = sum(comb(discordant, i) for i in range(min(wins, losses) + 1))
    return min(1, numerator / (2 ** (discordant - 1)))


def bootstrap_bounds(samples, alpha):
    def interval(probability):
        return [quantile(samples, probability / 2), quantile(samples, 1 - probability / 2)] if samples else None

    def endpoint(probability):
        return quantile(samples, probability) if samples else None

    bounds = dict(ci95=interval(0.05), lower95=endpoint(0.05), upper95=endpoint(0.95))
    if alpha != 0.05:
        bounds["decision_bounds"] = dict(alpha=alpha, interval=interval(alpha), lower=endpoint(alpha), upper=endpoint(1 - alpha))
    return bounds


def bootstrap_cluster(rows, *, draws=10_000, seed=20261201, alpha=0.05):
    """Resample matched blocks and recompute the weighted ratio in each draw."""
    require(rows and draws >= 1 and all(row["weight"] > 0 and row.get("denominator", 1) >= 0 for row in rows),
            "empty paired sample or invalid weights")
    clusters = defaultdict(lambda: [0.0, 0.0])
    strata = {}
    for row in rows:
        block = row["block"]
        stratum = row.get("block_stratum", "all")
        require(strata.setdefault(block, stratum) == stratum, "block crosses bootstrap strata")
        clusters[block][0] += row["delta"] * row["weight"]
        clusters[block][1] += row.get("denominator", 1) * row["weight"]
    groups = defaultdict(list)
    for block, stratum in sorted(strata.items()):
        groups[stratum].append(clusters[block])
    rng = Random(seed)
    samples = []
    undefined = 0
    for _ in range(draws):
        weighted_sum = weight = 0.0
        for group in groups.values():
            for _ in group:
                dx, wx = rng.choice(group)
                weighted_sum += dx
                weight += wx
        if weight:
            samples.append(weighted_sum / weight)
        else:
            undefined += 1
    total = sum(delta for delta, _ in clusters.values())
    weight = sum(weight for _, weight in clusters.values())
    leave_one_out = [(total - delta) / (weight - block_weight) for delta, block_weight in clusters.values()
                     if weight > block_weight]
    return dict(point=total / weight if weight else None, **bootstrap_bounds(samples if not undefined else [], alpha), clusters=len(clusters),
                leave_one_out_range=[min(leave_one_out), max(leave_one_out)] if leave_one_out else None,
                draws=draws, seed=seed, undefined_draws=undefined)


def fixed_mixture_bootstrap(rows, mixture, *, draws, seed, alpha=0.05):
    """Preserve each stratum's population share even when block composition varies."""
    clusters = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))
    for row in rows:
        bucket = clusters[row["block"]][row["stratum"]]
        bucket[0] += row["delta"]
        bucket[1] += row.get("denominator", 1)
        bucket[2] += 1
    blocks = [clusters[key] for key in sorted(clusters)]

    def estimate(sample):
        counts = {key: [0.0, 0.0, 0] for key in mixture}
        for block in sample:
            for key, (numerator, denominator, n) in block.items():
                counts[key][0] += numerator
                counts[key][1] += denominator
                counts[key][2] += n
        if any(not n for _, _, n in counts.values()):
            return None
        numerator = sum(mixture[key] * x / n for key, (x, _, n) in counts.items())
        denominator = sum(mixture[key] * y / n for key, (_, y, n) in counts.items())
        return numerator / denominator if denominator else None

    rng = Random(seed)
    samples = [estimate(rng.choices(blocks, k=len(blocks))) for _ in range(draws)]
    missing = samples.count(None)
    leave_out = [point for i in range(len(blocks)) if (point := estimate(blocks[:i] + blocks[i + 1:])) is not None]
    return dict(point=estimate(blocks), **bootstrap_bounds(samples if not missing else [], alpha),
                clusters=len(blocks), leave_one_out_range=[min(leave_out), max(leave_out)] if leave_out else None,
                draws=draws, seed=seed, undefined_draws=missing)


def paired_primary(cells, *, draws=10_000, seed=20261201, claim_resolution=True, mixture=None, point_gain=0.03,
                   efficiency=None, analysis=PRIMARY_ANALYSIS, decision_support=None, family_size=1):
    require(analysis in PRIMARY_DECISION_RULES | {"historical-v1"} and type(draws) is int and draws > 0, "invalid primary analysis")
    historical = analysis == "historical-v1"
    connected = analysis == PRIMARY_ANALYSIS
    require(type(family_size) is int and family_size > 0 and (family_size == 1 or not historical and draws >= 40 * family_size),
            "simultaneous decisions need a registered family and enough bootstrap draws for its tails")
    alpha = 0.05 / family_size
    indexed, counts, lineage_blocks, bad = {}, defaultdict(Counter), {}, 0
    histories = defaultdict(set)
    semantic_harm = ambiguous_publications = 0
    strata = defaultdict(lambda: defaultdict(Counter))
    for cell in cells:
        arm = cell["arm"]
        for row in cell["rows"]:
            key = cell["block"], cell["seed"], row["id"], arm
            require(key not in indexed, "duplicate scored pairing")
            if connected:
                histories[cell["block"]].add(row["group"])
            else:
                require(lineage_blocks.setdefault(row["group"], cell["block"]) == cell["block"],
                        "a lineage crosses primary bootstrap blocks")
            indexed[key] = row
            missing_row = connected and row.get("missing") is True
            success = 0 if missing_row else row["success"]
            counts[arm].update(offered=1, success=success, publication=row["published"],
                               unsafe=row["published"] and not row["success"])
            strata[row.get("stratum", "all")][arm].update(offered=1, success=success)
            if connected:
                counts[arm].update(unobserved=missing_row, unresolved_strict=strict_observation(row) is None)
            bad += arm != "A" and row["published"] and (row["fresh"] is not True or row["timely"] is not True)
            if not historical:
                require((missing_row and row["success"] is None and row["published"] is False and row["fresh"] is None
                         and row["timely"] is None and row.get("reader_cuda_stream_ns") is None)
                        or (not missing_row and type(row["published"]) is bool and type(row["success"]) is bool
                            and (not row["success"] or row["published"] and row["fresh"] is True and row["timely"] is True)),
                        "strict success contradicts its operational endpoint")
                if arm != "A" and row["published"]:
                    unknown = row.get("ambiguous") is True
                    ambiguous_publications += unknown
                    harm = bool(row.get("harmful") or row.get("correct") is False or row.get("complete") is False
                                or (row["fresh"] is True and row["timely"] is True and not row["success"] and not unknown))
                    semantic_harm += harm
                    counts[arm].update(semantic_harm=harm, ambiguous_publications=unknown)
    require("B" in counts and "C" in counts, "both primary arms must be present")
    pairs = {(block, repeat, demand) for block, repeat, demand, arm in indexed if arm in ("B", "C")}
    components = connected_groups(histories, histories.items()) if connected else {}
    paired = []
    transitions = Counter()
    winning_groups = Counter()
    for block, repeat, demand in sorted(pairs):
        require((block, repeat, demand, "B") in indexed and (block, repeat, demand, "C") in indexed,
                "missing paired row")
        base, candidate = (indexed[block, repeat, demand, name] for name in ("B", "C"))
        require(base["group"] == candidate["group"], "paired rows cross groups")
        stratum = base.get("stratum", "all")
        require(candidate.get("stratum", "all") == stratum, "paired rows cross workload strata")
        a, b = (strict_observation(row) if connected else int(row["success"]) for row in (base, candidate))
        if a is None or b is None:
            delta = None
        else:
            delta = b - a
            transitions[delta] += 1
            if delta == 1:
                winning_groups[components.get(block, block)] += 1
        lower = (b or 0) - (a if a is not None else 1)
        upper = (b if b is not None else 1) - (a or 0)
        paired.append(dict(block=components.get(block, block), stratum=stratum, delta=delta, base=base, candidate=candidate,
                           lower=lower, upper=upper))
    represented = Counter(row["stratum"] for row in paired)
    if mixture is not None:
        require(represented.keys() == mixture.keys() and all(type(value) in (int, float) and isfinite(value) and value > 0
                                                            for value in mixture.values())
                and abs(sum(mixture.values()) - 1) < 1e-9, "observed strata differ from frozen primary mixture")
    rows = [dict(block=row["block"], delta=row["delta"],
                 weight=mixture[row["stratum"]] / represented[row["stratum"]] if mixture is not None else 1.0)
            for row in paired]
    if mixture and not historical:
        rows = [dict(row, stratum=pair["stratum"]) for row, pair in zip(rows, paired, strict=True)]
        def bootstrap(sample):
            return fixed_mixture_bootstrap(sample, mixture, draws=draws, seed=seed, alpha=alpha)
    else:
        def bootstrap(sample):
            return bootstrap_cluster(sample, draws=draws, seed=seed, alpha=alpha)

    def decision_bounds(summary):
        return summary.get("decision_bounds", dict(interval=summary["ci95"], lower=summary["lower95"], upper=summary["upper95"]))

    missing = sum(pair["delta"] is None for pair in paired)
    if missing:
        contrast = dict(point=None, **bootstrap_bounds([], alpha), clusters=len({row["block"] for row in rows}),
                        leave_one_out_range=None, draws=draws, seed=seed, undefined_draws=0)
    else:
        contrast = bootstrap(rows)
    if connected:
        sizes = Counter(row["block"] for row in paired)
        total = sum(row["weight"] for row in rows)
        contrast.update(offered_pairs=len(paired), observed_pairs=len(paired) - missing,
                        bounds=[sum(row["weight"] * pair[key] for row, pair in zip(rows, paired, strict=True)) / total
                                for key in ("lower", "upper")],
                        equal_block_bounds=[sum(pair[key] / sizes[pair["block"]] for pair in paired) / len(sizes)
                                            for key in ("lower", "upper")],
                        largest_winning_group_share=(max(winning_groups.values()) / transitions[1] if transitions[1] else None))
    costs = []
    measured = False
    if efficiency is not None:
        measure = efficiency["measure"]
        require(measure == "reader_cuda_stream_ns" and -1 < efficiency["yield_margin"] <= 0
                and 0 < efficiency["ratio_ceiling"] <= 1, "invalid frozen efficiency criterion")
        costs = [(row["base"].get(measure), row["candidate"].get(measure)) for row in paired]
        measured = all(type(value) is int and value >= 0 for pair in costs for value in pair)
    reasons = []
    if not historical:
        if not claim_resolution:
            reasons.append("ineligible_or_estimation_only")
        if bad or semantic_harm or ambiguous_publications:
            reasons.append("release_harm_or_unresolved_truth")
        if efficiency is not None and not measured:
            reasons.append("missing_reader_cuda_measurement")
        minimum = decision_support.get("minimum_independent_blocks") if decision_support else None
        if type(minimum) is not int or minimum < 3 or contrast["clusters"] < minimum:
            reasons.append("insufficient_prospectively_justified_independent_blocks")
        if missing:
            reasons.append("unresolved_paired_strict_outcomes")
        tested = decision_bounds(contrast)["interval"]
        if not transitions[1] + transitions[-1] or not tested or tested[0] == tested[1] or (connected and contrast["clusters"] < 3):
            reasons.append("degenerate_or_undefined_yield_interval")
            contrast.update(ci95=None, lower95=None, upper95=None)
            if "decision_bounds" in contrast:
                contrast["decision_bounds"].update(interval=None, lower=None, upper=None)
    can_claim = (claim_resolution and not bad and contrast["clusters"] > 1) if historical else not reasons
    tested = decision_bounds(contrast)
    useful_gain = can_claim and contrast["point"] >= point_gain and tested["interval"][0] > 0
    efficiency_result = None
    if efficiency is not None:
        ratio = bootstrap([dict(row, delta=c, denominator=b) for row, (b, c) in zip(rows, costs, strict=True)]) if measured else None
        interval = decision_bounds(ratio)["interval"] if ratio else None
        if ratio and not historical and (not interval or interval[0] == interval[1] or (connected and ratio["clusters"] < 3)):
            ratio.update(ci95=None, lower95=None, upper95=None)
            if "decision_bounds" in ratio:
                ratio["decision_bounds"].update(interval=None, lower=None, upper=None)
        cost_upper = decision_bounds(ratio)["upper"] if ratio else None
        quality_pass = tested["lower"] is not None and tested["lower"] > efficiency["yield_margin"]
        cost_pass = cost_upper is not None and cost_upper < efficiency["ratio_ceiling"]
        efficiency_result = dict(criterion=efficiency, quality_lower95=contrast["lower95"], cost_ratio=ratio,
                                 quality_margin_passed=quality_pass, gpu_margin_passed=cost_pass,
                                 supported=can_claim and (historical or not useful_gain) and quality_pass and cost_pass)
        if family_size > 1:
            efficiency_result.update(decision_yield_lower=tested["lower"], decision_cost_upper=cost_upper)
    independent_singletons = not missing and len({row["block"] for row in paired}) == len(paired)
    decision = {} if historical else dict(analysis=analysis, decision_reasons=reasons, semantic_harm=semantic_harm,
                                          ambiguous_publications=ambiguous_publications)
    return dict(arms={key: dict(value) for key, value in counts.items()}, contrast=contrast,
                strata={key: {arm: dict(value) for arm, value in group.items()} for key, group in strata.items()},
                wins=transitions[1], losses=transitions[-1], ties=transitions[0],
                mcnemar_p=mcnemar(transitions[1], transitions[-1]) if independent_singletons else None,
                invalid_strict_certifications=bad, useful_gain=useful_gain, efficiency=efficiency_result, **decision)
