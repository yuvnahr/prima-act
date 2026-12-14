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
