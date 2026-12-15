from pathlib import Path
from types import SimpleNamespace

import pytest

from prima_act.benchmarks import campaign
from prima_act.benchmarks.local_preflight import native_probe, storage_probe
from prima_act.benchmarks.quick_plan import compatible_timings
from prima_act.benchmarks.quick_process import NS, duration_ns, provider_deadline, shortfall_seconds
from prima_act.native import Native
from prima_act.wire import read_json


ROOT = Path(__file__).resolve().parents[1]


def test_isolated_native_probe_uses_the_actual_library_and_rejects_an_incompatible_file(tmp_path, monkeypatch):
    assert Path(native_probe(None, ROOT)["path"]) == Path(Native().lib._name)
    library = Path(Native().lib._name).resolve()
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("PYTHONPATH", "src")
    assert Path(native_probe(library, tmp_path)["path"]) == library
    foreign = tmp_path / "unusable.dll"
    foreign.write_bytes(b"fixture")
    with pytest.raises(ValueError, match="Rebuild Release"):
        native_probe(foreign, ROOT)


def test_storage_probe_distinguishes_atomic_write_from_hard_link_denial(tmp_path, monkeypatch):
    def no_links(*_):
        raise PermissionError("unsupported hard links")

    monkeypatch.setattr("prima_act.benchmarks.local_preflight.os.link", no_links)
    assert storage_probe(tmp_path, cache=True)["hard_links"] is False
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="additional free bytes"):
        storage_probe(tmp_path, 10**30)


@pytest.mark.parametrize(("difference", "extra"), [(1, 1), (0, 0), (-1, 0)])
def test_dispatch_rounding_and_provider_conversion(difference, extra):
    requirement = duration_ns(1.000000001)
    assert requirement == NS + 1
    assert shortfall_seconds(requirement, requirement - difference) == extra
    assert provider_deadline("1970-01-01T00:00:10Z", lambda: 2 * NS, lambda: 4 * NS) == 8 * NS
    with pytest.raises(ValueError, match="explicit UTC"):
        provider_deadline("1970-01-01T00:00:10", lambda: 0)


@pytest.mark.parametrize(("delay", "mode", "expected"), [(0, "time", "FIXTURE_ONLY"), (-1, "time", "FIXTURE_ONLY"),
    (1, "time", "OMITTED_BUDGET"), (0, "disk", "BLOCKED"), (0, "cancel", "NOT_RUN")])
def test_qualification_rechecks_whole_unit_after_checkpoint(tmp_path, monkeypatch, delay, mode, expected):
    out = tmp_path / "run"
    clock = [0]
    launches = []
    budget = 90
    plan = campaign.qualification_plan(ROOT, out, {}, budget, ["B03"])
    race = next(row for row in plan["rows"] if row["route"] == "B03")
    exact = (budget - plan["finalization_reserve_seconds"]) * NS - race["admission"]["required_ns"]
    write = campaign.durable_json

    def checkpoint(path, value):
        write(path, value)
        if any(row["status"] == "RUNNING" for row in value.get("rows", ())):
            clock[0] = exact + delay
            if mode == "cancel":
                (out / "stop.request").touch()

    def free(_):
        return SimpleNamespace(free=0 if mode == "disk" and clock[0] else 2**32)

    def launch(command, deadline, log, *, usage, **_):
        launches.append(deadline)
        usage["remaining_job_processes"] = 0
        return 0

    monkeypatch.setattr(campaign, "durable_json", checkpoint)
    monkeypatch.setattr(campaign, "disk_usage", free)
    monkeypatch.setattr(campaign, "route_native", lambda *_: None)
    monkeypatch.setattr(campaign, "route_receipt", lambda *_, **__: dict(receipt="fixture", receipt_sha256="pin"))
    status = campaign.qualify(0, ROOT, out, {}, budget, routes=["B03"], clock=lambda: clock[0], launch=launch)
    receipt = read_json((out / "status.json").read_bytes())
    row = next(item for item in receipt["rows"] if item["route"] == "B03")
    assert row["status"] == expected
    assert len(launches) == (expected == "FIXTURE_ONLY")
    assert status == (124 if mode == "cancel" else 3)
    if expected == "OMITTED_BUDGET":
        assert row["additional_work_seconds_at_dispatch"] == 1
        assert row["minimum_additional_seconds"] is None and "-Mode Plan" in row["followup"]["plan_command"]
    if expected == "BLOCKED":
        assert "1 additional free bytes" in row["reason"]


def test_split_qualification_extends_real_dispatch_once(tmp_path, monkeypatch):
    deadlines = []

    def launch(command, deadline, log, *, usage, **kwargs):
        deadlines.append(deadline)
        assert campaign.SPLIT_TIMING not in kwargs["env"]
        usage["remaining_job_processes"] = 0
        return 0

    monkeypatch.setattr(campaign, "route_native", lambda *_: None)
    monkeypatch.setattr(campaign, "route_receipt", lambda *_, **__: dict(receipt="fixture", receipt_sha256="pin"))
    monkeypatch.setenv(campaign.SPLIT_TIMING, "1")
    for name in ("split", "ordinary"):
        campaign.qualify(0, ROOT, tmp_path / name, {}, 90, routes=["B03"], clock=lambda: 0, launch=launch)
    assert deadlines == [36 * NS, 30 * NS]


def test_sparse_and_partial_timings_cannot_replace_the_safety_floor():
    host = dict(cpu="fixture", windows="fixture", logical_processors=1, ram_total_bytes=1, gpu=[])
    fingerprint = dict(host=host, code="a" * 40, working_source_sha256="b" * 64)

    def summary(elapsed, status="complete/audited"):
        return dict(fingerprint=fingerprint, timings=[dict(id="B00", status=status, coverage="full",
                                                           elapsed_seconds=elapsed, planned=1)])

    prior = compatible_timings([summary(30), summary(40), summary(900, "partial"), summary("broken")], fingerprint)
    assert prior == {"B00": 40}
    assert campaign.forecast(campaign.V2_STAGES[0], prior)["projected_seconds"] == 480


def test_partition_followup_excludes_already_verified_complete_corpora():
    row = dict(route=campaign.BEIR_SWEEP, verified_units=["scifact"], admission={"partition_units": [
        dict(id="scifact", bundled_child_seconds=4000),
        dict(id="nfcorpus", bundled_child_seconds=5500), dict(id="fiqa", bundled_child_seconds=6500)]})
    followup = campaign.row_followup(row)
    assert followup["operator_overrides"] == {"beir_sweep": {"corpora": ["nfcorpus", "fiqa"]}}
    assert followup["budget_seconds"] == 12705
