from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from runpy import run_path

import pytest

from prima_act.wire import read_json


ROOT = Path(__file__).resolve().parents[1]


def test_cloud_preview_cost_timebox_and_protected_disk():
    preview = run_path(str(ROOT / "tools/cloud_preview.py"))["preview"]
    config = read_json((ROOT / "configs/cloud-preview.example.json").read_bytes())
    result = preview(config)
    assert result["provider_stop_utc"] == "2099-01-01T06:00:00Z"
    assert Decimal(result["estimate"]["conservative"]) == Decimal("24.4500")
    assert result["projected_trace_bytes"] == 1_200_000_000
    assert {"--no-address", "--no-boot-disk-auto-delete", "--instance-termination-action=STOP"} <= set(result["create_argv"])
    assert all("delete" not in command for command in result["inspect_after_stop_argv"])
    low = deepcopy(config)
    low["storage"]["data_gib"] = 5
    with pytest.raises(ValueError, match="peak requirement"):
        preview(low)
    high = deepcopy(config)
    high["rates"]["budget"] = "15"
    with pytest.raises(ValueError, match="approved provider spending"):
        preview(high)
    over = deepcopy(config)
    over["seconds"]["idle"] += 1
    with pytest.raises(ValueError, match="authorized VM timebox"):
        preview(over)


def test_measured_storage_keeps_backup_and_trace_headroom(tmp_path):
    tool = run_path(str(ROOT / "tools/cloud_storage.py"))
    inventory = {name: {} for name in tool["MATERIAL"]}
    inventory["unique_asset_bytes"]["weights"] = "model.bin"
    inventory["archive_and_export_bytes"]["return"] = "result.zip"
    (tmp_path / "model.bin").write_bytes(b"m" * 125)
    (tmp_path / "result.zip").write_bytes(b"z" * 90)
    (tmp_path / "cell.json").write_bytes(b"r" * 11)
    config = dict(schema=1, roots=inventory, trace_samples={"offer": "cell.json"}, boot_gib=20, data_gib=10,
                  temporary_peak_bytes=50, planned_cells=6, attempts_per_cell=2, backup_copies=2, headroom_bytes=100)
    measured = tool["measure"](config, tmp_path)
    assert measured["storage"]["unique_asset_bytes"] == 125 and measured["storage"]["backup_bytes"] == 180
    assert measured["storage"]["trace_bytes_per_cell"] == 17
    inventory["index_bytes"]["overlap"] = "model.bin"
    with pytest.raises(ValueError, match="roots overlap"):
        tool["measure"](config, tmp_path)
