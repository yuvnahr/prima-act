import sys
from time import perf_counter

import pytest

from prima_act.benchmarks import models
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.wire import read_json


def test_stalled_model_callback_is_bounded_and_reaped(tmp_path, monkeypatch):
    model = tmp_path / "fixture-model"
    model.mkdir()
    data = model / "mock-weights.bin"
    data.write_bytes(b"fixture only")
    manifest = tmp_path / "models.json"
    write_json(manifest, {"models": {name: {"directory": model.name, "files": {data.name: file_hash(data)}} for name in models.ROLES}})
    script = tmp_path / "worker.py"
    script.write_text(
        "import json, sys, time\n"
        "for line in sys.stdin:\n"
        "    op = json.loads(line)['op']\n"
        "    if op == 'profile':\n"
        "        print('{\"result\":{\"fixture\":true}}', flush=True)\n"
        "    else:\n"
        "        print('{', end='', flush=True)\n"
        "        time.sleep(60)\n",
        encoding="utf-8",
    )
    resources = tmp_path / "resources.jsonl"
    monkeypatch.setenv("PRIMA_STAGE_RESOURCES", str(resources))
    monkeypatch.setattr(models, "CALLBACK_SECONDS", 1)
    with models.Worker(sys.executable, script, manifest, tmp_path / "worker.log", "cpu") as worker:
        assert worker.provenance["runtime"] == {"fixture": True}
        start = perf_counter()
        with pytest.raises(TimeoutError, match="generate exceeded its 1-second response limit"):
            worker.generate("fixture", 1)
        assert perf_counter() - start < 5
        with pytest.raises(RuntimeError, match="unusable after a callback timeout"):
            worker.count("next")
    assert worker.process.poll() is not None
    assert read_json(resources.read_bytes())["timed_out_operation"] == "generate"
