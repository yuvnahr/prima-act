import pytest

from prima_act.benchmarks.authority import Authority
from prima_act.benchmarks.certificate import with_certificate
from prima_act.benchmarks.data import citation, source
from prima_act.benchmarks.scoring import score_trace
from prima_act.benchmarks.vm_fixture import FIXED, RECORDS, controlled, edit, truth


base = RECORDS[0]
old = [base["source_id"], base["revision"]]
approved = dict(citations=[citation(base)])


def metadata(row, kind="authority", **extra):
    return {k: row[k] for k in ("source_id", "revision", "sha256", "effective_at")} | dict(
        scope="profile", kind=kind, **extra)


def policy(*rows, version=2):
    return dict(version=version, complete=True, mode="guard", scopes={"offer": "profile"}, records=list(rows))


def test_initial_correction_and_withdrawal():
    alias = edit()["record"]
    records = [base, alias]
    rows = metadata(base), metadata(alias, "correction", supersedes=old)
    assert Authority(policy(*rows, version=1), records, []).verdict("offer", 0, [], approved) == "covered"
    guard = Authority(policy(*reversed(rows)), records, [])
    assert guard.verdict("offer", 0, [], approved) == "required_authority_missing"
    assert guard.verdict("offer", 0, [], dict(citations=[citation(alias)])) == "covered"
    removed = metadata(alias, "withdrawal", supersedes=old)
    assert Authority(policy(rows[0], removed), records, []).verdict("offer", 0, [], approved) != "covered"


def test_tie_and_partial_citation_tampering_fail_closed():
    tied = source("s000", "2", "Other", base["effective_at"])
    spec = policy(metadata(base))
    assert Authority(spec, [base, tied], []).verdict("offer", 0, [], approved) != "covered"
    bad = dict(citations=[dict(citation(base), end=1)])
    assert Authority(spec, [base], []).verdict("offer", 0, [], bad) != "covered"


def test_guard_checks_amendment_during_encoding_and_retry():
    event = edit()
    spec = policy(metadata(base), metadata(event["record"], "correction", supersedes=old))
    trace, offers = controlled([event], with_certificate(FIXED), authority=spec)
    assert [a["authority"] for a in trace["rows"][0]["attempts"]] == ["required_authority_missing"] * 2
    score = score_trace(trace, offers, [event], RECORDS, truth)
    assert score["published"] == score["harmful_releases"] == 0


@pytest.mark.parametrize("kind", ["supersession", "unrelated"])
def test_same_bytes_new_revision_cannot_borrow_old_approval(kind):
    row = source("s000", "2", base["text"], "2023-01-01")
    event = dict(record=row)
    update = metadata(row, kind, **({"supersedes": old} if kind == "supersession" else {}))
    guard = Authority(policy(metadata(base), update), [base], [event])
    assert guard.verdict("offer", 0, [], approved) == "covered"
    assert guard.verdict("offer", 0, [event], approved) != "covered"


@pytest.mark.parametrize("expiry", [5, 6])
def test_lock_and_auditor_use_same_expiry(expiry):
    def advance(name, n, stream, clock):
        clock[0] = 5

    spec = policy(metadata(base, expires_tick=expiry))
    trace, offers = controlled([], with_certificate(FIXED), authority=spec, on_phase=advance)
    score = score_trace(trace, offers, [], RECORDS, truth)
    assert score["endpoints"]["global_strict"] == int(expiry > 5)
    spec["records"][0]["expires_tick"] = 11 - expiry
    with pytest.raises(ValueError, match="authority disposition"):
        score_trace(trace, offers, [], RECORDS, truth)
