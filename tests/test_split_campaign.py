from copy import deepcopy
from fractions import Fraction
from itertools import product
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from prima_act.benchmarks import campaign, local_preflight, paired_study, split_receipts
from prima_act.benchmarks.data import file_hash, source, write_json
from prima_act.benchmarks.paired_design import INTERACTION, NINE_ARMS, contrast_registration, orders
from prima_act.benchmarks.paired_study import paired_estimates, depth_by_reuse, study_grid
from prima_act.benchmarks.serve import LIMITS
from prima_act.benchmarks.split_balance import COST_FIELDS, HOST_FIELDS, METRICS, SIDES, solve, topological
from prima_act.benchmarks.split_campaign import dispatch, merge_beir, original, phase_evidence, prepare
from prima_act.benchmarks.split_inventory import build, hash_json, inventory, paired_contract
from prima_act.benchmarks.split_paired import capture_terms, child_views, paired_estimation
from prima_act.benchmarks.split_receipts import Reservations, assigned, binding, initialize_reservations, reconcile
from prima_act.project import project_root
from prima_act.wire import digest, encode, read_json


@pytest.fixture(scope="module", autouse=True)
def split_source_revision(tmp_path_factory):
    root = project_root()
    if (root / ".git").exists():
        yield
        return
    # B00 runs this suite from a clean source export.
    git_dir = tmp_path_factory.mktemp("split-source-revision")
    subprocess.run(["git", "init", "--bare", "--quiet", git_dir], check=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GIT_DIR", str(git_dir))
        patch.setenv("GIT_WORK_TREE", str(root))
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "commit", "--allow-empty", "--quiet", "-m", "Synthetic source revision"], cwd=root, check=True)
        yield


def profile(side):
    return dict.fromkeys(HOST_FIELDS, 10**9) | dict(
        setup_ms=0, shutdown_ms=0, reserve_bytes=0, rate_micros_per_hour=0,
        identity_sha256=hash_json(side), runtime_sha256=hash_json("equivalent"), common_assets=[], cache=[])


def asset(size):
    return dict(download_bytes=size, expanded_bytes=2 * size, index_bytes=0, runtime_bytes=0,
                temporary_bytes=0, cold_ms=0, warm_ms=0, depends=[], kind="public-data", source_sha256=hash_json(size))


def cost(size):
    return dict.fromkeys(COST_FIELDS, 0) | dict(work_ms=size, inference_ms=size, output_per_cell=size // 5,
                                               reservation_ms=size)


def golden():
    profiles = {side: profile(side) | {"common_assets": ["common"]} for side in SIDES}
    assets = {"common": asset(20)}
    assets["common"]["expanded_bytes"] = 0
    rows = {}
    for size in (40, 30, 20, 10):
        key = str(size)
        assets[key] = asset(size)
        rows[key] = dict(label=key, eligible=list(SIDES), replicated=False, costs={side: cost(size) for side in SIDES},
                         assets=[key], cell_count=1, depends=[], earliest_ms=0, strata={})
    return rows, assets, profiles


def balance(rows, assets, profiles, links=(), *, node_limit=1000, tolerance=None):
    return solve(rows, assets, profiles, links, node_limit=node_limit, tolerance=tolerance, stratum_limits={})


def test_golden_unique_asset_arithmetic_and_exact_search():
    rows, assets, profiles = golden()
    result = balance(rows, assets, profiles)
    assert result["status"] == "EXACT_ESTIMATE" and result["search_complete"]
    assert result["assignments"]["40"] == result["assignments"]["10"] != result["assignments"]["20"]
    forecast = result["forecast"]
    assert forecast["physical"]["download_bytes"] == 140 and forecast["unique_download_bytes"] == 120
    for row in forecast["hosts"].values():
        assert (row["download_bytes"], row["expanded_bytes"], row["output_bytes"], row["active_ms"]) == (70, 100, 10, 50)
        assert row["inference_ms"] == 50
    profiles["A"]["cache"] = ["common"]
    warm = balance(rows, assets, profiles)
    assert warm["forecast"]["hosts"]["A"]["remaining_bytes"] == 50
    assert warm["forecast"]["hosts"]["A"]["download_bytes"] == 70
    assert result == balance(dict(reversed(list(rows.items()))), assets, {side: profile(side) |
                            {"common_assets": ["common"]} for side in SIDES})


def test_impossible_unknown_bounded_and_capacity_cases():
    rows, assets, profiles = golden()
    assert balance({"40": rows["40"]}, assets, profiles)["status"] == "PROVEN_INFEASIBLE"
    dominant = [("40", "30"), ("30", "20")]
    outcome = balance(rows, assets, profiles, dominant, tolerance=dict.fromkeys(METRICS, 1_000_000))
    assert outcome["status"] == "PROVEN_INFEASIBLE" and outcome["within_tolerance"]
    assert balance(rows, assets, profiles, node_limit=1)["status"] == "SEARCH_LIMIT"
    rows["40"]["eligible"], rows["30"]["eligible"] = ["A"], ["B"]
    with pytest.raises(ValueError, match="contradictory host pins"):
        balance(rows, assets, profiles, [("40", "30")])
    rows["40"]["costs"]["A"]["work_ms"] = None
    assert balance(rows, assets, profiles)["status"] == "MISSING_INPUTS"
    rows["40"]["costs"]["A"]["work_ms"] = 40
    for field in ("storage_bytes", "wall_ms", "download_quota_bytes", "reservation_ms"):
        tightened = deepcopy(profiles)
        tightened["A"][field] = 1
        assert balance(rows, assets, tightened)["status"] == "NO_CAPACITY"


def test_per_metric_tolerance_selects_a_different_feasible_placement():
    rows, assets, profiles = golden()
    for key, work in zip(("40", "30", "20", "10"), (10, 40, 30, 20), strict=True):
        rows[key]["costs"] = {side: cost(work) for side in SIDES}
    result = balance(rows, assets, profiles, tolerance=dict.fromkeys(METRICS, 500_000) | {"download_bytes": 0})
    assert result["within_tolerance"]
    assert result["assignments"]["40"] == result["assignments"]["10"] != result["assignments"]["20"]
    assert [row["download_bytes"] for row in result["forecast"]["hosts"].values()] == [70, 70]


def test_asymmetric_solver_matches_independent_exhaustive_oracle():
    rows, assets, profiles = golden()
    for key in rows:
        rows[key]["costs"]["B"] = cost(2 * int(key) + 7)
    keys = sorted(rows)

    def objective(assignment):
        host_values = []
        for side in SIDES:
            selected = [key for key, owner in zip(keys, assignment, strict=True) if owner == side]
            sizes = sum(map(int, selected))
            work = [rows[key]["costs"][side] for key in selected]
            active = sum(row["work_ms"] for row in work)
            host_values.append((20 + sizes, 2 * sizes, sum(row["output_per_cell"] for row in work), active, active + 1))
        deltas = [Fraction(abs(a - b), a + b or 1) for a, b in zip(*host_values, strict=True)]
        return max(deltas), sum(deltas), max(host[-1] for host in host_values), tuple(
            key for key, owner in zip(keys, assignment, strict=True) if owner == "A")

    optimum = min(product(SIDES, repeat=len(keys)), key=objective)
    result = balance(rows, assets, profiles)
    assert result["search_complete"] and result["assignments"] == {key: [side] for key, side in zip(keys, optimum, strict=True)}


def synthetic_schedule():
    records = [source(str(i), "1", f"Synthetic record {i}.", "2020-01-01") for i in range(100)]
    blocks = []
    for i in range(4):
        group = i // 2
        arms = list(NINE_ARMS)
        blocks.append(dict(id=hash_json(["block", i]), events=[], source_families=[hash_json(["family", group])],
                           window_ns=10, seed=i, order=arms[i:] + arms[:i], demands=[
                               dict(id=hash_json(["offer", group]), group=hash_json(["family", group]),
                                    question=f"Synthetic question {group}?", arrival=0, deadline=10, stratum="fixture")]))
    public = dict(schema=2, purpose="paired-strict-estimation", schedule="open-loop", initial=records, blocks=blocks)
    for index, (block, order) in enumerate(orders(blocks, 123)):
        block.update(order=order, seed=123 + index)
    registration = dict(mode="estimation", status="frozen", data={"public_sha256": hash_json(public)},
                        caps=LIMITS | {"certificate_pairs": 0}, model={"device": "fixture"}, reader_output_cap=48,
                        min_alternate_reader_ns=0, independent_groups=2, ranked_context_control=True,
                        mixture={"fixture": 1.0}, analysis_seed=123, analysis_draws=32, design_schema=1,
                        public_schedule_schema=2, arms=list(NINE_ARMS), estimand="STRICT-REUSE-DELIVERY-v1",
                        superiority_margin=None, contrasts=contrast_registration(), interaction=[list(x) for x in INTERACTION],
                        seed=123, deadline_ns=10, deadline_multiples=[1], load_multiples=[1], repeat_count=1,
                        block_factors={row["id"]: dict(deadline_multiple=1, load_multiple=1, repeat=0) for row in blocks},
                        reference_offers_per_second=1, execution=dict(wall_seconds=180, minimum_output_free_bytes=1))
    return public, registration


def full_inputs():
    root = project_root()
    public, registration = synthetic_schedule()
    contract = paired_contract(public, registration)
    units, _, _ = inventory(root, "synthetic", contract, split_paired=True)
    profiles = {side: profile(side) for side in SIDES}
    work = {}
    for key, row in units.items():
        if row["excluded"]:
            continue
        costs = {side: cost(100 if key.startswith("paired:") and row["cells"] is not None else 0) for side in row["eligible"]}
        exercise = row["scope"] in {"fresh-development", "protected-capture", "historical-replay"} and not row["alias"]
        cells = [dict(id=hash_json([key, "cell"]), offers=[
            dict(id=hash_json([key, "offer"]), occurrence=0, stratum="synthetic")])] if exercise else []
        work[key] = dict(costs=costs, assets=[], cells=cells, covers=row["variants"])
    return public, registration, dict(schema=1, study="synthetic", synthetic=True, profiles=profiles,
                                      assets={}, work=work, paired_mode="two-host-candidate", node_limit=120)


def make_side(plan, side, *, omit=()):
    order = topological({key: unit["depends"] for key, unit in plan["units"].items()})
    states = {}
    for key in sorted(assigned(plan, side)):
        unit = plan["units"][key]
        start = order.index(key) * 100
        partial = key in omit or unit["label"] in {"paired:closure", "paired:score", "release:inventory", "release:independent"}
        state = "unresolved" if partial else "complete"
        states[key] = dict(state=state, attempt=None if partial else hash_json([side, key])[:32],
                           terminal_sha256=hash_json(["terminal", key, side]), verification_sha256=hash_json(["verify", key, side]),
                           started_ms=start, ended_ms=start + 20, active_ms=20 if unit["cells"] and not partial else 0,
                           bytes=len(unit["cells"] or ()) if not partial else 0,
                           cells={cell["id"]: {off["id"]: state for off in cell["offers"]} for cell in unit["cells"] or []})
    labels = {row["label"]: key for key, row in plan["units"].items()}
    primary = states[labels["qualification:B00"]]
    primary["active_ms"] = 20
    states[labels["qualification:B01"]] = primary.copy()
    return dict(schema=1, kind="prima-act-side-verification", binding=binding(plan, side), evidence=states,
                head_sha256=hash_json(["terminal-checkpoint", side]))


def test_positive_shared_fixture_interval_is_billed_once(tmp_path):
    public, registration, inputs = full_inputs()
    plan = build(project_root(), inputs, public=public, registration=registration)
    labels = {row["label"]: key for key, row in plan["units"].items()}
    paths, pins = {}, {}
    for side in SIDES:
        manifest = make_side(plan, side)
        rows = manifest["evidence"]
        primary = rows[labels["qualification:B00"]]
        primary.update(started_ms=0, ended_ms=20, active_ms=20)
        rows[labels["qualification:B01"]] = primary.copy()
        paths[side] = tmp_path / f"{side}.json"
        write_json(paths[side], manifest)
        pins[side] = hash_json(manifest)
    result = reconcile(plan, paths, pins)
    for side in SIDES:
        manifest = read_json(paths[side].read_bytes())
        rows = manifest["evidence"]
        expected = sum(row["active_ms"] for key, row in rows.items() if key != labels["qualification:B01"])
        assert result["actual_hosts"][side]["active_ms"] == expected
    rows[labels["qualification:B01"]]["attempt"] = hash_json("invented separate attempt")[:32]
    paths["B"] = tmp_path / "substituted.json"
    write_json(paths["B"], manifest)
    with pytest.raises(ValueError, match="receipt alias"):
        reconcile(plan, paths, pins | {"B": hash_json(manifest)})


def test_split_paired_view_requires_both_sides():
    public, registration, inputs = full_inputs()
    plan = build(project_root(), inputs, public=public, registration=registration)
    for key, unit in plan["units"].items():
        if "component" in unit["coordinates"]:
            plan["feasibility"]["assignments"][key] = ["A"]
    with pytest.raises(ValueError, match="two nonempty"):
        child_views(plan, public, registration)


def test_whole_study_keeps_all_components_on_its_pinned_installation(tmp_path):
    public, registration, inputs = full_inputs()
    inputs["paired_mode"] = "whole"
    registration["host"] = {"installation_sha256": inputs["profiles"]["B"]["identity_sha256"]}
    plan = build(project_root(), inputs, public=public, registration=registration)
    grid, views = child_views(plan, public, registration)
    assert len(views["B"]) == len(grid) == 36 and not views["A"]
    queue_b = plan["feasibility"]["forecast"]["hosts"]["B"]["queue"]
    assert sum("component" in plan["units"][row["id"]]["coordinates"] for row in queue_b) == 1
    assert len(capture_terms(plan, "B", public, registration, tmp_path / "out", tmp_path / "custody", wall_seconds=180)[0]) == 36


@pytest.mark.parametrize("omit_pilot", [False, True])
def test_plausible_manifests_cannot_replace_scientific_work(omit_pilot):
    public, registration, inputs = full_inputs()
    inputs["synthetic"] = False
    for side, host in inputs["profiles"].items():
        host.update(start_utc="2030-01-01T00:00:00+00:00", stop_utc="2031-01-01T00:00:00+00:00",
                    **{f"{field}_sha256": hash_json([side, field])
                       for field in ("profile", "campaign_host", "authorization")})
    for detail in inputs["work"].values():
        detail.update(measurement_sha256=hash_json("plausible comparison"), cells=[])
    if omit_pilot:
        inputs["work"]["qualification:B02"].update(disposition="excluded", reason_sha256=hash_json("omit pilot"))
    plan = build(project_root(), inputs, public=public, registration=registration)
    assert any(gate.startswith("qualification:B02:") for gate in plan["gates"])


def test_phase_b_checks_actual_local_a_pin_and_assigned_route_results(tmp_path):
    public, registration, inputs = full_inputs()
    plan = build(project_root(), inputs, public=public, registration=registration)
    side = "A"
    source = plan["source"]
    host = plan["profiles"][side]["campaign_host_sha256"] = hash_json("simulated campaign host")
    identity = dict(host_sha256=host, revision=source["revision"], tree=source["tree"])
    a = dict(phase="A", state="local-build-reproduced", source_and_platform=identity,
             compact_release_sha256=campaign.RELEASE_PIN, native_library_sha256=hash_json("native"),
             requirements_dev_sha256=hash_json("requirements"))
    write_json(tmp_path / "a.json", a)
    refs = {"A": dict(path="a.json", sha256=hash_json(a))}
    b = dict(phase="B", state="development-evidence-audited", phase_a_sha256=hash_json("wrong A"),
             qualification=dict(source_and_platform=identity | {"roster_sha256": plan["inventory"]["roster_sha256"]},
                                merged_evidence={"B02": {"status": "FAILED"}}))
    for correct, reason in ((False, "verified Phase A"), (True, "assigned development work")):
        if correct:
            b["phase_a_sha256"] = hash_json(a)
        name = f"b-{correct}.json"
        write_json(tmp_path / name, b)
        refs["B"] = dict(path=name, sha256=hash_json(b))
        with pytest.raises(ValueError, match=reason):
            phase_evidence({"_base": tmp_path, "phase_receipts": refs}, plan, side, "B")


@pytest.mark.parametrize("partial", [False, True])
def test_full_roster_reconciliation_preserves_parent_analysis(tmp_path, partial):
    public, registration, inputs = full_inputs()
    root = project_root()
    plan = build(root, inputs, public=public, registration=registration)
    assert len(plan["inventory"]["qualification_families"]) == 45 and len(plan["inventory"]["operations"]) == 15
    assert plan["feasibility"]["status"] == "EXACT_ESTIMATE"
    assert {"synthetic evidence", "independent two-host execution authorization and verified side capture"} <= set(plan["gates"])
    grid, views = child_views(plan, public, registration)
    assert grid == study_grid(public, registration)
    assert {len(view) for view in views.values()} == {18}
    assert len(plan["paired"]["components"]) == 2 and plan["paired"]["offers"] == 36
    stress = [row for row in plan["units"].values() if "stress_level" in row["coordinates"]]
    assert {row["coordinates"]["stress_level"] for row in stress} == set(range(6))
    assert all(len(row["variants"]["arm"]) == 4 for row in stress)
    manifests = {side: tmp_path / f"{side}.json" for side in SIDES}
    observations = {side: tmp_path / f"observations-{side}.json" for side in SIDES}
    pins, projection_pins, expected_scores = {}, {}, {}
    cells = {cell["index"]: cell for entries in plan["paired"]["components"].values() for cell in entries}
    for side in SIDES:
        omit = {key for key in assigned(plan, side) if "component" in plan["units"][key]["coordinates"]} if partial and side == "B" else set()
        manifest = make_side(plan, side, omit=omit)
        write_json(manifests[side], manifest)
        pins[side] = hash_json(manifest)
        results = []
        if not omit:
            for index, spec in views[side]:
                for demand, opaque in zip(spec["demands"], cells[index]["offers"], strict=True):
                    score = dict(strict=index % 2 == 0, operational=index % 2 == 0,
                                 semantic_harm=False, reader_cuda_ns=100 + index)
                    expected_scores[spec["key"], demand["id"]] = score
                    results.append(dict(cell=cells[index]["id"], offer=opaque["id"], **score))
        observed = dict(kind="synthetic-paired-observations", binding=binding(plan, side),
                        grid_sha256=plan["paired"]["grid_sha256"], side_receipt_sha256=pins[side], observations=results)
        write_json(observations[side], observed)
        projection_pins[side] = hash_json(observed)
    closure = dict(schema=1, kind="prima-act-global-capture-closure", plan=plan["digest"], side_receipts=pins,
                   grid_sha256=plan["paired"]["grid_sha256"], approver=hash_json("independent reviewer"),
                   state="authorized-terminal-partial" if partial else "complete")
    closure_path = tmp_path / "closure.json"
    write_json(closure_path, closure)
    open_index = reconcile(plan, manifests, pins)
    with pytest.raises(ValueError, match="before scoring"):
        paired_estimation(plan, public, registration, open_index, observations, projection_pins)
    index = reconcile(plan, manifests, pins, closure=closure_path, closure_sha256=hash_json(closure))
    result = paired_estimation(plan, public, registration, index, observations, projection_pins)
    kwargs = dict(weights=registration["mixture"], draws=32, seed=123)
    assert result["scheduled_offers"] == 36 and result["audited_offers"] == (18 if partial else 36)
    assert result["estimates"] == paired_estimates(grid, expected_scores, **kwargs)
    assert result["depth_by_reuse"] == depth_by_reuse(grid, expected_scores, **kwargs)
    with pytest.raises(ValueError, match="frozen ownership or host"):
        reconcile(plan, {"A": manifests["B"], "B": manifests["A"]}, {"A": pins["B"], "B": pins["A"]})
    with pytest.raises(ValueError, match="independently retained digest"):
        reconcile(plan, manifests, pins | {"B": pins["A"]})


def test_reservation_recovery_rejects_replay_or_lost_terminal(tmp_path):
    custody = tmp_path / "custody"
    custody.mkdir()
    identity = dict(plan=hash_json("plan"), side="A", host=hash_json("host"))
    first = hash_json(Reservations.genesis(identity))
    initialize_reservations(custody, tmp_path / "run", identity, first)
    key = hash_json("work")
    chain = Reservations(custody, identity, first)
    start = chain.start(key, 10, False)
    with pytest.raises(ValueError, match="duplicate reservation"):
        chain.start(key, 10, False)
    with pytest.raises(ValueError, match="head differs"):
        Reservations(custody, identity, first)
    chain.append("terminal", work=key, attempt=start["attempt"], state="interrupted", budget_ms=10_000,
                 evidence_sha256=hash_json("watchdog"), returncode=124)
    resume = Reservations(custody, identity, chain.head).start(key, 5, True)
    assert resume["resume_from"] == start["attempt"]
    terminal = custody / "000000002.json"
    terminal.unlink()
    with pytest.raises(ValueError, match="gap"):
        Reservations(custody, identity, chain.head)


def test_failed_terminal_write_keeps_the_start_unresolved(tmp_path, monkeypatch):
    custody = tmp_path / "custody"
    custody.mkdir()
    identity = dict(plan=hash_json("plan"), side="B", host=hash_json("host"))
    genesis = hash_json(Reservations.genesis(identity))
    initialize_reservations(custody, tmp_path / "run", identity, genesis)
    chain = Reservations(custody, identity, genesis)
    key = hash_json("work")
    start = chain.start(key, 60, False)
    head = chain.head

    def full_disk(*_):
        raise OSError("simulated full disk")

    monkeypatch.setattr(split_receipts, "durable_json", full_disk)
    with pytest.raises(OSError, match="full disk"):
        chain.append("terminal", work=key, attempt=start["attempt"], state="complete", budget_ms=60_000,
                     evidence_sha256=hash_json("too early"), returncode=0)
    assert chain.head == head and chain.latest[key] == start
    assert Reservations(custody, identity, head).latest[key] == start


@pytest.mark.skipif(os.name != "nt", reason="paired supervisor supports Windows")
def test_side_capture_occurrences_use_real_anchor_verifier_and_global_storage_indices(tmp_path, monkeypatch):
    public, registration, inputs = full_inputs()
    plan = build(project_root(), inputs, public=public, registration=registration)
    monkeypatch.setattr(paired_study, "materialize_cell", lambda path, spec, *_: (
        path.mkdir(parents=True), write_json(path / "inputs.json", spec), write_json(path / "sealed.json", {"fixture": True})))
    merged_positions = []
    for side in SIDES:
        out, anchor = tmp_path / f"side {side} Ω", tmp_path / f"custodian {side}"
        approval = hash_json(["synthetic approval", side])
        view, terms = capture_terms(plan, side, public, registration, out, anchor, wall_seconds=180)
        split = (view, terms)
        initial = paired_study.initialize_execution(public, registration, out, approval, anchor, split=split)["head_sha256"]

        def fake_worker(_argv, _deadline, _log, *, usage, **_kwargs):
            session_file, = (out / "executions").glob("*.json")
            session = read_json(session_file.read_bytes())["session"]
            head = file_hash(sorted(anchor.glob("*.json"))[-1])
            paired_study.verify_execution(public, registration, out, approval, anchor, head, active_session=session, split=split)
            serving = SimpleNamespace(worker=SimpleNamespace(provenance=registration["model"]), output_cap=48)
            paired_study.run_study(public, registration, out, serving, session, split=split)
            usage["remaining_job_processes"] = 0
            return 0

        monkeypatch.setattr(paired_study, "run_owned", fake_worker)
        result = paired_study.supervise_study(public, registration, out, 90, approval, [], anchor=anchor, trusted_head=initial,
                                              split=split)
        verified = paired_study.verify_execution(public, registration, out, approval, anchor, result["head_sha256"], split=split)
        assert verified["status"] == "complete" and verified["audited_cells"] == 18
        with pytest.raises(ValueError, match="identity changed"):
            paired_study.verify_execution(public, registration, out, approval, anchor, result["head_sha256"])
        merged_positions.extend(tuple(cell["storage"]) for cell in view)
    grid = study_grid(public, registration)
    assert sorted(merged_positions) == sorted(tuple(cell["storage"]) for cell in grid)


def test_prepare_validates_only_owned_content_without_downloading(tmp_path, monkeypatch):
    real = tmp_path / "assigned bytes café"
    real.write_bytes(b"asset")
    key = digest(b"asset")
    other = digest(b"other")
    plan = {"digest": digest(b"example"), "profiles": {"A": profile("A")},
            "assets": {key: asset(5), other: asset(5)}, "feasibility": {"forecast": {"hosts": {"A": {"assets": [key]}}}}}
    local = {"_base": tmp_path, "assets": {key: real.name, other: "unassigned"}}
    monkeypatch.setattr("prima_act.benchmarks.datasets.fetch", lambda *_a, **_k: pytest.fail("dry prepare attempted a download"))
    report = prepare(plan, "A", local, download=False, seconds=10)
    assert report["assets"] == {key: "verified"} and report["ready"]
    real.write_bytes(b"changed")
    assert not prepare(plan, "A", local, download=False, seconds=10)["ready"]


def test_incremental_volume_admission_credits_already_staged_bytes(tmp_path, monkeypatch):
    gib = 1024**3
    monkeypatch.setattr(local_preflight, "disk_usage", lambda _: SimpleNamespace(total=100*gib, used=60*gib, free=40*gib))
    volumes = local_preflight.storage_volumes([("output", tmp_path, 20*gib)], output_floor=1)
    assert local_preflight.require_storage(volumes)[0]["required_incremental_bytes"] == 20*gib


def test_beir_coverage_keeps_verified_singleton_protocols_separate(tmp_path, monkeypatch):
    names = ("original-wall-v2", "longer-wall-v3")
    work = {hash_json(name): dict(route=campaign.BEIR_SWEEP, coordinates=dict(timing_protocol=name, corpus="fiqa")) for name in names}
    source = {"revision": "a", "tree": "b"}
    profile_pin = hash_json("synthetic host")
    plan = dict(digest=hash_json("plan"), units=work, source=source,
                profiles={"A": dict(identity_sha256=hash_json("installation"), campaign_host_sha256=profile_pin)},
                feasibility=dict(assignments={key: ["A"] for key in work}))
    paths, pins = [], []
    for name in names:
        folder = tmp_path / name
        folder.mkdir()
        status = dict(rows=[dict(route=campaign.BEIR_SWEEP, status="REAL_AUDITED_SAMPLE",
                                 tested_variant=dict(protocol=name, corpora=["fiqa"]))])
        write_json(folder / "status.json", status)
        paths.append(str(folder))
        pins.append(hash_json(status))
    calls = []

    def merge(root, runs, digests, *, allow_single):
        assert allow_single and len(runs) == len(digests) == 1
        variant = read_json((runs[0] / "status.json").read_bytes())["rows"][0]["tested_variant"]
        calls.append(variant["protocol"])
        return dict(source_and_platform=source | dict(host_sha256=profile_pin),
                    merged_evidence={campaign.BEIR_SWEEP: dict(tested_variant=variant)})

    monkeypatch.setattr(campaign, "merge_qualification", merge)
    result = merge_beir(project_root(), plan, "A", paths, pins)
    assert set(calls) == set(result["protocols"]) == set(names)


def test_dispatch_denies_unowned_and_unsupported_modes_before_original(tmp_path, monkeypatch):
    public, registration, inputs = full_inputs()
    plan = build(project_root(), inputs, public=public, registration=registration)
    plan_path = tmp_path / "trusted plan.json"
    write_json(plan_path, plan)
    targets = {side: tmp_path / f"side {side}.json" for side in SIDES}
    for side, path in targets.items():
        write_json(path, dict(schema=1, binding=binding(plan, side), run_root=str(tmp_path / side)))
    monkeypatch.setattr("prima_act.benchmarks.split_campaign.original", lambda *_a, **_k: pytest.fail("unexpected dispatch"))
    key = next(key for key in assigned(plan, "A") - assigned(plan, "B") if plan["units"][key]["label"] == "release:inventory")
    fields = dict(Mode="Run", SplitPlan=str(plan_path), SplitDigest=plan["digest"], WorkId=key)
    with pytest.raises(ValueError, match="not assigned"):
        dispatch(project_root(), "unused", "B", fields | {"SideConfig": str(targets["B"])})
    with pytest.raises(ValueError, match="unsupported"):
        dispatch(project_root(), "unused", "A", fields | {"SideConfig": str(targets["A"])})
    with pytest.raises(ValueError, match="different host"):
        dispatch(project_root(), "unused", "A", fields | {"SideConfig": str(targets["B"])})
    with pytest.raises(ValueError, match="retained digest"):
        dispatch(project_root(), "unused", "A", fields | {"SplitDigest": "0" * 64})


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell entry points")
def test_both_wrappers_build_identically_and_fail_closed_with_unicode_paths(tmp_path):
    root = project_root()
    public, registration, inputs = full_inputs()
    folder = tmp_path / "Space 測試"
    folder.mkdir()
    paths = {}
    for name, value in (("PublicSchedule", public), ("Registration", registration), ("SplitInputs", inputs)):
        path = paths[name] = folder / f"{name} Δ.json"
        write_json(path, value)
    powershell = shutil.which("powershell")
    assert powershell
    plans = []
    for side in SIDES:
        destination = folder / f"{side} plan.json"
        wrapper = [powershell, "-NoProfile", "-File", str(root / f"Run-PrimaAct-{side}.ps1"), "-ControllerPython", sys.executable]
        argv = [*wrapper, "-Mode", "BuildSplit", "-Destination", str(destination)]
        for name, path in paths.items():
            argv.extend([f"-{name}", str(path)])
        result = subprocess.run(argv, cwd=folder, capture_output=True, timeout=30)
        assert result.returncode == 0, result.stderr
        plans.append(destination.read_bytes())
        result = subprocess.run([*wrapper, "-Mode", "Run"], cwd=folder, capture_output=True, timeout=15)
        assert result.returncode == 2 and b"independently retained" in result.stderr
    assert plans[0] == plans[1]


@pytest.mark.skipif(os.name != "nt", reason="PowerShell child handoff")
def test_child_splats_arrays_and_preserves_exit_code(tmp_path):
    launcher = tmp_path / "Run-PrimaAct.ps1"
    launcher.write_text("""
param([string[]]$Route, [string[]]$SessionPath, [string]$ControllerPython, [switch]$EnableFiveHour)
if ($Route.Count -eq 2 -and $Route[0] -eq 'with spaces' -and $SessionPath.Count -eq 2 -and $EnableFiveHour) { exit 124 }
exit 7
""", encoding="utf-8")
    assert original(tmp_path, shutil.which("powershell"), dict(
        Route=["with spaces", "δοκιμή"], SessionPath=["café a", "測試"], EnableFiveHour=True)) == 124
