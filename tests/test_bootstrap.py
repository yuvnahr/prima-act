import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from prima_act.benchmarks import bootstrap_data
from prima_act.benchmarks.data import COHORTS, WIKI_CONFIG, source
from prima_act.benchmarks.datasets import WIKI_RELEASE, sources
from prima_act.benchmarks.pilot import model_check
from prima_act.wire import digest, encode


ROOT = Path(__file__).resolve().parents[1]


def test_cpu_probe_limits_paid_generation_and_separates_readiness_receipts(tmp_path):
    initial = source("lineage", "1", "Pinned development callback.", "2024-01-01")
    (tmp_path / "corpus.public.json").write_bytes(encode([initial]))
    (tmp_path / "development.public.json").write_bytes(encode({"units": [
        dict(id="lineage", group="group", question="What is the public development passage?", initial=initial)]}))
    reader_caps = []

    def attempt(_demand, _records, _frontier, _arm, caps, _account):
        reader_caps.append((caps["reader_calls"], caps["output_tokens"]))
        return dict(retrieval={"pairs": 32}, reader=[{"text": "probe"}], charges={"pairs": 32})

    worker = SimpleNamespace(entailment=lambda *_: [1.0], provenance={"device": "cpu"}, compute={})
    serving = SimpleNamespace(worker=worker, attempt=attempt)
    assert model_check(tmp_path, tmp_path / "small", serving, cpu_readiness=True)["status"] == "cpu_readiness_callbacks_verified"
    assert model_check(tmp_path, tmp_path / "original", serving)["status"] == "model_callbacks_verified"
    assert reader_caps == [(1, 8), (4, 192)]


def test_portable_kit_has_only_public_development_and_offline_development_labels(tmp_path):
    prepared = tmp_path / "Source with spaces"
    prepared.mkdir()
    units = [dict(id=f"p{i}", group=f"g{i}") for i in range(100)]
    files = {name: encode({"units": units}) for name in bootstrap_data.DEVELOPMENT}
    for name, value in files.items():
        (prepared / name).write_bytes(value)
    (prepared / "census.json").write_bytes(encode(dict(dataset="Orange/WikiFactDiff", configuration=WIKI_CONFIG,
        release=WIKI_RELEASE, raw_sha256=sources()[bootstrap_data.RAW][2], salt="test",
        hashes={name: digest(content) for name, content in files.items()})))
    (prepared / "final.truth.json").write_text("reserved", encoding="utf-8")
    exposure = tmp_path / "exposure.json"
    exposure.write_bytes(encode(dict.fromkeys(COHORTS)))
    kit = tmp_path / "Kit with spaces"
    bootstrap_data.make_kit(prepared, exposure, kit, None)
    bootstrap_data.make_kit(prepared, exposure, kit, None)
    assert {path.name for path in (kit / "prepared").iterdir()} == set(bootstrap_data.ASSETS)
    assert bootstrap_data.verify_kit(kit) == (kit / "prepared", None)
    (kit / "prepared/development.truth.json").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="portable input hash differs"):
        bootstrap_data.verify_kit(kit)


@pytest.mark.skipif(not shutil.which("powershell.exe"), reason="needs Windows PowerShell 5.1")
@pytest.mark.parametrize("short", [False, True])
def test_overnight_and_short_dispatch_at_intercepted_boundary(tmp_path, short):
    boundary = ROOT / "tools/quick_dispatch.ps1"
    script = tmp_path / "intercept dispatch.ps1"
    # The only launcher available to the dispatch function is this capture callback.
    script.write_text(
        "param($Boundary, [switch]$Short)\n"
        ". $Boundary\n"
        "$script:observed = @()\n"
        "$paths = @{ Device='cuda'; Prepared='prepared with spaces'; OutputRoot='other output'; RunId='test'; "
        "ControllerPython='controller'; WorkerPython='worker'; Library='native'; Wheelhouse='wheels'; DatasetRoot='datasets' }\n"
        "$options = @{ Launcher={ param($options); $script:observed += $options }; Paths=$paths }\n"
        "if ($Short) { $options.BudgetSeconds=60; $options.PlanOnly=$true }\n"
        "Invoke-PrimaQuickDispatch @options\n"
        "if ($observed.Count -ne 1) { exit 2 }\n"
        "ConvertTo-Json -InputObject $observed[0] -Compress\n", encoding="utf-8")
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), str(boundary)]
    process = subprocess.run(command + (["-Short"] if short else []), capture_output=True, timeout=20, check=True)
    args = json.loads(process.stdout)
    assert args["BudgetSeconds"] == (60 if short else 18000)
    assert bool(args.get("PlanOnly")) is short
    assert args["Profile"] == "development-v2" and args["IncludeCertificates"] is True
    assert args["Device"] == "cuda" and args["Prepared"] == "prepared with spaces"
    assert args["OutputRoot"] == "other output" and args["WorkerPython"] == "worker"
