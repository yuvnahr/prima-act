from pathlib import Path
from types import SimpleNamespace

import pytest

from prima_act.benchmarks import local_preflight
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.quick_process import NS
from prima_act.benchmarks.resource_profile import load_profiles, observed_resources, profile_subject


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_incremental_storage_groups_actual_mount_and_margins_once(tmp_path, monkeypatch, delta):
    locations = [("output", tmp_path / "out", 125), ("temporary", tmp_path / "temp", 40),
                 ("cache", tmp_path / "cache", 85)]
    monkeypatch.setattr(local_preflight, "disk_usage", lambda _: SimpleNamespace(free=250 + delta))
    volume, = local_preflight.storage_volumes(locations)
    assert volume["required_incremental_bytes"] == 250
    assert volume["additional_free_bytes"] == max(0, -delta)
    if delta < 0:
        with pytest.raises(ValueError, match="needs 1 additional free bytes"):
            local_preflight.require_storage([volume])
    else:
        assert local_preflight.require_storage([volume]) == [volume]


@pytest.mark.parametrize("operation", ["write", "rename"])
def test_atomic_storage_probe_fails_closed_and_removes_probe_file(tmp_path, monkeypatch, operation):
    def fail(*_args, **_kwargs):
        raise OSError(f"simulated {operation} refusal")

    monkeypatch.setattr(Path, "open" if operation == "write" else "replace", fail)
    with pytest.raises(ValueError, match="cannot write and atomically rename"):
        local_preflight.storage_probe(tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("elapsed", [80 * NS, 100 * NS, 100 * NS + 1])
def test_pinned_complete_profile_prices_cold_work_under_fixed_cap(tmp_path, elapsed):
    paths = {"output": tmp_path / "out", "temporary": tmp_path / "temp"}
    identity, workload, inputs = {"host": "fixture"}, {"work": 21}, {"manifest": "fixture"}
    subject = profile_subject(identity, workload, inputs, paths)
    row = dict(subject_sha256=subject, status="complete/audited", start_basis="cold-uncached",
               coverage="complete_unit", imported_units=0,
               duration_ns=elapsed, evidence_sha256="a" * 64,
               storage={"output": dict(trace=101, logs=2, checkpoint=4), "temporary": dict(temporary=8)})
    file = tmp_path / "trusted.json"
    write_json(file, dict(schema=1, work={"B02": row}))
    profiles = load_profiles(file, file_hash(file))
    estimated = observed_resources(profiles, "B02", identity=identity, workload=workload, inputs=inputs,
                                   paths=paths, cap_ns=120 * NS)
    assert estimated["reason_code"] == ("priced" if elapsed <= 100 * NS else "approval_required")
    assert estimated["required_incremental_bytes"][0][2] == 158
    assert estimated["required_ns"] >= 120 * NS
    for change in ({"status": "resumed"}, {"imported_units": 6}, {"start_basis": "warm"}, {"duration_ns": True},
                   {"subject_sha256": "b" * 64}, {"storage": {"output": {"trace": 42}}}):
        bad = observed_resources({"B02": row | change}, "B02", identity=identity, workload=workload, inputs=inputs,
                                 paths=paths, cap_ns=120 * NS)
        assert bad["reason_code"] == "reprofile_required" and bad["required_incremental_bytes"] is None
