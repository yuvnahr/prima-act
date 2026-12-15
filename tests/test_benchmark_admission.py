from pathlib import Path

import pytest

from prima_act.benchmarks import approved_campaign, campaign, paired_study, split_campaign
from prima_act.benchmarks.quick_process import NS, minimum_qualification_total


ROOT = Path(__file__).resolve().parents[1]


def test_split_run_refuses_a_valid_grant_below_the_padded_minimum(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text('{"schema":1}', encoding="utf-8")
    terms = dict(max_seconds=119, config_sha256=split_campaign.config_digest(config))
    monkeypatch.setattr(split_campaign, "approval_path", lambda *_: (tmp_path, None, {"job": terms}, None))
    plan = dict(execution_contract=split_campaign.EXECUTION_CONTRACT, gates=[])
    child = dict(RunPath=tmp_path / "job", Config=config, BudgetSeconds=119)
    with pytest.raises(ValueError, match="20% margin"):
        split_campaign.execute(ROOT, None, plan, "B", "job", dict(task_seconds={"B": 120}),
                               dict(Mode="Run"), child, {})


@pytest.mark.parametrize("seconds", [49, 52, 57, 58])
def test_split_preview_prices_elapsed_and_watchdog_once(tmp_path, seconds):
    started = 70 * NS
    _, budget = split_campaign.scoped_qualification(
        ROOT, dict(route="B03", coordinates={}), {}, tmp_path, seconds, {"Route": ["B03"]},
        timing=(started, lambda: started + 750_000_000))
    assert budget["work_ns"] == 36 * NS
    assert budget["minimum_seconds"] == 58
    assert budget["additional_seconds"] == 58 - seconds
    assert budget["admitted"] == (seconds == 58)


@pytest.mark.parametrize("difference", [-1, 0, 1])
def test_split_last_hash_and_provider_boundary(difference):
    elapsed = 750_000_000 + difference
    quote = split_campaign.qualification_budget(30 * NS, 52, elapsed, 52 * NS)
    assert quote["admitted"] == (difference <= 0)
    assert quote["minimum_seconds"] == (53 if difference > 0 else 52)
    if difference > 0:
        assert quote["reason_code"] == "parent_or_provider_cutoff" and quote["additional_seconds"] is None
        assert split_campaign.qualification_budget(30 * NS, 52, elapsed, None)["additional_seconds"] == 1


def test_split_reserve_jump_and_recovery():
    # A 49-second request needs a larger reserve when increased, even if the current reserve fits.
    quote = split_campaign.qualification_budget(30 * NS, 49, 0, 51 * NS)
    assert quote["minimum_seconds"] == 52 and quote["additional_seconds"] is None
    for seconds in (56, 57, 58):
        resume = split_campaign.qualification_budget(30 * NS, seconds, 750_000_000, 57 * NS, original=100)
        assert resume["minimum_seconds"] == 57 and resume["admitted"] == (seconds >= 57)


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
    assert split_campaign.dispatch_slack(60, 60 * NS, 4_750_000_000 + difference, named["required_ns"]) == -difference
    specs = [dict(block="first", source_window_ns=75 * NS, demands=[dict(deadline=NS)]) for _ in range(9)]
    specs.append(specs[0] | {"block": "next"})
    exact = paired_study.block_allowance_ns(specs[:9]) + 60 * NS + 2 * NS + 250_000_000
    paired = paired_study.paired_admission(specs, now_ns=difference, authorized_stop_ns=exact, stop_ns=exact,
                                          reserve_ns=2 * NS, startup_ns=60 * NS)
    assert paired["admitted"] is (difference <= 0)
    assert split_campaign.dispatch_slack(120, exact + 1_250_000_000, difference, paired["required_ns"]) == -difference
    assert paired["remaining_work_ids"] == ["first", "next"]
