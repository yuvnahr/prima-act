import ctypes as c
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter, perf_counter_ns
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from prima_act.benchmarks.data import citation, file_hash, source, write_json
from prima_act.benchmarks.certificate import PANEL
from prima_act.benchmarks.quick import Scheduler
from prima_act.benchmarks import quick_panels, research_reservations
from prima_act.benchmarks.quick_plan import SEED, STAGES, V2, allocation, choose, compatible_timings, forecast
from prima_act.benchmarks.quick_process import NS, run_owned
from prima_act.benchmarks.quick_report import outcomes, render, retained_jsonl
from prima_act.benchmarks.quick_work import DevelopmentDesign, matched_specs, prepare_development
from prima_act.benchmarks.report import campaign_report


def test_short_boundary_and_timing_reuse_still_reruns_short_work():
    first, _, race = STAGES[:3]
    previous = {"B00": 899, "B03": 900}
    rows = [forecast(stage, previous) for stage in (first, race)]
    assert rows[0]["coverage"] == "full"
    assert rows[1]["coverage"] == "full" and rows[1]["selected_size"] == 2048
    assert forecast(race, {"B03": None})["timing_source"].startswith("provisional")
    assert forecast(race, {})["timing_source"].startswith("provisional")
    for _ in range(2):
        assert choose(rows, 1100)["admitted"] == ["B00"]
    assert choose(rows, 1000)["short_conflict"]
    assert choose(rows, 1100, blocked=["B00"])["admitted"] == ["B03"]

    host = dict(cpu="fixture", windows="fixture", logical_processors=1, ram_total_bytes=1, gpu=[])
    fingerprint = dict(host=host, code="a" * 40, working_source_sha256="b" * 64)
    evidence = [dict(fingerprint=fingerprint, timings=[
        dict(id="B00", status="complete/audited", coverage="full", elapsed_seconds=899, planned=1),
        dict(id="B03", status="partial", coverage="full", elapsed_seconds=1),
        dict(id="B07", status="complete/audited", coverage="sampled", elapsed_seconds=1),
    ])]
    assert compatible_timings(evidence, "different") == {}
    assert compatible_timings(evidence, fingerprint) == {"B00": 899}


def test_fixture_only_report_verifies_receipts(tmp_path):
    for stage in ("B00", "B03"):
        (tmp_path / stage).mkdir()
    write_json(tmp_path / "plan.json", dict(purpose="fixture_gate", mandatory=["B00", "B01", "B03"]))
    fixture = tmp_path / "B00/receipt.json"
    race = tmp_path / "B03/receipt.json"
    write_json(fixture, dict(fixtures=dict(smoke=dict(numerator=3, denominator=8), probe68=dict(numerator=1, denominator=5))))
    write_json(race, dict(matrix_conditions=270, stress={"offered": 2048}))
    write_json(tmp_path / "matrix.json", [dict(id=id, status="complete/audited", artifact=path.relative_to(tmp_path).as_posix(),
                                              sha256=file_hash(path)) for id, path in (("B00", fixture), ("B01", fixture), ("B03", race))])
    render(tmp_path)
    assert (tmp_path / "report.md").read_text(encoding="utf-8").count("complete/audited") == 3
    race.write_bytes(race.read_bytes() + b" ")
    with pytest.raises(ValueError, match="B03 receipt changed"):
        render(tmp_path)


def test_fake_clock_allocates_one_origin_and_keeps_partial_receipts(tmp_path):
    now = [0]
    handles = []
    run = tmp_path / "run"
    run.mkdir()

    def invoke(argv, stop, log, **kwargs):
        handles.append((argv, stop))
        assert now[0] < stop
        now[0] += min(3 * NS, stop - now[0])
        if argv == ["missing"]:
            raise FileNotFoundError("fixture")
        return None if argv == ["stalled"] else 0

    args = SimpleNamespace(run=run, entered=0, frequency=NS, budget=10)
    scheduler = Scheduler(args, [], clock=lambda: now[0], invoke=invoke)
    assert scheduler.run_stage("first", ["fast"], 5)
    assert not scheduler.run_stage("second", ["stalled"], 2, coverage="full")
    assert not scheduler.run_stage("third", ["missing"], 20)
    assert handles == [(["fast"], 5 * NS), (["stalled"], 5 * NS), (["missing"], 8 * NS)]
    assert scheduler.rows["second"]["coverage"] == "none"
    assert scheduler.rows["third"]["reason"].startswith("launch failure")
    assert not scheduler.run_stage("late", ["fast"], 10)
    assert scheduler.rows["late"]["status"] == "omitted"


def test_certificate_forecasts_are_opt_in_and_keep_baseline_ids(tmp_path):
    off, on = tmp_path / "off", tmp_path / "on"
    off.mkdir()
    on.mkdir()
    args = dict(entered=0, frequency=NS, budget=18000)
    ordinary = Scheduler(SimpleNamespace(run=off, **args), [], clock=lambda: 0)
    enabled = Scheduler(SimpleNamespace(run=on, include_certificates=True, **args), [], clock=lambda: 0)
    baseline, extended = ordinary.forecast({}, 10), enabled.forecast({}, 10)
    assert all(extended[key] == row for key, row in baseline.items())
    assert "certificate_panel" not in ordinary.plan and enabled.plan["certificate_panel"]["id"] == PANEL
    core = extended[f"{PANEL}-core"]
    assert core["selected_size"] == core["unit_size"] == 2
    assert core["paid_calls"] == 4 * core["selected_size"]
    assert core["projected_seconds"] >= 3000
    statuses = [dict(fingerprint="host", timings=[dict(id=f"{PANEL}-core", status="complete/audited", coverage="full",
                                                        elapsed_seconds=3)])]
    assert compatible_timings(statuses, "host") == {}


def test_v2_stress_forecast_prices_every_arm_through_its_last_deadline(tmp_path):
    scheduler = Scheduler(SimpleNamespace(run=tmp_path, entered=0, frequency=NS, budget=18000,
                                          include_certificates=True, profile=V2), [], clock=lambda: 0)
    pilot = tmp_path / "B02"
    pilot.mkdir()
    write_json(pilot / "pilot.json", dict(primary_deadline_ns=60 * NS, service_rate=.02))
    row = scheduler.forecast({}, 40)[f"{PANEL}-stress"]
    assert row["selected_size"] == 3
    scheduler.price_trace(row, 40)
    assert row["trace_window_seconds"] == pytest.approx(4 * (60 + 2 / (.3 * .02)))
    assert allocation(row) > row["trace_window_seconds"]
    next_unit = dict(row)
    scheduler.price_trace(next_unit, 40, stress_index=4)
    assert next_unit["trace_window_seconds"] == pytest.approx(4 * (30 + 2 / (1.2 * .02)))
    assert allocation(next_unit) < allocation(row)


def test_development_prepare_and_grid_never_read_reserved_truth(tmp_path, monkeypatch):
    prepared = tmp_path / "prepared"
    prepared.mkdir()
    units, truth = [], []
    for i in range(128):
        identity = f"q{i}"
        records = [source(identity, str(j), f"record {i} version {j}", f"202{j}-01-01") for j in (1, 2)]
        initial, edit = records
        units.append(dict(id=identity, group=f"g{i}", initial=initial, edit=edit, question=f"Question {i}?"))
        truth.append(dict(id=identity, provenance="fixture", labels=[
            dict(aliases=[row["text"]], support_sets=[[citation(row)]]) for row in records]))
    names = ("development.public.json", "development.truth.json")
    for name, rows in zip(names, (units, truth), strict=True):
        write_json(prepared / name, {"units": rows})
    write_json(prepared / "census.json", dict(hashes={name: file_hash(prepared / name) for name in names}))
    original = Path.open

    def audited(path, *args, **kwargs):
        if path.parent == prepared:
            assert path.name in {*names, "census.json"}
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", audited)
    a = prepare_development(prepared, tmp_path / "a")
    b = prepare_development(prepared, tmp_path / "b")
    assert a == b and a["visible_records"] == 128 and a["seed"] == SEED
    assert len(set().union(*map(set, a["groups"].values()))) == 128
    design = DevelopmentDesign("fixed64", 5 * NS, 1, {"device": "cpu"}, None)
    specs = matched_specs("B07", units, design, 0, 8)
    assert [spec["arm_name"] for spec in specs] == ["B", "C"]
    assert specs[0]["demands"] == specs[1]["demands"]
    assert {demand["stratum"] for demand in specs[0]["demands"]} == {
        "stable", "irrelevant", "prearrival", "in_flight"}
    next_specs = matched_specs("B07", units, design, 1, 8)
    assert [spec["arm_name"] for spec in next_specs] == ["C", "B"]
    assert not {row["id"] for row in specs[0]["demands"]} & {row["id"] for row in next_specs[0]["demands"]}


def test_interrupted_jsonl_and_partial_pair_bounds(tmp_path):
    data = tmp_path / "events.jsonl"
    data.write_bytes(b'{"id":"complete"}\n{"id":"interrupted')
    assert retained_jsonl(data) == [{"id": "complete"}]
    events = [dict(stratum="stable", B=None, C=None)]
    result = outcomes(events)
    assert result["counts"] == {"incomplete": 1}
    assert result["strict_gain"] is None
    assert result["strict_gain_bounds"] == [-1, 1]


def test_development_beir_keeps_groups_and_never_uses_test_grades(tmp_path, monkeypatch):
    archive = tmp_path / "source.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("scifact/corpus.jsonl", '{"_id":"doc","title":"Title","text":"Text"}\n')
        bundle.writestr("scifact/queries.jsonl", "\n".join(json.dumps({"_id": key, "text": question}) for key, question in (
            ("duplicate", "Repeated"), ("test", " repeated "), ("a", "New group"), ("b", "new group"),
        )))
        header = "query-id\tcorpus-id\tscore\n"
        bundle.writestr("scifact/qrels/train.tsv", header + "duplicate\tdoc\t5\na\tdoc\t2\nb\tdoc\t1\n")
        bundle.writestr("scifact/qrels/test.tsv", header + "test\tdoc\tignored-grade\n")
    monkeypatch.setattr(quick_panels, "pinned", lambda *_: archive)
    monkeypatch.setattr(research_reservations, "pinned", lambda *_: archive)
    journal = tmp_path / "use"
    _, split, corpus, queries, qrels = quick_panels.beir_development(
        tmp_path, "scifact", {"development_use_journal": journal}, 1, defer_qrels=True)
    assert split == "train"
    assert list(queries) == ["a", "b"]
    assert research_reservations.verified_journal(journal)[1] == {"BEIR scifact": {"a", "b"}}
    assert qrels() == {"a": {"doc": 2}, "b": {"doc": 1}}
    assert corpus == [source("doc", "1", "Title Text", "2000-01-01")]


def test_missing_optional_probe_keeps_short_cpu_and_rejects_campaign_report(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    args = SimpleNamespace(run=run, budget=90, entered=0, frequency=NS, root=tmp_path,
                           wheelhouse=None, controller="python")

    def invoke(argv, *_args, **_kwargs):
        folder = argv[argv.index("--out") + 1]
        folder.mkdir()
        write_json(folder / "receipt.json", {"offered": 2048})
        return 0

    runner = Scheduler(args, [], clock=lambda: 0, invoke=invoke)
    rows = runner.forecast({})
    runner.short_cpu(rows, dict(git=False, compiler=False), True)
    runner.compare(None, rows, {})
    assert runner.rows["B00"]["status"] == "blocked"
    assert runner.rows["B03"]["coverage"] == "full"
    assert runner.rows["B07"]["status"] == "blocked"
    assert runner.rows["B04-scifact"]["status"] == "blocked"
    with pytest.raises(ValueError, match="must use the quick report"):
        campaign_report(run, tmp_path / "release")
    assert not (tmp_path / "release").exists()


def test_natural_mode_budget_keeps_whole_pairs_and_lists_expensive_windows(tmp_path, monkeypatch):
    from prima_act.benchmarks.natural_review import replay_settings_sha256
    from prima_act.benchmarks.pilot import SEEDS

    natural = tmp_path / "natural"
    natural.mkdir()
    write_json(natural / "development-public.json", {"provenance": "test"})
    write_json(natural / "development-truth.json", {})
    write_json(natural / "development-attribution.json", {})
    design = DevelopmentDesign("fixed64", NS, 10, {"device": "cpu"}, None)
    import_manifest = natural / "development-review.json"
    replay_settings = design.settings() | {"seeds": SEEDS}
    write_json(import_manifest, dict(schema=1, purpose="natural-development-v1", approvals_sha256="a" * 64, planned_cells=4,
        files={path.name: file_hash(path) for path in natural.glob("*.json")}, replay_settings_sha256=replay_settings_sha256(replay_settings)))
    state = {"data": str(tmp_path), "natural_review_manifest_sha256": file_hash(import_manifest)}
    specs = [dict(key=f"{mode}-first-17-{arm}", block="first", mode=mode, seed=SEED,
                  source_window_ns=seconds * NS, demands=[{"deadline": seconds * NS}])
             for mode, seconds in (("accelerated", 2), ("natural", 300)) for arm in ("B", "C")]
    monkeypatch.setattr(quick_panels, "natural_grid", lambda *_: (specs, {"first": []}))
    monkeypatch.setattr(quick_panels, "execute_grid", lambda out, grid, *_, **__: grid)
    args = SimpleNamespace(out=tmp_path / "replay", count=1, source_block="first", stage_seconds=25,
                           natural_mode="accelerated")
    result = quick_panels.run_natural(args, state, None, design)
    assert len(result["cells"]) == 2 and result["natural_cells"] == 0
    args.out, args.natural_mode = tmp_path / "natural-replay", "natural"
    with pytest.raises(ValueError, match="fits"):
        quick_panels.run_natural(args, state, None, design)
    coverage = json.loads((args.out / "coverage.json").read_bytes())
    assert {row["mode"] for row in coverage["omitted"]} == {"natural"}
    assert len(coverage["omitted"]) == 2


@pytest.mark.parametrize("card,field", [("B05", "development_approval_sha256"), ("B12", "natural_review_manifest_sha256")])
def test_direct_development_cli_cannot_take_approval_only_from_preflight(tmp_path, monkeypatch, capsys, card, field):
    from prima_act.benchmarks import quick_work

    preflight = tmp_path / "preflight.json"
    write_json(preflight, {field: "a" * 64})
    monkeypatch.setattr(sys, "argv", ["quick_work", card, "--preflight", str(preflight), "--out", str(tmp_path / "out" / "stage"),
        "--models", "unused", "--worker-python", "unused", "--device", "cpu"])
    monkeypatch.setattr(quick_work, "serving_worker", lambda *_: pytest.fail("approval-less preflight reached the worker"))
    with pytest.raises(SystemExit) as stopped:
        quick_work.main()
    assert stopped.value.code == 2
    assert "trusted approval digest separately from preflight" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("unit", ["drift", "depth"])
def test_certificate_cli_disables_shared_cache_for_drift_only(tmp_path, monkeypatch, unit):
    from contextlib import nullcontext
    from prima_act.benchmarks import certificate_panel, quick_work

    cache = tmp_path / "embedding-cache"
    check = tmp_path / "model-check.json"
    provenance = {"device": "cuda"}
    write_json(check, dict(status="model_callbacks_verified", model=provenance, attempts=[{"stages_ns": {}}]))
    monkeypatch.setattr(sys, "argv", [
        "quick_work", PANEL, "--certificate-unit", unit, "--profile", V2, "--embedding-cache", str(cache),
        "--out", str(tmp_path / "out"), "--development", str(tmp_path), "--model-check", str(check),
        "--models", "unused", "--worker-python", "unused", "--device", "cuda",
    ])
    monkeypatch.setattr(quick_work, "serving_worker", lambda *_: nullcontext(SimpleNamespace(provenance=provenance)))
    monkeypatch.setattr(quick_work, "Native", lambda _: None)

    def run_panel(out, development, design, serving, selected, **kwargs):
        assert selected == unit
        assert serving.embedding_cache == (None if unit == "drift" else cache)
        return {}

    monkeypatch.setattr(certificate_panel, "run_panel", run_panel)
    quick_work.main()


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object integration")
def test_owned_process_reaps_the_tree_on_a_stop_request(tmp_path):
    stop = tmp_path / "stop-requested"
    deadline = perf_counter_ns() + 15 * NS
    usage = {}
    child = ("import sys,time; from pathlib import Path; "
             "Path(sys.argv[1]).touch(); time.sleep(30)")
    assert run_owned([sys.executable, "-c", child, stop], deadline, tmp_path / "child.log",
                     usage=usage, cancelled=stop.is_file) is None
    assert stop.is_file() and usage["remaining_job_processes"] == 0
    assert perf_counter_ns() < deadline - NS


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object integration")
@pytest.mark.parametrize("expired", [False, True])
def test_campaign_stage_keeps_separate_logs_and_a_verified_terminal_receipt(tmp_path, expired):
    from prima_act.benchmarks.stage_process import execute

    boot = c.WinDLL("kernel32").GetTickCount64
    boot.restype = c.c_uint64
    code = ("import sys,time; print('out', flush=True); print('err', file=sys.stderr, flush=True); "
            + ("time.sleep(30)" if expired else "sys.exit(0)"))
    path = tmp_path / "offer.json"
    write_json(path, dict(schema=1, argv=[sys.executable, "-c", code], frequency=NS, entered=perf_counter_ns(),
                          boot_tick=boot(), seconds=2 if expired else 10))
    assert execute(path) == (124 if expired else 0)
    receipt = json.loads((tmp_path / "offer.execution.json").read_bytes())
    assert receipt["request_sha256"] == file_hash(path) and receipt["remaining_job_processes"] == 0
    assert receipt["status"] == ("deadline" if expired else "exited")
    assert (tmp_path / "offer.stdout.log").read_text().strip() == "out"
    assert (tmp_path / "offer.stderr.log").read_text().strip() == "err"


@pytest.mark.skipif(os.name != "nt" or not shutil.which("powershell.exe"), reason="Windows PowerShell integration")
@pytest.mark.parametrize("whole_run", [False, True], ids=["stage deadline", "independent deadline"])
def test_windows_launcher_terminates_stalled_child_and_grandchild(tmp_path, whole_run):
    from ctypes import wintypes

    root = Path(__file__).resolve().parents[1]
    shutil.copyfile(root / "Run-QuickBenchmarks.ps1", tmp_path / "Run-QuickBenchmarks.ps1")
    package = tmp_path / "src/prima_act/benchmarks"
    package.mkdir(parents=True)
    shutil.copyfile(root / "src/prima_act/benchmarks/quick_process.py", package / "quick_process.py")
    venv = tmp_path / ".venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = {Path(sys._base_executable).parent}\n", encoding="utf-8")
    shutil.copyfile(sys.executable, venv / "Scripts/python.exe")
    # Separate the two deadlines by enough time for process startup on hosted runners.
    budget = 12 if whole_run else 24
    stage_seconds = 60 if whole_run else 5
    (package / "quick.py").write_text(
        'from .quick_process import NS, arguments, atomic_json, run_owned\n'
        'from pathlib import Path\n'
        'from time import perf_counter_ns\n'
        'import sys\n'
        'args = arguments().parse_args()\n'
        'atomic_json(args.run / "matrix.json", [{"id":"stalled","status":"running","terminal_rows":1}])\n'
        'case = args.run / "pids.json"\n'
        'code = "import json,os,subprocess,sys,time; from pathlib import Path; " \\\n'
        '  "p=subprocess.Popen([sys._base_executable,\'-c\',\'import time;time.sleep(60)\']); " \\\n'
        '  "Path(sys.argv[1]).write_text(json.dumps([os.getpid(),p.pid])); time.sleep(60)"\n'
        f'assert run_owned([sys._base_executable, "-c", code, case], perf_counter_ns() + {stage_seconds} * NS, '
        'args.run / "stalled.log") is None\n'
        'atomic_json(args.run / "matrix.json", [{"id":"stalled","status":"partial","terminal_rows":1}])\n'
        'atomic_json(args.run / "summary.json", {"status":"partial","child_timeout":True})\n'
        '(args.run / "report.md").write_text("timed out with one terminal row")\n',
        encoding="utf-8",
    )
    start = perf_counter()
    result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                             str(tmp_path / "Run-QuickBenchmarks.ps1"), "-BudgetSeconds", str(budget)],
                            capture_output=True, text=True, timeout=budget + 6)
    elapsed = perf_counter() - start
    run, = (tmp_path / "runs/quick-benchmarks").iterdir()
    assert result.returncode == (124 if whole_run else 0), (result, (run / "controller.log").read_text())
    earliest = budget - 2 if whole_run else stage_seconds - 1
    assert earliest < elapsed < budget + 4
    summary = json.loads((run / "summary.json").read_bytes())
    assert summary["status"] == ("interrupted" if whole_run else "partial")
    record, = json.loads((run / "matrix.json").read_bytes())
    assert record["terminal_rows"] == 1 and record["status"] == "partial"
    if not whole_run:
        assert (run / "report.md").read_text() == "timed out with one terminal row"
    import _winapi

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    for pid in json.loads((run / "pids.json").read_bytes()):
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE; observation only.
        if handle:
            try:
                assert _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_OBJECT_0
            finally:
                _winapi.CloseHandle(handle)
        else:
            assert c.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no such process.
    print(f"Windows Job terminated the stalled tree in {elapsed:.3f} s, outer watchdog={whole_run}")
