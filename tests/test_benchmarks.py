import json
import sys
from collections import Counter
from contextlib import contextmanager
from gzip import compress
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from prima_act.benchmarks.data import COHORTS, citation, file_hash, prepare_wiki, source, valid_citation, write_json
from prima_act.benchmarks.cells import audit_inference, materialize_cell, score_cell, verify_cell
from prima_act.benchmarks.components import (audit_controlled_correction, correction_panel, evidence_outcome, exact_packing, hotpot_inputs, hotpot_metrics,
                                             hotpot_panel, judged_metrics, retrieval_panel)
from prima_act.benchmarks.natural import natural_grid, natural_panel
from prima_act.benchmarks.musique import musique_counts, musique_paragraphs, musique_prediction, paired_musique
from prima_act.benchmarks.pilot import PILOT_ARMS, pilot, pilot_measurement, pilot_trace
from prima_act.benchmarks.pilot_audit import archive_pilot_inputs, archive_pilot_library, audit_pilot, import_pilot
from prima_act.benchmarks.races import ARMS as RACE_ARMS, race
from prima_act.benchmarks.registration import audit_calibration, calibration, calibration_report
from prima_act.benchmarks import __main__ as benchmark_cli, cells, replay
from prima_act.benchmarks import registration as registration_module, wikimedia
from prima_act.benchmarks.report import campaign_report, verify_primary_grid
from prima_act.benchmarks.retrieval import rerank
from prima_act.benchmarks.secondary import (CORPUS_CONTROLS, alternate_factor, cell_corpus, cell_labels, experiment_specs,
                                          factorial_contrasts, load_metrics, reference_prompts)
from prima_act.benchmarks.serve import ARMS, LIMITS, Serving
from prima_act.benchmarks.statistics import binomial_upper, bootstrap_cluster, paired_primary, power
from prima_act.benchmarks import transfer
from prima_act.benchmarks.transfer import history_inputs, history_panel, software_order, transfer_case
from prima_act.native import Native
from prima_act._vendor.runtime import Source, atomize
from prima_act.benchmarks.scoring import coordinates
from prima_act.wire import digest, encode


def test_wiki_splits_link_subjects_and_keep_truth_separate(tmp_path):
    def row(subject, relation):
        return dict(subject=dict(id=f"Q{subject}", label=f"Subject {subject}"),
                    relation=dict(id=f"P{relation}", label=f"relation {relation}"),
                    objects=[dict(decision="new", label="Néw"), dict(decision="obsolete", label="Old")],
                    is_replace=True, relation_is_temp_func=True)

    raw = tmp_path / "wikifact.jsonl"
    raw.write_text("\n".join(map(json.dumps, [row(1, 1), row(1, 2), row(2, 1), row(3, 1), row(3, 1)])),
                   encoding="utf-8")
    out = tmp_path / "prepared"
    exposure = dict.fromkeys(COHORTS)
    exposure["prima_act"] = ["Q2"]
    prepare_wiki(raw, out, "5" * 40, exposure, counts={"development": 1, "final": 1})
    units = json.loads((out / "development.public.json").read_bytes())["units"]
    assert {row["id"] for row in units} == {"Q1/P1", "Q1/P2"}
    assert len({row["group"] for row in units}) == 1
    assert all("labels" not in row and "answers" not in row for row in units)
    gold = json.loads((out / "development.truth.json").read_bytes())["units"]
    assert gold[0]["labels"][1]["aliases"] == ["Néw"]
    assert gold[0]["labels"][1]["support_sets"] == [[citation(units[0]["edit"])]]
    assert json.loads((out / "replication.public.json").read_bytes())["units"][0]["id"] == "Q2/P1"
    assert json.loads((out / "census.json").read_bytes())["attrition"]["duplicate_lineage"] == 2

    cache = tmp_path / "cache"
    first = prepare_wiki(raw, cache, "5" * 40, exposure, cache=True)
    assert first["reused"] is False
    assert prepare_wiki(raw, cache, "5" * 40, exposure, cache=True) == dict(first, reused=True)
    next_exposure = dict(exposure, prima_act=["Q2", "Q1"])
    second = prepare_wiki(raw, cache, "5" * 40, next_exposure, cache=True)
    assert second["prepared"] != first["prepared"] and second["counts"] == {"replication": 2}
    assert file_hash(Path(first["prepared"]) / "census.json") == first["census_sha256"]
    public = Path(second["prepared"]) / "final.public.json"
    public.write_bytes(b"{}")
    with pytest.raises(ValueError, match="prepared WikiFactDiff bytes changed: final.public.json"):
        prepare_wiki(raw, cache, "5" * 40, next_exposure, cache=True)
    with raw.open("ab") as stream:
        stream.write(b"\n{}\n")
    revised = prepare_wiki(raw, cache, "5" * 40, exposure, cache=True)
    assert revised["prepared"] != first["prepared"] and revised["counts"] == first["counts"]


def test_real_pool_fixed68_completes_and_budget_keeps_paid_only():
    dense = [float(100 - i) for i in range(100)]
    paid = []
    result = rerank(dense, list(range(100)), "fixed68", 68, lambda batch: [0] * len(batch), charged=paid.append)
    assert result["pairs"] == 68 and not result["incomplete"]
    assert list(map(len, paid)) == [32, 32, 4]
    result = rerank(dense, list(range(100)), "full100", 68, lambda batch: [0] * len(batch))
    assert result["pairs"] == 64 and result["incomplete"]


def test_calibration_replays_the_full_gate_and_bounds_an_interrupted_cohort(tmp_path):
    from types import SimpleNamespace

    from prima_act.benchmarks.approved_campaign import reproduce_calibration
    from prima_act.benchmarks.registration import wiki_exposure_commitment
    from prima_act.benchmarks.research_reservations import WIKI_PANEL

    inputs = tmp_path / "prepared"
    inputs.mkdir()
    records = [source(f"doc{i:03d}", "1", f"Evidence {i}", "2022-01-01") for i in range(100)]
    units = [dict(id=f"doc{i:03d}", group=f"group{i}", question=f"Question {i}") for i in (20, 90)]
    write_json(inputs / "corpus.public.json", records)
    write_json(inputs / "calibration.public.json", {"units": units})
    write_json(inputs / "census.json", {"hashes": {path.name: file_hash(path) for path in inputs.iterdir()}})

    models = tmp_path / "models.json"
    models.write_bytes(b"model fixture")

    class Worker:
        provenance = {"manifest_sha256": file_hash(models), "device": "cpu"}

        def prepare(self, corpus):
            assert corpus == records

        def rank(self, question, corpus, k):
            assert question in {unit["question"] for unit in units} and k == len(corpus) == 100
            return [[i, 1.0] for i in range(100)]

        def rerank(self, question, texts):
            assert texts == [row["text"] for row in records]
            return [float(i) for i in range(100)]

    run = tmp_path / "run"
    out = run / "Calibration"
    exposure = dict(registry_sha256="registry", journal_sha256="journal",
                    panels={WIKI_PANEL: dict(source_sha256="dataset", frame_sha256="frame")})
    receipt = calibration(inputs, out, Worker(), count=2, wiki_exposure=wiki_exposure_commitment(exposure))
    audited = calibration_report(out)
    assert audited["status"] == "complete/audited" and audited["planned"] == audited["observed"] == 2
    assert audited["upper95"] == receipt["upper95"] and audited["full_cohort"] is False
    args = SimpleNamespace(prepared=inputs, models=models, device="cpu")
    assert reproduce_calibration(out, args, exposure) == audited
    with pytest.raises(ValueError, match="approved source, model or exposure"):
        reproduce_calibration(out, args, exposure | {"journal_sha256": "different"})
    wrong_count = dict(receipt, harms=receipt["harms"] + 1)
    with pytest.raises(ValueError, match="calibration gate differs"):
        audit_calibration(wrong_count, out / "inputs")
    chosen = dict(receipt["rows"][0], id="another-question")
    with pytest.raises(ValueError, match="calibration observation differs"):
        audit_calibration(dict(receipt, rows=[chosen, receipt["rows"][1]]), out / "inputs")

    diagnostic = tmp_path / "development"
    (inputs / "calibration.public.json").rename(inputs / "development.public.json")
    (inputs / "census.json").write_text(json.dumps(
        {"hashes": {name: file_hash(inputs / name) for name in ("development.public.json", "corpus.public.json")}}))
    sample = calibration(inputs, diagnostic, Worker(), count=2, diagnostic=True)
    assert sample["purpose"] == "development_only"
    assert calibration_report(diagnostic, diagnostic=True)["observed"] == 2
    with pytest.raises(ValueError, match="eligibility scope"):
        audit_calibration(sample, diagnostic / "inputs")

    (out / "receipt.json").rename(out / "previous-receipt.json")
    (out / "observations/0002.json").rename(out / "previous-observation.json")
    write_json(run / "matrix.json", [dict(id="Calibration", status="failed")])
    report = tmp_path / "report"
    campaign_report(run, report)
    partial, = json.loads((report / "summary.json").read_bytes())["tables"]["calibration"]
    assert partial == dict(status="incomplete", planned=2, observed=1, observed_harms=int(receipt["rows"][0]["harmed"]),
                           harm_count_lower=int(receipt["rows"][0]["harmed"]), harm_count_upper=int(receipt["rows"][0]["harmed"]) + 1)


def test_post_encoding_deadline_and_retry_charge():
    trace = race("during_encode", 9, "relevant", 64, RACE_ARMS["strict_retry"])
    assert trace["rows"][0]["artifact"] is None and trace["rows"][0]["outcome"] == "deadline"
    trace = race("during_encode", 30, "relevant", 64, RACE_ARMS["strict_retry"])
    row, = trace["rows"]
    assert row["used"]["pairs"] == 64 and [attempt["accepted"] for attempt in row["attempts"]] == [1, 1]
    assert json.loads(row["artifact"])["answer"] == "P2"


def test_early_timer_wakeup_does_not_advance_offered_trace(monkeypatch):
    class EarlyWake(Event):
        first = True

        def wait(self, timeout):
            if self.first:
                self.first = False
                return False
            return super().wait(timeout)

    monkeypatch.setattr(replay, "Event", EarlyWake)
    demand = dict(id="d", arrival=0, deadline=replay.NS)
    trace = replay.run_trace([], [demand], [],
                             lambda *_: dict(approved=None, reason="test"), ARMS["B"], LIMITS,
                             drain=False)
    assert trace["rows"][0]["offered_at"] >= demand["arrival"]


def test_open_loop_applies_edits_even_after_the_last_terminal():
    record = source("page", "1", "Before", "2022-01-01")
    edit = dict(id="e", arrival=300_000_000, record=source("page", "2", "After", "2023-01-01"))
    demand = dict(id="d", arrival=0, deadline=200_000_000)
    trace = replay.run_trace([record], [demand], [edit],
                             lambda *_: dict(approved=None, reason="fixture", frontier=0, charges={}),
                             ARMS["B"], LIMITS, drain=False, observation_ns=500_000_000)
    assert [entry["kind"] for entry in trace["history"]][-4:] == ["terminal", "edit_offered", "accepted", "applied"]
    assert trace["observation_window_ns"] == 500_000_000


def test_serving_charges_only_requested_pairs_and_uses_native_confirmation(tmp_path, monkeypatch):
    from shutil import copytree

    from prima_act.benchmarks import pilot as pilot_module
    from prima_act.benchmarks.report import replay_primary_scores

    class Model:
        batches = []

        def rank(self, question, records, k):
            return [(i, 1 - i / 200) for i in range(k)]

        def rerank(self, question, texts):
            self.batches.append(len(texts))
            return [1.0 if "profile" in text else 0.0 for text in texts]

        def count(self, prompt):
            return len(prompt.split())

        def generate(self, prompt, max_new_tokens):
            return dict(text='{"answer":"P1","claims":["Service profile is P1."],"citations":["E1"]}',
                        input_tokens=self.count(prompt), output_tokens=12)

        def entailment(self, premise, claims):
            return [1] * len(claims)

    try:
        native = Native()
    except OSError as exc:
        pytest.skip(str(exc))
    records = {(str(i).zfill(3), "1"): source(str(i).zfill(3), "1", "Service profile is P1." if i == 0 else "Elsewhere",
                                             "2022-01-01") for i in range(100)}
    model = Model()
    used = Counter()
    result = Serving(model, native).attempt(dict(id="d", question="What is the service profile?"), records, 0,
                                           ARMS["B"] | {"retrieval": "fixed68"}, LIMITS, used)
    assert model.batches == [32, 32, 4] and used["pairs"] == 68
    assert used["reader_calls"] == 2 and used["output_tokens"] == 24
    assert result["approved"]["citations"] == [citation(records["000", "1"])]
    assert used["work"] == 2 * used["applications"] + used["verifications"] + used["primitives"]
    corpus = list(records.values())
    case = dict(demands=[dict(id="d", question="What is the service profile?", arrival=0, deadline=500_000_000)],
                events=[], arm=ARMS["B"] | {"retrieval": "fixed68"}, caps=LIMITS, corpus_sha256=digest(encode(corpus)))
    path = tmp_path / "cell"
    path.mkdir()
    (path / "partial-events.jsonl").write_bytes(b'{"truncated":')
    materialize_cell(path, case, corpus, Serving(model, native))
    assert next((path / "attempts").glob("*/partial-events.jsonl")).read_bytes() == b'{"truncated":'
    audit = verify_cell(path, corpus)
    assert audit["publications"] == 1
    def truth(demand, latest, _archive):
        return dict(aliases=["P1"], support_sets=[[citation(latest["000"])]])
    assert score_cell(path, corpus, truth)["successes"] == 1
    assert materialize_cell(path, case, corpus, Serving(model, native))["status"] == "complete/audited"

    primary_inputs = tmp_path / "primary-inputs"
    primary_inputs.mkdir()
    corpus_file, truth_file = (primary_inputs / name for name in ("corpus.public.json", "final.truth.json"))
    write_json(corpus_file, corpus)
    write_json(truth_file, {"units": [{"id": "000", "provenance": "synthetic fixture",
                                       "labels": [{"aliases": ["P1"], "support_sets": [[citation(corpus[0])]]}]}]})
    primary_case = dict(case, demands=[case["demands"][0] | {"lineage": "000"}])
    primary_cell = tmp_path / "B07" / "primary-cell"
    materialize_cell(primary_cell, primary_case, corpus, Serving(model, native))
    archived = score_cell(primary_cell, corpus, pilot_module.wiki_labels(truth_file))
    frozen = {"data": {file.name: file_hash(file) for file in (corpus_file, truth_file)}}
    replay_primary_scores(primary_cell.parent, {primary_cell.name: (primary_case, archived, None)}, frozen, primary_inputs)
    truth_file.write_bytes(truth_file.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="replay inputs differ from the frozen study"):
        replay_primary_scores(primary_cell.parent, {primary_cell.name: (primary_case, archived, None)}, frozen, primary_inputs)
    truth_file.write_bytes(truth_file.read_bytes()[:-1])
    score_path = primary_cell / "score.json"
    score_path.write_bytes(encode(archived | {"successes": 0}))
    with pytest.raises(ValueError, match="existing offline score differs"):
        replay_primary_scores(primary_cell.parent, {primary_cell.name: (primary_case, archived, None)}, frozen, primary_inputs)

    controls = []
    for mode in ("sham", "recheck"):
        matched = dict(case, arm=case["arm"] | {"confirmation_control": mode, "retry": False})
        path = tmp_path / mode
        materialize_cell(path, matched, corpus, Serving(model, native))
        trace = json.loads((path / "trace.json").read_bytes())
        attempt, = trace["rows"][0]["attempts"]
        controls.append(attempt["charges"])
        assert attempt["approved"] == attempt["confirmation_control"][int(mode == "recheck")]["approved"]
        decisions = attempt["confirmation_control"]
        assert attempt["charges"]["work"] == sum(decision["confirmation"]["used"]["work"] for decision in decisions)
        decisions.reverse()
        with pytest.raises(ValueError, match="matched confirmation decisions"):
            audit_inference(trace, matched, corpus)
    assert controls[0] == controls[1]

    prepared, pilot_out = tmp_path / "prepared", tmp_path / "pilot" / "B02"
    prepared.mkdir()
    unit = dict(id="000", group="g", question="What is the service profile?", initial=corpus[0],
                edit=source("000", "2", "Service profile is P2.", "2023-01-01"))
    generated = {"corpus.public.json": corpus, "development.public.json": {"units": [unit]},
                 "development.truth.json": {"units": [dict(id="000", provenance="test",
                     labels=[dict(aliases=["P1"], support_sets=[[citation(corpus[0])]])])]}}
    for name, data in generated.items():
        (prepared / name).write_bytes(encode(data))
    (prepared / "census.json").write_bytes(encode({"hashes": {name: digest(encode(data)) for name, data in generated.items()}}))
    manifest = tmp_path / "models.json"
    write_json(manifest, {"test": "pilot"})
    model.provenance = {"device": "cpu", "manifest_sha256": file_hash(manifest)}
    engine = Serving(model, native)
    archive_pilot_inputs(prepared, pilot_out)
    archive_pilot_library(native.lib._name, pilot_out)
    cold = pilot(prepared, pilot_out, engine, count=1, cold_only=True)
    assert cold["cold_offers"] == 1 and not (pilot_out / "pilot.json").exists()
    partial = audit_pilot(prepared, pilot_out)
    assert (partial["status"], partial["audited_blocks"], partial["cold_offers"]) == ("incomplete", 1, 1)
    unscored = tmp_path / "unscored" / "B02"
    copytree(pilot_out, unscored)
    (unscored / "full100-cold.json").unlink()
    (unscored / "cells" / "full100-cold" / "score.json").unlink()
    public_capture = audit_pilot(prepared, unscored)
    assert public_capture["cells"][0]["status"] == "capture/audited"
    recovered_capture = tmp_path / "recovered-capture" / "B02"
    recovered = import_pilot(prepared, unscored, recovered_capture, manifest, "cpu")
    assert recovered["imported_blocks"] == recovered["imported_offers"] == 1
    before = len(model.batches)
    assert pilot(prepared, recovered_capture, engine, count=1, cold_only=True) == cold
    assert len(model.batches) == before
    exhibit = pilot_out / "full100-cold.json"
    pending = pilot_out / "pending-cold.json"
    exhibit.rename(pending)
    write_json(pilot_out.parent / "matrix.json", [dict(id="B02", status="partial")])
    progress_out = tmp_path / "progress"
    campaign_report(pilot_out.parent, progress_out)
    progress = json.loads((progress_out / "summary.json").read_bytes())["tables"]
    assert progress["pilot_progress"][0]["retained_offers"] == 1
    assert progress["pilot_cells"][0]["status"] == "incomplete"
    assert len(progress["pilot_cells"]) == 21
    resumed = tmp_path / "resumed" / "B02"
    with pytest.raises(ValueError, match="no completed, audited block"):
        import_pilot(prepared, pilot_out, resumed, manifest, "cpu")
    pending.rename(exhibit)
    imported = import_pilot(prepared, pilot_out, resumed, manifest, "cpu")
    assert imported["imported_blocks"] == imported["imported_offers"] == 1
    assert file_hash(resumed / "native.dll") == file_hash(native.lib._name)
    before = len(model.batches)
    assert pilot(prepared, resumed, engine, count=1, cold_only=True) == cold
    assert len(model.batches) == before
    original_labels = pilot_module.wiki_labels

    def joined_labels(path):
        assert len(list((pilot_out / "cells").glob("*/sealed.json"))) >= 19
        return original_labels(path)

    monkeypatch.setattr(pilot_module, "wiki_labels", joined_labels)
    draft = pilot(prepared, pilot_out, engine, count=1)
    before = len(model.batches)
    assert pilot(prepared, pilot_out, engine, count=1) == draft
    assert len(model.batches) == before
    assert draft["distinct_units"] == 1
    assert draft["results"]["fixed68"]["offered"] == 3
    assert draft["results"][draft["selected_fixed"]]["low_load_offers"] > 0
    assert PILOT_ARMS["prefix"] == ARMS["C"] and PILOT_ARMS["probe68"] == ARMS["D"]
    audited = audit_pilot(prepared, pilot_out)
    assert (audited["status"], audited["audited_blocks"]) == ("complete/audited", 21)
    assert audited["primary_deadline_ns"] == draft["primary_deadline_ns"] and audited["primary_rate"] == draft["primary_rate"]
    with pytest.raises(ValueError, match="exact trusted plan digest"):
        audit_pilot(prepared, pilot_out, historical_plan_sha256="a" * 64)
    with pytest.raises(ValueError, match="required development cohort"):
        audit_pilot(prepared, pilot_out, require_full=True)
    (pilot_out / "pilot.json").write_bytes(encode(dict(draft, primary_deadline_ns=draft["primary_deadline_ns"] + 1)))
    with pytest.raises(ValueError, match="draft settings differ"):
        audit_pilot(prepared, pilot_out)


def test_pilot_repeats_share_stable_and_edited_truth_with_spaced_offers():
    units = [dict(id=f"q{i}", group=f"g{i}", question="What is the profile?",
                  initial=source(f"q{i}", "1", "P1", "2022-01-01"),
                  edit=source(f"q{i}", "2", "P2", "2023-01-01")) for i in range(6)]
    index = {unit["id"]: unit["initial"] for unit in units}
    records, demands = pilot_trace(index, units, 17, 100)
    other_records, other_demands = pilot_trace(index, units, 29, 100)
    assert records == other_records
    assert [row["arrival"] for row in demands] == [0, 100, 200, 300, 400, 500]
    assert [row["id"] for row in demands] != [row["id"] for row in other_demands]
    assert {row["id"]: row["stratum"] for row in demands} == {row["id"]: row["stratum"] for row in other_demands}
    assert sum(row["revision"] == "2" for row in records) == 3


def test_pilot_low_load_uses_scheduled_overlap_without_discarding_dispatch_latency():
    sequence = [(0, 20, 30), (25, 40, 46), (50, 55, 59)]
    terminals, score = [], []
    for i, (scheduled, started, checked) in enumerate(sequence):
        first = dict(started_at=started, checked_at=checked, stages_ns={}, encoding_ns=0, compute={})
        terminals.append(dict(id=str(i), attempts=[first], terminal_at=checked + 1))
        score.append(dict(id=str(i), scheduled_at=scheduled, answerable=True))
    trace = dict(rows=terminals, index_prepare_ns=0)
    measurement = pilot_measurement(trace, {"rows": score}, interval=25)
    assert measurement["low_load_ns"] == [30, 9]
    assert measurement["service_ns"] == [10, 6, 4]
    assert pilot_measurement(trace, {"rows": score}, interval=0)["low_load_ns"] == []


def test_beir_ranking_and_hotpot_unicode_offset_oracles():
    result = judged_metrics(["noise", "a"], {"a": 2, "b": 1})
    assert result["recall"] == 0.5 and result["mrr"] == 0.5 and result["ndcg"] < 0.5
    item = dict(context=[["Title", ["🧭 Café.", " Café."]]], supporting_facts=[["Title", 1]], answer="The Café")
    records, offsets, support = hotpot_inputs(item)
    assert support == [offsets["Title"][1]]
    assert support[0]["start"] == 7 and support[0]["text"] == " Café."
    matches = hotpot_metrics("café", {("Title", 1)}, item)
    assert matches["joint_em"] == matches["joint_f1"] == 1
    with pytest.raises(ValueError, match="outside its source"):
        hotpot_inputs(dict(item, supporting_facts=[["Title", -1]]))


def test_exact_evidence_separates_graph_from_cap_and_keeps_timeout_unresolved():
    item = dict(context=[["P", ["First sentence.", " Second sentence."]]], supporting_facts=[["P", 0]], answer="First")
    (record,), sentences, support = hotpot_inputs(item)
    sources = [Source("S0", record["source_id"], record["revision"], record["text"])]
    atoms = atomize(sources)
    assert len(atoms) == 2
    graph = {0: {1}, 1: set()}
    count = lambda rendered: 1 + rendered.count('"label"')
    complete = exact_packing("Which is first?", sources, atoms, graph, [3, 1], count, 2, coordinates(support))
    assert complete["exhaustive"] and complete["subsets"] == 4
    assert set(complete["flan"]) == {"384", "640", "1024"}
    assert complete["reader"]["unrestricted_coordinates"] == len(support[0]["text"])
    assert complete["reader"]["closed_coordinates"] == 0
    terminal = dict(artifact=None, attempts=[dict(ranking=[(record["source_id"], record["revision"])])])
    assert evidence_outcome(terminal, item, sentences, support, complete, packing="closure")["category"] == "graph_restriction"
    incomplete = exact_packing("Which is first?", sources, atoms, graph, [3, 1], count, 2, coordinates(support), timeout_ns=0)
    assert not incomplete["exhaustive"]
    result = evidence_outcome(terminal, item, sentences, support, incomplete, packing="closure")
    assert result["category"] == "exact_unresolved" and result["closed_coordinates"] is None


@pytest.mark.parametrize("scoped", [False, True])
def test_hotpot_exports_every_offered_arm_and_recomputes_from_release_trace(tmp_path, monkeypatch, scoped):
    raw = tmp_path / "hotpot.json"
    write_json(raw, [dict(_id=str(i), question=f"Question {i}?", answer="P1", supporting_facts=[[f"S{i}-0", 0]],
                          context=[[f"S{i}-{j}", ["P1 is the answer."]] for j in range(10)]) for i in range(10)])

    class Engine:
        def attempt(self, demand, visible, snapshot, arm, caps, account, phase):
            if scoped:
                assert len(demand["id"]) == 64 and not (stage / "gold-subset.json").exists()
            size = 10 if arm["retrieval"] == "native_dense" else 100
            return dict(frontier=snapshot, dense_pool=sorted(visible)[:size], charges={}, reason="fixture_decline", approved=None)

    run = tmp_path / "run"
    stage = run / "B05"
    count = 2 if scoped else 1
    protected_panel = None
    if scoped:
        from prima_act.benchmarks import approved_campaign, components
        original_support = components.hotpot_support
        protected_panel = dict(source_sha256=file_hash(raw), frame_sha256="fixture", excluded_ids=[],
                               locked_groups={"0": "tree-zero", "1": "tree-one"})

        def support(*args):
            assert len(list((stage / "traces").glob("*.json"))) == count * 6
            return original_support(*args)

        monkeypatch.setattr(components, "hotpot_support", support)
    panel = hotpot_panel(raw, stage, Engine(), count=count, panel_ids=["0", "1"] if scoped else None,
                         protected_panel=protected_panel)
    assert panel["offered"] == count
    assert panel["coverage_reason"] == (None if scoped else "upstream Hotpot exposure registry unavailable")
    assert len(list((stage / "traces").glob("*.json"))) == count * 6 and len(panel["prediction_hashes"]) == 6
    write_json(run / "matrix.json", [dict(id="B05", status="partial")])
    monkeypatch.setattr("prima_act.benchmarks.plots.render_tables", lambda *_: [])
    campaign_report(run, tmp_path / "report")
    tables = json.loads((tmp_path / "report/summary.json").read_bytes())["tables"]
    assert len(tables["evidence"]) == count * 6 and len(tables["evidence_arms"]) == 6
    assert all(row["offered"] == row["count_retrieval_omission"] == count for row in tables["evidence_arms"])
    if scoped:
        args = SimpleNamespace(dataset=raw, count=count, study_attestation_sha256="fixture")
        exposure = dict(registry_sha256="registry", journal_sha256="journal", panels={"HotpotQA": protected_panel})
        write_json(stage / "exposure.json", approved_campaign.transfer_exposure_receipt(args, exposure))
        verified = approved_campaign.reproduce_hotpot(stage, args, exposure, ["0", "1"])
        assert verified["cells"] == 12 and verified["arms"] == tables["evidence_arms"]
        alternate = protected_panel | {"locked_groups": {"0": "substitution", "1": "tree-one"}}
        with pytest.raises(ValueError, match="approved release cohort"):
            approved_campaign.reproduce_hotpot(stage, args, exposure | {"panels": {"HotpotQA": alternate}}, ["0", "1"])
        grid = stage / "public-grid.json"
        raw_grid = grid.read_bytes()
        grid.write_bytes(b"{}")
        with pytest.raises(ValueError, match="public grid differs"):
            campaign_report(run, tmp_path / "bad-grid")
        grid.write_bytes(raw_grid)
        partial = tmp_path / "interrupted-hotpot"
        prefix = approved_campaign.reproduce_hotpot(partial, args, exposure, ["0", "1"], complete=False)
        assert prefix["planned_cells"] == 12 and prefix["retained_cells"] == 0 and prefix["public_grid_sha256"] is None
        traces = partial / "traces"
        traces.mkdir(parents=True)
        (partial / "public-grid.json").write_bytes(raw_grid)
        (partial / "census.json").write_bytes((stage / "census.json").read_bytes())
        identities = {components.hotpot_serving_id(key): key for key in ["0", "1"]}
        names = [digest(encode([identities[key], track, packing])) + ".json"
                 for key, track, packing in json.loads(raw_grid)["cells"]]
        for name in names[:2]:
            (traces / name).write_bytes((stage / "traces" / name).read_bytes())
        prefix = approved_campaign.reproduce_hotpot(partial, args, exposure, ["0", "1"], complete=False)
        assert prefix["status"] == "partial/audited" and prefix["retained_cells"] == 2
        assert [row["retained_offers"] for row in prefix["arms"]] == [1, 1, 0, 0, 0, 0]
        assert all(row["planned_offers"] == 2 for row in prefix["arms"])
        (traces / names[0]).unlink()
        with pytest.raises(ValueError, match="not an exact scheduled prefix"):
            approved_campaign.reproduce_hotpot(partial, args, exposure, ["0", "1"], complete=False)
    (stage / "expanded.predictions.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="Hotpot prediction file changed"):
        campaign_report(run, tmp_path / "edited-report")


def test_musique_keeps_matched_groups_and_uses_paragraph_ids_for_released_support():
    item = dict(id="g", question="What is it?", answer="P1", answerable=True, question_decomposition=[{}, {}],
                paragraphs=[dict(idx=12, title="Text", paragraph_text="Exact paragraph.", is_supporting=True)])
    negative = dict(item, answerable=False, paragraphs=[dict(idx=7, title="Other", paragraph_text="A distractor.", is_supporting=False)])
    gold = paired_musique([negative, item], 1)
    assert [row["answerable"] for row in gold] == [False, True]
    with pytest.raises(ValueError, match="lacks matched counterparts"):
        paired_musique([item, item], 1)
    records, indices = musique_paragraphs(item)
    assert records[0]["source_id"] == "12" and records[0]["text"] == "Text\nExact paragraph."
    assert "is_supporting" not in records[0]
    release = encode(dict(answer="P1", citations=[citation(records[0], 5, 10)])).decode()
    positive = musique_prediction("g", dict(artifact=release), indices)
    absent = musique_prediction("g", dict(artifact=None), {})
    assert positive["predicted_support_idxs"] == [12] and not absent["predicted_answerable"]
    assert musique_counts(gold, [positive, absent]) == dict(offered=2, answerable=1, unanswerable=1,
                                                             false_confident=1, false_abstention=1)


def test_musique_seals_only_public_inputs_before_materializing_gold(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from zipfile import ZipFile

    from prima_act.benchmarks import approved_campaign, musique, research_reservations

    item = dict(id="g", question="Which object?", answer="scoring-only answer", answerable=True,
                question_decomposition=[{"answer": "scoring-only hop"}, {}],
                paragraphs=[dict(idx=12, title="Text", paragraph_text="Public evidence.", is_supporting=True)])
    negative = dict(item, answerable=False, paragraphs=[dict(idx=7, title="Other", paragraph_text="Public distractor.",
                                                             is_supporting=False)])
    root = tmp_path / "data"
    archive = root / "musique/release.zip"
    archive.parent.mkdir(parents=True)
    with ZipFile(archive, "w") as bundle:
        for split in ("dev", "train"):
            bundle.writestr(f"data/musique_full_v1.0_{split}.jsonl", encode(item) + b"\n" + encode(negative) + b"\n")
        bundle.writestr("data/musique_full_v1.0_test.jsonl", "")
    monkeypatch.setattr(research_reservations, "pinned", lambda *_: archive)
    monkeypatch.setattr(musique, "sources", lambda: {"musique/release.zip": (None, "sha256", file_hash(archive))})
    monkeypatch.setattr(musique, "MUSIQUE_SCORER", {})
    out = tmp_path / "run"
    journal = tmp_path / "use"
    offered = []

    def attempt(demand, visible, snapshot, arm, caps, account, phase):
        return dict(frontier=snapshot, dense_pool=sorted(visible), charges={}, reason="fixture_decline", approved=None)

    def record(records, demands, *arguments, **options):
        assert research_reservations.verified_journal(journal)[1] == {"MuSiQue-Full": {"g"}}
        assert not (out / "gold-subset.jsonl").exists()
        assert all(marker not in (out / "public-inputs.jsonl").read_bytes()
                   for marker in (b"scoring-only", b"is_supporting", b"answerable", b"question_decomposition"))
        offered.append(records)
        return replay.run_trace(records, demands, *arguments, **options)

    def official(*_args, **_kwargs):
        assert (out / "inference.json").exists() and (out / "gold-subset.jsonl").exists()
        return SimpleNamespace(returncode=0, stdout=b'{"score":0}')

    monkeypatch.setattr(musique, "run_trace", record)
    monkeypatch.setattr(musique, "subprocess", SimpleNamespace(run=official))
    engine = SimpleNamespace(attempt=attempt)
    musique.musique_panel(root, out, engine, count=1, split="train", use_journal=journal)
    assert len(offered) == 2
    assert musique.musique_report(out)["false_abstention"] == 1
    (out / "public-inputs.jsonl").write_bytes(b"{}\n")
    with pytest.raises(ValueError, match="public inference capture changed"):
        musique.musique_report(out)
    out = tmp_path / "protected-shape"
    args = SimpleNamespace(dataset_root=root, count=1, study_attestation_sha256="approval")
    exposure = dict(registry_sha256="registry", journal_sha256="journal",
                    panels={musique.MUSIQUE_PANEL: dict(source_sha256=file_hash(archive), frame_sha256="frame")})
    scope = approved_campaign.inference_scope(args, exposure, musique.MUSIQUE_PANEL)
    monkeypatch.setattr("prima_act.benchmarks.datasets.MUSIQUE_SCORER", {})
    musique.musique_panel(root, out, engine, count=1, locked_ids=["g"], protected_scope=scope)
    assert approved_campaign.reproduce_musique(out, args, exposure, ["g"])["false_abstention"] == 1
    with pytest.raises(ValueError, match="group count"):
        approved_campaign.reproduce_musique(out, args, exposure, ["substituted"])

    partial = tmp_path / "interrupted-musique"
    traces = partial / "traces"
    traces.mkdir(parents=True)
    public = (out / "public-inputs.jsonl").read_bytes()
    (partial / "public-inputs.jsonl").write_bytes(public[:20])
    monkeypatch.setattr(musique, "official_metrics", lambda *_: pytest.fail("partial replay opened the evaluator"))
    audit = approved_campaign.reproduce_musique(partial, args, exposure, ["g"], complete=False)
    assert audit["planned_groups"] == 1 and audit["retained_offers"] == 0 and audit["public_inputs_sha256"] is None
    (partial / "public-inputs.jsonl").write_bytes(public)
    key = digest(encode(["g", 1])) + ".json"
    (traces / key).write_bytes((out / "traces" / key).read_bytes())
    audit = approved_campaign.reproduce_musique(partial, args, exposure, ["g"], complete=False)
    assert audit["status"] == "partial/audited" and audit["planned_offers"] == 2
    assert audit["retained_offers"] == 1 and audit["retained_complete_groups"] == 0
    assert sum(audit["outcomes"].values()) == 1
    assert approved_campaign.reproduce_musique(out, args, exposure, ["g"], complete=False)["retained_complete_groups"] == 1
    (traces / key).write_bytes((out / "traces" / (digest(encode(["g", 2])) + ".json")).read_bytes())
    with pytest.raises(ValueError, match="differs from its approved inputs"):
        approved_campaign.reproduce_musique(partial, args, exposure, ["g"], complete=False)


@pytest.mark.parametrize("framed", [False, True])
def test_b06_only_opens_reviewed_labels_after_sealing_all_arms(tmp_path, monkeypatch, framed):
    from prima_act.benchmarks import components, correction_io

    initial = source("Q1/P1", "1", "Object | Role | First", "2021-01-04")
    edit = source("Q1/P1", "2", "Object | Role | Second", "2023-02-27")
    prepared = tmp_path / "prepared"
    prepared.mkdir()
    write_json(prepared / "development.public.json", {"units": [
        dict(id="Q1/P1", group="Q1", question="Controlled question", initial=initial, edit=edit)]})
    write_json(prepared / "development.truth.json", {"units": [dict(id="Q1/P1", provenance="fixture", labels=[
        dict(aliases=["First"], support_sets=[[citation(initial)]]),
        dict(aliases=["Second"], support_sets=[[citation(edit)]])])]})
    reviewed = tmp_path / "reviewed"
    reviewed.mkdir()
    census = {"approved": 1, "pending": {}}
    candidates = [dict(answer="First", claims=[initial["text"]], citations=[citation(initial)])]
    provenance = dict(packet_sha256="a" * 64, approval_sha256="b" * 64)
    case = dict(id="opaque", group="group", question="Blinded question", deadline_ns=10**9,
                candidates=candidates, records=[initial], correct=[True], provenance=provenance)
    if framed:
        frame = reviewed / correction_io.FRAME
        write_json(frame, dict(schema=1, kind="B06-development-frame", packet_sha256="a" * 64,
                               families={"group": "c" * 64}, exposed=[], held_out=[]))
        census["independence"] = correction_io.check_frame([case], "a" * 64, frame, file_hash(frame))
        provenance.update(annotators=["first", "second"], adjudicator=None, context=dict(cell_seal_sha256="d" * 64))
    write_json(reviewed / correction_io.CENSUS, census)
    correction_io.write_correction_import(reviewed, [case], provenance["packet_sha256"], provenance["approval_sha256"])
    pin = file_hash(reviewed / correction_io.CORRECTION_RECEIPT)
    out = tmp_path / "B06"
    truth_path = reviewed / correction_io.TRUTH
    read_bytes = Path.read_bytes
    truth_reads = []

    def read_after_seal(path):
        if path == truth_path:
            assert (out / "natural-inference.json").is_file()
            truth_reads.append(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", read_after_seal)
    natural_calls = []

    class Worker:
        def confirm(self, question, offered, *_args):
            if question == "Blinded question":
                assert not truth_reads
                natural_calls.append(offered)
            return offered[0], dict(used={}, observations=[])

        def prepare_cell(self, records):
            assert not truth_reads

        def attempt(self, *_args):
            pytest.fail("fake trace owns this fixture")

    monkeypatch.setattr(components, "run_trace", lambda *_args, **_kwargs: {"rows": [
        dict(attempts=[], artifact=None, terminal_at=4, outcome="abstained", used={})]})
    monkeypatch.setattr(components, "audit_trace", lambda *_: {})
    monkeypatch.setattr(components, "audit_inference", lambda *_: None)
    result = components.correction_panel(prepared, out, Worker(), count=1,
        reviewed_natural=correction_io.open_correction_import(reviewed, pin))
    assert len(natural_calls) == 4 and len(truth_reads) == 1
    assert all(row["precision"] == 1 and row["refusals"] == 0 for row in result["by_track"]["natural"].values())
    components.verify_reviewed_correction(out, result)
    if framed:
        with pytest.raises(ValueError, match="group coverage"):
            components.verify_reviewed_correction(out, dict(result, natural_groups=200))
        frame.write_bytes(b"{}")
        with pytest.raises(ValueError, match="independent commitment"):
            correction_io.open_correction_import(reviewed, pin)
    result["rows"][-1]["candidates"] = [dict(answer="changed")]
    with pytest.raises(ValueError, match="differs from its fixed proposal"):
        components.verify_reviewed_correction(out, result)


def test_beir_retains_paid_evidence_and_reports_retrieval_slices(tmp_path, monkeypatch):
    records = [source(f"d{i:03d}", "1", "alpha evidence" if i == 0 else "beta evidence" if i == 1 else "Unrelated",
                      "2000-01-01") for i in range(100)]
    queries = {"a": "alpha", "b": "beta", "c": "gamma"}
    qrels = {"a": {"d000": 1}, "b": {"d001": 1}, "c": {"d002": 0}}

    class Worker:
        def rank(self, question, records, limit):
            return [(i, float(limit - i)) for i in range(limit)]

        def rerank(self, question, texts, *, details=False):
            logits = [float(question in text) for text in texts]
            if details:
                return dict(logits=logits, lengths=[256] + [64] * 99, max_length=128)
            return logits

    run = tmp_path / "run"
    receipt = retrieval_panel(records, queries, qrels, Worker(), run / "B04/scifact", live_stride=1)
    probe = receipt["fixtures"]["probe68"]
    assert receipt["no_positive_queries"] == 1 and receipt["pool_recall"] == pytest.approx(2 / 3)
    assert probe["live_offers"] == probe["live_completed"] == probe["live_truncated_paid_pairs"] == 3
    assert probe["saved_pairs_per_live_offer"] == 32 and probe["efficient_quality_preservation"]
    assert receipt["rows"][2]["lexical_overlap"] == receipt["rows"][2]["positives"] == 0
    write_json(run / "matrix.json", [dict(id="B04-scifact", status="complete/audited")])
    monkeypatch.setattr("prima_act.benchmarks.plots.render_tables", lambda *_: [])
    campaign_report(run, tmp_path / "report")
    tables = json.loads((tmp_path / "report/summary.json").read_bytes())["tables"]
    assert any(row["slice"] == "positives" and row["band"] == "0" and row["queries"] == 1 for row in tables["retrieval_slices"])
    probe, = [row for row in tables["retrieval_domains"] if row["arm"] == "probe68"]
    assert probe["domains"] == 1 and not probe["efficient_on_all_three"]


@pytest.mark.parametrize("stride", [0, 1])
def test_protected_beir_replay_rebuilds_scores_from_pinned_test_judgments(tmp_path, stride, monkeypatch):
    from zipfile import ZipFile

    from prima_act.benchmarks import approved_campaign, components

    name = "scifact"
    archive = tmp_path / "source.zip"
    docs = [{"_id": f"d{i:03d}", "text": f"Evidence {i}"} for i in range(100)]
    offered = ["query", "query-2"]
    with ZipFile(archive, "w") as bundle:
        bundle.writestr(f"{name}/corpus.jsonl", b"\n".join(map(encode, docs)))
        bundle.writestr(f"{name}/queries.jsonl", b"\n".join(encode({"_id": key, "text": "Evidence 99"}) for key in offered))
        bundle.writestr(f"{name}/qrels/test.tsv", "query-id\tcorpus-id\tscore\nquery\td099\t2\nquery-2\td099\t2\n")
    args = SimpleNamespace(dataset=archive, name=name, matched="fixed64", live_stride=stride,
                           timing_profile="counterbalanced-v2", study_attestation_sha256="approval")
    exposure = dict(registry_sha256="registry", journal_sha256="journal",
                    panels={f"BEIR {name}": {"source_sha256": file_hash(archive), "frame_sha256": "frame"}})
    scope = approved_campaign.inference_scope(args, exposure, f"BEIR {name}")

    class Worker:
        def rank(self, question, records, limit):
            return [(i, float(limit - i)) for i in range(limit)]

        def rerank(self, question, texts, *, details=False):
            values = [float(text.split()[-1]) for text in texts]
            return dict(logits=values, lengths=[8] * len(values), max_length=64) if details else values

    out = tmp_path / "captured"
    inputs = components.beir_inputs(archive, name, defer_qrels=True, selected_ids=offered)
    receipt = retrieval_panel(*inputs, Worker(), out, live_stride=stride,
                              profile=args.timing_profile, protected_scope=scope)
    audit = approved_campaign.reproduce_beir(out, args, exposure, offered, tmp_path)
    assert audit["offered"] == 2 and audit["metrics"]["full100"]["mrr"] == 1
    assert audit["metrics"]["full100"].get("live_offers", 0) == 2 * stride
    receipt["fixtures"]["full100"]["mrr"] = 0
    (out / "receipt.json").write_bytes(encode(receipt))
    with pytest.raises(ValueError, match="scores or timing ledger differ"):
        approved_campaign.reproduce_beir(out, args, exposure, offered, tmp_path)

    def incomplete(directory):
        return approved_campaign.reproduce_beir(directory, args, exposure, offered, tmp_path, complete=False)

    monkeypatch.setattr(components, "beir_judgments", lambda *_: pytest.fail("partial replay opened judgments"))
    assert incomplete(tmp_path / "before-first-offer")["retained_projected"] == 0
    assert incomplete(out)["inference_sha256"] == file_hash(out / "inference.json")

    partial = tmp_path / "interrupted"
    partial.mkdir()
    (partial / "logits.jsonl").write_bytes((out / "logits.jsonl").read_bytes())
    first, second = (out / "public-ranking.jsonl").read_bytes().splitlines(keepends=True)
    public = partial / "public-ranking.jsonl"
    public.write_bytes(first + second[:40])
    audit = incomplete(partial)
    assert audit["status"] == "partial/audited" and audit["scoring"] == "unscored partial capture"
    assert (audit["planned_projected"], audit["retained_projected"], audit["retained_cache_pairs"]) == (2, 1, 200)
    full = audit["observed_arms"]["full100"]
    assert (full["planned_offers"], full["retained_offers"], full["paid_pairs"]) == (2 * stride, stride, 100 * stride)
    public.write_bytes(second)
    with pytest.raises(ValueError, match="not an exact paired prefix"):
        incomplete(partial)
    if stride:
        row = json.loads(first)
        row["live"][0]["receipt"]["pairs"] += 1
        public.write_bytes(encode(row) + b"\n")
        with pytest.raises(ValueError, match="paid ledger differs"):
            incomplete(partial)


def test_beir_counterbalanced_capture_precedes_scoring_and_rejects_altered_ledger(tmp_path, monkeypatch):
    from prima_act.benchmarks import beir_audit
    from prima_act.benchmarks.components import beir_arms, beir_timing_order

    profile = "counterbalanced-v2"
    arms = beir_arms(profile)
    schedule = [beir_timing_order(arms, i, profile) for i in range(len(arms))]
    assert all(set(column) == arms.keys() for column in zip(*schedule))
    records = [source(f"d{i:03}", "1", f"document {i}", "2000-01-01") for i in range(100)]
    questions = {f"q{i:02}": f"question {i}" for i in range(18)}
    archive = tmp_path / "archive.zip"
    archive.write_bytes(b"training fixture")
    snapshots = []
    for grade in (0, 2):
        output = tmp_path / str(grade)
        scored = False

        class Worker:
            def rank(self, question, records, limit):
                assert not scored
                return [(i, float(limit - i)) for i in range(limit)]

            def rerank(self, question, texts, *, details=False):
                assert not scored
                values = [float(text.split()[-1]) for text in texts]
                return dict(logits=values, lengths=[8] * len(values), max_length=64) if details else values

        def judgments():
            nonlocal scored
            assert (output / "inference.json").is_file()
            assert not (output / "receipt.json").exists()
            scored = True
            return {query: {"d099": grade} for query in questions}

        receipt = retrieval_panel(records, questions, judgments, Worker(), output, live_stride=2, profile=profile)
        _, _, replays, timed, _ = beir_audit.audit_rankings(output, receipt, questions)
        first = replays["q00"]
        seeds = [tuple(first[name]["positions"][64:]) for name in arms if name.startswith("random68")]
        assert len(set(seeds)) == 3 and all(len(tail) == 4 and min(tail) >= 64 for tail in seeds)
        assert receipt["fixtures"]["random68-seed43"]["live_completed"] == len(timed) == 9
        write_json(output / "quick-receipt.json", dict(split="train", query_ids=list(questions), skipped_training_groups=8,
            requested_training_groups=18, source_sha256=file_hash(archive), prepared_dense_index=dict(
                encoded_documents=0, restored_shards=1, shards=1, documents=len(records))))
        monkeypatch.setattr(beir_audit, "beir_development", lambda *_, **__: (
            archive, "train", records, questions, {query: {"d099": grade} for query in questions}))
        verified = beir_audit.verify(tmp_path, output, "scifact")
        assert verified["metrics"]["random68-seed29"]["live_pairs"] == 9 * 68
        assert verified["metrics"]["random68-seed29"]["observed_paired_ranges"]["saved_pairs"] == [32, 32]
        assert verified["paired_quality_vs_full100"]["random68-seed29"]["ndcg"]["lower95"] is None
        snapshots.append(((output / "logits.jsonl").read_bytes(), (output / "full100.trec").read_bytes(),
                          receipt["fixtures"]["full100"]["ndcg"]))
        receipt["live"][0]["receipt"]["positions"] = []
        with pytest.raises(ValueError, match="work differs from the seal"):
            beir_audit.audit_rankings(output, receipt, questions)
    assert snapshots[0][:2] == snapshots[1][:2] and snapshots[0][2] == 0 and snapshots[1][2] > 0


def test_transfer_source_dates_and_model_visible_fields():
    history = dict(question_id="abc", question="What did I say?", question_type="knowledge-update",
                   question_date="2023/05/30 (Tue) 23:40", haystack_session_ids=["gold-visible-id"],
                   haystack_dates=["2023/05/20 (Sat) 02:21"], answer="offline",
                   haystack_sessions=[[dict(role="user", content="Café", has_answer=True)]],
                   answer_session_ids=["gold-visible-id"])
    records, question, gold, membership = history_inputs(history)
    assert "answer" not in question and records[0]["text"] == "user: Café"
    assert gold["turns"] == ["gold-visible-id:0"] and membership[records[0]["source_id"]]["timestamp"] == "2023-05-20T02:21:00"
    assert software_order("golang", "go118") < software_order("golang", "go1210")
    assert software_order("nodejs", "012x") < software_order("nodejs", "4x")
    assert software_order("ros2", "iron") < software_order("ros2", "jazzy")


@pytest.mark.parametrize("stream", [False, True])
def test_version_filter_can_miss_gold_without_removing_it_from_the_oracle(stream):
    older = source("doc", "1.0", "Previous answer.", "2023-01-01")
    newer = source("doc", "2.0", "Released answer.", "2023-02-01")
    demand = dict(id="q", question="Which release replaced 1.0?", category="change", archive=True)
    label = dict(aliases=["Released"], support_sets=[[citation(newer)]], provenance="independent")

    class Engine:
        def attempt(self, demand, visible, snapshot, *_):
            assert set(visible) == {("doc", "1.0")}
            return dict(frontier=snapshot, charges={}, reason="approved",
                        approved=dict(request=demand["id"], frontier=snapshot, answer="Previous",
                                      citations=[citation(older)]))

    result = transfer_case([older, newer], demand, "Released", Engine(), ARMS["B"], LIMITS,
                           replay.NS, stream=stream, annotation=label, version_filter=True)
    assert result["published"] and result["wrong_version"]
    assert result["strict"]["correct"] is False and result["strict"]["complete"] is False
    assert result["strict"]["fresh"] is True


def test_version_graph_routes_visible_changes_without_oracle_fields():
    older = source("docker/compose/0", "1.0", "Old option.", "2023-01-01")
    newer = source("docker/compose/0", "2.0", "New option.", "2023-02-01")
    future = source("docker/compose/0", "3.0", "Future option.", "2023-03-01")
    unchanged = [source("docker/compose/1", row["revision"], "Shared text.", row["effective_at"])
                 for row in (older, newer)]
    records = [older, newer, *unchanged, future]
    graph = transfer.LocalVersionGraph({i: row | {"group": "docker", "document": "docker_compose"}
                                        for i, row in enumerate(records)})

    class Engine:
        def attempt(self, demand, visible, snapshot, *_):
            assert set(demand) == {"id", "question", "archive", "arrival", "deadline"}
            assert set(visible) == {("docker/compose/0", "1.0"), ("docker/compose/0", "2.0")}
            return dict(frontier=snapshot, charges={}, approved=None, reason="retrieval_miss")

    label = dict(aliases=["New option"], support_sets=[[citation(newer)]], provenance="independent",
                 stream_after=[unchanged[1]["source_id"], "2.0"])
    question = dict(id="q", question="What changed in Docker Compose 2.0?", category="change", group="private", archive=True)
    result = transfer_case(records, question, "New option", Engine(), ARMS["B"], LIMITS, replay.NS,
                           stream=True, annotation=label, version_graph=graph)
    assert result["version_graph"]["intent"] == "change"
    assert result["version_graph"]["routed_chunks"] == 2 and result["version_graph"]["change_pairs"] == 1
    visible = {(row["source_id"], row["revision"]): row for row in records if row != future}
    selected, route = graph.route("What is the latest Docker Compose version you know of?", visible)
    assert route["intent"] == "versions" and set(selected) == {("docker/compose/0", "2.0")}


def test_public_transfer_cutoff_hides_future_version_hints():
    current = source("doc", "1.0", "Current option.", "2023-01-01")
    future = source("doc", "2.0", "Future option.", "2023-02-01")
    seen = []

    def attempt(demand, visible, snapshot, *_):
        seen.append((demand, sorted(visible)))
        return dict(frontier=snapshot, charges={}, approved=None, reason="retrieval_miss")

    args = (dict(id="q", question="Was it available in 2.0?", category="availability", archive=True),
            None, SimpleNamespace(attempt=attempt), ARMS["B"], LIMITS, replay.NS)
    scope = {"stream_after": ["doc", "1.0"]}
    for corpus in ([current], [current, future]):
        result = transfer_case(corpus, *args, stream=True, version_filter=True, public_scope=scope)
        assert result["version_filter"] == []
    assert seen[0] == seen[1] and seen[0][1] == [("doc", "1.0")]


def test_versionqa_report_replays_matched_upstream_artifact(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    raw.mkdir()
    for name in ("evaluation.csv", "chunks.parquet", "audit_sample.csv", "final_labels.csv"):
        (raw / name).write_text(name, encoding="utf-8")
    record = source("docker_compose/compose/0", "2.0", "New option.", "2023-02-01")
    question = dict(id="q", question="What does Docker Compose 2.0 say?", category="content", archive=True)
    monkeypatch.setattr(transfer, "versionqa_inputs", lambda *_: (
        [record], [question], {"q": "New option"}, {"chunk": record | {"group": "docker", "document": "docker_compose"}}, {}))
    monkeypatch.setattr(transfer, "versionqa_audit", lambda *_: {})
    upstream = tmp_path / "external.json"
    write_json(upstream, dict(revision=transfer.VERSIONRAG_REVISION, index_ns=30,
        data={name: file_hash(raw / name) for name in ("evaluation.csv", "chunks.parquet")},
        models=dict(generation="upstream-reader", embeddings="upstream-embedder"),
        rows=[dict(id="q", answer="New option", wall_ns=20, input_tokens=10, output_tokens=2)]))
    engine = SimpleNamespace(attempt=lambda demand, visible, snapshot, *_:
                             dict(frontier=snapshot, charges={}, approved=None, reason="retrieval_miss"))
    run = tmp_path / "run"
    out = run / "B08a-Software"
    registration = dict(primary=dict(fixed="full100", deadline_ns=replay.NS), caps=LIMITS)
    receipt = transfer.versionqa_panel(raw, out, engine, registration, legal=False, count=1, versionrag_results=upstream)
    assert receipt["coverage_reason"] == "strict labels unavailable for static, stream"
    assert len(receipt["rows"]) == 10
    write_json(run / "matrix.json", [dict(id=out.name, status="partial")])
    report = tmp_path / "report"
    campaign_report(run, report)
    tables = json.loads((report / "summary.json").read_bytes())["tables"]
    assert len(tables["local_version_graph"]) == 2
    match, = tables["published_versionrag"]
    assert match["native_exact"] == match["matched_questions"] == 1 and match["input_tokens"] == 10
    (out / "published-versionrag.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="VersionRAG comparison inputs changed"):
        campaign_report(run, tmp_path / "tampered-report")


@pytest.mark.parametrize("domain", ["software", "legal"])
def test_public_versionqa_finishes_all_serving_before_opening_scoring_truth(tmp_path, monkeypatch, domain):
    from prima_act.benchmarks import approved_campaign, versionqa_sources

    raw = tmp_path / "raw"
    raw.mkdir()
    for name in ("evaluation.csv", "chunks.parquet", "audit_sample.csv", "final_labels.csv"):
        (raw / name).write_text(name, encoding="utf-8")
    legal = domain == "legal"
    group = "data_protection_act_2018" if legal else "docker_compose"
    version = "2023-02-01" if legal else "2.0"
    lineage = "ukpga/2018/12" if legal else "software:docker_compose"
    record = source(f"{group}/0", version, "New option.", "2023-02-01")
    question = dict(id="q", question=f"What does the source at {version} say?", category="content", archive=True)
    metadata = {"chunk": record | {"group": group, "document": group}}
    monkeypatch.setattr(transfer, "versionqa_corpus", lambda *_: ([record], metadata, Counter()))
    monkeypatch.setattr(transfer, "versionqa_audit", lambda *_: {})
    out = tmp_path / "run" / f"B08a-{domain.title()}"
    source_group = group if legal else group + "_releases"
    original_name = (f"corpus/{source_group}/snapshots/source.md" if legal else f"corpus/changelog/{source_group}/source.md")
    url = ("https://www.legislation.gov.uk/ukpga/2018/12/section/1/2023-02-01" if legal else "https://docs.docker.com")
    original = raw / "originals" / original_name
    original.parent.mkdir(parents=True)
    text = "prefix\nNew option.\n"
    original.write_bytes(text.encode())
    sources = raw / "originals/SOURCES.md"
    sources.write_bytes(f"| {source_group} | 1 | {url} |\n".encode())
    mapping = raw / "original-coordinates.json"
    write_json(mapping, dict(revision="fixture-release", source_inventory_sha256=file_hash(sources), license_inventory_sha256="fixture",
        documents={original_name: dict(
        sha256=file_hash(original), license="fixture-license", url=url, version=version)},
        chunks={"chunk": versionqa_sources.locate(text, record["text"]) | {"path": original_name, "version": version}}))
    monkeypatch.setattr(versionqa_sources, "verify_saved", lambda *_: dict(release="fixture-release", sha256=file_hash(mapping)))

    offline_replay = False
    partial_replay = False

    def queries(*_, include_truth=True):
        if include_truth:
            assert not partial_replay
            assert len(list((out / "traces").glob("*.json"))) == 10
            assert (out / "transfer-inference.json").is_file()
            return [question.copy()], {"q": "New option"}, Counter()
        if not offline_replay:
            assert not list((out / "traces").glob("*.json"))
            assert not (out / "transfer-inference.json").exists()
        return [question.copy()], {}, Counter()

    monkeypatch.setattr(transfer, "versionqa_questions", queries)
    engine = SimpleNamespace(attempt=lambda demand, visible, snapshot, *_: dict(frontier=snapshot, charges={},
        approved=dict(request=demand["id"], frontier=snapshot, answer="New option",
                      claims=["New option."], citations=[citation(record, 0, 3)]), reason="approved"))
    registration = dict(primary=dict(fixed="full100", deadline_ns=replay.NS), caps=LIMITS)
    result = transfer.versionqa_panel(raw, out, engine, registration, legal=legal, count=1, public_schedule={"q": {}})
    assert len(result["rows"]) == 10 and (out / "public-grid.json").exists()
    retained = out / "original-citations.json"
    projected = versionqa_sources.project_run(f"versionqa-{domain}", raw, out)
    assert projected["citation_status"] == {"exact": 10}
    assert projected["authority_status"] == {"bound": 10}
    assert result["original_citations_sha256"] == file_hash(retained) and json.loads(retained.read_bytes()) == projected
    settings = tmp_path / "registration.json"
    write_json(settings, registration)
    args = SimpleNamespace(command="versionqa", study_attestation_sha256="test", registration=settings,
                           count=1, annotations=None, dataset=raw, legal=legal, versionrag_results=None)
    exposure = dict(registry_sha256="registry", journal_sha256="journal",
                    panels={f"VersionQA {domain.title()}": {"frame_sha256": "frame"}})
    write_json(out / "exposure.json", approved_campaign.transfer_exposure_receipt(args, exposure))
    offline_replay = True
    rebuilt = approved_campaign.reproduce_transfer(out, args, exposure, {"q": {}}, tmp_path)
    assert rebuilt["status"] == "complete/audited" and rebuilt["cells"] == 10
    with pytest.raises(ValueError, match="approved schedule"):
        approved_campaign.reproduce_transfer(out, args, exposure, {"q": {"stream_after": ["document", "version"]}}, tmp_path)

    partial_replay = True
    partial = tmp_path / "interrupted-versionqa"
    scope = {"q": {}}
    prefix = approved_campaign.reproduce_transfer(partial, args, exposure, scope, tmp_path, complete=False)
    assert prefix["retained_cells"] == 0 and prefix["public_grid_sha256"] is None
    (partial / "traces").mkdir(parents=True)
    (partial / "public-grid.json").write_bytes((out / "public-grid.json").read_bytes())
    for row in result["rows"][:2]:
        path = row["trace_path"]
        (partial / path).write_bytes((out / path).read_bytes())
    prefix = approved_campaign.reproduce_transfer(partial, args, exposure, scope, tmp_path, complete=False)
    assert prefix["status"] == "partial/audited" and prefix["planned_cells"] == 10 and prefix["retained_cells"] == 2
    assert prefix["planned_cases"] == prefix["planned_families"] == 1
    assert [row["retained_offers"] for row in prefix["arms"]] == [1, 1] + [0] * 8
    with pytest.raises(ValueError, match="approved schedule"):
        approved_campaign.reproduce_transfer(partial, args, exposure, {"q": {"group": "other"}}, tmp_path, complete=False)
    write_json(out.parent / "matrix.json", [dict(id=out.name, status="partial")])
    campaign_report(out.parent, tmp_path / "report")
    tables = json.loads((tmp_path / "report" / "summary.json").read_bytes())["tables"]
    rows = tables["versionqa_original_coordinates"]
    assert all(row["codepoints"] == row["bytes"] == [7, 10] for row in rows) and len(rows) == 10
    assert {row["authority"]["lineage"] for row in rows} == {lineage}
    assert all(row["offered_pairs"] == row["missing_pairs"] == 1 for row in tables["transfer_paired"])
    (out / "receipt.json").rename(out / "fixture-completed-receipt.json")
    campaign_report(out.parent, tmp_path / "partial-report")
    rows = json.loads((tmp_path / "partial-report" / "summary.json").read_bytes())["tables"]["transfer_paired"]
    assert all(row["status"] == "PARTIAL" and row["strict_delta_bounds"] == [-1, 1] for row in rows)


def test_history_panel_retains_independent_prefix_and_distinguishes_abstention(tmp_path):
    item = dict(question_id="abc", question="What did I say at the end?", question_type="knowledge-update",
                question_date="2023/05/30 (Tue) 23:40", haystack_session_ids=["old", "new"],
                haystack_dates=["2023/05/20 (Sat) 02:21", "2023/05/21 (Sun) 02:21"],
                haystack_sessions=[[dict(role="user", content="Earlier")],
                                   [dict(role="user", content="Later", has_answer=True)]],
                answer_session_ids=["new"], answer="Later")
    raw = tmp_path / "history.json"
    write_json(raw, [item])
    oracle = tmp_path / "oracle.json"
    write_json(oracle, [item | {"question_date": "oracle timestamp syntax", "haystack_session_ids": ["new"]}])
    records, _, _, _ = history_inputs(item)
    annotation = tmp_path / "labels.json"
    write_json(annotation, {"abc": {"stream": dict(stream_after=["old:0", "1"], question="Was the new value given?",
                                                aliases=[], support_sets=[], provenance="independent")}})

    class Engine:
        def attempt(self, demand, visible, snapshot, *_):
            if snapshot:
                assert set(visible) == {("old:0", "1")}
                assert demand["question"] == "Was the new value given?"
                return dict(frontier=snapshot, charges={}, approved=None, reason="verifier_rejected",
                            reader=[{"text": '{"answer":"UNKNOWN","claims":[],"citations":[]}'}])
            assert set(visible) == {(row["source_id"], row["revision"]) for row in records}
            return dict(frontier=snapshot, charges={}, approved=None, reason="retrieval_miss")

    out = tmp_path / "run" / "B08b"
    registration = dict(primary=dict(fixed="full100", deadline_ns=replay.NS), caps=LIMITS)
    result = history_panel(raw, out, Engine(), registration, count=1, annotations=annotation, upstream=["abc"], oracle=oracle)
    assert result["strict_offers"] == {"static": 0, "stream": 1}
    for row in result["rows"]:
        trace = json.loads((out / row["trace_path"]).read_bytes())
        if row["track"] == "stream":
            assert trace["rows"][0]["attempts"][0]["frontier"] == 1
            assert row["abstained"] and row["native_normalized_exact"] is None and row["session_recall"] is None
        else:
            assert not row["abstained"] and row["native_normalized_exact"] is False
    write_json(out.parent / "matrix.json", [dict(id="B08b", status="partial")])
    report = tmp_path / "report"
    campaign_report(out.parent, report)
    tables = json.loads((report / "summary.json").read_bytes())["tables"]
    bound, = tables["history_oracle_bound"]
    assert bound["oracle_context_session_recall"] == 1 and bound["oracle_sessions"] == 1 and bound["cleaned_sessions"] == 2
    table = tables["transfer"]
    assert all(row["replication_offers"] == 1 for row in table)
    assert all(row["abstention_precision"] == row["abstention_recall"] == 1 for row in table if row["track"] == "stream")
    invalid = tmp_path / "invalid.json"
    write_json(invalid, {"abc": {"stream": dict(stream_after=["old:0", "1"], aliases=["Later"],
                                               support_sets=[[citation(records[1])]], provenance="independent")}})
    rejected = tmp_path / "rejected"
    with pytest.raises(ValueError, match="invalid independent transfer label"):
        history_panel(raw, rejected, Engine(), registration, count=1, annotations=invalid)
    assert not tuple((rejected / "traces").glob("*.json"))

    scope = {"abc": {"stream_after": ["old:0", "1"], "question": "Was the new value given?"}}
    for index, labels in enumerate((annotation, None)):
        result = history_panel(raw, tmp_path / f"public-history-{index}", Engine(), registration,
                               count=1, annotations=labels, public_schedule=scope)
        assert [row["stream_after"] for row in result["rows"]] == [None, None, ["old:0", "1"], ["old:0", "1"]]
        assert result["strict_offers"]["stream"] == int(labels is not None)
        for row in result["rows"]:
            trace = json.loads((tmp_path / f"public-history-{index}" / row["trace_path"]).read_bytes())
            assert row["id"] == "abc" and trace["rows"][0]["id"] == digest(encode(["longmemeval-public-v1", "abc"]))


def test_history_preserves_two_offers_in_one_approved_family(tmp_path):
    from prima_act.benchmarks import approved_campaign

    item = dict(question_id="q1", question="What was said?", question_type="knowledge-update",
                question_date="2023/05/30 (Tue) 23:40", haystack_session_ids=["shared"],
                haystack_dates=["2023/05/20 (Sat) 02:21"],
                haystack_sessions=[[dict(role="user", content="Earlier")]], answer_session_ids=["shared"], answer="Earlier")
    raw = tmp_path / "history.json"
    write_json(raw, [item, item | {"question_id": "q2"}])
    engine = SimpleNamespace(attempt=lambda demand, visible, snapshot, *_:
                             dict(frontier=snapshot, charges={}, approved=None, reason="retrieval_miss"))
    registration = dict(primary=dict(fixed="full100", deadline_ns=replay.NS), caps=LIMITS)
    scope = {key: {"group": "shared-family"} for key in ("q1", "q2")}
    out = tmp_path / "run" / "B08b"
    result = history_panel(raw, out, engine, registration, count=2, public_schedule=scope)
    assert result["histories"] == 2 and len(result["rows"]) == 8
    assert {row["group"] for row in result["rows"]} == {"shared-family"}
    assert json.loads((out / "census.json").read_bytes())["groups"] == 1
    write_json(out.parent / "matrix.json", [dict(id="B08b", status="partial")])
    campaign_report(out.parent, tmp_path / "report")
    summary = json.loads((tmp_path / "report" / "summary.json").read_bytes())
    assert {row["known_groups"] for row in summary["tables"]["transfer"]} == {1}
    settings = tmp_path / "registration.json"
    write_json(settings, registration)
    args = SimpleNamespace(command="history", study_attestation_sha256="test", registration=settings,
                           count=2, annotations=None, exposure=None, dataset=raw, oracle=None)
    exposure = dict(registry_sha256="registry", journal_sha256="journal", panels={"LongMemEval": {"frame_sha256": "frame"}})
    write_json(out / "exposure.json", approved_campaign.transfer_exposure_receipt(args, exposure))
    rebuilt = approved_campaign.reproduce_transfer(out, args, exposure, scope, tmp_path)
    assert rebuilt["status"] == "complete/audited" and rebuilt["cells"] == 8
    assert all(row["independent_groups"] == 1 and row["strict_delta_bounds"] == [-1, 1] for row in rebuilt["pairs"])
    partial = tmp_path / "interrupted-history"
    (partial / "traces").mkdir(parents=True)
    (partial / "public-grid.json").write_bytes((out / "public-grid.json").read_bytes())
    for row in result["rows"][:5]:
        path = row["trace_path"]
        (partial / path).write_bytes((out / path).read_bytes())
    prefix = approved_campaign.reproduce_transfer(partial, args, exposure, scope, tmp_path, complete=False)
    assert (prefix["planned_cases"], prefix["planned_families"], prefix["planned_cells"], prefix["retained_cells"]) == (2, 1, 8, 5)
    assert [row["retained_offers"] for row in prefix["arms"]] == [2, 1, 1, 1]
    full_prefix = approved_campaign.reproduce_transfer(out, args, exposure, scope, tmp_path, complete=False)
    assert full_prefix["inference_sha256"] == file_hash(out / "transfer-inference.json")
    path = partial / result["rows"][4]["trace_path"]
    trace = json.loads(path.read_bytes())
    trace["rows"][0]["outcome"] = "invented"
    path.write_bytes(encode(trace))
    with pytest.raises(ValueError, match="terminal metadata differs"):
        approved_campaign.reproduce_transfer(partial, args, exposure, scope, tmp_path, complete=False)
    result["rows"][0]["published"] = True
    (out / "receipt.json").write_bytes(encode(result))
    with pytest.raises(ValueError, match="outputs differ"):
        approved_campaign.reproduce_transfer(out, args, exposure, scope, tmp_path)
    result["rows"][0]["published"] = False
    result["rows"][0]["group"] = "invented-family"
    (out / "receipt.json").write_bytes(encode(result))
    with pytest.raises(ValueError, match="splits a public family"):
        campaign_report(out.parent, tmp_path / "bad-report")
    result["rows"][0]["group"] = "shared-family"
    result["rows"][0]["published"] = True
    (out / "receipt.json").write_bytes(encode(result))
    with pytest.raises(ValueError, match="endpoint contradicts"):
        campaign_report(out.parent, tmp_path / "bad-publication")


def test_paired_bootstrap_and_power_keep_cluster_denominators():
    rows = [dict(block=block, delta=1, weight=1) for block in ("a", "a", "b")]
    ci = bootstrap_cluster(rows, draws=20)
    assert ci["ci95"] == [1, 1] and ci["clusters"] == 2
    assert binomial_upper(0, 512) == pytest.approx(0.005834, abs=0.00001)
    assert binomial_upper(1, 512) > binomial_upper(0, 512)
    assert power(0.20, 1024)["approximate_required"] == 1737


def test_scoped_transfer_bounds_include_a_known_side_of_a_missing_pair():
    rows = [dict(id=identity, group="one-family", arm=arm, track=track,
                 strict={"success": success} if success is not None else None)
            for track in ("static", "stream")
            for identity, arm, success in (("a", "B", False), ("a", "C", True), ("b", "B", True), ("b", "C", None))]
    for row in transfer.scoped_transfer_pairs(rows):
        assert row["offered_pairs"] == 2 and row["matched"] == row["missing_pairs"] == row["wins"] == 1
        assert row["independent_groups"] == 1 and row["strict_delta"] is None
        assert row["observed_strict_delta"] == 1 and row["strict_delta_bounds"] == [0, 0.5]


@pytest.mark.parametrize("valid_truth", [True, False])
def test_legacy_secondary_defers_truth_until_the_whole_grid_is_sealed(tmp_path, monkeypatch, valid_truth):
    from prima_act.benchmarks import secondary

    prepared = tmp_path / "prepared"
    prepared.mkdir()
    write_json(prepared / "corpus.public.json", [])
    write_json(prepared / "final.public.json", {"units": []})
    truth = prepared / "final.truth.json"
    write_json(truth, {"units": []})
    model = {"device": "cpu"}
    registration = dict(status="frozen", model=model, secondary={"count": 1},
                        data={path.name: file_hash(path) for path in prepared.iterdir()})
    if not valid_truth:
        truth.write_bytes(b"changed")
    calls = []
    specs = [dict(key=arm, block="fixture", seed=17, worker="registered", settings={}, arm_name=arm) for arm in ("B", "C")]
    monkeypatch.setattr(secondary, "select_units", lambda *args, **kwargs: [])
    monkeypatch.setattr(secondary, "experiment_specs", lambda *_: specs)

    def capture(path, *_):
        calls.append(path.name)
        path.mkdir()
        write_json(path / "sealed.json", {})

    def labels(_):
        assert calls == ["B", "C"]
        calls.append("truth")
        return None

    monkeypatch.setattr(secondary, "materialize_cell", capture)
    monkeypatch.setattr(secondary, "wiki_labels", labels)
    monkeypatch.setattr(secondary, "score_cell", lambda *_, **__: dict(rows=[dict(queue_ns=0, terminal_ns=1)],
        successes=0, offered=1, goodput_per_second=0, producer_admission_lag_ns=[], failure_counts={}))
    serving = SimpleNamespace(worker=SimpleNamespace(provenance=model))
    output = tmp_path / "run"
    if valid_truth:
        assert secondary.run_secondary("B09", prepared, registration, output, serving)["cells"] == 2
        assert calls == ["B", "C", "truth"]
    else:
        with pytest.raises(ValueError, match="secondary truth changed"):
            secondary.run_secondary("B09", prepared, registration, output, serving)
        assert calls == ["B", "C"] and not (output / "receipt.json").exists()


@pytest.mark.parametrize(("card", "cell_count"), [("B07", 12), ("B09", 18), ("B10", 11), ("B11", 10)])
def test_protected_score_replay_regenerates_the_grid_and_bounded_missingness(tmp_path, card, cell_count):
    from prima_act.benchmarks import approved_campaign, secondary

    initial = source("p", "1", "Profile is P1.", "2022-01-01")
    changed = source("p", "2", "Profile is P2.", "2023-01-01")
    prepared = tmp_path / "prepared"
    prepared.mkdir()
    write_json(prepared / "corpus.public.json", [initial])
    write_json(prepared / "final.public.json", {"units": [dict(id="p", group="p", initial=initial, edit=changed,
                                                               question="What is the profile?")]})
    write_json(prepared / "final.truth.json", {"units": [dict(id="p", provenance="fixture", labels=[
        dict(aliases=[answer], support_sets=[[citation(record)]]) for answer, record in (("P1", initial), ("P2", changed))])]})
    registered = dict(status="frozen", model={"device": "cpu"}, seeds=[17], reference_rate=1000, caps=LIMITS,
                      data={path.name: file_hash(path) for path in prepared.iterdir()}, secondary={"count": 1},
                      primary=dict(fixed="full100", rate=1000, deadline_ns=10_000_000, bootstrap_draws=24,
                                   contrast=["C", "B"], count=1, block_size=1))
    registration = tmp_path / "registration.json"
    write_json(registration, registered)
    engine = SimpleNamespace(worker=SimpleNamespace(provenance=registered["model"]), prepare_cell=lambda _: None,
        attempt=lambda demand, visible, snapshot, *_: dict(frontier=snapshot, dense_pool=sorted(visible),
                    charges={}, approved=None, reason="fixture_decline"))
    out = tmp_path / "captured"
    args = SimpleNamespace(card=card, prepared=prepared, registration=registration, alternate_models=None)
    if card == "B07":
        cells.run_primary(prepared, registered, out, engine)
        verify = approved_campaign.reproduce_historical_primary
    else:
        secondary.run_secondary(card, prepared, registered, out, engine)
        verify = approved_campaign.reproduce_secondary
    replayed = verify(out, args, complete=True)
    assert replayed["cells"] == replayed["planned_cells"] == cell_count
    if card == "B07":
        assert replayed["statistics"]["contrast"]["observed_pairs"] == 3
        pending = next(row for row in json.loads((out / "grid.json").read_bytes()) if row["arm_name"] == "C")
        (out / pending["key"]).rename(tmp_path / "interrupted-primary")
        partial = verify(out, args, complete=False)
        assert partial["cells"] == cell_count - 1 and partial["statistics"]["contrast"]["observed_pairs"] == 2
        assert partial["statistics"]["contrast"]["offered_pairs"] == 3
        (tmp_path / "interrupted-primary").rename(out / pending["key"])
    else:
        assert sum(row["audited_offers"] for row in replayed["arms"].values()) == cell_count
    if card == "B10":
        grid = json.loads((out / "grid.json").read_bytes())
        absent = next(row for row in grid if row["arm_name"] == "000")
        (out / absent["key"]).rename(tmp_path / "interrupted-cell")
        partial = verify(out, args, complete=False)
        assert partial["cells"] == cell_count - 1 and partial["planned_cells"] == cell_count
        assert partial["arms"]["000"].get("audited_offers", 0) == 0
        lower, upper = partial["retrieval_x_retry"]["bounds"]
        assert lower < upper
    receipt = out / "receipt.json"
    saved = json.loads(receipt.read_bytes())
    saved["cells"][0]["goodput"] += 1
    receipt.write_bytes(encode(saved))
    if card == "B10":
        (tmp_path / "interrupted-cell").rename(out / absent["key"])
    with pytest.raises(ValueError, match="rebuilt scores"):
        verify(out, args, complete=True)


def test_power_requires_empirical_support_for_the_target_gain():
    for discordance in (0, 0.029):
        result = power(discordance, 1024)
        assert result["status"] == "inconclusive"
        assert result["powered"] is False
        assert result["approximate_required"] is None
        assert result["approximate_detectable"] is None
    boundary = power(0.03, 1024)
    assert boundary["status"] == "projected" and boundary["powered"]
    ordinary = power(0.20, 1024)
    assert ordinary["status"] == "projected" and not ordinary["powered"]
    assert ordinary["approximate_required"] == 1737


def test_inconclusive_pilot_freezes_for_estimation_and_reports_archived_assumptions(tmp_path, monkeypatch):
    model = {"device": "cpu"}
    pilot = tmp_path / "pilot"
    pilot.mkdir()
    write_json(pilot / "pilot.json", dict(model=model, data={}, caps=LIMITS, service_rate=1,
                                        selected_fixed="fixed64", primary_deadline_ns=100, primary_rate=1))
    calibration = tmp_path / "calibration.json"
    write_json(calibration, {"model": model})
    races = tmp_path / "races.json"
    write_json(races, dict(matrix_conditions=270, stress={"offered": 2048}, witnesses={"strict_recovered": True}))
    names = ("corpus.public.json", "final.public.json", "final.truth.json", "development.public.json",
             "development.truth.json", "calibration.public.json", "exposure.json")
    for name in names:
        write_json(tmp_path / name, {})
    write_json(tmp_path / "census.json", dict(hashes={name: file_hash(tmp_path / name) for name in names},
                                           counts={"final": 128}))
    monkeypatch.setattr(registration_module, "audit_pilot", lambda *_a, **_kw: {"discordance": 0})
    monkeypatch.setattr(registration_module, "audit_calibration", lambda *_a, **_kw:
                        dict(gate_passed=True, upper95=0.01, fallback=None))
    archive = tmp_path / "registration.json"
    options = dict(study="test", approved_by="operator", code_revision="a" * 40, count=128, race_gate=races)
    with pytest.raises(ValueError, match="no_observed_disagreement"):
        registration_module.freeze(tmp_path, pilot, calibration, archive, **options)
    assert not archive.exists()
    receipt = registration_module.freeze(tmp_path, pilot, calibration, archive, estimation_only=True, **options)
    design = json.loads(archive.read_bytes())
    assert design["inference"] == "estimation_only"
    assert receipt["power"] == design["power"]
    write_json(tmp_path / "matrix.json", [])
    campaign_report(tmp_path, tmp_path / "report", archive)
    assert json.loads((tmp_path / "report" / "summary.json").read_bytes())["power"] == design["power"]

    support = dict(decision_rule="guarded-v2", minimum_independent_blocks=30, available_independent_blocks=43, simulation_sha256="1" * 64)
    confirmation = tmp_path / "frozen-capture" / "registration.json"
    with pytest.raises(ValueError, match="independently justified range"):
        registration_module.freeze(tmp_path, pilot, calibration, confirmation, decision_support=support, **options)
    (tmp_path / "census.json").write_bytes(encode(dict(hashes={name: file_hash(tmp_path / name) for name in names}, counts={"final": 300})))
    monkeypatch.setattr(registration_module, "audit_pilot", lambda *_a, **_kw: {"discordance": 0.031})
    registration_module.freeze(tmp_path, pilot, calibration, confirmation, decision_support=support, **(options | {"count": 300}))
    assert json.loads(confirmation.read_bytes())["primary"]["decision_support"] == support
    from prima_act.benchmarks.approved_campaign import reproduce_historical_freeze

    args = SimpleNamespace(prepared=tmp_path, pilot=pilot, calibration=calibration, study="test", approved_by="operator",
                           count=300, design_effect=1.0, estimation_only=False, race_gate=races, alternate_models=None,
                           natural_public=None, natural_truth=None, natural_review_manifest_sha256=None)
    approved = dict(source_revision="a" * 40, verified_decision_support=support)
    replay = reproduce_historical_freeze(confirmation.parent, args, approved, None, tmp_path)
    assert replay["status"] == "frozen/audited" and replay["registration_sha256"] == file_hash(confirmation)
    args.study = "substituted"
    with pytest.raises(ValueError, match="registration differs"):
        reproduce_historical_freeze(confirmation.parent, args, approved, None, tmp_path)


def test_primary_plans_paired_schedules_before_serving(tmp_path, monkeypatch):
    records = [source(f"item{i}", "1", "Old value", "2022-01-01") for i in range(4)]
    units = [dict(id=row["source_id"], group=f"entity{i}", question=f"What is value {i}?", initial=row,
                  edit=source(row["source_id"], "2", "New value", "2023-01-01")) for i, row in enumerate(records)]
    write_json(tmp_path / "corpus.public.json", records)
    write_json(tmp_path / "final.public.json", {"units": units})
    write_json(tmp_path / "final.truth.json", {"units": []})
    model = {"device": "cpu"}
    registered = dict(status="frozen", model=model, caps=LIMITS,
                      primary=dict(contrast=["C", "B"], count=4, block_size=2, fixed="fixed64", rate=2, deadline_ns=replay.NS),
                      expected=dict(primary_repeats=[17, 29, 43], primary_demands=60),
                      data={path.name: file_hash(path) for path in tmp_path.iterdir()})
    engine = SimpleNamespace(worker=SimpleNamespace(provenance=model))
    out = tmp_path / "B07"

    def stop_before_serving(*_):
        raise RuntimeError("fixture stops before serving")

    monkeypatch.setattr(cells, "materialize_cell", stop_before_serving)
    with pytest.raises(RuntimeError, match="fixture stops before serving"):
        cells.run_primary(tmp_path, registered, out, engine)
    grid = json.loads((out / "grid.json").read_bytes())
    assert len(grid) == 30
    verify_primary_grid(grid, registered)
    grid[1]["demands"][0]["arrival"] += 1
    with pytest.raises(ValueError, match="vary the planned offers or updates"):
        verify_primary_grid(grid, registered)


def test_primary_uses_frozen_mixture_instead_of_observed_stratum_sizes():
    cells = []
    for i in range(4):
        stratum = "stable" if i == 0 else "edited"
        for arm in ("B", "C"):
            published = i == 0 and arm == "C"
            row = dict(id=f"d{i}", group=f"g{i}", stratum=stratum, success=published, published=published,
                       fresh=True if published else None, timely=True if published else None)
            cells.append(dict(block=str(i), seed=17, arm=arm, rows=[row]))
    result = paired_primary(cells, mixture={"stable": 0.5, "edited": 0.5}, draws=20)
    assert result["contrast"]["point"] == pytest.approx(0.5)
    assert result["strata"]["edited"]["C"]["offered"] == 3
    ratio = bootstrap_cluster([dict(block="unmeasured", delta=1, weight=1, denominator=0)], draws=20)
    assert ratio["point"] is None and ratio["upper95"] is None and ratio["undefined_draws"] == 20


def test_primary_v3_merges_shared_histories_and_bounds_unresolved_truth():
    cells = []
    for block, group, stratum in (("one", "linked", "early"), ("two", "linked", "late"), ("three", "separate", "late")):
        for arm in ("B", "C"):
            success = (block, arm) in {("one", "C"), ("two", "B")}
            ambiguous = (block, arm) == ("two", "C")
            published = success or ambiguous
            row = dict(id=block, group=group, stratum=stratum, success=success, published=published, ambiguous=ambiguous,
                       fresh=True if published else None, timely=True if published else None,
                       reader_cuda_stream_ns=20 if arm == "B" else 16)
            cells.append(dict(block=block, seed=17, arm=arm, rows=[row]))
    result = paired_primary(cells, mixture={"early": 0.6, "late": 0.4}, draws=32,
                            efficiency={"measure": "reader_cuda_stream_ns", "yield_margin": -0.01, "ratio_ceiling": 0.85})
    contrast = result["contrast"]
    assert contrast["bounds"] == pytest.approx([0.4, 0.6]) and contrast["equal_block_bounds"] == [0, 0.25]
    assert contrast["point"] is None and contrast["ci95"] is None and contrast["clusters"] == 2
    assert (contrast["offered_pairs"], contrast["observed_pairs"], result["wins"], result["ties"]) == (3, 2, 1, 1)
    assert result["mcnemar_p"] is None and result["semantic_harm"] == 0 and result["ambiguous_publications"] == 1
    assert result["efficiency"]["cost_ratio"]["point"] == pytest.approx(0.8) and not result["efficiency"]["supported"]
    with pytest.raises(ValueError, match="lineage crosses primary"):
        paired_primary(cells, draws=32, analysis="guarded-v2")


def test_report_preserves_an_interrupted_cell_bound(tmp_path):
    run = tmp_path / "run"
    cell = run / "B07" / "0000-17-B"
    cell.mkdir(parents=True)
    (run / "matrix.json").write_bytes(encode([dict(id="B07", status="failed")]))
    (cell.parent / "grid.json").write_bytes(encode([dict(key=cell.name, demands=[{"id": "x"}, {"id": "y"}])]))
    terminals = cell / "partial-terminals"
    terminals.mkdir()
    write_json(terminals / (digest(encode("x")) + ".json"), {"id": "x", "artifact": None})
    output = tmp_path / "report"
    summary = campaign_report(run, output)
    assert summary == dict(benchmarks={"B07": "failed"}, cells=1, exhibits=[])
    assert "incomplete,1,0,1" in (output / "exhibits/cells.csv").read_text()
    write_json(terminals / (digest(encode("new")) + ".json"), {"id": "new", "artifact": None})
    with pytest.raises(ValueError, match="interrupted terminal differs from its planned offer"):
        campaign_report(run, tmp_path / "substituted")


def test_interrupted_registered_primary_reports_paired_bounds_from_public_terminals(tmp_path):
    run = tmp_path / "run"
    primary = run / "B07"
    primary.mkdir(parents=True)
    write_json(run / "matrix.json", [dict(id="B07", status="partial")])
    frozen = dict(status="frozen", caps=LIMITS, primary=dict(fixed="full100", block_size=3, count=3, rate=10**9, deadline_ns=10),
                  expected=dict(primary_repeats=[17], primary_demands=12))
    registration = run / "registration.json"
    write_json(registration, frozen)
    demands = [dict(id=f"d{i}", group=f"family{i}", arrival=i, deadline=i + 10) for i in range(1, 4)]
    grid = [dict(key=f"one-17-{arm}", block="one", seed=17, arm_name=arm, arm=ARMS[arm], caps=LIMITS,
                 corpus_sha256="a" * 64, registration_sha256=digest(encode(frozen)), events=[], demands=demands)
            for arm in ("A", "B", "C", "D")]
    write_json(primary / "grid.json", grid)
    for arm in ("B", "C"):
        target = primary / f"one-17-{arm}" / "partial-terminals"
        target.mkdir(parents=True)
        for demand in demands[:2]:
            write_json(target / (digest(encode(demand["id"])) + ".json"), demand | {
                "artifact": "recorded publication" if arm == "C" and demand["id"] == "d2" else None})
    report = tmp_path / "report"
    assert "primary" not in campaign_report(run, report, registration)
    result, = json.loads((report / "summary.json").read_bytes())["tables"]["primary_partial"]
    assert result["truth_join"] == "UNJOINED" and result["terminal_records"] == 4
    assert (result["observed_pairs"], result["offered_pairs"]) == (1, 3)
    assert result["strict_yield_delta_bounds"] == pytest.approx([-1 / 3, 2 / 3])


def test_public_report_separates_development_comparisons_from_deferred_primary(tmp_path):
    data = tmp_path / "Dev-B07"
    data.mkdir()
    receipt = data / "quick-receipt.json"
    load = dict(arm="C", offered=16, successes=7, seed=17)
    write_json(receipt, dict(purpose="development_only", elapsed_seconds=30,
                             cells=[dict(key="000-C", block="000", load=load)]))
    write_json(tmp_path / "matrix.json", [
        dict(id="B07", status="deferred"),
        dict(id="Dev-B07", status="complete/audited", artifact_scope="run",
             artifact="Dev-B07/quick-receipt.json", sha256=file_hash(receipt)),
    ])
    report = tmp_path / "report"
    campaign_report(tmp_path, report)
    summary = json.loads((report / "summary.json").read_bytes())
    assert summary["primary"] is None and summary["deferred"] == ["B07"]
    assert summary["scope"] == "exploratory_development" and not summary["independent_review"]
    assert summary["tables"]["development_cells"] == [dict(stage="Dev-B07", cell="000-C", block="000", **load)]
    assert (report / "exhibits/development_panels.csv").is_file()
    assert (report / "exhibits/development_cells.csv").is_file()


def test_report_rechecks_portable_stage_artifacts_and_worker_times(tmp_path):
    run = tmp_path / "moved-run"
    registration = run / "inputs" / "Registration" / "design.json"
    registration.parent.mkdir(parents=True)
    write_json(registration, {"status": "frozen"})
    logs = run / "logs"
    logs.mkdir()
    output = logs / "ModelCheck.stdout.log"
    output.write_text("measured", encoding="utf-8")
    resources = logs / "ModelCheck.resources.jsonl"
    workers = [dict(device="cpu", compute_ns=dict(index_cpu_ns=3_000_000_000, reader_cuda_stream_ns=0)),
               dict(device="cuda", compute_ns=dict(generate_cpu_ns=1_000_000_000, reader_cuda_stream_ns=2_000_000_000)),
               dict(controller_cpu_ns=500_000_000)]
    resources.write_bytes(b"".join(encode(row) + b"\n" for row in workers))
    census = run / "census.json"
    write_json(census, {})
    preparation = run / "preparation.json"
    write_json(preparation, {"census_sha256": file_hash(census)})

    def stage(identity, artifact, **fields):
        return dict(id=identity, artifact_scope="run", artifact=artifact.relative_to(run).as_posix(),
                    status="complete/audited", sha256=file_hash(artifact), **fields)

    ledger = run / "matrix.json"
    rows = [stage("Registration", registration), stage("ModelCheck", output, argv=[r"D:\old-machine\python.exe"],
            worker_resources_sha256=file_hash(resources), controller_cpu_seconds=0.5,
            worker_operation_cpu_seconds=4, reader_cuda_stream_seconds=2), stage("Prepare", preparation),
            stage("Prepared-Census", census)]
    write_json(ledger, rows)
    report = run / "report"
    campaign_report(run, report)
    original = (report / "summary.json").read_bytes()
    assert json.loads(original)["registration_sha256"] == file_hash(registration)
    rows.append(stage("Report", report / "summary.json"))
    ledger.write_bytes(encode(rows))
    regenerated = tmp_path / "regenerated"
    campaign_report(run, regenerated)
    assert (regenerated / "summary.json").read_bytes() == original
    assert (regenerated / "exhibits/stages.csv").read_bytes() == (report / "exhibits/stages.csv").read_bytes()
    old_pin = rows[3]["sha256"]
    census.write_bytes(b"[]")
    rows[3]["sha256"] = file_hash(census)
    ledger.write_bytes(encode(rows))
    with pytest.raises(ValueError, match="archived WikiFactDiff census differs"):
        campaign_report(run, tmp_path / "different-census")
    census.write_bytes(b"{}")
    rows[3]["sha256"] = old_pin
    rows[1]["reader_cuda_stream_seconds"] = 3
    ledger.write_bytes(encode(rows))
    with pytest.raises(ValueError, match="stage resource totals differ"):
        campaign_report(run, tmp_path / "invalid-times")
    rows[1]["reader_cuda_stream_seconds"] = 2
    ledger.write_bytes(encode(rows))
    output.write_text("substituted", encoding="utf-8")
    with pytest.raises(ValueError, match="stage artifact differs from the matrix: ModelCheck"):
        campaign_report(run, tmp_path / "substituted-output")


@pytest.mark.parametrize(("substitute_offer", "message"), [
    (True, "score denominator does not reconcile"),
    (False, "receipt differs from sealed inputs and score"),
])
def test_report_rejects_substituted_offers_and_arms(tmp_path, substitute_offer, message):
    run = tmp_path / "run"
    stage = run / "B07"
    cell = stage / "0000-17-B"
    cell.mkdir(parents=True)
    spec = dict(key=cell.name, block="0000", seed=17, arm_name="B", demands=[{"id": "original"}])
    write_json(run / "matrix.json", [dict(id="B07", status="complete/audited")])
    write_json(stage / "grid.json", [spec])
    write_json(cell / "inputs.json", spec)
    write_json(cell / "trace.json", {})
    write_json(cell / "audit.json", {})
    files = {name: file_hash(cell / name) for name in ("inputs.json", "trace.json", "audit.json")}
    write_json(cell / "sealed.json", dict(status="complete/audited", inputs_sha256=files["inputs.json"], files=files))
    rows = [dict(id="replacement" if substitute_offer else "original", success=True)]
    write_json(cell / "score.json", dict(offered=1, successes=1, rows=rows, goodput_per_second=1))
    write_json(stage / "receipt.json", {"cells": [dict(key=cell.name, block="0000", seed=17, arm="C",
        offered=1, rows=rows, goodput=1, seal_sha256=file_hash(cell / "sealed.json"))]})
    with pytest.raises(ValueError, match=message):
        campaign_report(run, tmp_path / "report")


def test_primary_report_uses_paid_cuda_intervals_and_frozen_decision(tmp_path):
    run = tmp_path / "run"
    stage = run / "B07"
    design = dict(inference="superiority_then_efficiency_then_transfer", model={"device": "cuda"},
                  expected={"primary_demands": 4}, primary=dict(bootstrap_draws=32, bootstrap_seed=9, point_gain=0.05,
                      mixture={"stable": 1}, efficiency=dict(measure="reader_cuda_stream_ns", yield_margin=-0.01,
                                                            ratio_ceiling=0.85)))
    stage.mkdir(parents=True)
    registration = tmp_path / "registration.json"
    write_json(registration, design)
    write_json(run / "matrix.json", [dict(id="B07", status="complete/audited")])
    grid, cells = [], []
    for i in range(2):
        demand = dict(id=f"d{i}", group=f"g{i}", stratum="stable")
        window = (i + 1) * replay.NS
        for arm, times in (("B", (20, 80)), ("C", (30, 40))):
            key = f"{i}-17-{arm}"
            cell = stage / key
            cell.mkdir()
            spec = dict(key=key, block=str(i), seed=17, arm_name=arm, demands=[demand],
                        registration_sha256=digest(encode(design)))
            grid.append(spec)
            write_json(cell / "inputs.json", spec)
            write_json(cell / "trace.json", dict(observation_window_ns=window,
                       rows=[dict(id=demand["id"], attempts=[dict(reader=[{"cuda_stream_ns": elapsed}]) for elapsed in times])]))
            write_json(cell / "audit.json", {})
            files = {name: file_hash(cell / name) for name in ("inputs.json", "trace.json", "audit.json")}
            write_json(cell / "sealed.json", dict(status="complete/audited", inputs_sha256=files["inputs.json"], files=files))
            rows = [dict(demand, success=True, published=True, fresh=True, timely=True, used={}, failures=[])]
            write_json(cell / "score.json", dict(offered=1, successes=1, rows=rows, goodput_per_second=replay.NS / window))
            cells.append(dict(key=key, block=str(i), seed=17, arm=arm, offered=1, rows=rows, goodput=replay.NS / window,
                              seal_sha256=file_hash(cell / "sealed.json")))
    write_json(stage / "grid.json", grid)
    write_json(stage / "receipt.json", {"cells": cells})
    report_path = tmp_path / "report"
    campaign_report(run, report_path, registration)
    result = json.loads((report_path / "summary.json").read_bytes())
    primary = result["primary"]
    assert primary["contrast"]["draws"] == 32 and primary["contrast"]["seed"] == 9
    assert primary["efficiency"]["cost_ratio"]["point"] == pytest.approx(0.7)
    assert primary["contrast"]["ci95"] is None
    assert not primary["efficiency"]["supported"] and not primary["useful_gain"]
    assert all(row["goodput_per_second"] == pytest.approx(2 / 3) for row in result["tables"]["primary"])
    historical = tmp_path / "historical"
    campaign_report(run, historical, registration, historical_analysis=True)
    assert json.loads((historical / "summary.json").read_bytes())["primary"]["efficiency"]["supported"]


def test_two_blocks_and_semantic_harm_cannot_support_a_primary_claim():
    ties = []
    wins = []
    for i in range(2):
        for arm, cost in (("B", 100), ("C", 80)):
            success = dict(id=str(i), group=str(i), published=True, fresh=True, timely=True, success=True,
                           complete=True, correct=True, reader_cuda_stream_ns=cost)
            miss = dict(success, published=False, fresh=None, timely=None, success=False, complete=None, correct=None)
            ties.append(dict(arm=arm, block=str(i), seed=17, rows=[success]))
            wins.append(dict(arm=arm, block=str(i), seed=17, rows=[success if arm == "C" else miss]))
    assert paired_primary(wins, draws=40, analysis="historical-v1")["useful_gain"]
    assert not paired_primary(wins, draws=40)["useful_gain"]
    efficiency = dict(measure="reader_cuda_stream_ns", yield_margin=-0.01, ratio_ceiling=0.85)
    assert paired_primary(ties, draws=40, efficiency=efficiency, analysis="historical-v1")["efficiency"]["supported"]
    assert not paired_primary(ties, draws=40, efficiency=efficiency)["efficiency"]["supported"]
    ties[1]["rows"][0].update(success=False, correct=False)
    harmful = paired_primary(ties, draws=40)
    assert harmful["invalid_strict_certifications"] == 0 and harmful["semantic_harm"] == 1


def test_secondary_grids_reconcile_the_registered_offers():
    units = [dict(id=f"q{i}", group=f"q{i}", question="What is the profile?",
                  edit=source(f"q{i}", "2", "P2", "2023-01-01")) for i in range(128)]
    registration = dict(primary=dict(fixed="fixed64", rate=7, deadline_ns=500_000_000),
                        reference_rate=10, caps=LIMITS)
    load = experiment_specs("B09", units, registration, 128)
    assert sum(len(spec["demands"]) for spec in load) == 6912
    ablations = experiment_specs("B10", units, registration, 128)
    assert sum(len(spec["demands"]) for spec in ablations if len(spec["arm_name"]) == 3) == 3072
    assert all(spec["arm"]["strict"] for spec in ablations)
    assert sum(len(spec["demands"]) for spec in ablations if spec["arm_name"].startswith("matched_")) == 768
    assert all(spec["arm"]["retrieval"] == "fixed64" and not spec["arm"]["retry"]
               for spec in ablations if spec["arm_name"].startswith("matched_"))
    robust = experiment_specs("B11", units, registration, 128)
    assert {"reference", "paraphrase", "reduced_context", "update_burst", "sparse_changes"} | CORPUS_CONTROLS == {
        spec["arm_name"] for spec in robust}


def test_robustness_rebuilds_controlled_corpora_for_offline_audit(tmp_path, monkeypatch):
    units = [dict(id=f"q{i}", group=f"g{i}", question=f"What is the profile of member {i}?",
                  initial=source(f"q{i}", "1", f"Member {i} | profile | P1", "2022-01-01"),
                  edit=source(f"q{i}", "2", f"Member {i} | profile | P2", "2023-01-01")) for i in range(8)]
    corpus = [unit["initial"] for unit in units]
    registration = dict(primary=dict(fixed="fixed64", rate=200, deadline_ns=250_000_000),
                        caps=LIMITS, seeds=[17])
    specs = {spec["arm_name"]: spec for spec in experiment_specs("B11", units, registration, 8)}
    reference = specs["reference"]
    sparse = specs["sparse_changes"]
    assert [(edit["id"], edit["arrival"]) for edit in reference["events"]] == [
        (edit["id"], edit["arrival"]) for edit in sparse["events"]]
    assert sum(edit["record"]["source_id"].startswith("q") for edit in sparse["events"]) == 1
    duplicates = cell_corpus(specs["duplicate_passages"], corpus)
    twins = cell_corpus(specs["version_twins"], corpus)
    tail = cell_corpus(specs["decisive_tail"], corpus)
    assert all(dup["sha256"] == original["sha256"] and dup["source_id"] != original["source_id"]
               for dup, original in zip(duplicates[8:], corpus, strict=True))
    assert all(twin["text"] == "Archived copy. " + original["text"] for twin, original in zip(twins[8:], corpus, strict=True))
    assert len(tail) == len(corpus) + 8 * 72 and all("profile of member" in extra["text"] for extra in tail[8:])

    unicode = specs["unicode_support"]
    stressed = cell_corpus(unicode, corpus)
    unicode["corpus_sha256"] = digest(encode(stressed))
    def truth(demand, latest, eligible):
        return dict(aliases=["P1"], support_sets=[[citation(corpus[0])]])

    first = stressed[0]
    label = cell_labels(unicode, truth)(unicode["demands"][0], {"q0": first}, {("q0", "1"): first})
    span = label["support_sets"][0][0]
    assert span["start"] > 0 and span["text"] == corpus[0]["text"] and valid_citation(span, {("q0", "1"): first})
    assert all("🧭" in event["record"]["text"] for event in unicode["events"] if event["record"]["source_id"].startswith("q"))
    long = cell_corpus(specs["long_support"], corpus)[0]
    label = cell_labels(specs["long_support"], truth)(unicode["demands"][0], {"q0": long}, {("q0", "1"): long})
    assert label["support_sets"] == [[citation(long)]] and len(long["text"]) > 3_000

    class Engine:
        def prepare_cell(self, records):
            assert records == stressed

        def attempt(self, demand, visible, snapshot, *_):
            return dict(frontier=snapshot, dense_pool=sorted(visible), approved=None, charges={}, reason="fixture_decline")

    path = tmp_path / "cell"
    corpus_path = tmp_path / "corpus.json"
    labels_path = tmp_path / "truth.json"
    write_json(corpus_path, corpus)
    write_json(labels_path, {"units": [dict(id=unit["id"], provenance="source",
        labels=[dict(aliases=[answer], support_sets=[[citation(unit[version])]])
                for version, answer in (("initial", "P1"), ("edit", "P2"))]) for unit in units]})
    materialize_cell(path, unicode, stressed, Engine())
    for command, extra in (("audit-cell", []), ("score-cell", ["--truth", str(labels_path)])):
        monkeypatch.setattr(sys, "argv", ["benchmarks", command, "--cell", str(path), "--corpus", str(corpus_path), *extra])
        benchmark_cli.main()
    assert json.loads((path / "score.json").read_bytes())["offered"] == 8


@pytest.mark.parametrize("damage", [
    None, "missing seal", "missing member", "incomplete hashes", "changed bytes",
    "partial status", "wrong input binding", "changed audit with matching hash",
])
@pytest.mark.parametrize("command", ["audit-cell", "score-cell"])
def test_public_cell_commands_require_a_replayed_seal(tmp_path, monkeypatch, damage, command):
    path = tmp_path / "cell"
    corpus_path = tmp_path / "corpus.json"
    labels_path = tmp_path / "truth.json"
    record = source("miss", "1", "Evidence", "2022-01-01")
    records = [record]
    write_json(corpus_path, records)
    write_json(labels_path, {"units": [dict(id="miss", provenance="fixture",
        labels=[dict(aliases=["Evidence"], support_sets=[[citation(record)]])])]})
    spec = dict(demands=[dict(id="miss", lineage="miss", group="g", question="Question?", arrival=0, deadline=0)],
                events=[], arm=ARMS["B"], caps=LIMITS, corpus_sha256=digest(encode(records)))

    def unexpected_attempt(*args):
        pytest.fail("exact deadline equality must miss before any model attempt")

    seal = materialize_cell(path, spec, records, SimpleNamespace(prepare_cell=lambda _: None, attempt=unexpected_attempt))
    if damage == "missing seal":
        (path / "sealed.json").unlink()
        (path / "audit.json").unlink()
    elif damage == "missing member":
        (path / "audit.json").unlink()
    elif damage == "incomplete hashes":
        del seal["files"]["audit.json"]
    elif damage == "changed bytes":
        (path / "trace.json").write_bytes((path / "trace.json").read_bytes() + b" ")
    elif damage == "partial status":
        seal["status"] = "incomplete"
    elif damage == "wrong input binding":
        seal["inputs_sha256"] = "0" * 64
    elif damage == "changed audit with matching hash":
        (path / "audit.json").write_bytes(encode({}))
        seal["files"]["audit.json"] = file_hash(path / "audit.json")
    if damage not in (None, "missing seal"):
        (path / "sealed.json").write_bytes(encode(seal))

    extra = ["--truth", str(labels_path)] if command == "score-cell" else []
    monkeypatch.setattr(sys, "argv", ["benchmarks", command, "--cell", str(path), "--corpus", str(corpus_path), *extra])
    if damage is None:
        benchmark_cli.main()
        if command == "score-cell":
            score = json.loads((path / "score.json").read_bytes())
            assert (score["offered"], score["successes"]) == (1, 0)
    else:
        with pytest.raises(SystemExit) as exc:
            benchmark_cli.main()
        assert exc.value.code == 1
        assert not (path / "score.json").exists()


def test_load_metrics_count_queue_expiries_and_unsuccessful_terminals():
    history = [dict(kind=kind, time=at, **fields) for kind, at, fields in (
        ("offer", 10, {"demand": "a"}), ("dequeue", 12, {"demand": "a"}),
        ("edit_offered", 15, {"event": "e"}), ("accepted", 17, {"event": "e"}),
        ("offer", 20, {"demand": "b"}), ("offer", 30, {"demand": "c"}),
        ("applied", 32, {"event": "e"}), ("dequeue", 35, {"demand": "b"}),
        ("dequeue", 51, {"demand": "c"}),
    )]
    terminals = [dict(id="a", terminal_at=34, attempts=[dict(started_at=12, checked_at=33)], outcome="published"),
                 dict(id="b", terminal_at=51, attempts=[dict(started_at=35, checked_at=50)], outcome="deadline"),
                 dict(id="c", terminal_at=52, attempts=[], outcome="expired_in_queue")]
    rows = [dict(id=identity, success=identity == "a", offer_lag_ns=1, queue_ns=queued, terminal_ns=elapsed)
            for identity, queued, elapsed in (("a", 2, 25), ("b", 15, 32), ("c", 21, 23))]
    stats = load_metrics(dict(arm_name="C", seed=17, settings={}),
                         dict(rows=rows, successes=1, producer_admission_lag_ns=[2],
                              failure_counts={"deadline": 1, "expired_in_queue": 1}),
                         dict(history=history, rows=terminals, observation_window_ns=50))
    assert (stats["queue_p50_ns"], stats["queue_p95_ns"], stats["queue_peak"]) == (15, 21, 2)
    assert (stats["terminal_p50_ns"], stats["success_terminal_p50_ns"], stats["service_p95_ns"]) == (25, 25, 21)
    assert stats["misses"] == stats["competing_outcomes"] == stats["terminal_after_observation"] == 2
    assert stats["expired_before_start"] == 1 and stats["admission_drops"] == 0
    assert stats["edit_admission_p95_ns"] == 2 and stats["edit_visibility_p95_ns"] == 17


def test_factorial_scores_each_paired_toggle_and_its_paid_work():
    arms = [f"{i:03b}" for i in range(8)] + ["no_graph", "matched_sham", "matched_recheck"]
    cells = [dict(arm=arm, block="0", seed=17, rows=[dict(id="a", group="g", success=arm in {"101", "111", "matched_recheck"},
                 used={"pairs": 100 if arm.startswith("0") else 64})]) for arm in arms]
    effects, interaction = factorial_contrasts(cells, draws=32, seed=123)
    indexed = {row["toggle"]: row for row in effects}
    retrieval = indexed["adaptive_retrieval"]
    assert (retrieval["wins"], retrieval["losses"], retrieval["ties"], retrieval["yield_delta"]) == (2, 0, 2, 0.5)
    assert retrieval["cost_delta_per_offer_pairs"] == -36
    assert indexed["correction_recheck"]["yield_delta"] == 0
    assert indexed["strict_retry"]["yield_delta"] == 0.5 and indexed["no_graph"]["losses"] == 1
    assert indexed["matched_verification"]["wins"] == 1 and indexed["matched_verification"]["cost_delta_per_offer_pairs"] == 0
    assert interaction["point"] == 1 and interaction["seed"] == 123
    with pytest.raises(ValueError, match="incomplete factorial pairing"):
        factorial_contrasts(cells[:-1])


def test_connected_factorial_bounds_unknown_scores_and_keeps_same_history_together():
    from prima_act.benchmarks.secondary import FACTORIAL_ANALYSIS

    arms = [f"{i:03b}" for i in range(8)] + ["no_graph", "matched_sham", "matched_recheck"]
    cells = [dict(arm=arm, block=block, seed=17, rows=[dict(id=f"offer-{block}", group="shared-history",
                  success=arm in {"101", "111", "matched_recheck"}, used={"pairs": 100 if arm.startswith("0") else 64})])
             for block in ("early", "late") for arm in arms]
    effects, interaction = factorial_contrasts(cells, draws=32, analysis=FACTORIAL_ANALYSIS)
    assert effects[0]["ci95_lower"] is None and effects[0]["clusters"] == 1 and effects[0]["yield_delta"] == 0.5
    assert interaction["point"] == 1 and interaction["ci95"] is None
    changed = next(cell["rows"][0] for cell in cells if cell["block"] == "late" and cell["arm"] == "101")
    changed.update(success=False, published=True, ambiguous=True, fresh=True, timely=True)
    effects, interaction = factorial_contrasts(cells, draws=32, analysis=FACTORIAL_ANALYSIS)
    retrieval = effects[0]
    assert (retrieval["wins"], retrieval["losses"], retrieval["ties"]) == (3, 0, 4)
    assert retrieval["audited_pairs"] == 7 and retrieval["pairs"] == 8
    assert retrieval["yield_delta"] is None and retrieval["yield_delta_bounds"] == [0.375, 0.5]
    assert retrieval["cost_audited_pairs"] == 8 and retrieval["cost_delta_per_offer_pairs"] == -36
    assert interaction["bounds"] == [0.75, 1] and interaction["bootstrap_draws_run"] == 0


def test_report_links_robustness_loss_to_retained_cells(tmp_path):
    run, out = tmp_path / "run", tmp_path / "report"
    stage = run / "B11"
    stage.mkdir(parents=True)
    write_json(run / "matrix.json", [dict(id="B11", status="partial")])
    demand = dict(id="d", lineage="d", group="g", stratum="in_flight", arrival=2, deadline=10)
    grid, cells = [], []
    for arm, success in (("reference", True), ("update_burst", False), ("second_model", True)):
        path = stage / arm
        path.mkdir()
        spec = dict(key=arm, arm_name=arm, block="0", seed=17, demands=[demand], settings={}, caps={"prompt_tokens": 10})
        if arm == "second_model":
            spec.update(settings={"changed_role": "reader"}, model={"manifest_sha256": "a" * 64})
        grid.append(spec)
        write_json(path / "inputs.json", spec)
        pool = [["d", "1"]] if success else [[f"other{i}", "1"] for i in range(70)] + [["d", "1"]]
        attempt = dict(dense_pool=pool)
        if arm == "reference":
            attempt["reader"] = [dict(prompt="Evidence and question", input_tokens=9)]
        write_json(path / "trace.json", dict(rows=[dict(id="d", attempts=[attempt])]))
        write_json(path / "audit.json", {})
        files = {name: file_hash(path / name) for name in ("inputs.json", "trace.json", "audit.json")}
        write_json(path / "sealed.json", dict(status="complete/audited", inputs_sha256=files["inputs.json"], files=files))
        outcome = "published" if success else "stale_frontier"
        rows = [dict(id="d", group="g", success=success, terminal_ns=4 if success else 7,
                     outcome=outcome, failures=[] if success else [outcome])]
        write_json(path / "score.json", dict(rows=rows, successes=int(success), offered=1, goodput_per_second=int(success)))
        cells.append(dict(key=arm, arm=arm, block="0", seed=17, rows=rows, offered=1, goodput=int(success),
                          seal_sha256=file_hash(path / "sealed.json")))
    write_json(stage / "grid.json", grid)
    prompts = [dict(row, alternate_tokens=11) for row, _ in reference_prompts(stage, cells)]
    write_json(stage / "receipt.json", dict(cells=cells, tokenizer=dict(alternate_manifest_sha256="a" * 64, rows=prompts)))
    campaign_report(run, out)
    tables = json.loads((out / "summary.json").read_bytes())["tables"]
    row, = [row for row in tables["robustness_slices"] if row["arm"] == "update_burst"]
    assert row["stratum"] == "in_flight" and row["yield_delta"] == -1 and row["losses"] == 1
    witness, = tables["robustness_witnesses"]
    assert (witness["reference_cell"], witness["alternate_cell"], witness["demand"]) == ("reference", "update_burst", "d")
    assert witness["alternate_outcome"] == "stale_frontier" and witness["terminal_delta_ns"] == 3
    assert witness["reference_dense_rank"] == 1 and witness["alternate_dense_rank"] == 71
    retrieval, = [row for row in tables["robustness_retrieval_slices"] if row["arm"] == "update_burst"]
    assert retrieval["reference_rank"] == "ranks_1_64" and retrieval["alternate_rank"] == "ranks_65_100"
    tokenizer, = tables["robustness_tokenizer"]
    assert tokenizer["prompts"] == tokenizer["alternate_over_cap"] == 1 and tokenizer["mean_token_delta"] == 2


def test_wikimedia_capture_keeps_parent_chain_attribution_and_cached_bytes(tmp_path, monkeypatch):
    start, end = "2023-01-01T00:00:00Z", "2023-01-01T00:00:02Z"
    frame = tmp_path / "frame.json"
    write_json(frame, dict(project="en.wikipedia.org", acceleration=10, blocks=[
        dict(id="one", page_ids=[10], origin_timestamp=start, end_timestamp=end)]))

    def revision(identity, parent, timestamp, content):
        return dict(revid=identity, parentid=parent, timestamp=timestamp,
                    slots={"main": {"contentmodel": "wikitext", "content": content}})

    pages = []

    def remote(request, timeout):
        params = parse_qs(urlparse(request.full_url).query)
        pages.append(params)
        assert request.headers["User-agent"] == "BenchmarkBot/1.0 (test)" and params["pageids"] == ["10"]
        response = {}
        if params["rvdir"] == ["older"]:
            assert params["rvstart"] == ["2022-12-31T23:59:59Z"]
            assert "rvcontinue" not in params
            rows = [revision(1, 0, "2022-12-31T23:59:00Z", "Before\n")]
            response["continue"] = {"continue": "||", "rvcontinue": "older-history-unneeded"}
        elif "rvcontinue" not in params:
            assert params["rvend"] == ["2023-01-01T00:00:01Z"]
            rows = [revision(2, 1, start, "An intermediate edit"), revision(3, 2, start, None)]
            response["continue"] = {"continue": "||", "rvcontinue": "next"}
        else:
            rows = [revision(4, 3, start, "After\n")]
        response["query"] = dict(pages=[dict(pageid=10, title="Fixture", revisions=rows)])
        reply = BytesIO(compress(encode(response)))
        reply.headers = {"Content-Encoding": "gzip"}
        return reply

    monkeypatch.setattr(wikimedia, "urlopen", remote)
    out = tmp_path / "cache"
    receipt = wikimedia.collect(frame, out, "BenchmarkBot/1.0 (test)")
    assert wikimedia.collect(frame, out, "BenchmarkBot/1.0 (test)") == receipt and len(pages) == 3
    assert receipt["exclusions"] == {"same_second": 1, "unavailable_wikitext": 1}
    assert receipt["retained_edits"] == receipt["retained_pages"] == 1 and receipt["observed_edits"] == 3
    public = json.loads((out / "public-template.json").read_bytes())
    assert public["excluded_revisions"]["3"]["parent_id"] == "2"
    edit, = public["trace_blocks"][0]["events"]
    assert edit["parent_id"] == "3" and edit["record"]["text"] == "After\n"
    manifest = out / "source-manifest.json"
    assert public["provenance"]["source_manifest_sha256"] == file_hash(manifest)
    last = json.loads(manifest.read_bytes())["pages"]["10"]["revisions"][-1]
    assert last["href"].endswith("oldid=4") and last["source_sha256"] == edit["record"]["sha256"]
    manifest.write_bytes(b"{}")
    with pytest.raises(ValueError, match="cached Wikimedia capture differs"):
        wikimedia.collect(frame, out, "BenchmarkBot/1.0 (test)")


def test_natural_replay_validates_original_time_and_regenerates_paired_tables(tmp_path, monkeypatch):
    from prima_act.benchmarks import __main__ as benchmark_cli
    from prima_act.benchmarks.natural_review import (REVIEW_MANIFEST, approved_inputs, authorized_inputs,
                                                   validate_reviews, verify_natural_inputs)
    from prima_act.benchmarks.quick_panels import natural_sample_plan, run_natural

    origin = "2023-01-01T00:00:00Z"
    before = source("page", "101", "Profile is P1.", "2022-12-31T23:59:00Z")
    after = source("page", "103", "Profile is P2.", origin)
    records = [before, *(source(f"z{i:02d}", str(200 + i), f"Distractor {i}.", before["effective_at"])
                         for i in range(99))]
    demand = dict(id="d", group="page", question="What is the profile?", arrival=0)
    edit = dict(id="edit", record=after, source_timestamp=origin, revision_id=103, parent_id=102)
    block = dict(id="one", origin_timestamp=origin, end_timestamp="2023-01-01T00:00:01Z",
                 records=records, demands=[demand], events=[edit])
    dataset = dict(provenance={"provider": "fixture"}, frame={"project": "test"}, capture_policy={"method": "fixture"},
                   renderer_sha256="a" * 64, acceleration=10, trace_blocks=[block],
                   excluded_revisions={"102": dict(source_id="page", parent_id=101, reason="excluded revert")})
    labels = {"d": dict(reference_source="page", provenance=dict(annotators=["one", "two"]),
                        by_revision={value["revision"]: dict(aliases=[answer], support_sets=[[citation(value)]])
                                     for value, answer in ((before, "P1"), (after, "P2"))})}
    public, truth = tmp_path / "public.json", tmp_path / "truth.json"
    attribution = tmp_path / "capture" / "source-manifest.json"
    attribution.parent.mkdir()
    write_json(attribution, {"page": "fixture attribution"})
    dataset["provenance"]["source_manifest_sha256"] = file_hash(attribution)
    write_json(public, dataset)
    write_json(truth, labels)
    registration = dict(status="frozen", caps=LIMITS, model={"fixture": True},
                        primary=dict(deadline_ns=250_000_000, fixed="full100", bootstrap_draws=24),
                        natural=dict(public_sha256=file_hash(public), truth_sha256=file_hash(truth)))
    capture = tmp_path / "approved-capture"
    capture.mkdir()
    manifest = capture / "source-manifest.json"
    write_json(manifest, {"frame_sha256": "f" * 64})
    template = capture / "public-template.json"
    write_json(template, dataset | {"provenance": {"source_manifest_sha256": file_hash(manifest)},
                                  "trace_blocks": [block | {"demands": []}]})
    write_json(capture / "receipt.json", {"public-template.json": file_hash(template),
                "source-manifest.json": file_hash(manifest), "frame_sha256": "f" * 64})
    packet = capture / "packet.json"
    write_json(packet, dict(schema=1, capture_sha256=file_hash(template), questions={"d": {
        "page": "page", "block": "one", "question": demand["question"],
        "revisions": {record["revision"]: {"source_sha256": record["sha256"]} for record in (before, after)}}}))
    decisions = {revision: row | {"status": "accept"} for revision, row in labels["d"]["by_revision"].items()}
    reviews = [dict(schema=1, reviewer=name, reviewed_utc=origin, packet_sha256=file_hash(packet),
                    decisions={"d": decisions}) for name in ("one", "two")]
    schedule = dict(schema=1, approved_by="operator", approved_utc=origin, packet_sha256=file_hash(packet),
                    demands=[{"candidate": "d", "arrival_ns": 0}])
    with pytest.raises(ValueError, match="whole reference history"):
        approved_inputs(capture, packet, reviews[:1], schedule, registration)
    inputs, cells = approved_inputs(capture, packet, reviews, schedule, registration)
    assert cells == 12
    assert json.loads(inputs["development-public.json"])["trace_blocks"][0]["demands"] == [demand]
    assert json.loads(inputs["development-truth.json"])["d"]["by_revision"] == labels["d"]["by_revision"]

    review_paths = [capture / f"{review['reviewer']}.json" for review in reviews]
    for path, review in zip(review_paths, reviews, strict=True):
        write_json(path, review)
    schedule_path, registration_path, approval_path = (capture / name for name in ("schedule.json", "registration.json", "approval.json"))
    write_json(schedule_path, schedule)
    write_json(registration_path, registration)
    approval = dict(schema=1, task="natural-development-v1", custodian="test custodian", approved_utc=origin,
        task_owner_sha256="a" * 64, inputs={"capture": file_hash(capture / "receipt.json"), "packet": file_hash(packet),
            "schedule": file_hash(schedule_path), "registration": file_hash(registration_path)},
        reviewers={name: dict(person_sha256=letter * 64, response_sha256=file_hash(path))
                   for name, letter, path in zip(("one", "two"), "bc", review_paths, strict=True)})
    write_json(approval_path, approval)
    authorized = (capture, packet, review_paths, schedule_path, registration_path, approval_path, file_hash(approval_path))
    approved, planned = authorized_inputs(*authorized)
    assert planned == 12
    original_schedule = schedule_path.read_bytes()
    schedule_path.write_bytes(original_schedule + b"\n")
    with pytest.raises(ValueError, match="different capture, packet, schedule or registration bytes"):
        authorized_inputs(*authorized)
    schedule_path.write_bytes(original_schedule)
    original_approval = approval_path.read_bytes()
    same_person = json.loads(original_approval)
    same_person["reviewers"]["two"]["person_sha256"] = same_person["reviewers"]["one"]["person_sha256"]
    approval_path.write_bytes(encode(same_person))
    with pytest.raises(ValueError, match="must identify independent people"):
        authorized_inputs(*authorized[:-1], file_hash(approval_path))
    approval_path.write_bytes(original_approval)
    natural_assets = tmp_path / "natural"
    natural_assets.mkdir()
    for name, data in approved.items():
        (natural_assets / name).write_bytes(data)
    trusted_import = file_hash(natural_assets / "development-review.json")
    assert verify_natural_inputs(natural_assets, trusted_import)["planned_cells"] == 12
    protected = tmp_path / "natural-estimation"
    protected.mkdir()
    protected_approval = capture / "protected-approval.json"
    disagreement = reviews[1] | {"decisions": {"d": decisions | {"103": {"status": "reject", "aliases": [], "support_sets": []}}}}
    review_paths[1].write_bytes(encode(disagreement))
    resolver = reviews[0] | {"reviewer": "third", "reviewed_utc": "2023-01-01T00:00:01Z", "decisions": {"d": {"103": decisions["103"]}}}
    resolver_path = capture / "third.json"
    write_json(resolver_path, resolver)
    assignments = {"d": {"reviewers": ["one", "two"], "adjudicator": "third"}}
    revisions = {("page", record["revision"]): record for record in (before, after)}
    census = validate_reviews(packet, revisions, [reviews[0], disagreement, resolver], assignments=assignments)
    assert census["revision_rows"] == {"consensus_accept": 1, "adjudicated_accept": 1}
    assert census["agreement"] == {"comparable": 2, "exact": 1, "disposition": 1}
    with pytest.raises(ValueError, match="whole reference history"):
        approved_inputs(capture, packet, [reviews[0], disagreement], schedule, registration, assignments=assignments)
    with pytest.raises(ValueError, match="adjudication needs two differing"):
        validate_reviews(packet, revisions, [*reviews, resolver], assignments=assignments)
    write_json(protected_approval, approval | {"task": "natural-estimation-v1", "schema": 2,
        "approved_utc": "2023-01-01T00:00:02Z", "assignments": assignments,
        "reviewers": approval["reviewers"] | {"two": {"person_sha256": "c" * 64, "response_sha256": file_hash(review_paths[1])},
                                             "third": {"person_sha256": "d" * 64, "response_sha256": file_hash(resolver_path)}}})
    protected_inputs, _ = authorized_inputs(capture, packet, [*review_paths, resolver_path], schedule_path, registration_path,
                                             protected_approval, file_hash(protected_approval))
    assert json.loads(protected_inputs["development-truth.json"])["d"]["provenance"]["adjudicated_revisions"] == {"103": "third"}
    for name, data in protected_inputs.items():
        (protected / name).write_bytes(data)
    review_path = protected / REVIEW_MANIFEST
    protected_pin = file_hash(review_path)
    approved_public, approved_truth = (protected / f"development-{key}.json" for key in ("public", "truth"))
    frozen = registration | {"study": "fixture", "natural_review_sha256": protected_pin,
                            "natural": {"public_sha256": file_hash(approved_public), "truth_sha256": file_hash(approved_truth)}}
    frozen_path = tmp_path / "frozen.json"
    write_json(frozen_path, frozen)
    worker_stub = tmp_path / "worker-stub"
    worker_stub.write_bytes(b"fixture only")
    args = SimpleNamespace(command="natural", public=approved_public, truth=approved_truth, registration=frozen_path,
                           library=worker_stub, device="cpu", source_manifest=None, study_attestation=None,
                           study_attestation_sha256=None, natural_review_manifest_sha256=protected_pin)
    operation = {"inputs": {key: file_hash(getattr(args, key)) for key in ("public", "truth", "registration", "library")},
                 "parameters": {"device": "cpu", "natural_review_manifest_sha256": protected_pin}}
    operation["inputs"]["worker_script"] = file_hash(Path(__file__).resolve().parents[1] / "tools/model_worker.py")
    approved_scope = dict(mode="estimation", scope=["B12"], plan=dict(id="fixture", operations={"natural": operation}))
    monkeypatch.setattr(benchmark_cli, "open_attestation", lambda *_: (approved_scope, tmp_path))
    monkeypatch.setattr(benchmark_cli, "attested_stage", lambda *_a, **_kw: {"identity_frame_sha256": "a" * 64})
    monkeypatch.setattr(benchmark_cli.subprocess, "check_output", lambda argv, **_: "1" * 40 if "rev-parse" in argv else b"")
    assert benchmark_cli.authorize_protected(args)[0] == approved_scope
    with pytest.raises(ValueError, match="invalid B12 review import"):
        benchmark_cli.authorize_protected(SimpleNamespace(**(vars(args) | {"public": natural_assets / approved_public.name,
            "truth": natural_assets / approved_truth.name, "natural_review_manifest_sha256": trusted_import})))
    with pytest.raises(ValueError, match="review import differs from the frozen"):
        frozen_path.write_bytes(encode(frozen | {"natural_review_sha256": "b" * 64}))
        benchmark_cli.authorize_protected(args)

    invalid = dict(dataset, trace_blocks=[dict(block, events=[dict(edit, arrival=1)])])
    with pytest.raises(ValueError, match="provider revision or timestamp"):
        natural_grid(invalid, labels, registration, file_hash(public))
    invalid = dict(dataset, excluded_revisions={})
    with pytest.raises(ValueError, match="parent is missing"):
        natural_grid(invalid, labels, registration, file_hash(public))
    assert natural_grid(dataset, None, registration, file_hash(public)) == natural_grid(dataset, labels, registration, file_hash(public))

    class Engine:
        worker = SimpleNamespace(provenance=registration["model"])

        def prepare_cell(self, records):
            assert len(records) == 100

        def attempt(self, demand, visible, snapshot, *_):
            assert not (self.output / "source-truth.json").exists()
            assert snapshot == 1 and ("page", "103") in visible
            assert set(demand) == {"id", "group", "question", "arrival", "deadline"}
            return dict(frontier=snapshot, dense_pool=sorted(visible), approved=None, charges={}, reason="fixture_decline")

    run = tmp_path / "run"
    stage = run / "B12"
    engine = Engine()
    engine.output = tmp_path / "quick-natural"
    quick_args = SimpleNamespace(stage_seconds=10, natural_mode="accelerated", source_block=None, count=1, out=engine.output)
    quick_design = SimpleNamespace(settings=lambda: dict(registration), rate=20)
    quick_receipt = run_natural(quick_args, {"data": tmp_path, "natural_review_manifest_sha256": trusted_import}, engine, quick_design)
    assert len(quick_receipt["cells"]) == 2 and (engine.output / "source-truth.json").is_file()
    state = dict(data=tmp_path, source_block=None, natural_review_manifest_sha256=trusted_import)
    combined = quick_args.__dict__ | dict(natural_modes=("natural", "accelerated"), stage_seconds=100)
    schedule = natural_sample_plan(SimpleNamespace(**combined), state, quick_design)
    assert len(schedule["admitted"]) == 4 and not schedule["omitted"]
    assert {row["mode"] for row in schedule["admitted"]} == {"natural", "accelerated"}
    denied = natural_sample_plan(SimpleNamespace(**(combined | {"stage_seconds": 1})), state, quick_design)
    assert len(denied["omitted"]) == 4 and not denied["admitted"]
    engine.output = stage
    assert natural_panel(public, truth, registration, stage, engine) == {"cells": 12, "offered": 12}
    write_json(run / "matrix.json", [dict(id="B12", status="partial")])
    out = tmp_path / "report"
    campaign_report(run, out)
    summary = json.loads((out / "summary.json").read_bytes())["tables"]
    assert {(row["track"], row["arm"], row["offered"], row["accepted_edits"]) for row in summary["natural_replay"]} == {
        (track, arm, 3, 3) for track in ("natural", "accelerated") for arm in ("B", "C")}
    assert all(row["ties"] == 3 and row["independent_blocks"] == 1 for row in summary["natural_contrast"])
    assert "1-demand" in json.loads((stage / "receipt.json").read_bytes())["coverage_reason"]
    assert file_hash(stage / "source-manifest.json") == file_hash(attribution)
    protected_run = tmp_path / "protected-run"
    engine.output = protected_run / "B12"
    assert natural_panel(approved_public, approved_truth, frozen, engine.output, engine,
                         review_manifest=review_path) == {"cells": 12, "offered": 12}
    assert file_hash(engine.output / "source-review.json") == protected_pin
    write_json(protected_run / "matrix.json", [dict(id="B12", status="partial")])
    campaign_report(protected_run, tmp_path / "protected-report")
    from prima_act.benchmarks.approved_campaign import reproduce_natural

    registration_file = tmp_path / "approved-registration.json"
    write_json(registration_file, frozen)
    audit_args = SimpleNamespace(public=approved_public, truth=approved_truth, registration=registration_file,
                                 natural_review_manifest_sha256=protected_pin)
    verified = reproduce_natural(engine.output, audit_args, complete=True)
    assert verified["cells"] == 12 and set(verified["tracks"]) == {"natural", "accelerated"}
    first = json.loads((engine.output / "grid.json").read_bytes())[0]
    first_cell = engine.output / first["key"]
    relocated = tmp_path / "interrupted-cell"
    first_cell.rename(relocated)
    partial = reproduce_natural(engine.output, audit_args, complete=False)
    assert partial["status"] == "partial/audited" and partial["cells"] == 11
    track = partial["tracks"][first["mode"]]
    assert track["planned_offers"] - track["audited_offers"] == 1
    relocated.rename(first_cell)
    (engine.output / "source-review.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="review import differs from the frozen"):
        reproduce_natural(engine.output, audit_args, complete=True)
    with pytest.raises(ValueError, match="review import differs from the frozen"):
        campaign_report(protected_run, tmp_path / "edited-protected-report")
    (stage / "source-truth.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="frozen digests"):
        campaign_report(run, tmp_path / "edited-report")


def test_correction_panel_preserves_support_sets_and_separates_natural_metrics(tmp_path):
    from prima_act.benchmarks import correction_io

    initial = source("lineage", "1", "Service | profile | a | b", "2022-01-01")
    edit = source("lineage", "2", "Service | profile | P2", "2023-01-01")
    unit = dict(id="lineage", group="source", initial=initial, edit=edit, question="What is the profile?")
    write_json(tmp_path / "development.public.json", {"units": [unit]})
    write_json(tmp_path / "development.truth.json", {"units": [dict(id="lineage", provenance="source",
        labels=[dict(aliases=[answer], support_sets=[[citation(record)]]) for record, answer in ((initial, "a | b"), (edit, "P2"))])]})
    candidate = dict(request="natural", frontier=0, answer="a | b", claims=[initial["text"]], citations=[citation(initial)])
    natural = tmp_path / "reviewed"
    natural.mkdir()
    write_json(natural / correction_io.CENSUS, {"approved": 1, "pending": {}})
    provenance = dict(packet_sha256="a" * 64, approval_sha256="b" * 64)
    correction_io.write_correction_import(natural, [dict(id="natural", group="n", provenance=provenance, records=[initial],
        question=unit["question"], deadline_ns=250_000_000, candidates=[candidate, candidate | {"answer": "unknown"}],
        correct=[True, False])], provenance["packet_sha256"], provenance["approval_sha256"])
    reviewed = correction_io.open_correction_import(natural, file_hash(natural / correction_io.CORRECTION_RECEIPT))

    class Engine:
        def confirm(self, question, candidates, records, arm, caps, tape):
            return candidates[0], dict(used={"work": 2}, observations=[dict(final=True, obligation="joint_entailment",
                                                                            candidate=0, passed=True, probabilities=[0.8])])

        def prepare_cell(self, records):
            assert records == [initial]

        def attempt(self, demand, visible, snapshot, *_):
            assert "correct" not in demand and "candidates" not in demand
            return dict(frontier=snapshot, dense_pool=sorted(visible), approved=None, charges={}, reason="fixture_decline")

    run = tmp_path / "run"
    receipt = correction_panel(tmp_path, run / "B06", Engine(), count=1, reviewed_natural=reviewed)
    controlled, native = (receipt["by_track"][track]["ordinary"] for track in ("controlled", "natural"))
    assert controlled["correct_publications"] == native["correct_publications"] == 1
    assert controlled["semantic_confusion"] == {"false_positive": 4, "true_positive": 1}
    missing = next(row for row in receipt["rows"] if row["perturbation"] == "missing_support")
    alternative = next(row for row in receipt["rows"] if row["perturbation"] == "correct_alternative")
    first, second = missing["candidates"]
    assert second["answer"] == "a | b" and len(second["citations"]) == 2 and first["citations"] == second["citations"][1:]
    assert alternative["candidates"][0]["citations"][0]["source_id"] != initial["source_id"]
    assert "1/200" in receipt["coverage_reason"]
    write_json(run / "matrix.json", [dict(id="B06", status="partial")])
    campaign_report(run, tmp_path / "report")
    table = json.loads((tmp_path / "report/summary.json").read_bytes())["tables"]
    assert len(table["confirmation"]) == 8 and len(table["confirmation_risk"]) == 40
    assert all(item["refusals"] == 0 for item in table["confirmation"])
    assert {item["arm"] for item in table["confirmation_timed"]} == {"ordinary", "recheck"}
    assert all(item["offered"] == item["outcome_fixture_decline"] == 1 for item in table["confirmation_timed"])

    diagnostic = tmp_path / "controlled-only"
    controlled = correction_panel(tmp_path, diagnostic, Engine(), count=1)
    assert audit_controlled_correction(tmp_path, diagnostic, 1) == controlled
    controlled["rows"][0]["proposal_labels"][0] = True
    (diagnostic / "receipt.json").write_text(json.dumps(controlled), encoding="utf-8")
    with pytest.raises(ValueError, match="differs from independent replay"):
        audit_controlled_correction(tmp_path, diagnostic, 1)


def test_secondary_switches_workers_without_overlap_and_changes_one_role(tmp_path, monkeypatch):
    base, candidate, registration = (tmp_path / name for name in ("base.json", "alternate.json", "registration.json"))
    spec = dict(device="cuda", dtype="float16", files={"model.safetensors": "reference"})
    manifest = dict(cpu_threads=4, models={role: spec for role in ("encoder", "reader", "reranker", "verifier")})
    different = dict(spec, files={"model.safetensors": "alternate"})
    changed = dict(manifest, models=manifest["models"] | {"reader": different})
    write_json(base, manifest)
    write_json(candidate, changed)
    write_json(registration, dict(secondary=dict(alternate_manifest_sha256=file_hash(candidate))))
    with pytest.raises(ValueError, match="exactly the reader or reranker"):
        alternate_factor(manifest, dict(changed, models=changed["models"] | {"reranker": different}))
    active, sequence = [], []

    @contextmanager
    def worker(args, path=None):
        path = path or args.models
        assert not active
        active.append(path)
        sequence.append(path)
        try:
            yield SimpleNamespace(provenance=dict(manifest_sha256=file_hash(path)))
        finally:
            assert active.pop() == path

    def run(card, prepared, study, out, reference, *, alternate_model, alternate_role, start_alternate):
        assert active == [base] and reference.worker.provenance["manifest_sha256"] == file_hash(base)
        assert alternate_role == "reader"
        alternate = start_alternate()
        assert active == [candidate] and alternate.worker.provenance == alternate_model
        return "done"

    monkeypatch.setattr(benchmark_cli, "serving_worker", worker)
    monkeypatch.setattr(benchmark_cli, "Native", lambda _: object())
    monkeypatch.setattr(benchmark_cli, "Serving", lambda worker, native: SimpleNamespace(worker=worker))
    monkeypatch.setattr(benchmark_cli, "run_secondary", run)
    args = SimpleNamespace(models=base, alternate_models=candidate, registration=registration, prepared=None,
                           out=tmp_path, library=None, card="B11")
    assert benchmark_cli.secondary_run(args) == "done"
    assert sequence == [candidate, base, candidate] and not active
    args.alternate_models = base
    with pytest.raises(ValueError, match="manifest differs from the frozen registration"):
        benchmark_cli.secondary_run(args)
    assert sequence == [candidate, base, candidate]
