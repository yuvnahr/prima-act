from types import SimpleNamespace

import pytest

from prima_act.benchmarks import paired_archive, paired_study
from prima_act.benchmarks.data import COHORTS, file_hash, normalize, write_json
from prima_act.benchmarks.paired_design import INTERACTION, NINE_ARMS, contrast_registration, orders
from prima_act.benchmarks.paired_exhibits import projection, render, verify_release_replay
from prima_act.benchmarks.research_assurance import open_attestation
from prima_act.wire import digest, encode, read_json
from test_certificate import crossed_fixture


def test_paired_exhibits_keep_timing_and_charges_on_audited_denominators():
    arm = "fixed32-restart"
    observed = dict(arm=arm, observation_status="audited", semantic_harm=False, reader_hits=0, retrieval_hits=0,
                    stale_attempts=0, cross_edit_validated=False)
    rows = [observed | dict(strict=1, operational=True, application_success=True, validated_success=True,
                            outcome="published", timely=True, attempt_count=2, offer_lag_ns=2, queue_ns=11,
                            terminal_ns=40, used={"pairs": 12, "reader_calls": 2, "verifications": 2}),
            observed | dict(strict=0, operational=False, application_success=False, validated_success=False,
                            outcome="expired_in_queue", timely=None, attempt_count=0, offer_lag_ns=1, queue_ns=19,
                            terminal_ns=23, used={"pairs": 0, "reader_calls": 0}),
            dict(arm=arm, observation_status="missing complete matched block"),
            dict(arm="fixed32-reader", observation_status="missing complete matched block")]
    contrasts = [dict(candidate=candidate, reference=reference, wins=0, losses=0, ties=0, unknown=1, offered=1, bounds={})
                 for candidate, reference in contrast_registration()]
    report = dict(analysis="cluster-estimation-v4", execution=dict(scoring_closed=True, status="interrupted"),
                  offered_rows_sha256=digest(encode(rows)), independent_reference=dict(contrasts=contrasts, interaction={}),
                  estimates=[dict(bootstrap=None) for _ in contrasts])

    values = projection(report, rows)
    arms = {row["arm"]: row for row in values["arms"]}
    audited = arms[arm]
    assert values["schema"] == 2 and (audited["scheduled"], audited["audited"], audited["missing"]) == (3, 2, 1)
    assert (audited["queue_ns_p50"], audited["queue_ns_p95"], audited["terminal_ns_p99"]) == (11, 19, 40)
    assert (audited["service_ns_p50"], audited["service_ns_p95"], audited["verifications_per_audited_offer"]) == (3, 27, 1)
    assert audited["deadline_misses"] == audited["queue_expirations"] == audited["offers_without_attempts"] == audited["retries"] == 1
    assert audited["application_successes"] == 1 and audited["authority_refusals"] == 0
    assert (audited["pairs_per_audited_offer"], audited["pairs_per_verified_strict_success"]) == (6, 12)
    missing = arms["fixed32-reader"]
    assert missing["queue_ns_p50"] is missing["pairs_per_audited_offer"] is missing["retries"] is None


def test_partial_paired_archive_repeats_restore_and_production_rejects_fixture_approval(tmp_path, monkeypatch):
    revision = "a" * 40
    public, registration, truth, _ = crossed_fixture()
    block, = public["blocks"]
    offer, = block["demands"]
    block["order"] = next(orders([block], 17))[1]
    registration["data"]["public_sha256"] = digest(encode(public))
    registration.update(design_schema=1, public_schedule_schema=2, arms=list(NINE_ARMS), estimand="STRICT-REUSE-DELIVERY-v1",
                        superiority_margin=None, contrasts=contrast_registration(), interaction=[list(term) for term in INTERACTION],
                        analysis_seed=29, analysis_draws=10, mixture={"stable": 1}, seed=17, reference_offers_per_second=1,
                        deadline_ns=750_000_000, deadline_multiples=[1], load_multiples=[1], repeat_count=1,
                        block_factors={block["id"]: dict(load_multiple=1, deadline_multiple=1, repeat=0)},
                        execution=dict(wall_seconds=70, minimum_output_free_bytes=1),
                        host=dict(source_revision=revision, assets={}, installation_sha256="4" * 64))
    source_lineages = {row["source_id"]: digest(row["source_id"].encode()) for row in public["initial"]}
    family, = block["source_families"]
    exposure = tmp_path / "exposure"
    exposure.mkdir()
    history = {}
    for name in COHORTS:
        path = exposure / f"{name}.json"
        write_json(path, dict(schema=1, source=name, custodian_verified_complete=True, coverage_reference="synthetic test",
                              terms=[], member_ids=[]))
        history[name] = dict(path=path.name, sha256=file_hash(path))
    frame = exposure / "frame.json"
    member = "b" * 64
    write_json(frame, dict(schema=1, kind="paired-exposure-frame", study="fixture", public_sha256=digest(encode(public)),
                           history=history, journal_sha256=digest(encode({})), journal_bindings={}, source_lineages=source_lineages,
                           offers={offer["id"]: member}, members={member: dict(partition="paired-final", terms=[
                               "family:" + family, "question:" + digest(normalize(offer["question"]).encode()),
                               "source:" + source_lineages[public["initial"][0]["source_id"]]])}))
    paths = dict(public=tmp_path / "public.json", truth=tmp_path / "truth.json", registration=tmp_path / "registration.json",
                 exposure_registry=frame)
    for name, value in (("public", public), ("truth", truth), ("registration", registration)):
        write_json(paths[name], value)
    scope = ["B07"]
    plan = dict(id="fixture", scope=scope, mode="estimation", operations={"paired-study": dict(
        inputs={name: file_hash(path) for name, path in paths.items()}, parameters={"device": "fixture"})})
    plan_sha = digest(encode(plan))
    approval_dir, journal = tmp_path / "approval", tmp_path / "empty journal"
    approval_dir.mkdir()
    journal.mkdir()
    receipts = {}
    stages = {"approval to execute": dict(authorized=True, allowed_purpose="estimation"),
              "independent semantic reviews": dict(independent_coordinator_verified=True, unresolved=0),
              "protected replay and exclusions": dict(unresolved_exposures=[], intersections=[], identity_frame_sha256=file_hash(frame))}
    for index, (name, extra) in enumerate(stages.items()):
        path = approval_dir / f"stage-{index}.json"
        write_json(path, dict(schema=1, stage=name, source_revision=revision, scope_sha256=plan_sha, scope=scope,
                              required=1, observed=1, **extra))
        receipts[name] = dict(path=path.name, sha256=file_hash(path))
    attestation = approval_dir / "attestation.json"
    write_json(attestation, dict(schema=1, namespace="fixture", source_revision=revision, scope=scope,
                                 scope_sha256=plan_sha, mode="estimation", plan=plan, receipts=receipts))
    approval = file_hash(attestation)
    out, anchor = tmp_path / "run café", tmp_path / "outside anchor"
    head = paired_study.initialize_execution(public, registration, out, approval, anchor)["head_sha256"]
    report = paired_study.audit_study(public, registration, paths["truth"], out, approval=approval, anchor=anchor, trusted_head=head)
    head = report["execution"]["head_sha256"]
    assert report["audited_cells"] == 0 and report["estimates"][0]["bounds"] == [-1, 1]
    archive = tmp_path / "returned.zip"
    args = SimpleNamespace(**paths, out=out, execution_anchor=anchor, export_archive=archive,
                           archive_storage_bytes=2 ** 24, execution_anchor_sha256=head, study_attestation=attestation,
                           study_attestation_sha256=approval, development_use_journal=journal)
    with pytest.raises(ValueError, match="invalid study attestation"):
        paired_archive.export_study(args)
    monkeypatch.setattr(paired_archive, "open_attestation", lambda *args: open_attestation(*args, allow_fixture=True))
    monkeypatch.setattr(paired_archive.subprocess, "check_output",
                        lambda argv, **_: revision if argv[1] == "rev-parse" else b"")
    monkeypatch.setattr(paired_archive, "installation_sha256", lambda: "4" * 64)
    exported = paired_archive.export_study(args)
    restored = tmp_path / "fresh restore é"
    with pytest.raises(ValueError, match="archive SHA-256 differs"):
        paired_archive.reproduce(archive, "0" * 64, restored, approval, head, 2 ** 24)
    first = paired_archive.reproduce(archive, exported["archive_sha256"], restored, approval, head, 2 ** 24)
    assert first["status"] == "paired-reproduction-verified"
    assert first["report_sha256"] == digest(encode(report))
    assert paired_archive.reproduce(archive, exported["archive_sha256"], restored, approval, head, 2 ** 24) == first
    with pytest.raises(ValueError, match="distinct authorized host"):
        verify_release_replay(first, digest(encode(report)))
    monkeypatch.setattr(paired_archive, "installation_sha256", lambda: "5" * 64)
    second = paired_archive.reproduce(archive, exported["archive_sha256"], restored, approval, head, 2 ** 24)
    assert second["distinct_host"]
    verify_release_replay(second, digest(encode(report)))
    table = read_json((out / "offers.json").read_bytes())
    exhibits = tmp_path / "compact"
    render(exhibits, projection(report, table))
    assert {file.name for file in exhibits.iterdir()} == {"estimates.json", "arms.csv", "contrasts.svg", "report.md", "manifest.json"}
    assert all(offer["id"].encode() not in file.read_bytes() for file in exhibits.iterdir())
    assert all(line == line.rstrip() for line in (exhibits / "contrasts.svg").read_bytes().splitlines())
    table[0]["strict"] = 1
    with pytest.raises(ValueError, match="closed audited offer table"):
        projection(report, table)
