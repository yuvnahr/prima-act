"""Recalculate crossed estimands from the scheduled offer table."""
from collections import Counter, defaultdict
from fractions import Fraction

from ..wire import require
from .paired_design import INTERACTION, NINE_ARMS, contrast_registration


def reference(rows, mixture):
    offers = defaultdict(dict)
    for row in rows:
        key = (row["block"], row["offer"])
        arm = row["arm"]
        require(arm in NINE_ARMS and arm not in offers[key], "unexpected or duplicate scheduled arm offer")
        offers[key][arm] = row
    strata = Counter()
    histories = Counter()
    for arms in offers.values():
        require(arms.keys() == NINE_ARMS.keys(), "scheduled offer lacks the full arm roster")
        strata_in_offer = {row["stratum"] for row in arms.values()}
        histories_in_offer = {row["history"] for row in arms.values()}
        require(len(strata_in_offer) == len(histories_in_offer) == 1, "scheduled arm histories or strata disagree")
        strata.update(strata_in_offer)
        histories.update(histories_in_offer)
    require(offers and mixture.keys() == strata.keys(), "recalculation requires the complete scheduled mixture")

    def estimate(terms):
        bounds = {weight: [Fraction(0), Fraction(0)] for weight in ("offer", "history", "mixture")}
        wins = losses = ties = unknown = 0
        for arms in offers.values():
            sample = next(iter(arms.values()))
            scale = dict(offer=Fraction(1, len(offers)), history=Fraction(1, len(histories) * histories[sample["history"]]),
                         mixture=Fraction(str(mixture[sample["stratum"]])) / strata[sample["stratum"]])
            permitted = {0}
            for arm, sign in terms:
                outcome = arms[arm]["strict"]
                require(outcome is None or type(outcome) is int and outcome in (0, 1), "invalid strict observation")
                permitted = {total + sign * value for total in permitted for value in ((0, 1) if outcome is None else (outcome,))}
            low, high = min(permitted), max(permitted)
            if low == high:
                wins += low > 0
                losses += low < 0
                ties += low == 0
            else:
                unknown += 1
            for name, weight in scale.items():
                bounds[name][0] += weight * low
                bounds[name][1] += weight * high
        return dict(offered=len(offers), histories=len(histories), wins=wins, losses=losses, ties=ties,
                    unknown=unknown, bounds={name: [float(low), float(high)] for name, (low, high) in bounds.items()})

    contrasts = [dict(candidate=candidate, reference=control, **estimate(((candidate, 1), (control, -1))))
                 for candidate, control in contrast_registration()]
    return dict(contrasts=contrasts, interaction=estimate(INTERACTION))
