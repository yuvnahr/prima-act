"""Pre-rental tests never contact Google or create live approvals."""
from hashlib import sha256
from io import BytesIO
import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from prima_act.benchmarks import history_audit, qualification_release as qr
from prima_act.benchmarks.input_steward import package, select
from prima_act.benchmarks.input_store import save, sha
from prima_act.wire import digest, encode
from tools import cloud_handoff as cloud


def test_scan_leads():
    from collections import Counter
    stats = Counter()
    stream = BytesIO(b"x" * ((1 << 20) - 2) + b"Q12/P5 Q5\\/P9 Q1/P3")
    assert history_audit.scan(stream, stats, {"Q12/P5", "Q5/P9"}) == {"Q12/P5", "Q5/P9"}
    assert stats == {"scanned": 1}


def test_pending_and_release(tmp_path, monkeypatch):
    pool = dict(passages=["one", "two"], question="fixture?")
    source = save(tmp_path / "pool.json", pool)
    candidate = save(tmp_path / "candidate.json", select(pool))
    save(tmp_path / "provenance.json", dict(candidate=sha(candidate), pool=sha(source),
                                           dataset="fixture", revision="test", license="synthetic"))
    monkeypatch.setattr(qr, "release", lambda: "revision")
    deployment = qr.deployment()
    record = qr.request(tmp_path)
    work = tmp_path / "work"

    def build():
        return qr.approved(tmp_path, record, deployment, work, "revision")

    with pytest.raises(ValueError, match="review"):
        build()
    record.update(reviewer="tester", permission_reference="test grant", reviewed_utc="2020-01-01T00:00:00Z",
                  previously_exposed=True, authorized_for_both_runners=True)
    deployment.update(study="vm-qualification-fixture", start_utc="2099-01-01T00:00:00Z", skew_ms=250,
                      expires="2099-01-01T02:00:00Z", owner="tester", budget_reference="test budget",
                      shutdown_reference="test shutdown", exchange_prefix="fixture-pa-12345678",
                      folders={r: "fixture-folder-" + r for r in qr.ROLES},
                      homes={r: str(tmp_path / r) for r in qr.ROLES},
                      custody={s: str(tmp_path / "custody" / s) for s in "AB"},
                      provider_stops={s: "2099-01-01T01:30:00Z" for s in "AB"},
                      minimum_free_bytes=5 << 20, storage_bytes=1 << 30)
    with pytest.raises(ValueError, match="independent"):
        build()
    deployment["owner"] = "different"
    recipe = build()
    for role, spec in recipe["roles"].items():
        ref = package(recipe, work, role, spec, "revision", True)
        assert ref["side"] == role and ref["store"] == "drive://fixture-folder-" + role
        objects = list((work / "drive-export" / role / ref["manifest_sha256"]).iterdir())
        assert len(objects) == (1 if role == "verifier" else 2)
    assert recipe["roles"]["A"]["settings"]["peer"] == recipe["roles"]["B"]["settings"]["publish"]
    deployment["provider_stops"]["A"] = "2099-01-01T00:01:00Z"
    with pytest.raises(ValueError, match="cutoff"):
        build()
    with pytest.raises(ValueError, match="independent digest"):
        qr.retained(source, "a" * 64)
    candidate.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        qr.request(tmp_path)


def test_cloud_plan(monkeypatch, capsys):
    monkeypatch.setattr(cloud.subprocess, "run", lambda *a, **k: pytest.fail("dry run wrote"))
    cloud.provision("fixture-project", "abc12345", "us-central1", False)
    commands = capsys.readouterr().out
    assert commands.count("service-accounts create") == 3
    assert commands.count("buckets create") == 4
    assert commands.count("objectCreator") == 4 and commands.count("objectViewer") == 8
    assert "compute instances" not in commands and "keys create" not in commands
    assert cloud.grants("A", "returnB") == cloud.grants("verifier", "readyA") == set()
    with pytest.raises(ValueError):
        cloud.layout("--project=other", "abc12345")


@pytest.mark.parametrize("failure", [None, "other-folder", "writer", "corrupt", "other-return", "delete"])
def test_cloud_probes(monkeypatch, failure):
    folders = {role: "folder-test-" + role for role in (*cloud.ROLES, "steward")}
    monkeypatch.setattr(cloud, "tokens", lambda emails: {r: r for r in emails})
    writes = {}

    def request(url, role, data=None):
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        if url.startswith(cloud.DRIVE):
            body = ("PRIMA-ACT read probe " + role + "\n").encode()
            if "q" in query:
                assert sha256(body).hexdigest() in query["q"][0]
                return encode(dict(files=[dict(id="example-probe", parents=[folders[role]])]))
            if "alt" in query:
                return body if failure != "corrupt" else b"bad"
            folder = parsed.path.split("/")[-1]
            if folder != folders[role] and failure != "other-folder":
                raise HTTPError(url, 404, "not found", {}, None)
            return encode(dict(id=folder, trashed=False, mimeType="application/vnd.google-apps.folder",
                               capabilities=dict(canEdit=failure == "writer", canAddChildren=False)))
        bucket = parsed.path.split("/b/")[1].split("/")[0]
        own = bucket.endswith("-" + role.lower())
        if data:
            assert own and query["ifGenerationMatch"] == ["0"]
            writes[bucket] = data
            return b"{}"
        if "permissions" in query:
            return encode(dict(permissions=["storage.objects.delete"] if failure == "delete" else
                               ["storage.objects.create"] if own else []))
        if not own and (role == "verifier") != ("-return-" in bucket) and failure != "other-return":
            raise HTTPError(url, 403, "forbidden", {}, None)
        return writes[bucket]

    monkeypatch.setattr(cloud, "request", request)
    if failure:
        with pytest.raises(ValueError):
            cloud.probe("fixture-project", "abc12345", folders)
    else:
        cloud.probe("fixture-project", "abc12345", folders)
        assert len(writes) == 4


def test_coverage_requires_all_histories_and_keeps_families():
    names = history_audit.COHORTS
    report = {"histories": {n: {"review_ids": ["one"] if n == "prima_act" else []} for n in names}}
    rows = {n: dict(custodian_verified_complete=True, additional_native_ids=[], custodian="test",
                    coverage_reference="synthetic", verified_utc="2020-01-01T00:00:00Z") for n in names}
    decision = dict(audit_sha256=digest(encode(report)), histories=rows)
    universe = {"f": [("one", set(), True), ("two", set(), True)]}
    ids, history = history_audit.bind(report, decision, universe)
    assert ids["prima_act"] == history["prima_act"]["native_ids"] == ["one", "two"]
    rows["prima_act"]["additional_native_ids"] = ["missing"]
    with pytest.raises(ValueError, match="unmapped"):
        history_audit.bind(report, decision, universe)
    rows["prima_act"]["additional_native_ids"] = []
    rows["prefix_risk"]["custodian_verified_complete"] = None
    with pytest.raises(ValueError, match="unresolved"):
        history_audit.bind(report, decision, universe)
    del rows["prefix_risk"]
    with pytest.raises(ValueError, match="incomplete"):
        history_audit.bind(report, decision, universe)


def test_steward_rejects_stale_exposure(tmp_path, monkeypatch):
    from prima_act.benchmarks import bootstrap_data, input_steward
    data = tmp_path / "data"
    registry = save(data / "exposure.json", dict.fromkeys(history_audit.COHORTS))
    save(data / "prepared/wikifactdiff/census.json", {})
    monkeypatch.setattr(input_steward, "valid", lambda *args: True)
    monkeypatch.setattr(bootstrap_data, "development_pins", lambda _: ({"exposure_registry_sha256": "a" * 64}, {}))
    with pytest.raises(ValueError, match="different exposure"):
        input_steward.derive(dict(derive=["wiki"], exposure_sha256=sha(registry)), tmp_path, data)
