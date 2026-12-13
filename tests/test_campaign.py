import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from time import perf_counter_ns, sleep

import pytest

from prima_act.benchmarks.beir_index import QUALIFICATION_WIRE_CAPS
from prima_act.benchmarks.campaign import (BEIR_SWEEP, BEIR_WIRE, BEIR_WIRE_PATHS, CERTIFICATE_REFERENCE, CERTIFICATE_TIMINGS,
                                            CLOUD_TARGET, CUSTODY, DEVELOPMENT, DEVELOPMENT_PATHS, DEVELOPMENT_PLAN, DEVELOPMENT_SAMPLE_PATHS,
                                            EXIT_FAILED, EXIT_INCOMPLETE, EXIT_TIMEOUT, LEDGER,
                                            PRIVATE_REPLAY, PUBLICATION, RELEASE_PIN, REVIEW, REVIEWED_FIXTURES, VERSIONQA,
                                            coverage, final_plan, merge_qualification, qualification_plan, qualify,
                                            reproduce_build, route_receipt, row_followup, verify_qualification)
from prima_act.benchmarks.quick_panels import BEIR_SWEEP_OFFERS
from prima_act.benchmarks.campaign_watchdog import qualification_history, supervise
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.paired_inventory import durable_json
from prima_act.benchmarks.protected_admission import GATES, cases, probe, verify
from prima_act.benchmarks.quick_process import NS
from prima_act.wire import read_json


ROOT = Path(__file__).resolve().parents[1]


def test_profile_plan_retains_every_route_and_explicit_fixture_overflow(tmp_path):
    rows, roster = coverage(ROOT)
    assert len(rows) == 45 and sum(row["legacy_v2"] for row in rows) == 28
    paths = {"wheelhouse": tmp_path, "native_library": tmp_path / "native.dll"}
    paths["native_library"].touch()
    no_room = qualification_plan(ROOT, tmp_path / "run", paths, 20)
    assert no_room["short_conflict"] and no_room["all_route_minimum_seconds"] is None
    assert no_room["overflow_routes"] == ["B00", "B01", "B03", *REVIEWED_FIXTURES,
                                          "Registration negative controls", "Recovery and audit tampering",
                                          "Guarded simulations", CUSTODY, REVIEW, *GATES, CLOUD_TARGET, PUBLICATION]
    assert [route for group in no_room["overflow_followups"] for route in group["routes"]] == no_room["overflow_routes"]
    for group in no_room["overflow_followups"]:
        followup = qualification_plan(ROOT, tmp_path / "followup", paths, group["budget_seconds"], group["routes"])
        assert not followup["overflow_routes"]
        assert group["budget_seconds"] - followup["finalization_reserve_seconds"] - group["allocated_seconds"] >= 15
        if "B00" in group["routes"]:
            assert followup["execution_order"][:2] == ["B00", "B01"]
    enough = qualification_plan(ROOT, tmp_path / "run", paths, 18000)
    assert enough["execution_order"][:2] == ["B00", "B01"]
    plan = qualification_plan(ROOT, tmp_path / "run", {}, 840)
    assert plan["roster_sha256"] == roster and plan["launch_readiness"] == "PARTIAL"
    assert plan["rows"][0]["status"] == "BLOCKED"
    assert {row["route"] for row in plan["rows"] if row.get("command")} == {
        "B03", "Guarded simulations", CUSTODY, REVIEW, *GATES, CLOUD_TARGET, PUBLICATION}
    campaign = final_plan(ROOT)
    assert campaign["launch_readiness"] == "BLOCKED"
    assert [phase["id"] for phase in campaign["phases"]] == list("ABCDEFGH")
    assert [(row["route"], row["source_entry"], row["variants"]) for row in campaign["route_expectations"]] == [
        (row["route"], row["source_entry"], row["coverage"]) for row in plan["rows"]]


def test_coverage_rejects_stale_routes_and_missing_production_variants(tmp_path):
    ledger = tmp_path / LEDGER
    ledger.parent.mkdir(parents=True)
    original = (ROOT / LEDGER).read_bytes()
    record = read_json(original)
    versionrag, = (row for row in record["coverage"] if row["route"] == "Live VersionRAG")
    versionrag["route"] = "Obsolete route"
    write_json(ledger, record)
    with pytest.raises(ValueError, match="executable route rosters disagree"):
        coverage(tmp_path)
    record = read_json(original)
    gate, = (row for row in record["coverage"] if row["route"] == "certificate-dev-v1-gate")
    gate["variant_dimensions"]["arm"].remove("C-metadata")
    durable_json(ledger, record)
    with pytest.raises(ValueError, match="production: certificate-dev-v1-gate arm"):
        coverage(tmp_path)


def test_operator_schema_matches_registered_input_groups():
    from runpy import run_path
    from prima_act.benchmarks import approved_campaign, campaign

    spec = run_path(str(ROOT / "tools/configure_campaign.py"))["schema"]()
    properties = spec["properties"]
    assert spec["required"] == ["schema"] and not spec["additionalProperties"]
    assert campaign.OPERATOR_PATHS | campaign.OPERATOR_GROUPS.keys() <= properties.keys()
    for name, fields in campaign.OPERATOR_GROUPS.items():
        assert set(properties[name]["required"]) == fields
        assert set(properties[name]["properties"]) == fields | (
            {"source_checkout"} if name in {"dedicated_development", "packing_development"} else set())
    assert set(properties["final_operations"]["properties"]) == approved_campaign.OPERATIONS.keys()


@pytest.mark.parametrize("mode", ["run", "resume"])
def test_paired_measurement_requires_explicit_owner_enablement(tmp_path, capsys, mode):
    from prima_act.benchmarks import campaign

    out = tmp_path / "paired"
    assert campaign.main([mode, "--profile", campaign.FINAL, "--phase", "D", "--run-path", str(out)]) == campaign.EXIT_INVALID
    assert "requires explicit owner enablement" in capsys.readouterr().err
    assert not out.exists()


def test_paired_command_passes_the_launcher_clock_to_the_supervisor(tmp_path):
    from types import SimpleNamespace

    from prima_act.benchmarks import campaign

    fields = campaign.PAIRED_PATHS | campaign.PAIRED_DIGESTS | {"device"}
    args = SimpleNamespace(mode="resume", budget_seconds=31, entered_ns=1_000_000, boot_tick=-17, run_path=tmp_path)
    command = campaign.paired_command({"paired": dict.fromkeys(fields, "fixture")}, args)
    assert command[-5:] == ["--wall-seconds", "31", "--campaign-clock", "1000000", "-17"]


def test_reviewed_sample_plan_admits_whole_approved_groups_without_journaling(tmp_path, monkeypatch):
    from prima_act.benchmarks import campaign, quick_panels, reviewed_qualification
    from prima_act.wire import digest, encode

    data = tmp_path / "data"
    data.mkdir()
    source = data / "public-hotpot.json"
    source.write_bytes(b"fixture")
    files = {key: tmp_path / key for key in reviewed_qualification.ASSETS - {"data"}}
    for key in ("worker_python", "models", "library"):
        files[key].write_bytes(key.encode())
    model = dict(device="cpu", manifest_sha256=file_hash(files["models"]),
                 worker_sha256=file_hash(ROOT / "tools/model_worker.py"))
    write_json(files["model_check"], {"status": "model_callbacks_verified", "model": model})
    manifest = dict(kind="prima-act-development-reservations", seed=quick_panels.SEED,
                    panels={"HotpotQA": dict(source_sha256=file_hash(source), groups={"linked": ["q1", "q2"]})})
    write_json(files["panels"], manifest)
    frame = "a" * 64
    write_json(files["development_approval"], dict(schema=1, purpose="development_only",
               status="authorized_development_reservation", reservations_sha256=digest(encode(manifest)),
               frames={"HotpotQA": frame}, study="synthetic test", custodian="synthetic test",
               approved_utc="2026-12-01T00:00:00+00:00", allow_oversized=False))
    profile = tmp_path / "profile.json"
    write_json(profile, {name: str(path) for name, path in files.items()} | dict(schema=1, route="B05", data=str(data),
               fixed="full100", deadline_ns=4 * NS, service_rate=0.25, groups=1, wall_seconds=150,
               approval_sha256=file_hash(files["development_approval"])))
    monkeypatch.setattr(reviewed_qualification, "pinned", lambda *_: source)
    monkeypatch.setattr(quick_panels, "verify_panel", lambda *_, **__: ({}, frame))
    operator = tmp_path / "operator.json"
    write_json(operator, {"schema": 1, "reviewed_samples": {"B05": profile.name}})
    out = tmp_path / "qualification"
    result = qualification_plan(ROOT, out, campaign.config(operator), 300, ["B05"])
    row, = (row for row in result["rows"] if row["route"] == "B05")
    assert row["allocated_seconds"] == 165 and row["tested_variant"]["cells"] == 12
    assert row["tested_variant"]["offers"] == 2 and row["tested_variant"]["groups"] == 1
    assert campaign.receipt_status("B05", row["tested_variant"]) == "REAL_AUDITED_SAMPLE"
    assert not out.exists() and not files["development_use_journal"].exists()
    files["development_approval"].write_bytes(b"{}")
    rejected = qualification_plan(ROOT, out, campaign.config(operator), 300, ["B05"])
    row, = (row for row in rejected["rows"] if row["route"] == "B05")
    assert row["status"] == "BLOCKED" and "independently supplied digest" in row["reason"]


def test_scifact_qualification_reserves_the_longer_cap_and_replays_historical_receipts(tmp_path, monkeypatch):
    from prima_act.benchmarks import beir_audit, campaign
    from prima_act.wire import encode

    name = "scifact"
    route = "B04-scifact"
    design = campaign.BEIR_SPOTS[name]
    planned = dict(projected=2, timed=1, roster_sha256=design["roster_sha256"])
    stage = dict(exit_code=0, remaining_job_processes=0, elapsed_ns=NS)
    execution = dict(offers={name: planned}, stages={name: stage}, timing_profile="counterbalanced-v2",
                     spot_check=design["id"], prior_execution_sha256=None,
                     model_check_sha256=design["model_check_sha256"], pilot_sha256=design["pilot_sha256"])
    write_json(tmp_path / "preflight.json", {"data": str(tmp_path)})
    monkeypatch.setattr(beir_audit, "verify", lambda *_, **__: dict(
        queries=2, query_ids_sha256=design["roster_sha256"], metrics={"full100": {"live_queries": 1}}))
    for cap in (240, 480):
        stage["cap_seconds"] = cap
        (tmp_path / "execution.json").write_bytes(encode(execution))
        assert beir_audit.qualification_spot(tmp_path)["corpus"] == name
    stage["cap_seconds"] = 481
    (tmp_path / "execution.json").write_bytes(encode(execution))
    with pytest.raises(ValueError, match="pinned terminal workload"):
        beir_audit.qualification_spot(tmp_path)

    monkeypatch.setattr(campaign, "beir_sample", lambda *_: (["beir-spot"], None))
    plan = qualification_plan(ROOT, tmp_path / "run", {"beir_spots": {"data": tmp_path}}, 600, [route])
    row, = (row for row in plan["rows"] if row["route"] == route)
    assert plan["execution_order"] == [route] and row["allocated_seconds"] == 525


def test_local_gpu_plan_schedules_the_bounded_real_paired_sample(tmp_path, monkeypatch):
    from subprocess import CompletedProcess
    from prima_act.benchmarks import campaign

    files = {name: tmp_path / name for name in campaign.REHEARSAL_PATHS}
    for file in files.values():
        file.touch()
    monkeypatch.setattr(campaign.subprocess, "run", lambda command, **_: CompletedProcess(command, 0,
                        b'{"counts":{"cells":9,"scheduled_arm_offers":9}}' if command[-1] == "--plan-only" else b""))
    plan = qualification_plan(ROOT, tmp_path / "run", {"paired_rehearsal": files}, 18000)
    paired, = (row for row in plan["rows"] if row["route"] == "Crossed paired-study")
    assert paired["command"][1].endswith("rehearse_local_paired.py") and paired["planned_arms"] == 9
    assert paired["command"][paired["command"].index("--seconds") + 1] == "1200"
    assert paired["allocated_seconds"] == 1215
    assert paired["tested_variant"] == {"edit": "changing", "histories": 1, "load_levels": 1, "deadline_levels": 1}
    assert plan["launch_readiness"] == "PARTIAL"
    short = qualification_plan(ROOT, tmp_path / "run", {"paired_rehearsal": files}, 900, [paired["route"]])
    paired, = (row for row in short["rows"] if row["route"] == "Crossed paired-study")
    assert paired["status"] == "NOT_RUN" and paired["allocated_seconds"] == 765
    assert paired["command"][paired["command"].index("--seconds") + 1] == "750"
    overflow = qualification_plan(ROOT, tmp_path / "run", {"paired_rehearsal": files}, 690)
    assert not overflow["short_conflict"] and paired["route"] in overflow["overflow_routes"]
    conflict = qualification_plan(ROOT, tmp_path / "run", {"paired_rehearsal": files}, 200)
    assert conflict["short_conflict"] and paired["route"] in conflict["overflow_routes"]
    monkeypatch.setattr(campaign.subprocess, "run", lambda command, **_: CompletedProcess(
        command, 0, b'{"counts":{"cells":9,"scheduled_arm_offers":9},"minimum_wall_seconds":905,"cold_profile_seconds":47.45}'))
    cold = qualification_plan(ROOT, tmp_path / "run", {"paired_rehearsal": files}, 900, [paired["route"]])
    assert cold["overflow_routes"] == [paired["route"]]
    assert cold["overflow_followups"][0]["budget_seconds"] >= 1215
    monkeypatch.setattr(campaign.subprocess, "run", lambda command, **_: CompletedProcess(command, 2, b""))
    stale = qualification_plan(ROOT, tmp_path / "run", {"paired_rehearsal": files}, 18000)
    row, = (row for row in stale["rows"] if row["route"] == paired["route"])
    assert row["status"] == "BLOCKED" and row["command"] is None and "production preflight" in row["reason"]


def test_feasibility_binds_the_build_and_each_development_session(tmp_path, monkeypatch):
    from prima_act.benchmarks import campaign

    identity = dict(revision="candidate", tree="tree", host_sha256="host", controller_sha256="controller")
    library = tmp_path / "native.dll"
    library.write_bytes(b"fixture")
    pin = file_hash(library)
    build, runs = tmp_path / "build.json", [tmp_path / name for name in ("first", "second")]
    write_json(build, dict(schema=1, phase="A", state="local-build-reproduced", source_and_platform=identity,
                          compact_release_sha256=campaign.RELEASE_PIN, native_library_sha256=pin))
    for run in runs:
        run.mkdir()
        write_json(run / "plan.json", {"native_library_sha256": pin})
    union = dict(source_and_platform=dict(identity, roster_sha256=coverage(ROOT)[1]), without_verified_variant_parity=["B05"])
    monkeypatch.setattr(campaign, "merge_identity", lambda root: identity)
    monkeypatch.setattr(campaign, "merge_qualification", lambda root, sessions, pins: union)
    trusted = file_hash(build)
    result = campaign.verify_feasibility(ROOT, build, trusted, runs, ["one", "two"], library)
    assert result["qualification"] == union and result["phase_a_sha256"] == trusted
    assert result["protected_measurement_authorized"] is False
    with pytest.raises(ValueError, match="independently retained Phase A digest"):
        campaign.verify_feasibility(ROOT, build, "wrong", runs, ["one", "two"], library)
    durable_json(runs[1] / "plan.json", {"native_library_sha256": "other"})
    with pytest.raises(ValueError, match="session differs from the verified target native asset"):
        campaign.verify_feasibility(ROOT, build, trusted, runs, ["one", "two"], library)


def test_build_reproduction_requires_both_frozen_handoffs_and_target_asset(tmp_path, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile

    from prima_act.benchmarks import campaign
    from prima_act.wire import digest

    revision, lock_bytes = "fixture-revision", b"fixture dependency lock\r\n"
    archive = BytesIO()
    with ZipFile(archive, "w") as exported:
        exported.writestr("requirements-dev.txt", lock_bytes)
    identity = dict(revision=revision, tree="fixture-tree", host_sha256="fixture-host", controller_sha256="fixture-controller")
    report = dict(source_and_platform=dict(identity, roster_sha256=coverage(ROOT)[1]),
                  merged_evidence={key: {"session_sha256": "fixture"} for key in ("B00", "B01", "B03", PRIVATE_REPLAY)},
                  sessions=[{"state": "incomplete"}])
    monkeypatch.setattr(campaign, "merge_qualification", lambda *args: report)
    monkeypatch.setattr(campaign, "merge_identity", lambda root: identity)
    monkeypatch.setattr(campaign.subprocess, "check_output", lambda *args, **kwargs: archive.getvalue())
    (tmp_path / "B00").mkdir()
    write_json(tmp_path / "B00/receipt.json", dict(revision=revision, lock_sha256=digest(lock_bytes)))
    native = tmp_path / "native.dll"
    native.write_bytes(b"fixture native")
    write_json(tmp_path / "plan.json", dict(native_library_sha256=file_hash(native)))
    result = reproduce_build(ROOT, [tmp_path], ["fixture"], native)
    assert result["state"] == "local-build-reproduced" and result["independent_second_host"] == "UNVERIFIED"
    native.write_bytes(b"changed target native")
    with pytest.raises(ValueError, match="target deployment asset differs"):
        reproduce_build(ROOT, [tmp_path], ["fixture"], native)
    report["merged_evidence"].pop(PRIVATE_REPLAY)
    with pytest.raises(ValueError, match="compact/private replay"):
        reproduce_build(ROOT, [tmp_path], ["fixture"], native)


def test_historical_replay_uses_the_pinned_release_and_reports_only_local_variants(tmp_path):
    data, archive = tmp_path / "data", tmp_path / "archive.zip"
    for domain in ("software", "legal"):
        (data / f"versionqa-{domain}").mkdir(parents=True)
    archive.touch()
    inputs = {"versionqa_data": data, "private_replay": {"archive": archive, "development": data}}
    plan = qualification_plan(ROOT, tmp_path, inputs, 18000)
    replay = {row["route"]: row for row in plan["rows"] if row["route"] in {VERSIONQA, PRIVATE_REPLAY}}
    for row in replay.values():
        assert row["command"][1].endswith("verify_final_release.py") and RELEASE_PIN in row["command"]
    assert replay[PRIVATE_REPLAY]["tested_variant"]["host"] == ["same-host"]
    path = tmp_path / VERSIONQA / "receipt.json"
    path.parent.mkdir()
    receipt = dict(status="PASS", outer_digest="PASS", release_sha256=RELEASE_PIN,
                   versionqa_originals={"software": {"exact": 1}})
    write_json(path, receipt)
    with pytest.raises(ValueError, match="both VersionQA mappings"):
        route_receipt(tmp_path, VERSIONQA)
    receipt["versionqa_originals"]["legal"] = {"exact": 1}
    durable_json(path, receipt)
    assert route_receipt(tmp_path, VERSIONQA)["receipt"] == f"{VERSIONQA}/receipt.json"


def test_dedicated_diagnostic_never_downsamples_its_frozen_command(tmp_path, monkeypatch):
    from prima_act.wire import encode

    inputs = {name: tmp_path / name for name in DEVELOPMENT_PATHS}
    for path in inputs.values():
        path.touch()
    paths = {"dedicated_development": inputs}
    checkout = tmp_path / "frozen clone"
    checkout.mkdir()
    inputs["source_checkout"] = checkout
    original = subprocess.CompletedProcess

    def preview(command, *, cwd, env, **kwargs):
        assert cwd == checkout and env["PYTHONPATH"] == str(checkout / "src") and command[-1] == "--plan-only"
        return original(command, 0, encode(dict(execution_sha256=file_hash(inputs["execution_manifest"]), seconds=3450, planned_offers=15)))

    monkeypatch.setattr(subprocess, "run", preview)
    short = qualification_plan(ROOT, tmp_path, paths, 900)
    row, = (row for row in short["rows"] if row["route"] == DEVELOPMENT)
    assert row["status"] == "OMITTED_BUDGET"
    long = qualification_plan(ROOT, tmp_path, paths, 18000)
    admitted, = (row for row in long["rows"] if row["route"] == DEVELOPMENT)
    assert admitted["status"] == "NOT_RUN"
    assert admitted["command"] == row["command"]
    assert admitted["command"][1].endswith("measure_development_v2.py")
    assert admitted["command"][2] == "final-development"
    assert admitted["command"][admitted["command"].index("--seconds") + 1] == "3450"
    assert admitted["planned_offers"] == 15 and admitted["allocated_seconds"] == 3465
    assert admitted["run_checkout"] == str(checkout)
    monkeypatch.setattr(subprocess, "run", lambda command, **_: original(command, 2, b""))
    rejected = qualification_plan(ROOT, tmp_path, paths, 18000)
    blocked, = (row for row in rejected["rows"] if row["route"] == DEVELOPMENT)
    assert blocked["status"] == "BLOCKED" and blocked["command"] is None


def development_sample_fixture(tmp_path):
    root = tmp_path / "project"
    for name in (LEDGER, CERTIFICATE_TIMINGS, CERTIFICATE_REFERENCE, "tools/model_worker.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT / name, root / name)
    tmp_path.mkdir(exist_ok=True)
    inputs = {key: tmp_path / key for key in DEVELOPMENT_SAMPLE_PATHS}
    inputs["development"].mkdir()
    manifest = inputs["development"] / "manifest.json"
    manifest.write_bytes(b"previously exposed")
    (root / DEVELOPMENT_PLAN).parent.mkdir(exist_ok=True)
    write_json(root / DEVELOPMENT_PLAN, {"development_sha256": file_hash(manifest)})
    for key in ("models", "library", "worker_python"):
        inputs[key].touch()
    model = dict(device="cuda", manifest_sha256=file_hash(inputs["models"]),
                 worker_sha256=file_hash(root / "tools/model_worker.py"),
                 runtime=dict(python="fixture", torch="fixture", transformers="fixture", cuda="fixture",
                              gpu="fixture", memory_bytes=1))
    write_json(inputs["model_check"], {"status": "model_callbacks_verified", "model": model})
    return root, inputs


def test_development_samples_pin_callback_and_admit_only_whole_cohorts(tmp_path):
    root, inputs = development_sample_fixture(tmp_path)
    paths = {"development_samples": inputs}
    rows = {row["route"]: row for row in qualification_plan(root, tmp_path, paths, 900)["rows"]}
    assert rows["B02"]["status"] == "OMITTED_BUDGET" and rows["B02"]["tested_variant"]["histories"] == 3
    b02 = qualification_plan(root, tmp_path, paths, 6100, ["B02"])
    assert b02["execution_order"] == ["B02"] and rows["B02"]["allocated_seconds"] == 5400
    drift = next(row for row in rows.values() if row["route"] == "certificate-dev-v1-drift")
    assert drift["allocated_seconds"] == 750
    command = rows["Calibration"]["command"]
    assert command[3:5] == ["prima_act.benchmarks.quick_work", "Calibration"]
    assert command[command.index("--count") + 1] == "4"
    assert file_hash(inputs["development"] / "manifest.json") in command and file_hash(inputs["model_check"]) in command
    depth = "certificate-dev-v1-depth"
    spot = qualification_plan(root, tmp_path, paths, 1200, [depth])
    row, = (row for row in spot["rows"] if row["route"] == depth)
    assert row["status"] == "NOT_RUN" and row["allocated_seconds"] == 924
    assert row["command"][row["command"].index("--certificate-unit") + 1] == "depth"
    assert row["command"][row["command"].index("--embedding-cache") + 1] == str(tmp_path / ".certificate-embeddings")
    small = qualification_plan(root, tmp_path, paths, 900, [depth])
    assert depth in small["overflow_routes"] and small["overflow_followups"][0]["routes"] == [depth]
    stress = "certificate-dev-v1-stress"
    row, = (row for row in rows.values() if row["route"] == stress)
    assert row["status"] == "OMITTED_BUDGET" and row["tested_variant"]["stress_indices"] == [2]
    assert len(row["stress_level_plan"]) == 6
    full = qualification_plan(root, tmp_path, paths | {"certificate_stress_indices": list(range(6))}, 18000, [stress])
    row, = (row for row in full["rows"] if row["route"] == stress)
    assert row["status"] == "NOT_RUN" and row["command"][3] == "prima_act.benchmarks.certificate_stress"
    assert row["allocated_seconds"] == sum(level["stage_seconds"] + 15 for level in row["stress_level_plan"])
    assert [row["command"][i + 1] for i, value in enumerate(row["command"]) if value == "--index"] == list("012345")
    inputs["models"].write_bytes(b"changed model")
    rows = {row["route"]: row for row in qualification_plan(root, tmp_path, paths, 900)["rows"]}
    assert rows["B02"]["status"] == rows["Calibration"]["status"] == "BLOCKED"


def beir_input_fixture(tmp_path):
    inputs = {name: tmp_path / name for name in BEIR_WIRE_PATHS | {"pilot"}}
    for name in inputs.keys() - {"data", "model_check"}:
        inputs[name].write_text(name)
    write_json(inputs["model_check"], dict(status="model_callbacks_verified",
                                           model=dict(worker_sha256=file_hash(inputs["historical_worker"]),
                                                      manifest_sha256=file_hash(inputs["models"]))))
    return inputs


def test_qualification_series_preserves_assets_and_partitions_beir(tmp_path, monkeypatch):
    from runpy import run_path
    from prima_act.benchmarks import campaign

    source_dir = tmp_path / "original config"
    source_dir.mkdir()
    inputs = beir_input_fixture(source_dir)
    for name in BEIR_SWEEP_OFFERS:
        (inputs["data"] / f"beir/index/{name}/manifests").mkdir(parents=True)
        (inputs["data"] / f"beir/{name}.zip").touch()
    for name in ("model_check", "pilot"):
        monkeypatch.setitem(campaign.BEIR_SPOT, f"{name}_sha256", file_hash(inputs[name]))
    monkeypatch.setattr(campaign, "merge_identity", lambda _: {"revision": "source"})
    source = source_dir / "operator.local.json"
    write_json(source, dict(schema=1, beir_sweep={name: value.name for name, value in inputs.items()}))
    series = run_path(str(ROOT / "tools/configure_campaign.py"))["qualification_series"]
    out = tmp_path / "new private series"
    result = series(ROOT, source, out, budget=9000)
    first, followup = result["sessions"]
    assert first["routes"] == [] and followup["routes"] == followup["expected_routes"] == [BEIR_SWEEP]
    assert BEIR_SWEEP in first["expected_routes"] and not (out / "runs").exists()
    assert any(row["route"] == "Live VersionRAG" and row["status"] == "OUTSIDE_APPROVED_SCOPE" for row in result["unavailable"])
    for item in (first, followup):
        assert file_hash(item["config"]) == item["config_sha256"]
        assert file_hash(item["preview"]) == item["preview_sha256"]
        assert campaign.config(Path(item["config"]))["beir_sweep"]["data"] == inputs["data"]
    assert campaign.config(Path(followup["config"]))["beir_sweep"]["corpora"] == ["nfcorpus", "fiqa"]


def test_beir_wire_qualification_requires_every_bound_corpus(tmp_path):
    inputs = beir_input_fixture(tmp_path)
    inputs.pop("pilot")
    run = tmp_path / BEIR_WIRE
    run.mkdir()
    stages = {}
    for name, cap in QUALIFICATION_WIRE_CAPS.items():
        (inputs["data"] / f"beir/index/{name}/manifests").mkdir(parents=True)
        (inputs["data"] / f"beir/{name}.zip").touch()
        receipt = run / f"{name}.json"
        shards = [dict(ordinal=i, documents=40, vectors_exact=True) for i in (0, 5, 9)]
        queries = [dict(query_sha256=str(i), cold_sample_exact=True, mixed_full_exact=True) for i in range(3)]
        write_json(receipt, dict(encoded_documents=0, written_bytes=0, restored_shards=10, shards=10, documents=400,
                                  distinct_texts=400, ranking_parity=dict(exact=True, full_index_all_vectors_cold=False,
                                                                        corpus_documents=400, cold_documents=120,
                                                                        cold_shards=shards, queries=queries)))
        stages[name] = dict(exit_code=0, remaining_job_processes=0, cap_seconds=cap,
                            elapsed_ns=NS, receipt_sha256=file_hash(receipt))
    plan = qualification_plan(ROOT, tmp_path, {"beir_wire": inputs}, 900, [BEIR_WIRE])
    row, = (row for row in plan["rows"] if row["route"] == BEIR_WIRE)
    assert row["status"] == "NOT_RUN" and "--qualification-wire" in row["command"]
    assert row["allocated_seconds"] == 770
    write_json(run / "execution.json", dict(index_parity="wire-batches-top100", timing_profile="legacy-v1",
                                            prior_execution_sha256=None, stages=stages))
    assert route_receipt(tmp_path, BEIR_WIRE)["receipt"] == f"{BEIR_WIRE}/execution.json"
    execution = run / "execution.json"
    incomplete = dict(index_parity="wire-batches-top100", timing_profile="legacy-v1", prior_execution_sha256=None,
                      stages={"scifact": stages["scifact"], "nfcorpus": {"exit_code": None, "remaining_job_processes": 0}},
                      historical_worker_sha256=file_hash(inputs["historical_worker"]),
                      model_check_sha256=file_hash(inputs["model_check"]))
    durable_json(execution, incomplete)
    partial = route_receipt(tmp_path, BEIR_WIRE, row["tested_variant"], partial=True)
    assert partial["verified_units"] == ["scifact"]
    followup = row_followup(row | partial)
    assert followup["operator_overrides"] == {"beir_wire_corpora": ["nfcorpus", "fiqa"]}
    target = qualification_plan(ROOT, tmp_path, {"beir_wire": inputs} | followup["operator_overrides"],
                                followup["budget_seconds"], [BEIR_WIRE])
    selected = next(item for item in target["rows"] if item["route"] == BEIR_WIRE)
    assert selected["tested_variant"]["corpus"] == ["nfcorpus", "fiqa"] and selected["status"] == "NOT_RUN"
    assert [selected["command"][index + 1] for index, arg in enumerate(selected["command"])
            if arg == "--wire-corpus"] == ["nfcorpus", "fiqa"]
    durable_json(execution, incomplete | {"stages": stages})
    (run / "fiqa.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="fiqa wire parity receipt changed"):
        route_receipt(tmp_path, BEIR_WIRE)


def test_beir_sweep_successor_changes_wall_and_keeps_full_train_roster(tmp_path, monkeypatch):
    from prima_act.benchmarks.campaign import BEIR_SPOT, config, receipt_status

    files = beir_input_fixture(tmp_path)
    for name in BEIR_SWEEP_OFFERS:
        (files["data"] / f"beir/index/{name}/manifests").mkdir(parents=True)
        (files["data"] / f"beir/{name}.zip").touch()
    for key in ("pilot", "model_check"):
        monkeypatch.setitem(BEIR_SPOT, f"{key}_sha256", file_hash(files[key]))
    cfg = tmp_path / "operator.local.json"
    raw = dict(schema=1, beir_sweep={key: path.name for key, path in files.items()})
    write_json(cfg, raw)
    plan = qualification_plan(ROOT, tmp_path, config(cfg), 18000, [BEIR_SWEEP])
    row, = (row for row in plan["rows"] if row["route"] == BEIR_SWEEP)
    assert row["allocated_seconds"] == 16090 and row["status"] == "NOT_RUN"
    assert "longer-wall-v3" in row["command"] and row["tested_variant"]["timed"] == 27
    assert receipt_status(BEIR_SWEEP, row["tested_variant"]) == "REAL_AUDITED_FULL"
    raw["beir_sweep"].update(protocol="original-wall-v2", corpora=["fiqa"])
    cfg = cfg.with_name("original.local.json")
    write_json(cfg, raw)
    old = qualification_plan(ROOT, tmp_path, config(cfg), 18000, [BEIR_SWEEP])
    row, = (row for row in old["rows"] if row["route"] == BEIR_SWEEP)
    assert row["allocated_seconds"] == 890 and row["tested_variant"]["projected"] == 18
    assert receipt_status(BEIR_SWEEP, row["tested_variant"]) == "REAL_AUDITED_SAMPLE"

    stress = "certificate-dev-v1-stress"
    root, development = development_sample_fixture(tmp_path / "development-inputs")
    cfg = tmp_path / "operator.local.json"
    plan_args = config(cfg) | {"development_samples": development,
                               "certificate_stress_indices": list(range(6))}
    plan = qualification_plan(root, tmp_path / "run", plan_args, 18000)
    rows = {row["route"]: row for row in plan["rows"]}
    assert {stress, BEIR_SWEEP} <= set(plan["execution_order"])
    assert rows[BEIR_SWEEP]["tested_variant"]["corpora"] == ["scifact"]
    assert receipt_status(BEIR_SWEEP, rows[BEIR_SWEEP]["tested_variant"]) == "REAL_AUDITED_SAMPLE"
    assert len(rows[stress]["tested_variant"]["stress_indices"]) < 6
    assert sum(rows[route]["allocated_seconds"] for route in plan["execution_order"]) + 615 <= 18000
    for group in plan["variant_followups"]:
        route, = group["routes"]
        overrides = group["operator_overrides"]
        if route == BEIR_SWEEP:
            axis, flag = "corpora", "--sweep-corpus"
            remaining = overrides["beir_sweep"][axis]
            options = plan_args | {"beir_sweep": plan_args["beir_sweep"] | overrides["beir_sweep"]}
        else:
            assert route == stress
            axis, flag = "stress_indices", "--index"
            remaining = overrides["certificate_stress_indices"]
            options = plan_args | overrides
        admitted = rows[route]["tested_variant"][axis]
        requested = plan_args["beir_sweep"][axis] if route == BEIR_SWEEP else list(range(6))
        assert not set(admitted) & set(remaining) and set(admitted + remaining) == set(requested)
        command = rows[route]["command"]
        assert [command[i + 1] for i, value in enumerate(command) if value == flag] == list(map(str, admitted))
        followup = qualification_plan(root, tmp_path / "followup", options, group["budget_seconds"], [route])
        assert followup["execution_order"] == [route] and not followup["variant_followups"]
        followup_row, = (row for row in followup["rows"] if row["route"] == route)
        assert followup_row["tested_variant"][axis] == remaining
        assert followup_row["allocated_seconds"] == group["allocated_seconds"]

    (files["data"] / "beir/fiqa.zip").unlink()
    partial = qualification_plan(root, tmp_path / "partial", plan_args, 18000)
    row, = (row for row in partial["rows"] if row["route"] == BEIR_SWEEP)
    assert BEIR_SWEEP in partial["execution_order"]
    assert row["blocked_variants"] == [{"corpus": "fiqa", "reason": "release or index unavailable"}]
    followup, = (group for group in partial["variant_followups"] if group["routes"] == [BEIR_SWEEP])
    assert followup["operator_overrides"] == {"beir_sweep": {"corpora": ["nfcorpus"]}}
    targeted = qualification_plan(root, tmp_path / "targeted", plan_args, 18000, [BEIR_SWEEP])
    row, = (row for row in targeted["rows"] if row["route"] == BEIR_SWEEP)
    assert not targeted["execution_order"] and row["status"] == "BLOCKED" and "fiqa release or index" in row["reason"]

    files["historical_worker"].write_text("changed worker")
    changed = qualification_plan(root, tmp_path / "changed", plan_args, 18000)
    row, = (row for row in changed["rows"] if row["route"] == BEIR_SWEEP)
    assert row["status"] == "BLOCKED" and row["reason"] == "historical B04 model or worker differs"


def test_stress_supervisor_keeps_completed_level_after_a_later_timeout(tmp_path, monkeypatch):
    from prima_act.benchmarks import certificate_stress

    schedule = ROOT / CERTIFICATE_REFERENCE
    out = tmp_path / "stress"
    model_check = tmp_path / "check"
    model_check.write_bytes(b"callback fixture")
    ticks = iter((0, NS, 2 * NS, 3 * NS))
    monkeypatch.setattr(certificate_stress, "perf_counter_ns", lambda: next(ticks))
    argv = ["stress", "--out", str(out), "--historical-schedule", str(schedule), "--model-check", str(model_check),
            "--model-check-sha256", file_hash(model_check), "--development-sha256", "manifest", "--index", "0", "--index", "2"]
    for name in ("development", "library", "models", "worker-python", "embedding-cache"):
        path = tmp_path / name
        path.touch()
        argv.extend(("--" + name, str(path)))
    monkeypatch.setattr(sys, "argv", argv)

    def launch(command, deadline, _log, *, usage, cancelled):
        index = int(command[command.index("--index") + 1])
        assert not cancelled()
        assert command[3:5] == ["prima_act.benchmarks.quick_work", "certificate-dev-v1"]
        start = 0 if index == 0 else 2 * NS
        assert deadline == start + certificate_stress.levels(schedule)[index]["stage_seconds"] * NS
        usage["remaining_job_processes"] = 0
        if index == 2:
            return None
        target = Path(command[command.index("--out") + 1])
        target.mkdir()
        layout = certificate_stress.levels(schedule)[index]
        rate = read_json(schedule.read_bytes())["historical_schedule"]["service_rate"]
        write_json(target / "grid.json", [dict(settings=dict(edits_per_window=0, rate=layout["load"] * rate,
                                                             deadline_multiple=layout["deadline_multiple"]), events=[])])
        write_json(target / "qualification-audit.json", {"integrity": True})
        write_json(target / "quick-receipt.json", dict(model={"device": "cuda"}, purpose="development_only",
                   comparison="stress", offered=layout["offers"], integrity=True, grid_sha256=file_hash(target / "grid.json"),
                   qualification_audit_sha256=file_hash(target / "qualification-audit.json")))
        return 0

    monkeypatch.setattr(certificate_stress, "run_owned", launch)
    assert certificate_stress.main() == 124
    result = read_json((out / "stress-execution.json").read_bytes())
    assert [row["exit_code"] for row in result["completed"]] == [0, None]
    assert result["completed"][0]["quick_receipt_sha256"] == file_hash(out / "level-00/quick-receipt.json")
    monkeypatch.setattr(certificate_stress, "qualification_audit", lambda *args, **kwargs: {"integrity": True})
    variant = dict(stress_indices=[0, 2], model_check_sha256=result["model_check_sha256"],
                   engine_assets_sha256=result["engine_assets_sha256"])
    assert certificate_stress.verify(out, schedule, variant, partial=True) == (out / "stress-execution.json", [0])
    with pytest.raises(ValueError, match="unfinished stress level"):
        certificate_stress.verify(out, schedule, variant)
    result["completed"][1]["remaining_job_processes"] = 1
    durable_json(out / "stress-execution.json", result)
    with pytest.raises(ValueError, match="allocated level or cleanup"):
        certificate_stress.verify(out, schedule, variant, partial=True)


def test_short_followup_selects_only_named_routes_and_preserves_original_roster(tmp_path):
    probe_wheels = {"wheelhouse": tmp_path}
    plan = qualification_plan(ROOT, tmp_path, probe_wheels, 900, ["B01"])
    assert plan["requested_followup_routes"] == ["B00", "B01"]
    assert len(plan["rows"]) == 45 and [row["route"] for row in plan["rows"] if row.get("command")] == ["B00"]
    assert next(row for row in plan["rows"] if row["route"] == "B03")["status"] == "NOT_RUN"
    with pytest.raises(ValueError, match="exceeds five hours"):
        qualification_plan(ROOT, tmp_path, probe_wheels, 18001, ["B03"])
    with pytest.raises(ValueError, match="unique names"):
        qualification_plan(ROOT, tmp_path, probe_wheels, 900, ["B03", "B03"])


def test_merge_rejects_overlap_and_source_changes_without_promoting_samples(tmp_path, monkeypatch):
    identities = dict(revision="revision", tree="tree", host_sha256="host", controller_sha256="python")
    terminal = {}
    for name, route, status in (("one", "B03", "FIXTURE_ONLY"), ("two", VERSIONQA, "REAL_AUDITED_SAMPLE")):
        out = tmp_path / name
        out.mkdir()
        plan = out / "plan.json"
        write_json(plan, dict(merge_identity=identities, roster_sha256="roster"))
        watchdog = out.with_name(out.name + ".watchdog")
        watchdog.mkdir()
        write_json(watchdog / "execution.json", dict(state="exited", exit_code=3, budget_seconds=60, elapsed_ns=2 * NS,
                                                       process_tree={"remaining_job_processes": 0}))
        terminal[out] = dict(state="incomplete", elapsed_ns=NS, budget_seconds=60, plan_sha256=file_hash(plan),
                             counts={status: 1}, rows=[dict(route=route, status=status, receipt_sha256="receipt")])
    monkeypatch.setattr("prima_act.benchmarks.campaign.verify_qualification", lambda root, out, pin: terminal[out])
    paths, pins = list(terminal), ["a" * 64, "b" * 64]
    merged = merge_qualification(ROOT, paths, pins)
    assert merged["merged_evidence"][VERSIONQA]["status"] == "REAL_AUDITED_SAMPLE"
    assert len(merged["without_verified_variant_parity"]) == 45
    extra = terminal[paths[1]]
    extra["rows"] = terminal[paths[0]]["rows"]
    with pytest.raises(ValueError, match="overlap on completed route"):
        merge_qualification(ROOT, paths, pins)
    stress = "certificate-dev-v1-stress"
    for run, indices in zip(paths, ([0, 2, 4], [1, 3, 5]), strict=True):
        terminal[run]["rows"] = [dict(route=stress, status="REAL_AUDITED_SAMPLE", receipt_sha256="receipt",
                                      tested_variant=dict(stress_indices=indices, model_check_sha256="same-model",
                                                          engine_assets_sha256={"library": "same-library"}))]
    merged = merge_qualification(ROOT, paths, pins)
    assert merged["merged_evidence"][stress]["cross_session_variant_parity"]
    assert merged["merged_evidence"][stress]["status"] == "REAL_AUDITED_SAMPLE"
    assert stress not in merged["without_verified_variant_parity"]
    interrupted = terminal[paths[0]]
    interrupted["state"] = "interrupted"
    watchdog = paths[0].with_name(paths[0].name + ".watchdog") / "execution.json"
    durable_json(watchdog, read_json(watchdog.read_bytes()) | {"exit_code": EXIT_TIMEOUT})
    prefix = interrupted["rows"][0]
    prefix.update(status="PARTIAL", verified_units=[0, 2, 4])
    prefix["tested_variant"]["stress_indices"] = [0, 2, 4, 5]
    merged = merge_qualification(ROOT, paths, pins)
    assert merged["sessions"][0]["state"] == "interrupted"
    assert merged["merged_evidence"][stress]["parts"][0]["terminal_status"] == "PARTIAL"
    assert merged["merged_evidence"][stress]["cross_session_variant_parity"]
    terminal[paths[1]]["rows"][0]["tested_variant"]["stress_indices"] = [0, 3, 5]
    with pytest.raises(ValueError, match="overlap on completed route"):
        merge_qualification(ROOT, paths, pins)
    for run, corpora in zip(paths, (["scifact"], ["nfcorpus", "fiqa"]), strict=True):
        terminal[run]["rows"] = [dict(route=BEIR_SWEEP, status="REAL_AUDITED_SAMPLE", receipt_sha256="receipt",
                                      tested_variant=dict(corpora=corpora, protocol="longer-wall-v3", input_sha256={"pilot": "same"}))]
    merged = merge_qualification(ROOT, paths, pins)
    timing = merged["merged_evidence"][BEIR_SWEEP]
    assert timing["cross_session_workload_complete"] and not timing["cross_session_variant_parity"]
    assert timing["tested_variant"]["projected"] == 54 and timing["tested_variant"]["timed"] == 27
    assert BEIR_SWEEP in merged["without_verified_variant_parity"]
    terminal[paths[1]]["rows"][0]["tested_variant"]["protocol"] = "original-wall-v2"
    with pytest.raises(ValueError, match="different runtime"):
        merge_qualification(ROOT, paths, pins)
    plan = paths[1] / "plan.json"
    durable_json(plan, dict(merge_identity=identities | {"host_sha256": "other"}, roster_sha256="roster"))
    extra["plan_sha256"] = file_hash(plan)
    with pytest.raises(ValueError, match="differ in source, platform"):
        merge_qualification(ROOT, paths, pins)


def test_bounded_fixture_supervision_reports_incomplete_and_recovers_stage_status(tmp_path):
    now = [0]
    run = tmp_path / "qualified"

    def race(argv, deadline, _log, *, usage, **kwargs):
        assert argv[-5:-4] == ["race"] and deadline < 90 * NS
        now[0] += NS
        (run / "B03").mkdir()
        write_json(run / "B03/receipt.json", dict(matrix_conditions=270, controls=9, stress={"offered": 2048}))
        usage["remaining_job_processes"] = 0
        return 0

    assert qualify(0, ROOT, run, {}, 90, routes=["B03"], clock=lambda: now[0], launch=race) == EXIT_INCOMPLETE
    status = read_json((run / "status.json").read_bytes())
    assert status["elapsed_ns"] == NS and status["counts"]["FIXTURE_ONLY"] == 1
    assert status["decisions"]["real_route_coverage"] == "PARTIAL"
    assert status["scope_coverage"] == dict(requested_families=1, verified_software_checks=1,
                                             real_sample_or_full_families=0, full_workload_families=0)
    assert status["parity"]["required_route_families"] == len(status["parity"]["without_verified_variant_parity"]) == 45
    status_file = run / "status.json"
    pin = file_hash(status_file)
    assert verify_qualification(ROOT, run, pin) == status
    for field, replacement, message in (
        ("decisions", status["decisions"] | {"launch_readiness": "PASS"}, "verdict exceeds"),
        ("scope_coverage", status["scope_coverage"] | {"real_sample_or_full_families": 1}, "scope counts disagree"),
        ("parity", status["parity"] | {"audited_samples": {"B03": {"case": "invented"}}}, "coverage summary disagrees"),
    ):
        durable_json(status_file, status | {field: replacement})
        with pytest.raises(ValueError, match=message):
            verify_qualification(ROOT, run)
    status["rows"].pop()
    status["counts"]["NOT_RUN"] -= 1
    durable_json(status_file, status)
    with pytest.raises(ValueError, match="trusted digest"):
        verify_qualification(ROOT, run, pin)
    with pytest.raises(ValueError, match="terminal roster"):
        verify_qualification(ROOT, run)

    def expired(_argv, deadline, _log, *, usage, **kwargs):
        now[0] = deadline
        usage["remaining_job_processes"] = 0
        return None

    failed = tmp_path / "expired"
    now[0] = 0
    assert qualify(0, ROOT, failed, {}, 90, routes=["B03"], clock=lambda: now[0], launch=expired) == EXIT_TIMEOUT
    state = read_json((failed / "status.json").read_bytes())
    assert state["state"] == "interrupted" and state["counts"]["PARTIAL"] == 1


def test_qualification_stops_before_next_stage_if_worker_cleanup_is_unverified(tmp_path):
    commands = []

    def launch(argv, _deadline, _log, *, usage, **_):
        commands.append(argv[3])
        usage["remaining_job_processes"] = 1
        return 0

    out = tmp_path / "run"
    assert qualify(0, ROOT, out, {}, 840, clock=lambda: 0, launch=launch) == EXIT_FAILED
    assert commands == ["race"]
    result = read_json((out / "status.json").read_bytes())
    assert result["state"] == "failed" and result["counts"]["FAILED"] == 1
    failed, = (row for row in result["rows"] if row["status"] == "FAILED")
    assert failed["resources"]["remaining_job_processes"] == 1


@pytest.mark.parametrize(("stage_result", "retained_status", "resume_exit"),
                         [(None, "PARTIAL", EXIT_INCOMPLETE), (7, "FAILED", EXIT_FAILED)])
def test_resume_preserves_prior_stage_and_only_starts_untouched_routes(tmp_path, monkeypatch, stage_result, retained_status, resume_exit):
    now = [0]
    out = tmp_path / "qualification"
    gate = "Protected calibration and confirmation"
    monkeypatch.setattr("prima_act.benchmarks.campaign.merge_identity", lambda root: {"revision": "pinned"})

    def interrupted(argv, _deadline, _log, *, usage, **kwargs):
        assert argv[3] == "race"
        (out / "stop.request").touch()
        now[0] = NS
        usage["remaining_job_processes"] = 0
        return stage_result

    assert qualify(0, ROOT, out, {}, 120, routes=["B03", gate], clock=lambda: now[0], launch=interrupted) == EXIT_TIMEOUT
    plan_pin = file_hash(out / "plan.json")
    watchdog = dict(log="resume.log", qualification=dict(
        prior_elapsed_ns=3 * NS, original_budget_seconds=120, previous_status_sha256=file_hash(out / "status.json")))

    def finish(argv, _deadline, _log, *, usage, **kwargs):
        assert argv[3] == "prima_act.benchmarks.protected_admission"
        dest = out / gate
        dest.mkdir()
        checks = {name: dict(argv=args, exit_code=1, denial=reason) for name, args, _, reason in cases(gate, dest)}
        write_json(dest / "receipt.json", dict(schema=1, route=gate, checks=checks))
        now[0] += NS
        usage["remaining_job_processes"] = 0
        return 0

    with pytest.raises(ValueError, match="exceeds the original"):
        qualify(now[0], ROOT, out, {}, 118, watchdog=watchdog, clock=lambda: now[0], launch=finish)
    assert qualify(now[0], ROOT, out, {}, 117, watchdog=watchdog, clock=lambda: now[0], launch=finish) == resume_exit
    state = verify_qualification(ROOT, out)
    assert state["budget_seconds"] == 120 and state["elapsed_ns"] == 4 * NS
    assert state["state"] == ("failed" if retained_status == "FAILED" else "incomplete")
    assert state["counts"][retained_status] == state["counts"]["NEGATIVE_GATE_ONLY"] == 1
    assert file_hash(out / "plan.json") == plan_pin
    assert (out / "resume.log.stop-request").is_file()


def test_watchdog_history_refuses_rollback_and_unverified_cleanup(tmp_path):
    root = tmp_path / "initial.json"
    base = dict(state="exited", budget_seconds=120, elapsed_ns=5 * NS, process_tree={"remaining_job_processes": 0})
    identity = dict(original_budget_seconds=120, prior_elapsed_ns=0, previous_sha256=None)
    write_json(root, base | {"qualification": identity})
    first = file_hash(root)
    next_path = tmp_path / "next.json"
    next_row = base | dict(budget_seconds=115, qualification=identity | dict(prior_elapsed_ns=5 * NS, previous_sha256=first))
    write_json(next_path, next_row)
    assert qualification_history(tmp_path, file_hash(next_path))[:2] == (120, 10 * NS)
    with pytest.raises(ValueError, match="unbound attempt"):
        qualification_history(tmp_path, first)
    durable_json(next_path, next_row | {"process_tree": {"remaining_job_processes": 1}})
    with pytest.raises(ValueError, match="wall and cleanup"):
        qualification_history(tmp_path, file_hash(next_path))


def test_low_disk_refuses_qualification_before_creating_run_directory(tmp_path):
    out = tmp_path / "run"
    with pytest.raises(ValueError, match="qualification disk headroom"):
        qualify(0, ROOT, out, {"minimum_output_free_bytes": 10 ** 20}, 100, clock=lambda: 0)
    assert not out.exists()


def test_protected_admission_requires_every_exact_denial_and_no_output(tmp_path, monkeypatch):
    from subprocess import CompletedProcess

    route = "Protected transfer production routes"
    out = tmp_path / "gates"
    expected = list(cases(route, out))
    called = []

    def run(argv, **_):
        name, args, _, denial = expected[len(called)]
        assert argv == [sys.executable, "-B", "-m", "prima_act.benchmarks", *args]
        called.append(name)
        return CompletedProcess(argv, 1, "", denial)

    monkeypatch.setattr("prima_act.benchmarks.protected_admission.subprocess.run", run)
    probe(route, out)
    assert called == list(GATES[route])
    assert verify(route, out).is_file()
    expected[0][2].mkdir()
    with pytest.raises(ValueError, match="receipt, output or case roster"):
        verify(route, out)


@pytest.mark.skipif(os.name != "nt", reason="Windows readers can deny a pending file replacement")
def test_durable_checkpoint_survives_a_concurrent_status_reader(tmp_path, monkeypatch):
    path = tmp_path / "status.json"
    durable_json(path, {"state": "running"})
    with path.open("rb") as current:
        def release(_delay):
            assert not current.closed
            assert read_json(current.read()) == {"state": "running"}
            current.close()

        monkeypatch.setattr("prima_act.benchmarks.quick_process.sleep", release)
        durable_json(path, {"state": "incomplete"})
        assert current.closed
    assert read_json(path.read_bytes()) == {"state": "incomplete"}
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(os.name != "nt", reason="campaign watchdog owns a Windows Job Object")
def test_outer_campaign_watchdog_reaps_a_controller_and_its_stalled_child(tmp_path):
    program = ("import subprocess, sys; "
               "print('child', subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']).pid, flush=True); "
               "import time; time.sleep(30)")
    assert supervise([sys.executable, "-c", program], tmp_path, perf_counter_ns(), 2) == EXIT_TIMEOUT
    path, = tmp_path.glob("*.json")
    receipt = read_json(path.read_bytes())
    assert receipt["state"] == "hard-deadline" and receipt["process_tree"]["remaining_job_processes"] == 0
    assert (tmp_path / receipt["log"]).read_text(encoding="utf-8").startswith("child ")


@pytest.mark.skipif(os.name != "nt", reason="the workload runs as a detached Windows process")
def test_detached_windows_controller_survives_launcher_exit(tmp_path):
    run = tmp_path / "offline run café"
    run.mkdir()
    controller = run / "controller.py"
    controller.write_text(
        "from pathlib import Path\n"
        "import sys, time\n"
        "from prima_act.benchmarks.quick_process import run_owned\n"
        "from prima_act.benchmarks.paired_inventory import durable_json\n"
        "root = Path(__file__).parent\n"
        "stop = root / 'stop.request'\n"
        "ready = root / 'checkpoint.json'\n"
        "usage = {}\n"
        "work = 'from pathlib import Path; import sys, time; Path(sys.argv[1]).write_bytes(b\"retained\"); time.sleep(45)'\n"
        "code = run_owned([sys.executable, '-c', work, str(ready)], time.perf_counter_ns() + 9_000_000_000,\n"
        "                 root / 'worker.log', usage=usage, cancelled=stop.exists)\n"
        "durable_json(root / 'terminal.json', dict(exit_code=code, cancelled=stop.exists(), **usage))\n",
        encoding="utf-8",
    )
    launcher = ("import subprocess, sys; "
                "subprocess.Popen([sys.executable, sys.argv[1]], creationflags=subprocess.DETACHED_PROCESS, "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)")
    subprocess.run([sys.executable, "-c", launcher, str(controller)], check=True, timeout=5)
    started, finished = run / "checkpoint.json", run / "terminal.json"
    limit = perf_counter_ns() + 7 * NS
    while not started.exists() and not finished.exists() and perf_counter_ns() < limit:
        sleep(0.02)
    try:
        assert started.read_bytes() == b"retained" and not finished.exists()
    finally:
        (run / "stop.request").touch()
        limit = perf_counter_ns() + 4 * NS
        while True:
            try:
                result = read_json(finished.read_bytes())
                break
            except (FileNotFoundError, PermissionError):
                if perf_counter_ns() >= limit:
                    raise
                sleep(0.02)
    assert result["cancelled"] and result["exit_code"] is None and result["remaining_job_processes"] == 0
