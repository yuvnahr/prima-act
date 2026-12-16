"""Only fabricated records and offline storage. No inference or deployment."""
import io
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from prima_act.benchmarks import input_split, input_steward, input_store, prepare_inputs as prep
from prima_act.benchmarks.vm_checks import sample
from prima_act.wire import digest, encode, read_json

ROOT = prep.ROOT
PIN = "a" * 64
OTHER = "b" * 64
FUTURE = "2099-10-01T00:00:00Z"


def test_package_and_recovery(tmp_path, monkeypatch):
    source = dict(passages=["synthetic one", "synthetic two", "synthetic one"], question="synthetic?")
    pool = input_store.save(tmp_path / "source", source)
    selected = input_steward.select(source)
    assert selected == input_steward.select(source | {"passages": source["passages"][::-1]})
    review = digest(encode(selected))
    recipe = dict(scope="qualification", expires=FUTURE, sample=dict(path=str(pool), sha256=input_store.sha(pool),
                  license="test", version="1"))
    settings = dict(minimum_free_bytes=5 << 20, session=dict(schema=1, study="vm-qualification-test",
                    start_utc="2099-09-30T23:00:00Z", skew_ms=123), provider_stop_utc=FUTURE, sample_sha256=review)
    for side in "AB":
        spec = dict(home=str(tmp_path / "host" / side), store=str(tmp_path / side), settings=settings)
        input_steward.package(recipe, tmp_path, side, spec, "revision", True)
    store = input_store.Store(str(tmp_path / "A"))
    key = read_json(next(tmp_path.glob("A-*.json")).read_bytes())["qualification"]["manifest_sha256"]
    assert not (tmp_path / "B" / key).exists()
    manifest = read_json((tmp_path / "A" / key).read_bytes())
    for scope, side, rev in (("benchmark", "A", "revision"), ("qualification", "B", "revision"),
                             ("qualification", "A", "wrong")):
        with pytest.raises(ValueError):
            prep.validate(manifest, scope, side, rev)
    with pytest.raises(ValueError, match="expired"):
        prep.validate(manifest | dict(expires="2000-01-01T00:00:00Z"), "qualification", "A", "revision")
    folder = tmp_path / "cache"
    args = (folder, manifest["files"], 1)
    with pytest.raises(ValueError, match="re-admit"):
        prep.stage(store, *args, frozen=[review])
    prep.stage(store, *args)
    path = folder / "exposed.json"
    assert sample(dict(sample=path, sample_sha256=review)) == selected
    assert set(selected) == {"purpose", "texts", "question"}
    assert path.read_bytes() == (tmp_path / "B" / review).read_bytes()
    path.unlink()
    prep.stage(store, *args)
    monkeypatch.setattr(store, "open", lambda *_: pytest.fail("duplicate download"))
    prep.stage(store, *args)
    cloud = input_store.Store("gs://fake-test-bucket/side", offline=True)
    prep.stage(cloud, *args)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs"):
        prep.stage(store, *args)
    path.unlink()
    with pytest.raises(ValueError, match="offline"):
        prep.stage(cloud, *args)


def test_interruption_access_hash_disk(tmp_path, monkeypatch):
    store = input_store.Store(str(tmp_path))
    path = tmp_path / "received"
    monkeypatch.setattr(input_store, "sleep", lambda _: None)
    attempts = []

    class Interrupted(io.BytesIO):
        def read(self, n):
            if self.tell():
                raise ConnectionResetError()
            return super().read(n)

    def stream(_):
        attempts.append(1)
        return Interrupted(b"a") if len(attempts) == 1 else io.BytesIO(b"abc")

    monkeypatch.setattr(store, "open", stream)
    with pytest.raises(ValueError):
        store.get("item", path, PIN, 3)
    assert len(attempts) == 2 and not list(tmp_path.iterdir())
    monkeypatch.setattr(store, "open", lambda _: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError):
        store.get("item", path, PIN, 3)
    monkeypatch.setattr(input_store.shutil, "disk_usage", lambda _: SimpleNamespace(free=2))
    with pytest.raises(ValueError, match="disk"):
        store.get("item", path, PIN, 3)


def test_peer_checks(tmp_path, monkeypatch):
    own = dict(side="A", installation=PIN, match={"session": PIN}, config=PIN)
    peer = dict(side="B", installation=OTHER, match=own["match"], config=OTHER)
    prep.compare(own, peer, OTHER)
    for field in (dict(installation=PIN), dict(match={"session": OTHER}), dict(side="A"), dict(config=PIN)):
        with pytest.raises(ValueError):
            prep.compare(own, peer | field, OTHER)
    cfg = dict(session=dict(start_utc=FUTURE, skew_ms=50), publish=str(tmp_path / "A"),
               peer=str(tmp_path / "B"), peer_config_sha256=OTHER)
    clock = [prep.utc(FUTURE) - 2]
    monkeypatch.setattr(prep.time, "time", lambda: clock[0])
    monkeypatch.setattr(prep.time, "sleep", lambda n: clock.__setitem__(0, clock[0] + n))
    with pytest.raises(ValueError, match="peer unavailable"):
        prep.handshake(cfg, "A", tmp_path, own, False)


def test_scoped_split_admission(tmp_path, monkeypatch):
    split = input_split.split
    monkeypatch.setattr(split, "source_state", lambda _: {})
    plan = dict(source={}, execution_contract=split.EXECUTION_CONTRACT, gates=[], synthetic=False,
                profiles={"A": {"common_assets": []}}, assets={PIN: {"source_sha256": OTHER}},
                feasibility={"assignments": {"foo": ["A"]}},
                units={"foo": dict(alias=None, label="fixture", route="B03", assets=[PIN], coordinates={})})
    cfg = dict(action=dict(Mode="Run", WorkId="foo", BudgetSeconds=60), expires=FUTURE)
    files = {"assets/test": dict(sha256=PIN, release="runner-A", source=OTHER)}
    ops = {"foo": dict(max_seconds=60)}
    assert input_split.authorize(plan, "A", cfg, files, ops) == files
    for changes in ({"assets/future": dict(sha256=OTHER)}, {"assets/truth": files["assets/test"]},
                    {"assets/test": files["assets/test"] | dict(release="runner-B")}):
        with pytest.raises(ValueError):
            input_split.authorize(plan, "A", cfg, files | changes, ops)
    with pytest.raises(ValueError):
        input_split.authorize(plan, "A", cfg, files, {})
    with pytest.raises(ValueError):
        input_split.authorize(plan, "A", cfg, files, {"foo": dict(max_seconds=59)})
    with pytest.raises(ValueError):
        input_split.authorize(plan, "A", cfg | {"action": cfg["action"] | dict(BudgetSeconds=901)},
                              files, {"foo": dict(max_seconds=901)})


@pytest.mark.skipif(os.name != "nt" or not (ROOT / ".git").exists(), reason="Windows full checkout")
def test_windows_wrappers_read_only(tmp_path):
    revision = prep.release()
    path = input_store.save(tmp_path / "wrong.json", {scope: dict(side="C", revision=revision)
                            for scope in ("qualification", "benchmark")})
    for script in ("Prepare-Qualification", "Prepare-Benchmark-A", "Prepare-Benchmark-B", "Verify-Qualification"):
        command = ["powershell.exe", "-NoProfile", "-File", ROOT / (script + ".ps1"), "-Reference", path,
                   "-Python314", sys.executable, "-CheckOnly", "-Offline"]
        if script == "Prepare-Qualification":
            command.extend(["-Side", "A"])
        result = subprocess.run(command, capture_output=True, timeout=30)
        assert result.returncode == 2 and b"reference side" in result.stdout, result
    assert list(tmp_path.iterdir()) == [path]
    config = input_store.save(tmp_path / "session.json", {"session": dict(schema=1, study="vm-qualification-test",
                               start_utc=FUTURE, skew_ms=5, limit_seconds=3600)})
    plan = prep.invoke("B", dict(Mode="Plan", Config=str(config), ControllerPython=sys.executable,
                       Profile=prep.PROFILE, BudgetSeconds=3600))
    assert plan["side"] == "B" and not plan["protected_authorized"]



def test_expected_fresh_plan_pins(tmp_path):
    settings = dict(custody=str(tmp_path / "custody"), minimum_free_bytes=4 << 20,
                    session=dict(schema=1, start_utc=FUTURE, study="vm-qualification-plan", skew_ms=0),
                    sample_sha256=OTHER, provider_stop_utc=FUTURE)
    roles = {side: dict(settings=settings, compiler_sha256=PIN) for side in "AB"}
    home = tmp_path / "runtime"
    refs = {side: dict(home=str(home), manifest_sha256=OTHER) for side in roles}
    pins = input_steward.planned_configs(roles, refs)
    assert pins["A"] != pins["B"]
    record = dict(native_library=str(home / "runs/bootstrap/native-AAAAAAAAAAAA/libprima_act_native.dll"),
                  worker=dict(executable=str(home / ".model-venv/Scripts/python.exe")),
                  inputs=dict(model=str(home / "data/models/models-cuda.json")))
    config = prep.qualification_config("A", home, home / "packages" / OTHER, settings, record)
    assert pins["A"] == digest(encode(config))
    assert config["session"]["limit_seconds"] == 3600 and config["offline_demo"] is False
    assert pins["A"] != digest(encode(config | dict(sample_sha256=PIN)))


def test_fixture_time_stays_inside_work_window(tmp_path, monkeypatch):
    from prima_act.benchmarks.quick import Scheduler
    from prima_act.benchmarks.quick_process import NS

    run = tmp_path / "run"
    run.mkdir()
    args = SimpleNamespace(run=run, budget=840, entered=0, frequency=NS, root=tmp_path,
                           wheelhouse=None, controller="python", fixtures_only=True)
    scheduler = Scheduler(args, [], clock=lambda: 0)
    limits = {}

    def record(name, command, seconds, **kwargs):
        limits[name] = seconds
        scheduler.rows[name] = dict(status="blocked")

    monkeypatch.setattr(scheduler, "run_stage", record)
    scheduler.short_cpu(scheduler.forecast({}), dict(git=True, compiler=True), True)
    assert limits["B00"] > 576 and limits["B00"] + limits["B03"] < scheduler.seconds_left()
