"""Restricted VM returns and independent synthetic reconstruction."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..wire import read_json, require
from . import vm_science
from .paired_registration import installation_sha256
from .quick_plan import callback_runtime
from .research_archive import import_archive, write_archive
from .split_inventory import hash_json
from .split_receipts import Reservations
from .vm_checks import validate_device
from .vm_qualification import PROFILE, STAGES, Window, history, plan, status


def validate(out, ledger, rows):
    require(list(rows) == [name for name, _ in STAGES], "missing mandatory VM stages")
    data = {name: row["result"] for name, row in rows.items()}
    host, worker = data["environment"], data["worker"]
    demo = ledger.identity["offline_demo"]
    require(type(demo) is bool and demo == host.get("simulated", False) == worker.get("simulated", False),
            "mixed demonstration and real evidence")
    if not demo:
        validate_device(host["hardware"])
        require(host["installation"] == ledger.identity["host"] and host["model_sha256"] == worker["model_sha256"]
                and callback_runtime(worker["runtime"], "cuda")
                and worker["runtime"]["python"].startswith("3.10.") and worker["runtime"]["gpu"] == "NVIDIA L4"
                and [r["mode"] for r in worker["samples"]] == ["cold", "warm"]
                and all(r["cuda_ns"] > 0 and r["peak_gpu_bytes"] > 0 and r["pairs"] == 2
                        and r["reader_calls"] == r["verifications"] == 1 for r in worker["samples"]),
                "incomplete or incompatible CUDA return")
    storage = data["storage"]
    require(storage["available_bytes"] >= storage["required_bytes"] and storage["hard_links"]
            and storage["copied_bytes"] == 1048576 and storage["copy_and_verify_ns"] > 0, "storage checks incomplete")
    paired = out / rows["science"]["attempt"] / "paired"
    expected = vm_science.verify(paired, ledger.identity["side"]) | {
        "controls": dict(unsafe=1, guard=0, equal=0, irrelevant_edits=8)}
    require(all(data["science"][key] == value for key, value in expected.items()), "synthetic scientific control mismatch")
    recovery = data["recovery"]
    require(recovery["retries"] == 1 and recovery["retained_head"] != recovery["head_sha256"]
            and recovery["stall"]["remaining_job_processes"] == recovery["restart"]["remaining_job_processes"] == 0
            and data["exchange"]["restored"] and data["cleanup"]["inspected"], "recovery or cleanup incomplete")
    return paired


def verify_side(out, custody, ledger, rows, spec, args, timer):
    from .split_campaign import emit

    if len(rows) != len(STAGES) or timer.remaining() <= 0:
        emit(status(spec, ledger, rows, "INCOMPLETE", reason="sealed stages or verification window missing"))
        return 3
    paired = validate(out, ledger, rows)
    report = status(spec, ledger, rows, "VERIFIED")
    if args["Mode"] == "Export":
        destination = Path(args["RestrictedDestination"]).resolve()
        require(not destination.is_relative_to(out) and not destination.is_relative_to(custody),
                "export to a separate restricted location")
        paths = {"custody/" + path.name: path for path in custody.glob("*.json")}
        for event in ledger.history:
            if event["kind"] == "terminal":
                folder = out / event["attempt"]
                for path in [folder / "status.json", *(folder / "watchdog").glob("*.json")]:
                    if path.is_file():
                        paths[path.relative_to(out).as_posix()] = path
        for path in paired.rglob("*"):
            require(not path.is_symlink() and not path.is_junction(), "linked synthetic capture member")
            if path.is_file():
                paths[path.relative_to(out).as_posix()] = path
        pin, count = write_archive(destination, "00000000-000000-" + ledger.head[:8], paths,
                                   args.get("StorageBytes", 2 * 1024**3))
        report.update(archive_sha256=pin, members=count, archive_bytes=destination.stat().st_size)
    if timer.remaining() <= 0:
        emit(report | dict(state="INCOMPLETE", reason="verification or packaging reached cutoff"))
        return 3
    return emit(report, args.get("Destination"))


def reconstruct(package, side, head, session):
    custody = package / "custody"
    identity = read_json((custody / "000000000.json").read_bytes())["identity"]
    require(identity["profile"] == PROFILE and identity["side"] == side
            and identity["session_sha256"] == hash_json(session), "wrong VM return, study or session")
    ledger = Reservations(custody, identity, head)
    rows, snapshot = history(package, ledger)
    paired = validate(package, ledger, rows)
    interrupted = [event for event in ledger.history if event.get("state") == "interrupted"]
    snapshot = snapshot | dict(interruptions=len(interrupted),
                               interrupted_ms=sum(event["elapsed_ms"] for event in interrupted))
    return identity, rows, snapshot, paired


def compare(returns):
    left, right = returns["A"], returns["B"]
    a, b = (row[1]["environment"]["result"] for row in (left, right))
    require(left[0]["offline_demo"] == right[0]["offline_demo"] and a["installation"] != b["installation"]
            and a["runtime_sha256"] == b["runtime_sha256"] and a["abi_sha256"] == b["abi_sha256"],
            "VMs must be distinct, with matching source, device, packages and runtime")
    require(left[1]["storage"]["result"]["sample_sha256"] == right[1]["storage"]["result"]["sample_sha256"],
            "different authorized sample inputs")
    if not left[0]["offline_demo"]:
        require(left[1]["worker"]["result"]["runtime"] == right[1]["worker"]["result"]["runtime"],
                "worker runtimes differ")


def metrics(rows, snapshot, archive_bytes):
    samples = rows["worker"]["result"]["samples"]
    timings = sorted(row["elapsed_ns"] for row in samples)
    by_volume = {}
    for row in rows.values():
        result = row["result"]
        key = result["volume"]
        by_volume[key] = by_volume.get(key, 0) + result["payload_bytes"]
    elapsed = sum(row["elapsed_ns"] for row in rows.values())
    cpu = sum(row["resources"]["process_tree_cpu_ns"] for row in rows.values())
    memory = [row["resources"].get("peak_job_commit_bytes") for row in rows.values()]
    return dict(callback_cycles=len(samples), cycle_p50_ns=timings[0] if timings else None,
                cycle_p95_ns=timings[-1] if timings else None,
                cycles_per_second=len(timings) * 1e9 / sum(timings) if timings else None,
                peak_vram_bytes=max((row["peak_gpu_bytes"] for row in samples), default=None),
                peak_job_commit_bytes=max(memory) if all(memory) else None, cpu_ns=cpu, active_ns=elapsed,
                elapsed_through_seal_ns=snapshot["consumed_ns"], incremental_payload_bytes=by_volume,
                archive_bytes=archive_bytes, queue_stall_ns=None, interruptions=snapshot["interruptions"],
                interrupted_ms=snapshot["interrupted_ms"], retries=rows["recovery"]["result"]["retries"],
                non_stage_ns=max(0, snapshot["consumed_ns"] - elapsed - snapshot["interrupted_ms"] * 1_000_000),
                unsupported=["paging", "working-set peak", "queue stall attribution", "provider billing"])


def reconcile(config, args, entered):
    from .split_campaign import emit

    session = config["session"]
    spec = plan(session, "A")
    require(args.get("SplitDigest") == spec["session_sha256"], "retain the independent shared session digest")
    archives = args.get("SessionPath", [])
    pins = args.get("SessionDigest", [])
    heads = args.get("SideHeadDigest", [])
    if not len(archives) == len(pins) == len(heads) == 2:
        emit(dict(state="INCOMPLETE", reason="waiting for both restricted archives, digests and retained A/B heads"))
        return 3
    destination = Path(args["Destination"])
    timer = Window(session, entered)
    returns = {}
    remaining = args.get("StorageBytes", 2 * 1024**3)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        scratch = Path(temporary)
        for side, path, pin, head in zip("AB", archives, pins, heads, strict=True):
            require(timer.remaining() > 0, "combined verification window expired")
            package, _ = import_archive(Path(path), pin, scratch / side, remaining)
            remaining -= sum(p.stat().st_size for p in package.rglob("*") if p.is_file())
            returns[side] = reconstruct(package, side, head, session)
        compare(returns)
        demo = returns["A"][0]["offline_demo"]
        independent = installation_sha256() not in {ret[0]["host"] for ret in returns.values()}
        result = vm_science.combine({side: row[3] for side, row in returns.items()}, scratch)
    snapshot = timer.snapshot()
    elapsed = snapshot["consumed_ns"]
    skew_ns = session["skew_ms"] * 1_000_000
    require(all(ret[2]["observed_utc_ns"] <= snapshot["observed_utc_ns"] + 2 * skew_ns
                for ret in returns.values()), "verifier clock predates a side return")
    left = min(timer.remaining(), *(ret[2]["cutoff_utc_ns"] - snapshot["observed_utc_ns"] - skew_ns
                                    for ret in returns.values()))
    passed = not demo and independent and left > 0
    totals = {side: metrics(returns[side][1], returns[side][2], Path(path).stat().st_size)
              for side, path in zip("AB", archives, strict=True)}
    state = "PASS" if passed else "INCOMPLETE"
    report = dict(profile=PROFILE, session_sha256=spec["session_sha256"], state=state, offline_demo=demo,
                  software_validation="PASS", vm_qualified=passed, independent_installation=independent,
                  protected_authorized=False, full_run_eligible=False, protected_readiness="pending",
                  operation_approval="pending", analysis=result,
                  elapsed_ns=elapsed, remaining_ns=max(0, left), archive_sha256=pins, retained_heads=heads,
                  metrics=totals, summed_vm_hours_through_seal=sum(r["elapsed_through_seal_ns"] for r in totals.values()) / 3.6e12,
                  reasons=(["offline demonstration has no real GPU evidence"] if demo else [])
                  + ([] if independent else ["independent installation pending"])
                  + ([] if left > 0 else ["shared or provider window expired"]),
                  hosts={side: row[1] for side, row in returns.items()})
    markdown = destination.with_suffix(".md")
    require(not markdown.exists() and not destination.exists() and destination.suffix == ".json", "new JSON report required")
    with markdown.open("x", encoding="utf-8") as stream:
        print(f"# VM qualification · {state}\n", file=stream)
        print(f"Offline demonstration | {demo}  \nIndependent verifier | {independent}  \n"
              f"Synthetic offers | {result['offers']}  \nElapsed seconds | {elapsed / 1e9:.2f}\n", file=stream)
        print("| Stage | A seconds | B seconds |\n|---|---:|---:|", file=stream)
        for name, _ in STAGES:
            a, b = (row[1][name]["elapsed_ns"] / 1e9 for row in returns.values())
            print(f"| {name} | {a:.3f} | {b:.3f} |", file=stream)
        for side, values in totals.items():
            host = returns[side][1]["environment"]["result"]
            worker = returns[side][1]["worker"]["result"]
            storage = returns[side][1]["storage"]["result"]
            print(f"\n## VM {side}\n", file=stream)
            print(f"Source `{host.get('source', 'simulation')}`  \nRuntime `{host['runtime_sha256']}`  \n"
                  f"Archive `{report['archive_sha256'][int(side == 'B')]}` ({values['archive_bytes']} bytes)  \n"
                  f"Required and available bytes {storage['required_bytes']} / {storage['available_bytes']}  \n"
                  f"CPU seconds {values['cpu_ns'] / 1e9:.3f}. Peak committed bytes {values['peak_job_commit_bytes']}.", file=stream)
            print(f"\nInterruptions {values['interruptions']}. Recovery retries {values['retries']}. "
                  f"Unsupported telemetry {', '.join(values['unsupported'])}.", file=stream)
            if not demo:
                sizes = storage["staged"]
                print(f"\nModel bytes {sizes['model_bytes']} including {sizes['duplicate_model_bytes']} duplicated. "
                      f"Sample bytes {sizes['sample_bytes']}. Tiny index bytes {worker['index_bytes']}.", file=stream)
                print(f"\n{worker['runtime']['gpu']} · {worker['gpu_samples']} utilization samples · "
                      f"mean GPU percent {worker['mean_gpu_percent']} · peak reader VRAM {values['peak_vram_bytes']} bytes. "
                      f"Cold and warm callbacks (n={values['callback_cycles']}) took "
                      f"{values['cycle_p50_ns']/1e9:.3f} s p50 and {values['cycle_p95_ns']/1e9:.3f} s p95. "
                      "Two samples cannot estimate tail performance.", file=stream)
        print("\n" + ". ".join(report["reasons"]), file=stream)
        print("\nProtected readiness, operation approval and full-run eligibility remain pending.", file=stream)
    emit(report, destination)
    return 0 if passed else 3
