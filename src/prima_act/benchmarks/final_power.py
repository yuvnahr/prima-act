"""Synthetic paired simulation of the guarded primary decision and the historical detection illustration."""

import argparse
from collections import Counter
from math import ceil, isfinite, log, sqrt
from pathlib import Path
from random import Random
from statistics import NormalDist, mean, variance

from ..wire import digest, encode, read_json, require
from .statistics import PRIMARY_ANALYSIS, binomial_upper, paired_primary


EFFICIENCY = dict(measure="reader_cuda_stream_ns", yield_margin=-0.01, ratio_ceiling=0.85)
SCENARIO_RATES = ("any_gain", "any_efficiency", "any_claim", "full_interval_coverage", "all_intervals_defined",
                  "any_semantic_harm", "any_operational_violation")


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
                                mixture={"even": 0.5, "odd": 0.5}, efficiency=EFFICIENCY, analysis="guarded-v2",
                                decision_support={"minimum_independent_blocks": groups})
        interval = result["contrast"]["ci95"]
        counts.update(gain=result["useful_gain"], efficiency=result["efficiency"]["supported"],
                      coverage=bool(interval and interval[0] <= effect <= interval[1]), missing=omitted,
                      undefined=interval is None, harm=bool(result["semantic_harm"]))
    return {key: binomial_mc(counts[key], draws) for key in ("gain", "efficiency", "coverage", "missing", "undefined", "harm")}


def monte_carlo(events, draws):
    result = binomial_mc(events, draws)
    z = NormalDist().inv_cdf(0.975)
    p = result["fraction"]
    denominator = 1 + z * z / draws
    center = (p + z * z / (2 * draws)) / denominator
    radius = z * sqrt(p * (1 - p) / draws + z * z / (4 * draws * draws)) / denominator
    return dict(result, wilson95=[max(0.0, center - radius), min(1.0, center + radius)])


def sampled_decision(rng, design, scenario, bootstrap_seed):
    groups, width = design["available_blocks"], design["block_size"]
    analysis = design.get("decision_rule", "guarded-v2")
    retain_missing = analysis == PRIMARY_ANALYSIS
    samples = sampled_pairs(rng, design["planned_blocks"] if retain_missing else groups, width,
                            scenario["discordance"], scenario["effect"], scenario["correlation"])
    cells, observed = [], 0
    uncertainty = scenario.get("ambiguous_publication", 0)
    for index, group in enumerate(samples):
        arms = {"B": [], "C": []}
        for i, (before, after) in enumerate(group):
            identity = f"{index}:{i}"
            stratum = "even" if i % 2 == 0 else "odd"
            if index >= groups or rng.random() < scenario["missing_pair"]:
                if retain_missing:
                    for arm in arms:
                        arms[arm].append(dict(id=identity, group=identity, stratum=stratum, missing=True, success=None,
                                              published=False, fresh=None, timely=None, reader_cuda_stream_ns=None))
                continue
            observed += 1
            baseline = rng.randint(10_000, 100_000)
            for arm, good in (("B", before), ("C", after)):
                harm = arm == "C" and not good and rng.random() < scenario["semantic_harm"]
                operational = arm == "C" and good and rng.random() < scenario["operational_failure"]
                published = good or harm
                work = baseline if arm == "B" else round(baseline * scenario["cost_ratio"] * rng.uniform(0.8, 1.2))
                if rng.random() < scenario["missing_cost"]:
                    work = None
                unresolved = bool(published and uncertainty and rng.random() < uncertainty)
                arms[arm].append(dict(id=identity, group=identity, stratum=stratum, ambiguous=unresolved,
                    success=good and not operational and not unresolved, published=published,
                    fresh=(not operational) if published else None, timely=True if published else None,
                    correct=good if published and not unresolved else None, reader_cuda_stream_ns=work))
        cells.extend(dict(block=str(index), seed=17, arm=arm, rows=rows) for arm, rows in arms.items())
    complete = observed == design["planned_blocks"] * width
    if {row["stratum"] for cell in cells for row in cell["rows"]} != design["mixture"].keys():
        return None, observed
    result = paired_primary(cells, draws=design["bootstrap_draws"], seed=bootstrap_seed, claim_resolution=complete,
        mixture=design["mixture"], efficiency=EFFICIENCY, family_size=design["family_size"], analysis=analysis,
        decision_support={"minimum_independent_blocks": design["minimum_independent_blocks"]})
    return result, observed


def prospective_protocol(protocol):
    require(protocol.keys() == {"schema", "id", "design", "scenarios"} and type(protocol["schema"]) is int
            and protocol["schema"] == 2 and isinstance(protocol["id"], str) and protocol["id"], "invalid simulation protocol")
    design, scenarios = protocol["design"], protocol["scenarios"]
    modern = "decision_rule" in design
    require(not modern or design["decision_rule"] == PRIMARY_ANALYSIS, "unknown prospective primary decision rule")
    integers = {"family_size", "planned_blocks", "available_blocks", "minimum_independent_blocks", "block_size",
                "trials", "bootstrap_draws", "seed"}
    require(design.keys() == integers | {"mixture", "seconds_per_arm_offer"} | ({"decision_rule"} if modern else set())
            and all(type(design[name]) is int and design[name] > 0 for name in integers)
            and 3 <= design["minimum_independent_blocks"] <= design["planned_blocks"]
            and design["available_blocks"] <= design["planned_blocks"] and design["block_size"] >= 2
            and design["bootstrap_draws"] >= 40 * design["family_size"]
            and type(design["seconds_per_arm_offer"]) in (int, float) and isfinite(design["seconds_per_arm_offer"])
            and 0 < design["seconds_per_arm_offer"]
            and design["mixture"].keys() == {"even", "odd"} and all(type(p) in (int, float) and 0 < p < 1 for p in design["mixture"].values())
            and abs(sum(design["mixture"].values()) - 1) < 1e-9, "invalid prospective sampling or decision design")
    require(scenarios and len({row["id"] for row in scenarios}) == len(scenarios), "duplicate or empty simulation scenarios")
    trial_count, family_size = design["trials"], design["family_size"]
    offered = design["planned_blocks"] * design["block_size"]
    outcomes = []
    for index, scenario in enumerate(scenarios):
        probabilities = ("discordance", "correlation", "missing_pair", "semantic_harm", "operational_failure", "missing_cost")
        if modern:
            probabilities += ("ambiguous_publication",)
        require(scenario.keys() == {"id", "effect", "cost_ratio", *probabilities}
                and isinstance(scenario["id"], str) and scenario["id"]
                and all(type(scenario[key]) in (int, float) and isfinite(scenario[key]) for key in ("effect", "cost_ratio", *probabilities))
                and all(0 <= scenario[key] <= 1 for key in probabilities)
                and abs(scenario["effect"]) <= scenario["discordance"] and scenario["cost_ratio"] > 0,
                "invalid prospective scenario")
        rng = Random(design["seed"] + index)
        counters, reasons = Counter(), Counter()
        missing_offers = 0
        unknown_outcomes = 0
        true_effect = scenario["effect"] - scenario["operational_failure"] * (1 + scenario["effect"]) / 2
        for trial in range(trial_count):
            gains, efficiency, coverage, defined, harm, operational = 0, 0, 0, 0, 0, 0
            for comparison in range(family_size):
                result, observed = sampled_decision(rng, design, scenario, design["seed"] + trial * family_size + comparison)
                missing_offers += offered - observed
                if result is None:
                    reasons["undefined_stratum"] += 1
                    continue
                tested = result["contrast"]
                if modern:
                    unknown_outcomes += tested["offered_pairs"] - tested["observed_pairs"]
                ci = tested.get("decision_bounds", {}).get("interval", tested["ci95"])
                defined += ci is not None
                coverage += bool(ci and ci[0] <= true_effect <= ci[1])
                gains += result["useful_gain"]
                efficiency += result["efficiency"]["supported"]
                harm += result["semantic_harm"]
                operational += result["invalid_strict_certifications"]
                reasons.update(result["decision_reasons"])
            counters.update(any_gain=gains > 0, any_efficiency=efficiency > 0, any_claim=gains + efficiency > 0,
                            full_interval_coverage=coverage == family_size, all_intervals_defined=defined == family_size,
                            any_semantic_harm=harm > 0, any_operational_violation=operational > 0)
        rates = {name: monte_carlo(counters[name], trial_count) for name in SCENARIO_RATES}
        outcome = dict(scenario=scenario, true_strict_yield_delta=true_effect, rates=rates, decision_rejections=dict(reasons),
                       prescheduled_pairs=offered * trial_count * family_size, missing_pairs=missing_offers)
        if modern:
            outcome["unresolved_strict_pairs"] = unknown_outcomes
        outcomes.append(outcome)
    return dict(schema=2, protocol_sha256=digest(encode(protocol)), scope="synthetic planning only", design=design,
                stop="fixed available block budget", family="Bonferroni across declared contrasts with gain before efficiency",
                expected_model_hours_per_family=2 * offered * family_size * design["seconds_per_arm_offer"] / 3600,
                outcomes=outcomes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draws", type=int, default=32)
    parser.add_argument("--bootstrap", type=int, default=199)
    parser.add_argument("--illustrative-draws", type=int, default=500)
    parser.add_argument("--blocks", type=int, default=32)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--protocol", type=Path, help="run the frozen full-decision protocol instead of the legacy diagnostic")
    parser.add_argument("--out", type=Path, help="write the canonical simulation JSON to a new file")
    args = parser.parse_args()
    if args.protocol:
        protocol = read_json(args.protocol.read_bytes())
        if protocol["schema"] == 3:
            from .planning_family import prospective_family

            result = encode(prospective_family(protocol))
        else:
            result = encode(prospective_protocol(protocol))
        if args.out:
            with args.out.open("xb") as stream:
                stream.write(result)
        else:
            print(result.decode())
        return
    if args.out:
        parser.error("--out requires a versioned --protocol")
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
