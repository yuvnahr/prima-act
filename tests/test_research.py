import io
from http.client import IncompleteRead
from types import SimpleNamespace

import pytest

from prima_act.wire import digest, encode
from prima_act.benchmarks import datasets, research, research_workflow, versionqa_sources, wikimedia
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


@pytest.mark.parametrize(("pin_status", "input_status"), [("PASS", "PASS"), ("FAIL", "FAIL"), ("NOT RUN", "BLOCKED")])
def test_scoped_readiness_requires_its_pins_without_inheriting_unrelated_inputs(tmp_path, monkeypatch, pin_status, input_status):
    model = tmp_path / "models-cuda.json"
    model.write_bytes(b"fixture")
    monkeypatch.setattr(research_workflow.subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
    monkeypatch.setattr(research_workflow, "verify_bundle", lambda *_: {})
    monkeypatch.setattr(research_workflow, "model_files", lambda *_: model)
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
