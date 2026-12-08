from copy import deepcopy
from fractions import Fraction
import os
import sys

import pytest

from prima_act.benchmarks import paired_study
from prima_act.benchmarks.cells import seal
from prima_act.benchmarks.data import COHORTS, normalize, source
from prima_act.benchmarks.paired_analysis import reference
from prima_act.benchmarks.paired_design import INTERACTION, NINE_ARMS
from prima_act.benchmarks.paired_exposure import verify_paired_exposure
from prima_act.benchmarks.paired_inventory import ExecutionInventory, durable_json, output_inventory
from prima_act.benchmarks.paired_registration import bind_exposure, build, require_pins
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


def test_crossed_builder_reconciles_registered_deadlines_loads_and_analysis(tmp_path, monkeypatch):
    reference = 59_041_512_225
    digest_of = lambda text: digest(text.encode())
    assets = dict(models="a" * 64, worker_script="b" * 64)
    host = dict(source_revision="a" * 40, device="cuda", assets=assets)
    model = dict(manifest_sha256=assets["models"], worker_sha256=assets["worker_script"], device="cuda",
                 runtime={"torch": "synthetic", "cuda": "12.6"})
    profile = dict(schema=1, host=host, model=model)
    public_draft = dict(schema=2, purpose="paired-strict-estimation", schedule="open-loop", blocks=[],
                        initial=[source(str(i), "1", f"Visible record {i}.", "2020-01-01") for i in range(100)])
    factors = {}
    for multiple in (0.5, 1, 2):
        for load in (0.3, 0.7, 1.2):
            name = f"{multiple}/{load}"
            block, family = (digest_of(f"{part}/{name}") for part in ("block", "family"))
            deadline = round(reference * Fraction(str(multiple)))
            interval = round(1_000_000_000 / Fraction(str(load)))
            offers = [dict(id=digest_of(f"{name}/{arrival}"), group=family, question=f"Which value for {name}/{arrival}?",
                           stratum="stable", arrival=arrival, deadline=arrival + deadline) for arrival in (0, interval)]
            factors[block] = dict(deadline_multiple=multiple, load_multiple=load, repeat=0)
            public_draft["blocks"].append(dict(id=block, demands=offers, events=[], source_families=[family],
                                               window_ns=interval + deadline))
    draft = dict(id="synthetic-grid", caps=LIMITS | {"certificate_pairs": 0}, independent_groups=9,
                 reader_output_cap=48, min_alternate_reader_ns=0, seed=17, analysis_seed=29, analysis_draws=1000,
                 mixture={"stable": 1}, reference_offers_per_second=1, block_factors=factors, repeat_count=1,
                 deadline_ns=reference, deadline_multiples=[0.5, 1, 2], load_multiples=[0.3, 0.7, 1.2],
                 execution=dict(wall_seconds=10_000, minimum_output_free_bytes=1))
    public, registration, request = build(draft, public_draft, profile, "c" * 64)
    grid = study_grid(public, registration)
    assert request["status"] == "pending independent approval" and registration["approval"] is None
    assert request["counts"] == {"cells": 81, "scheduled_arm_offers": 162, "independent_groups": 9}
    assert len({(tuple(cell["storage"])) for cell in grid}) == 81
    assert max(len(str(paired_study.block_and_cell(tmp_path, cell)[0].relative_to(tmp_path))) for cell in grid) == 8
    assert len(registration["contrasts"]) == 13 and len({tuple(pair) for pair in registration["contrasts"]}) == 13
    assert registration["contrasts"][0] == ["fixed32-independent", "fixed32-restart"]
    assert ["fixed32-independent", "fixed32-reader"] in registration["contrasts"]
    assert registration["interaction"] == [list(term) for term in INTERACTION]
    for position in range(len(NINE_ARMS)):
        assert {row["order"][position] for row in public["blocks"]} == NINE_ARMS.keys()

    frame, journal = tmp_path / "frame.json", tmp_path / "journal.json"
    frame.write_bytes(b"custodian frame")
    journal.write_bytes(b"custodian journal")
    frame_pin, journal_pin = digest(frame.read_bytes()), digest(journal.read_bytes())

    def exposure_check(path, pin, journal_path, schedule, cells, study):
        assert (path, pin, journal_path, schedule, cells, study) == (frame, frame_pin, journal, public, grid, draft["id"])
        return dict(frame_sha256=pin, journal_sha256=journal_pin)

    monkeypatch.setattr("prima_act.benchmarks.paired_registration.verify_paired_exposure", exposure_check)
    bound = bind_exposure(public, registration, request, frame, journal)
    assert bound["status"] == "pending independent approval"
    assert bound["operations"]["paired-study"]["inputs"]["exposure_registry"] == frame_pin
    assert bound["exposure_review"]["journal_sha256"] == journal_pin
    with pytest.raises(ValueError, match="request differs"):
        bind_exposure(public, registration, request | {"study": "altered"}, frame, journal)

    with pytest.raises(ValueError, match="policy roster"):
        study_grid(public, registration | {"arms": ["fixed32-restart"]})
    with pytest.raises(ValueError, match="relative deadline"):
        study_grid(public, registration | {"deadline_ns": 1, "deadline_multiples": [1]})
    with pytest.raises(ValueError, match="registered load"):
        study_grid(public, registration | {"reference_offers_per_second": 2})
    with pytest.raises(ValueError, match="missing or unbalanced"):
        smaller = deepcopy(public)
        skipped = smaller["blocks"].pop()["id"]
        study_grid(smaller, registration | {"independent_groups": 8, "data": registration["data"] |
                                           {"public_sha256": digest(encode(smaller))},
                                           "block_factors": {k: v for k, v in factors.items() if k != skipped}})
    reordered = deepcopy(public)
    reordered["blocks"][0]["order"].reverse()
    with pytest.raises(ValueError, match="block order"):
        study_grid(reordered, registration | {"data": registration["data"] | {"public_sha256": digest(encode(reordered))}})
    with pytest.raises(ValueError, match=r"runtime\.cuda"):
        require_pins(model, model | {"runtime": model["runtime"] | {"cuda": "different"}}, "worker differs")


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


def test_external_execution_inventory_detects_rollback_budget_and_deleted_receipts(tmp_path):
    out, anchor = tmp_path / "run", tmp_path / "independent-anchor"
    (out / "executions").mkdir(parents=True)
    anchor.mkdir()
    durable_json(out / "grid.json", [])
    identity = paired_study.execution_identity([], {"execution": {"wall_seconds": 5}}, "a" * 64)
    initial = ExecutionInventory.initialize(anchor, identity, output_inventory(out))
    inventory = ExecutionInventory(anchor, identity, initial)
    inventory.verify(out)
    record = dict(schema=1, session="b" * 32, seconds=4, grid_sha256=identity["grid_sha256"],
                  approval_sha256=identity["approval_sha256"])
    started = inventory.append("start", receipt=record, prior_spent_ns=0)
    with pytest.raises(ValueError, match="reserved wall cannot be reused"):
        ExecutionInventory(anchor, identity, started).verify(out)
    receipt = out / "executions" / (record["session"] + ".json")
    terminal = record | dict(elapsed_ns=3_000_000_000, exit_code=None, reason="deadline")
    durable_json(receipt, terminal)
    head = inventory.append("terminal", receipt=terminal, files=output_inventory(out))
    ExecutionInventory(anchor, identity, head).verify(out)
    with pytest.raises(ValueError, match="approved cumulative wall"):
        inventory.append("start", receipt=record | dict(session="c" * 32, seconds=3), prior_spent_ns=inventory.spent_ns)
    for change in (None, terminal | {"elapsed_ns": 0}):
        if change is None:
            receipt.unlink()
        else:
            durable_json(receipt, change)
        with pytest.raises(ValueError, match="execution inventory changed"):
            ExecutionInventory(anchor, identity, head).verify(out)
    durable_json(receipt, terminal)
    last = anchor / ExecutionInventory.filename(2)
    last.unlink()
    with pytest.raises(ValueError, match="trusted checkpoint"):
        ExecutionInventory(anchor, identity, head)


def test_recover_abandoned_parent_charges_full_wall_and_quarantines_uncommitted_blocks(tmp_path):
    out, anchor = tmp_path / "run", tmp_path / "anchor"
    (out / "executions").mkdir(parents=True)
    anchor.mkdir()
    grid = [{"storage": ["000000", "0"]}]
    durable_json(out / "grid.json", grid)
    identity = paired_study.execution_identity(grid, {"execution": {"wall_seconds": 5}}, "b" * 64)
    initial = ExecutionInventory.initialize(anchor, identity, output_inventory(out))
    inventory = ExecutionInventory(anchor, identity, initial)
    session = "a" * 32
    receipt = dict(schema=1, session=session, seconds=4, grid_sha256=identity["grid_sha256"], approval_sha256="b" * 64)
    inventory.append("start", receipt=receipt, prior_spent_ns=0)
    block = out / "b/000000"
    (block / session).mkdir(parents=True)
    durable_json(block / "complete.json", {"session": session})
    durable_json(out / "measurement.json", {"session": session})
    head = paired_study.recover_execution(out, grid, inventory)
    restored = ExecutionInventory(anchor, identity, head)
    restored.verify(out)
    assert restored.spent_ns == 4_000_000_000
    assert restored.sessions[session]["usage_unknown"] is True
    assert (block / session / "abandoned-completion.json").is_file() and not (block / "complete.json").exists()
    assert not (out / "measurement.json").exists()


def test_paired_exposure_rejects_renamed_sibling_partial_family_and_stale_journal(tmp_path):
    opaque = lambda value: digest(value.encode())
    block, offer, family, actual, sibling, lineage = (opaque(value) for value in
                                                       ("block", "renamed-offer", "family", "actual", "sibling", "source"))
    question = "\u212a is governing?"
    terms = ["family:" + family, "question:" + opaque(normalize(question)), "source:" + lineage]
    public = dict(initial=[{"source_id": "source"}], blocks=[dict(id=block, source_families=[family], events=[],
                     demands=[dict(id=offer, group=family, question=question)])])
    frame = dict(schema=1, kind="paired-exposure-frame", study="test", public_sha256=digest(encode(public)),
                 history={}, journal_sha256=digest(encode({})), journal_bindings={}, source_lineages={"source": lineage},
                 members={actual: dict(partition="paired-final", terms=terms)}, offers={offer: actual})
    journal = tmp_path / "journal"
    journal.mkdir()
    for sister in COHORTS:
        evidence = dict(schema=1, source=sister, custodian_verified_complete=True, terms=[], member_ids=[],
                        coverage_reference="synthetic historical coverage test")
        path = tmp_path / f"{sister}.json"
        durable_json(path, evidence)
        frame["history"][sister] = dict(path=path.name, sha256=digest(encode(evidence)))
    frame_file = tmp_path / "frame.json"

    def verify(value):
        durable_json(frame_file, value)
        return verify_paired_exposure(frame_file, digest(encode(value)), journal, public, [{"block": block, "group": block}], "test")

    assert verify(frame)["member_ids"] == [actual]
    with pytest.raises(ValueError, match="exposed, shared or partial"):
        verify(frame | {"members": frame["members"] | {sibling: dict(partition="paired-final", terms=terms)}})
    with pytest.raises(ValueError, match="exposed, shared or partial"):
        verify(frame | {"members": frame["members"] | {sibling: dict(partition="development", terms=terms)}})
    with pytest.raises(ValueError, match="journal changed"):
        verify(frame | {"journal_sha256": "a" * 64})
    with pytest.raises(ValueError, match="omits a sister-project"):
        verify(frame | {"history": {}})


def test_independent_crossed_bounds_cover_unknowns_and_compare_three_weights():
    def outcome(arm, index):
        if arm == "fixed32-independent":
            return (None, 1, 0)[index]
        if arm == "fixed32-restart":
            return (1, 0, 0)[index]
        return 0

    rows = [dict(block="block", offer=str(i), arm=arm, stratum="rare" if i == 0 else "common",
                 history="h1" if i == 0 else "h2", strict=outcome(arm, i)) for i in range(3) for arm in NINE_ARMS]
    mixture = dict(rare=0.75, common=0.25)
    result = reference(rows, mixture)
    main = result["contrasts"][0]
    assert (main["wins"], main["losses"], main["ties"], main["unknown"]) == (1, 0, 1, 1)
    assert main["bounds"] == dict(offer=[0, 1 / 3], history=[-0.25, 0.25], mixture=[-0.625, 0.125])
    assert result["interaction"]["bounds"]["mixture"] == [-0.125, 0.625]
    with pytest.raises(ValueError, match="duplicate"):
        reference([*rows, rows[0]], mixture)
    with pytest.raises(ValueError, match="lacks the full arm roster"):
        reference(rows[1:], mixture)
