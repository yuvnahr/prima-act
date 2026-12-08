from pathlib import Path

import pytest

from prima_act.benchmarks.paired_precision import TERMS, project
from prima_act.wire import read_json


def test_crossed_precision_uses_joint_histories_and_retains_missingness():
    root = Path(__file__).resolve().parents[1]
    config = read_json((root / "configs/crossed-precision-smoke-v1.json").read_bytes())
    config.update(campaigns=3, bootstrap_draws=39, group_counts=[3, 4])
    config["scenarios"][-1]["group_dropout"] = 1
    result = project(config)
    assert project(config) == result
    null, favorable, missing = (row["points"][0] for row in result["projections"])
    assert null["joint_defined"] == 3 and len(null["contrasts"]) == len(TERMS) == 14
    assert null["arm_offers"] == 9 * 3 * 5
    assert null["contrasts"]["fixed32-independent minus fixed32-restart"]["expected"] == 0
    assert favorable["contrasts"]["fixed32-independent minus fixed32-restart"]["expected"] == 0.03
    assert missing["joint_coverage"] is None
    assert missing["contrasts"]["depth by reuse interaction"]["mean_missingness_width"] == pytest.approx(4)
