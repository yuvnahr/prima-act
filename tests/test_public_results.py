"""Check the Machine A evidence handoff without generating any model measurements."""
from zipfile import ZipFile

import pytest

from prima_act.benchmarks.data import file_hash, source, write_json
from prima_act.benchmarks.public_results import CORE, COUNTS, EXPECTED, REUSE, export, verify_run
from prima_act.benchmarks.quick_work import DevelopmentDesign, expanded_specs
from prima_act.benchmarks.report import campaign_report, read
from prima_act.benchmarks.research_archive import import_archive
from prima_act.wire import encode


def test_expanded_method_exhibit(tmp_path):
    rows = []
    for stage in ("Dev-Reuse", "Dev-Reuse-1"):
        path = tmp_path / stage / "quick-receipt.json"
        path.parent.mkdir()
        metrics = dict(arm="fixed32-independent", seed=17, offered=1, successes=1)
        cell = dict(key="one", block="0", load=metrics, **metrics,
                    rows=[dict(used={"reader_calls": 2}, ambiguous=False, published=True)])
        write_json(path, dict(purpose="development_only", elapsed_seconds=1, cells=[cell]))
        rows.append(dict(id=stage, status="complete/audited", artifact_scope="run",
                         artifact=path.relative_to(tmp_path).as_posix(), sha256=file_hash(path)))
    write_json(tmp_path / "matrix.json", rows)
    campaign_report(tmp_path, tmp_path / "report")
    summary = read(tmp_path / "report/summary.json")
    assert "development_methods.csv" in summary["exhibit_sha256"]
    method, = summary["tables"]["development_methods"]
    assert (method["offered"], method["successes"], method["reader_calls"]) == (2, 2, 4)


def test_cold_corpus_keeps_wire_order_and_whole_encoder_batches():
    from types import SimpleNamespace
    from prima_act.benchmarks.models import Worker
    chunks = []
    worker = SimpleNamespace(indexed=set(), call=lambda op, texts: chunks.append(list(texts)))
    records = [dict(sha256=str(i), text=str(i)) for i in range(2500)]
    Worker.prepare(worker, records)
    Worker.prepare(worker, records)
    assert list(map(len, chunks)) == [1024, 1024, 452]
    assert sum(chunks, []) == sorted(worker.indexed)


@pytest.fixture
def sample(tmp_path):
    run = tmp_path / "20000101-000000-12345678"
    exhibits = run / "report/exhibits"
    exhibits.mkdir(parents=True)
    for name in ("development_panels", "development_cells", "development_methods", "stages"):
        (exhibits / f"{name}.csv").write_text("fixture\n")
    rows = []
    design = DevelopmentDesign("fixed32", 5_000_000_000, 0.5, {}, None)
    public = dict(units=[dict(id=str(i), group=str(i), question="Which?", edit=source(str(i), "2", "new", "2023-02-01"))
                         for i in range(1024)])
    for stage in sorted(EXPECTED):
        path = run / stage / "receipt.json"
        record = {}
        if stage.startswith("Dev-"):
            record["purpose"] = "development_only"
            path = path.with_name("quick-receipt.json")
        if stage in COUNTS:
            key, count = COUNTS[stage]
            record[key] = count
        if stage == "B02":
            record["selected_fixed"] = design.fixed
        if stage.startswith("Dev-B04"):
            record["timed_queries"] = record["queries"]
        if stage.startswith("Dev-B08"):
            record["ids"] = [f"{stage}-{i}" for i in range(count)]
        if stage.startswith("Dev-certificate"):
            record["integrity"] = {"incomplete_cells": 0}
        if stage == "Report":
            path = run / "report/summary.json"
            record = dict(scope="exploratory_development", independent_review=False,
                          exhibit_sha256={p.name: file_hash(p) for p in exhibits.iterdir()})
        path.parent.mkdir(exist_ok=True)
        if stage.startswith(("Dev-B07", "Dev-B09", "Dev-B10", "Dev-B11", "Dev-Reuse")):
            card = stage.split("-")[1]
            index = (REUSE if card == "Reuse" else CORE[card]).index(stage)
            specs = expanded_specs(card, public, design, index, 64 if card in ("B07", "Reuse") else 128)
            specs = [dict(key=s["key"], arm_name=s["arm_name"], seed=s["seed"], settings=s["settings"],
                          demands=[{"group": d["group"]} for d in s["demands"]]) for s in specs]
            write_json(path.parent / "grid.json", specs)
            record["cells"] = [dict(key=s["key"], arm=s["arm_name"], seed=s["seed"], offered=len(s["demands"]))
                               for s in specs]
            if card == "B11":
                record["alternate_model"] = {"fixture": True}
        write_json(path, record)
        rows.append(dict(id=stage, status="complete/audited", artifact_scope="run",
                         artifact=path.relative_to(run).as_posix(), sha256=file_hash(path)))
    write_json(run / "matrix.json", rows)
    return run, rows


def test_public_archive_round_trip(sample, tmp_path):
    run, _ = sample
    assert len(CORE) == 17 and all(CORE.values())
    assert len([stage for stage in EXPECTED if stage.startswith("Dev-")]) == 69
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
    for stage in ("Dev-B07-15", "Dev-B04-fiqa", "Dev-B11-2", "Dev-B08b", "Controlled-Audit", "Report"):
        with pytest.raises(ValueError, match="missing or unfinished"):
            verify_run(run, [row for row in rows if row["id"] != stage])
    path = run / "Dev-B07-15/grid.json"
    grid = read(path)
    original = path.read_bytes()
    grid[0]["demands"][0]["group"] = grid[0]["demands"][1]["group"]
    path.write_bytes(encode(grid))
    with pytest.raises(ValueError, match="group or repeat"):
        verify_run(run, rows)
    path.write_bytes(original)
    (run / "report/exhibits/development_cells.csv").write_text("modified")
    assert not export(run)
    assert not run.with_suffix(".zip").exists()
    assert "exhibit changed" in read(run / "completion.json")["reason"]
    with ZipFile(run.with_suffix(".incomplete.zip")) as saved:
        assert f"{run.name}/matrix.json" in saved.namelist()
