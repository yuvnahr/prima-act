from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from prima_act.benchmarks import vm_qualification as vm
from prima_act.benchmarks.data import write_json
from prima_act.benchmarks.quick_process import NS
from prima_act.wire import read_json


ROOT = Path(__file__).resolve().parents[1]
START = 1_800_000_000
UTC = datetime.fromtimestamp(START, timezone.utc).isoformat()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process tree cleanup")
def test_stall_and_restart(tmp_path):
    from prima_act.benchmarks.vm_checks import recovery

    result = recovery(tmp_path)
    assert result["retries"] == 1 and result["retained_head"] != result["head_sha256"]
    assert result["stall"]["remaining_job_processes"] == result["restart"]["remaining_job_processes"] == 0


def test_staged_storage_distinguishes_copies_and_links(tmp_path):
    import json
    import os
    from prima_act.benchmarks.vm_checks import staged_storage

    model = tmp_path / "model"
    model.write_bytes(b"1234")
    os.link(model, tmp_path / "linked")
    (tmp_path / "copy").write_bytes(model.read_bytes())
    manifest = tmp_path / "manifest"
    manifest.write_text(json.dumps(dict(models=dict(reader=dict(directory=".", files=dict.fromkeys(
        ["model", "linked", "copy"], "same"))))))
    config = dict(models=manifest, worker_python=model, library=model, sample=model, run_root=tmp_path, custody=tmp_path)
    sizes = staged_storage(config)
    assert sizes["model_bytes"] == 8 and sizes["unique_model_bytes"] == sizes["duplicate_model_bytes"] == 4
    assert len({v["volume"] for v in sizes["mounts"].values()}) == 1


def test_incompatible_device_and_silent_fallback(tmp_path):
    from types import SimpleNamespace
    from prima_act.benchmarks.vm_checks import exercise, validate_device

    info = dict(gpu=[dict(name="NVIDIA L4", total_mib=23034, driver="fixture")],
                logical_processors=8, ram_total_bytes=32 * 1024**3)
    validate_device(info)
    for bad in ([], [dict(name="TPU")], info["gpu"] * 2):
        with pytest.raises(ValueError, match="L4"):
            validate_device(info | dict(gpu=bad))
    with pytest.raises(ValueError, match="CUDA"):
        exercise(SimpleNamespace(provenance=dict(runtime={"device": "cpu"})), {}, tmp_path)


def test_cold_and_warm_gpu_evidence_and_reopen(tmp_path):
    from prima_act.benchmarks.vm_checks import exercise

    class LocalCallbacks:
        provenance = dict(runtime=dict(python="3.10.11", torch="fixture", transformers="fixture",
                                       cuda="fixture", gpu="NVIDIA L4", memory_bytes=24 * 1024**3))
        start_seconds = 0.1
        compute = {}
        cuda_ns = 1

        def call(self, name, **kw):
            return dict(dense_index_profile={"dimension": 4}, index=2, rank=[[0, 1], [1, 0]],
                        retain=0, dump_index_vectors="vector", restore_index_vectors=2)[name]

        def rerank(self, question, texts):
            return [1, 0]

        def generate(self, prompt, limit):
            return dict(cuda_stream_ns=self.cuda_ns, peak_gpu_bytes=5, output_tokens=1, text="sample")

        def entailment(self, premise, claims):
            return [0.5]

    worker = LocalCallbacks()
    data = dict(question="synthetic", texts=["first", "second"])
    result = exercise(worker, data, tmp_path)
    assert [row["mode"] for row in result["samples"]] == ["cold", "warm"]
    worker.cuda_ns = 0
    folder = tmp_path / "cpu"
    folder.mkdir()
    with pytest.raises(ValueError, match="GPU callback"):
        exercise(worker, data, folder)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows rehearsal watchdog")
def test_offline_windows_rehearsal(tmp_path):
    from datetime import timedelta

    now = datetime.now(timezone.utc) - timedelta(seconds=5)
    common = session() | dict(start_utc=now.isoformat())
    name = common["study"]
    archives, pins, heads = [], [], []
    for side in "AB":
        base = tmp_path / f"host {side} Δ"
        base.mkdir()
        config = dict(side=side, offline_demo=True, session=common, run_root=str(base / "runs" / name),
                      custody=str(base / "anchors" / name), minimum_free_bytes=64 * 1024**2,
                      provider_stop_utc=(now + timedelta(hours=1)).isoformat())
        path = base / "bootstrap.json"
        write_json(path, config)
        command = [shutil.which("powershell"), "-NoProfile", "-File", str(ROOT / f"Run-PrimaAct-{side}.ps1"),
                   "-ControllerPython", sys.executable, "-Profile", vm.PROFILE, "-Config", str(path),
                   "-ProgressMode", "Plain", "-SplitDigest", vm.hash_json(config)]

        def invoke(*args, code=0):
            result = subprocess.run([*command, *args], capture_output=True, timeout=100)
            folder = Path(config["run_root"])
            assert result.returncode == code, (result.stderr[-900:], result.stdout[-500:],
                [log.read_bytes()[-800:] for log in folder.glob("*/watchdog/*.log")])
            return read_json(result.stdout) if result.stdout else None

        invoke("-Mode", "Run", code=2)
        assert not Path(config["run_root"]).exists()
        if side == "A":
            from time import monotonic, sleep

            running = subprocess.Popen([*command, "-Mode", "Run", "-EnableVmQualification"],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            deadline = monotonic() + 25
            anchor = Path(config["custody"])
            while not (anchor / "000000001.json").exists() and monotonic() < deadline and running.poll() is None:
                sleep(0.05)
            assert invoke("-Mode", "Stop")["state"] == "stop requested"
            stdout, stderr = running.communicate(timeout=30)
            assert running.returncode in {3, 124}, stderr
            assert b"queue" in stderr and b"Benchmark ETA" in stderr
            interrupted = read_json(stdout)
            assert interrupted["state"] == "INCOMPLETE" and interrupted["sealed"] < 7
            invoke("-Mode", "Resume", "-EnableVmQualification", "-TrustedDigest", "0" * 64, code=2)
            result = invoke("-Mode", "Resume", "-EnableVmQualification", "-TrustedDigest", interrupted["head_sha256"])
        else:
            result = invoke("-Mode", "Run", "-EnableVmQualification")
        assert result["state"] == "SEALED" and result["sealed"] == 7
        assert result["vm_qualified"] is False and result["offline_demo"]
        assert invoke("-Mode", "Status", "-Watch")["head_sha256"] == result["head_sha256"]
        head = result["head_sha256"]
        archive = base / "return.zip"
        assert invoke("-Mode", "Verify", "-TrustedDigest", head)["state"] == "VERIFIED"
        proof = invoke("-Mode", "Export", "-TrustedDigest", head, "-RestrictedDestination", str(archive))
        archives.append(str(archive))
        pins.append(proof["archive_sha256"])
        heads.append(head)
    from prima_act.benchmarks.vm_archive import reconcile
    from time import monotonic_ns

    target = tmp_path / "verdict.json"
    args = dict(SessionPath=archives, SessionDigest=pins, SideHeadDigest=heads,
                SplitDigest=vm.hash_json(common), Destination=str(target))
    assert reconcile(config, args | dict(SessionPath=archives[:1]), monotonic_ns()) == 3
    assert not target.exists()
    other = common | dict(study=name + "-other")
    with pytest.raises(ValueError, match="session"):
        reconcile(dict(session=other), args | dict(SplitDigest=vm.hash_json(other)), monotonic_ns())
    with pytest.raises(ValueError, match="wrong VM return"):
        reconcile(config, args | dict(SessionPath=archives[::-1], SessionDigest=pins[::-1],
                                      SideHeadDigest=heads[::-1]), monotonic_ns())
    assert reconcile(config, args, monotonic_ns()) == 3
    report = read_json(target.read_bytes())
    assert report["analysis"]["strict"] == 18 and not report["vm_qualified"]
    assert report["metrics"]["A"]["callback_cycles"] == 0
    assert report["metrics"]["B"]["archive_bytes"] == Path(archives[1]).stat().st_size
    assert report["summed_vm_hours_through_seal"] > 0
    assert report["software_validation"] == "PASS" and target.with_suffix(".md").exists()
    with Path(archives[1]).open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        reconcile(config, args, monotonic_ns())


def test_disjoint_real_adapter_reconstruction(tmp_path):
    from prima_act.benchmarks import vm_science

    folders = {side: tmp_path / side for side in "AB"}
    for side, folder in folders.items():
        folder.mkdir()
        assert vm_science.capture(folder, side, None)["strict"] == 9
    assert vm_science.combine(folders, tmp_path)["strict"] == 18
    with pytest.raises(ValueError, match="wrong synthetic"):
        vm_science.combine(dict.fromkeys("AB", folders["A"]), tmp_path)


def session(limit=3600):
    return dict(schema=1, study="vm-qualification-test", start_utc=UTC, limit_seconds=limit, skew_ms=0)


@pytest.mark.parametrize("age,limit", [(3700, 3600), (1, 359)])
def test_vm_refuses_before_initialization(tmp_path, age, limit):
    from datetime import timedelta
    from time import monotonic_ns

    start = datetime.now(timezone.utc) - timedelta(seconds=age)
    window = session(limit) | dict(start_utc=start.isoformat())
    run, custody = (tmp_path / key / window["study"] for key in ("runs", "custody"))
    config = dict(session=window, side="A", offline_demo=True, run_root=str(run), custody=str(custody),
                  minimum_free_bytes=67108864, provider_stop_utc=(start + timedelta(hours=2)).isoformat())
    path = tmp_path / "bootstrap.json"
    write_json(path, config)
    args = dict(Config=str(path), Mode="Run", SplitDigest=vm.hash_json(config), EnableVmQualification=True)
    with pytest.raises(ValueError, match="side bootstrap"):
        vm.dispatch(ROOT, "B", args, monotonic_ns())
    assert vm.dispatch(ROOT, "A", args, monotonic_ns()) == 3
    assert not run.exists() and not custody.exists()
    with pytest.raises(ValueError, match="session"):
        vm.plan(window | dict(unreviewed=True), "A")


@pytest.mark.parametrize("seconds", [1, 3599, 3600, 3601, 7200])
def test_immutable_window_charges_wrapper_wait_and_reboot(seconds):
    state = session(seconds)
    now = [100 * NS, START * NS + 100_000_000]
    clock = lambda: now[0]
    wall = lambda: now[1]
    timer = vm.Window(state, now[0] - 100_000_000, clock=clock, wall=wall)
    assert timer.remaining() == seconds * NS - 100_000_000
    now[0] += 200_000_000
    assert timer.remaining() == seconds * NS - 300_000_000
    snapshot = timer.snapshot()
    now[:] = [NS, START * NS + 600_000_000]
    restored = vm.Window(state, NS - 10, prior=snapshot, clock=clock, wall=wall)
    assert restored.remaining() == seconds * NS - 600_000_000
    now[0] += restored.remaining() - 1
    assert restored.remaining() == 1
    now[0] += 1
    assert restored.remaining() == 0
    now[0] += 1
    assert restored.remaining() == 0
    with pytest.raises(ValueError, match="window"):
        vm.Window(session(7200 if seconds != 7200 else 3600), NS, prior=snapshot, clock=clock, wall=wall)


def test_provider_skew_and_rollback():
    timer = vm.Window(session() | dict(skew_ms=500), 0, clock=lambda: NS,
                      wall=lambda: (START + 2) * NS, provider_ns=(START + 20) * NS)
    assert timer.remaining() == 17_500_000_000
    with pytest.raises(ValueError, match="clock"):
        vm.Window(timer.session, 0, prior=timer.snapshot(), clock=lambda: NS, wall=lambda: START * NS)


@pytest.mark.parametrize("seconds", [0, True, 7201, 3600.5])
def test_window_rejects_invalid_caps(seconds):
    with pytest.raises(ValueError):
        vm.plan(session(seconds), "A")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
def test_short_plan_wrappers_do_not_need_production_approval(tmp_path):
    config = tmp_path / "bootstrap Δ.json"
    write_json(config, dict(session=session()))
    plans = []
    for side in "AB":
        command = [shutil.which("powershell"), "-NoProfile", "-File", str(ROOT / f"Run-PrimaAct-{side}.ps1"),
                   "-ControllerPython", sys.executable, "-Profile", "vm-qualification-v1", "-Mode", "Plan",
                   "-Config", str(config), "-ProgressMode", "Off"]
        result = subprocess.run(command, capture_output=True, timeout=20)
        assert result.returncode == 0, result.stderr
        report = read_json(result.stdout)
        assert report["side"] == side and report["limit_seconds"] == 3600
        assert len(report["stages"]) == 7 and report["protected_authorized"] is False
        plans.append(report["session_sha256"])
        assert subprocess.run(command + ["-BudgetSeconds", "7201"], capture_output=True, timeout=20).returncode == 2
    assert plans[0] == plans[1]
