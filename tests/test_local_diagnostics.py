from tools.final_local_diagnostics import offer_timing
from tools.final_packing_evidence import first_observable_loss


def test_packing_first_loss_keeps_absence_abstention_and_parse_evidence_distinct():
    loss = dict(answerable=True, first_measurable_loss=None)
    attempt = dict(packed_records=[], packing={"selected": []}, reader=[])
    terminal = dict(attempts=[attempt])
    assert first_observable_loss(loss, terminal) == "unknown"
    attempt["reader"] = [dict(text='{"answer":"UNKNOWN","claims":[],"citations":[]}', stop="eos")]
    assert first_observable_loss(loss, terminal) == "reader-abstention"
    assert first_observable_loss(loss | {"first_measurable_loss": "packed"}, terminal) == "packed"
    attempt["reader"] = [dict(text='{"answer":"unclosed', stop="token_limit")]
    assert first_observable_loss(loss, terminal) == "truncated-response"
    attempt["reader"] = [dict(text="invalid", stop="eos")]
    assert first_observable_loss(loss, terminal) == "parse-failure"


def test_wall_cuda_retry_and_nested_alternate_have_distinct_denominators():
    trace = {"history": [dict(kind="dequeue", demand="t", time=tick) for tick in (5, 25)]}
    first = dict(started_at=5, checked_at=20, stages_ns=dict(reader=10, verification=2, rerank=2, packing=1),
                 compute={"reader_cuda_stream_ns": 8})
    second = dict(started_at=25, checked_at=42, stages_ns=dict(reader=10, verification=8, rerank=1, packing=2),
                  compute={"reader_cuda_stream_ns": 7},
                  generation_v2={"admission": [{"denial": None}, {"denial": "reader_slack"}]})
    terminal = dict(id="t", arrival=1, offered_at=2, deadline=40, checked_at=42, terminal_at=43, attempts=[first, second])
    row, signed = offer_timing(terminal, trace, {"serving_v2": {"generation": "lazy", "min_reader_ns": 50}})
    assert (row["queue_ns"], row["retry_queue_ns"], row["retry_attempt_wall_ns"], row["terminal_wall_ns"]) == (3, 5, 17, 42)
    assert (row["reader_wall_ns"], row["reader_cuda_ns"], row["rerank_wall_ns"], signed) == (20, 15, 3, -2)
    assert (row["verification_exclusive_lower_ns"], row["verification_exclusive_upper_ns"]) == (2, 10)
    assert row["impossible_paid_alternate"] == row["alternate_slack_denials"] == 1
