from copy import deepcopy
from pathlib import Path

import pytest

from prima_act.audit import audit
from prima_act.diagnose import diagnose, summary
from prima_act.evidence import count, tokenizer
from prima_act._vendor.selector import prompt
from prima_act.native import Native
from prima_act.request import DENSE, IDS
from prima_act.run import run
from prima_act.wire import digest, encode, read_json

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config():
    return read_json((ROOT / "configs/smoke.json").read_bytes())


@pytest.fixture(scope="module")
def smoke(tmp_path_factory):
    path = tmp_path_factory.mktemp("fixture") / "run"
    run(read_json((ROOT / "configs/smoke.json").read_bytes()), path)
    return path


def read(path, name):
    return read_json((path / name).read_bytes())


def scenario(path, index):
    return read(path, f"scenario-{index}.json")


def test_stable_join_and_consecutive_full100(smoke):
    stable = scenario(smoke, 0)
    assert [row["result"] for row in stable["attempts"][0]] == ["certified"]
    assert [t["checked_at"] for t in stable["terminals"]] == [4, 8]
    assert all(t["frontier"] == 0 for t in stable["terminals"])
    assert not any(event["kind"] == "accepted" for event in stable["history"])
    first, comparison = (rows[0] for rows in stable["attempts"])
    assert first["retrieval"]["paid"] == 32 and comparison["retrieval"]["paid"] == 100
    assert [len(b["pairs"]) for b in comparison["retrieval"]["batches"]] == [32, 32, 32, 4]
    assert first["confirmation"]["observations"][0] == dict(
        candidate=0, channel="diagnostic", obligation="public-policy", passed=False)
    assert comparison["confirmation"]["observations"][:2] == [first["confirmation"]["observations"][0]] * 2
    assert first["confirmation"]["selected"] == 1
    wire = (smoke / "answer-0-0.json").read_bytes()
    value = read_json(wire)
    assert digest(wire) == "792cb3273d684e48a618e156852aee57b525a67a9f0d7393257348a7f48ea54a"
    assert value["answer"] == "P1"
    assert [(r["source_id"], r["version"], r["end"], r["text"]) for r in value["citations"]] == [
        ("1", "1", 24, "🧭 Service S uses tier A."), ("3", "1", 23, "Café Tier A permits P1.")]
    assert wire == first["candidates"][1]["wire"].encode()
    assert audit(smoke) == dict(scenarios=7, demands=8, published=3, missed=5,
                                schema=2, verification="fixture_replay")


def test_encoding_race_keeps_spent_work_and_deadline_tie(smoke):
    retry = scenario(smoke, 1)
    old, new = retry["attempts"][0]
    assert [(r["snapshot"], r["applied"], r["accepted"], r["check_at"], r["result"]) for r in (old, new)] == [
        (0, 0, 1, 4, "stale_frontier"), (1, 1, 1, 9, "certified")]
    assert [read_json(r["candidates"][1]["wire"])["answer"] for r in (old, new)] == ["P1", "P3"]
    assert old["confirmation"]["approved"] and new["confirmation"]["approved"]
    assert [(h["kind"], h["time"]) for h in retry["history"]
            if h["kind"] in {"offered", "accepted", "applied"}] == [
                ("offered", 3), ("accepted", 3), ("applied", 5)]
    terminal, = retry["terminals"]
    for key, charge in old["confirmation"]["used"].items():
        assert terminal["used"][key] == charge + new["confirmation"]["used"][key]
    assert terminal["used"]["pairs"] == 64
    assert (smoke / "answer-1-0.json").read_bytes() == new["candidates"][1]["wire"].encode()
    tie = scenario(smoke, 2)
    rejected, = tie["attempts"][0]
    miss, = tie["terminals"]
    assert rejected["confirmation"]["approved"] and rejected["accepted"] == 1
    assert rejected["check_at"] == miss["deadline"] == miss["checked_at"] == 4
    assert miss["reason"] == "deadline" and not miss["served"] and "file" not in miss


def test_retry_consumes_original_pair_cap(tmp_path, config):
    config["scenarios"] = [config["scenarios"][1]]
    config["caps"]["pairs"] = 32
    out = tmp_path / "run"
    run(config, out)
    item = scenario(out, 0)
    old, new = item["attempts"][0]
    assert old["result"] == "stale_frontier" and new["snapshot"] == 1
    assert new["remaining_before"]["pairs"] == 0 and new["retrieval"]["batches"] == []
    assert new["result"] == "prefix_incomplete"
    terminal, = item["terminals"]
    assert terminal["used"]["pairs"] == 32 and terminal["used"]["work"] == 10
    assert audit(out)["published"] == 0


def test_budget_denial_and_unsuccessful_search_have_distinct_ledgers(smoke):
    incomplete = scenario(smoke, 3)["attempts"][0][0]
    assert incomplete["retrieval"]["paid"] == 64 and incomplete["retrieval"]["target"] == 100
    assert incomplete["retrieval"]["incomplete"] and incomplete["result"] == "prefix_incomplete"
    assert "confirmation" not in incomplete
    for scenario_id, reason, denied, native_reason in (
            (4, "confirmation_budget", True, "work"), (5, "proposal_exhaustion", False, "")):
        item = scenario(smoke, scenario_id)
        attempt, = item["attempts"][0]
        report = attempt["confirmation"]
        assert attempt["result"] == item["terminals"][0]["reason"] == reason
        assert report["exhausted"] is denied and report["reason"] == native_reason
        assert report["used"]["work"] == 2 and report["used"]["applications"] == 0
        assert report["used"]["verifications"] == report["used"]["primitives"] == 1
        assert report["used"]["bytes"] > report["setup_bytes"] > 0


def test_search_charges_failed_child_and_applied_proposal_before_denial(tmp_path, config):
    text = "Café Tier A suggests P3."
    config["records"][2].update(text=text, sha256=digest(text.encode()))
    entry = config["scenarios"][0]
    demand = entry["demands"][0]
    entry["demands"] = [demand, demand | dict(id="after-apply-denial", deadline=20, caps={"work": 4})]
    config["scenarios"] = [entry]
    out = tmp_path / "search"
    run(config, out)
    failed, denied = (rows[0] for rows in scenario(out, 0)["attempts"])
    child = dict(parent=0, candidate=1, observation_index=1)
    assert failed["decision"] == "proposal_exhaustion"
    assert failed["confirmation"]["applied_proposals"] == [child]
    assert [o["candidate"] for o in failed["confirmation"]["observations"]] == [0, 1]
    assert not any(o["passed"] for o in failed["confirmation"]["observations"])
    assert denied["decision"] == "confirmation_budget"
    assert denied["confirmation"]["applied_proposals"] == [child]
    assert denied["confirmation"]["used"]["applications"] == 1
    assert denied["confirmation"]["used"]["primitives"] == 1
    assert audit(out)["missed"] == 2


def test_response_capacity_is_reserved_but_only_real_bytes_are_charged(smoke, tmp_path, config):
    measured = scenario(smoke, 4)["attempts"][0][0]["confirmation"]
    config["scenarios"] = [config["scenarios"][4]]
    config["caps"]["bytes"] = measured["used"]["bytes"]
    out = tmp_path / "reserved"
    run(config, out)
    report = scenario(out, 0)["attempts"][0][0]["confirmation"]
    assert report["reason"] == "bytes_reservation" and report["observations"] == []
    assert report["used"] == dict.fromkeys(("work", "applications", "verifications", "primitives"), 0) | {
        "bytes": measured["setup_bytes"]}
    assert audit(out)["missed"] == 1


@pytest.mark.parametrize(("question", "records", "wire_hash", "tokens", "token_hash"), [
    ("Which profile is permitted for service S?", [],
     "a0e0089f45253c5daddfc2112f79a6f4059700621150a18462f0535ddb6bd19e", 53,
     "4ad76e7ae921911e658ef7aee4938aeb17578a3625e0343eea32a4c0ec9169d9"),
    ('Café 🧭 "S"\\case\nLine?', [dict(label="E1", text='a "quote" \\ slash\nline\tend\r\x01')],
     "683f26e636bc969e8a0982d1164eb37b0fe1d3e3b35748f55efbc7fde871cd2e", 97,
     "7c8bfbb9c734a8aba797ef85c5addb62165a618042c2985959e931bf610a825a"),
])
def test_renderer_and_eos_match_exact_upstream_vectors(question, records, wire_hash, tokens, token_hash):
    rendered = prompt(question, records)
    ids = tokenizer()[0].encode(rendered, add_special_tokens=True).ids
    assert digest(rendered.encode()) == wire_hash
    assert len(ids) == count(rendered) == tokens and ids[-1] == 1
    assert digest(encode(ids)) == token_hash


def test_probe68_policy_scores_lexical_tail_and_preserves_batch_budget(tmp_path):
    out = tmp_path / "probe"
    run(read(ROOT / "configs", "probe68.json"), out)
    item = scenario(out, 0)
    exact, short, denied, capped, full = [attempts[0]["retrieval"] for attempts in item["attempts"]]
    paid = lambda result: [identity for batch in result["batches"] for identity, _ in batch["pairs"]]
    # 88 and 90 tie lexically and in reranking. Earlier dense positions win the lexical tie.
    tail = [88, 90, 79, 73]
    assert exact["tail_ids"] == short["tail_ids"] == denied["tail_ids"] == tail
    assert paid(exact) == list(IDS[:64]) + tail
    assert exact["ranking"] == [2, 1, 3, 88, 90, 79, 73, 4, 9, 14]
    assert exact["paid"] == exact["target"] == 68 and not exact["incomplete"]
    assert paid(short) == paid(capped) == list(IDS[:64])
    assert paid(denied) == [] and [short["target"], denied["target"], capped["target"]] == [68, 68, 100]
    assert all(r["incomplete"] for r in (short, denied, capped))
    assert paid(full) == list(IDS) and full["paid"] == 100 and full["ranking"][0] == 65
    assert [t["used"]["pairs"] for t in item["terminals"]] == [68, 64, 0, 64, 100]
    assert [t["reason"] for t in item["terminals"]][1:4] == [
        "probe_incomplete", "probe_incomplete", "prefix_incomplete"]
    assert audit(out)["published"] == 1
    measured = summary(out, read(ROOT / "configs", "expected-probe68.json"))
    assert (measured["numerator"], measured["denominator"], measured["fraction"]) == (1, 5, 0.2)
    assert [row["success"] for row in measured["demands"]] == [True, False, False, False, False]
    exact["tail_ids"][0] = exact["batches"][-1]["pairs"][0][0] = 65
    replace_sealed_file(out, "scenario-0.json", encode(item))
    with pytest.raises(ValueError, match="incorrect lexical tail"):
        audit(out)


def test_offline_labels_diagnose_omission_and_packing_without_changing_inference(smoke, config, tmp_path):
    labels = read_json((ROOT / "configs/expected.json").read_bytes())
    report = {(r["request"], r["attempt"]): r for r in diagnose(smoke, labels)}
    stable = report["stable", 1]
    assert stable["feasible_support"] and not stable["actual_incumbent"]["complete"]
    assert stable["actual_approved"]["complete"] and stable["actual_approved"]["answer_matches"]
    assert stable["greedy"]["mask"] == stable["actual_incumbent"]["mask"]
    assert stable["selector_missed_feasible_support"]
    omission = report["omission", 1]
    assert (omission["required_spans"], omission["required_atoms"], omission["required_coordinates"]) == (2, 2, 47)
    assert (omission["pool_required_spans"], omission["pool_required_coordinates"]) == (1, 24)
    assert omission["candidate_omission"] == [labels["labels"][0]["required"][1]]
    assert not any(omission[key] for key in (
        "feasible_support", "unrestricted_complete", "closed_complete", "packing_infeasible",
        "optimal_complete_min", "optimal_complete_max", "complete_witness", "optimal_complete_witness"))
    assert not any(omission[key]["complete"] for key in ("greedy", "optimal_representative", "actual_incumbent"))
    assert omission["failures"] == ["candidate_omission"]
    packing = report["packing", 1]
    assert packing["pool_required_spans"] == 2 and packing["pool_required_coordinates"] == 47
    assert not packing["candidate_omission"] and packing["packing_infeasible"]
    assert packing["failures"] == ["packing_infeasible"]

    measured = summary(smoke, labels)
    assert (measured["numerator"], measured["denominator"], measured["fraction"]) == (3, 8, 0.375)
    rows = {row["request"]: row for row in measured["demands"]}
    assert {name for name, row in rows.items() if row["success"]} == {"stable", "comparator", "retry"}
    assert (rows["retry"]["attempts"], rows["retry"]["attempt"], rows["retry"]["frontier"]) == (2, 2, 1)
    assert rows["tie"]["failures"] == ["deadline"] and not rows["tie"]["before_deadline"]
    changed = deepcopy(labels)
    changed["labels"][0]["answer"] = "P2"
    changed_report = diagnose(smoke, changed)
    assert changed_report[0]["actual_incumbent"]["answer_matches"]
    wrong = summary(smoke, changed)
    assert wrong["numerator"] == 2 and wrong["denominator"] == 8 and wrong["published"] == measured["published"] == 3
    wrong_stable = wrong["demands"][0]
    assert wrong_stable["failures"] == ["wrong_answer"]
    assert wrong_stable["publication"] == rows["stable"]["publication"]
    assert wrong_stable["publication"]["answer"] == "P1"
    other = tmp_path / "repeat"
    run(config, other)
    assert {f.name: f.read_bytes() for f in smoke.iterdir()} == {f.name: f.read_bytes() for f in other.iterdir()}


def test_versioned_gold_follows_history_and_question_across_reordering(config, tmp_path):
    contact = "🧭 Service T uses tier A."
    config["records"][1].update(text=contact, sha256=digest(contact.encode()))
    config["caps"]["prompt_tokens"] = 500
    config["scenarios"] = []
    labels = []
    gold = read(ROOT / "configs", "expected-legacy.json")
    for value in ("P3", "P4"):
        name = f"history-{value}"
        rule = f"Café Tier A permits {value}."
        demands = [dict(id=f"{name}-{service}", arrival=0, deadline=20,
                        question=f"Which profile is permitted for service {service}?") for service in ("S", "T")]
        config["scenarios"].append(dict(name=name, demands=demands, events=[
            dict(record=dict(id=3, revision=2, text=rule, sha256=digest(rule.encode())))]))
        for identity, demand in enumerate(demands, 1):
            spans = deepcopy(gold["frontiers"]["1"]["required"])
            spans[0]["source_id"] = str(identity)
            labels.append(dict(scenario=name, request=demand["id"], frontier=1, answer=value, required=spans))
    expected = {(row["scenario"], row["request"], row["frontier"]): row["answer"] for row in labels}
    for index in range(2):
        out = tmp_path / f"order-{index}"
        run(config, out)
        measured = summary(out, dict(schema=2, labels=labels))
        assert measured["numerator"] == measured["denominator"] == 4
        assert {(row["scenario"], row["request"], row["frontier"]): row["publication"]["answer"]
                for row in measured["demands"]} == expected
        with pytest.raises(ValueError, match=r"ambiguous legacy gold.*frontier 1.*different question or captured history"):
            summary(out, gold)
        config["scenarios"].reverse()
        for scenario_data in config["scenarios"]:
            scenario_data["demands"].reverse()
        labels.reverse()
    for scenario_data in config["scenarios"]:
        scenario_data["demands"] = scenario_data["demands"][:1]
    out = tmp_path / "same-question-different-history"
    run(config, out)
    with pytest.raises(ValueError, match=r"ambiguous legacy gold.*history-P4.*history-P3"):
        summary(out, gold)


@pytest.mark.parametrize(("change", "message"), [
    ("revision", "unknown captured source revision 3@999"),
    ("bounds", "gold span out of bounds for 1@1"),
    ("partial", "gold span must match one whole fixture atom"),
    ("overlap", "gold span must match one whole fixture atom"),
    ("repeated_span", "duplicate gold span"),
    ("missing", "missing annotation label for scenario 'stable', request 'stable', frontier 0, attempt 1"),
    ("duplicate", "duplicate annotation label"),
    ("mismatch", "undeclared frontier in annotation"),
])
def test_annotations_reject_invalid_spans_or_identities(smoke, config, change, message):
    labels = read(ROOT / "configs", "expected.json")
    first = labels["labels"][0]
    service = config["records"][0]["text"]
    assert (len(service), len(service.encode("utf-16-le")) // 2) == (24, 25)
    if change == "revision":
        # Source 3 is absent from this pool. Its gold still requires validation.
        next(row for row in labels["labels"] if row["request"] == "omission")["required"][1]["version"] = "999"
    elif change == "bounds":
        first["required"][0]["end"] = len(service.encode("utf-16-le")) // 2
    elif change == "partial":
        first["required"][0]["start"] = 1
    elif change == "overlap":
        first["required"].append(first["required"][0] | {"start": 1})
    elif change == "repeated_span":
        first["required"].append(first["required"][0])
    elif change == "missing":
        labels["labels"].pop(0)
    elif change == "duplicate":
        labels["labels"].append(first)
    else:
        labels["labels"].append(first | {"frontier": 1})
    with pytest.raises(ValueError, match=message):
        summary(smoke, labels)


def test_all_gold_missing_and_graph_restriction(config, tmp_path):
    omission, packing = config["scenarios"][-2:]
    omission["logits"]["1"] = -10.0
    config["scenarios"] = [omission, packing]
    labels = read(ROOT / "configs", "expected.json")
    labels["labels"] = labels["labels"][-2:]
    labels["labels"][-1]["required"].pop(0)
    out = tmp_path / "run"
    run(config, out)
    omitted, restricted = diagnose(out, labels)
    assert (omitted["required_spans"], omitted["required_coordinates"]) == (2, 47)
    assert (omitted["pool_required_spans"], omitted["pool_required_coordinates"]) == (0, 0)
    assert len(omitted["candidate_omission"]) == 2 and omitted["failures"] == ["candidate_omission"]
    assert omitted["complete_witness"] is None and not omitted["greedy"]["complete"]
    assert restricted["unrestricted_complete"] and not restricted["closed_complete"]
    assert not restricted["packing_infeasible"] and restricted["failures"] == ["graph_restriction"]


def test_summary_uses_published_citations_even_when_prompt_contains_all_gold(config, tmp_path):
    entry = config["scenarios"][0]
    entry["demands"] = entry["demands"][:1]
    entry["logits"] = {"3": 13.0}
    config["scenarios"] = [entry]
    config["caps"]["prompt_tokens"] = 500
    labels = read(ROOT / "configs", "expected.json")
    labels["labels"] = labels["labels"][:1]
    distractor = config["records"][1]["text"]
    labels["labels"][0]["required"].append(dict(source_id="2", version="1", start=0, end=len(distractor)))
    out = tmp_path / "run"
    run(config, out)
    report, = diagnose(out, labels)
    assert report["actual_approved"]["complete"] and report["actual_approved"]["support"] == 3
    assessed = summary(out, labels)
    row, = assessed["demands"]
    assert (assessed["numerator"], assessed["denominator"], assessed["published"]) == (0, 1, 1)
    assert row["answer_matches"] and row["failures"] == ["insufficient_citations"]
    assert (row["cited_required_coordinates"], row["required_coordinates"]) == (47, 47 + len(distractor))
    assert (row["cited_coordinates"], row["citation_precision"]) == (47, 1.0)
    assert assessed["publication_coverage"] == assessed["unsafe_per_offered"] == assessed["unsafe_per_published"] == 1
    assert assessed["unsafe_publications"] == 1 and assessed["failure_counts"] == {"insufficient_citations": 1}
    assert assessed["resource_totals"] == assessed["resources_per_offered"] == row["used"]
    assert assessed["resources_per_success"] is None


def test_edit_before_demand_and_zero_window(tmp_path, config):
    entry = config["scenarios"][1]
    entry["events"][0].pop("encoding")
    entry["demands"][0]["arrival"] = 8
    entry["demands"].append(dict(id="zero-window", question=entry["demands"][0]["question"],
                                 arrival=3, deadline=3))
    config["scenarios"] = [entry]
    out = tmp_path / "run"
    run(config, out)
    item = scenario(out, 0)
    assert [(h["kind"], h["time"]) for h in item["history"][:3]] == [
        ("offered", 0), ("accepted", 0), ("applied", 1)]
    assert item["attempts"][0][0]["query_at"] == 8 and item["attempts"][1] == []
    assert item["terminals"][1]["reason"] == "deadline"
    assert read(out, "answer-0-0.json")["answer"] == "P3"
    assert audit(out)["published"] == 1
    labels = read(ROOT / "configs", "expected.json")
    labels["labels"] = [row for row in labels["labels"] if row["request"] == "retry" and row["frontier"] == 1]
    measured = summary(out, labels)
    assert (measured["numerator"], measured["denominator"]) == (1, 2)
    missed = measured["demands"][1]
    assert missed["attempts"] == 0 and missed["attempt"] is missed["publication"] is None
    assert missed["failures"] == ["expired_before_attempt"]


def replace_sealed_file(path, name, payload):
    (path / name).write_bytes(payload)
    manifest = read(path, "manifest.json")
    manifest["files"][name] = digest(payload)
    (path / "manifest.json").write_bytes(encode(manifest))


def test_schema_one_is_explicitly_legacy(smoke, tmp_path):
    for path in smoke.iterdir():
        (tmp_path / path.name).write_bytes(path.read_bytes())
    for i in range(7):
        item = scenario(tmp_path, i)
        for rows in item["attempts"]:
            for attempt in rows:
                attempt.pop("packing", None)
                if approval := attempt.get("confirmation"):
                    approval.pop("applied_proposals")
        replace_sealed_file(tmp_path, f"scenario-{i}.json", encode(item))
    manifest = read(tmp_path, "manifest.json")
    manifest["schema"] = 1
    (tmp_path / "manifest.json").write_bytes(encode(manifest))
    assert audit(tmp_path) == dict(scenarios=7, demands=8, published=3, missed=5, schema=1,
                                   verification="legacy_fixture_replay")
    legacy = read(ROOT / "configs", "expected-legacy.json")
    measured = summary(tmp_path, legacy)
    assert (measured["run_schema"], measured["annotation_schema"], measured["numerator"]) == (1, 1, 3)
    assert all(row["packing"] is None for row in diagnose(tmp_path, legacy))


def test_audit_rejects_wrong_event_identity_and_unreported_proposals(smoke, tmp_path):
    for path in smoke.iterdir():
        (tmp_path / path.name).write_bytes(path.read_bytes())
    name = "scenario-1.json"
    item = read(tmp_path, name)
    race = deepcopy(item)
    next(row for row in race["history"] if row["kind"] == "accepted")["event"] = 2
    replace_sealed_file(tmp_path, name, encode(race))
    with pytest.raises(ValueError, match="scheduler expected accepted"):
        audit(tmp_path)
    item["attempts"][0][1]["confirmation"]["applied_proposals"].clear()
    replace_sealed_file(tmp_path, name, encode(item))
    with pytest.raises(ValueError, match="paid proposal trace"):
        audit(tmp_path)


@pytest.mark.parametrize(("trace", "message"), [
    ("history", "unexpected scheduler events or attempts"),
    ("observations", "unexpected verifier operation"),
])
def test_audit_rejects_null_before_extra_trace_entry(smoke, tmp_path, monkeypatch, trace, message):
    for file in smoke.iterdir():
        (tmp_path / file.name).write_bytes(file.read_bytes())
    data = scenario(tmp_path, 1)
    entries = data["history"] if trace == "history" else data["attempts"][0][0]["confirmation"]["observations"]
    entries.extend([None, entries[-1]])
    replace_sealed_file(tmp_path, "scenario-1.json", encode(data))
    monkeypatch.setenv("PRIMA_NATIVE_LIBRARY", str(tmp_path / "missing.dll"))
    with pytest.raises(ValueError, match=message):
        audit(tmp_path)
    with pytest.raises(ValueError, match=message):
        summary(tmp_path, read(ROOT / "configs", "expected.json"))


@pytest.mark.parametrize("offset", ["zero", -1, 0, "normal"])
def test_packing_reports_base_floor_and_preserves_charges(tmp_path, config, offset):
    demand = config["scenarios"][0]["demands"][0]
    floor = count(prompt(demand["question"], []))
    cap = 0 if offset == "zero" else 300 if offset == "normal" else floor + offset
    demand["caps"] = {"prompt_tokens": cap}
    config["scenarios"] = [dict(name="packing-boundary", demands=[demand])]
    out = tmp_path / "packing"
    run(config, out)
    item = scenario(out, 0)
    attempt = item["attempts"][0][0]
    terminal = item["terminals"][0]
    status = ("base_prompt_overflow" if cap < floor else
              "no_support_fits" if cap == floor else "selected_unverified")
    assert attempt["packing"] == dict(status=status, base_tokens=floor, cap=cap)
    assert terminal["used"]["pairs"] == 32
    if cap < floor:
        assert attempt["candidates"] == [] and "confirmation" not in attempt
        assert terminal["reason"] == status and not terminal["served"]
        assert all(v == 0 for key, v in terminal["used"].items() if key != "pairs")
        assert not list(out.glob("answer-*.json"))
    elif cap == floor:
        assert attempt["candidates"][0]["tokens"] == floor
        assert terminal["reason"] == "proposal_exhaustion"
    else:
        assert terminal["served"]
    assert audit(out)["published"] == int(cap == 300)
    report, = diagnose(out, read(ROOT / "configs", "expected-legacy.json"))
    assert report["packing"] == attempt["packing"]
    assert (report["actual_incumbent"] is None) is (cap < floor)
    assert report["candidate_omission"] == []
    assert report["packing_infeasible"] is (cap < 300)


@pytest.mark.parametrize(("damage", "message"), [
    ("bytes", "confirmation charges"),
    ("graph", "evidence graph"),
    ("scores", "evidence utility"),
    ("candidate", "invalid verifier candidate"),
    ("skip", "scheduler"),
])
def test_audit_rejects_resealed_inconsistent_semantics(tmp_path, config, damage, message):
    entry = config["scenarios"][4]
    config["scenarios"] = [entry]
    out = tmp_path / "run"
    run(config, out)
    item = scenario(out, 0)
    attempt = item["attempts"][0][0]
    terminal = item["terminals"][0]
    if damage == "bytes":
        attempt["confirmation"]["used"]["bytes"] += 1
        terminal["used"]["bytes"] += 1
    elif damage == "graph":
        graph = attempt["evidence"]["graph"]
        graph[next(k for k, deps in graph.items() if deps)].clear()
    elif damage == "scores":
        attempt["evidence"]["scores"][0] += 1
    elif damage == "candidate":
        attempt["confirmation"]["observations"][0]["candidate"] = -1
    else:
        item["attempts"][0].clear()
        item["history"].clear()
        terminal.update(reason="deadline", checked_at=terminal["deadline"], attempts=0)
        terminal["used"] = dict.fromkeys(terminal["used"], 0)
    replace_sealed_file(out, "scenario-0.json", encode(item))
    with pytest.raises(ValueError, match=message):
        audit(out)


def test_audit_rejects_corrupt_bytes_even_with_recomputed_manifest(config, tmp_path):
    out = tmp_path / "run"
    run(config, out)
    filename = "answer-0-0.json"
    wire = read(out, filename)
    wire["citations"][0]["end"] -= 1
    (out / filename).write_bytes(encode(wire))
    with pytest.raises(ValueError, match="checksum mismatch"):
        audit(out)
    replace_sealed_file(out, filename, encode(wire))
    with pytest.raises(ValueError, match="published bytes differ"):
        audit(out)


def test_audit_rejects_duplicate_terminal_key_and_unsealed_output(config, tmp_path):
    out = tmp_path / "run"
    run(config, out)
    data = scenario(out, 0)
    data["terminals"][1]["request"] = data["terminals"][0]["request"]
    replace_sealed_file(out, "scenario-0.json", encode(data))
    with pytest.raises(ValueError, match="duplicate terminal"):
        audit(out)
    (out / "manifest.json").unlink()
    with pytest.raises(ValueError, match="unsealed"):
        audit(out)
    with pytest.raises(FileExistsError):
        run(config, out)


def test_callback_error_survives_native_boundary_and_next_call_runs():
    native = Native()

    def bad(begin, count):
        raise LookupError("fixture scorer failed")

    with pytest.raises(LookupError, match="fixture scorer failed"):
        native.retrieve(DENSE, IDS, 0.30, 100, bad)
    result = native.retrieve(DENSE, IDS, 1, 100, lambda begin, count: [1.0] * count)
    assert result["paid"] == 32 and result["ranking"] == list(range(1, 11))


@pytest.mark.parametrize("logits", [
    {"1": 11, "01": -100}, {"01": -100, "1": 11}, {"+1": 11}, {"101": 0},
    {1: 11}, {"1": True}, {"1": "11"}, {"1": float("inf")}, {"1": float("nan")}, {"1": 10**400},
])
def test_invalid_logits_fail_before_creating_bundle(tmp_path, config, logits):
    config["scenarios"][0]["logits"] = logits
    out = tmp_path / "invalid"
    with pytest.raises(ValueError, match=r"scenario 'stable' logits\["):
        run(config, out)
    assert not out.exists()


def test_reordered_valid_config_objects_round_trip(tmp_path, config):
    config["scenarios"][0]["logits"] = {"3": 13, "1": 11, "2": 12.5}
    run(config, tmp_path / "original")
    config["scenarios"][0]["logits"] = dict(reversed(tuple(config["scenarios"][0]["logits"].items())))
    config = dict(reversed(tuple(config.items())))
    run(config, tmp_path / "reordered")
    for original in (tmp_path / "original").iterdir():
        assert (tmp_path / "reordered" / original.name).read_bytes() == original.read_bytes()
    assert audit(tmp_path / "original") == audit(tmp_path / "reordered")


@pytest.mark.parametrize(("level", "key", "value", "message"), [
    ("config", "schema", True, "fixture schema"),
    ("config", "schema", 1.0, "fixture schema"),
    ("scenario", "event", [], "scenario 'retry'.*event"),
    ("demand", "polciy", "full100", "demand 'retry'.*polciy"),
    ("demand", "rechek", True, "demand 'retry'.*rechek"),
    ("edit", "encodng", {}, "scenario 'retry' event 1.*encodng"),
    ("edit", "encoding", None, "scenario 'retry' event 1 encoding hook"),
    ("hook", "note", "edit", "scenario 'retry' event 1 encoding hook.*note"),
    ("hook", "attempt", True, "invalid encoding hook"),
])
def test_configuration_field_errors_apply_in_run_and_replay(tmp_path, config, smoke, level, key, value, message):
    retry = config["scenarios"][1]
    edit = retry["events"][0]
    objects = dict(config=config, scenario=retry, demand=retry["demands"][0], edit=edit, hook=edit["encoding"])
    objects[level][key] = value
    out = tmp_path / "invalid"
    with pytest.raises(ValueError, match=message):
        run(config, out)
    assert not out.exists()
    out.mkdir()
    for file in smoke.iterdir():
        (out / file.name).write_bytes(file.read_bytes())
    replace_sealed_file(out, "input.json", encode(config))
    with pytest.raises(ValueError, match=message):
        audit(out)


def test_events_must_be_an_array_in_run_and_replay(tmp_path, config, monkeypatch):
    retry = config["scenarios"][1]
    retry["events"] = []
    no_edit = tmp_path / "no-edit"
    run(config, no_edit)
    assert read(no_edit, "answer-1-0.json")["answer"] == "P1"
    assert audit(no_edit)["published"] == 3

    retry["events"] = {}
    invalid = tmp_path / "invalid"
    with pytest.raises(ValueError, match="scenario 'retry' events must be an array"):
        run(config, invalid)
    assert not invalid.exists()

    replace_sealed_file(no_edit, "input.json", encode(config))
    monkeypatch.setenv("PRIMA_NATIVE_LIBRARY", str(tmp_path / "missing.dll"))
    with pytest.raises(ValueError, match="scenario 'retry' events must be an array"):
        audit(no_edit)


def test_one_frozen_gold_scores_expiry_and_unvisited_retry(tmp_path, config, smoke):
    labels = read(ROOT / "configs", "expected.json")
    stock = summary(smoke, labels)
    assert (stock["numerator"], stock["unvisited_labels"]) == (3, 0)

    def score(name, expected_missing):
        out = tmp_path / name
        run(config, out)
        assert audit(out)["demands"] == 8
        measured = summary(out, labels)
        assert (measured["numerator"], measured["denominator"], measured["published"],
                measured["unvisited_labels"]) == (2, 8, 2, 1)
        missed = next(row for row in measured["demands"] if row["request"] == expected_missing)
        assert missed["success"] is False and missed["publication"] is None
        assert not any(row["request"] == expected_missing and row["frontier"] == 1 for row in diagnose(out, labels))
        return out, missed

    stable = config["scenarios"][0]["demands"][0]
    stable["deadline"] = 0
    zero, missed = score("zero-window", "stable")
    assert missed["attempt"] is None and missed["attempts"] == 0
    assert missed["expected_answer"] is None and missed["failures"] == ["expired_before_attempt"]
    with pytest.raises(ValueError, match="labels do not match any captured"):
        summary(zero, dict(schema=2, labels=labels["labels"]))
    stable["deadline"] = 10
    retry = config["scenarios"][1]["demands"][0]
    retry["deadline"] = 5
    no_retry, missed = score("expired-retry", "retry")
    assert missed["attempt_frontier"] == 0 and missed["attempts"] == 1
    assert missed["failures"] == ["deadline"]
    assert read(smoke, "answer-1-0.json")["answer"] == "P3"

    bad = deepcopy(labels)
    bad["labels"][3]["required"][1]["version"] = "999"
    with pytest.raises(ValueError, match="unknown declared source revision 3@999"):
        summary(no_retry, bad)
    bad["labels"][3]["required"][1]["version"] = "1"
    with pytest.raises(ValueError, match="unknown captured source revision 3@1"):
        summary(smoke, bad)
    bad = deepcopy(labels)
    bad["labels"][0]["request"] = "stabel"
    with pytest.raises(ValueError, match="unknown offered scenario/request.*stabel"):
        summary(zero, bad)
    with pytest.raises(ValueError, match="missing annotation label.*stable"):
        summary(smoke, labels | {"labels": labels["labels"][1:]})


@pytest.mark.parametrize(("deadline", "pairs"), [(0, 100), (20, 0)])
def test_valid_hook_is_left_unreached_without_encoding(tmp_path, config, deadline, pairs):
    retry = config["scenarios"][1]
    retry["demands"][0].update(deadline=deadline, caps={"pairs": pairs})
    config["scenarios"] = [retry]
    out = tmp_path / "unreached"
    run(config, out)
    data = scenario(out, 0)
    assert not {"encoding", "offered", "accepted", "applied"} & {row["kind"] for row in data["history"]}
    assert audit(out)["missed"] == 1


def test_empty_evidence_gold_fails_before_scoring(smoke):
    for name in ("expected.json", "expected-legacy.json"):
        labels = read(ROOT / "configs", name)
        stable = labels["labels"][0] if "labels" in labels else labels["frontiers"]["0"]
        stable["required"] = []
        for evaluate in (summary, diagnose):
            with pytest.raises(ValueError, match="needs at least one required evidence span"):
                evaluate(smoke, labels)


@pytest.mark.parametrize(("field", "value", "message"), [
    ("frontier", False, "terminal differs from scheduler"),
    ("used", None, "invalid terminal demand or ledger"),
    ("snapshot", False, "incorrect snapshot or remaining caps"),
    ("remaining_before", None, "incorrect snapshot or remaining caps"),
    ("paid", 32.0, "incorrect paid ranking"),
    ("pool_complete", 0, "incorrect paid ranking"),
    ("begin", False, "invalid physical batch"),
    ("corpus_id", True, "incorrect physical pair"),
    ("setup_bytes", None, "confirmation charges"),
])
def test_audit_rejects_resealed_scalar_type_changes(tmp_path, smoke, field, value, message):
    for file in smoke.iterdir():
        (tmp_path / file.name).write_bytes(file.read_bytes())
    index = 3 if field in ("snapshot", "remaining_before", "corpus_id") else 0
    data = scenario(tmp_path, index)
    attempt = data["attempts"][0][0]
    if field in ("frontier", "used"):
        terminal = data["terminals"][0]
        if field == "used":
            terminal["used"]["work"] = float(terminal["used"]["work"])
        else:
            terminal[field] = value
    elif field == "remaining_before":
        attempt[field]["pairs"] = float(attempt[field]["pairs"])
    elif field == "snapshot":
        attempt[field] = value
    elif field == "setup_bytes":
        attempt["confirmation"][field] = float(attempt["confirmation"][field])
    elif field == "corpus_id":
        attempt["retrieval"]["batches"][0]["pairs"][0][0] = value
    elif field == "begin":
        attempt["retrieval"]["batches"][0][field] = value
    else:
        attempt["retrieval"][field] = value
    replace_sealed_file(tmp_path, f"scenario-{index}.json", encode(data))
    with pytest.raises(ValueError, match=message):
        audit(tmp_path)


@pytest.mark.parametrize("missing", ["input.json", "scenario-0.json", "answer-0-0.json"])
def test_audit_rejects_partial_bundles_even_if_manifest_agrees(tmp_path, smoke, missing):
    for file in smoke.iterdir():
        if file.name != missing:
            (tmp_path / file.name).write_bytes(file.read_bytes())
    manifest = read(tmp_path, "manifest.json")
    manifest["files"].pop(missing)
    (tmp_path / "manifest.json").write_bytes(encode(manifest))
    with pytest.raises(ValueError, match="bundle is missing"):
        audit(tmp_path)
    manifest["costs"]["pairs"] = "logical scorer pairs"
    (tmp_path / "manifest.json").write_bytes(encode(manifest))
    with pytest.raises(ValueError, match="incorrect declared cost units"):
        audit(tmp_path)
