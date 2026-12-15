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
from prima_act.benchmarks.split_balance import COST_FIELDS, HOST_FIELDS, METRICS, SIDES, budgeted_units, solve, topological
from prima_act.benchmarks.split_campaign import dispatch, merge_beir, original, phase_evidence, prepare
from prima_act.benchmarks.split_inventory import build, hash_json, inventory, paired_contract, source_state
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


def full_inputs(schedule=None):
    root = project_root()
    public, registration = schedule if schedule else synthetic_schedule()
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


@pytest.mark.parametrize("slow", SIDES)
def test_calibration_waits_for_both_local_verifications(slow):
    public, registration, inputs = full_inputs()
    for label, row in inputs["work"].items():
        for side in row["costs"]:
            row["costs"][side] = cost(100_000 if label == "qualification:B02" else 100)
    inputs["work"]["qualification:B02"]["eligible"] = [slow]
    plan = build(project_root(), inputs, public=public, registration=registration)
    hosts = plan["feasibility"]["forecast"]["hosts"]
    queues = {side: {plan["units"][job["id"]]["label"]: job for job in host["queue"]}
              for side, host in hosts.items()}
    eligibility = queues["A"]["eligibility:C"]
    calibration = queues["A"]["operation:protected-calibration"]
    pilot = queues[slow]["qualification:B02"]
    unit = plan["units"][pilot["id"]]
    assert unit["costs"][slow] == cost(100_000)
    assert unit["task_seconds"][slow] == 120
    assert pilot["end_ms"] - pilot["start_ms"] == 120_000
    assert calibration["start_ms"] >= pilot["end_ms"]
    for queue in queues.values():
        verify = queue["verify:B"]
        assert verify["start_ms"] >= queue["verify:A"]["end_ms"]
        assert all(job["end_ms"] <= verify["start_ms"] for label, job in queue.items()
                   if label.startswith("qualification:"))
        assert verify["end_ms"] <= eligibility["start_ms"]
    assert eligibility["end_ms"] <= calibration["start_ms"]


def test_split_margin_can_exhaust_capacity():
    public, registration, inputs = full_inputs()
    inputs["work"]["qualification:B02"]["costs"] = {side: cost(100_001) for side in SIDES}
    for side in SIDES:
        inputs["profiles"][side]["reservation_ms"] = 119_999
    plan = build(project_root(), inputs, public=public, registration=registration)
    assert plan["feasibility"]["status"] == "SEARCH_LIMIT" and plan["gates"]
    pilot = next(row for row in plan["units"].values() if row["label"] == "qualification:B02")
    assert pilot["task_seconds"] == {"A": 121, "B": 121}
    rows, assets, profiles = golden()
    for side in SIDES:
        profiles[side]["reservation_ms"] = 59
    assert balance(rows, assets, profiles)["status"] == "EXACT_ESTIMATE"
    assert balance(budgeted_units(rows), assets, profiles)["status"] == "NO_CAPACITY"


def make_side(plan, side, *, omit=()):
    graph = {key: list(unit["depends"]) for key, unit in plan["units"].items()}
    for key, unit in plan["units"].items():
        if unit["label"] == "verify:B":
            graph[key].extend(dep for dep, row in plan["units"].items() if row["phase"] == "B" and row["route"])
    order = topological(graph)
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


def test_reconciliation_rejects_late_peer_verification(tmp_path):
    public, registration, inputs = full_inputs()
    plan = build(project_root(), inputs, public=public, registration=registration)
    labels = {row["label"]: key for key, row in plan["units"].items()}
    manifests = {side: make_side(plan, side) for side in SIDES}
    start = manifests["A"]["evidence"][labels["eligibility:C"]]["started_ms"]
    manifests["B"]["evidence"][labels["verify:B"]].update(started_ms=start, ended_ms=start + 20)
    paths = {side: tmp_path / f"{side}.json" for side in SIDES}
    for side, path in paths.items():
        write_json(path, manifests[side])
    with pytest.raises(ValueError, match="before an authorized dependency"):
        reconcile(plan, paths, {side: hash_json(row) for side, row in manifests.items()})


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


@pytest.mark.parametrize("paired_mode, term", [("whole", "whole_split"), ("two-host-candidate", "two_host")])
def test_phase_d_requests_and_verification_forward_the_frozen_plan(tmp_path, monkeypatch, paired_mode, term):
    public, registration = synthetic_schedule()
    registration["data"]["truth_sha256"] = hash_json("unavailable fixture truth")
    _, _, inputs = full_inputs((public, registration))
    plan = build(project_root(), inputs | {"paired_mode": paired_mode}, public=public, registration=registration)
    paths = {field: field + ".json" for field in campaign.PAIRED_PATHS - {"study_attestation"}}
    for field, value in (("public", public), ("registration", registration)):
        write_json(tmp_path / paths[field], value)
    for field in ("worker_python", "models", "library", "exposure_registry"):
        (tmp_path / paths[field]).write_bytes(b"test-only fixture bytes")
    catalog, operator = tmp_path / "plan.json", tmp_path / "operator.json"
    write_json(catalog, plan)
    write_json(operator, dict(schema=1, paired=paths | {"device": "cpu"}))
    monkeypatch.setattr("prima_act.benchmarks.split_campaign.original",
                        lambda *_args: pytest.fail("request entered original execution"))
    recipients = []
    for side in SIDES:
        owned = sorted(key for key in assigned(plan, side) if "component" in plan["units"][key]["coordinates"])
        if not owned:
            continue
        key = owned[0]
        local, output = tmp_path / f"{side}-side.json", tmp_path / f"{side}-request.json"
        run_root = tmp_path / f"{side} private runs"
        write_json(local, dict(schema=1, binding=binding(plan, side), run_root=str(run_root)))
        settings = dict(Mode="Request", Profile=campaign.FINAL, Phase="D", SplitPlan=str(catalog), SplitDigest=plan["digest"],
                        Config=str(operator), SideConfig=str(local), WorkId=key, RunPath=str(run_root / key),
                        Destination=str(output), BudgetSeconds=180, ProgressMode="Off")
        assert dispatch(project_root(), "unused", side, settings) == 0
        request = read_json(output.read_bytes())
        assert request["state"] == "pending independent approval"
        operation = request["operations"]["paired-study"]
        assert operation[term]["side"] == side and operation[term]["plan"] == plan["digest"]
        assert operation["inputs"]["truth"] == registration["data"]["truth_sha256"]
        assert not (run_root / key).exists()
        recipients.append((side, local, settings))
    assert len(recipients) == (1 if paired_mode == "whole" else 2)

    def original_verify(_root, _powershell, child, context):
        side, local, _ = next(row for row in recipients if str(row[1]) == context["side_config"])
        assert child["Mode"] == "Verify" and child["Phase"] == "D"
        assert context == dict(side=side, side_config=str(local), path=str(catalog), digest=plan["digest"])
        return 0

    monkeypatch.setattr("prima_act.benchmarks.split_campaign.original", original_verify)
    for side, _, settings in recipients:
        assert dispatch(project_root(), "unused", side, settings | {"Mode": "Verify"}) == 0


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


def test_correct_digest_cannot_approve_invented_beir_work():
    public, registration, inputs = full_inputs()
    inputs["synthetic"] = False
    for side, host in inputs["profiles"].items():
        host.update(start_utc="2030-01-01T00:00:00+00:00", stop_utc="2031-01-01T00:00:00+00:00",
                    **{f"{field}_sha256": hash_json([side, field])
                       for field in ("profile", "campaign_host", "authorization")})
    units, _, _ = inventory(project_root(), inputs["study"], paired_contract(public, registration), split_paired=True)
    paired_owners = iter(SIDES)
    for label, detail in inputs["work"].items():
        if not units[label]["replicated"]:
            detail["eligible"] = [next(paired_owners) if "component" in units[label]["coordinates"] else "A"]
        detail.update({field + "_sha256": hash_json([label, field])
                       for field in ("measurement", "dataset", "protocol", "schedule", "operation")})
        for measured in detail["costs"].values():
            measured["reservation_ms"] = 100
        if label == "qualification:B02" or label.startswith(
                (f"qualification:{campaign.STRESS}:", f"qualification:{campaign.PAIRED_REHEARSAL}")):
            arms = range(21) if label == "qualification:B02" else detail["covers"]["arm"]
            count = 1 if campaign.PAIRED_REHEARSAL in label else 3
            detail["cells"] = [dict(id=hash_json([label, arm]), arm=str(arm), offers=[
                dict(id=hash_json([label, arm, n]), occurrence=n, stratum="fixture") for n in range(count)])
                for arm in arms]
    plan = build(project_root(), inputs, public=public, registration=registration, trusted_inputs=hash_json(inputs))
    assert plan["input_pin_verified"]
    assert plan["feasibility"]["status"] == "MISSING_INPUTS", plan["gates"]
    assert sum("18 projections" in gate for gate in plan["gates"]) == 6
    assert sum("missing index asset" in gate for gate in plan["gates"]) == 6


def test_index_requires_correct_corpus_model_and_license():
    from prima_act.benchmarks.datasets import sources
    from prima_act.benchmarks.split_inventory import asset_closure
    from prima_act.benchmarks.split_sources import asset_gaps

    name = "beir/scifact.zip"
    _, method, upstream, provenance = sources()[name]
    release, model, index = map(hash_json, ["release", "model", "index"])
    assets = {release: asset(100) | dict(source_sha256=hash_json([name, method, upstream, provenance])),
              model: asset(200) | dict(kind="model"),
              index: asset(0) | dict(kind="index", index_bytes=400, depends=[release, model])}
    approved = {key: dict(declaration_sha256=hash_json(value), license_sha256=hash_json(provenance["license"]),
                          measurement_sha256=hash_json(["observed", key])) for key, value in assets.items()}
    units = {"key": dict(route=campaign.BEIR_SWEEP, label="timing", assets=list(assets), variants={"corpus": ["scifact"]})}
    assert not asset_gaps(units, assets, asset_closure(assets), approved)
    approved[release]["license_sha256"] = hash_json("other terms")
    assert any("catalog" in gap for gap in asset_gaps(units, assets, asset_closure(assets), approved))
    approved[release]["license_sha256"] = hash_json(provenance["license"])
    assets[index]["depends"].remove(model)
    gaps = asset_gaps(units, assets, asset_closure(assets), approved)
    assert any("derived" in gap for gap in gaps) and any("dependency" in gap for gap in gaps)


def test_future_confirmation_inputs_and_calibration_roster(tmp_path):
    from prima_act.benchmarks.split_sources import calibration_frame, frame_cells, named_input_pin

    early = dict(parameters={"count": 1024}, inputs={"models": hash_json("models")})
    for name, key in (("historical-freeze", "calibration"), ("historical-primary", "registration")):
        late = early | dict(inputs=early["inputs"] | {key: hash_json("result")})
        assert named_input_pin(name, early) == named_input_pin(name, late)
        assert hash_json(early) != hash_json(late)
        assert named_input_pin(name, early) != named_input_pin(name, late | dict(parameters={"count": 1}))
    path = tmp_path / "public.json"
    write_json(path, dict(units=[dict(id=str(i), group=str(i)) for i in range(512)]))
    frame = calibration_frame(path)
    unit = dict(operation="protected-calibration", label="calibration", variants={})
    assert len(frame_cells(unit, frame)) == 1024
    with pytest.raises(ValueError, match="disjoint"):
        frame_cells(unit, frame[:-1] + frame[:1])


def test_protocol_frames_join_replayed_grid_and_reject_changed_controls(tmp_path):
    from prima_act.benchmarks.certificate_panel import GATE_BLOCKS
    from prima_act.benchmarks.quick_plan import SEED
    from prima_act.benchmarks.split_sources import certificate_frame, executed_frame, frame_cells

    units = inventory(project_root(), "schedule")[0]
    gate = next(u for u in units.values() if campaign.CERTIFICATE_ROUTES.get(u["route"]) == "gate")
    grid = [dict(block=name, seed=SEED + i, arm_name=arm, demands=[dict(id="offer", group="history")])
            for i, name in enumerate(GATE_BLOCKS)
            for arm in (["C-metadata", "C-authority", "C-cert100"] if name == "authority" else ["C-cert100"])]
    blocks = certificate_frame(grid)
    assert len(frame_cells(gate, blocks)) == 7
    with pytest.raises(ValueError, match="seed"):
        frame_cells(gate, [block | dict(seed=SEED) for block in blocks])
    with pytest.raises(ValueError, match="order"):
        frame_cells(gate, blocks[:-1] + [blocks[-1] | dict(order=["C-authority"])])
    stress = units[f"qualification:{campaign.STRESS}:3"]
    actual = [dict(block="03", seed=SEED + 3, arm_name=arm, demands=[dict(id=i, group=i) for i in range(3)])
              for arm in reversed(stress["variants"]["arm"])]
    folder = tmp_path / campaign.STRESS / "level-03"
    folder.mkdir(parents=True)
    write_json(folder / "grid.json", actual)
    restored = frame_cells(stress, executed_frame(tmp_path, stress))
    assert len(restored) == 4 and sum(len(c["offers"]) for c in restored) == 12
    for cell in actual:
        cell["demands"][0]["id"] = 4
    assert restored != frame_cells(stress, certificate_frame(actual))
    with pytest.raises(ValueError, match="order"):
        frame_cells(stress, certificate_frame(actual[::-1]))
    wire = units[f"qualification:{campaign.BEIR_WIRE}"]
    blocks = [dict(group=hash_json(name), seed=17, order=["wire-batches-top100"],
                   demands=[hash_json([name, n]) for n in range(3)]) for name in campaign.QUALIFICATION_WIRE_CAPS]
    assert len(frame_cells(wire, blocks)) == 3
    with pytest.raises(ValueError, match="wire"):
        frame_cells(wire, blocks[:-1])
    rehearsal = units[f"qualification:{campaign.PAIRED_REHEARSAL}"]
    block = dict(group=hash_json("group"), seed=17, order=next(orders([{}], 17))[1], demands=[hash_json("offer")])
    assert len(frame_cells(rehearsal, [block])) == 9
    with pytest.raises(ValueError, match="nine-arm"):
        frame_cells(rehearsal, [block | dict(order=block["order"][::-1])])


def test_recompile_checks_frame_and_observations_after_rehash():
    from prima_act.benchmarks.split_sources import compile_inputs

    root = project_root()
    public, registration, template = full_inputs()
    template.pop("work")
    template.pop("synthetic")
    label = "operation:B05"
    key = hash_json("development slice")
    template["assets"][key] = asset(10)
    profiles = template["profiles"]
    for side in SIDES:
        profiles[side]["profile_sha256"] = hash_json(["profile", side])
    sources = {label: dict(exposure="protected-capture", assets=[key], operation_sha256=hash_json("command"),
                           observations={side: dict(profile_sha256=profiles[side]["profile_sha256"],
                                                    receipt_sha256=hash_json(["receipt", side]), costs=cost(10))
                                         for side in SIDES},
                           frame=[dict(group=hash_json("group"), order=["baseline", "paired"], seed=17,
                                       demands=[hash_json("item")] * 2)])}
    inputs, missing = compile_inputs(root, template, sources, public, registration)
    assert not any(reason.startswith(label + ":") for reason in missing)
    detail = inputs["work"][label]
    assert [[offer["occurrence"] for offer in cell["offers"]] for cell in detail["cells"]] == [[0, 1], [0, 1]]
    for mutate in ("order", "seed", "occurrence", "substitution", "omission", "coverage", "cost"):
        changed = deepcopy(inputs)
        row = changed["work"][label]
        first = row["cells"][0]
        if mutate == "order":
            row["cells"].reverse()
        elif mutate == "seed":
            first["seed"] += 1
        elif mutate == "occurrence":
            first["offers"][1]["occurrence"] = 0
        elif mutate == "substitution":
            first["offers"][1]["id"] = hash_json("other")
        elif mutate == "omission":
            first["offers"].pop()
        elif mutate == "coverage":
            row["assets"] = []
        else:
            row["costs"]["A"]["work_ms"] = 1
        row["schedule_sha256"] = hash_json(row["cells"])
        plan = build(root, changed, public=public, registration=registration, trusted_inputs=hash_json(changed),
                     sources=sources, trusted_sources=hash_json(sources))
        assert any(reason.startswith(label + ": supplied work differs") for reason in plan["gates"])


def test_pilot_compiler_matches_worker_order_and_redacts_public_inputs(tmp_path):
    from prima_act.benchmarks.pilot import pilot_trace, select_units
    from prima_act.benchmarks.split_sources import pilot_cells, pilot_source

    public = dict(units=[dict(id=str(i), group=str(i // 2), question="example question",
                              initial=dict(text="statement" * i), edit={}) for i in range(8)])
    path = tmp_path / "development.public.json"
    write_json(path, public)
    source = pilot_source(path)
    assert b"statement" not in encode(source) and b"question" not in encode(source)
    cells = pilot_cells(source)
    assert len(cells) == 21 and len({offer["id"] for row in cells for offer in row["offers"]}) == 63
    assert [row["arm"] for row in cells[-2:]] == ["selected-fixed"] * 2
    selected = select_units(public, 3)
    for index, cell in enumerate(cells):
        items = sorted(selected, key=lambda row: len(row["initial"]["text"])) if index in (0, 19) else selected
        _, demands = pilot_trace({}, items, cell["seed"], 1)
        assert cell["offers"] == [dict(id=hash_json([cell["id"], hash_json(item["id"]), hash_json(item["group"]), n]),
                                       stratum=item["stratum"], occurrence=index) for n, item in enumerate(demands)]
    source["histories"][0]["group"] = source["histories"][1]["group"]
    with pytest.raises(ValueError, match="cohort"):
        pilot_cells(source)


def test_sweep_rosters_bind_all_arms_and_disjoint_protocols():
    from prima_act.benchmarks.components import beir_arms, beir_timing_order
    from prima_act.benchmarks.split_inventory import sweep_cells

    seen = set()
    arms = beir_arms("counterbalanced-v2")
    for protocol in campaign.BEIR_SWEEP_CAPS:
        for corpus in campaign.BEIR_SWEEP_OFFERS:
            cells = sweep_cells(dict(corpus=corpus, timing_protocol=protocol))
            assert len(cells) == 27 * len(arms)
            for index in range(18):
                selected = [cell for cell in cells if cell["index"] == index]
                order = beir_timing_order(arms, index // 2, "counterbalanced-v2") if index % 2 == 0 else []
                assert [cell["arm"] for cell in selected] == list(arms) + order
                for cell in selected:
                    assert cell["seed"] == arms[cell["arm"]][1]
                    offer, = cell["offers"]
                    assert offer["id"] not in seen
                    seen.add(offer["id"])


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
    qualification = b["qualification"]
    for key in assigned(plan, side):
        row = plan["units"][key]
        if row["phase"] == "B" and row["route"]:
            result = qualification["merged_evidence"].setdefault(row["route"], {})
            result["status"] = "FIXTURE_ONLY"
            coords = row["coordinates"]
            result.setdefault("parts", []).append(dict(tested_variant=dict(
                stress_indices=[coords.get("stress_level")], corpora=[coords.get("corpus")],
                protocol=coords.get("timing_protocol"))))
    write_json(tmp_path / "complete.json", b)
    refs["B"] = dict(path="complete.json", sha256=hash_json(b))
    assert phase_evidence({"_base": tmp_path, "phase_receipts": refs}, plan, side, "B") == hash_json(b)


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
    import json
    from prima_act.benchmarks.resource_profile import destinations, profile_subject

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

        def fake_worker(_argv, _deadline, _log, *, usage, env, **_kwargs):
            session_file = out / "executions" / f"{_log.stem}.json"
            session = read_json(session_file.read_bytes())["session"]
            head = file_hash(sorted(anchor.glob("*.json"))[-1])
            paired_study.verify_execution(public, registration, out, approval, anchor, head, active_session=session, split=split)
            serving = SimpleNamespace(worker=SimpleNamespace(provenance=registration["model"]), output_cap=48)
            usage["remaining_job_processes"] = 0
            with monkeypatch.context() as worker:
                for name in (paired_study.PARENT_STOP, paired_study.PARTITION_STORAGE, "PRIMA_PAIRED_BLOCK_UPPER_NS"):
                    worker.setenv(name, env[name])
                if side == "B" and not list(out.glob("b/*/complete.json")):
                    # The shared mount has exactly six bytes, then loses one after the first seal.
                    worker.setattr(local_preflight, "disk_usage", lambda _: SimpleNamespace(
                        free=5 if list(out.glob("b/*/complete.json")) else 6))
                try:
                    paired_study.run_study(public, registration, out, serving, session, split=split)
                except SystemExit as error:
                    return error.code
            return 0

        monkeypatch.setattr(paired_study, "run_owned", fake_worker)
        profile_path = tmp_path / f"profile-{side}.json"
        host = {"installation_sha256": terms["host"]}
        paths = destinations(out, (), custody=anchor)
        work = {}
        for i, block in enumerate(dict.fromkeys(spec["block"] for spec in view)):
            workload = [spec for spec in view if spec["block"] == block]
            subject = profile_subject(host, workload, dict(registration_sha256=hash_json(registration)), paths)
            work[f"paired-study/{block}"] = dict(subject_sha256=subject, status="complete/audited",
                start_basis="cold-uncached", coverage="complete_unit", imported_units=0, evidence_sha256=hash_json(block),
                startup_ns=1_000_000_000, duration_ns=(85 if i and side == "A" else 3) * 1_000_000_000,
                storage=dict(output=dict(trace=1, checkpoint=1, logs=1), custody=dict(checkpoint=1),
                             temporary=dict(temporary=1)))
        write_json(profile_path, dict(schema=1, work=work))
        monkeypatch.setenv("PRIMA_CAMPAIGN_PAIRED_RESOURCE_PROFILE", json.dumps([str(profile_path), file_hash(profile_path)]))
        with pytest.raises(SystemExit) as stale:
            paired_study.supervise_study(public, registration, out, 90, approval, [], anchor=anchor, trusted_head=initial,
                                         startup_ns=0, split=split)
        assert stale.value.code == 3 and len(list(anchor.glob("*.json"))) == 1
        with pytest.raises(SystemExit) as slow:
            paired_study.supervise_study(public, registration, out, 90, approval, [], anchor=anchor, trusted_head=initial,
                                         startup_ns=0, split=split, executing_host=host)
        assert slow.value.code == 3 and len(list(paired_study.completed_cells(out, view))) == 9
        marker, = (out / "executions").glob("*.deferred")
        reason = read_json(marker.read_bytes())
        assert reason["additional_free_bytes"] == (1 if side == "B" else 0)
        assert (reason["minimum_additional_seconds"] > 0) == (side == "A")
        assert read_json((anchor / "000000002.json").read_bytes())["receipt"]["reason"] == "deferred-before-block"
        head = file_hash(anchor / "000000002.json")
        result = paired_study.supervise_study(public, registration, out, 150, approval, [], anchor=anchor, trusted_head=head,
                                              startup_ns=0, split=split, executing_host=host)
        verified = paired_study.verify_execution(public, registration, out, approval, anchor, result["head_sha256"], split=split)
        assert verified["status"] == "complete" and verified["audited_cells"] == 18
        with pytest.raises(ValueError, match="identity changed"):
            paired_study.verify_execution(public, registration, out, approval, anchor, result["head_sha256"])
        merged_positions.extend(tuple(cell["storage"]) for cell in view)
    grid = study_grid(public, registration)
    assert sorted(merged_positions) == sorted(tuple(cell["storage"]) for cell in grid)


def test_archive_reports_exact_uncompressed_allowance(tmp_path):
    from prima_act.benchmarks.research_archive import import_archive, write_archive

    archive = tmp_path / "sample.zip"
    paths = {name: tmp_path / name for name in ("one", "two")}
    for path in paths.values():
        path.write_bytes(b"12345")
    args = (archive, "20000101-000000-01234567", paths)
    with pytest.raises(ValueError, match="-StorageBytes 10"):
        write_archive(*args, 9)
    assert not archive.exists()
    checksum, count = write_archive(*args, 10)
    assert count == 2
    with pytest.raises(ValueError, match="-StorageBytes 10"):
        import_archive(archive, checksum, tmp_path / "restore", 9)
    for cap in (10, 11):
        restored, _ = import_archive(archive, checksum, tmp_path / str(cap), cap)
        assert all(file_hash(restored / name) == file_hash(path) for name, path in paths.items())


@pytest.mark.skipif(os.name != "nt", reason="paired supervisor supports Windows")
@pytest.mark.parametrize("partial,staged", [(False, False), (True, False), (False, True)])
def test_generated_capture_archives_feed_independent_full_grid_scoring(tmp_path, monkeypatch, partial, staged):
    from prima_act.benchmarks import split_capture_archive
    from prima_act.benchmarks.data import COHORTS, normalize
    from prima_act.benchmarks.named_custody import path_pin
    from prima_act.benchmarks.research_assurance import open_attestation
    from prima_act.benchmarks.split_side_evidence import reconstruct, seal_side
    from test_certificate import Native, Serving, crossed_fixture

    public, registration, truth, reader = crossed_fixture()
    original = public["blocks"][0]
    offer = original["demands"][0]
    family, identity = hash_json("second fixture history"), hash_json("second fixture offer")
    other = offer | dict(id=identity, group=family, question=offer["question"] + " In the second case?")
    public["blocks"].append(original | dict(id=hash_json("other stream"), source_families=[family], demands=[other]))
    for index, (block, order) in enumerate(orders(public["blocks"], 17)):
        block.update(order=order, seed=17 + index)
    truth["cases"][identity] = truth["cases"][offer["id"]] | {"demand_sha256": hash_json([family, other["question"]])}
    registration.update(design_schema=1, public_schedule_schema=2, arms=list(NINE_ARMS), estimand="STRICT-REUSE-DELIVERY-v1",
                        superiority_margin=None, contrasts=contrast_registration(), interaction=[list(row) for row in INTERACTION],
                        analysis_seed=29, analysis_draws=10, mixture={"stable": 1}, seed=17, reference_offers_per_second=1,
                        deadline_ns=750_000_000, deadline_multiples=[1], load_multiples=[1], repeat_count=1, independent_groups=2,
                        block_factors={block["id"]: dict(load_multiple=1, deadline_multiple=1, repeat=0) for block in public["blocks"]},
                        execution=dict(wall_seconds=90, minimum_output_free_bytes=1),
                        data=dict(public_sha256=hash_json(public), truth_sha256=hash_json(truth)))
    root = project_root()
    registration["host"] = {"source_revision": source_state(root)["revision"]}
    _, _, inputs = full_inputs((public, registration))
    frozen = build(root, inputs, public=public, registration=registration)
    # Preserve read-only replay of the contract 3 archive with its original single-scope allocation.
    units = {key: row | {"depends": []} for key, row in frozen["units"].items() if "component" in row["coordinates"]}
    owners = {key: frozen["feasibility"]["assignments"][key] for key in units}
    plan = {key: value for key, value in frozen.items() if key != "digest"} | dict(
        synthetic=False, execution_contract=3, units=units, feasibility=dict(assignments=owners))
    plan["digest"] = hash_json(plan)
    public_path, registration_path, truth_path = (tmp_path / name for name in ("public.json", "registered.json", "truth.json"))
    for path, value in ((public_path, public), (registration_path, registration), (truth_path, truth)):
        write_json(path, value)
    exposure, journal = tmp_path / "exposure", tmp_path / "journal"
    exposure.mkdir()
    journal.mkdir()
    history = {}
    for name in COHORTS:
        item = exposure / f"{name}.json"
        write_json(item, dict(schema=1, source=name, custodian_verified_complete=True, coverage_reference="fixture",
                              terms=[], member_ids=[]))
        history[name] = dict(path=item.name, sha256=file_hash(item))
    frame = exposure / "frame.json"
    lineages = {row["source_id"]: hash_json(row["source_id"]) for row in public["initial"]}
    members, mapping = {}, {}
    for i, demand in enumerate((offer, other)):
        member = mapping[demand["id"]] = hash_json(["fixture member", i])
        members[member] = dict(partition="paired-final", terms=["family:" + demand["group"],
                               "question:" + digest(normalize(demand["question"]).encode()),
                               "source:" + lineages[public["initial"][i]["source_id"]]])
    write_json(frame, dict(schema=1, kind="paired-exposure-frame", study="fixture", public_sha256=hash_json(public),
                           history=history, journal_sha256=hash_json({}), journal_bindings={}, source_lineages=lineages,
                           offers=mapping, members=members))
    monkeypatch.setattr(split_capture_archive, "open_attestation", lambda *args: open_attestation(*args, allow_fixture=True))
    paths, pins, archives, captures, verified = {}, {}, {}, {}, {}
    review_host = hash_json("third fixture installation")
    binding_inputs = dict(inputs={key: file_hash(path) for key, path in (
        ("public", public_path), ("registration", registration_path), ("truth", truth_path), ("exposure_registry", frame))},
        parameters={"device": "fixture"})
    if staged:
        from test_split_decisions import staged_campaign

        plan, configs, identities, grants, dependencies = staged_campaign(tmp_path, "AB", monkeypatch, plan, binding_inputs)
    for side in SIDES:
        work, = [key for key in assigned(plan, side) if key in units]
        host = tmp_path / f"VM {side}"
        host.mkdir()
        out, custody, approval_dir = host / "runs", host / "outer anchor", host / "approval"
        if staged:
            out, custody = tmp_path / side, tmp_path / f"custody {side}"
        else:
            custody.mkdir()
        approval_dir.mkdir()
        run, anchor = out / work, host / "inner anchor"
        split = capture_terms(plan, side, public, registration, run, anchor, wall_seconds=90)
        action = binding_inputs | dict(two_host=split[1])
        scoped = dict(id="fixture", mode="estimation", scope=["B07"], operations={"paired-study": action})
        stages = {
            "approval to execute": dict(authorized=True, allowed_purpose="estimation"),
            "independent semantic reviews": dict(independent_coordinator_verified=True, unresolved=0),
            "protected replay and exclusions": dict(unresolved_exposures=[], intersections=[], identity_frame_sha256=file_hash(frame)),
        }
        receipts = {}
        revision = plan["source"]["revision"]
        for i, (stage, details) in enumerate(stages.items()):
            item = approval_dir / f"stage-{i}.json"
            write_json(item, dict(schema=1, stage=stage, source_revision=revision, scope_sha256=hash_json(scoped),
                                  scope=["B07"], required=1, observed=1, **details))
            receipts[stage] = dict(path=item.name, sha256=file_hash(item))
        attestation = approval_dir / "study-attestation.json"
        write_json(attestation, dict(schema=1, namespace="fixture", source_revision=revision, scope=["B07"],
                                     scope_sha256=hash_json(scoped), mode="estimation", plan=scoped, receipts=receipts))
        approval = file_hash(attestation)
        initial = paired_study.initialize_execution(public, registration, run, approval, anchor, split=split)["head_sha256"]
        import ctypes
        from time import perf_counter_ns
        from prima_act.benchmarks import campaign_watchdog
        from prima_act.benchmarks.split_campaign import paired_attempts
        from prima_act.benchmarks.split_paired import CONTEXT

        terms = dict(output_path_sha256=path_pin(out), custody_path_sha256=path_pin(custody), operations={
            work: dict(operation_sha256=hash_json(action), config_sha256=hash_json("fixture config"), max_seconds=60)})
        allocation = dict(schema=1, kind="custodian-split-allocation", plan=plan["digest"], owners=owners, approver=review_host,
                          hosts={name: binding(plan, name)["host"] for name in SIDES}, eligibility_sha256=hash_json("eligibility"),
                          tolerance_ppm=None, per_side={name: terms for name in SIDES})
        if staged:
            binding_record = identities[side]
            allocation_sha = binding_record["allocation_sha256"]
            genesis = configs[side]["head_sha256"]
        else:
            write_json(host / "allocation.json", allocation)
            allocation_sha = hash_json(allocation)
            binding_record = binding(plan, side) | dict(allocation_sha256=allocation_sha)
            genesis = hash_json(Reservations.genesis(binding_record))
            initialize_reservations(custody, out, binding_record, genesis)
        ledger = Reservations(custody, binding_record, genesis)
        inner_head = initial
        folder = out / f"{work}.watchdog"

        def execute_worker(_argv, _deadline, log, *, usage, **_kwargs):
            usage["remaining_job_processes"] = 0
            if index == 0:
                (run / f"stop.{log.stem}.request").touch()
                return None
            if index == 1 or partial and side == "B":
                return 124
            paired_study.run_study(public, registration, run, Serving(reader(), Native()), log.stem, split=split)
            return 0

        def controller(_argv, _deadline, _log, *, usage, **_kwargs):
            usage["remaining_job_processes"] = 0
            try:
                paired_study.supervise_study(public, registration, run, 60, approval, [], anchor=anchor,
                                             trusted_head=inner_head, split=split, campaign_clock=(entered, tick),
                                             startup_ns=0)
            except SystemExit as error:
                return error.code
            return 0

        monkeypatch.setattr(paired_study, "run_owned", execute_worker)
        monkeypatch.setattr(campaign_watchdog, "run_owned", controller)
        for index in range(3):
            ledger = Reservations(custody, binding_record, ledger.head)
            started = ledger.start(work, 60, index > 0, checkpoint=inner_head,
                                   scope=grants[side][work] if staged else None,
                                   prerequisites=dependencies if staged else None)
            with monkeypatch.context() as patch:
                patch.setenv(CONTEXT, encode({"head_sha256": ledger.head}).decode())
                entered = perf_counter_ns()
                tick = ctypes.WinDLL("kernel32").GetTickCount() & 0xffffffff
                code = campaign_watchdog.supervise([], folder, entered, 60, run=run,
                                                   clock=campaign_watchdog.monotonic_clock(entered, tick))
            state, evidence, elapsed, details = paired_attempts(run, anchor, ledger, work, code)
            assert state == ("interrupted" if index < 2 or partial and side == "B" else "complete")
            ledger.append("terminal", work=work, attempt=started["attempt"], state=state,
                          budget_ms=60_000, elapsed_ms=elapsed, charged_ms=elapsed,
                          evidence_sha256=evidence, returncode=code, **details)
            inner_head = details["inner_head"]
        receipt, *others = folder.glob("*.json")
        saved = receipt.read_bytes()
        receipt.write_bytes(others[0].read_bytes())
        with pytest.raises(ValueError, match="watchdog"):
            paired_attempts(run, anchor, ledger, work)
        receipt.write_bytes(saved)
        capture = archives[side] = host / "capture.zip"
        bundle = split_capture_archive.export_capture(SimpleNamespace(
            out=run, execution_anchor=anchor, export_archive=capture, study_attestation_sha256=approval,
            execution_anchor_sha256=inner_head, study_attestation=attestation, exposure_registry=frame,
            development_use_journal=journal, public=public_path, registration=registration_path,
            archive_storage_bytes=2**25), public, registration, split)
        assert bundle["archive_bytes"] == capture.stat().st_size and bundle["restore_bytes"] > 0
        captures[side] = dict(archive_sha256=bundle["archive_sha256"], approval_sha256=approval, head_sha256=inner_head)
        raw = host / "side verification.zip"
        local = dict(_base=host, allocation="allocation.json", allocation_sha256=allocation_sha, head_sha256=ledger.head,
                     availability=dict(paired_archive=captures[side]))
        if staged:
            local = configs[side] | local | {"_base": tmp_path}
        manifest = seal_side(root, plan, side, local, out, custody, raw, capture, 2**27)
        paths[side] = host / "side manifest.json"
        write_json(paths[side], manifest)
        pins[side] = file_hash(paths[side])
        verified[side] = reconstruct(root, plan, side, raw, file_hash(raw), ledger.head, allocation_sha, 2**27, host / "verify")
    closure = dict(schema=1, kind="prima-act-global-capture-closure", plan=plan["digest"], side_receipts=pins,
                   grid_sha256=plan["paired"]["grid_sha256"], approver=review_host, captures=captures,
                   state="authorized-terminal-partial" if partial else "complete")
    closure_path = tmp_path / "closure.json"
    write_json(closure_path, closure)
    index = reconcile(plan, paths, pins, closure=closure_path, closure_sha256=file_hash(closure_path), verified=verified)
    for side in SIDES:
        timings = verified[side]["attempt_timings"]
        assert len(timings) == (7 if staged else 3)
        actual = index["actual_hosts"][side]
        assert actual["active_ms"] == actual["charged_ms"] == sum(row["elapsed_ms"] for row in timings.values())
    monkeypatch.setattr(split_capture_archive, "installation_sha256", lambda: binding(plan, "A")["host"])
    with pytest.raises(ValueError, match="installation distinct"):
        split_capture_archive.close_and_score(plan, archives, closure, index, paths, truth=tmp_path / "unavailable",
                                              destination=tmp_path / "denied", storage_bytes=2**25,
                                              public=public, registration=registration)
    monkeypatch.setattr(split_capture_archive, "installation_sha256", lambda: review_host)
    dest = tmp_path / "independent"
    result = split_capture_archive.close_and_score(plan, archives, closure, index, paths, truth=truth_path, destination=dest,
                                                    storage_bytes=2**25, public=public, registration=registration)
    assert result["audited_cells"] == (9 if partial else 18) and result["offered_cells"] == 18
    rows = read_json((dest / "offers.json").read_bytes())
    report = read_json((dest / ("partial-report.json" if partial else "report.json")).read_bytes())
    assert len(rows) == 18 and sum(row["strict"] is None for row in rows) == (9 if partial else 0)
    assert all(row["offered_pairs"] == 2 for row in report["estimates"])
    grid, views = child_views(plan, public, registration)
    reference, reference_anchor = tmp_path / "single host", tmp_path / "single anchor"
    reference_approval = hash_json("single-host fixture approval")
    reference_head = paired_study.initialize_execution(public, registration, reference, reference_approval, reference_anchor)["head_sha256"]

    def single_worker(_argv, _deadline, _log, *, usage, **_kwargs):
        usage["remaining_job_processes"] = 0
        session, = (reference / "executions").glob("*.json")
        paired_study.run_study(public, registration, reference, Serving(reader(), Native()), session.stem)
        return 0

    monkeypatch.setattr(paired_study, "run_owned", single_worker)
    paired_study.supervise_study(public, registration, reference, 60, reference_approval, [],
                                 anchor=reference_anchor, trusted_head=reference_head)
    present = {spec["key"] for _, spec in views["A"]} if partial else {spec["key"] for spec in grid}
    retained = [(spec, cell) for spec, cell in paired_study.completed_cells(reference, grid) if spec["key"] in present]
    comparison = tmp_path / "reference scores"
    comparison.mkdir()
    expected = paired_study.score_verified_cells(public, registration, truth_path, comparison, grid, retained,
                                                  dict(status="interrupted" if partial else "complete"))
    for field in ("estimates", "depth_by_reuse", "independent_reference"):
        assert report[field] == expected[field]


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
    template = folder / "template.json"
    write_json(template, dict(schema=1, study="example", profiles={"A": {}, "B": {}}, assets={}))
    for side in SIDES:
        destination = folder / f"{side} plan.json"
        wrapper = [powershell, "-NoProfile", "-File", str(root / f"Run-PrimaAct-{side}.ps1"), "-ControllerPython", sys.executable]
        compiled = folder / f"{side} compiled.json"
        result = subprocess.run([*wrapper, "-Mode", "CompileSplit", "-SplitInputs", str(template),
                                 "-Destination", str(compiled)], cwd=folder, capture_output=True, timeout=30)
        assert result.returncode == 0, result.stderr
        report = read_json(result.stdout)
        assert report["missing"] and report["input_sha256"] == file_hash(compiled)
        assert "qualification:B02" in read_json(compiled.read_bytes())["work"]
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


@pytest.mark.parametrize("panel,level,seeds", [
    ("core", 0, [17, 18, 19]), ("gate", 0, [17, 18, 19, 20, 21]), ("corpus", 0, [17, 18]),
    *((name, 0, [17]) for name in ("depth", "admission", "refresh", "drift", "policies")),
    *(("stress", i, [17 + i]) for i in range(6)),
])
def test_v2_split_schedule(tmp_path, monkeypatch, panel, level, seeds):
    from prima_act.benchmarks import certificate_panel as producer, quick_work
    from prima_act.benchmarks.split_campaign import terminal_result
    from prima_act.benchmarks.split_sources import certificate_frame, compile_work, executed_frame, frame_cells

    units = inventory(project_root(), "schedule")[0]
    label, unit = next((k, u) for k, u in units.items()
                       if campaign.CERTIFICATE_ROUTES.get(u["route"]) == panel
                       and u["coordinates"].get("stress_level", 0) == level)
    root = tmp_path / "comparison"
    root.mkdir()
    cohort = []
    for i in range(110):
        key = producer.GATE_CASE if not i else f"Q{i}/P{i}"
        cohort.append(dict(id=key, question=f"Count {i}?", group=str(i), relation=str(i),
                           initial=source(key, "1", f"Old {i}", "2022-01-01"),
                           edit=source(key, "2", f"New {i}", "2023-01-01")))
    write_json(root / "corpus.public.json", [u["initial"] for u in cohort])
    write_json(root / "development.public.json", dict(units=cohort))
    hashes = {p.name: file_hash(p) for p in root.iterdir()}
    hashes["development.truth.json"] = hash_json("unavailable")
    write_json(root / "census.json", dict(purpose=quick_work.PURPOSE, hashes=hashes))
    write_json(tmp_path / "manifest.json", dict(kind="prima-act-development", purpose=quick_work.PURPOSE,
                                                schema=1, seed=17))
    canonical = SimpleNamespace(rank=lambda q, rows, k: ([(i, 1.) for i in range(k)], "binding"),
                                probe=lambda binding, rows, cache: [0.] * len(rows), cache={})
    serving = SimpleNamespace(worker=SimpleNamespace(provenance={}), output_cap=32,
                              prepare_canonical=lambda *_: canonical)
    design = SimpleNamespace(fixed="full100", deadline_ns=10**9, rate=1, pilot_provenance={}, settings=dict)
    out = tmp_path / "run"
    folder = out / unit["route"]
    if panel == "stress":
        folder /= f"level-{level:02d}"
    folder.parent.mkdir(parents=True)

    class GridReady(Exception):
        pass

    def stop_before_worker(*args):
        raise GridReady

    monkeypatch.setattr(producer, "materialize_cell", stop_before_worker)
    with pytest.raises(GridReady):
        producer.run_panel(folder, tmp_path, design, serving, panel, index=level, profile=producer.V2)
    grid = producer.read(folder / "grid.json")
    blocks = certificate_frame(grid)
    assert blocks == executed_frame(out, unit)
    assert [b["seed"] for b in blocks] == seeds
    observations = {s: dict(profile_sha256=hash_json(s), receipt_sha256=hash_json([s]), costs=cost(10))
                    for s in unit["eligible"]}
    entry = dict(frame=blocks, assets=["fixture"], exposure=unit["scope"], operation_sha256=hash_json(label),
                 observations=observations)
    inputs = dict(profiles={s: dict(profile_sha256=hash_json(s)) for s in observations},
                  assets={"fixture": asset(1)}, sources={label: entry})
    work, missing = compile_work({label: unit}, inputs)
    assert not missing
    cells = frame_cells(unit, blocks)
    assert cells == work[label]["cells"] and len(cells) == len(grid)
    assigned_unit = dict(unit, cells=cells, manifest=work[label])
    write_json(out / "status.json", {})
    watchdog = tmp_path / "run.watchdog"
    watchdog.mkdir()
    write_json(watchdog / "receipt.json", dict(state="exited", exit_code=0, elapsed_ns=1, budget_seconds=1,
               process_tree=dict(remaining_job_processes=0), status_sha256=file_hash(out / "status.json")))
    monkeypatch.setattr(campaign, "verify_qualification", lambda *_: dict(rows=[
        dict(route=unit["route"], status="FIXTURE_ONLY")]))
    assert terminal_result(project_root(), out, assigned_unit, 0, {})[0] == "complete"
    if len(blocks) > 1:
        for replacement in (17, 99):
            with pytest.raises(ValueError, match="seed"):
                frame_cells(unit, [*blocks[:-1], dict(blocks[-1], seed=replacement)])
    index = next(i for i, b in enumerate(blocks) if len(b["order"]) > 1)
    for order in (blocks[index]["order"][:-1], blocks[index]["order"][::-1]):
        with pytest.raises(ValueError, match="order|arms"):
            frame_cells(unit, [*blocks[:index], dict(blocks[index], order=order), *blocks[index+1:]])
    pos = next(i for i in range(1, len(grid)) if grid[i]["block"] == grid[i-1]["block"])
    with pytest.raises(ValueError, match="unmatched"):
        certificate_frame([*grid[:pos], dict(grid[pos], seed=99)])
    substituted = deepcopy(blocks)
    substituted[0]["demands"][0] = hash_json("substitute")
    assert terminal_result(project_root(), out, dict(assigned_unit, cells=frame_cells(unit, substituted)), 0, {})[0] == "failed"
