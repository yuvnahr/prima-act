from base64 import b64encode
from struct import pack
from zipfile import ZipFile

import pytest

from prima_act.benchmarks import beir_index, natural_review, research_archive, research_reservations, research_review
from prima_act.benchmarks import quick_work, secondary_audit, versionrag_export
from prima_act.benchmarks.research_design import simulated_power
from prima_act.benchmarks.data import citation, file_hash, source, write_json
from prima_act.wire import digest, encode, read_json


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


def test_secondary_pair_bounds_preserve_the_observed_side():
    reference = dict(arm="B", planned_ids=["a", "b"], rows=[dict(id="a", success=True), dict(id="b", success=False)])
    candidate = dict(arm="C", planned_ids=["a", "b"], rows=[dict(id="a", success=True)])
    pair = secondary_audit.compare(reference, candidate)
    assert pair["audited"] == 1 and pair["planned"] == 2 and pair["ties"] == 1
    assert pair["absolute_delta_bounds"] == [0, 0.5]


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
    monkeypatch.setattr(quick_work, "materialize_cell", lambda *_: pytest.fail("a sealed cell started again"))
    quick_work.execute_grid(new, [spec], lambda _: [], lambda _: None, None, previous_grid=old)
    assert visited == [cell]
    with pytest.raises(ValueError, match="different grid inputs"):
        quick_work.execute_grid(new, [spec | {"seed": 18}], lambda _: [], lambda _: None, None, previous_grid=old)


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
