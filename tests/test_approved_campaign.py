from pathlib import Path

import pytest

from prima_act.benchmarks import approved_campaign
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.quick_process import NS


def test_final_operation_cannot_override_protected_route_or_reuse_development_mode(tmp_path):
    with pytest.raises(ValueError, match="invalid options"):
        approved_campaign.bindings({"B09": {"card": "B11"}}, tmp_path)
    with pytest.raises(ValueError, match="invalid options"):
        approved_campaign.bindings({"B05-MuSiQue": {"retained_train": "exposed"}}, tmp_path)
    with pytest.raises(ValueError, match="belongs to phase E"):
        approved_campaign.preflight("F", "B09", (tmp_path, {}), tmp_path / "run")


def test_offline_replay_checks_approval_before_the_capture(tmp_path, monkeypatch):
    from types import SimpleNamespace

    out = tmp_path / "retained"
    name = "protected-calibration"
    with pytest.raises(ValueError, match="trusted status digest"):
        approved_campaign.reproduce(out, "C", name, None, None)
    monkeypatch.setattr(approved_campaign, "operation_command", lambda *_: ([], SimpleNamespace()))
    monkeypatch.setattr(approved_campaign, "authorize_protected", lambda _: None)

    def must_not_touch_capture(*args, **kwargs):
        pytest.fail("captured evidence was opened without the original authorization")

    monkeypatch.setattr(approved_campaign, "verify", must_not_touch_capture)
    with pytest.raises(ValueError, match="original protected approval"):
        approved_campaign.reproduce(out, "C", name, None, "f" * 64)


def test_final_operation_binds_its_phase_wall_and_evidence(tmp_path, monkeypatch):
    from prima_act.benchmarks.named_custody import path_pin
    from prima_act.native import Native

    anchor = tmp_path / "custody"
    anchor.mkdir()
    options = dict(worker_python="worker.exe", models="models.json", library=Native().lib._name, prepared="prepared",
                   registration="registration.json", device="cuda", study_attestation="attestation.json",
                   study_attestation_sha256="a" * 64, execution_anchor=anchor.name)
    identity = dict(revision="b" * 40, host_sha256="d" * 64, controller_sha256="e" * 64)
    terms = dict(phase="E", operation="B09", wall_seconds=60, host_sha256="d" * 64, controller_sha256="e" * 64,
                 custody_path_sha256=path_pin(anchor))
    approval = dict(mode="estimation", scope=["B09"], source_revision="b" * 40,
                    plan={"operations": {"secondary": {"campaign_execution": terms}}})

    def authorize(parsed):
        assert parsed.prepared == tmp_path / "prepared" and parsed.card == "B09"
        return approval, "c" * 64

    monkeypatch.setattr(approved_campaign, "authorize_protected", authorize)
    monkeypatch.setattr(approved_campaign, "protected_transfer", lambda args, auth: None)
    action = dict(inputs={"registration": "f" * 64}, parameters={"card": "B09", "device": "cuda"})
    monkeypatch.setattr(approved_campaign, "protected_operation_binding", lambda args, root: action)
    out = tmp_path / "run"
    binding = approved_campaign.bindings({"B09": options}, tmp_path)["B09"]
    pending = approved_campaign.request(tmp_path, "E", "B09", binding, out, 60, identity)
    assert pending["status"] == "pending independent approval"
    assert pending["operations"]["secondary"] == dict(action, campaign_execution=terms)
    plan = approved_campaign.preflight("E", "B09", binding, out, identity)
    assert "--card=B09" in plan["argv"] and not out.exists()
    assert plan["custody_path_sha256"] == path_pin(anchor)
    assert approved_campaign.run(0, tmp_path, out, plan, 50, clock=lambda: NS, anchor=anchor,
                                 launch=lambda *_a, **_kw: pytest.fail("underfunded launch")) == 3
    assert not out.exists() and not list(anchor.iterdir())
    another_anchor = tmp_path / "another custody"
    another_anchor.mkdir()
    wrong = (tmp_path, dict(options, execution_anchor=another_anchor.name))
    with pytest.raises(ValueError, match="exact campaign phase"):
        approved_campaign.preflight("E", "B09", wrong, out, identity)

    def launch(argv, deadline, log, *, usage, env, **kwargs):
        assert argv == plan["argv"] and deadline == 54 * NS
        data = out / "evidence"
        data.mkdir()
        write_json(data / "receipt.json", {"fixture": True})
        log.write_text("Synthetic launch\n", encoding="utf-8")
        Path(env["PRIMA_STAGE_RESOURCES"]).write_bytes(b'{"controller_cpu_ns":1}\n')
        usage["remaining_job_processes"] = 0
        return 0

    with pytest.raises(ValueError, match="approved wall cap"):
        approved_campaign.run(0, tmp_path, out, plan, 61, clock=lambda: 0, launch=launch, anchor=anchor)
    assert not out.exists()
    assert approved_campaign.run(0, tmp_path, out, plan, 60, clock=lambda: NS, launch=launch, anchor=anchor) == 0
    pin = file_hash(out / "status.json")
    with pytest.raises(ValueError, match="matching terminal watchdog receipt"):
        approved_campaign.verify(out, "E", pin, require_watchdog=True)
    watchdog = out.with_name(out.name + ".watchdog")
    watchdog.mkdir()
    write_json(watchdog / "fixture.json", dict(state="exited", exit_code=0, budget_seconds=60, elapsed_ns=NS,
                                               status_sha256=pin, process_tree={"remaining_job_processes": 0}))
    result = approved_campaign.verify(out, "E", pin, require_watchdog=True)
    assert result["state"] == "measured-awaiting-independent-audit"
    assert result["diagnostics"]["stage-resources.jsonl"] == file_hash(out / "stage-resources.jsonl")
    (out / "stage-resources.jsonl").write_bytes(b'{}\n')
    with pytest.raises(ValueError, match="log or resource evidence changed"):
        approved_campaign.verify(out, "E", pin, require_watchdog=True)
    (out / "stage-resources.jsonl").write_bytes(b'{"controller_cpu_ns":1}\n')
    (out / "evidence" / "receipt.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="inventory"):
        approved_campaign.verify(out, "E", pin)
    approval["plan"]["operations"]["secondary"]["campaign_execution"]["operation"] = "B10"
    with pytest.raises(ValueError, match="exact campaign phase"):
        approved_campaign.preflight("E", "B09", binding, tmp_path / "different-run", identity)


def test_final_launch_error_preserves_a_verifiable_terminal_receipt(tmp_path):
    out = tmp_path / "launch-failure"
    plan = dict(phase="E", operation="B09", argv=["fixture"], wall_seconds=60)

    def bad_launch(*_, usage, **__):
        usage["remaining_job_processes"] = 0
        raise OSError("native creation failed")

    assert approved_campaign.run(0, tmp_path, out, plan, 60, clock=lambda: NS, launch=bad_launch) == 1
    receipt = approved_campaign.verify(out, "E", file_hash(out / "status.json"))
    assert receipt["state"] == "failed" and receipt["error"] == "native creation failed"
    assert receipt["elapsed_ns"] == NS and receipt["evidence"] == {} and receipt["exit_code"] == 1


def test_named_custody_keeps_the_reservation_after_parent_loss(tmp_path):
    from prima_act.benchmarks import named_custody

    anchor = tmp_path / "custody"
    anchor.mkdir()
    out = tmp_path / "first"
    plan = dict(phase="E", operation="B09", wall_seconds=60, attestation_sha256="a" * 64,
                custody_path_sha256=named_custody.path_pin(anchor))
    start, terminal, _ = named_custody.reserve(out, plan, 30, anchor)
    assert start.is_file() and not terminal.exists() and not out.exists()
    with pytest.raises(ValueError, match="already reserved"):
        named_custody.reserve(tmp_path / "another output", plan, 30, anchor)


def test_named_hard_deadline_return_preserves_raw_evidence_without_scoring(tmp_path, monkeypatch):
    import os
    import sys
    from time import perf_counter_ns
    from types import SimpleNamespace

    from prima_act.benchmarks import named_custody, operation_archive
    from prima_act.benchmarks.campaign_watchdog import supervise

    out = tmp_path / "original"
    anchor = tmp_path / "custody"
    anchor.mkdir()
    # The child must have time to import and reach the simulated stall before Windows stops it.
    # Admission reserves only 10% for interpreter startup, imports and the storage probes.
    budget = 90 if os.name == "nt" else 30
    plan = dict(phase="E", operation="B09", argv=["fixture"], wall_seconds=budget, source_revision="a" * 40,
                scope=["B09"], purpose="estimation", attestation_sha256="b" * 64, custody_path_sha256=named_custody.path_pin(anchor))
    terms = {key: plan[key] for key in ("phase", "operation", "wall_seconds", "custody_path_sha256")}
    approval = dict(mode="estimation", scope=["B09"], source_revision=plan["source_revision"],
                    plan=dict(operations={"secondary": dict(inputs={}, campaign_execution=terms)}))
    authority = (SimpleNamespace(study_attestation_sha256=plan["attestation_sha256"]), approval, None, None)
    monkeypatch.setattr(approved_campaign, "replay_authority", lambda *_: authority)
    monkeypatch.setattr(approved_campaign, "replay_retained", lambda *_a, **_k: pytest.fail("unsealed evidence reached scoring"))

    watchdog = out.with_name(out.name + ".watchdog")
    if os.name == "nt":
        fixture = tmp_path / "plan-fixture.json"
        write_json(fixture, plan)
        program = """import sys
from pathlib import Path
from time import perf_counter_ns, sleep
from prima_act.benchmarks.approved_campaign import run
from prima_act.wire import read_json
fixture, out, anchor = map(Path, sys.argv[1:4])
def interrupted(*args, **kwargs):
    (out / 'evidence').mkdir()
    (out / 'evidence/in-progress.jsonl').write_bytes(b'{"realized_fixture_prefix":')
    sleep(2 * plan["wall_seconds"])
plan = read_json(fixture.read_bytes())
run(int(sys.argv[4]), fixture.parent, out, plan, plan["wall_seconds"], clock=perf_counter_ns,
    launch=interrupted, anchor=anchor)
"""
        entered = perf_counter_ns()
        command = [sys.executable, "-B", "-c", program, str(fixture), str(out), str(anchor), str(entered)]
        assert supervise(command, watchdog, entered, budget, run=out) == 124
        receipt, = watchdog.glob("*.json")
    else:
        def interrupted(*_, **kwargs):
            (out / "evidence").mkdir()
            (out / "evidence/in-progress.jsonl").write_bytes(b'{"realized_fixture_prefix":')
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            approved_campaign.run(0, tmp_path, out, plan, budget, clock=lambda: NS, launch=interrupted, anchor=anchor)
        watchdog.mkdir()
        receipt = watchdog / "owned.json"
        write_json(receipt, dict(state="hard-deadline", exit_code=None, status_sha256=file_hash(out / "status.json"), elapsed_ns=7 * NS,
                                 budget_seconds=budget, process_tree={"remaining_job_processes": 0}))
    original = file_hash(out / "status.json")
    package = tmp_path / "private.zip"
    with pytest.raises(ValueError, match="final operation inventory"):
        operation_archive.export_operation(out, "E", "B09", None, original, package, 64_000)
    report = operation_archive.export_operation(out, "E", "B09", None, file_hash(receipt), package, 64_000)
    target = tmp_path / "restored"
    restored = operation_archive.restore_operation(package, report["archive_sha256"], target, "E", "B09", None, 64_000)
    assert restored["status"] == "verified-diagnostic-return" and restored["run_state"] == "watchdog-deadline-unsealed"
    assert original == restored["originating_status_sha256"] and not (target / "offline-replay.json").exists()
    raw, = target.glob("*/run/evidence/in-progress.jsonl")
    assert raw.read_bytes() == b'{"realized_fixture_prefix":'


@pytest.mark.parametrize("worker_exit", [0, None, 1], ids=["complete", "interrupted", "failed"])
def test_named_private_return_round_trip_preserves_terminal_state(tmp_path, monkeypatch, capsys, worker_exit):
    from types import SimpleNamespace

    from prima_act.benchmarks import campaign, named_custody, operation_archive
    from prima_act.wire import read_json

    out = tmp_path / "original run"
    custody = tmp_path / "independent custody"
    custody.mkdir()
    plan = dict(phase="E", operation="B09", argv=["fixture"], wall_seconds=60, source_revision="a" * 40, scope=["B09"],
                purpose="estimation", attestation_sha256="b" * 64, custody_path_sha256=named_custody.path_pin(custody))
    terms = {key: plan[key] for key in ("phase", "operation", "wall_seconds", "custody_path_sha256")}
    approved = dict(mode=plan["purpose"], scope=plan["scope"], source_revision=plan["source_revision"],
                    plan={"id": "fixture-study", "operations": {"secondary": dict(inputs={"prepared": "c" * 64},
                                                                                 campaign_execution=terms)}})
    authority = (SimpleNamespace(study_attestation_sha256=plan["attestation_sha256"]), approved, None, None)
    monkeypatch.setattr(approved_campaign, "replay_authority", lambda *_: authority)

    actual = SimpleNamespace(command="secondary", out=out / "evidence", study_attestation_sha256=plan["attestation_sha256"])
    monkeypatch.delenv("PRIMA_OPERATION_RESERVATION", raising=False)
    with pytest.raises(ValueError, match="owned custody reservation"):
        named_custody.require_active(actual, (approved, None))

    def launch(*_, usage, env, **kwargs):
        monkeypatch.setenv("PRIMA_OPERATION_RESERVATION", env["PRIMA_OPERATION_RESERVATION"])
        named_custody.require_active(actual, (approved, None))
        (out / "evidence").mkdir()
        write_json(out / "evidence" / "captured.json", {"sealed_cells": 1})
        Path(env["PRIMA_STAGE_RESOURCES"]).write_bytes(b'{"controller_cpu_ns":1}\n')
        usage["remaining_job_processes"] = 0
        return worker_exit

    code = approved_campaign.run(0, tmp_path, out, plan, 60, clock=lambda: NS, launch=launch, anchor=custody)
    status = file_hash(out / "status.json")
    with pytest.raises(ValueError, match="outside its authorized custody reservation"):
        named_custody.require_active(actual, (approved, None))
    another = tmp_path / "second run"
    with pytest.raises(ValueError, match="already reserved"):
        approved_campaign.run(0, tmp_path, another, plan, 60, clock=lambda: NS, launch=launch, anchor=custody)
    assert not another.exists()
    start, terminal = named_custody.filenames(custody, plan)
    assert start.read_bytes() == (out / named_custody.START).read_bytes()
    assert terminal.read_bytes() == (out / named_custody.TERMINAL).read_bytes()
    (out / named_custody.TERMINAL).write_bytes(b"{}")
    with pytest.raises(ValueError, match="custody receipts differ"):
        approved_campaign.verify(out, "E", status)
    (out / named_custody.TERMINAL).write_bytes(terminal.read_bytes())
    watchdog = out.with_name(out.name + ".watchdog")
    watchdog.mkdir()
    (watchdog / "outer.log").write_bytes(b"supervisor")
    write_json(watchdog / "outer.json", dict(state="exited", exit_code=code, budget_seconds=60, elapsed_ns=NS, log="outer.log",
                                            status_sha256=status, process_tree={"remaining_job_processes": 0}))

    def replay(evidence, args, *, complete):
        assert read_json((evidence / "captured.json").read_bytes())["sealed_cells"] == 1
        assert (evidence.parent / "stage-resources.jsonl").read_bytes() == b'{"controller_cpu_ns":1}\n'
        assert complete is (worker_exit == 0)
        assert worker_exit != 1
        return {"status": "complete/audited" if complete else "partial/audited"}

    monkeypatch.setattr(approved_campaign, "reproduce_secondary", replay)
    cap = 64_000
    with pytest.raises(ValueError, match="outside the run and watchdog"):
        operation_archive.export_operation(out, "E", "B09", None, status, watchdog / "unsafe.zip", cap)
    bundle = tmp_path / "private.zip"
    config = tmp_path / "operator.json"
    write_json(config, dict(schema=1, final_operations={"B09": {}}))
    selection = ["--profile", campaign.FINAL, "--phase", "E", "--operation", "B09", "--config", str(config), "--storage-bytes", str(cap)]
    assert campaign.main(["export", *selection, "--run-path", str(out), "--trusted-digest", status, "--destination", str(bundle)]) == 0
    exported = read_json(capsys.readouterr().out)
    restored = tmp_path / "restored"
    with pytest.raises(ValueError, match="archive SHA-256 differs"):
        operation_archive.restore_operation(bundle, "d" * 64, restored, "E", "B09", None, cap)
    assert not restored.exists()
    assert campaign.main(["reproduce", *selection, "--bundle", str(bundle), "--trusted-digest", exported["archive_sha256"],
                          "--destination", str(restored)]) == 0
    receipt = read_json(capsys.readouterr().out)
    report = restored / "offline-replay.json"
    assert receipt["originating_status_sha256"] == status
    if worker_exit == 1:
        assert receipt["status"] == "verified-diagnostic-return" and not report.exists()
    else:
        assert receipt["status"] == "named-operation-reproduction-verified" and receipt["report_sha256"] == file_hash(report)
        assert receipt["result"]["status"] == ("complete/audited" if worker_exit == 0 else "partial/audited")
        assert read_json(report.read_bytes())["study"] == "fixture-study"


def test_merge_indexes_compatible_named_replays_without_promoting_interruptions(tmp_path, capsys):
    from prima_act.benchmarks import campaign
    from prima_act.wire import encode, read_json

    first = tmp_path / "mechanism.json"
    second = tmp_path / "transfer.json"
    result = tmp_path / "index.json"
    base = dict(schema=1, mode="offline-score-replay", study="fixture-study", source_revision="a" * 40,
                purpose="estimation", registration_sha256="b" * 64, result={"status": "complete/audited"})
    one = dict(base, operation="B09", phase="E", scope=["B09"], originating_state="measured-awaiting-independent-audit",
               originating_status_sha256="c" * 64, attestation_sha256="d" * 64)
    two = dict(base, operation="B05", phase="F", scope=["B05"], originating_state="interrupted",
               originating_status_sha256="e" * 64, attestation_sha256="f" * 64)
    write_json(first, one)
    write_json(second, two)
    pins = [file_hash(first), file_hash(second)]
    assert campaign.main(["merge", "--profile", campaign.FINAL, "--destination", str(result),
                          "--session-path", str(first), "--session-path", str(second),
                          "--session-digest", pins[0], "--session-digest", pins[1]]) == 0
    index = read_json(result.read_bytes())
    assert index["operations"]["B09"]["audit_status"] == "complete/audited"
    assert index["operations"]["B05"]["audit_status"] == "partial/audited"
    assert "B11" in index["unrepresented_operations"] and "B05" not in index["unrepresented_operations"]
    assert capsys.readouterr().err == ""

    second.write_bytes(encode(dict(two, registration_sha256="9" * 64)))
    with pytest.raises(ValueError, match="trusted digest"):
        approved_campaign.merge_replays([first, second], pins)
    with pytest.raises(ValueError, match="frozen registration"):
        approved_campaign.merge_replays([first, second], [pins[0], file_hash(second)])
    second.write_bytes(encode(dict(two, originating_status_sha256=one["originating_status_sha256"])))
    with pytest.raises(ValueError, match="overlap"):
        approved_campaign.merge_replays([first, second], [pins[0], file_hash(second)])
