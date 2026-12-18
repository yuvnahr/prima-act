"""Check the Machine A evidence handoff without generating any model measurements."""
from zipfile import ZipFile

import pytest

from prima_act.benchmarks.data import file_hash, source, write_json
from prima_act.benchmarks.public_results import CORE, COUNTS, EXPECTED, REUSE, export, verify_run
from prima_act.benchmarks.quick_work import DevelopmentDesign, expanded_specs, public_timing
from prima_act.benchmarks.report import audit_stage_artifacts, campaign_report, read
from prima_act.benchmarks.research_archive import import_archive
from prima_act.wire import encode


def test_public_schedule_is_fixed_from_successful_development_measurements():
    draft = dict(primary_deadline_ns=8_000_000_000, warm_offer_interval_ns=10_000_000_000,
                 service_rate=1, selected_fixed="fixed32", results={"fixed32": {"successful": 3}})
    delivery = dict(passed=True, successes=dict(fixed32=1, independent=2), p90_ns=40_000_000_000, reader_output_cap=96)
    assert public_timing(draft, delivery) == (80_000_000_000, 0.025)
    with pytest.raises(ValueError, match="delivery check"):
        public_timing(draft, delivery | {"successes": dict(fixed32=0, independent=2)})
    with pytest.raises(ValueError, match="zero pilot"):
        public_timing(draft | {"results": {"fixed32": {"successful": 0}}}, delivery)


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


def test_paired_exhibit_retains_misses_and_excludes_unmatched_deadline_tail(tmp_path):
    def cell(arm, successes):
        offers = [dict(id=str(i), group=str(i), scheduled_at=i, deadline=i+10, published=bool(s),
                       success=bool(s), used={"reader_calls": s}, ambiguous=i == 3) for i, s in enumerate(successes)]
        return dict(key=arm, arm=arm, block="000", seed=17, load={}, rows=offers,
                    offered=len(offers), successes=sum(successes))

    rows = []
    for stage in ("Dev-Reuse", "Dev-B07-1"):
        path = tmp_path / stage / "quick-receipt.json"
        path.parent.mkdir()
        cells = [cell("fixed32-independent", [1, 1, 0, 0]), cell("fixed32-restart", [0, 0, 1, 0])]
        write_json(path, dict(purpose="development_only", elapsed_seconds=1, cells=cells))
        rows.append(dict(id=stage, status="complete/audited", artifact_scope="run",
                         artifact=path.relative_to(tmp_path).as_posix(), sha256=file_hash(path)))
    rows.append(dict(id="Dev-Reuse-1", status="partial", reason="deadline"))
    write_json(tmp_path / "matrix.json", rows)
    campaign_report(tmp_path, tmp_path / "report")
    summary = read(tmp_path / "report/summary.json")
    assert "development_pairs.csv" in summary["exhibit_sha256"]
    pair, = summary["tables"]["development_pairs"]
    assert pair == dict(candidate="fixed32-independent", baseline="fixed32-restart", seed=17, offered=4,
                        wins=2, losses=1, ties=1, unknown_labels=1, success_delta=0.25,
                        candidate_successes=2, baseline_successes=1, reader_calls_delta=1)
    assert {r["panel"] for r in summary["tables"]["development_methods"]} == {"Reuse"}


def test_deadline_tolerates_only_recorded_truncated_last_resource_line(tmp_path):
    path = tmp_path / "logs/Dev-B09.resources.jsonl"
    path.parent.mkdir()
    path.write_bytes(b'{"controller_cpu_ns":1000000000}\n{"compute_ns":')
    artifact = tmp_path / "logs/Dev-B09.execution.json"
    write_json(artifact, dict(status="deadline"))
    row = dict(id="Dev-B09", status="partial", reason="deadline", worker_resource_rows_unparsed=1,
               worker_resources_sha256=file_hash(path), artifact_scope="run", controller_cpu_seconds=1,
               artifact="logs/Dev-B09.execution.json", sha256=file_hash(artifact))
    assert audit_stage_artifacts(tmp_path, [row]) == {"Dev-B09": artifact}
    for change in (dict(status="complete/audited"), dict(worker_resource_rows_unparsed=0)):
        with pytest.raises(ValueError):
            audit_stage_artifacts(tmp_path, [row | change])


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
    for name in ("development_panels", "development_cells", "development_methods", "development_pairs", "stages"):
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
            record["results"] = {design.fixed: dict(successful=5)}
        if stage == "Delivery-Check":
            record.update(passed=True, reader_output_cap=96, successes=dict(fixed32=2, independent=1), p90_ns=3_000_000_000)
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


def test_time_limited_run_requires_matching_groups_and_labels_archive(sample):
    run, rows = sample
    by_stage = {row["id"]: row for row in rows}
    skipped = set(CORE["B07"][1:] + REUSE[1:])
    for stage in skipped:
        by_stage[stage] = dict(id=stage, status="deferred", reason="insufficient time for another pair")
    with pytest.raises(ValueError, match="populations differ"):
        verify_run(run, [r if r["id"] == "Dev-B07-1" else by_stage[r["id"]] for r in rows])
    cutoff = dict(by_stage)
    cutoff["Dev-B07-1"] = next(row for row in rows if row["id"] == "Dev-B07-1")
    cutoff["Dev-Reuse-1"] = dict(id="Dev-Reuse-1", status="partial", reason="deadline")
    assert set(verify_run(run, list(cutoff.values()))) == skipped - {"Dev-B07-1"}
    (run / "matrix.json").write_bytes(encode(list(by_stage.values())))
    assert export(run)
    completion = read(run / "completion.json")
    assert completion["status"] == "limited" and completion["paired_groups"] == 64
    assert set(completion["unfinished"]) == skipped
    assert run.with_suffix(".limited.zip.sha256").is_file()
