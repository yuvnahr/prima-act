import pytest

from prima_act.native import C_INT_MAX, MAX_TICK, SIZE_MAX, UINT64_MAX, Native, Usage
from prima_act.request import DENSE, IDS


def test_retrieval_checks_integer_boundaries_before_scoring():
    native = Native()
    paid = []

    def score(begin, count):
        paid.extend(range(begin, begin + count))
        return [0] * count

    for cap in (-1, True, 32.0, C_INT_MAX + 1, 2**32):
        with pytest.raises(ValueError, match="pair cap"):
            native.retrieve(DENSE, IDS, -1, cap, score)
    for bad_id in (-1, C_INT_MAX + 1, 2**32 + 1, True, 100.0):
        with pytest.raises(ValueError, match="corpus ID"):
            native.retrieve(DENSE, (*IDS[:-1], bad_id), -1, 100, score)
    assert paid == []
    denied = native.retrieve(DENSE, IDS, -1, 0, score)
    assert denied["paid"] == 0 and denied["incomplete"] and paid == []
    edge_ids = (0, *IDS[1:-1], C_INT_MAX)
    result = native.retrieve(DENSE, edge_ids, -1, C_INT_MAX, score)
    assert result["paid"] == 100 and result["pool_complete"] and len(paid) == 100
    assert result["ranking"] == list(edge_ids[:10])


@pytest.mark.parametrize("value", [False, "1", float("nan"), float("inf"), 10**400])
def test_malformed_scorer_logit_is_a_callback_error(value):
    native = Native()
    with pytest.raises(ValueError, match="scorer logit at index 0"):
        native.retrieve(DENSE, IDS, -1, 32, lambda _, count: [value] * count)
    assert native.retrieve(DENSE, IDS, 1, 32, lambda _, count: [0] * count)["paid"] == 32


def test_confirmation_checks_all_unsigned_caps_and_targets_before_callbacks():
    native = Native()
    called = []

    def verify(*args):
        called.append(args)
        return 0

    limits = dict.fromkeys(Usage.keys, UINT64_MAX)

    def confirm(caps=limits, target=0):
        return native.confirm(b"parent", b"{}", [(b"proposal", b"child", target)],
                              [b'"diagnostic"'], [b'"final"'], caps, False, verify)

    for key in Usage.keys:
        for value in (-1, True, 1.0, UINT64_MAX + 1):
            with pytest.raises(ValueError, match=f"confirmation cap '{key}'"):
                confirm(limits | {key: value})
    with pytest.raises(ValueError, match="all five confirmation caps"):
        confirm({})
    for target in (-1, True, 0.0, 1, SIZE_MAX + 1):
        with pytest.raises(ValueError, match="proposal target"):
            confirm(target=target)
    assert called == []
    denied = confirm(limits | {"work": 0})
    assert denied["exhausted"] and denied["reason"] == "work" and denied["used"]["work"] == 0
    assert called == []
    approved = confirm()
    assert approved["approved"] and approved["used"]["work"] == 4
    assert [(candidate, index, final) for candidate, index, final in called] == [
        (b"parent", 0, False), (b"parent", 0, True)]


def test_verifier_distinguishes_domain_statuses_from_callback_errors():
    native = Native()

    def confirm(status):
        return native.confirm(b"parent", b"{}", [], [b'"diagnostic"'], [b'"final"'],
                              dict.fromkeys(Usage.keys, 1000), False, lambda *args: status)

    for status in (-1, True, 0.0, 3, 2**32, None):
        with pytest.raises(ValueError, match="verifier status"):
            confirm(status)
    for status in (1, 2):
        denied = confirm(status)
        assert not denied["approved"] and not denied["exhausted"] and denied["used"]["work"] == 2
    assert confirm(0)["approved"]


def test_schedule_validates_times_and_closes_session_on_callback_failure():
    native = Native()

    class Handler:
        wire = b"owned"
        encoding_status = 0
        connected = False

        def connect(self, offer, deliver):
            self.connected = True
            self.offer = offer
            for invalid in (True, 0, C_INT_MAX + 1, 2**32 + 1):
                with pytest.raises(ValueError, match="event ID"):
                    offer(invalid, False)
            assert offer(C_INT_MAX, False) == (1, 0)
            for invalid in (True, -1, SIZE_MAX + 1):
                with pytest.raises(ValueError, match="delivery sequence"):
                    deliver(invalid)
            deliver(1)

        def apply(self, event, applied, time):
            assert (event, applied, time) == (C_INT_MAX, 1, 1)
            return 0

        def query(self, reader, frontier, time):
            return self.wire

        def encoding(self, reader, time):
            return self.encoding_status

        def checked(self, *args):
            return 0

    handler = Handler()
    demands = [dict(arrival=0, deadline=MAX_TICK)]
    for field, value in (("arrival", True), ("arrival", -1), ("arrival", 2**64),
                         ("deadline", 10.0), ("deadline", MAX_TICK + 1), ("deadline", 2**64)):
        with pytest.raises(ValueError, match=f"demand 0 {field}"):
            native.schedule([demands[0] | {field: value}], handler)
    assert not handler.connected
    handler.wire = []
    with pytest.raises(ValueError, match="query must return bytes"):
        native.schedule(demands, handler)
    with pytest.raises(RuntimeError, match="session is closed"):
        handler.offer(1, True)
    handler.wire = b"owned"
    handler.encoding_status = 2**32
    with pytest.raises(ValueError, match="callback result"):
        native.schedule(demands, handler)
    with pytest.raises(RuntimeError, match="session is closed"):
        handler.offer(1, True)
    handler.encoding_status = 0
    served, = native.schedule(demands, handler)
    assert served == dict(served=True, checked_at=5, frontier=1, attempts=1, wire=b"owned")
