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
