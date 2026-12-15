import io
from http.client import IncompleteRead
from types import SimpleNamespace

import pytest

from prima_act.wire import digest, encode
from prima_act.benchmarks import datasets, research, research_assurance, research_workflow, versionqa_sources, wikimedia
from prima_act.benchmarks.data import citation, source


def test_public_verification_continues_after_missing_and_corrupt_files(monkeypatch, tmp_path):
    names = ["beir/fiqa.zip", "beir/nfcorpus.zip", "beir/scifact.zip"]
    pins = {name: ("https://example.invalid", "sha256", digest(b"valid"), {}) for name in names}
    monkeypatch.setattr(datasets, "sources", lambda: pins)
    monkeypatch.setattr(datasets, "fetch", lambda *args, **kwargs: pytest.fail("offline verification fetched bytes"))
    (tmp_path / "beir").mkdir()
    (tmp_path / names[1]).write_bytes(b"corrupt")
    (tmp_path / names[2]).write_bytes(b"valid")
    rows = research.capture(tmp_path, ["B04"], online=False, seconds=0, storage_bytes=0)
    assert [(row["located"], row["hash_verified"]) for row in rows.values()] == [
        ("BLOCKED", "NOT RUN"), ("PASS", "FAIL"), ("PASS", "PASS")]
    assert "1/3 selected files match release pins" in research.render(rows)


def test_public_verification_keeps_unstarted_files_when_wall_expires(monkeypatch, tmp_path):
    names = ["beir/fiqa.zip", "beir/nfcorpus.zip"]
    monkeypatch.setattr(datasets, "sources", lambda: {
        name: ("https://example.invalid", "sha256", digest(b"valid"), {}) for name in names})
    (tmp_path / "beir").mkdir()
    for name in names:
        (tmp_path / name).write_bytes(b"valid")
    tick = [0]
    monkeypatch.setattr(research, "monotonic", lambda: tick[0])

    def hash_once(_path):
        assert tick[0] == 0
        tick[0] = 3
        return digest(b"valid")

    monkeypatch.setattr(research, "file_hash", hash_once)
    progress = []
    rows = research.capture(tmp_path, ["B04"], online=False, seconds=3, storage_bytes=0, deadline=3,
                            checkpoint=lambda current: progress.append([row["hash_verified"] for row in current.values()]))
    assert list(rows) == names
    assert progress == [["NOT RUN", "NOT RUN"], ["RUNNING", "NOT RUN"], ["PASS", "NOT RUN"]]


def test_bounded_download_rejects_oversize_and_preserves_verified_target(monkeypatch, tmp_path):
    payload = b"valid"
    monkeypatch.setattr(datasets, "urlopen", lambda *args, **kwargs: io.BytesIO(payload))
    path = tmp_path / "data"
    args = (path, "https://example.invalid", "sha256", digest(payload))
    with pytest.raises(ValueError, match="storage budget"):
        datasets.fetch(*args, max_bytes=len(payload) - 1)
    assert not list(tmp_path.iterdir())
    datasets.fetch(*args, max_bytes=len(payload))
    datasets.fetch(*args, max_bytes=0)
    assert path.read_bytes() == payload


def test_asset_bill_binds_the_pins_and_separates_cache_from_archive_bytes(monkeypatch, tmp_path):
    from pathlib import Path
    from tools import final_asset_bill

    project = Path(__file__).resolve().parents[1]
    data, release = tmp_path / "data", tmp_path / "release"
    (data / "beir").mkdir(parents=True)
    release.mkdir()
    payload = b"valid release"
    member = "beir/fiqa.zip"
    (data / member).write_bytes(payload)
    source = {member: ("https://example.invalid/source", "sha256", digest(payload),
                      dict(source="fixture", revision="fixture-pin", license="fixture"))}
    monkeypatch.setattr(datasets, "sources", lambda: source)
    monkeypatch.setattr(final_asset_bill, "sources", lambda: source)
    monkeypatch.setattr(final_asset_bill.subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
    final = tmp_path / "private.zip"
    final.write_bytes(b"archive")
    (release / "inventory.json").write_bytes(encode(dict(private_archive=dict(
        sha256=digest(b"archive"), archive_bytes=7, raw_bytes=11))))
    bom = final_asset_bill.inventory(project, data, release, final=final)
    assert bom["storage"]["verified_cache_bytes"] == len(payload)
    assert bom["storage"]["final_diagnostics_archive_bytes"] == 7
    assert bom["assets"]["Run 2 raw"]["status"] == "BLOCKED"
    bom["assets"]["datasets/" + member]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="contradicts the public release pin"):
        final_asset_bill.verify(bom, release)


def test_report_rejects_altered_receipt(tmp_path):
    path = tmp_path / "receipt.json"
    rows = {"beir/fiqa.zip": {"hash_verified": "FAIL"}}
    record = dict(schema=1, kind="public-release-inputs", files=rows, sha256=digest(encode(rows)))
    path.write_bytes(encode(record))
    assert research.receipt(path) == rows
    rows["beir/fiqa.zip"]["hash_verified"] = "PASS"
    path.write_bytes(encode(record))
    with pytest.raises(ValueError, match="receipt differs"):
        research.receipt(path)


def test_report_uses_completed_scope_after_new_attempt_reaches_only_public_inputs(tmp_path):
    history = tmp_path / "receipts"
    history.mkdir()

    def capture(name):
        rows = {name: dict(expected=1, present=1, hash_verified="PASS", problem=None)}
        pin = digest(encode(rows))
        value = encode(dict(schema=1, kind="public-release-inputs", files=rows, sha256=pin))
        (history / f"{pin}.json").write_bytes(value)
        (tmp_path / "public-inputs.json").write_bytes(value)
        return pin

    earlier = capture("beir/fiqa.zip")
    workflow = dict(public_input_sha256=earlier, stages={"public release pins": {"status": "PASS"}})
    (tmp_path / "readiness.json").write_bytes(encode(dict(record=workflow, sha256=digest(encode(workflow)))))
    capture("other-input")
    options = SimpleNamespace(mode="Report", output=tmp_path, watchdog_dir=None, public_only=False)
    assert research.execute(options, float("inf")) == 0
    assert "beir/fiqa.zip" in (tmp_path / "public-inputs.md").read_text(encoding="utf-8")
    assert "other-input" in (tmp_path / "public-inputs.json").read_text(encoding="utf-8")


def test_acquisition_rejects_an_out_of_scope_card_before_touching_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(research.subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
    monkeypatch.setattr(research_assurance, "open_attestation", lambda *_: ({"scope": ["B04"]}, tmp_path))
    monkeypatch.setattr(research, "capture", lambda *args, **kwargs: pytest.fail("out-of-scope input was opened"))
    options = SimpleNamespace(mode="Verify", output=tmp_path, watchdog_dir=None, public_only=False,
                              study_attestation=tmp_path / "approval.json", study_attestation_sha256="b" * 64,
                              card=["B08a"])
    with pytest.raises(ValueError, match="outside the attested scope"):
        research.execute(options, float("inf"))


@pytest.mark.parametrize(("pin_status", "input_status"), [("PASS", "PASS"), ("FAIL", "FAIL"), ("NOT RUN", "BLOCKED")])
def test_scoped_readiness_requires_its_pins_without_inheriting_unrelated_inputs(tmp_path, monkeypatch, pin_status, input_status):
    model = tmp_path / "models-cuda.json"
    model.write_bytes(b"fixture")
    monkeypatch.setattr(research_workflow.subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
    monkeypatch.setattr(research_workflow, "verify_bundle", lambda *_: {})
    monkeypatch.setattr(research_workflow, "acquire_models", lambda *_, **kwargs: model)
    monkeypatch.setattr(research_workflow, "verify_saved", lambda *_: {})
    options = SimpleNamespace(mode="Verify", offline=True, data=tmp_path, run_root=tmp_path, device="cuda",
                              card=["B08a"], preparation_seconds=30)
    record = research_workflow.assess(options, {"versionqa-legal/README.md": {"hash_verified": pin_status}}, tmp_path)
    assert record["checked_cards"] == ("B08a",) and record["attested_cards"] is None
    assert record["scoped_study"]["inputs_verified"]["status"] == input_status
    assert "prepared WikiFactDiff" not in record["scoped_study"]["inputs_verified"]["required"]
    assert record["scoped_study"]["approved_to_run"]["status"] != "PASS"
    assert record["stages"]["strict research readiness"]["status"] == "BLOCKED"


def test_versionqa_coordinates_round_trip_unicode_and_reject_ambiguity():
    original = "é🔗 before\nunique — quoted\nafter before"
    chunk = "unique — quoted"
    mapping = versionqa_sources.locate(original, chunk)
    assert mapping["status"] == "exact"
    start, end = mapping["codepoints"]
    assert original[start:end] == chunk
    start, end = mapping["bytes"]
    assert original.encode("utf-8")[start:end] == chunk.encode("utf-8")
    assert versionqa_sources.locate(original, "before") == {"status": "ambiguous"}
    assert versionqa_sources.locate(original, "Unique") == {"status": "no_exact_match"}
    assert versionqa_sources.matching_version("versionqa-software", "corpus/cmdline_39.md", "3.9", "39")
    assert not versionqa_sources.matching_version("versionqa-software", "corpus/cmdline_38.md", "3.9", "39")


def test_versionqa_projects_only_the_published_subspan(tmp_path):
    original = "\u00e9\nword \U0001f4ce tail"
    chunk = "word \U0001f4ce"
    raw = original.encode()
    (tmp_path / "original.md").write_bytes(raw)
    record = source("doc", "3.9", chunk, "2020-01-01")
    position = versionqa_sources.locate(original, chunk)
    mapping = {"revision": "release-pin", "documents": {"original.md": {"sha256": digest(raw),
                "license": "fixture", "url": "https://example.invalid/original"}},
               "chunks": {"id": position | {"version": "3.9", "path": "original.md"},
                          "ambiguous": {"status": "ambiguous"}}}
    span = citation(record, 5, 6)
    projected = versionqa_sources.project_span(span, "id", mapping, tmp_path, record)
    assert projected["codepoints"] == [7, 8] and projected["bytes"] == [8, 12]
    assert versionqa_sources.project_span(span, "ambiguous", mapping, tmp_path, record)["status"] == "UNKNOWN"
    (tmp_path / "original.md").write_bytes(raw + b"!")
    with pytest.raises(ValueError, match="original bytes changed"):
        versionqa_sources.project_span(span, "id", mapping, tmp_path, record)


def test_wikimedia_retries_incomplete_page_as_a_whole(monkeypatch):
    class Page(io.BytesIO):
        headers = {}

    attempts = []
    sleeps = []

    def open_page(request, timeout):
        attempts.append(request.full_url)
        if len(attempts) == 1:
            raise IncompleteRead(b'{"query":')
        return Page(b'{"query":{"pages":[]}}')

    monkeypatch.setattr(wikimedia, "urlopen", open_page)
    monkeypatch.setattr(wikimedia, "sleep", sleeps.append)
    url = "https://en.wikipedia.org/w/api.php"
    assert wikimedia.revision_page(url, "Example/1.0") == {"query": {"pages": []}}
    assert attempts == [url, url]
    assert sleeps == [1]


def test_versionqa_legal_lineage_keeps_snapshot_date_separate_from_effective_time(tmp_path):
    catalog = tmp_path / "SOURCES.md"
    catalog.write_bytes(b"| act | 2 | https://www.legislation.gov.uk |\n")
    first = "corpus/act/part_1/original.md"
    second = "corpus/act/part_1/later.md"
    documents = {first: dict(url="https://www.legislation.gov.uk/ukpga/2003/1/part/1/2020-01-01", version="2020-01-01"),
                 second: dict(url="https://www.legislation.gov.uk/ukpga/2003/1/part/1/2020-07-01", version="2020-07-01")}
    mapping = dict(revision="fixture", source_inventory_sha256=digest(catalog.read_bytes()), license_inventory_sha256="fixture",
                   documents=documents, chunks={"chunk": {"path": first, "status": "ambiguous"}})
    result = versionqa_sources.authority_catalog("versionqa-legal", mapping, tmp_path)
    row = versionqa_sources.chunk_authority("chunk", "act", mapping, result)
    assert row["lineage"] == "ukpga/2003/1" and row["snapshot_date"] == "2020-01-01" and row["effective_at"] is None
    assert versionqa_sources.chunk_authority("chunk", "other", mapping, result)["status"] == "UNKNOWN"
    documents[second]["url"] = documents[second]["url"].replace("/2003/1/", "/2003/2/")
    assert versionqa_sources.authority_catalog("versionqa-legal", mapping, tmp_path)["coverage"] == {"UNKNOWN": 2}
