import pytest

from prima_act.benchmarks.final_power import EFFICIENCY, monte_carlo, prospective_protocol
from prima_act.benchmarks.statistics import paired_primary


def test_declared_family_uses_wider_decision_bounds_and_preserves_nominal_interval():
    cells = []
    for block in range(8):
        rows = {"B": [], "C": []}
        for offer in range(4):
            key = f"{block}:{offer}"
            for arm in rows:
                good = (block + offer) % (4 if arm == "C" else 3) == 0
                rows[arm].append(dict(id=key, group=key, success=good, published=good, fresh=good,
                                      timely=good, reader_cuda_stream_ns=22 + offer if arm == "B" else 8 + block))
        cells.extend(dict(block=str(block), seed=17, arm=arm, rows=values) for arm, values in rows.items())
    options = dict(draws=199, seed=10, decision_support={"minimum_independent_blocks": 8}, efficiency=EFFICIENCY)
    single = paired_primary(cells, **options)
    family = paired_primary(cells, **options, family_size=4)
    nominal, decision = family["contrast"]["ci95"], family["contrast"]["decision_bounds"]
    assert nominal == single["contrast"]["ci95"]
    assert decision["alpha"] == 0.0125 and decision["interval"][0] <= nominal[0] <= nominal[1] <= decision["interval"][1]
    assert family["efficiency"]["decision_cost_upper"] >= single["efficiency"]["cost_ratio"]["upper95"]
    with pytest.raises(ValueError, match="enough bootstrap draws"):
        paired_primary(cells, draws=100, family_size=4)


def test_missingness_is_counted_over_the_whole_frozen_campaign_and_prevents_a_claim():
    design = dict(seed=20261206, trials=4, bootstrap_draws=80, family_size=2, planned_blocks=3, available_blocks=3,
                  minimum_independent_blocks=3, block_size=2, seconds_per_arm_offer=60, mixture={"even": 0.5, "odd": 0.5})
    scenario = dict(id="missing", effect=0.05, discordance=0.2, correlation=0, cost_ratio=0.8,
                    missing_pair=1, missing_cost=0, semantic_harm=0, operational_failure=0)
    report = prospective_protocol(dict(schema=2, id="fixture", design=design, scenarios=[scenario,
        dict(scenario, id="missing-work", missing_pair=0, missing_cost=1)]))
    missing, work = report["outcomes"]
    assert missing["prescheduled_pairs"] == missing["missing_pairs"] == 48
    assert missing["decision_rejections"] == {"undefined_stratum": 8}
    assert work["decision_rejections"]["missing_reader_cuda_measurement"] == 8
    assert missing["rates"]["any_claim"]["events"] == work["rates"]["any_claim"]["events"] == 0
    assert 0 < monte_carlo(0, 64)["wilson95"][1] < 0.1
