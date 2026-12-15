from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

import pytest

from prima_act.benchmarks import approved_campaign, campaign, campaign_watchdog, split_campaign
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.named_custody import path_pin
from prima_act.benchmarks.split_inventory import hash_json
from prima_act.benchmarks.split_receipts import Reservations, binding, initialize_reservations, reconcile
from prima_act.benchmarks.split_side_evidence import seal_side
from prima_act.project import project_root
from prima_act.wire import read_json
from test_split_display import small_plan, WORK


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_staged_allocation_keeps_both_histories(tmp_path, order, monkeypatch):
    staged_campaign(tmp_path, order, monkeypatch)


def staged_campaign(tmp_path, order, monkeypatch, paired=None, action=None):
    root = project_root()
    now = datetime.now(timezone.utc)
    settings = tmp_path / "updated.json"
    config = dict(schema=1, provider_stop_utc=(now + timedelta(minutes=4)).isoformat())
    if paired:
        config["paired"] = dict(models="models", worker_python="worker", library="library", device="cuda")
        runtime = {k: hash_json(k) for k in ("assets", "controller", "worker", "device", "runtime_environment", "tokenizer_sha256")}
        monkeypatch.setattr(split_campaign, "host_identity", lambda *_: runtime)
        write_json(tmp_path / "profile.json", {"host": runtime})
    else:
        monkeypatch.setattr(split_campaign, "verify_host", lambda *_: None)
    write_json(settings, config)
    if os.name != "nt":
        monkeypatch.setattr(split_campaign, "gpu_lock", lambda *_: nullcontext())
    ticks = iter(range(0, 5000, 80))
    monkeypatch.setattr("prima_act.benchmarks.split_receipts.time_ns", lambda: next(ticks) * campaign.NS)
    plan = small_plan(now)
    gate_budget = 108  # Previously 90 seconds, now including the split margin.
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
    if paired:
        from prima_act.benchmarks.data import source
        from prima_act.benchmarks.split_sources import calibration_frame, frame_cells

        prepared = tmp_path / "prepared"
        prepared.mkdir()
        records = [source(f"doc{i:03}", "1", f"Evidence {i}", "2022-01-01") for i in range(512)]
        units = [dict(id=r["source_id"], group=str(i), question=f"Question {i}") for i, r in enumerate(records)]
        write_json(prepared / "corpus.public.json", records)
        write_json(prepared / "calibration.public.json", {"units": units})
        write_json(prepared / "census.json", {"hashes": {path.name: file_hash(path) for path in prepared.iterdir()}})
        unit = plan["units"][calibration]
        unit["variants"] = {}
        unit["cells"] = frame_cells(unit, calibration_frame(prepared / "calibration.public.json"))
        unit["manifest"] = {"schedule_sha256": hash_json(unit["cells"])}
        plan.update(paired=paired["paired"], paired_mode=paired["paired_mode"], source=paired["source"])
        for key, component in paired["units"].items():
            plan["units"][key] = component | dict(depends=[eligibility, calibration])
            plan["feasibility"]["assignments"][key] = paired["feasibility"]["assignments"][key]
    for side, profile in plan["profiles"].items():
        profile["campaign_host_sha256"] = hash_json(["installation", side])
        if paired:
            profile.update(profile_sha256=file_hash(tmp_path / "profile.json"), runtime_sha256=hash_json(runtime))
            route = list(campaign.GATES)["AB".index(side)]
            gate = hash_json(route)
            plan["units"][gate] = pilot | dict(phase="B", label="qualification:" + route, route=route,
                                               replicated=False, eligible=[side], scope="software-check")
            plan["feasibility"]["assignments"][gate] = [side]
            plan["feasibility"]["forecast"]["hosts"][side]["queue"].append(dict(id=gate, start_ms=8500, end_ms=9000))
        plan["feasibility"]["forecast"]["hosts"][side]["queue"].append(
            dict(id=calibration if side == "A" else capture, start_ms=9000, end_ms=10000))
    plan.pop("digest")
    plan["digest"] = hash_json(plan)
    catalog = tmp_path / "split.json"
    write_json(catalog, plan)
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
        if paired:
            locals_by_side[side]["profile_path"] = "profile.json"
            route = list(campaign.GATES)["AB".index(side)]
            gate = hash_json(route)
            preview = campaign.qualification_plan(root, out / gate, {}, gate_budget, [route], split_task=True)
            command = next(row["command"] for row in preview["rows"] if row["route"] == route)
            allocation["per_side"][side]["operations"][gate] = grant(command) | {
                "config_sha256": split_campaign.config_digest(settings), "max_seconds": gate_budget}
    write_json(tmp_path / "allocation.json", allocation)
    original = hash_json(allocation)
    for side, local in locals_by_side.items():
        identities[side] = binding(plan, side) | dict(allocation_sha256=original)
        genesis = hash_json(Reservations.genesis(identities[side]))
        local.update(allocation_sha256=original, head_sha256=genesis)
        out, custody, _, pin = split_campaign.approval_path(local, plan, side)
        assert pin is None
        initialize_reservations(custody, out, identities[side], genesis)

    def execute(side, key, named, peer=None):
        local = locals_by_side[side]
        base, custody, operations, accepted = split_campaign.approval_path(local, plan, side)
        ledger = Reservations(custody, identities[side], local["head_sha256"])
        unit = plan["units"][key]
        deps = split_campaign.require_dependencies(plan, local, side, unit, ledger, peer)
        deps[eligibility] = accepted
        start = ledger.start(key, 90, False, prerequisites=deps, scope=operations[key])
        run = base / local["_scope"]["directories"].get(key, key)
        run.mkdir(parents=True)
        if paired and key == calibration:
            from prima_act.benchmarks.registration import calibration as measure

            class Worker:
                provenance = {"device": "fixture"}

                def rank(self, question, corpus, k):
                    return [[i, 1.0] for i in range(k)]

                def rerank(self, question, texts):
                    return [float(i) for i in range(len(texts))]

            measured = measure(prepared, run / "evidence", Worker())
            assert measured["groups"] == 512 and measured["fallback"] == "full100"
        write_json(run / "plan.json", named)
        write_json(run / "status.json", named | dict(plan_sha256=hash_json(named), exit_code=0, elapsed_ns=1,
                   state="measured-awaiting-independent-audit", resources={"remaining_job_processes": 0},
                   budget_seconds=90, evidence=approved_campaign.inventory(run / "evidence")))
        code = 0
        status = file_hash(run / "status.json")
        folder = run.with_name(run.name + ".watchdog")
        folder.mkdir()
        write_json(folder / "fixture.json", dict(status_sha256=status, state="exited", exit_code=code, budget_seconds=90,
                   elapsed_ns=1_000_000, process_tree={"remaining_job_processes": 0}))
        assert split_campaign.terminal_result(root, run, unit, code, {}) == ("complete", status, 1)
        ledger.append("terminal", work=key, attempt=start["attempt"], state="complete", returncode=code,
                      budget_ms=90000, elapsed_ms=1, charged_ms=1, evidence_sha256=status)
        local["head_sha256"] = ledger.head
        return status

    for side in order:
        local = locals_by_side[side]
        if paired:
            route = list(campaign.GATES)["AB".index(side)]
            gate = hash_json(route)
            monkeypatch.setattr(split_campaign, "installation_sha256", lambda: hosts[side])
            monkeypatch.setattr(campaign, "merge_identity", lambda *_: plan["source"] | dict(
                host_sha256=plan["profiles"][side]["campaign_host_sha256"]))
        out, custody, operations, _ = split_campaign.approval_path(local, plan, side)
        ledger = Reservations(custody, identities[side], local["head_sha256"])
        prior = ledger.start(WORK, 90, False, scope=operations[WORK])
        run = out / WORK
        code = campaign.qualify(0, root, run, {}, 90, routes=["B03"], clock=lambda: 70 * campaign.NS,
                                launch=lambda *_a, **_kw: pytest.fail("deferred unit exposed work"))
        proof = dict(status_sha256=file_hash(run / "status.json"), state="exited", exit_code=code, budget_seconds=90,
                     elapsed_ns=70 * campaign.NS, process_tree={"remaining_job_processes": 0},
                     qualification=dict(previous_sha256=None, prior_elapsed_ns=0, original_budget_seconds=90))
        watchdog = out / f"{WORK}.watchdog"
        watchdog.mkdir()
        write_json(watchdog / "fixture.json", proof)
        deferred = split_campaign.terminal_result(root, run, pilot, code, {})
        assert deferred == ("deferred", proof["status_sha256"], 70000)
        ledger.append("terminal", work=WORK, attempt=prior["attempt"], state="deferred", budget_ms=90000,
                      charged_ms=70000, elapsed_ms=70000, returncode=code, evidence_sha256=deferred[1])
        local["head_sha256"] = ledger.head
        with pytest.raises(ValueError, match="unauthorized restart"):
            ledger.start(WORK, 90, False)
        fresh = out / f"{WORK}.retry-{prior['attempt']}"
        preview = campaign.qualification_plan(root, fresh, {}, 90, ["B03"])
        command = next(row["command"] for row in preview["rows"] if row["route"] == "B03")
        retry = dict(schema=1, kind="split-retry", identity=identities[side], head_sha256=ledger.head,
                     work=WORK, attempt=prior["attempt"], evidence_sha256=deferred[1],
                     remaining_ms=230000, grant=grant(command) | {"config_sha256": split_campaign.config_digest(settings)},
                     approver=hash_json("custodian"))

        def authorize(record):
            path = tmp_path / f"retry-{hash_json(record)}.json"
            if not path.exists():
                write_json(path, record)
            result = tmp_path / f"retry-output-{side}.json"
            split_campaign.authorize_retry(root, plan, side, WORK, local,
                                           dict(Bundle=path, TrustedDigest=file_hash(path), Destination=result))
            local["head_sha256"] = read_json(result.read_bytes())["head_sha256"]

        with pytest.raises(ValueError, match="remaining cumulative"):
            authorize(retry | dict(remaining_ms=300000))
        with pytest.raises(ValueError, match="stale"):
            authorize(retry | dict(head_sha256=hash_json("stale head")))
        with pytest.raises(ValueError, match="remaining cumulative"):
            authorize(retry | dict(grant=retry["grant"] | dict(max_seconds=231)))
        (run / "unexpected-exposure").touch()
        with pytest.raises(ValueError, match="zero-exposure"):
            authorize(retry)
        (run / "unexpected-exposure").unlink()
        side_config = tmp_path / f"{side}-config.json"

        def queue(label):
            config = {name: value for name, value in local.items() if not name.startswith("_")}
            split_campaign.replace(side_config, config | dict(schema=1, binding=binding(plan, side)))
            destination = tmp_path / f"{side}-{label}.json"
            args = dict(Mode="Run", Config=str(settings), BudgetSeconds=120 if label == "phase-b" else 100, ProgressMode="Off",
                        SplitPlan=str(catalog), SplitDigest=plan["digest"], SideConfig=str(side_config),
                        Destination=str(destination))
            assert split_campaign.dispatch(root, None, side, args) == 3
            return read_json(destination.read_bytes())

        assert "AuthorizeRetry" in queue("waiting")["next_command"]
        authorize(retry)
        with pytest.raises(ValueError, match="remaining cumulative|stale"):
            authorize(retry)

        def race(*args, usage, **kwargs):
            (fresh / "B03").mkdir()
            write_json(fresh / "B03/receipt.json", dict(matrix_conditions=270, controls=9, stress={"offered": 2048}))
            usage["remaining_job_processes"] = 0
            return 0

        def controller(argv, *_args, usage, **_kwargs):
            usage["remaining_job_processes"] = 0
            return campaign.qualify(0, root, fresh, {}, 90, routes=["B03"], clock=lambda: 0, launch=race,
                                    watchdog=read_json(Path(argv[-1]).read_bytes()))

        def launcher(_root, _shell, child, *_args, **_kwargs):
            assert child["Mode"] == "Run" and child["Route"] == ["B03"]
            return campaign_watchdog.supervise_qualification([], fresh, 0, 90, clock=lambda: 1_000_000)

        monkeypatch.setattr(campaign_watchdog, "run_owned", controller)
        monkeypatch.setattr(split_campaign, "original", launcher)
        next_job = queue("retried")
        assert next_job["next_work"] == (gate if paired else calibration if side == "A" else capture)
        assert "independently retain" in next_job["waiting"][0]
        ledger = Reservations(custody, identities[side], local["head_sha256"], observe=True)
        local["head_sha256"] = ledger.head
        assert ledger.latest[WORK]["state"] == "complete"
        status = ledger.latest[WORK]["evidence_sha256"]
        assert file_hash(run / "status.json") == deferred[1] and file_hash(fresh / "status.json") == status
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
            if paired and name == "B":
                import subprocess
                from prima_act.benchmarks.protected_admission import cases, probe

                def deny(command, deadline, *args, usage, **kwargs):
                    assert deadline == 72 * campaign.NS
                    folder = out / gate / route
                    expected = iter(cases(route, folder))
                    def refused(argv, **kwargs):
                        _, options, _, denial = next(expected)
                        assert argv[4:] == options
                        return subprocess.CompletedProcess(argv, 1, "", denial)

                    with monkeypatch.context() as process:
                        process.setattr(subprocess, "run", refused)
                        probe(route, folder)
                    usage["remaining_job_processes"] = 0
                    return 0

                def gate_controller(argv, *_args, usage, **_kwargs):
                    usage["remaining_job_processes"] = 0
                    monkeypatch.setenv(campaign.SPLIT_TIMING, "1")
                    return campaign.qualify(0, root, out / gate, {}, gate_budget, routes=[route], clock=lambda: 0, launch=deny,
                                            watchdog=read_json(Path(argv[-1]).read_bytes()))

                monkeypatch.setattr(campaign_watchdog, "run_owned", gate_controller)
                monkeypatch.setattr(split_campaign, "original", lambda *args, **kwargs:
                                    campaign_watchdog.supervise_qualification([], out / gate, 0, gate_budget, clock=lambda: 1_000_000))
                queue("phase-b")
                ledger = Reservations(custody, identities[side], local["head_sha256"], observe=True)
                assert ledger.latest[gate]["state"] == "complete"
                local["head_sha256"] = ledger.head
                b["qualification"].update(sessions=[dict(status_sha256=ledger.latest[gate]["evidence_sha256"])],
                                          merged_evidence={route: dict(status="NEGATIVE_GATE_ONLY")})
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
        manifest = seal_side(root, plan, side, local, out, custody, archive, None, 2**27)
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
    if paired:
        operations = {side: {} for side in "AB"}
        for key, owners in paired["feasibility"]["assignments"].items():
            operations[owners[0]][key] = grant(action)
        decision = first | dict(kind="downstream", heads=heads(), prior=hash_json(renewal), operations=operations)
        for side in order:
            apply(side, decision)
        return plan, locals_by_side, identities, operations, {eligibility: hash_json(first), calibration: result}
    paths, manifests = {}, {}
    for side in "AB":
        paths[side], manifests[side] = seal(side, "final")
        assert manifests[side]["allocation_sha256"] == original and len(manifests[side]["decisions"]) == 4
    pins = {name: file_hash(path) for name, path in paths.items()}
    combined = reconcile(plan, paths, pins, verified=manifests)
    assert all(row["charged_ms"] == 70002 for row in combined["actual_hosts"].values())
    with pytest.raises(ValueError, match="incompatible"):
        reconcile(plan, paths | {"A": peer_path}, pins | {"A": file_hash(peer_path)},
                  verified=manifests | {"A": read_json(peer_path.read_bytes())})
