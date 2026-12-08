from pathlib import Path

from prima_act.benchmarks.campaign import EXIT_INCOMPLETE, EXIT_TIMEOUT, coverage, final_plan, qualification_plan, qualify
from prima_act.benchmarks.data import write_json
from prima_act.benchmarks.quick_process import NS
from prima_act.wire import read_json


ROOT = Path(__file__).resolve().parents[1]


def test_profile_plan_retains_every_route_and_explicit_fixture_overflow(tmp_path):
    rows, roster = coverage(ROOT)
    assert len(rows) == 45 and sum(row["legacy_v2"] for row in rows) == 28
    paths = {"wheelhouse": tmp_path, "native_library": tmp_path / "native.dll"}
    paths["native_library"].touch()
    no_room = qualification_plan(ROOT, tmp_path / "run", paths, 20)
    assert no_room["short_conflict"] and no_room["all_route_minimum_seconds"] is None
    assert no_room["fixture_overflow"] == ["B00", "B03", "Registration negative controls", "Recovery and audit tampering",
                                          "Guarded simulations"]
    plan = qualification_plan(ROOT, tmp_path / "run", {}, 840)
    assert plan["roster_sha256"] == roster and plan["launch_readiness"] == "PARTIAL"
    assert plan["rows"][0]["status"] == "BLOCKED"
    assert {row["route"] for row in plan["rows"] if row.get("command")} == {"B03", "Guarded simulations"}
    campaign = final_plan(ROOT)
    assert campaign["launch_readiness"] == "BLOCKED"
    assert [phase["id"] for phase in campaign["phases"]] == list("ABCDEFGH")


def test_bounded_fixture_supervision_reports_incomplete_and_recovers_stage_status(tmp_path):
    now = [0]
    run = tmp_path / "qualified"

    def race(argv, deadline, _log, *, usage, **kwargs):
        assert argv[-5:-4] == ["race"] and deadline < 90 * NS
        now[0] += NS
        (run / "B03").mkdir()
        write_json(run / "B03/receipt.json", dict(matrix_conditions=270, controls=9, stress={"offered": 2048}))
        usage["remaining_job_processes"] = 0
        return 0

    assert qualify(0, ROOT, run, {}, 90, clock=lambda: now[0], launch=race) == EXIT_INCOMPLETE
    status = read_json((run / "status.json").read_bytes())
    assert status["elapsed_ns"] == NS and status["counts"]["FIXTURE_ONLY"] == 1
    assert status["decisions"]["real_route_coverage"] == "PARTIAL"

    def expired(_argv, deadline, _log, *, usage, **kwargs):
        now[0] = deadline
        usage["remaining_job_processes"] = 0
        return None

    failed = tmp_path / "expired"
    now[0] = 0
    assert qualify(0, ROOT, failed, {}, 90, clock=lambda: now[0], launch=expired) == EXIT_TIMEOUT
    state = read_json((failed / "status.json").read_bytes())
    assert state["state"] == "interrupted" and state["counts"]["PARTIAL"] == 1
