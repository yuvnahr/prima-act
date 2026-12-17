import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

import pytest

from prima_act.benchmarks import split_campaign
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.named_custody import path_pin
from prima_act.benchmarks.split_display import AttemptDisplay, Display, active_snapshot, duration, live_lines, timetable
from prima_act.benchmarks.split_inventory import EXECUTION_CONTRACT, hash_json
from prima_act.benchmarks.split_progress import replace
from prima_act.benchmarks.split_receipts import Reservations, binding, initialize_reservations
from prima_act.project import project_root
from prima_act.wire import read_json


WORK = hash_json("synthetic pilot")
COMMAND = ["synthetic-pilot"]
SOURCE = {"revision": "0" * 40, "tree": "1" * 40}


def small_plan(now, installation_group=None, *, minutes=5):
    profiles = {side: dict(identity_sha256=hash_json([installation_group, side]), cache=[], common_assets=[],
                           start_utc=(now - timedelta(seconds=2)).isoformat(),
                           stop_utc=(now + timedelta(minutes=minutes)).isoformat(),
                           reservation_ms=minutes * 60_000, wall_ms=minutes * 60_000, shutdown_ms=1000,
                           rate_micros_per_hour=0, budget_micros=0) for side in ("A", "B")}
    cost = dict(startup_ms=1000, work_ms=6000, audit_ms=1000, cleanup_ms=500, export_ms=0)
    unit = dict(label="qualification:B02", route="B02", operation=None, phase="A", coordinates={}, cells=[],
                costs={side: cost for side in profiles}, scope="fresh-development", alias=None, replicated=True,
                eligible=["A", "B"], state="scheduled", depends=[], assets=[])
    forecast = {side: dict(assets=[], queue=[dict(id=WORK, start_ms=0, end_ms=8500)], active_ms=9500) for side in profiles}
    plan = dict(schema=1, kind="prima-act-two-vm-plan", execution_contract=EXECUTION_CONTRACT, synthetic=False,
                gates=[], units={WORK: unit}, profiles=profiles, source=SOURCE, paired_mode="whole",
                optimizer=dict(tolerance_ppm=None),
                feasibility=dict(forecast=dict(hosts=forecast), assignments={WORK: ["A", "B"]}, status="EXACT_ESTIMATE"))
    return plan | dict(digest=hash_json(plan))


def test_progress_survives_a_transient_windows_reader(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    replace(path, {"completed": 6})
    original = Path.replace
    calls = []

    def collide(source, target):
        calls.append(target)
        if len(calls) == 1:
            error = PermissionError("status reader")
            error.winerror = 32
            raise error
        return original(source, target)

    monkeypatch.setattr(Path, "replace", collide)
    replace(path, {"completed": 8})
    assert read_json(path.read_bytes()) == {"completed": 8}
    assert calls == [path, path] and list(tmp_path.iterdir()) == [path]


def test_display_tracks_sealed_units_resume_staleness_and_audit_failure(tmp_path, capsys):
    now = [1_000_000_000]
    plan = small_plan(datetime.now(timezone.utc))
    first = dict(kind="start", attempt="a" * 32, sequence=1)
    latest = {WORK: first}
    observer = AttemptDisplay(plan, "A", WORK, first, latest, tmp_path, Display("Plain"), 20, clock=lambda: now[0])
    observer.update("running")
    before = read_json(observer.snapshot.read_bytes())
    assert before["active"]["completed"] is None
    now[0] += 2_000_000_000
    replace(observer.path, dict(schema=1, attempt=first["attempt"], stage="capturing", completed=8,
                                total=21, unit="blocks", imported=6, offers=24, updated_ns=now[0]))
    observer.update("running")
    active = read_json(observer.snapshot.read_bytes())["active"]
    lines = "\n".join(live_lines(timetable(plan, "A", latest, active)))
    assert "8/21 blocks sealed (38.1%)" in lines and "6 imported" in lines and "24 offers" in lines
    assert "9/21" not in lines and "hard stop in" in lines
    assert active_snapshot(tmp_path, plan, "B", latest) is None
    assert active_snapshot(tmp_path, plan, "A", {WORK: first | {"attempt": "b" * 32}}) is None
    now[0] += 70_000_000_000
    observer.update("running")
    active = read_json(observer.snapshot.read_bytes())["active"]
    assert "no recent stage update" in active["eta"] and active["finish"] is None
    observer.update("failed")
    assert "100.0%" not in capsys.readouterr().err
    assert duration(27 * 3600 * 1000) == "27:00:00"


def test_paired_resume_selects_current_reservation(tmp_path):
    out = tmp_path / WORK
    folder = out.with_name(out.name + ".watchdog")
    folder.mkdir()
    for code, head in [(124, hash_json("first")), (0, hash_json("second"))]:
        write_json(folder / f"{code}.json", dict(state="exited", exit_code=code, elapsed_ns=1300_000_000,
                   budget_seconds=60, process_tree={"remaining_job_processes": 0}, reservation_sha256=head))
    unit = {"route": None, "operation": None, "phase": "D"}
    result = split_campaign.terminal_result(tmp_path, out, unit, 0, {"reservation_sha256": head})
    assert result == ("unresolved", file_hash(folder / "0.json"), 1300)


def test_exit_three_without_a_status_is_not_proof_of_no_exposure(tmp_path):
    out = tmp_path / "run"
    folder = out.with_name(out.name + ".watchdog")
    folder.mkdir()
    receipt = folder / "attempt.json"
    write_json(receipt, dict(state="exited", exit_code=3, elapsed_ns=1300_000_000, budget_seconds=60,
                             process_tree={"remaining_job_processes": 0}))
    result, pin, elapsed = split_campaign.terminal_result(tmp_path, out, {"route": "B03", "operation": None}, 3, {})
    assert result == "unresolved" and pin == file_hash(receipt) and elapsed == 1300


@pytest.mark.skipif(os.name != "nt", reason="side recovery uses the Windows GPU mutex")
def test_resolve_orphan_requires_exact_cleanup_and_preserves_unknown_exposure(tmp_path, monkeypatch):
    plan = small_plan(datetime.now(timezone.utc), uuid4().hex)
    side = "A"
    out, custody = tmp_path / "runs", tmp_path / "anchor"
    custody.mkdir()
    settings, catalog, allocation_path, side_config = (tmp_path / name for name in
                                                        ("settings.json", "plan.json", "allocation.json", "side.json"))
    write_json(settings, {"schema": 1})
    write_json(catalog, plan)
    terms = dict(output_path_sha256=path_pin(out), custody_path_sha256=path_pin(custody), operations={
        WORK: dict(config_sha256=split_campaign.config_digest(settings), operation_sha256=hash_json(COMMAND), max_seconds=60)})
    allocation = dict(schema=2, kind="custodian-split-allocation", plan=plan["digest"], owners={WORK: ["A", "B"]},
                      hosts={name: profile["identity_sha256"] for name, profile in plan["profiles"].items()},
                      approver=hash_json("fixture custodian"), tolerance_ppm=None,
                      per_side={"A": terms, "B": terms})
    write_json(allocation_path, allocation)
    identity = binding(plan, side) | {"allocation_sha256": hash_json(allocation)}
    genesis = hash_json(Reservations.genesis(identity))
    initialize_reservations(custody, out, identity, genesis)
    chain = Reservations(custody, identity, genesis)
    started = chain.start(WORK, 60, False, scope=terms["operations"][WORK])
    write_json(side_config, dict(schema=1, binding=binding(plan, side), run_root=str(out), custody=str(custody),
                                allocation=str(allocation_path), allocation_sha256=hash_json(allocation), head_sha256=chain.head))
    watchdog_dir = out / f"{WORK}.watchdog"
    watchdog_dir.mkdir(parents=True)
    watchdog = watchdog_dir / "fixture.json"
    proof = dict(state="exited", exit_code=3, elapsed_ns=1_300_000_000, budget_seconds=60,
                 process_tree={"remaining_job_processes": 1})
    decision = tmp_path / "decision.json"
    approval = dict(schema=1, kind="split-orphan-resolution", binding=binding(plan, side), work=WORK,
                    attempt=started["attempt"], head_sha256=chain.head)
    output = tmp_path / "result.json"
    args = dict(Mode="ResolveOrphan", WorkId=WORK, Config=str(settings), Bundle=str(decision), RunPath=str(out / WORK),
                SplitPlan=str(catalog), SplitDigest=plan["digest"], SideConfig=str(side_config), Destination=str(output))
    monkeypatch.setattr(split_campaign, "verify_host", lambda *_: None)
    for remaining in (1, 0):
        proof["process_tree"]["remaining_job_processes"] = remaining
        replace(watchdog, proof)
        replace(decision, approval | {"watchdog_sha256": file_hash(watchdog)})
        supplied = args | {"TrustedDigest": file_hash(decision)}
        if remaining:
            with pytest.raises(ValueError, match="process cleanup is unresolved"):
                split_campaign.dispatch(project_root(), "unused", side, supplied)
            assert Reservations(custody, identity, chain.head).latest[WORK] == started
        else:
            assert split_campaign.dispatch(project_root(), "unused", side, supplied) == 0
    result = read_json(output.read_bytes())
    closed = Reservations(custody, identity, result["head_sha256"])
    assert result["state"] == "unresolved" and result["original_exit_code"] == 3
    assert closed.latest[WORK]["elapsed_ms"] == 1300 and closed.latest[WORK]["charged_ms"] == 60_000
    with pytest.raises(ValueError, match="unauthorized restart"):
        closed.start(WORK, 1, False)


def test_weighted_eta_uses_only_new_work_and_failed_renderer_is_optional(tmp_path, monkeypatch):
    now = [1_000_000_000]
    plan = small_plan(datetime.now(timezone.utc))
    start = dict(kind="start", attempt="a" * 32, sequence=1)
    display = Display("Plain")

    def render_failure(*_args, **_kwargs):
        raise OSError("closed display")

    monkeypatch.setattr(display, "render", render_failure)
    observer = AttemptDisplay(plan, "A", WORK, start, {WORK: start}, tmp_path, display, 20, clock=lambda: now[0])
    for count, done in ((6, 60), (7, 80), (8, 120)):
        now[0] += 1_000_000_000
        replace(observer.path, dict(schema=1, attempt=start["attempt"], stage="capturing", completed=count,
                                    total=21, unit="blocks", imported=6, offers=count * 3, weights=[done, 220, 60],
                                    updated_ns=now[0]))
        observer.tick()
    active = read_json(observer.snapshot.read_bytes())["active"]
    assert active["remaining_ms"] == 4834 and "recent weighted blocks" in active["eta"]
    assert active["imported"] == 6
    observer.tick("complete")
    assert read_json(observer.snapshot.read_bytes())["active"]["state"] == "complete"


OFFLINE_CHILD = '''
import os
import sys
from pathlib import Path
from time import monotonic, sleep
from prima_act.benchmarks.data import write_json, file_hash
from prima_act.benchmarks.split_progress import publish
assert os.environ["PRIMA_SPLIT_TASK_TIMING"] == "1"
out = Path(sys.argv[sys.argv.index("--run-path") + 1])
out.mkdir()
publish("capturing", completed=0, total=21, unit="blocks")
for block in (6, 8):
    sleep(0.2)
    publish("capturing", completed=block, total=21, unit="blocks", offers=3 * block)
release = out.parent / "fixture continue"
stop = monotonic() + 35
while not release.is_file():
    if monotonic() >= stop:
        raise SystemExit(1)
    sleep(0.05)
publish("sealing", completed=21, total=21, unit="blocks", offers=63)
write_json(out / "plan.json", {"rows":[{"route":"B02","command":["synthetic-pilot"]}]})
write_json(out / "result.json", {"offers":63,"arms":["one","two","three"],"denominator":21,"kind":"synthetic"})
write_json(out / "status.json", {"rows":[{"route":"B02","status":"REAL_AUDITED_FULL"}],
                                 "evidence_sha256":file_hash(out / "result.json")})
raise SystemExit(3)
'''

OFFLINE_ADAPTER = '''
import os
import sys
from time import sleep
from prima_act.benchmarks import campaign
from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.split_inventory import hash_json
from prima_act.wire import read_json, require
split = sys.modules["__main__"]
split.verify_host = lambda *_: None
split.source_state = lambda _: {"revision":"0"*40,"tree":"1"*40}
split.scoped_qualification = lambda *_a, **kw: (hash_json(["synthetic-pilot"]), ()) + (
    (1_000_000_000,) if kw.get("dispatch") else ())
def verify(root, out, trusted):
    status = out / "status.json"
    row = read_json(status.read_bytes())
    require(file_hash(status) == trusted and file_hash(out / "result.json") == row["evidence_sha256"],
            "simulated outcome failed verification")
    return row
campaign.verify_qualification = verify
if os.environ.get("PRIMA_SYNTHETIC_WATCH_TICKS"):
    ticks = iter(range(2))
    def watch_sleep(value):
        if next(ticks, None) is None:
            raise KeyboardInterrupt
        sleep(value)
    split.sleep = watch_sleep
'''


@pytest.mark.skipif(os.name != "nt", reason="PowerShell and the original Windows watchdog")
def test_wrappers_run_watch_and_reconstruct_the_same_offline_results(tmp_path):
    root = project_root()
    powershell = shutil.which("powershell")
    now = datetime.now(timezone.utc)
    # All three separate PowerShell installations share this one synthetic wall window.
    # Keep the 60-second per-attempt cap and all watchdog assertions unchanged.
    plan = small_plan(now, uuid4().hex, minutes=15)
    paths, pins, archives, heads, outcomes = [], [], [], [], []
    for side, mode, suffix in (("A", "Plain", "é"), ("B", "Plain", "東京"), ("B", "Off", "Δ")):
        install = tmp_path / f"Isolated host {side} {suffix}"
        shutil.copytree(root / "src", install / "src", ignore=shutil.ignore_patterns("__pycache__"))
        (install / "tools").mkdir()
        shutil.copyfile(root / "tools/model_worker.py", install / "tools/model_worker.py")
        shutil.copyfile(root / "pyproject.toml", install / "pyproject.toml")
        for name in ("Run-PrimaAct.ps1", f"Run-PrimaAct-{side}.ps1"):
            shutil.copyfile(root / name, install / name)
        for name, code in (("campaign", OFFLINE_CHILD), ("split_campaign", OFFLINE_ADAPTER + "\nraise SystemExit(main())")):
            copied = install / f"src/prima_act/benchmarks/{name}.py"
            content = copied.read_text(encoding="utf-8").rsplit('if __name__ == "__main__":', 1)[0]
            copied.write_text(content + 'if __name__ == "__main__":\n    exec(' + repr(code) + ')\n', encoding="utf-8")
        run_root, custody = install / "job runs", install / "custody"
        custody.mkdir()
        plan_path, side_config, config, allocation_path = (install / filename for filename in
                                                             ("plan.json", "side.json", "config.json", "allocation.json"))
        write_json(config, dict(schema=1, provider_stop_utc=(now + timedelta(minutes=14)).isoformat()))
        write_json(plan_path, plan)
        terms = dict(output_path_sha256=path_pin(run_root), custody_path_sha256=path_pin(custody), operations={
            WORK: dict(config_sha256=split_campaign.config_digest(config), operation_sha256=hash_json(COMMAND),
                       max_seconds=1200 if side == "A" else 60)})
        other = "A" if side == "B" else "B"
        peer = tmp_path / f"Isolated host {other} {'東京' if other == 'B' else 'é'}"
        peer_terms = dict(output_path_sha256=path_pin(peer / "job runs"), custody_path_sha256=path_pin(peer / "custody"),
                          operations={WORK: terms["operations"][WORK] | {"max_seconds": 1200 if other == "A" else 60}})
        allocation = dict(schema=2, kind="custodian-split-allocation", plan=plan["digest"],
                          owners={WORK: ["A", "B"]}, hosts={name: row["identity_sha256"] for name, row in plan["profiles"].items()},
                          approver=hash_json("simulated custodian"), tolerance_ppm=None,
                          per_side={side: terms, other: peer_terms})
        write_json(allocation_path, allocation)
        local = dict(schema=1, binding=binding(plan, side), run_root=run_root.name, custody=custody.name,
                     allocation=allocation_path.name, allocation_sha256=hash_json(allocation))
        identity = binding(plan, side) | {"allocation_sha256": local["allocation_sha256"]}
        genesis = hash_json(Reservations.genesis(identity))
        write_json(side_config, local | dict(head_sha256=genesis))
        wrapper = [powershell, "-NoProfile", "-File", str(install / f"Run-PrimaAct-{side}.ps1"),
                   "-ControllerPython", sys.executable, "-SplitPlan", str(plan_path), "-SplitDigest", plan["digest"],
                   "-SideConfig", str(side_config), "-ProgressMode", mode]
        env = os.environ.copy()
        env.pop("PRIMA_PROJECT_ROOT", None)

        def invoke(mode, *args, code=0):
            result = subprocess.run([*wrapper, "-Mode", mode, *args], cwd=install, env=env,
                                    capture_output=True, timeout=25)
            assert result.returncode == code, (result.stderr, result.stdout)
            return json.loads(result.stdout) if code == 0 else None

        assert invoke("Inventory", "-FullTimetable")["binding"] == binding(plan, side)
        assert invoke("Prepare")["ready"]
        assert invoke("InitializeAnchor") == Reservations.genesis(identity)
        scoped = ("-WorkId", WORK, "-RunPath", str(run_root / WORK), "-Config", str(config))
        assert invoke("Plan", *scoped, "-Profile", "qualification-v3")["operation_sha256"] == hash_json(COMMAND)
        invoke("Run", *scoped, "-Profile", "final-campaign-v1", "-EnableFinalMeasurement", code=2)
        invoke("Run", *scoped, "-Profile", "qualification-v3", "-EnableFinalMeasurement", code=2)
        assert not (run_root / WORK).exists()
        started = monotonic()
        selection = (["-Phase", "A", "-Route", "B02"] if side == "A"
                     else ["-WorkId", WORK, "-RunPath", str(run_root / WORK)])
        with subprocess.Popen([*wrapper, "-Mode", "Run", *selection, "-Config", str(config), "-BudgetSeconds", "60"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=install, env=env) as running:
            snapshot = install / f"{run_root.name}.display-{side}/status.json"
            display_ready = False
            while running.poll() is None and monotonic() - started < 45:
                try:
                    if read_json(snapshot.read_bytes())["active"]["completed"] == 8:
                        display_ready = True
                        break
                except OSError:
                    pass
                sleep(0.05)
            assert display_ready, running.communicate(timeout=65)
            if mode == "Plain":
                status = subprocess.run([*wrapper, "-Mode", "Status", "-Watch"], cwd=install, capture_output=True, timeout=25,
                                        env=env | {"PRIMA_SYNTHETIC_WATCH_TICKS": "1"})
                assert status.returncode == 0, status.stderr
                assert json.loads(status.stdout)["timetable"]["total"] == 1
                assert b"queue 0/1" in status.stderr
                assert b"8/21 blocks sealed" in status.stderr
            (run_root / "fixture continue").touch()
            stdout, stderr = running.communicate(timeout=65)
        assert running.returncode == 3, (stdout, stderr)
        result = [json.loads(line) for line in stdout.splitlines()]
        expected = ["reserved", "complete", "finished"] if side == "A" else ["reserved", "complete"]
        assert [line["state"] for line in result] == expected
        assert b"\x1b" not in stderr
        if mode == "Plain":
            assert f"VM {side} 001/001".encode() in stderr and b"8/21 blocks sealed" in stderr and b"complete" in stderr
        else:
            assert not stderr
        outcomes.append((run_root / WORK / "result.json").read_bytes())
        if mode == "Off":
            continue
        terminal = result[1]
        replace(side_config, local | dict(head_sha256=terminal["head_sha256"]))
        manifest, archive = install / "side manifest.json", install / "side verification.zip"
        seal = subprocess.run([*wrapper, "-Mode", "SealSide", "-Destination", str(manifest), "-Bundle", str(archive)],
                              cwd=install, env=env, capture_output=True, timeout=15)
        assert seal.returncode == 0, (seal.stdout, seal.stderr)
        paths.append(manifest)
        pins.append(file_hash(manifest))
        archives.append(archive)
        heads.append(terminal["head_sha256"])
    assert outcomes[0] == outcomes[1] == outcomes[2]
    report = tmp_path / "combined.json"
    # Windows PowerShell -File cannot bind repeated array elements. Use the operator's splat.
    args = tmp_path / "reconcile.json"
    write_json(args, dict(Mode="Reconcile", ControllerPython=sys.executable, SplitPlan=str(plan_path),
                          SplitDigest=plan["digest"], SessionPath=list(map(str, paths)), SessionDigest=pins,
                          VerificationArchive=list(map(str, archives)), SideHeadDigest=heads, Destination=str(report)))
    command = """
    $bound = @{}
    $options = Get-Content -Raw -Encoding UTF8 -LiteralPath $env:PRIMA_TEST_ARGS | ConvertFrom-Json
    foreach ($item in $options.PSObject.Properties) { $bound[$item.Name] = $item.Value }
    & .\\Run-PrimaAct-B.ps1 @bound
    exit $LASTEXITCODE
    """
    result = subprocess.run([powershell, "-NoProfile", "-Command", command], cwd=install, capture_output=True,
                            timeout=25, env=env | {"PRIMA_TEST_ARGS": str(args)})
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert set(read_json(report.read_bytes())["verification"][WORK]) == {"A", "B"}
