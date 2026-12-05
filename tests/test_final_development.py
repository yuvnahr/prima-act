from types import SimpleNamespace

import pytest

from prima_act.benchmarks.data import source
from prima_act.wire import digest, encode, read_json
from tools import measure_development_v2 as diagnostic


def test_final_grid_keeps_the_blind_edit_and_policy_controls(tmp_path, monkeypatch):
    plan = read_json(diagnostic.FINAL_PLAN.read_bytes())
    corpus = [source(f"doc-{i}", "1", f"Public record {i}.", "2022-01-01") for i in range(100)]
    units = [dict(id=f"id-{i}", group=f"group-{i}", question=f"Question {i}?", initial=corpus[i],
                  edit=source(f"doc-{i}", "2", f"Changed record {i}.", "2023-01-01")) for i in range(3)]
    monkeypatch.setattr(diagnostic, "select_units", lambda *_, **__: units)
    for block, unit in zip(plan["blocks"], units, strict=True):
        block["group_sha256"] = digest(encode(unit["group"]))

    def rank(question, records, k):
        assert question == units[0]["question"] and records == corpus and k == 100
        return list(enumerate(range(100))), {}

    serving = SimpleNamespace(worker=SimpleNamespace(provenance={"device": "fixture"}), output_cap=48,
                              prepare_canonical=lambda *_: SimpleNamespace(rank=rank))
    grid = diagnostic.final_specs(plan, {}, corpus, serving, tmp_path)
    assert len(grid) == 15 and {cell["arm_name"] for cell in grid[:5]} == set(diagnostic.final_arms())
    assert all(cell["events"] == grid[0]["events"] for cell in grid[:5])
    changed = grid[0]["events"][0]["record"]
    assert changed["text"] == corpus[31]["text"] and changed["revision"] != corpus[31]["revision"]
    serving.prepare_canonical = lambda *_: pytest.fail("resume reselected a pinned intervention")
    assert diagnostic.final_specs(plan, {}, corpus, serving, tmp_path) == grid
    serving.worker.provenance = {"device": "substituted worker"}
    with pytest.raises(ValueError, match="differs from the resumed setup"):
        diagnostic.final_specs(plan, {}, corpus, serving, tmp_path)
