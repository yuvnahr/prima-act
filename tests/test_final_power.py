from pathlib import Path
from random import Random
from shutil import copytree

import pytest

from prima_act.benchmarks.final_power import EFFICIENCY, monte_carlo, prospective_protocol
from prima_act.benchmarks.planning_family import (CONTRASTS, STRATA, paired_outcome, prospective_family,
                                                 sample_family, verify_family_result)
from prima_act.benchmarks.statistics import paired_primary
from prima_act.wire import digest, encode, read_json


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


def test_guarded_v3_planning_preserves_totally_missing_campaigns_and_unknown_truth():
    design = dict(seed=17, trials=4, bootstrap_draws=80, family_size=2, planned_blocks=6, available_blocks=5,
                  minimum_independent_blocks=5, block_size=8, seconds_per_arm_offer=60,
                  mixture={"even": 0.5, "odd": 0.5}, decision_rule="guarded-v3")
    scenario = dict(id="missing", effect=0.05, discordance=0.2, correlation=0, cost_ratio=0.8,
                    missing_pair=1, missing_cost=0, semantic_harm=0, operational_failure=0, ambiguous_publication=0)
    report = prospective_protocol(dict(schema=2, id="v3-fixture", design=design, scenarios=[scenario,
        dict(scenario, id="unknown-truth", missing_pair=0, ambiguous_publication=1)]))
    missing, unresolved = report["outcomes"]
    assert missing["prescheduled_pairs"] == missing["missing_pairs"] == missing["unresolved_strict_pairs"] == 384
    assert unresolved["missing_pairs"] == 64 < unresolved["unresolved_strict_pairs"] <= 384
    for outcome in (missing, unresolved):
        assert outcome["decision_rejections"]["unresolved_paired_strict_outcomes"] == 8
        assert outcome["rates"]["any_claim"]["events"] == 0


def test_shared_control_preserves_conditional_marginals_and_cost_identity():
    rng = Random(128)
    effects = dict(zip(CONTRASTS, (0.03, 0.05, -0.02, 0.05), strict=True))
    sample = [paired_outcome(rng, effects, 0.2, 1) for _ in range(25_000)]
    for arm, effect in effects.items():
        delta = sum(int(after[arm]) - int(before) for before, after in sample) / len(sample)
        discordance = sum(after[arm] != before for before, after in sample) / len(sample)
        assert delta == pytest.approx(effect, abs=0.008)
        assert discordance == pytest.approx(0.2, abs=0.008)
    assert all(row["independent"] == row["retrieval_only"] for _, row in sample)
    scenario = dict(available_blocks=3, effects=effects, discordance=0.2, within_block=0.15, shared_transition=1,
        block_loss=0, missing_pair=0, missing_cost=0, semantic_harm=0, operational_failure=0,
        cost_ratios=dict.fromkeys(CONTRASTS, 1))
    cells, observed = sample_family(rng, {"block_size": 8}, scenario)
    assert observed == 24 and all(cells[arm][0] is cells["coupled"][0] for arm in CONTRASTS)


def test_shared_simulation_does_not_replace_missing_histories_with_arm_repeats():
    design = dict(seed=51, trials=4, bootstrap_draws=160, planned_blocks=5, minimum_independent_blocks=5,
                  block_size=4, mixture=dict.fromkeys(STRATA, 0.25), seconds_per_arm_offer=60)
    scenario = dict(id="short", available_blocks=4, effects=dict.fromkeys(CONTRASTS, 0.15), discordance=0.2,
        within_block=0, shared_transition=1, block_loss=0, missing_pair=0, missing_cost=0, semantic_harm=0,
        operational_failure=0, cost_ratios=dict.fromkeys(CONTRASTS, 0.6))
    protocol = dict(schema=3, id="fixture", design=design, scenarios=[scenario])
    result = prospective_family(protocol)
    row, = result["outcomes"]
    assert row["prescheduled_pairs"] == 320 and row["missing_pairs"] == 64
    assert row["rates"]["any_claim"]["events"] == 0 and row["observed_histories"] == 64
    assert result["expected_model_hours_per_family"] == pytest.approx(100 / 60)
    assert prospective_family(protocol) == result
    verify_family_result(protocol, result)
    row["missing_pairs"] -= 1
    with pytest.raises(ValueError, match="inconsistent coverage"):
        verify_family_result(protocol, result)


def test_shared_guarded_v3_counts_connected_histories_and_unresolved_pairs():
    design = dict(seed=51, trials=4, bootstrap_draws=160, planned_blocks=6, minimum_independent_blocks=6,
                  block_size=4, mixture=dict.fromkeys(STRATA, 0.25), seconds_per_arm_offer=60, decision_rule="guarded-v3")
    scenario = dict(id="repeated", available_blocks=6, history_repeats=2, ambiguous_publication=0,
                    effects=dict.fromkeys(CONTRASTS, 0.15), discordance=0.2, within_block=0, shared_transition=1,
                    block_loss=0, missing_pair=0, missing_cost=0, semantic_harm=0, operational_failure=0,
                    cost_ratios=dict.fromkeys(CONTRASTS, 0.6))
    protocol = dict(schema=3, id="fixture", design=design, scenarios=[scenario,
        dict(scenario, id="unknown", available_blocks=4, history_repeats=1, ambiguous_publication=1)])
    result = prospective_family(protocol)
    repeated, unknown = result["outcomes"]
    assert repeated["observed_connected_block_range"] == [3, 3]
    assert repeated["missing_pairs"] == repeated["unresolved_strict_pairs"] == 0
    assert repeated["decision_rejections"]["insufficient_prospectively_justified_independent_blocks"] == 16
    assert unknown["observed_connected_block_range"] == [4, 4]
    assert unknown["missing_pairs"] == 128 < unknown["unresolved_strict_pairs"]
    assert repeated["rates"]["any_claim"]["events"] == unknown["rates"]["any_claim"]["events"] == 0
    verify_family_result(protocol, result)
    repeated["unresolved_strict_pairs"] = repeated["prescheduled_pairs"] + 1
    with pytest.raises(ValueError, match="strict coverage"):
        verify_family_result(protocol, result)


def test_final_release_rejects_a_resealed_unreaped_simulation(tmp_path, monkeypatch):
    project = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(project / "tools"))
    from verify_final_release import SHARED_EXECUTION, verify, verify_private_replay

    release = tmp_path / "release"
    copytree(project / "benchmark-readiness/20261205-final-engineering", release)
    manifest_path = release / "manifest.json"
    assert verify(release, project, digest(manifest_path.read_bytes()))["outer_digest"] == "PASS"
    bad_archive = tmp_path / "untrusted.zip"
    bad_archive.write_bytes(b"untrusted transport")
    with pytest.raises(ValueError, match="archive SHA-256 differs"):
        verify_private_replay(release, bad_archive, tmp_path / "absent-development")
    execution_path = release / SHARED_EXECUTION
    altered = encode(read_json(execution_path.read_bytes()) | {"remaining_job_processes": 1})
    execution_path.write_bytes(altered)
    manifest = read_json(manifest_path.read_bytes())
    manifest["files"][SHARED_EXECUTION] = {"bytes": len(altered), "sha256": digest(altered)}
    manifest_path.write_bytes(encode(manifest))
    with pytest.raises(ValueError, match="execution receipt differs"):
        verify(release, project)


def test_final_release_rejects_a_resealed_guarded_v3_smoke_claim(tmp_path, monkeypatch):
    project = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(project / "tools"))
    from verify_final_release import PRIMARY_SMOKE, verify

    release = tmp_path / "release"
    copytree(project / "benchmark-readiness/20261205-final-engineering", release)
    path = release / PRIMARY_SMOKE
    data = read_json(path.read_bytes())
    data["outcomes"][0]["unresolved_strict_pairs"] = 1
    altered = encode(data)
    path.write_bytes(altered)
    manifest_path = release / "manifest.json"
    manifest = read_json(manifest_path.read_bytes())
    manifest["files"][PRIMARY_SMOKE] = {"bytes": len(altered), "sha256": digest(altered)}
    manifest_path.write_bytes(encode(manifest))
    with pytest.raises(ValueError, match="differs from the frozen simulation"):
        verify(release, project)


def test_final_release_rejects_a_resealed_versionqa_domain_swap(tmp_path, monkeypatch):
    project = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(project / "tools"))
    from verify_final_release import verify

    release = tmp_path / "release"
    copytree(project / "benchmark-readiness/20261205-final-engineering", release)
    inventory_path = release / "inventory.json"
    inventory = read_json(inventory_path.read_bytes())
    preflight = inventory["external_preflight"]
    software, legal = "VersionQA Software", "VersionQA Legal"
    preflight[software], preflight[legal] = preflight[legal], preflight[software]
    changed = encode(inventory)
    inventory_path.write_bytes(changed)
    manifest_path = release / "manifest.json"
    manifest = read_json(manifest_path.read_bytes())
    manifest["files"]["inventory.json"] = {"bytes": len(changed), "sha256": digest(changed)}
    manifest_path.write_bytes(encode(manifest))
    with pytest.raises(ValueError, match="contradict the pinned acquisition"):
        verify(release, project)


def test_operating_exhibits_preserve_unmeasured_conditions_and_bind_their_data(tmp_path, monkeypatch):
    project = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(project / "tools"))
    from operating_exhibits import DATA, FIGURE, OBSERVATIONS, csv_bytes, observations, render, verify

    release = tmp_path / "copied-release"
    copytree(project / "benchmark-readiness/20261205-final-engineering", release)
    payload = observations(project, release)
    open_loop = [row for row in payload["rows"] if row["endpoint"] == "open_loop"]
    measured = [row for row in open_loop if row["status"] == "observed"]
    future = [row for row in open_loop if row["status"] == "unsigned template only"]
    assert len(measured) == len(future) == 6 and sum(row["offered"] for row in measured) == 12
    assert all("offered" not in row and row["deadline_multiple"] != 1 for row in future)
    (release / OBSERVATIONS).write_bytes(encode(payload))
    (release / DATA).write_bytes(csv_bytes(payload["rows"]))
    render(release / FIGURE, payload)
    verify(release, project)
    (release / DATA).write_bytes(b"changed evidence row")
    with pytest.raises(ValueError, match="operating exhibit data does not reproduce"):
        verify(release, project)
