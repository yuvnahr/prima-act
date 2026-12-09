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
    options = dict(worker_python="worker.exe", models="models.json", library="fixture.dll", prepared="prepared",
                   registration="registration.json", device="cuda", study_attestation="attestation.json",
                   study_attestation_sha256="a" * 64)
    identity = dict(revision="b" * 40, host_sha256="d" * 64, controller_sha256="e" * 64)
    terms = dict(phase="E", operation="B09", wall_seconds=60, host_sha256="d" * 64, controller_sha256="e" * 64)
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

    def launch(argv, deadline, log, *, usage, **kwargs):
        assert argv == plan["argv"] and deadline == 54 * NS
        data = out / "evidence"
        data.mkdir()
        write_json(data / "receipt.json", {"fixture": True})
        usage["remaining_job_processes"] = 0
        return 0

    with pytest.raises(ValueError, match="approved wall cap"):
        approved_campaign.run(0, tmp_path, out, plan, 61, clock=lambda: 0, launch=launch)
    assert not out.exists()
    assert approved_campaign.run(0, tmp_path, out, plan, 60, clock=lambda: NS, launch=launch) == 0
    pin = file_hash(out / "status.json")
    with pytest.raises(ValueError, match="matching terminal watchdog receipt"):
        approved_campaign.verify(out, "E", pin, require_watchdog=True)
    watchdog = out.with_name(out.name + ".watchdog")
    watchdog.mkdir()
    write_json(watchdog / "fixture.json", dict(state="exited", exit_code=0, budget_seconds=60, elapsed_ns=NS,
                                               status_sha256=pin, process_tree={"remaining_job_processes": 0}))
    assert approved_campaign.verify(out, "E", pin, require_watchdog=True)["state"] == "measured-awaiting-independent-audit"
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
