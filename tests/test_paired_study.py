import pytest

from prima_act.benchmarks import paired_study
from prima_act.benchmarks.cells import seal
from prima_act.benchmarks.data import source
from prima_act.benchmarks.paired_study import POLICIES, paired_estimates, study_grid
from prima_act.benchmarks.serve import LIMITS
from prima_act.wire import digest, encode


def test_open_loop_plan_preserves_demand_denominator_and_connected_repeats():
    def opaque(text):
        return digest(text.encode())

    records = [source(str(i), "1", f"Public record {i}.", "2020-01-01") for i in range(100)]
    family = opaque("shared corpus genealogy")
    blocks = []
    for i in range(2):
        offers = [dict(id=opaque(f"offer-{i}-{j}"), group=opaque(f"history-{i}-{j}"), question="Which revision governs?",
                       arrival=j * 5, deadline=10 + j * 5, stratum="later" if j else "in-flight") for j in range(2)]
        events = [dict(id=opaque(f"event-{i}"), arrival=4, record=source("30", "2", "Updated public record.", "2021-01-01"))]
        blocks.append(dict(id=opaque(f"stream-{i}"), demands=offers, events=events, retrieval="fixed32", source_families=[family],
                           window_ns=16, seed=i, order=list(POLICIES) if i == 0 else list(reversed(POLICIES))))
    public = dict(schema=1, purpose="paired-strict-estimation", schedule="open-loop", initial=records, blocks=blocks)
    registration = dict(mode="estimation", status="frozen", data={"public_sha256": digest(encode(public))}, caps=LIMITS | {"certificate_pairs": 0},
                        model={"device": "fixture"}, reader_output_cap=48, min_alternate_reader_ns=0, independent_groups=1)
    grid = study_grid(public, registration)
    assert len(grid) == 10 and len({spec["group"] for spec in grid}) == 1
    assert all(cell["events"] == blocks[i]["events"] and "phase_edits" not in cell for i in range(2) for cell in grid[i*5:i*5+5])
    original = grid[0]
    estimates = paired_estimates(grid, {(original["key"], original["demands"][0]["id"]): dict(strict=1)})
    independent = estimates[0]
    assert independent["offered_pairs"] == 4 and independent["observed_pairs"] == 0
    assert independent["bounds"] == [-1.0, 0.75]
    with pytest.raises(ValueError, match="independent study groups"):
        study_grid(public, registration | {"independent_groups": 2})
    blocks[0]["demands"][0]["gold"] = "offline-only"
    registration["data"]["public_sha256"] = digest(encode(public))
    with pytest.raises(ValueError, match="invalid public demand"):
        study_grid(public, registration)


def test_resume_repeats_all_arms_in_an_interruptible_block(tmp_path, monkeypatch):
    from types import SimpleNamespace

    grid = [dict(key=f"{block}-{arm}", block=block) for block in ("a", "b") for arm in ("restart", "reuse")]
    monkeypatch.setattr(paired_study, "study_grid", lambda *_: grid)
    seal(tmp_path, "grid.json", grid)
    (tmp_path / "executions").mkdir()
    calls = []

    def materialize(path, spec, *_):
        path.mkdir(parents=True)
        seal(path, "inputs.json", spec)
        seal(path, "sealed.json", {})
        calls.append(spec["key"])
        if len(calls) == 3:
            raise RuntimeError("interrupted")

    monkeypatch.setattr(paired_study, "materialize_cell", materialize)
    serving = SimpleNamespace(worker=SimpleNamespace(provenance={}), output_cap=8)
    registration = dict(model={}, reader_output_cap=8)
    first, second = "a" * 32, "b" * 32
    for session in (first, second):
        seal(tmp_path / "executions", session + ".json", dict(session=session, grid_sha256=digest(encode(grid))))
    with pytest.raises(RuntimeError, match="interrupted"):
        paired_study.run_study({"initial": []}, registration, tmp_path, serving, first)
    assert [spec["key"] for spec, _ in paired_study.completed_cells(tmp_path, grid)] == ["a-restart", "a-reuse"]
    paired_study.run_study({"initial": []}, registration, tmp_path, serving, second)
    assert calls == ["a-restart", "a-reuse", "b-restart", "b-restart", "b-reuse"]
    assert (tmp_path / "blocks" / "b" / first / "b-restart" / "sealed.json").exists()


def test_truth_joins_exact_governing_snapshot_only():
    demand = dict(id="d", group="g", question="What applies?")
    record = source("s", "1", "Current.", "2020-01-01")
    snapshot = digest(encode([["s", "1", record["sha256"]]]))
    gold = dict(aliases=[], support_sets=[], provenance="independent fixture")
    case = dict(demand_sha256=digest(encode(["g", demand["question"]])), sources=["s"], by_snapshot={snapshot: gold})
    truth = dict(schema=1, cases={"d": case})
    grid = [dict(demands=[demand])]
    score = paired_study.study_labels(truth, grid)
    assert score(demand, {"s": record}, {}) == gold
    assert score(demand, {}, {}) is None
    with pytest.raises(ValueError, match="different offer roster"):
        paired_study.study_labels(truth | {"cases": {}}, grid)
