"""Restricted VM returns and independent synthetic reconstruction."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..wire import read_json, require
from . import vm_science
from .data import file_hash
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
        require(host["installation"] == ledger.identity["host"] and callback_runtime(worker["runtime"], "cuda")
                and worker["runtime"]["python"].startswith("3.10.") and worker["runtime"]["gpu"] == "NVIDIA L4"
                and [r["mode"] for r in worker["samples"]] == ["cold", "warm"]
                and all(r["cuda_ns"] > 0 and r["peak_gpu_bytes"] > 0 and r["pairs"] == 2
                        and r["reader_calls"] == r["verifications"] == 1 for r in worker["samples"]),
                "incomplete or incompatible CUDA return")
    storage = data["storage"]
    require(storage["available_bytes"] >= storage["required_bytes"] and storage["hard_links"]
            and storage["copied_bytes"] == 1048576 and storage["copy_and_verify_ns"] > 0, "storage checks incomplete")
    paired = out / rows["science"]["attempt"] / "paired"
    require(data["science"] == vm_science.verify(paired, ledger.identity["side"]) | {
        "controls": dict(unsafe=1, guard=0, equal=0, irrelevant_edits=8)}, "synthetic scientific control mismatch")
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
    elapsed = timer.snapshot()["consumed_ns"]
    passed = not demo and independent and timer.remaining() > 0
    state = "PASS" if passed else "INCOMPLETE"
    report = dict(profile=PROFILE, session_sha256=spec["session_sha256"], state=state, offline_demo=demo,
                  software_validation="PASS", vm_qualified=passed, independent_installation=independent,
                  protected_authorized=False, full_run_eligible=False, protected_readiness="pending", analysis=result,
                  elapsed_ns=elapsed, remaining_ns=timer.remaining(), archive_sha256=pins, retained_heads=heads,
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
        print("\nProtected readiness, operation approval and full-run eligibility remain pending.", file=stream)
    emit(report, destination)
    return 0 if passed else 3
