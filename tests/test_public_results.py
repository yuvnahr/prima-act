"""Check the Machine A evidence handoff without generating any model measurements."""
from zipfile import ZipFile

import pytest

from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.public_results import CORE, COUNTS, EXPECTED, export, verify_run
from prima_act.benchmarks.report import read
from prima_act.benchmarks.research_archive import import_archive


@pytest.fixture
def sample(tmp_path):
    run = tmp_path / "20000101-000000-12345678"
    exhibits = run / "report/exhibits"
    exhibits.mkdir(parents=True)
    for name in ("development_panels", "development_cells", "stages"):
        (exhibits / f"{name}.csv").write_text("fixture\n")
    rows = []
    for stage in sorted(EXPECTED):
        path = run / stage / "receipt.json"
        record = {}
        if stage.startswith("Dev-"):
            record["purpose"] = "development_only"
            path = path.with_name("quick-receipt.json")
        if stage in COUNTS:
            key, count = COUNTS[stage]
            record[key] = count
        if stage.startswith("Dev-certificate"):
            record["integrity"] = {"incomplete_cells": 0}
        if stage == "Report":
            path = run / "report/summary.json"
            record = dict(scope="exploratory_development", independent_review=False,
                          exhibit_sha256={p.name: file_hash(p) for p in exhibits.iterdir()})
        path.parent.mkdir(exist_ok=True)
        if stage.startswith(("Dev-B07", "Dev-B09", "Dev-B10", "Dev-B11")):
            write_json(path.parent / "grid.json", [dict(key="fixture", demands=[{}])])
            record["cells"] = [dict(key="fixture", offered=1)]
            if stage == "Dev-B11":
                record["alternate_model"] = {"fixture": True}
        write_json(path, record)
        rows.append(dict(id=stage, status="complete/audited", artifact_scope="run",
                         artifact=path.relative_to(run).as_posix(), sha256=file_hash(path)))
    write_json(run / "matrix.json", rows)
    return run, rows


def test_public_archive_round_trip(sample, tmp_path):
    run, _ = sample
    assert len(CORE) == 17 and [k for k, v in CORE.items() if not v] == ["B08b"]
    assert len([stage for stage in EXPECTED if stage.startswith("Dev-")]) == 31
    for file in ("logs/test.log", "setup/readiness.json", "development-use/id.json", "fixtures/venv/python.exe"):
        path = run / file
        path.parent.mkdir(parents=True)
        path.write_bytes(b"example")
    assert export(run)
    archive = run.with_suffix(".zip")
    sha = run.with_suffix(".zip.sha256").read_text().split()[0]
    restored, count = import_archive(archive, sha, tmp_path / "restored", 2**24)
    expected = {p.relative_to(run) for p in run.rglob("*") if p.is_file() and "venv" not in p.parts}
    assert count == len(expected)
    assert all(file_hash(run / file) == file_hash(restored / file) for file in expected)
    assert read(restored / "completion.json")["status"] == "complete"


def test_missing_or_changed_evidence_is_never_complete(sample):
    run, rows = sample
    for stage in ("Dev-B07-2", "Dev-B04-fiqa", "Dev-B11", "Controlled-Audit", "Report"):
        with pytest.raises(ValueError, match="missing or unfinished"):
            verify_run(run, [row for row in rows if row["id"] != stage])
    (run / "report/exhibits/development_cells.csv").write_text("modified")
    assert not export(run)
    assert not run.with_suffix(".zip").exists()
    assert "exhibit changed" in read(run / "completion.json")["reason"]
    with ZipFile(run.with_suffix(".incomplete.zip")) as saved:
        assert f"{run.name}/matrix.json" in saved.namelist()
