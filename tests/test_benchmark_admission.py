from pathlib import Path

import pytest

from prima_act.benchmarks import approved_campaign, campaign, paired_study
from prima_act.benchmarks.quick_process import NS, minimum_qualification_total


ROOT = Path(__file__).resolve().parents[1]


def race_plan(tmp_path, budget, **kwargs):
    plan = campaign.qualification_plan(ROOT, tmp_path, {}, budget, ["B03"], **kwargs)
    return next(row for row in plan["rows"] if row["route"] == "B03")


@pytest.mark.parametrize(("budget", "additional"), [(10, 39), (40, 9), (47, 2), (48, 1), (49, 0), (50, 0)])
def test_b03_recommendation_replans_at_exact_total(tmp_path, budget, additional):
    row = race_plan(tmp_path, budget)
    assert row["minimum_additional_seconds"] == additional
    if additional:
        total = budget + additional
        assert row["followup"]["budget_seconds"] == total
        assert race_plan(tmp_path, total)["status"] == "NOT_RUN"
        assert race_plan(tmp_path, total - 1)["status"] == "OMITTED_BUDGET"


@pytest.mark.parametrize("charge", [1, 2 * NS, 5 * NS, 30 * NS + 1, 524 * NS, 795 * NS, 5385 * NS,
                                    5385 * NS + 1, 17385 * NS, 17385 * NS + 1])
def test_integer_budget_reference(charge):
    def reference():
        for total in range(1, 18001):
            end = total - max(2, min(total // 10, 600))
            if end * NS >= charge + 15 * NS:
                return total

    assert minimum_qualification_total(charge) == reference()


def test_provider_limit_cannot_be_extended_by_a_child_cap(tmp_path, monkeypatch):
    row = race_plan(tmp_path, 49, provider_seconds=48.999999999)
    assert row["reason_code"] == "provider_cutoff" and row["minimum_additional_seconds"] is None
    assert row["minimum_provider_extension_seconds"] == 1
    monkeypatch.setenv(campaign.PARENT_STOP, str(80 * NS))
    monkeypatch.setattr(campaign, "provider_deadline", lambda *_: 70 * NS)
    assert campaign.admitted_stop(0, 90, {"provider_stop_utc": "earlier"}, lambda: 0) == 70 * NS


@pytest.mark.parametrize("difference", [-1, 0, 1])
def test_named_and_nine_arm_admission_boundary(difference):
    named = approved_campaign.named_admission("B09", 60, 60, entered_ns=0, now_ns=6 * NS + difference,
                                              stop_ns=60 * NS)
    assert named["admitted"] is (difference <= 0)
    specs = [dict(block="first", source_window_ns=75 * NS, demands=[dict(deadline=NS)]) for _ in range(9)]
    specs.append(specs[0] | {"block": "next"})
    exact = paired_study.block_allowance_ns(specs[:9]) + 60 * NS + 2 * NS + 250_000_000
    paired = paired_study.paired_admission(specs, now_ns=difference, authorized_stop_ns=exact, stop_ns=exact,
                                          reserve_ns=2 * NS, startup_ns=60 * NS)
    assert paired["admitted"] is (difference <= 0)
    assert paired["remaining_work_ids"] == ["first", "next"]
