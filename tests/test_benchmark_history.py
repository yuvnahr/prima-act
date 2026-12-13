from collections import Counter
import json
from pathlib import Path

import pytest

from prima_act.benchmarks import campaign
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.quick import prior_summaries
from prima_act.benchmarks.quick_plan import compatible_timings


HOST = dict(cpu="fixture", windows="fixture", logical_processors=2, ram_total_bytes=64, gpu=[])
FINGERPRINT = dict(host=HOST, code="1" * 40, working_source_sha256="2" * 64)
ROOT = Path(__file__).resolve().parents[1]


def fixture_history(tmp_path):
    folder = tmp_path / "prior"
    receipt = folder / "B03" / "receipt.json"
    receipt.parent.mkdir(parents=True)
    write_json(receipt, dict(matrix_conditions=270, controls=9, stress={"offered": 2048}))
    row = dict(id="B03", status="complete/audited", coverage="full", planned=2048, elapsed_seconds=50,
               sha256=file_hash(receipt), artifact="B03/receipt.json")
    return folder, row


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), 0, -1, "4"])
def test_history_loader_keeps_valid_neighbor_with_checked_receipt(tmp_path, bad):
    folder, row = fixture_history(tmp_path)
    summary = dict(purpose="development_only", run_id=folder.name,
               fingerprint=FINGERPRINT, timings=[{k: v for k, v in row.items() if k != "id"},
                   row | {"elapsed_seconds": bad}, row | {"artifact": "../prior/B03/receipt.json"},
                   row | {"sha256": "0" * 64}, row])
    (folder / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    rejected = Counter()
    history = list(prior_summaries(tmp_path / "next", reject=lambda code: rejected.update([code])))
    assert compatible_timings(history, FINGERPRINT) == {"B03": 50}
    assert rejected == {"unknown-or-missing-stage": 1, "invalid-duration": 1, "artifact-identity-mismatch": 2}


def test_missing_identity_fields_never_match_even_with_same_shape(tmp_path):
    _, row = fixture_history(tmp_path)
    assert compatible_timings([dict(fingerprint={"x": 1}, timings=[row])], {"y": 2}) == {}
    assert compatible_timings([dict(fingerprint={"x": 1}, timings=[row])], {"x": 1}) == {}
    invalid = dict(fingerprint=FINGERPRINT, timings=[{key: value for key, value in row.items() if key != "id"}])
    assert compatible_timings([None, invalid, dict(timings="wrong")], FINGERPRINT) == {}


def test_slower_verified_fixture_changes_qualification_without_shrinking_work(tmp_path, monkeypatch):
    folder, row = fixture_history(tmp_path)
    write_json(folder / "summary.json", dict(purpose="development_only", run_id=folder.name,
               fingerprint=FINGERPRINT, timings=[row]))
    monkeypatch.setattr(campaign, "hardware", lambda: HOST | {"ram_available_bytes": 42})
    monkeypatch.setattr(campaign, "git_identity", lambda _: (FINGERPRINT["code"], FINGERPRINT["working_source_sha256"]))
    plan = campaign.qualification_plan(ROOT, tmp_path / "next", {"timing_history": tmp_path}, 49, ["B03"])
    race = next(row for row in plan["rows"] if row["route"] == "B03")
    assert race["allocated_seconds"] == 60
    assert race["followup"]["budget_seconds"] == 83
    assert race["status"] == "OMITTED_BUDGET" and race["command"][-1] == "2048"
