"""Canonical design fields shared by registration, execution, and scoring."""
from collections import Counter
from fractions import Fraction
from math import isclose, isfinite
from random import Random

from ..wire import require


POLICIES = {"restart": None, "coupled": "legacy", "independent": "independent-v2",
            "reader": "reader-only-v2", "retrieval": "retrieval-only-v2"}
CROSSED_ARMS = ({f"fixed32-{policy}": ("fixed32", policy) for policy in POLICIES}
                | {f"full100-{policy}": ("full100", policy) for policy in ("restart", "independent")}
                | {"prefix-c": ("prefix", "c")})
NINE_ARMS = CROSSED_ARMS | {"fixed32-ranked-context": ("fixed32", "ranked-context")}
INTERACTION = (("full100-independent", 1), ("full100-restart", -1),
               ("fixed32-independent", -1), ("fixed32-restart", 1))


def paired_contrasts(arms):
    comparisons = (("restart", "independent"), ("restart", "reader"), ("restart", "coupled"),
                   ("restart", "retrieval"), ("reader", "independent"), ("coupled", "independent"))
    pairs = [((depth, base), (depth, candidate)) for base, candidate in comparisons
             for depth in sorted({depth for depth, _ in arms})
             if (depth, base) in arms and (depth, candidate) in arms]
    if ("prefix", "c") in arms:
        pairs += [(("fixed32", policy), ("full100", policy)) for policy in ("restart", "independent")]
        pairs += [((depth, "restart"), ("prefix", "c")) for depth in ("fixed32", "full100")]
    if ("fixed32", "ranked-context") in arms:
        pairs += [(("fixed32", "ranked-context"), ("fixed32", policy)) for policy in ("restart", "independent")]
    return pairs


def contrast_registration():
    names = {value: key for key, value in NINE_ARMS.items()}
    return [[names[candidate], names[base]] for base, candidate in paired_contrasts(NINE_ARMS.values())]


def positive(value):
    return (type(value) is int or type(value) is float and isfinite(value)) and value > 0


def multiples(values):
    require(type(values) is list and values and all(positive(value) for value in values)
            and len(set(values)) == len(values), "invalid or duplicate registered factor levels")
    return {Fraction(str(value)) for value in values}


def orders(blocks, seed):
    arms = list(NINE_ARMS)
    Random(seed).shuffle(arms)
    for index, block in enumerate(blocks):
        shift = index % len(arms)
        yield block, arms[shift:] + arms[:shift]


def validate_design(public, registration, roster, groups):
    if "arms" in registration:
        arms = registration["arms"]
        require(type(arms) is list and len(arms) == len(roster) and set(arms) == roster.keys(),
                "declared study arms differ from the executed policy roster")
    blocks = public["blocks"]
    if "deadline_ns" in registration or "deadline_multiples" in registration:
        deadline = registration.get("deadline_ns")
        require(type(deadline) is int and deadline > 0, "invalid registered reference deadline")
        levels = multiples(registration.get("deadline_multiples"))
        durations = {round(deadline * level) for level in levels}
        require(0 not in durations and len(durations) == len(levels) and all(
            offer["deadline"] - offer["arrival"] in durations for block in blocks for offer in block["demands"]),
            "scheduled relative deadline differs from the registered deadline levels")
    strata = {offer["stratum"] for block in blocks for offer in block["demands"]}
    if "mixture" in registration:
        weights = registration["mixture"]
        require(type(weights) is dict and weights.keys() == strata and all(positive(w) for w in weights.values())
                and isclose(sum(weights.values()), 1, rel_tol=0, abs_tol=1e-9),
                "frozen mixture does not cover the offered strata")
    for key, minimum in (("analysis_seed", 0), ("analysis_draws", 1), ("reader_output_cap", 1),
                         ("min_alternate_reader_ns", 0)):
        if key in registration:
            require(type(registration[key]) is int and registration[key] >= minimum, f"invalid registered {key}")

    if "design_schema" not in registration:
        return
    require(registration["design_schema"] == 1 and type(registration["design_schema"]) is int
            and public["schema"] == 2 and registration.get("public_schedule_schema") == 2
            and roster == NINE_ARMS and registration.get("arms") == list(NINE_ARMS)
            and registration.get("estimand") == "STRICT-REUSE-DELIVERY-v1"
            and registration.get("superiority_margin", False) is None
            and registration.get("contrasts") == contrast_registration()
            and registration.get("interaction") == [list(term) for term in INTERACTION], "invalid crossed estimation contract")
    require({"analysis_seed", "analysis_draws", "mixture", "deadline_ns", "deadline_multiples", "load_multiples",
             "reference_offers_per_second", "block_factors", "repeat_count", "seed", "execution"} <= registration.keys(),
            "crossed registration is missing design factors or stopping limits")
    seed, repeats = registration["seed"], registration["repeat_count"]
    require(type(seed) is int and seed >= 0 and type(repeats) is int and 0 < repeats <= len(blocks),
            "invalid registered randomization seed or repeat count")
    loads = multiples(registration["load_multiples"])
    rate = registration["reference_offers_per_second"]
    require(positive(rate), "invalid registered reference offer rate")
    timings = {load: Fraction(1_000_000_000, 1) / (Fraction(str(rate)) * load) for load in loads}
    require(all(interval >= 1 for interval in timings.values()), "registered arrivals collide at nanosecond precision")
    factors = registration["block_factors"]
    require(type(factors) is dict and factors.keys() == groups.keys(), "missing or extra registered blocks")
    census = Counter()
    strata_by_factor = set()
    open_loop = public["schedule"] == "open-loop"
    require(open_loop or loads == {1}, "natural schedules use observed arrivals and a single reference load")
    windows = 0
    for index, (block, order) in enumerate(orders(blocks, seed)):
        factor = factors[block["id"]]
        require(type(factor) is dict and factor.keys() == {"deadline_multiple", "load_multiple", "repeat"}
                and positive(factor["deadline_multiple"]) and positive(factor["load_multiple"])
                and type(factor["repeat"]) is int and 0 <= factor["repeat"] < repeats,
                "invalid crossed block factors")
        deadline_multiple = Fraction(str(factor["deadline_multiple"]))
        load = Fraction(str(factor["load_multiple"]))
        require(deadline_multiple in levels and load in loads, "unregistered block factor combination")
        require(block["order"] == order and block["seed"] == seed + index, "crossed block order or seed differs from design")
        delays = round(deadline * deadline_multiple)
        for position, offer in enumerate(block["demands"]):
            require(offer["deadline"] - offer["arrival"] == delays, "block deadline differs from its registered factor")
            if open_loop:
                require(offer["arrival"] == round(position * timings[load]), "block arrivals differ from the registered load")
        require(block["demands"] == sorted(block["demands"], key=lambda row: (row["arrival"], row["id"]))
                and block["events"] == sorted(block["events"], key=lambda row: (row["arrival"], row["id"])),
                "public offers and edits must use the frozen chronological order")
        census[factor["repeat"], deadline_multiple, load] += 1
        strata_by_factor.update((offer["stratum"], deadline_multiple, load) for offer in block["demands"])
        windows += block["window_ns"] * len(roster)
    require(len(census) == repeats * len(levels) * len(loads) and len(set(census.values())) == 1,
            "crossed repeat, deadline and load combinations are missing or unbalanced")
    require(len(strata_by_factor) == len(strata) * len(levels) * len(loads), "a registered stratum is missing a factor cell")
    execution = registration["execution"]
    require(type(execution) is dict and execution.keys() == {"wall_seconds", "minimum_output_free_bytes"}
            and all(type(value) is int and value > 0 for value in execution.values())
            and execution["wall_seconds"] * 1_000_000_000 > windows, "wall budget cannot cover the registered arm windows")
