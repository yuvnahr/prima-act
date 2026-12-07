from base64 import b64encode
from datetime import datetime, timezone
from pathlib import Path
from shutil import copytree
from struct import pack
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from prima_act.benchmarks import beir_index, natural_review, research_archive, research_reservations, research_review
from prima_act.benchmarks import quick_panels, quick_work, research_bundle, secondary_audit, versionrag_export
from prima_act.benchmarks.research_design import simulated_power
from prima_act.benchmarks.data import citation, file_hash, source, write_json
from prima_act.wire import digest, encode, read_json


def test_beir_compact_preserves_unfinished_corpora_and_charges_failed_attempts(tmp_path):
    from tools.beir_evidence import compact, verify_evidence
    from prima_act.benchmarks.quick_panels import BEIR_SPOT, BEIR_SPOTS

    parity = tmp_path / "parity"
    timing = tmp_path / "timing"
    parity.mkdir()
    timing.mkdir()
    stage = dict(exit_code=None, elapsed_ns=10**9, cap_seconds=200, remaining_job_processes=0)
    write_json(parity / "execution.json", dict(source_revision="a" * 40, index_parity="wire-batches-top100",
                                               stages={"scifact": stage}))
    planned = {name: dict(projected=18, timed=9, roster_sha256="b" * 64) for name in ("scifact", "nfcorpus", "fiqa")}
    write_json(timing / "execution.json", dict(source_revision="c" * 40, timing_profile="counterbalanced-v2",
                                               offers=planned, stages={"scifact": stage}))
    audit = tmp_path / "audit.json"
    write_json(audit, dict(timing_profile="counterbalanced-v2", execution_sha256=file_hash(timing / "execution.json"),
                           planned_offers=planned, corpora={}))
    result = compact([parity], timing, audit)
    assert result["timing"]["corpora"] == {} and result["timing"]["planned"] == planned
    assert result["timing"]["stages"]["scifact"]["durable"]["projected"] == 0
    assert verify_evidence(result) == 2 * 10**9
    with pytest.raises(ValueError, match="model wall time differs"):
        verify_evidence(result | {"model_wall_ns": 10**9})
    spot = tmp_path / "spot"
    spot.mkdir()
    spot_offers = {BEIR_SPOT["corpus"]: dict(projected=2, timed=1, roster_sha256=BEIR_SPOT["roster_sha256"])}
    spot_stage = stage | {"cap_seconds": BEIR_SPOT["cap_seconds"], "status": "operator_stop"}
    spot_path = spot / "execution.json"
    write_json(spot_path, dict(source_revision="d" * 40, timing_profile="counterbalanced-v2",
                               spot_check=BEIR_SPOT["id"], offers=spot_offers, stages={BEIR_SPOT["corpus"]: spot_stage}))
    spot_audit = spot / "audit.json"
    write_json(spot_audit, dict(timing_profile="counterbalanced-v2", execution_sha256=file_hash(spot_path),
                                planned_offers=spot_offers, corpora={}))
    result = compact([parity], timing, audit, spot_run=spot, spot_audit=spot_audit)
    assert result["timing"]["planned"] == planned and result["spot_timing"]["planned"] == spot_offers
    assert verify_evidence(result) == 3 * 10**9
    result["spot_timing"]["planned"][BEIR_SPOT["corpus"]]["roster_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="spot check differs"):
        verify_evidence(result)
    scifact = BEIR_SPOTS["scifact"]
    extra = tmp_path / "scifact"
    extra.mkdir()
    extra_offers = {"scifact": dict(projected=2, timed=1, roster_sha256=scifact["roster_sha256"])}
    write_json(extra / "execution.json", dict(source_revision="e" * 40, timing_profile="counterbalanced-v2",
                                            spot_check=scifact["id"], offers=extra_offers,
                                            stages={"scifact": stage | {"cap_seconds": scifact["cap_seconds"]}}))
    write_json(extra / "audit.json", dict(timing_profile="counterbalanced-v2", execution_sha256=file_hash(extra / "execution.json"),
                                         planned_offers=extra_offers, corpora={}))
    result = compact([parity], timing, audit, spot_run=spot, spot_audit=spot_audit, additional=[(extra, extra / "audit.json")])
    assert verify_evidence(result) == 4 * 10**9
    with pytest.raises(ValueError, match="spot check differs"):
        verify_evidence(result | {"additional_spots": [result["spot_timing"]]})


def test_beir_parity_recovery_matches_only_an_unchanged_terminal_expiry():
    from tools.run_beir_research import parity_recovery

    completed = dict(exit_code=0, remaining_job_processes=0, cap_seconds=200)
    expired = completed | {"exit_code": None, "elapsed_ns": 200 * 10**9}
    primary = dict(index_parity="wire-batches-top100", prior_execution_sha256=None,
                   model_check_sha256="callback", historical_worker_sha256="worker",
                   stages={"scifact": completed, "nfcorpus": completed, "fiqa": expired})
    assert parity_recovery(primary, "callback", "worker") == ["fiqa"]
    with pytest.raises(ValueError, match="terminal first wire-batch"):
        parity_recovery(primary, "callback", "substitute")
    expired["status"] = "operator_stop"
    with pytest.raises(ValueError, match="terminal first wire-batch"):
        parity_recovery(primary, "callback", "worker")


def test_versionrag_export_binds_measured_usage_to_reserved_queries():
    pins = {"evaluation.csv": "evaluation pin", "chunks.parquet": "chunk pin"}
    queries = {"q": "Which version changed?"}
    query = dict(id="q", response={"question": queries["q"], "answer": "2.0"}, wall_ns=30,
                 usage=[dict(prompt_tokens=10, completion_tokens=2), dict(prompt_tokens=5, completion_tokens=0)])
    receipt = dict(revision=versionrag_export.VERSIONRAG_REVISION, data=pins, index_ns=100,
                   models={"generation": "reader", "embeddings": "embedder"}, queries=[query])
    assert versionrag_export.convert(receipt, pins, queries)["rows"] == [
        dict(id="q", answer="2.0", wall_ns=30, input_tokens=15, output_tokens=2)]
    with pytest.raises(ValueError, match="every reserved query once"):
        versionrag_export.convert(receipt | {"queries": [query, query]}, pins, queries)
    query["usage"] = []
    with pytest.raises(ValueError, match="measured usage"):
        versionrag_export.convert(receipt, pins, queries)


def test_versionrag_v2_binds_upstream_originals_requests_and_usage(tmp_path, monkeypatch):
    pins = {"evaluation.csv": "evaluation pin", "chunks.parquet": "chunk pin"}
    questions = {"q": "Which version changed?"}
    placement = tmp_path / "original-coordinates.json"
    write_json(placement, {"tree": {"README.md": "b" * 40, "corpus/project/file.md": "a" * 40}})
    monkeypatch.setattr(versionrag_export, "verify_saved", lambda *_: {"release": "fixture", "sha256": file_hash(placement)})
    plan = versionrag_export.request_plan("versionqa-software", tmp_path, pins, questions)
    assert plan["original_documents"] == {"project/file.md": "a" * 40}
    initial = ",".join(versionrag_export.USAGE_FIELDS).encode() + b"\r\n"
    log = initial + b"2026-01-01,reader,generate,12,3,15,0.05,0\r\n"
    response = dict(question=questions["q"], answer="2.0", duration_seconds=.1)
    query = dict(id="q", request=plan["queries"][0]["body"], response=response, wall_ns=120_000_000, usage_end=len(log))
    indexed = {"documents_ingested": 1, "ingested": [dict(file="D:\\approved\\corpus\\project\\file.md", version="2.0", chunks=2)]}
    body = plan["index_request"] | {"data_dir": "D:\\approved\\corpus"}
    receipt = dict(schema=2, revision=versionrag_export.VERSIONRAG_REVISION, data=pins, index_ns=100,
                   models={"generation": "reader", "embeddings": "embedder"}, queries=[query],
                   indexing={"request": body, "response": indexed}, index_usage_end=len(initial),
                   plan_sha256=digest(encode(plan)), usage_log_sha256=digest(log))
    output = versionrag_export.verified_transport(receipt, plan, log)
    assert output["rows"] == [dict(id="q", answer="2.0", wall_ns=120_000_000, input_tokens=12, output_tokens=3)]
    assert output["transport"]["indexed_originals"] == 1
    with pytest.raises(ValueError, match="raw usage log differs"):
        versionrag_export.verified_transport(receipt, plan, log + b"extra")
    with pytest.raises(ValueError, match="query request or measured wall"):
        versionrag_export.verified_transport(receipt | {"queries": [query | {"request": {"top_k": 9}}]}, plan, log)
    indexed["ingested"][0]["file"] = "D:/approved/corpus/substitute.md"
    with pytest.raises(ValueError, match="different original document set"):
        versionrag_export.verified_transport(receipt, plan, log)


def test_versionrag_capture_serializes_attribution_and_refuses_partial_index(tmp_path, monkeypatch):
    from tools import versionrag_capture as launch

    corpus = tmp_path / "dataset with spaces" / "corpus"
    plan = dict(revision=versionrag_export.VERSIONRAG_REVISION, data={"evaluation.csv": "e", "chunks.parquet": "c"},
                purpose="exposed VersionRAG development", original_documents={"project/file.md": "blob"},
                index_request={"data_dir": "unused", "recursive": True, "reset": False},
                queries=[dict(id=f"q{i}", body={"question": f"Question {i}", "top_k": 5}) for i in range(2)])
    plan_hash = digest(encode(plan))
    models = dict.fromkeys(launch.MODEL_SETTINGS, "model")
    approval = dict(schema=1, status="approved", purpose=plan["purpose"], plan_sha256=plan_hash, authority="fixture",
                    expires_utc="2030-01-01T01:00:00Z", wall_seconds=90, approved_spend_usd_cents=1,
                    provider_authorization_reference="fixture", models=models)
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    launch.authorize(plan, approval, now)
    with pytest.raises(ValueError, match="scope differs"):
        launch.authorize(plan, approval | {"plan_sha256": "foreign"}, now)
    with pytest.raises(ValueError, match="window is invalid"):
        launch.authorize(plan, approval | {"wall_seconds": 3600}, now)

    clock = iter(range(0, 10**9, 100_000_000))
    monkeypatch.setattr(launch, "perf_counter_ns", lambda: next(clock))
    log = tmp_path / launch.USAGE
    header = ",".join(versionrag_export.USAGE_FIELDS).encode() + b"\r\n"
    log.write_bytes(header)
    calls = []

    def post(endpoint, *, json):
        calls.append((endpoint, json))
        with log.open("ab") as output:
            output.write(b"2026-01-01,model,fixture,12,3,15,0.05,0\r\n")
        value = (dict(documents_ingested=1, ingested=[dict(file=str(corpus / "project/file.md"), version="2", chunks=1)])
                 if endpoint == "/indexing/run" else dict(question=json["question"], answer="2", duration_seconds=.05))
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: value)

    client = SimpleNamespace(post=post)
    provenance = dict(models=models, runtime={"transport": "fixture only"}, plan_sha256=plan_hash)
    launch.capture(client, plan, corpus, tmp_path, provenance)
    receipt = read_json((tmp_path / launch.RECEIPT).read_bytes())
    result = versionrag_export.verified_transport(receipt, plan, log.read_bytes())
    assert [row["id"] for row in result["rows"]] == ["q0", "q1"]
    assert [row["input_tokens"] for row in result["rows"]] == [12, 12]
    assert result["transport"]["index_logged_input_tokens"] == 12
    from prima_act.benchmarks.transfer import published_versionrag

    questions = {"q0": "2", "q1": "2"}
    with pytest.raises(ValueError, match="authenticated matched transport"):
        published_versionrag(encode(result), plan["data"], questions, [], {})
    result["transport"]["receipt_sha256"] = digest(encode(receipt))
    assert published_versionrag(encode(result), plan["data"], questions, [], {})["transport"] == result["transport"]
    assert [endpoint for endpoint, _ in calls] == ["/indexing/run", "/query", "/query"]
    calls.clear()
    log.write_bytes(header)
    with pytest.raises(ValueError, match="exact authorized documents"):
        launch.capture(client, plan | {"original_documents": {"extra.md": "blob"}}, corpus, tmp_path, provenance)
    assert [endpoint for endpoint, _ in calls] == ["/indexing/run"]
    assert "usage_log_sha256" not in read_json((tmp_path / launch.RECEIPT).read_bytes())


def test_correction_import_needs_agreement_on_exact_proposals():
    packet = {"cases": [dict(proposal_sha256="p", group="family", question="What changed?", proposal=[{}, {}])]}
    sources = {"p": []}
    reviews = [dict(reviewer=name, packet_sha256="packet", reviewed_utc="2026-01-01T00:00:00Z",
                    decisions={"p": [True, False]}) for name in ("one", "two")]
    rows, pending = research_review.correction_consensus(packet, "packet", reviews, 100, sources)
    assert pending == {} and rows[0]["correct"] == [True, False]
    assert rows[0]["group"] == "family" and rows[0]["provenance"]["annotators"] == ["one", "two"]
    reviews[1]["decisions"]["p"] = [True, True]
    assert research_review.correction_consensus(packet, "packet", reviews, 100, sources) == ([], {"p": "disagreement"})
    reviews[1]["reviewer"] = " ONE "
    with pytest.raises(ValueError, match="review identity"):
        research_review.correction_consensus(packet, "packet", reviews, 100, sources)


def test_correction_handout_filters_assignments_and_keeps_the_review_packet_digest(tmp_path):
    from prima_act.benchmarks import research_review

    case = dict(question="What was visible?", proposal=[{"answer": "First"}], visible_evidence=["Source excerpt"],
                context={"private": True}, group="internal", outcome="private fixture")
    packet = dict(schema=2, cases=[dict(case, case_id="entry-a"), dict(case, case_id="entry-b")])
    assignments = dict(assignments={"entry-a": ["one", "two"], "entry-b": ["two", "three"]},
                       adjudicators={"entry-a": "three"})
    out = tmp_path / "one"
    assert research_review.correction_handout(packet, "packet", assignments, "one", out)["proposals"] == 1
    handout = read_json((out / "review-cases.json").read_bytes())
    assert handout == dict(schema=1, packet_sha256="packet", cases={"entry-a": {
        "question": case["question"], "proposal": case["proposal"], "visible_evidence": case["visible_evidence"], "role": "reviewer"}})
    form = out / "review-form.csv"
    form.write_text(form.read_text(encoding="utf-8").replace("one,packet,,", "one,packet,2026-01-02T10:00:00Z,")
                    .replace(",1,\n", ",1,correct\n"), encoding="utf-8")
    assert research_review.correction_response(form)["decisions"] == {"entry-a": [True]}
    with pytest.raises(ValueError, match="distinct assigned people"):
        research_review.correction_handout(packet, "packet", assignments | {"adjudicators": {"entry-a": "One"}},
                                           "one", tmp_path / "unpublished")


def test_correction_v2_preserves_occurrences_and_authenticates_adjudication(tmp_path):
    packet = dict(schema=2, cases=[dict(case_id=id, proposal_sha256="same-proposal", context={"demand": id},
        group=id, question="What changed?", proposal=[{"answer": "A"}, {"answer": "B"}]) for id in ("one", "two")])
    approval_path = tmp_path / "approval.json"
    packet_sha = digest(encode(packet))
    a, b, c = [tmp_path / f"{name}.json" for name in ("a", "b", "c")]
    reviews = ((a, {"one": [True, False], "two": [False, True]}),
               (b, {"one": [False, True], "two": [False, True]}), (c, {"one": [True, False]}))
    manifest = dict(schema=1, task="correction-v2", task_owner_sha256="0" * 64, packet_sha256=packet_sha, deadline_ns=100,
                    assignments={"one": ["a", "b"], "two": ["a", "b"]}, adjudicators={"one": "c"}, reviewers={})
    for n, (path, decisions) in enumerate(reviews, 1):
        path.write_bytes(encode(dict(reviewer=path.stem, packet_sha256=packet_sha, reviewed_utc="2026-01-01T00:00:00Z",
                                     decisions=decisions)))
        manifest["reviewers"][path.stem] = dict(person_sha256=str(n) * 64, response_sha256=file_hash(path),
                                                role="adjudicate" if path == c else "review")
    approval_path.write_bytes(encode(manifest))
    pin = file_hash(approval_path)
    sources = {"one": [], "two": []}
    resolver = research_review.correction_adjudication
    rows, pending, agreement = resolver(packet, packet_sha, [a, b], approval_path, pin, 100, sources)
    assert [row["id"] for row in rows] == ["two"] and pending == {"one": "needs_adjudication"}
    rows, pending, agreement = resolver(packet, packet_sha, [a, b, c], approval_path, pin, 100, sources)
    assert [row["id"] for row in rows] == ["one", "two"] and pending == {} and agreement["agreement"] == 0.5
    manifest["reviewers"]["b"]["person_sha256"] = manifest["reviewers"]["a"]["person_sha256"]
    approval_path.write_bytes(encode(manifest))
    with pytest.raises(ValueError, match="trusted digest"):
        resolver(packet, packet_sha, [a, b, c], approval_path, pin, 100, sources)
    with pytest.raises(ValueError, match="distinct people"):
        resolver(packet, packet_sha, [a, b, c], approval_path, file_hash(approval_path), 100, sources)


def test_secondary_pair_bounds_preserve_the_observed_side():
    reference = dict(arm="B", planned_ids=["a", "b"], rows=[dict(id="a", success=True), dict(id="b", success=False)])
    candidate = dict(arm="C", planned_ids=["a", "b"], rows=[dict(id="a", success=True)])
    pair = secondary_audit.compare(reference, candidate)
    assert pair["audited"] == 1 and pair["planned"] == 2 and pair["ties"] == 1
    assert pair["absolute_delta_bounds"] == [0, 0.5]


def test_modern_factorial_audit_keeps_uncaptured_arms_in_the_denominator():
    from prima_act.benchmarks.secondary import FACTORIAL_ANALYSIS

    arms = [f"{i:03b}" for i in range(8)] + ["no_graph"]
    incomplete = "101"
    cells = [dict(arm=arm, block="block", seed=17, planned_ids=["offer"], planned_groups={"offer": "family"},
                  audited=arm != incomplete, rows=[] if arm == incomplete else [dict(id="offer", group="family",
                                                                   success=False, published=False, used={"pairs": 1})]) for arm in arms]
    summary = secondary_audit.summarize("B10", cells, factorial_analysis=FACTORIAL_ANALYSIS)
    retrieval = summary["effects"][0]
    assert summary["factorial_analysis"] == FACTORIAL_ANALYSIS and summary["audited_offers"] == 8 and summary["offered"] == 9
    assert retrieval["pairs"] == 4 and retrieval["audited_pairs"] == retrieval["cost_audited_pairs"] == 3
    assert retrieval["yield_delta_bounds"] == [0, 0.25] and retrieval["cost_delta_per_offer_pairs"] is None


def test_secondary_recovery_reuses_only_a_prior_seal_bound_to_the_grid(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    cell = old / "cell"
    cell.mkdir(parents=True)
    new.mkdir()
    spec = dict(key="cell", block="block", seed=17, worker="registered", arm_name="B")
    write_json(old / "grid.json", [spec])
    write_json(cell / "sealed.json", {"seal": "checked by scorer"})
    write_json(cell / "inputs.json", spec)
    write_json(cell / "trace.json", {})
    visited = []
    monkeypatch.setattr(quick_work, "score_cell", lambda path, *_: visited.append(path)
                        or dict(offered=1, successes=0, rows=[]))
    monkeypatch.setattr(quick_work, "load_metrics", lambda *_: {})
    monkeypatch.setattr(quick_work, "verify_cell", lambda path, _: path == cell)
    monkeypatch.setattr(quick_work, "materialize_cell", lambda *_: pytest.fail("a sealed cell started again"))
    quick_work.execute_grid(new, [spec], lambda _: [], lambda _: None, None, previous_grid=old)
    assert visited == [cell]
    with pytest.raises(ValueError, match="different grid inputs"):
        quick_work.execute_grid(new, [spec | {"seed": 18}], lambda _: [], lambda _: None, None, previous_grid=old)


@pytest.mark.parametrize("interrupted", [False, True])
def test_development_grid_joins_truth_after_every_capture(tmp_path, monkeypatch, interrupted):
    specs = [dict(key=name, arm_name=name, block="block", seed=17, worker="registered") for name in ("a", "b")]
    calls = []

    def materialize(path, *_):
        calls.append(path.name)
        if interrupted and path.name == "b":
            raise OSError("fixture interruption")
        path.mkdir()
        write_json(path / "sealed.json", {})
        write_json(path / "trace.json", {})

    def labels(_):
        assert all((tmp_path / spec["key"] / "sealed.json").exists() for spec in specs)
        calls.append("truth")

    monkeypatch.setattr(quick_work, "materialize_cell", materialize)
    monkeypatch.setattr(quick_work, "score_cell", lambda *_: dict(offered=1, successes=0, rows=[]))
    monkeypatch.setattr(quick_work, "load_metrics", lambda *_: {})
    if interrupted:
        with pytest.raises(OSError, match="fixture interruption"):
            quick_work.execute_grid(tmp_path, specs, lambda _: [], labels, None)
        assert calls == ["a", "b"]
    else:
        assert len(quick_work.execute_grid(tmp_path, specs, lambda _: [], labels, None)) == 2
        assert calls == ["a", "b", "truth", "truth"]


def test_interrupted_final_development_report_keeps_truth_unopened(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tools import measure_development_v2 as diagnostic

    plan = tmp_path / "plan.json"
    write_json(plan, {})
    write_json(tmp_path / "corpus.public.json", [])
    spec = dict(key="block-arm", block="block", arm_name="arm", plan_sha256=file_hash(plan), demands=[{"id": "a"}, {"id": "b"}])
    write_json(tmp_path / "grid.json", [spec])
    terminals = tmp_path / spec["key"] / "partial-terminals"
    terminals.mkdir(parents=True)
    write_json(terminals / (digest(encode("a")) + ".json"), {"id": "a", "artifact": None})

    def verify_public_only(_path, _cohort, *, public_only=False):
        assert public_only
        return tmp_path

    monkeypatch.setattr(diagnostic, "verify_partition", verify_public_only)
    monkeypatch.setattr(diagnostic, "wiki_labels", lambda _: pytest.fail("an incomplete grid opened truth"))
    assert diagnostic.report_only(SimpleNamespace(development=tmp_path, out=tmp_path), plan, True) == 2
    report = read_json((tmp_path / "report-partial.json").read_bytes())
    assert report["truth_status"] == "UNJOINED" and report["offered"] == 2
    assert report["cells"] == [dict(key=spec["key"], status="PARTIAL", offered=2, terminal_rows=1, success_lower=0, success_upper=1)]
    assert not (tmp_path / "report-offline.json").exists()


def test_certificate_panel_defers_truth_until_both_public_arms_are_sealed(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from prima_act.benchmarks import certificate_panel

    out = tmp_path / "panel"
    write_json(tmp_path / "corpus.public.json", [source("d", "1", "Public evidence.", "2026-01-01")])
    write_json(tmp_path / "development.public.json", {"units": []})
    calls = []

    def partition(_data, _name, *, public_only=False):
        calls.append("public" if public_only else "bind truth")
        return tmp_path

    def capture(path, *_):
        calls.append(path.name)
        path.mkdir()
        write_json(path / "sealed.json", {})

    def labels(_):
        assert len(list(out.glob("*/sealed.json"))) == 2
        calls.append("read truth")

    monkeypatch.setattr(quick_work, "verify_partition", partition)
    monkeypatch.setattr(certificate_panel, "workload", lambda *_a, **_kw: ([{"id": "d"}], [], {}))
    monkeypatch.setattr(certificate_panel, "arms_for", lambda *_a, **_kw: {"one": {}, "two": {}})
    monkeypatch.setattr(certificate_panel, "materialize_cell", capture)
    monkeypatch.setattr(certificate_panel, "wiki_labels", labels)
    monkeypatch.setattr(certificate_panel, "regenerate", lambda *_: {"cells": [{"planned": 2}], "integrity": {}})
    design = SimpleNamespace(fixed="fixed32", pilot_provenance=None, settings=lambda: {})
    serving = SimpleNamespace(worker=SimpleNamespace(provenance={}))
    assert certificate_panel.run_panel(out, tmp_path, design, serving, "core")["offered"] == 2
    assert calls == ["public", "00-one", "00-two", "bind truth", "read truth"]


def test_natural_review_handout_omits_unassigned_cases_and_provisional_answers(tmp_path, monkeypatch):
    record = source("page", "1", "Café profile is P1.", "2026-01-01T00:00:00Z")
    other = source("other", "2", "Unassigned fixture.", "2026-01-01T00:00:00Z")
    questions = {key: {"question": question, "page": row["source_id"], "revisions": {row["revision"]: {
        "source_sha256": row["sha256"], "context_start": 0, "context_end": len(row["text"])}}}
        for key, question, row in (("assigned", "What is the profile?", record), ("unassigned", "Private prompt", other))}
    path = tmp_path / "packet.json"
    write_json(path, dict(schema=1, questions=questions))
    monkeypatch.setattr(natural_review, "checked_packet", lambda *_: {("page", "1"): record, ("other", "2"): other})
    assignments = {"assigned": {"reviewers": ["one", "two"], "adjudicator": "three"},
                   "unassigned": {"reviewers": ["four", "five"], "adjudicator": None}}
    output = tmp_path / "to-reviewer"
    result = natural_review.reviewer_handout(tmp_path, path, assignments, "one", output)
    rows = read_json((output / "review-cases.json").read_bytes())
    form = read_json((output / "review-form.json").read_bytes())
    assert result["cases"] == 1 and rows["cases"] == {"assigned": {
        "question": "What is the profile?", "role": "reviewer", "revisions": {"1": citation(record)}}}
    assert form["packet_sha256"] == file_hash(path) and form["reviewer"] == "one"
    assert form["decisions"] == {"assigned": {"1": {"status": None, "aliases": [], "support_sets": []}}}
    with pytest.raises(ValueError, match="distinct authorized people"):
        natural_review.reviewer_handout(tmp_path, path, assignments | {
            "assigned": assignments["assigned"] | {"adjudicator": "One"}}, "one", tmp_path / "invalid")


def test_dense_index_resumes_and_only_invalidates_the_changed_shard(tmp_path, monkeypatch):
    class Worker:
        provenance = {"model": "fixture"}

        def __init__(self):
            self.indexed = set()

        def prepare(self, rows):
            self.indexed.update(row["sha256"] for row in rows)

        def call(self, operation, **data):
            if operation == "dense_index_profile":
                return {"dimension": 1, "batch_size": 1}
            if operation == "dump_index_vectors":
                return b64encode(pack("<f", 1.0) * len(data["ids"])).decode("ascii")
            if operation == "restore_index_vectors":
                return len(data["ids"])
            assert operation == "retain" and data["identities"] == []

    monkeypatch.setattr(beir_index, "hardware", lambda: {"cpu": "fixture"})
    rows = [source(str(i), "1", f"document {i}", "2000-01-01") for i in range(17)]
    worker = Worker()
    cold = beir_index.install_index(tmp_path, rows, worker, "archive-1", build=True)
    warm = beir_index.install_index(tmp_path, rows, worker, "archive-1")
    assert cold["encoded_documents"] == 17 and cold["shards"] == warm["restored_shards"] == 3
    assert warm["manifest_sha256"] == cold["manifest_sha256"] and warm["encoded_documents"] == 0
    rows[8] = source("8", "1", "changed text", "2000-01-01")
    changed = beir_index.install_index(tmp_path, rows, worker, "archive-2", build=True)
    assert changed["restored_shards"] == 2 and changed["encoded_documents"] == 8
    manifest = tmp_path / "manifests" / f"{changed['identity']}.json"
    member = read_json(manifest.read_bytes())["shards"][0]["id"]
    path = tmp_path / "shards" / f"{member}.json"
    payload = read_json(path.read_bytes())
    corrupt = bytearray(pack("<f", float("nan")) * 8)
    payload.update(vectors=b64encode(corrupt).decode("ascii"), vectors_sha256=digest(corrupt))
    path.write_bytes(encode(payload))
    with pytest.raises(ValueError, match="invalid length, hash or values"):
        beir_index.install_index(tmp_path, rows, worker, "archive-2")


@pytest.mark.parametrize("bounded", [False, True])
def test_dense_restore_checks_diverse_shards_and_top100_without_mutating_cache(tmp_path, bounded):
    class Worker:
        provenance = {"model": "fixture"}
        changed = False

        def __init__(self):
            self.indexed = set()
            self.encoded = []

        def prepare(self, rows):
            hashes = sorted(row["sha256"] for row in rows)
            self.indexed.update(hashes)
            self.encoded.append(hashes)

        def call(self, operation, **data):
            if operation == "dense_index_profile":
                return {"dimension": 1, "batch_size": 32}
            if operation == "dump_index_vectors":
                return b64encode(pack("<f", 2 if self.changed else 1) * len(data["ids"])).decode("ascii")
            if operation == "restore_index_vectors":
                return len(data["ids"])
            assert operation == "retain"
            return len(data["identities"])

        def rank(self, question, rows, k):
            assert {row["sha256"] for row in rows} <= self.indexed
            return [(i, float(k - i)) for i in range(k)]

    records = [source(f"d{i}", "1", f"document {i}", "2000-01-01") for i in range(1400)]
    worker = Worker()
    beir_index.install_index(tmp_path, records, worker, "archive", build=True)
    original = worker.encoded
    worker.encoded = []
    restored = beir_index.install_index(tmp_path, records, worker, "archive")
    result = beir_index.ranking_parity(tmp_path, records, {"a": "text"}, worker, restored, bounded_batches=bounded)
    assert result["exact"] and not result["full_index_all_vectors_cold"]
    assert [row["ordinal"] for row in result["cold_shards"]] == [0, 3, 5]
    assert result["cold_documents"] == (184 if bounded else 632)
    if bounded:
        assert worker.encoded == [batch for shard in (original[0], original[3], original[5])
                                  for batch in (shard[:32], shard[(len(shard) - 1) // 32 * 32:])]
    assert result["queries"][0]["cold_sample_exact"] and result["queries"][0]["mixed_full_exact"]
    worker.changed = True
    assert not beir_index.ranking_parity(tmp_path, records, {"a": "text"}, worker, restored,
                                        bounded_batches=bounded)["exact"]
    assert beir_index.install_index(tmp_path, records, worker, "archive")["manifest_sha256"] == restored["manifest_sha256"]


def test_two_reviewers_must_use_snapshot_matched_support(tmp_path):
    packet = tmp_path / "packet.json"
    record = source("page", "1", "A tést.", "2025-01-01T00:00:00Z")
    write_json(packet, {"schema": 1, "questions": {"q": {"page": "page", "revisions": {"1": {"source_sha256": record["sha256"]}}}}})
    status = {"status": "accept", "aliases": ["tést"], "support_sets": [[citation(record, 2, 6)]]}
    reviews = [dict(schema=1, reviewer=name, packet_sha256=file_hash(packet), reviewed_utc="2025-01-02T00:00:00Z",
                    decisions={"q": {"1": status}}) for name in ("Reviewer A", "Reviewer B")]
    records = {("page", "1"): record}
    assert natural_review.validate_reviews(packet, records, reviews[:1])["revision_rows"] == {"needs_second_review": 1}
    assert natural_review.validate_reviews(packet, records, reviews)["revision_rows"] == {"consensus_accept": 1}
    status["support_sets"][0][0]["revision"] = "2"
    with pytest.raises(ValueError, match="wrong-revision"):
        natural_review.validate_reviews(packet, records, reviews)


def test_locked_native_ids_and_families_are_never_reserved_together():
    rows = [("a", {"project:shared"}, True), ("b", {"project:shared"}, True),
            ("c", {"project:external"}, True), ("d", {"project:other"}, True),
            ("e", {"project:unknown"}, False)]
    proposed, census = research_reservations.propose("VersionQA Software", rows, 3,
        {"native_ids": ["a"], "family_keys": ["project:external"]})
    assert list(proposed.values()) == [["d"]]
    assert census["groups_overlapping_locked"] == 2
    assert census["unresolved_native_ids"] == 1


def test_freeze_rejects_overlap_even_after_editing_the_exclusion_boolean(tmp_path, monkeypatch):
    raw = tmp_path / "evaluation.csv"
    raw.write_bytes(b"fixture")
    monkeypatch.setattr(research_reservations, "pinned", lambda *args: raw)
    monkeypatch.setattr(research_reservations, "identities", lambda *args: iter([
        ("a", {"project:shared"}, True), ("b", {"project:shared"}, True), ("c", {"project:other"}, True)]))
    panel = "VersionQA Software"
    group = digest(encode([panel, ["a", "b"]]))
    item = {"source_sha256": file_hash(raw), "groups": {group: ["a", "b"]}, "excluded_from_future_fresh_claims": True}
    manifest = {"kind": "prima-act-development-reservations", "seed": 17, "panels": {panel: item}}
    lock = {panel: {"native_ids": ["a"], "family_keys": []}}
    with pytest.raises(ValueError, match="intersects"):
        research_reservations.freeze_exclusions(tmp_path, manifest, lock)
    lock[panel]["native_ids"] = ["c"]
    scope = research_reservations.freeze_exclusions(tmp_path, manifest, lock)
    assert research_reservations.campaign_exclusions({"transfer_development": scope}, panel, raw) == {"a", "b"}
    item["groups"][group] = ["a"]
    with pytest.raises(ValueError, match="partial"):
        research_reservations.freeze_exclusions(tmp_path, manifest, lock)


def test_prelock_development_reservation_checks_authentic_family_before_use(tmp_path, monkeypatch):
    raw = tmp_path / "dev-distractor.json"
    raw.write_bytes(encode([dict(_id=id, question=id, context=[[page, ["Public text."]]])
                           for id, page in (("a", "shared"), ("b", "shared"), ("c", "other"))]))
    monkeypatch.setattr(research_reservations, "pinned", lambda *_: raw)
    panel = "HotpotQA"
    group = digest(encode([panel, ["a", "b"]]))
    source_sha = file_hash(raw)
    item = dict(source_sha256=source_sha, groups={group: ["a", "b"]}, excluded_from_future_fresh_claims=True)
    frame = research_reservations.frame_commitment(panel, source_sha,
                research_reservations.identities(tmp_path, panel, raw))
    manifest = dict(kind="prima-act-development-reservations", seed=17, panels={panel: item})
    manifest_path = tmp_path / "reservations.json"
    approval_path = tmp_path / "approval.json"
    journal = tmp_path / "use"

    def prepare_approval():
        manifest_path.write_bytes(encode(manifest))
        approval_path.write_bytes(encode(dict(schema=1, status="authorized_exposed_replication", purpose="development_only",
                 study="synthetic fixture", custodian="test custodian", approved_utc="2026-01-01T00:00:00Z",
                 allow_oversized=False, frames={panel: frame}, reservations_sha256=digest(encode(manifest)))))
        return dict(data=tmp_path, panels=manifest_path, locked_public_campaign=False, development_use_journal=journal,
                    development_approval=approval_path, development_approval_sha256=file_hash(approval_path))

    state = prepare_approval()
    with pytest.raises(ValueError, match="independently supplied approval"):
        quick_panels.panel_ids(state | {"development_approval_sha256": None}, panel, raw, 1)
    assert quick_panels.panel_selection(state, panel, raw, 1) == {key: {"group": group} for key in ("a", "b")}
    receipt, = journal.glob("*.json")
    assert read_json(receipt.read_bytes())["selected_ids"] == ["a", "b"]
    protected = tmp_path / "relocated-registration.json"
    protected_pin = "f" * 64
    write_json(protected, {"transfer_development": {"schema": 3, "registry_sha256": protected_pin, "panels": {panel: {
        "source_sha256": source_sha, "frame_sha256": frame, "excluded_ids": ["a", "b"], "locked_ids": ["c"]}}}})
    approval_path.write_bytes(encode(read_json(approval_path.read_bytes()) | {"protected_registry_sha256": protected_pin,
                                    "protected_registration_sha256": file_hash(protected)}))
    bound = state | {"protected_registration": protected, "development_approval_sha256": file_hash(approval_path)}
    with pytest.raises(ValueError, match="no exact exclusion"):
        quick_panels.panel_ids(bound, panel, raw, 1)
    assert quick_panels.panel_ids(bound | {"shared_use_journal": True}, panel, raw, 1) == ["a", "b"]
    protected.write_bytes(protected.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="no exact exclusion"):
        quick_panels.panel_ids(bound | {"shared_use_journal": True}, panel, raw, 1)
    receipts = set(journal.glob("*.json"))
    item["groups"][group] = ["a"]
    with pytest.raises(ValueError, match="partial or unresolved reservation family"):
        quick_panels.panel_ids(prepare_approval(), panel, raw, 1)
    assert set(journal.glob("*.json")) == receipts


def test_protected_registry_rebuilds_families_and_binds_the_use_journal(tmp_path, monkeypatch):
    panel = "HotpotQA"
    raw = tmp_path / "dev-distractor.json"
    raw.write_bytes(encode([dict(_id=key, question=key, context=[[page, ["Public text."]]])
                            for key, page in (("a", "shared"), ("b", "shared"), ("c", "separate"))]))
    monkeypatch.setattr(research_reservations, "pinned", lambda *_: raw)
    source_sha, frame, _ = research_reservations.panel_frame(tmp_path, panel)
    journal = tmp_path / "use"
    journal.mkdir()
    path = tmp_path / "exposure.json"
    history = {"sister project": dict(native_ids=["b"], family_keys=[], evidence_sha256="e" * 64)}
    item = dict(source_sha256=source_sha, frame_sha256=frame, locked_ids=["c"], history=history)
    registry = dict(schema=1, kind="prima-act-protected-exposure", study="fixture", purpose="estimation",
                    custodian="test custodian", verified_utc="2026-01-01T00:00:00Z", journal_sha256=digest(encode({})),
                    panels={panel: item})
    options = dict(study="fixture", purpose="estimation", panel_sources={panel: ["sister project"]})

    def verify(**kwargs):
        path.write_bytes(encode(registry))
        return research_reservations.verify_exposure_registry(tmp_path, path, file_hash(path), journal, **(options | kwargs))

    binding = verify()
    assert binding["panels"][panel]["locked_groups"] == {"c": digest(encode([panel, ["c"]]))}
    assert research_reservations.campaign_exclusions({"transfer_development": binding}, panel, raw) == {"a", "b"}
    with pytest.raises(ValueError, match="different|differs"):
        research_reservations.verify_exposure_registry(tmp_path, path, "a" * 64, journal, **options)
    with pytest.raises(ValueError, match="missing a required source"):
        verify(panel_sources={panel: ["sister project", "external exposure"]})
    item["locked_ids"] = ["a"]
    with pytest.raises(ValueError, match="previously exposed families"):
        verify()
    history["sister project"]["native_ids"] = []
    with pytest.raises(ValueError, match="partial family"):
        verify()
    item["locked_ids"] = ["a", "b"]
    assert verify()["panels"][panel]["locked_ids"] == ["a", "b"]
    history["sister project"]["native_ids"] = ["b"]
    item["locked_ids"] = ["c"]
    research_reservations.record_development_use(journal, dict(status="authorized_exposed_replication", study="fixture"),
                                                "b" * 64, panel, frame, ["c"])
    with pytest.raises(ValueError, match="journal changed"):
        verify()
    registry["journal_sha256"] = digest(encode({p.name: file_hash(p) for p in journal.glob("*.json")}))
    with pytest.raises(ValueError, match="previously exposed families"):
        verify()
    research_reservations.record_observed_use(journal, panel, source_sha, "0" * 64, {"old"}, "training_run")
    registry["journal_sha256"] = digest(encode({p.name: file_hash(p) for p in journal.glob("*.json")}))
    with pytest.raises(ValueError, match="different release or family frame"):
        verify()


def test_observed_packet_exposure_is_journaled_without_claiming_approval(tmp_path):
    journal = tmp_path / "private use"
    panel = "HotpotQA"
    research_reservations.record_observed_use(journal, panel, "1" * 64, "2" * 64, {"b", "a"}, "review_packet")
    entries, observed = research_reservations.verified_journal(journal)
    assert observed == {panel: {"a", "b"}} and len(entries) == 1
    path, = journal.iterdir()
    row = read_json(path.read_bytes())
    assert row["selected_ids"] == ["a", "b"] and "approval_sha256" not in row
    path.write_bytes(encode(row | {"status": "authorized_exposed_replication"}))
    with pytest.raises(ValueError, match="invalid observed use receipt"):
        research_reservations.verified_journal(journal)


def test_interrupted_development_journal_append_publishes_no_partial_receipt(tmp_path, monkeypatch):
    def fail(_descriptor):
        raise OSError("interrupted write")

    monkeypatch.setattr(research_reservations, "fsync", fail)
    with pytest.raises(OSError, match="interrupted write"):
        research_reservations.record_observed_use(tmp_path, "HotpotQA", "1" * 64, "2" * 64, {"a"}, "review_packet")
    assert not list(tmp_path.iterdir())
    assert research_reservations.verified_journal(tmp_path) == ({}, {})


@pytest.mark.parametrize("mutation,reason", [
    ("unsupported_pass", "cannot attest to confirmatory eligibility"),
    ("false_strict", "endpoints contradict publication"),
    ("boolean_publication", "score schema differs"),
    ("resource", "totals differ"),
])
def test_compact_readiness_rejects_inconsistent_resealed_records(tmp_path, mutation, reason):
    project = Path(__file__).resolve().parents[1]
    bundle = tmp_path / "copied-readiness"
    copytree(project / "benchmark-readiness/20261204-acquisition", bundle)
    plan = project / "configs/research-matched-v2.json"
    historical = project / "benchmark-results/20261204-031138-d31a4b79"
    manifest_sha = file_hash(bundle / "manifest.json")
    result = research_bundle.verify_bundle(bundle, plan, historical, expected_sha256=manifest_sha)
    assert result["matched_offers"] == 12 and result["outer_digest"] == "PASS" and result["raw_replay"] == "UNVERIFIABLE"
    if mutation == "unsupported_pass":
        path = bundle / "task-ledger.json"
        payload = read_json(path.read_bytes())
        payload["verdicts"]["confirmatory_eligibility"] = "PASS"
    else:
        path = bundle / "matched-offers.json"
        payload = read_json(path.read_bytes())
        offer = payload["offers"][0]
        if mutation == "resource":
            offer["resources"]["pairs"] += 1
        else:
            offer["publications"] = 0 if mutation == "false_strict" else True
        (bundle / "matched-pairs.json").write_bytes(encode(research_bundle.paired(payload["offers"])))
    path.write_bytes(encode(payload))
    research_bundle.checksum_manifest(bundle)
    with pytest.raises(ValueError, match=reason):
        research_bundle.verify_bundle(bundle, plan, historical)
    with pytest.raises(ValueError, match="trusted outer digest"):
        research_bundle.verify_bundle(bundle, plan, historical, expected_sha256=manifest_sha)


def test_power_replay_and_zero_discordance_are_descriptive():
    empty = simulated_power(0, 0, blocks=5, block_size=2, correlation=0.15, draws=10)
    assert empty["degenerate"] == 10 and empty["rejections"] == 0
    options = dict(blocks=50, block_size=4, correlation=0.15, draws=20, family=4, seed=23)
    assert simulated_power(0.2, 0.03, **options) == simulated_power(0.2, 0.03, **options)


def test_raw_archive_import_rejects_traversal_and_checks_digest(tmp_path):
    def build(path, name):
        raw = b"sealed fixture"
        run = "20261204-031138-d31a4b79"
        with ZipFile(path, "w") as zipped:
            zipped.writestr("manifest.json", encode(dict(schema=1, kind="local-raw-inventory", run=run,
                                                        files={name: {"bytes": len(raw), "sha256": digest(raw)}})))
            zipped.writestr(f"{run}/{name}", raw)

    bad = tmp_path / "bad.zip"
    build(bad, "../escaped.json")
    with pytest.raises(ValueError, match="unsafe raw archive member"):
        research_archive.import_archive(bad, file_hash(bad), tmp_path / "imports", 1024)
    good = tmp_path / "good.zip"
    build(good, "entry.json")
    with pytest.raises(ValueError, match="SHA-256 differs"):
        research_archive.import_archive(good, "0" * 64, tmp_path / "imports", 1024)
    target, count = research_archive.import_archive(good, file_hash(good), tmp_path / "imports", 1024)
    assert count == 1 and (target / "entry.json").read_bytes() == b"sealed fixture"
    assert research_archive.import_archive(good, file_hash(good), tmp_path / "imports", 1024) == (target, 1)


def test_private_diagnostic_archive_validates_before_publishing(tmp_path, monkeypatch):
    from tools import archive_final_experiments

    reuse, packing = tmp_path / "reuse", tmp_path / "packing"
    for path in (reuse, packing):
        path.mkdir()
        write_json(path / "execution.json", {"remaining_job_processes": 0})
        write_json(path / "planned.json", {})
    payload = packing / "retained.json"
    payload.write_bytes(b"original")
    blocked = tmp_path / "blocked.zip"
    identity = "20261204-031138-d31a4b79"

    def mutate_after_hash(path):
        value = file_hash(path)
        if path == payload:
            path.write_bytes(b"modified")
        return value

    with monkeypatch.context() as patches:
        patches.setattr(research_archive, "file_hash", mutate_after_hash)
        with pytest.raises(ValueError, match="member SHA-256 differs"):
            archive_final_experiments.archive(blocked, identity, reuse, packing, 1024)
    assert not blocked.exists()
    completed = tmp_path / "completed.zip"
    pin, count = archive_final_experiments.archive(completed, identity, reuse, packing, 1024)
    assert count == 5
    target, _ = research_archive.import_archive(completed, pin, tmp_path / "restored", 1024)
    assert (target / "packing" / payload.name).read_bytes() == b"modified"
    with pytest.raises(ValueError, match="destination already exists"):
        archive_final_experiments.archive(completed, identity, reuse, packing, 1024)
    assert file_hash(completed) == pin
    assert archive_final_experiments.archive(tmp_path / "repeated.zip", identity, reuse, packing, 1024) == (pin, count)
