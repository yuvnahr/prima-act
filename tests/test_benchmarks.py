import json
from collections import Counter

import pytest

from prima_act.benchmarks.data import COHORTS, citation, prepare_wiki, source
from prima_act.benchmarks.cells import materialize_cell, score_cell, verify_cell
from prima_act.benchmarks.components import hotpot_inputs, hotpot_metrics, judged_metrics
from prima_act.benchmarks.races import ARMS as RACE_ARMS, race
from prima_act.benchmarks.retrieval import rerank
from prima_act.benchmarks.serve import ARMS, LIMITS, Serving
from prima_act.benchmarks.statistics import binomial_upper, bootstrap_cluster, power
from prima_act.benchmarks.transfer import history_inputs, software_order
from prima_act.native import Native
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


def test_real_pool_fixed68_completes_and_budget_keeps_paid_only():
    dense = [float(100 - i) for i in range(100)]
    paid = []
    result = rerank(dense, list(range(100)), "fixed68", 68, lambda batch: [0] * len(batch), charged=paid.append)
    assert result["pairs"] == 68 and not result["incomplete"]
    assert list(map(len, paid)) == [32, 32, 4]
    result = rerank(dense, list(range(100)), "full100", 68, lambda batch: [0] * len(batch))
    assert result["pairs"] == 64 and result["incomplete"]


def test_post_encoding_deadline_and_retry_charge():
    trace = race("during_encode", 9, "relevant", 64, RACE_ARMS["strict_retry"])
    assert trace["rows"][0]["artifact"] is None and trace["rows"][0]["outcome"] == "deadline"
    trace = race("during_encode", 30, "relevant", 64, RACE_ARMS["strict_retry"])
    row, = trace["rows"]
    assert row["used"]["pairs"] == 64 and [attempt["accepted"] for attempt in row["attempts"]] == [1, 1]
    assert json.loads(row["artifact"])["answer"] == "P2"


def test_serving_charges_only_requested_pairs_and_uses_native_confirmation(tmp_path):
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
    audit = verify_cell(path, corpus, persist=False)
    assert audit["publications"] == 1
    def truth(demand, latest, _archive):
        return dict(aliases=["P1"], support_sets=[[citation(latest["000"])]])
    assert score_cell(path, corpus, truth)["successes"] == 1
    assert materialize_cell(path, case, corpus, Serving(model, native))["status"] == "complete/audited"


def test_beir_ranking_and_hotpot_unicode_offset_oracles():
    result = judged_metrics(["noise", "a"], {"a": 2, "b": 1})
    assert result["recall"] == 0.5 and result["mrr"] == 0.5 and result["ndcg"] < 0.5
    item = dict(context=[["Title", ["🧭 Café.", " Café."]]], supporting_facts=[["Title", 1]], answer="The Café")
    records, offsets, support = hotpot_inputs(item)
    assert support == [offsets["Title"][1]]
    assert support[0]["start"] == 7 and support[0]["text"] == " Café."
    matches = hotpot_metrics("café", {("Title", 1)}, item)
    assert matches["joint_em"] == matches["joint_f1"] == 1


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


def test_paired_bootstrap_and_power_keep_cluster_denominators():
    rows = [dict(block=block, delta=1, weight=1) for block in ("a", "a", "b")]
    ci = bootstrap_cluster(rows, draws=20)
    assert ci["ci95"] == [1, 1] and ci["clusters"] == 2
    assert binomial_upper(0, 512) == pytest.approx(0.005834, abs=0.00001)
    assert binomial_upper(1, 512) > binomial_upper(0, 512)
    assert power(0.20, 1024)["approximate_required"] == 1737
