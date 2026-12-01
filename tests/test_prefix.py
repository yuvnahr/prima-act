from math import nextafter
from pathlib import Path

import pytest
from prefix_parity import CASES, CONTINUE_DENSE, CONTINUE_LOGITS, STOCK

import prima_act.audit as auditor
import prima_act.prefix_replay as offline
import prima_act.request as request
from prima_act.native import Native
from prima_act.prefix_replay import prefix_exit, should_stop, stage_probability
from prima_act.run import run
from prima_act.wire import digest, read_json


def test_threshold_equality_at_the_comparison_layer():
    assert should_stop(.30, .30)
    assert should_stop(nextafter(.30, 0), .30)
    assert not should_stop(nextafter(.30, 1), .30)


def test_boost_split_equality_at_the_comparison_layer(monkeypatch):
    tree = [dict(feature=0, split=.32, left=1, right=2, leaf=False),
            dict(value=0., leaf=True), dict(value=1., leaf=True)]
    monkeypatch.setattr(offline, "boost_models", lambda: [dict(bias=0., trees=[tree])])
    assert stage_probability(CONTINUE_DENSE, CONTINUE_LOGITS[:32]) == .5
    tree[0]["split"] = nextafter(.32, 0)
    assert stage_probability(CONTINUE_DENSE, CONTINUE_LOGITS[:32]) > .5


@pytest.mark.parametrize(("dense", "logits", "threshold", "cap", "expected"), CASES)
def test_native_batched_policy_matches_offline(dense, logits, threshold, cap, expected):
    native = Native()
    batches = []

    def score(start, count):
        batches.append((start, count))
        return logits[start:start + count]

    result = native.retrieve(dense, request.IDS, threshold, cap, score)
    paid = result["paid"]
    assert (result["target"], paid, result["incomplete"]) == expected
    assert prefix_exit(dense, logits[:paid], threshold, cap) == expected
    assert batches == [(start, min(32, paid - start)) for start in range(0, paid, 32)]
    ranks = sorted(range(paid), key=lambda i: (-logits[i], request.IDS[i]))[:10]
    assert result["ranking"] == [request.IDS[i] for i in ranks]


@pytest.mark.parametrize(("dense", "vector", "forced_threshold", "legitimate_target", "forced_target"), [
    (CONTINUE_DENSE, CONTINUE_LOGITS, 1, 64, 32),
    (request.DENSE, STOCK, -1, 32, 100),
])
def test_audit_rejects_coherent_bundle_with_wrong_stage(monkeypatch, tmp_path, dense, vector, forced_threshold,
                                                        legitimate_target, forced_target):
    config_path = Path(__file__).resolve().parents[1] / "configs/smoke.json"
    config = read_json(config_path.read_bytes())
    demand = config["scenarios"][0]["demands"][0]
    config["scenarios"] = [dict(name="policy-regression", demands=[demand],
                                logits=dict(zip(map(str, request.IDS), vector)))]
    monkeypatch.setattr(request, "DENSE", dense)
    monkeypatch.setattr(auditor, "DENSE", dense)
    legitimate = tmp_path / "legitimate"
    run(config, legitimate)
    normal = read_json((legitimate / "scenario-0.json").read_bytes())
    assert normal["attempts"][0][0]["retrieval"]["target"] == legitimate_target
    assert (stage_probability(dense, vector[:32]) > .30) is (legitimate_target > 32)
    assert auditor.audit(legitimate)["published"] == 1

    retrieve = Native.retrieve
    monkeypatch.setattr(Native, "retrieve", lambda self, dense, ids, threshold, cap, scorer:
                        retrieve(self, dense, ids, forced_threshold, cap, scorer))
    forced = tmp_path / "forced"
    run(config, forced)
    trace = read_json((forced / "scenario-0.json").read_bytes())
    paid = trace["attempts"][0][0]["retrieval"]
    assert paid["threshold"] == .30 and paid["target"] == paid["paid"] == forced_target
    assert trace["terminals"][0]["used"]["pairs"] == paid["paid"]
    assert paid["ranking"] == sorted(request.IDS[:forced_target], key=lambda i: (-vector[i - 1], i))[:10]
    for name, expected_hash in read_json((forced / "manifest.json").read_bytes())["files"].items():
        assert digest((forced / name).read_bytes()) == expected_hash
    assert (forced / "answer-0-0.json").read_bytes() == (legitimate / "answer-0-0.json").read_bytes()
    with pytest.raises(ValueError, match="wrong PrefixRisk stage decision at depth 32"):
        auditor.audit(forced)
