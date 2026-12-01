from copy import deepcopy
from pathlib import Path

import pytest

from prima_act.audit import audit
from prima_act.diagnose import diagnose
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
    assert audit(smoke) == dict(scenarios=7, demands=8, published=3, missed=5)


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


def test_offline_labels_diagnose_omission_and_packing_without_changing_inference(smoke, config, tmp_path):
    labels = read_json((ROOT / "configs/expected.json").read_bytes())
    report = {(r["request"], r["attempt"]): r for r in diagnose(smoke, labels)}
    stable = report["stable", 1]
    assert stable["feasible_support"] and not stable["actual_incumbent"]["complete"]
    assert stable["actual_approved"]["complete"] and stable["actual_approved"]["answer_matches"]
    assert stable["greedy"]["mask"] == stable["actual_incumbent"]["mask"]
    assert report["omission", 1]["candidate_omission"] and not report["omission", 1]["packing_infeasible"]
    assert not report["packing", 1]["candidate_omission"] and report["packing", 1]["packing_infeasible"]
    changed = deepcopy(labels)
    changed["frontiers"]["0"]["answer"] = "P2"
    changed["frontiers"]["0"]["required"].pop()
    changed_report = diagnose(smoke, changed)
    assert changed_report[0]["actual_incumbent"]["answer_matches"]
    other = tmp_path / "repeat"
    run(config, other)
    assert {f.name: f.read_bytes() for f in smoke.iterdir()} == {f.name: f.read_bytes() for f in other.iterdir()}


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


def replace_sealed_file(path, name, payload):
    (path / name).write_bytes(payload)
    manifest = read(path, "manifest.json")
    manifest["files"][name] = digest(payload)
    (path / "manifest.json").write_bytes(encode(manifest))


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
