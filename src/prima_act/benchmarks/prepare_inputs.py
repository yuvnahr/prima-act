"""Role-scoped Windows preparation. The private reference is a trust root."""
import argparse
import ntpath
from base64 import b64encode
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .input_store import ROOT, Store, capacity, pin, private, retry, save, sha, valid

LOCK = ROOT / "tools/requirements-windows-controller.txt"
PROFILE = "vm-qualification-v1"


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT, timeout=25, text=True).strip()


def release():
    require(git("rev-parse", "--is-shallow-repository") == "false" and not git("status", "--porcelain")
            and git("branch", "--show-current") == "main", "use a full clean main checkout")
    git("cat-file", "-e", "b5ec46dc6809afebf80146a57592350099a1f377^{commit}")
    return git("rev-parse", "HEAD")


def utc(value):
    stamp = datetime.fromisoformat(value)
    require(stamp.utcoffset() == timezone.utc.utcoffset(None), "explicit UTC required")
    return stamp.timestamp()


def invoke(target, options, *, stream=False, codes=(0,)):
    print("Executing", target, options.get("Mode", "setup"), flush=True)
    env = os.environ | {"PRIMA_INPUT_ARGUMENTS": b64encode(encode(options)).decode(), "PYTHONUTF8": "1"}
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                             ROOT / "tools/input_dispatch.ps1", target], cwd=ROOT, env=env,
                            stdout=None if stream else subprocess.PIPE)
    if result.returncode not in codes:
        raise ValueError(f"{target} {options.get('Mode', 'setup')} exited {result.returncode}, inspect private receipts")
    if not stream:
        return read_json(result.stdout)


def host_issues(settings):
    issues = []
    compiler = Path(settings.get("CompilerBin", r"C:\msys64\ucrt64\bin"))
    os.environ["PATH"] = str(compiler) + os.pathsep + os.environ["PATH"]
    try:
        version = subprocess.check_output([compiler / "g++.exe", "-dumpfullversion"], timeout=10, text=True)
        require(tuple(map(int, version.strip().split("."))) >= (15, 2)
                and all((compiler / name).is_file() for name in ("libgcc_s_seh-1.dll", "libstdc++-6.dll",
                                                                "libwinpthread-1.dll")), "toolchain")
    except (ValueError, OSError, subprocess.SubprocessError):
        issues.append("install GCC 15.2+ UCRT64 and matching DLLs")
    try:
        worker = [settings["Python310"]] if settings.get("Python310") else ["py.exe", "-3.10"]
        subprocess.run([*worker, "-I", ROOT / "tools/inspect_setup_python.py", "10"], check=True,
                       capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        issues.append("install CPython 3.10 x64")
    try:
        from .quick_inputs import hardware
        info = hardware()
        if info["logical_processors"] < 8 or info["ram_total_bytes"] < 30 << 30:
            issues.append("need 8 vCPU and 30 GiB usable RAM")
        gpu = info["gpu"]
        if len(gpu) != 1 or gpu[0]["name"] != "NVIDIA L4" or gpu[0]["total_mib"] < 22000 or not gpu[0]["driver"]:
            issues.append("provision one L4 and CUDA 12.6 compatible driver, reboot if required")
    except (OSError, ImportError, subprocess.SubprocessError):
        issues.append("check Windows hardware and NVIDIA driver")
    try:
        subprocess.run(["w32tm", "/query", "/status"], timeout=10, capture_output=True, check=True)
    except (OSError, subprocess.SubprocessError):
        issues.append("synchronize Windows Time and measure UTC uncertainty")
    return issues


def validate(manifest, scope, side, revision):
    require(manifest["schema"] == 1 and manifest["scope"] == scope and manifest["side"] == side
            and manifest["revision"] == revision, "wrong role, scope or release")
    require(utc(manifest["expires"]) > time.time(), "expired approval, obtain new reference")
    cfg = manifest["settings"]
    require(type(cfg["minimum_free_bytes"]) is int and cfg["minimum_free_bytes"] >= 4 << 20, "review disk floor")
    files = manifest["files"]
    for name, row in files.items():
        require(re.fullmatch("[a-zA-Z0-9_.-]+(/[a-zA-Z0-9_.-]+)*", name)
                and all(not s.endswith(".") and not ntpath.isreserved(s) for s in name.split("/")),
                "unsafe input path")
        require(type(row["bytes"]) is int and row["bytes"] >= 0 and row["license"] and row["source"]
                and row["version"] and pin(row["sha256"]), "missing provenance")
    require(len(set(k.lower() for k in files)) == len(files), "ambiguous paths")
    if scope == "qualification":
        session = cfg["session"]
        require(re.fullmatch("vm-qualification-[a-zA-Z0-9_-]{1,80}", session["study"])
                and session.get("limit_seconds", 3600) in (3600, 7200)
                and 0 <= session["skew_ms"] <= 5000, "invalid rehearsal agreement")
        if side == "verifier":
            require(not files, "verifier expects separate restricted returns")
        else:
            require(not any(str(cfg.get(field, "")).startswith("drive://") for field in ("publish", "returns", "peer")),
                    "use GCS or local stores for readiness and returns")
            require(set(files) == {"exposed.json"} and files["exposed.json"]["bytes"] <= 16384
                    and files["exposed.json"]["sha256"] == pin(cfg["sample_sha256"]), "unapproved sample")
            require(utc(cfg["provider_stop_utc"]) > utc(session["start_utc"]), "invalid provider stop")
    return cfg


def stage(store, folder, files, floor, frozen=()):
    todo = []
    for name, row in files.items():
        path = private(folder / name)
        if not valid(path, row["sha256"], row["bytes"]):
            require(row["sha256"] not in frozen, "missing frozen cache hit, re-admit acquisition")
            todo.append((path, row))
    total = sum(row["bytes"] for _, row in todo)
    capacity(folder, floor + total)
    print(f"Fetching {len(todo)} objects, {total} bytes", flush=True)
    for index, (path, row) in enumerate(todo, 1):
        print(f"[{index}/{len(todo)}] {row['bytes']} bytes", flush=True)
        store.get(row["sha256"], path, row["sha256"], row["bytes"])


def controller(home, offline, settings):
    python = home / ".venv/Scripts/python.exe"
    if not python.exists():
        subprocess.run([sys.executable, "-m", "venv", home / ".venv"], check=True)
    check = [python, "-I", ROOT / "tools/inspect_setup_python.py", "14", LOCK]
    if subprocess.run(check, capture_output=True).returncode:
        options = ["--no-index"] if offline else []
        if settings.get("Wheelhouse"):
            options += ["--find-links", settings["Wheelhouse"]]
        subprocess.run([python, "-m", "pip", "install", "--only-binary=:all:", "--retries", "2",
                        *options, "-r", LOCK], check=True)
        subprocess.run(check, check=True, stdout=subprocess.DEVNULL)
    return python


def setup(home, folder, cfg, offline, qualification):
    options = cfg.get("setup", {})
    require(options.keys() <= {"Python310", "Library", "CompilerBin", "Wheelhouse", "WorkerWheelhouse"},
            "unsupported setup option")
    receipt = home / ("setup-" + uuid4().hex + ".json")
    args = dict(Device="cuda", RuntimeRoot=str(home), DatasetRoot=str(home / "data"),
                Offline=offline, ReceiptPath=str(receipt), Python314=sys.executable, **options)
    if qualification:
        args.update(QualificationSample=str(folder / "exposed.json"), SampleSha256=cfg["sample_sha256"])
    else:
        args.update(Prepared=str(folder / "development"), ScopedDevelopment=True)
    invoke("setup", args, stream=True)
    record = read_json(receipt.read_bytes())
    require(record["status"] == ("qualification-only" if qualification else "ready")
            and record["revision"] == release() and not record["dirty"] and record["effective_device"] == "cuda",
            "setup receipt does not match requested scope")
    return record


def compare(own, peer, peer_pin):
    require(peer["side"] == ("B" if own["side"] == "A" else "A") and peer["config"] == pin(peer_pin)
            and pin(peer["installation"]) != pin(own["installation"]) and peer["match"] == own["match"],
            "peer installation, config, session or runtime mismatch")


def handshake(cfg, side, folder, message, offline):
    start = utc(cfg["session"]["start_utc"])
    skew = cfg["session"]["skew_ms"] / 1000
    key = "ready-" + message["match"]["session"] + "-" + side
    end = time.monotonic() + min(1800, start + skew - time.time() + 10)
    require(time.time() + skew < start and start - time.time() < 1790, "start within 29 minutes before shared UTC")
    Store(cfg["publish"], offline).put(key, save(folder / "ready.json", message))
    peer = Store(cfg["peer"], offline)
    while True:
        require(time.monotonic() < end and time.time() < start, "peer unavailable before shared UTC")
        try:
            compare(message, peer.message(key[:-1] + ("B" if side == "A" else "A")), cfg["peer_config_sha256"])
            break
        except FileNotFoundError:
            time.sleep(1)
    while time.time() < start + skew:
        require(time.monotonic() < end, "clock changed during wait")
        time.sleep(.25)
    require(time.time() < start + skew + 10, "missed shared UTC launch")


def qualification_config(side, home, folder, cfg, record):
    study = cfg["session"]["study"]
    run, custody = home / "runs" / study, Path(cfg["custody"]) / study
    require(run.is_absolute() and custody.is_absolute() and not custody.is_relative_to(home)
            and not home.is_relative_to(custody), "use separate absolute custody and task locations")
    return dict(side=side, offline_demo=False, run_root=str(run), custody=str(custody),
                sample=str(folder / "exposed.json"), library=record["native_library"],
                worker_python=record["worker"]["executable"], models=record["inputs"]["model"],
                session={"limit_seconds": 3600} | cfg["session"],
                **{key: cfg[key] for key in ("provider_stop_utc", "sample_sha256", "minimum_free_bytes")})


def qualify(args, home, folder, cfg, record):
    side = args.side
    config = qualification_config(side, home, folder, cfg, record)
    for name in ("run_root", "custody"):
        private(config[name])
    path = save(folder / "config.json", config)
    common = dict(Profile=PROFILE, ControllerPython=record["controller"]["executable"], Config=str(path),
                  BudgetSeconds=cfg["session"].get("limit_seconds", 3600), ProgressMode="Plain")
    plan = invoke(side, common | dict(Mode="Plan"))
    print("Retain Plan", plan["config_sha256"], plan["session_sha256"], path)
    if not args.start:
        return "PREPARED"
    require(plan["config_sha256"] == pin(args.reference_data["config_sha256"]), "side Plan differs from external pin")
    common["SplitDigest"] = plan["config_sha256"]
    sealed = folder / "sealed.json"
    if not sealed.exists():
        require(not any(Path(config[k]).exists() for k in ("run_root", "custody")), "existing study, inspect Status and custody")
        code = ("import sys; from pathlib import Path; from prima_act.wire import encode,read_json;"
                "from prima_act.benchmarks.vm_checks import environment;"
                "sys.stdout.buffer.write(encode(environment(read_json(Path(sys.argv[1]).read_bytes()))))")
        env = read_json(subprocess.check_output([common["ControllerPython"], "-B", "-c", code, path], timeout=180))
        match = {k: env[k] for k in ("abi_sha256", "runtime_sha256", "model_sha256", "source", "tree")}
        match.update(session=plan["session_sha256"], sample=cfg["sample_sha256"])
        handshake(cfg | {"peer_config_sha256": args.reference_data["peer_config_sha256"]},
                  side, folder, dict(side=side, config=common["SplitDigest"], installation=env["installation"],
                                          match=match), args.offline)
        require(time.time() < utc(args.expires), "approval expired during handshake")
        result = invoke(side, common | dict(Mode="Run", EnableVmQualification=True, FullTimetable=True))
        require(result["state"] == "SEALED" and result["sealed"] == 7, "seven seals required")
        save(sealed, result)
    head = pin(read_json(sealed.read_bytes())["head_sha256"])
    common["TrustedDigest"] = head
    verified = invoke(side, common | dict(Mode="Verify"))
    require(verified["state"] == "VERIFIED" and verified["sealed"] == 7, "side verification failed")
    archive = folder / "return.zip"
    proof = folder / "export.json"
    if not proof.exists():
        save(proof, invoke(side, common | dict(Mode="Export", RestrictedDestination=str(archive),
                                                StorageBytes=cfg.get("storage_bytes", 2 << 30))))
    result = read_json(proof.read_bytes())
    require(result["head_sha256"] == head and valid(archive, result["archive_sha256"]), "return differs")
    print("Retain independently", side, head, result["archive_sha256"], archive.stat().st_size, flush=True)
    Store(cfg["returns"], args.offline).put(result["archive_sha256"], archive)
    return "EXPORTED"


def verify(args, home, folder, cfg):
    pins = args.reference_data["retained"]
    paths, hashes, heads = [], [], []
    limit = cfg.get("storage_bytes", 2 << 30)
    capacity(folder, cfg["minimum_free_bytes"] + limit + sum(pins[s]["bytes"] for s in "AB"))
    for side in "AB":
        row = pins[side]
        path = folder / (side + ".zip")
        key = pin(row["archive_sha256"])
        Store(cfg["returns"][side], args.offline).get(key, path, key, row["bytes"])
        paths.append(str(path))
        hashes.append(key)
        heads.append(pin(row["head_sha256"]))
    path = save(folder / "verifier.json", dict(session=cfg["session"]))
    report = invoke("A", dict(Mode="Reconcile", Profile=PROFILE, Config=str(path), SessionPath=paths,
                    SessionDigest=hashes, SideHeadDigest=heads, StorageBytes=limit,
                    ControllerPython=str(controller(home, args.offline, cfg.get("setup", {}))),
                    SplitDigest=pin(args.reference_data["session_sha256"]),
                    BudgetSeconds=cfg["session"].get("limit_seconds", 3600), Destination=str(folder / "comparison.json")))
    require(report["state"] == "PASS" and report["vm_qualified"] is True, "combined qualification did not pass")
    return "PASS"


def process(args, report):
    require(sys.version_info[:2] == (3, 14) and sys.maxsize > 2**32, "install x64 Python 3.14")
    require(not (args.check_only and args.start), "CheckOnly cannot start work")
    revision = release()
    print("[1/4]", args.scope, args.side, revision, flush=True)
    report.update(revision=revision)
    if not args.reference:
        issues = ["install the steward's private PRIMA_CAMPAIGN reference"]
        if args.side != "verifier":
            issues.extend(host_issues({}))
        raise ValueError(", ".join(issues))
    ref = read_json(private(args.reference).read_bytes())[args.scope]
    require(ref["side"] == args.side and ref["revision"] == revision, "reference side or revision differs")
    args.reference_data = ref
    home = private(ref["home"])
    report["home"] = str(home)
    key = pin(ref["manifest_sha256"])
    folder = private(home / "packages" / key)
    store = Store(ref["store"], args.offline)
    path = folder / "manifest.json"
    if args.check_only and not path.exists():
        if store.cloud:
            require(not args.offline, "offline inventory needs cached manifest")
            def inventory():
                with store.open(key) as remote:
                    return remote.read((8 << 20) + 1)
            raw = retry(inventory)
        else:
            raw = store.object(key).read_bytes()
        require(digest(raw) == key, "manifest digest differs")
    else:
        store.get(key, path, key)
        raw = path.read_bytes()
    manifest = read_json(raw)
    cfg = validate(manifest, args.scope, args.side, revision)
    args.expires = manifest["expires"]
    study = cfg.get("session", {}).get("study", cfg.get("split_digest"))
    print("[2/4]", study, folder, "prepare and start" if args.start else "inventory" if args.check_only else "prepare")
    files = manifest["files"]
    report.update(session=study, package=str(folder), bytes=sum(row["bytes"] for row in files.values()))
    missing = []
    for i, (name, row) in enumerate(files.items(), 1):
        base = home / "inputs" if name.startswith(("assets/", "development/")) else folder
        local = private(base / name)
        if not local.is_file() or local.stat().st_size != row["bytes"]:
            missing.append(i)
    report["missing_ordinals"] = missing
    print("Objects", len(files), "bytes", report["bytes"], "not staged", len(missing))
    issues = [] if args.side == "verifier" else host_issues(cfg.get("setup", {}))
    if args.side != "verifier" and not (home / "data/models/models-cuda.json").exists():
        try:
            capacity(home, (18 << 30) + cfg["minimum_free_bytes"])
        except ValueError as exc:
            issues.append(str(exc))
    if issues:
        raise ValueError(", ".join(issues))
    if args.check_only:
        return "INVENTORY ONLY"
    print("[3/4] Verifying approved inputs", flush=True)
    if args.scope == "benchmark":
        python = controller(home, args.offline, cfg.get("setup", {}))
        command = [python, "-B", "-m", "prima_act.benchmarks.input_split", args.side, args.reference]
        result = subprocess.run(command + (["--start"] if args.start else []) + (["--offline"] if args.offline else []))
        require(result.returncode == 0, f"split controller exited {result.returncode}, inspect Status and retained heads")
        report["missing_ordinals"] = []
        return "DISPATCHED" if args.start else "PREPARED"
    if args.side == "verifier":
        return verify(args, home, folder, cfg)
    if args.start:
        pin(ref["config_sha256"])
        pin(ref["peer_config_sha256"])
    require(time.time() < utc(cfg["session"]["start_utc"]) or (folder / "sealed.json").exists(),
            "shared start passed, obtain fresh agreement")
    stage(store, folder, files, cfg["minimum_free_bytes"])
    report["missing_ordinals"] = []
    cached = folder / "setup.json"
    if (folder / "sealed.json").exists():
        record = read_json(cached.read_bytes())
    else:
        record = setup(home, folder, cfg, args.offline, True)
        save(cached, dict(controller=record["controller"], worker=record["worker"],
                          native_library=record["native_library"], inputs={"model": record["inputs"]["model"]}))
    print("[4/4] Planning qualification", flush=True)
    return qualify(args, home, folder, cfg, record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", choices=("qualification", "benchmark"))
    parser.add_argument("side", choices=("A", "B", "verifier"))
    parser.add_argument("--reference")
    for flag in ("check-only", "offline", "start"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    start = time.monotonic()
    command = (r".\Verify-Qualification.ps1" if args.side == "verifier" else
               rf".\Prepare-Qualification.ps1 -Side {args.side}" if args.scope == "qualification"
               else rf".\Prepare-Benchmark-{args.side}.ps1")
    report = dict(scope=args.scope, side=args.side, next_command=command, exit_code=2, state="BLOCKED")
    try:
        report["state"] = process(args, report)
        report["exit_code"] = 0
        if not args.start and not args.check_only and args.side != "verifier":
            report["next_command"] += " -Start"
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        report["remediation"] = (str(exc) if type(exc) is ValueError else
                                 type(exc).__name__ + " - check private reference, access and retained evidence")
    report["elapsed_seconds"] = round(time.monotonic() - start, 2)
    print(report["state"], report.get("remediation", ""), report["elapsed_seconds"], "seconds")
    if not args.check_only and "home" in report:
        base = private(Path(report["home"]) / "reports" / uuid4().hex)
        save(base.with_suffix(".json"), report)
        base.with_suffix(".md").write_text("# Input preparation\n\n" + "\n".join(
            f"- {k} = {v}" for k, v in report.items()), encoding="utf-8")
        print("Private report", base.with_suffix(".json"))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
