import os
import sys

import pytest

from prima_act.benchmarks import paired_study
from prima_act.benchmarks.cells import seal
from prima_act.benchmarks.data import source
from prima_act.benchmarks.paired_study import POLICIES, paired_estimates, study_grid
from prima_act.benchmarks.serve import LIMITS
from prima_act.wire import digest, encode, read_json


def test_open_loop_plan_preserves_demand_denominator_and_connected_repeats(tmp_path, monkeypatch, capsys):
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
    from prima_act.benchmarks import __main__ as cli

    public_path, lock_path = tmp_path / "public.json", tmp_path / "registration.json"
    public_path.write_bytes(encode(public))
    lock_path.write_bytes(encode(registration))
    monkeypatch.setattr(cli, "serving_worker", lambda *_: pytest.fail("public planning reached the model worker"))
    monkeypatch.setattr(sys, "argv", ["benchmarks", "paired-study", "--plan-only", "--public", str(public_path),
                        "--registration", str(lock_path), "--truth", str(tmp_path / "unavailable-private-truth"),
                        "--models", "unavailable-models", "--worker-python", "unavailable-worker", "--device", "cpu", "--out", "unused"])
    cli.main()
    plan = read_json(capsys.readouterr().out)
    assert plan["offers"] == 20 and plan["offers_by_arm"] == dict.fromkeys(POLICIES, 4)
    assert plan["scheduled_window_seconds"] == 160e-9 and plan["independent_groups"] == 1
    assert "private_truth" in plan["missing_assets"]

    blocks[1]["source_families"] = [opaque("another declared family")]
    for row in blocks[1]["demands"]:
        row["question"] = "A differently worded question about the edited source?"
    registration["data"]["public_sha256"] = digest(encode(public))
    assert len({spec["group"] for spec in study_grid(public, registration)}) == 1
    with pytest.raises(ValueError, match="independent study groups"):
        study_grid(public, registration | {"independent_groups": 2})
    original_id = blocks[1]["demands"][0]["id"]
    blocks[1]["demands"][0]["id"] = blocks[0]["demands"][0]["id"]
    registration["data"]["public_sha256"] = digest(encode(public))
    with pytest.raises(ValueError, match="repeated offer changes"):
        study_grid(public, registration)
    blocks[1]["demands"][0]["id"] = original_id
    blocks[0]["demands"][0]["gold"] = "offline-only"
    registration["data"]["public_sha256"] = digest(encode(public))
    with pytest.raises(ValueError, match="invalid public demand"):
        study_grid(public, registration)


def test_unsigned_paired_template_preflights_without_worker_or_private_paths(tmp_path, monkeypatch, capsys):
    from prima_act.benchmarks import __main__ as cli

    path = tmp_path / "template.json"
    template = dict(status="unsigned template", mode="estimation", approval=None, operations={}, arms=["fixed32-restart"])
    path.write_bytes(encode(template))
    monkeypatch.delenv("PRIMA_NATIVE_LIBRARY", raising=False)
    monkeypatch.setattr(cli, "serving_worker", lambda *_: pytest.fail("unsigned preflight reached a worker"))
    monkeypatch.setattr(sys, "argv", ["benchmarks", "paired-study", "--plan-only", "--registration", str(path)])
    cli.main()
    result = read_json(capsys.readouterr().out)
    assert result["status"] == "awaiting frozen inputs" and result["offers_by_arm"] == {"fixed32-restart": None}
    assert result["registration_sha256"] == digest(encode(template)) and result["grid_sha256"] is None
    assert result["missing_assets"] == ["models", "private_truth", "public_schedule", "study_attestation", "worker_python"]


def test_paired_yield_and_reader_cuda_use_the_frozen_mixture_and_offer_roster():
    grid, scores = [], {}
    for block in range(3):
        strata = ["early"] * (2 if block == 0 else 1) + ["late"]
        offers = [dict(id=str(i), stratum=stratum) for i, stratum in enumerate(strata)]
        for name in POLICIES:
            key = f"{block}-{name}"
            grid.append(dict(key=key, block=str(block), group=str(block), arm_name=name, arm={"retrieval": "fixed32"},
                             demands=offers, events=[]))
            for offer in offers:
                early = offer["stratum"] == "early"
                tested = name == "independent"
                time = (5 if early else 60) if tested else (10 if early else 30)
                scores[key, offer["id"]] = dict(strict=int(early == tested), reader_cuda_ns=time)
    mixture = {"early": 0.75, "late": 0.25}
    result = paired_estimates(grid, scores, weights=mixture, draws=64)[0]
    assert result["bounds"] == pytest.approx([0.5, 0.5])
    assert result["equal_block_bounds"] == pytest.approx([1 / 9, 1 / 9])
    assert result["largest_block_win_share"] == 0.5
    assert result["reader_cuda_totals_ns"] == {"reference": 130, "candidate": 200}
    assert result["reader_cuda_mean_ns"] == {"reference": 15, "candidate": 18.75}
    assert result["reader_cuda_ratio"] == result["reader_cuda_ratio_bootstrap"]["point"] == 1.25
    assert result["reader_cuda_ratio_bootstrap"]["ci95"] is None
    scores["0-restart", "0"]["reader_cuda_ns"] = None
    result = paired_estimates(grid, scores, weights=mixture, draws=64)[0]
    assert result["reader_cuda_observed_pairs"] == 6 and result["reader_cuda_ratio"] is None
    for row in scores.values():
        row["reader_cuda_ns"] = 0
    result = paired_estimates(grid, scores, draws=64)[0]
    assert result["reader_cuda_ns_per_offer_delta"] == 0 and result["reader_cuda_ratio"] is None


def test_crossed_depths_and_adaptive_c_share_offers_and_bound_missing_interactions():
    arms = paired_study.CROSSED_ARMS
    records = [source(str(i), "1", f"Public record {i}.", "2020-01-01") for i in range(100)]
    blocks = []
    for i in range(3):
        name, family, offer = (digest(f"{role}-{i}".encode()) for role in ("stream", "family", "offer"))
        order = list(arms)
        blocks.append(dict(id=name, events=[], source_families=[family], window_ns=10, seed=i,
                           order=order[i:] + order[:i], demands=[dict(id=offer, group=family, question=f"Question {i}?",
                               arrival=0, deadline=10, stratum="early" if i == 0 else "late")]))
    public = dict(schema=2, purpose="paired-strict-estimation", schedule="open-loop", initial=records, blocks=blocks)
    registration = dict(mode="estimation", status="frozen", data={"public_sha256": digest(encode(public))},
                        caps=LIMITS | {"certificate_pairs": 0}, model={"device": "fixture"}, reader_output_cap=48,
                        min_alternate_reader_ns=0, independent_groups=3)
    grid = study_grid(public, registration)
    assert len(grid) == 24
    assert all(len([cell for cell in grid if cell["block"] == block["id"]]) == 8 for block in blocks)
    adaptive = [spec for spec in grid if spec["arm_name"] == "c"]
    assert all(spec["arm"]["retrieval"] == "prefix" and spec["arm"]["recheck"]
               and not spec["arm"]["serving_v2"]["strict_reuse"] for spec in adaptive)
    scores = {(spec["key"], spec["demands"][0]["id"]): {"strict": int(
                  spec["arm"]["retrieval"] == "full100" or spec["arm_name"] == "independent" or
                  (spec["arm_name"] == "c" and spec["seed"] != 1))} for spec in grid}
    estimates = paired_estimates(grid, scores)
    c = next(row for row in estimates if row["candidate"] == "c" and row["retrieval"] == "fixed32")
    assert c["candidate_retrieval"] == "prefix" and c["wins"] == 2 and c["offered_pairs"] == c["observed_pairs"] == 3
    full = next(row for row in estimates if row["reference"] == row["candidate"] == "restart")
    assert full["candidate_retrieval"] == "full100" and full["bounds"] == [1, 1]
    weights = {"early": 0.5, "late": 0.5}
    estimate = paired_study.depth_by_reuse(grid, scores, weights=weights, draws=64, seed=7)
    assert estimate["bounds"] == [-1, -1] and estimate["independent_groups"] == 3
    missing = next(spec for spec in grid if spec["seed"] == 0 and spec["key"].endswith("full100-independent"))
    scores.pop((missing["key"], missing["demands"][0]["id"]))
    estimate = paired_study.depth_by_reuse(grid, scores, weights=weights, draws=64, seed=7)
    assert estimate["bounds"] == [-1.5, -1] and estimate["equal_block_bounds"] == pytest.approx([-4 / 3, -1])
    assert estimate["observed"] == 2 and estimate["offered"] == 3 and estimate["bootstrap"] is None
    blocks[0]["order"].pop()
    registration["data"]["public_sha256"] = digest(encode(public))
    with pytest.raises(ValueError, match="invalid stream or policy roster"):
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


def test_paired_scoring_closes_partial_inference_before_reading_truth(tmp_path, monkeypatch):
    grid = [{"key": "a-restart", "block": "a"}]
    monkeypatch.setattr(paired_study, "study_grid", lambda *_: grid)
    seal(tmp_path, "grid.json", grid)
    registration = {"data": {"truth_sha256": "a" * 64}}

    class InterruptedTruth:
        def read_bytes(self):
            marker = read_json((tmp_path / paired_study.SCORING_SEAL).read_bytes())
            assert marker == dict(grid_sha256=digest(encode(grid)), truth_sha256="a" * 64, cells={})
            raise OSError("interrupted truth read")

    with pytest.raises(OSError, match="interrupted truth read"):
        paired_study.audit_study({}, registration, InterruptedTruth(), tmp_path)
    with pytest.raises(ValueError, match="measurement closed"):
        paired_study.run_study({}, registration, tmp_path, None, "b" * 32)
    if os.name == "nt":
        registration["execution"] = {"wall_seconds": 1, "minimum_output_free_bytes": 1}
        with pytest.raises(ValueError, match="measurement closed"):
            paired_study.supervise_study({}, registration, tmp_path, 1, "a" * 64, [])
    with pytest.raises(OSError, match="interrupted truth read"):
        paired_study.audit_study({}, registration, InterruptedTruth(), tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="paired-study watchdog uses a Windows Job Object")
def test_paired_watchdog_checks_completion_and_blocks_concurrent_scoring(tmp_path, monkeypatch):
    from prima_act.benchmarks.quick_process import run_owned

    registration = {"execution": {"wall_seconds": 5, "minimum_output_free_bytes": 1}}
    grid = [{"key": "planned-cell"}]
    monkeypatch.setattr(paired_study, "study_grid", lambda *_: grid)

    def stalled_child(argv, deadline, log, **kwargs):
        with pytest.raises(OSError):
            paired_study.audit_study({}, registration, tmp_path / "private-truth", tmp_path)
        return run_owned([sys.executable, "-c", "import time; time.sleep(30)"], deadline, log, **kwargs)

    monkeypatch.setattr(paired_study, "run_owned", stalled_child)
    with pytest.raises(SystemExit) as expired:
        paired_study.supervise_study({}, registration, tmp_path, 1, "a" * 64, [])
    assert expired.value.code == 124
    assert (tmp_path / "grid.json").read_bytes() == encode(grid)
    receipt, = (tmp_path / "executions").glob("*.json")
    assert read_json(receipt.read_bytes())["remaining_job_processes"] == 0

    monkeypatch.setattr(paired_study, "run_owned", lambda *_, **__: 0)
    with pytest.raises(ValueError, match="before sealing every paired cell"):
        paired_study.supervise_study({}, registration, tmp_path, 2, "a" * 64, [])
