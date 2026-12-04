import io

import pytest

from prima_act.wire import digest, encode
from prima_act.benchmarks import datasets, research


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
