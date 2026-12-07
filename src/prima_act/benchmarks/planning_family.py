"""Stress-test registered contrasts sharing the same restart offers and histories."""

from collections import Counter
from math import isclose, isfinite
from random import Random

from ..wire import digest, encode, require
from .final_power import EFFICIENCY, SCENARIO_RATES, monte_carlo
from .statistics import PRIMARY_ANALYSIS, paired_primary


STRATA = ("stable", "irrelevant", "prearrival", "in_flight")
CONTRASTS = ("coupled", "independent", "reader_only", "retrieval_only")
PROBABILITIES = ("discordance", "within_block", "shared_transition", "block_loss",
                 "missing_pair", "missing_cost", "semantic_harm", "operational_failure")
FAMILY_RATES = (*SCENARIO_RATES, "any_false_gain", "any_false_efficiency")
COMPARISON_RATES = ("gain", "efficiency", "covered", "defined")


def paired_outcome(rng, effects, discordance, shared_transition):
    """Draw one restart outcome and conditional paired outcomes with exact marginals."""
    baseline = rng.random() < 0.5
    shared = rng.random() if rng.random() < shared_transition else None
    values = {}
    for arm, effect in effects.items():
        uniform = shared if shared is not None else rng.random()
        flip = uniform < (discordance - effect if baseline else discordance + effect)
        values[arm] = baseline != flip
    return baseline, values


def sample_family(rng, design, scenario):
    modern = design.get("decision_rule") == PRIMARY_ANALYSIS
    results = {arm: [] for arm in CONTRASTS}
    observed = 0
    repeats = scenario.get("history_repeats", 1)
    uncertainty = scenario.get("ambiguous_publication", 0)
    history_blocks, history_slots = {}, {}
    for block in range(design["planned_blocks"] if modern else scenario["available_blocks"]):
        absent = block >= scenario["available_blocks"] or rng.random() < scenario["block_loss"]
        if absent and not modern:
            continue
        history = block // repeats
        shared = None
        if not absent:
            if history not in history_blocks:
                history_blocks[history] = (paired_outcome(rng, scenario["effects"], scenario["discordance"], scenario["shared_transition"])
                                           if rng.random() < scenario["within_block"] else None)
            shared = history_blocks[history]
        restart, alternatives = [], {arm: [] for arm in CONTRASTS}
        for slot in range(design["block_size"]):
            identity = f"{block}:{slot}"
            offer = dict(id=identity, group=f"{history}:{slot}", stratum=STRATA[(block + slot) % len(STRATA)])
            if absent or rng.random() < scenario["missing_pair"]:
                if modern:
                    missing = dict(offer, missing=True, success=None, published=False, fresh=None, timely=None,
                                   reader_cuda_stream_ns=None)
                    restart.append(missing)
                    for rows in alternatives.values():
                        rows.append(missing)
                continue
            observed += 1
            key = history, slot
            if shared is None and key not in history_slots:
                history_slots[key] = paired_outcome(rng, scenario["effects"], scenario["discordance"], scenario["shared_transition"])
            before, after = shared if shared is not None else history_slots[key]
            cost = rng.randint(10_000, 100_000)
            restart_unknown = bool(before and uncertainty and rng.random() < uncertainty)
            restart.append(dict(offer, success=before and not restart_unknown, published=before, fresh=True if before else None,
                timely=True if before else None, correct=True if before and not restart_unknown else None,
                **({"ambiguous": restart_unknown} if modern else {}),
                reader_cuda_stream_ns=cost if rng.random() >= scenario["missing_cost"] else None))
            for arm, good in after.items():
                harm = not good and rng.random() < scenario["semantic_harm"]
                operation = good and rng.random() < scenario["operational_failure"]
                published = good or harm
                work = round(cost * scenario["cost_ratios"][arm] * rng.uniform(0.8, 1.2))
                unknown = bool(good and uncertainty and rng.random() < uncertainty)
                alternatives[arm].append(dict(offer, success=good and not operation and not unknown, published=published,
                    fresh=(not operation) if published else None, timely=True if published else None,
                    correct=good if published and not unknown else None, **({"ambiguous": unknown} if modern else {}),
                    reader_cuda_stream_ns=work if rng.random() >= scenario["missing_cost"] else None))
        if restart:
            reference = dict(block=str(block), seed=17, arm="B", rows=restart)
            for arm, rows in alternatives.items():
                results[arm].extend((reference, dict(block=str(block), seed=17, arm="C", rows=rows)))
    return results, observed


def checked_point(cells, mixture):
    deltas, counts = Counter(), Counter()
    for before, after in zip(cells[::2], cells[1::2], strict=True):
        for left, right in zip(before["rows"], after["rows"], strict=True):
            stratum = left["stratum"]
            deltas[stratum] += int(right["success"]) - int(left["success"])
            counts[stratum] += 1
    if counts.keys() == mixture.keys():
        return sum(mixture[stratum] * deltas[stratum] / counts[stratum] for stratum in mixture)
    return None


def checked_bounds(cells, mixture):
    lower, upper, counts = Counter(), Counter(), Counter()
    resolved = 0
    planned, observed = set(), set()

    def possible(row):
        if row.get("missing") or row.get("ambiguous") and row["fresh"] and row["timely"]:
            return (0, 1)
        return (int(row["success"]),)

    for before, after in zip(cells[::2], cells[1::2], strict=True):
        for left, right in zip(before["rows"], after["rows"], strict=True):
            alternatives = [b - a for a in possible(left) for b in possible(right)]
            stratum = left["stratum"]
            lower[stratum] += min(alternatives)
            upper[stratum] += max(alternatives)
            counts[stratum] += 1
            resolved += len(alternatives) == 1
            history = left["group"].split(":", 1)[0]
            planned.add(history)
            if not left.get("missing"):
                observed.add(history)
    return [sum(mixture[s] * bound[s] / counts[s] for s in mixture) for bound in (lower, upper)], resolved, len(planned), len(observed)


def verify_protocol(protocol):
    require(protocol.keys() == {"schema", "id", "design", "scenarios"} and type(protocol["schema"]) is int
            and protocol["schema"] == 3 and type(protocol["id"]) is str and protocol["id"], "invalid shared-family protocol")
    design, scenarios = protocol["design"], protocol["scenarios"]
    modern = "decision_rule" in design
    integers = {"seed", "trials", "bootstrap_draws", "planned_blocks", "minimum_independent_blocks", "block_size"}
    require(design.keys() == integers | {"mixture", "seconds_per_arm_offer"} | ({"decision_rule"} if modern else set()) and
            (not modern or design["decision_rule"] == PRIMARY_ANALYSIS) and
            all(type(design[key]) is int and design[key] > 0 for key in integers)
            and 3 <= design["minimum_independent_blocks"] <= design["planned_blocks"]
            and design["bootstrap_draws"] >= 40 * len(CONTRASTS) and design["block_size"] >= len(STRATA)
            and type(design["seconds_per_arm_offer"]) in (int, float) and isfinite(design["seconds_per_arm_offer"])
            and design["seconds_per_arm_offer"] > 0 and design["mixture"].keys() == set(STRATA)
            and all(type(value) in (int, float) and 0 < value < 1 for value in design["mixture"].values())
            and isclose(sum(design["mixture"].values()), 1), "invalid shared-family design")
    require(type(scenarios) is list and scenarios and len({row["id"] for row in scenarios}) == len(scenarios),
            "empty or duplicate shared-family scenarios")
    for row in scenarios:
        new_fields = {"history_repeats", "ambiguous_publication"} if modern else set()
        require(row.keys() == {"id", "available_blocks", "effects", "cost_ratios", *PROBABILITIES} | new_fields
                and type(row["id"]) is str and row["id"]
                and type(row["available_blocks"]) is int and 0 <= row["available_blocks"] <= design["planned_blocks"]
                and (not modern or type(row["history_repeats"]) is int and 1 <= row["history_repeats"] <= design["planned_blocks"]
                     and type(row["ambiguous_publication"]) in (float, int) and 0 <= row["ambiguous_publication"] <= 1)
                and all(type(row[key]) in (int, float) and 0 <= row[key] <= 1 for key in PROBABILITIES)
                and row["effects"].keys() == row["cost_ratios"].keys() == set(CONTRASTS)
                and all(type(effect) in (int, float) and abs(effect) <= min(row["discordance"], 1 - row["discordance"])
                        for effect in row["effects"].values())
                and all(type(ratio) in (int, float) and isfinite(ratio) and ratio > 0 for ratio in row["cost_ratios"].values()),
                "invalid shared-family scenario")


def prospective_family(protocol):
    verify_protocol(protocol)
    design = protocol["design"]
    analysis = design.get("decision_rule", "guarded-v2")
    modern = analysis == PRIMARY_ANALYSIS
    planned = design["planned_blocks"] * design["block_size"]
    trials = design["trials"]
    outcomes = []
    for ordinal, scenario in enumerate(protocol["scenarios"]):
        rng = Random(design["seed"] + ordinal)
        truth = {arm: effect - scenario["operational_failure"] * (0.5 + effect)
                 for arm, effect in scenario["effects"].items()}
        counts, rejections = Counter(), Counter()
        marginal = {arm: Counter() for arm in CONTRASTS}
        observed_offers = 0
        unresolved = 0
        realized = []
        for trial in range(trials):
            cells, observed = sample_family(rng, design, scenario)
            observed_offers += observed
            gains, efficiencies, coverage, defined = 0, 0, 0, 0
            harm, operation, false_gain, false_efficiency = False, False, False, False
            for index, arm in enumerate(CONTRASTS):
                if not modern:
                    point = checked_point(cells[arm], design["mixture"])
                    if point is None:
                        rejections["undefined_stratum"] += 1
                        continue
                result = paired_primary(cells[arm], draws=design["bootstrap_draws"],
                    seed=design["seed"] + trial * len(CONTRASTS) + index, claim_resolution=observed == planned,
                    mixture=design["mixture"], efficiency=EFFICIENCY, family_size=len(CONTRASTS), analysis=analysis,
                    decision_support={"minimum_independent_blocks": design["minimum_independent_blocks"]})
                contrast = result["contrast"]
                if modern:
                    bounds, resolved, planned_groups, groups = checked_bounds(cells[arm], design["mixture"])
                    require(contrast["offered_pairs"] == planned and contrast["observed_pairs"] == resolved
                            and contrast["clusters"] == planned_groups
                            and all(isclose(a, b, abs_tol=1e-12) for a, b in zip(contrast["bounds"], bounds, strict=True))
                            and (contrast["point"] is None if resolved < planned else isclose(contrast["point"], bounds[0], abs_tol=1e-12)),
                            "independent mixture bounds differ from the scorer")
                    unresolved += planned - resolved
                    if index == 0:
                        realized.append(groups)
                else:
                    require(isclose(contrast["point"], point, abs_tol=1e-12), "independent mixture effect differs from the scorer")
                interval = contrast.get("decision_bounds", {}).get("interval", contrast["ci95"])
                covered = bool(interval and interval[0] <= truth[arm] <= interval[1])
                gain, efficiency = result["useful_gain"], result["efficiency"]["supported"]
                gains += gain
                efficiencies += efficiency
                coverage += covered
                defined += interval is not None
                harm |= bool(result["semantic_harm"])
                operation |= bool(result["invalid_strict_certifications"])
                false_gain |= gain and truth[arm] < 0.03
                false_efficiency |= efficiency and (truth[arm] <= EFFICIENCY["yield_margin"]
                                                     or scenario["cost_ratios"][arm] >= EFFICIENCY["ratio_ceiling"])
                marginal[arm].update(gain=gain, efficiency=efficiency, covered=covered, defined=interval is not None)
                rejections.update(result["decision_reasons"])
            counts.update(any_gain=gains > 0, any_efficiency=efficiencies > 0, any_claim=gains + efficiencies > 0,
                full_interval_coverage=coverage == len(CONTRASTS), all_intervals_defined=defined == len(CONTRASTS),
                any_semantic_harm=harm, any_operational_violation=operation, any_false_gain=false_gain,
                any_false_efficiency=false_efficiency)
        outcomes.append(dict(scenario=scenario, true_strict_yield_deltas=truth,
            rates={name: monte_carlo(counts[name], trials) for name in FAMILY_RATES},
            comparisons={arm: {name: monte_carlo(marginal[arm][name], trials) for name in COMPARISON_RATES} for arm in CONTRASTS},
            decision_rejections=dict(rejections), offered_histories=planned * trials,
            observed_histories=observed_offers, prescheduled_pairs=planned * trials * len(CONTRASTS),
            missing_pairs=(planned * trials - observed_offers) * len(CONTRASTS)))
        if modern:
            outcomes[-1].update(unresolved_strict_pairs=unresolved, observed_connected_block_range=[min(realized), max(realized)])
    return dict(schema=3, scope="synthetic planning only", protocol_sha256=digest(encode(protocol)), design=design,
                contrasts=list(CONTRASTS), expected_model_hours_per_family=(1 + len(CONTRASTS))
                * planned * design["seconds_per_arm_offer"] / 3600, outcomes=outcomes)


def verify_family_result(protocol, result):
    verify_protocol(protocol)
    design = protocol["design"]
    planned = design["planned_blocks"] * design["block_size"]
    trials = design["trials"]
    require(result["schema"] == 3 and result["scope"] == "synthetic planning only"
            and result["protocol_sha256"] == digest(encode(protocol)) and result["design"] == design
            and result["contrasts"] == list(CONTRASTS)
            and result["expected_model_hours_per_family"] == (1 + len(CONTRASTS)) * planned
            * design["seconds_per_arm_offer"] / 3600
            and [row["scenario"] for row in result["outcomes"]] == protocol["scenarios"],
            "shared-family evidence differs from the planned study")
    for row in result["outcomes"]:
        scenario = row["scenario"]
        observed = row["observed_histories"]
        require(row["rates"].keys() == set(FAMILY_RATES) and row["comparisons"].keys() == set(CONTRASTS)
                and all(rates.keys() == set(COMPARISON_RATES) for rates in row["comparisons"].values())
                and row["offered_histories"] == planned * trials
                and type(observed) is int and 0 <= observed <= scenario["available_blocks"] * design["block_size"] * trials
                and row["prescheduled_pairs"] == planned * trials * len(CONTRASTS)
                and row["missing_pairs"] == (planned * trials - observed) * len(CONTRASTS),
                "shared-family evidence has inconsistent coverage")
        if design.get("decision_rule") == PRIMARY_ANALYSIS:
            lo, hi = row["observed_connected_block_range"]
            available = -(-scenario["available_blocks"] // scenario["history_repeats"])
            require(type(lo) is int and type(hi) is int and 0 <= lo <= hi <= available
                    and type(row["unresolved_strict_pairs"]) is int
                    and row["missing_pairs"] <= row["unresolved_strict_pairs"] <= row["prescheduled_pairs"]
                    and (hi >= design["minimum_independent_blocks"] or row["rates"]["any_claim"]["events"] == 0),
                    "shared-family evidence contradicts its connected history or strict coverage")
        for rates in (row["rates"], *row["comparisons"].values()):
            require(all(type(value["events"]) is int and 0 <= value["events"] <= trials
                        and value == monte_carlo(value["events"], trials) for value in rates.values()),
                    "shared-family Monte Carlo rates differ")
        rates = {name: value["events"] for name, value in row["rates"].items()}
        require(row["true_strict_yield_deltas"] == {arm: effect - (0.5 + effect) * scenario["operational_failure"]
                    for arm, effect in scenario["effects"].items()}
                and max(rates["any_gain"], rates["any_efficiency"]) <= rates["any_claim"]
                <= rates["any_gain"] + rates["any_efficiency"]
                and rates["any_false_gain"] <= rates["any_gain"] and rates["any_false_efficiency"] <= rates["any_efficiency"]
                and rates["full_interval_coverage"] <= rates["all_intervals_defined"]
                and (scenario["available_blocks"] == design["planned_blocks"] or rates["any_claim"] == 0),
                "shared-family decisions or analytic effects contradict their denominators")
