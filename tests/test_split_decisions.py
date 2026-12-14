from datetime import datetime, timedelta, timezone

import pytest

from prima_act.benchmarks import campaign, split_campaign
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.named_custody import path_pin
from prima_act.benchmarks.split_inventory import hash_json
from prima_act.benchmarks.split_receipts import Reservations, binding, initialize_reservations, reconcile
from prima_act.benchmarks.split_side_evidence import seal_side
from prima_act.project import project_root
from prima_act.wire import read_json
from test_split_display import small_plan, WORK


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_staged_allocation_keeps_both_histories(tmp_path, order):
    root = project_root()
    now = datetime.now(timezone.utc)
    plan = small_plan(now)
    pilot = plan["units"][WORK]
    pilot.update(route="B03", label="qualification:B03")
    calibration, capture, eligibility = map(hash_json, ("calibration", "capture", "eligibility"))
    for key, side, phase, name, parents in (
            (eligibility, "A", "C", None, []),
            (calibration, "A", "C", "protected-calibration", [eligibility]),
            (capture, "B", "E", "B09", [eligibility, calibration])):
        plan["units"][key] = pilot | dict(route=None, operation=name, phase=phase, replicated=False,
                                         label=f"operation:{name}" if name else "eligibility:C",
                                         scope="protected-capture" if name else "independent-checkpoint", depends=parents)
        plan["feasibility"]["assignments"][key] = [side]
    plan.update(paired={"registration_sha256": hash_json("registration")}, inventory={"roster_sha256": hash_json("roster")})
    for side, profile in plan["profiles"].items():
        profile["campaign_host_sha256"] = hash_json(["installation", side])
    plan.pop("digest")
    plan["digest"] = hash_json(plan)
    hosts = {side: binding(plan, side)["host"] for side in "AB"}
    allocation = dict(schema=2, kind="custodian-split-allocation", plan=plan["digest"], hosts=hosts,
                      owners=plan["feasibility"]["assignments"], approver=hash_json("custodian"),
                      tolerance_ppm=None, per_side={})
    locals_by_side, identities, reports = {}, {}, {}

    def grant(command):
        return dict(config_sha256=hash_json("private settings"), operation_sha256=hash_json(command), max_seconds=90)

    for side in "AB":
        out, custody = tmp_path / side, tmp_path / f"custody {side}"
        custody.mkdir()
        preview = campaign.qualification_plan(root, out / WORK, {}, 90, ["B03"])
        command = next(row["command"] for row in preview["rows"] if row["route"] == "B03")
        allocation["per_side"][side] = dict(output_path_sha256=path_pin(out), custody_path_sha256=path_pin(custody),
                                            operations={WORK: grant(command)})
        locals_by_side[side] = dict(_base=tmp_path, run_root=side, custody=custody.name, allocation="allocation.json")
    write_json(tmp_path / "allocation.json", allocation)
    original = hash_json(allocation)
    for side, local in locals_by_side.items():
        identities[side] = binding(plan, side) | dict(allocation_sha256=original)
        genesis = hash_json(Reservations.genesis(identities[side]))
        local.update(allocation_sha256=original, head_sha256=genesis)
        out, custody, _, pin = split_campaign.approval_path(local, plan, side)
        assert pin is None
        initialize_reservations(custody, out, identities[side], genesis)

    def execute(side, key, named=None, peer=None):
        local = locals_by_side[side]
        base, custody, operations, accepted = split_campaign.approval_path(local, plan, side)
        ledger = Reservations(custody, identities[side], local["head_sha256"])
        unit = plan["units"][key]
        deps = split_campaign.require_dependencies(plan, local, side, unit, ledger, peer)
        if named:
            deps[eligibility] = accepted
        start = ledger.start(key, 90, False, prerequisites=deps, scope=operations[key])
        run = base / key
        if named:
            run.mkdir(parents=True)
            write_json(run / "plan.json", named)
            write_json(run / "status.json", named | dict(plan_sha256=hash_json(named), exit_code=0, elapsed_ns=1,
                       state="measured-awaiting-independent-audit", resources={"remaining_job_processes": 0},
                       budget_seconds=90, evidence={}))
            code = 0
        else:
            def race(*args, usage, **kwargs):
                (run / "B03").mkdir()
                write_json(run / "B03/receipt.json", dict(matrix_conditions=270, controls=9, stress={"offered": 2048}))
                usage["remaining_job_processes"] = 0
                return 0

            code = campaign.qualify(0, root, run, {}, 90, routes=["B03"], clock=lambda: 0, launch=race)
        status = file_hash(run / "status.json")
        folder = base / f"{key}.watchdog"
        folder.mkdir()
        write_json(folder / "fixture.json", dict(status_sha256=status, state="exited", exit_code=code, budget_seconds=90,
                   elapsed_ns=1_000_000, process_tree={"remaining_job_processes": 0}))
        assert split_campaign.terminal_result(root, run, unit, code, {}) == ("complete", status, 1)
        ledger.append("terminal", work=key, attempt=start["attempt"], state="complete", returncode=code,
                      budget_ms=90000, elapsed_ms=1, charged_ms=1, evidence_sha256=status)
        local["head_sha256"] = ledger.head
        return status

    for side in order:
        status = execute(side, WORK)
        identity = plan["source"] | dict(host_sha256=plan["profiles"][side]["campaign_host_sha256"])
        a = dict(phase="A", state="local-build-reproduced", compact_release_sha256=campaign.RELEASE_PIN,
                 native_library_sha256=hash_json("library"), requirements_dev_sha256=hash_json("requirements"),
                 source_and_platform=identity, sessions=[dict(status_sha256=status)])
        b = dict(phase="B", state="development-evidence-audited", phase_a_sha256=hash_json(a),
                 qualification=dict(source_and_platform=identity | plan["inventory"], sessions=[],
                                    merged_evidence={"B03": dict(status="FIXTURE_ONLY")}))
        refs = locals_by_side[side]["phase_receipts"] = {}
        reports[side] = {}
        for row in (a, b):
            name = row["phase"]
            path = tmp_path / f"{side}-{name}.json"
            write_json(path, row)
            refs[name] = dict(path=path.name, sha256=file_hash(path))
            reports[side][name] = file_hash(path)
    for side, peer in ("AB", "BA"):
        locals_by_side[side]["availability"] = dict(peer_phases=locals_by_side[peer]["phase_receipts"])

    def heads():
        return {name: local["head_sha256"] for name, local in locals_by_side.items()}

    def apply(side, decision, **args):
        path = tmp_path / f"{hash_json(decision)}.json"
        if not path.exists():
            write_json(path, decision)
        destination = tmp_path / f"{side}-{hash_json(decision)}.json"
        local = locals_by_side[side]
        split_campaign.apply_decision(plan, side, local, dict(Bundle=path, TrustedDigest=file_hash(path),
            SideHeadDigest=list(decision["heads"].values()), Destination=destination, **args))
        local["head_sha256"] = read_json(destination.read_bytes())["head_sha256"]

    def seal(side, label):
        local = locals_by_side[side]
        out, custody, _, _ = split_campaign.approval_path(local, plan, side)
        archive = tmp_path / f"{label}-{side}.zip"
        manifest = seal_side(root, plan, side, local, out, custody, archive, None, 2**24)
        path = archive.with_suffix(".json")
        write_json(path, manifest)
        return path, manifest

    named = dict(phase="C", operation="protected-calibration", wall_seconds=90)
    first = dict(schema=1, kind="eligibility", plan=plan["digest"], hosts=hosts, allocation_sha256=original,
                 prior=None, heads=heads(), reports=reports, approver=hash_json("reviewer"),
                 registration_sha256=plan["paired"]["registration_sha256"], operations={"A": {}, "B": {}})
    missing = locals_by_side["A"].pop("availability")
    with pytest.raises(ValueError, match="peer's independently"):
        apply("A", first)
    locals_by_side["A"]["availability"] = missing
    with pytest.raises(ValueError, match="hosts"):
        apply("A", first | dict(hosts={"A": hosts["B"], "B": hosts["A"]}))
    with pytest.raises(ValueError, match="substitutes"):
        apply("A", first | dict(reports={"A": reports["B"], "B": reports["A"]}))
    with pytest.raises(ValueError, match="retained heads"):
        apply("A", first | dict(heads=heads() | {"A": hash_json("stale")}))
    with pytest.raises(ValueError, match="outside"):
        apply("A", first | dict(operations={"A": {}, "B": {capture: grant(named)}}))
    for side in order:
        apply(side, first)
        with pytest.raises(ValueError, match="retained heads"):
            apply(side, first)
    scoped = first | dict(kind="calibration-scope", prior=hash_json(first), heads=heads(),
                          operations={"A": {calibration: grant(named)}, "B": {}})
    for side in order:
        apply(side, scoped)
    changed = tmp_path / "changed.json"
    write_json(changed, dict(device="wrong"))
    with pytest.raises(ValueError, match="private config differs"):
        split_campaign.execute(root, None, plan, "A", calibration, plan["units"][calibration], {},
                               dict(Config=changed, BudgetSeconds=90, RunPath=tmp_path / "A" / calibration),
                               locals_by_side["A"])
    with pytest.raises(ValueError, match="unapproved downstream"):
        apply("A", scoped | dict(prior=hash_json(scoped), heads=heads(), kind="confirmation"))
    result = execute("A", calibration, named)
    peer_path, _ = seal("A", "prior")
    locals_by_side["B"]["peer_sha256"] = file_hash(peer_path)
    downstream = dict(phase="E", operation="B09", wall_seconds=90)
    second = first | dict(kind="calibration", prior=hash_json(scoped), heads=heads(), calibration_sha256=result,
                          operations={"A": {}, "B": {capture: grant(downstream)}})
    with pytest.raises(ValueError, match="calibration"):
        apply("A", second | dict(calibration_sha256=hash_json("wrong")))
    for side in order:
        apply(side, second, PeerReceipt=peer_path)
    with pytest.raises(ValueError, match="retained heads"):
        apply("A", scoped | dict(prior=hash_json(first), heads=heads(), kind="downstream",
                                 operations={"A": {}, "B": {}}))
    execute("B", capture, downstream, peer_path)
    limits = dict(stop_utc=(now + timedelta(minutes=10)).isoformat(), wall_ms=360000, reservation_ms=360000, budget_micros=0)
    renewal = first | dict(kind="renewal", heads=heads(), prior=hash_json(second),
                           operations={"A": {}, "B": {}}, limits=dict.fromkeys("AB", limits))
    for side in order:
        apply(side, renewal)
    paths, manifests = {}, {}
    for side in "AB":
        paths[side], manifests[side] = seal(side, "final")
        assert manifests[side]["allocation_sha256"] == original and len(manifests[side]["decisions"]) == 4
    pins = {name: file_hash(path) for name, path in paths.items()}
    combined = reconcile(plan, paths, pins, verified=manifests)
    assert all(row["charged_ms"] == 2 for row in combined["actual_hosts"].values())
    with pytest.raises(ValueError, match="incompatible"):
        reconcile(plan, paths | {"A": peer_path}, pins | {"A": file_hash(peer_path)},
                  verified=manifests | {"A": read_json(peer_path.read_bytes())})
