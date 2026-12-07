from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from prima_act.benchmarks import research_assurance as assurance
from prima_act.benchmarks import __main__ as benchmark_cli
from prima_act.benchmarks import research_reservations
from prima_act.benchmarks.components import beir_inputs
from prima_act.benchmarks.data import COHORTS, file_hash
from prima_act.benchmarks.registration import verify_wiki_schedule
from prima_act.wire import digest, encode


def test_protected_beir_binds_complete_public_family_before_loading_judgments(tmp_path, monkeypatch):
    raw = tmp_path / "beir/scifact.zip"
    raw.parent.mkdir()
    with ZipFile(raw, "w") as bundle:
        bundle.writestr("scifact/queries.jsonl", b"\n".join(encode(dict(_id=id, text=text)) for id, text in
            (("a", "Same question"), ("b", " same question "), ("train", "Training only"))))
        bundle.writestr("scifact/corpus.jsonl", b'{"_id":"doc","text":"Public text"}\n')
        bundle.writestr("scifact/qrels/test.tsv", "query-id\tcorpus-id\tscore\na\tdoc\tdeferred\nb\tdoc\tdeferred\n")
    monkeypatch.setattr(research_reservations, "pinned", lambda *_: raw)
    panel = "BEIR scifact"
    source_pin, frame, _ = research_reservations.panel_frame(tmp_path, panel)
    journal = tmp_path / "use"
    journal.mkdir()
    path = tmp_path / "exposure.json"
    item = dict(source_sha256=source_pin, frame_sha256=frame, locked_ids=["a"], history={
        "sister": dict(native_ids=[], family_keys=[], evidence_sha256="e" * 64)})
    registry = dict(schema=1, kind="prima-act-protected-exposure", study="fixture", purpose="estimation",
                    custodian="test custodian", verified_utc="2026-01-01T00:00:00Z",
                    journal_sha256=digest(encode({})), panels={panel: item})
    approved = dict(mode="estimation", scope=["B04"], plan=dict(id="fixture", transfer_exposure_sources={panel: ["sister"]}))
    args = SimpleNamespace(command="beir", name="scifact", dataset=raw, exposure_registry=path, development_use_journal=journal)

    def locked_roster():
        path.write_bytes(encode(registry))
        _, locked = benchmark_cli.protected_transfer(args, (approved, file_hash(path)))
        return locked

    with pytest.raises(ValueError, match="partial family"):
        locked_roster()
    item["locked_ids"] = ["a", "b"]
    _, queries, qrels = beir_inputs(raw, "scifact", defer_qrels=True, selected_ids=locked_roster())
    assert set(queries) == {"a", "b"} and callable(qrels)
    item["locked_ids"] = ["train"]
    with pytest.raises(ValueError, match="split membership"):
        beir_inputs(raw, "scifact", defer_qrels=True, selected_ids=locked_roster())


def test_musique_registry_joins_native_pairs_and_declines_other_splits(tmp_path, monkeypatch):
    raw = tmp_path / "release.zip"
    with ZipFile(raw, "w") as bundle:
        for split, entries in {
            "dev": [("a", "Same"), ("a", "Paraphrase"), ("b", " same "), ("b", "Other")],
            "train": [("train", "Training question"), ("train", "Training question")],
            "test": [("test", "Unreleased label"), ("test", "Unreleased label")],
        }.items():
            bundle.writestr(f"data/musique_full_v1.0_{split}.jsonl",
                            b"\n".join(encode(dict(id=key, question=text)) for key, text in entries))
    monkeypatch.setattr(research_reservations, "pinned", lambda *_: raw)
    panel = research_reservations.MUSIQUE_PANEL
    _, _, families = research_reservations.panel_frame(tmp_path, panel)
    assert sorted(sorted(key for key, _, _ in family) for family in families.values()) == [["a", "b"], ["test"], ["train"]]
    assert {key for family in families.values() for key, _, eligible in family if eligible} == {"a", "b"}


def test_study_readiness_allows_start_before_results_and_preserves_scope(tmp_path):
    source = "1" * 40
    plan = {"scope": ["B07"], "mode": "confirmation", "id": "synthetic fixture"}
    scope_sha = digest(encode(plan))
    attestation = dict(schema=1, namespace="fixture", scope_sha256=scope_sha, plan=plan,
                       source_revision=source, mode=plan["mode"], scope=plan["scope"], receipts={})
    metrics = {
        "independent semantic reviews": {"unresolved": 0, "independent_coordinator_verified": True},
        "protected replay and exclusions": {"unresolved_exposures": [], "intersections": [], "identity_frame_sha256": "2" * 64},
        "independent host replay": {"executing_host_sha256": "3" * 64, "origin_host_sha256": "4" * 64, "portable_sha256": "5" * 64},
        "prospective power and design": {"decision_rule": "guarded-v2", "minimum_independent_blocks": 120,
                                          "available_independent_blocks": 123, "simulation_sha256": "6" * 64},
        "approval to execute": {"allowed_purpose": "confirmation", "authorized": True},
        "audited run": {"sealed_schedule_sha256": "8" * 64, "independent_audit_sha256": "9" * 64, "audited_cells": 2},
        "powered campaign evidence": {"observed_harm": 0, "missing_pairs": 0, "decision": "efficiency", "audited_decision_sha256": "7" * 64},
    }
    for index, (stage, fields) in enumerate(metrics.items()):
        receipt = tmp_path / f"{index}.json"
        value = dict(schema=1, stage=stage, source_revision=source, scope_sha256=scope_sha, scope=plan["scope"], required=2, observed=2)
        raw = encode(value | fields)
        receipt.write_bytes(raw)
        attestation["receipts"][stage] = dict(path=receipt.name, sha256=digest(raw))
    receipt = tmp_path / "attestation.json"
    raw = encode(attestation)
    receipt.write_bytes(raw)
    trusted, root = assurance.open_attestation(receipt, digest(raw), source, allow_fixture=True)
    stages = {name: {"status": "PASS"} for name in ("portable bundle", "prepared WikiFactDiff", "model bytes", "private development kit")}
    for name in metrics:
        if name not in {"audited run", "powered campaign evidence"}:
            stages[name] = {"status": "PASS", "evidence": assurance.attested_stage(trusted, root, name, portable_sha256="5" * 64)}
    phases = assurance.study_state(stages, "confirmation")
    assert phases["approved_to_run"]["status"] == "PASS"
    power = stages["prospective power and design"]["evidence"]
    assert power["decision_rule"] == "guarded-v2" and power["minimum_independent_blocks"] == 120
    before_power = {key: value for key, value in stages.items() if key != "prospective power and design"}
    assert assurance.study_state(before_power, "confirmation")["eligible_to_freeze"]["missing"] == ["prospective power and design"]
    assert assurance.study_state(before_power, "estimation")["eligible_to_freeze"]["status"] == "PASS"
    without_wiki = before_power | {key: {"status": "BLOCKED"} for key in ("prepared WikiFactDiff", "private development kit")}
    assert assurance.study_state(without_wiki, "estimation", cards=["B04"])["approved_to_run"]["status"] == "PASS"
    assert assurance.study_state(without_wiki, "estimation", cards=["B07"])["approved_to_run"]["status"] == "BLOCKED"
    partial_scope = without_wiki | {"attested panel coverage": {"status": "BLOCKED"}}
    assert assurance.study_state(partial_scope, "estimation", cards=["B04", "B05"])["approved_to_run"]["missing"] == [
        "attested panel coverage"]
    assert phases["run_audited"]["missing"] == ["audited run"]
    assert phases["claim_supported"]["missing"] == ["audited run", "powered campaign evidence"]
    stages["audited run"] = {"status": "PASS", "evidence": assurance.attested_stage(trusted, root, "audited run", portable_sha256="5" * 64)}
    name = "powered campaign evidence"
    stages[name] = {"status": "PASS", "evidence": assurance.attested_stage(trusted, root, name, portable_sha256="5" * 64)}
    assert assurance.study_state(stages, "confirmation")["claim_supported"]["status"] == "PASS"
    assert assurance.study_state(stages, "estimation")["claim_supported"]["status"] == "OUT OF SCOPE"
    match = root / trusted["receipts"][name]["path"]
    match.write_bytes(b"{}")
    with pytest.raises(ValueError, match="receipt changed"):
        assurance.attested_stage(trusted, root, name, portable_sha256="5" * 64)
    with pytest.raises(ValueError, match="invalid study attestation"):
        assurance.open_attestation(receipt, digest(raw), source)


def test_direct_protected_cli_denies_absent_attestation_before_worker_start(tmp_path, monkeypatch, capsys):
    out = tmp_path / "untouched"
    monkeypatch.setattr("sys.argv", ["benchmarks", "primary", "--prepared", str(tmp_path / "protected"),
                                   "--registration", str(tmp_path / "unsigned"), "--models", str(tmp_path / "manifest"),
                                   "--worker-python", str(tmp_path / "python"), "--device", "cpu", "--out", str(out)])
    monkeypatch.setattr(benchmark_cli.subprocess, "check_output", lambda argv, **kwargs: "1" * 40 if "rev-parse" in argv else b"")
    monkeypatch.setattr(benchmark_cli, "serving_worker", lambda *_: pytest.fail("protected call reached the worker"))
    with pytest.raises(SystemExit) as exit_info:
        benchmark_cli.main()
    assert exit_info.value.code == 1
    assert "independent authorization" in capsys.readouterr().err
    assert not out.exists()


def test_secondary_requires_independent_checks_for_held_out_scoring(tmp_path, monkeypatch, capsys):
    out = tmp_path / "untouched"
    plan = {"scope": ["B09"], "plan": {"operations": {"secondary": {}}}}
    monkeypatch.setattr(benchmark_cli, "open_attestation", lambda *_: (plan, tmp_path))
    monkeypatch.setattr(benchmark_cli.subprocess, "check_output", lambda argv, **_: "1" * 40 if "rev-parse" in argv else b"")

    def attestation(_approved, _root, name, **_):
        if name == "independent semantic reviews":
            raise FileNotFoundError("independent semantic review receipt missing")
        return {"identity_frame_sha256": "2" * 64}

    monkeypatch.setattr(benchmark_cli, "attested_stage", attestation)
    monkeypatch.setattr(benchmark_cli, "serving_worker", lambda *_: pytest.fail("unreviewed workload reached inference"))
    monkeypatch.setattr("sys.argv", ["benchmarks", "secondary", "--card", "B09", "--prepared", str(tmp_path),
                                   "--registration", "absent-registration", "--models", "absent-models",
                                   "--worker-python", "absent-worker", "--device", "cpu", "--out", str(out)])
    with pytest.raises(SystemExit) as exit_info:
        benchmark_cli.main()
    assert exit_info.value.code == 1 and "independent semantic review receipt missing" in capsys.readouterr().err
    assert not out.exists()


def test_reviewed_correction_requires_a_separate_import_pin_before_worker(tmp_path, monkeypatch, capsys):
    out = tmp_path / "untouched"
    monkeypatch.setattr("sys.argv", ["benchmarks", "correction", "--prepared", str(tmp_path),
        "--natural", str(tmp_path / "unverified"), "--models", "fixture-model", "--worker-python", "fixture-python",
        "--device", "cpu", "--out", str(out)])
    monkeypatch.setattr(benchmark_cli, "serving_worker", lambda *_: pytest.fail("untrusted B06 import reached the worker"))
    with pytest.raises(SystemExit):
        benchmark_cli.main()
    assert "separately trusted digest" in capsys.readouterr().err and not out.exists()


def test_transfer_refuses_schedule_outside_the_locked_panel_before_worker(tmp_path, monkeypatch, capsys):
    raw = tmp_path / "evaluation.csv"
    raw.write_bytes(b"pinned transfer release")
    registration = tmp_path / "registration.json"
    panel = "VersionQA Software"
    binding = dict(source_sha256=digest(raw.read_bytes()), excluded_ids=["seen"], locked_ids=["authorized"], locked_groups={"authorized": "family"})
    exposure = {"schema": 3, "panels": {panel: binding}}
    registration.write_bytes(encode({"status": "frozen", "study": "fixture", "transfer_development": exposure}))
    schedule = tmp_path / "schedule.json"
    schedule.write_bytes(encode({"schema": 1, "cases": {"unregistered": {}}}))
    authorization = {"scope": ["B08a"], "mode": "estimation", "plan": {"id": "fixture", "transfer_exposure_sources": {panel: ["source registry"]}}}
    monkeypatch.setattr(benchmark_cli, "authorize_protected", lambda _: (authorization, "c" * 64))
    monkeypatch.setattr(benchmark_cli, "verify_exposure_registry", lambda *_, **__: exposure)
    monkeypatch.setattr(benchmark_cli, "serving_worker", lambda *_: pytest.fail("unreserved transfer reached inference"))
    monkeypatch.setattr("sys.argv", ["benchmarks", "versionqa", "--dataset", str(tmp_path), "--registration", str(registration),
                                   "--transfer-schedule", str(schedule), "--models", str(tmp_path / "models"),
                                   "--worker-python", str(tmp_path / "python"), "--device", "cpu", "--out", str(tmp_path / "out")])
    with pytest.raises(SystemExit):
        benchmark_cli.main()
    assert "differs from the independently locked cohort" in capsys.readouterr().err
    schedule.write_bytes(encode({"schema": 1, "cases": {"authorized": {"group": "fake group"}}}))
    with pytest.raises(SystemExit):
        benchmark_cli.main()
    assert "splits a protected family" in capsys.readouterr().err


def test_hotpot_requires_frozen_exposure_before_worker(tmp_path, monkeypatch, capsys):
    authorization = {"scope": ["B05"], "mode": "estimation", "plan": {"id": "fixture", "transfer_exposure_sources": {"HotpotQA": ["existing study"]}}}
    monkeypatch.setattr(benchmark_cli, "authorize_protected", lambda _: (authorization, "c" * 64))
    monkeypatch.setattr(benchmark_cli, "serving_worker", lambda *_: pytest.fail("unlocked HotpotQA reached inference"))
    monkeypatch.setattr("sys.argv", ["benchmarks", "hotpot", "--dataset", str(tmp_path / "protected"), "--models", str(tmp_path / "models"),
                                   "--worker-python", str(tmp_path / "python"), "--device", "cpu", "--out", str(tmp_path / "out")])
    with pytest.raises(SystemExit):
        benchmark_cli.main()
    assert "needs a registered exposure frame and cohort" in capsys.readouterr().err


def test_transfer_freeze_cannot_omit_all_exposure_inputs():
    args = SimpleNamespace(command="freeze", exposure_registry=None, development_use_journal=None, reservation_data=None,
                           development_reservations=None, reservation_lock_identities=None)
    authorization = {"scope": ["B07", "B08b"], "mode": "estimation", "plan": {"operations": {"freeze": {}}}}
    with pytest.raises(ValueError, match="needs an authenticated exposure registry"):
        benchmark_cli.protected_transfer(args, (authorization, "a" * 64))
    with pytest.raises(ValueError, match="needs an authenticated exposure registry"):
        benchmark_cli.protected_transfer(args, (authorization | {"scope": ["B07"]}, "a" * 64))


def test_wiki_registry_checks_five_histories_and_exact_scheduled_families(tmp_path, monkeypatch):
    raw = tmp_path / "legacy.parquet"
    raw.write_bytes(b"fixture raw identity frame")

    def records(path, *, columns):
        assert path == raw and "objects" not in columns
        return [dict(subject={"id": "Q1", "label": "Object"}, relation={"id": rel, "label": rel},
                     is_replace=True, relation_is_temp_func=True, generalization_prompts=[rel], update_prompt=None)
                for rel in ("P1", "P2")]

    panel = research_reservations.WIKI_PANEL
    monkeypatch.setattr(research_reservations, "pinned", lambda *_: raw)
    monkeypatch.setattr(research_reservations, "parquet_records", records)
    source_pin, frame, _ = research_reservations.panel_frame(tmp_path, panel)
    journal = tmp_path / "use"
    journal.mkdir()
    path = tmp_path / "exposure.json"
    histories = {key: dict(native_ids=[], family_keys=[], evidence_sha256="a" * 64) for key in sorted(COHORTS)}
    item = dict(source_sha256=source_pin, frame_sha256=frame, locked_ids=["Q1/P1", "Q1/P2"], history=histories)
    registry = dict(schema=1, kind="prima-act-protected-exposure", study="fixture", purpose="estimation",
                    custodian="test custodian", verified_utc="2026-01-01T00:00:00Z",
                    journal_sha256=digest(encode({})), panels={panel: item})

    def verify():
        path.write_bytes(encode(registry))
        return research_reservations.verify_exposure_registry(tmp_path, path, file_hash(path), journal,
            study="fixture", purpose="estimation", panel_sources={panel: list(histories)})

    missing = histories.pop("prima_act")
    with pytest.raises(ValueError, match="all five sister-project sources"):
        verify()
    histories["prima_act"] = missing
    binding = verify()
    assert len(set(binding["panels"][panel]["locked_groups"].values())) == 1

    final = tmp_path / "final.public.json"
    calibration = tmp_path / "calibration.public.json"
    final.write_bytes(encode({"units": [{"id": "Q1/P1", "group": "legacy-a"}, {"id": "Q1/P2", "group": "legacy-b"}]}))
    calibration.write_bytes(encode({"units": [{"id": "Q1/P2", "group": "legacy-b"}]}))
    census = tmp_path / "census.json"
    census.write_bytes(encode(dict(raw_sha256=source_pin, hashes={p.name: file_hash(p) for p in (final, calibration)})))
    verify_wiki_schedule(tmp_path, binding, [("final", 1, 17)])
    with pytest.raises(ValueError, match="repeats a connected family"):
        verify_wiki_schedule(tmp_path, binding, [("final", 2, 17)])
    with pytest.raises(ValueError, match="calibration and final schedules share"):
        verify_wiki_schedule(tmp_path, binding, [("final", 1, 17), ("calibration", 1, 29)])
    histories["prima_act"]["family_keys"] = ["subject:Q1"]
    with pytest.raises(ValueError, match="previously exposed families"):
        verify()


def test_claim_approval_binds_the_exact_recomputed_subject(tmp_path):
    subject = {"claim_id": "B07-C-B-v1", "evidence_sha256": "9" * 64}
    approval = tmp_path / "claim.json"
    data = encode(dict(schema=1, namespace="production", reviewer="independent fixture",
                       subject=subject, disposition="approved"))
    approval.write_bytes(data)
    assert assurance.verify_claim_approval(approval, digest(data), subject) == digest(data)
    with pytest.raises(ValueError, match="recomputed decision"):
        assurance.verify_claim_approval(approval, digest(data), dict(subject, evidence_sha256="a" * 64))
    with pytest.raises(ValueError, match="independently supplied digest"):
        assurance.verify_claim_approval(approval, "b" * 64, subject)
