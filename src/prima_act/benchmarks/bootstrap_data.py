"""Verify or transfer Windows quick-run development inputs."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns, sleep

from ..wire import digest, encode, require
from .data import COHORTS, WIKI_CONFIG, file_hash, prepare_wiki, write_json
from .datasets import WIKI_RELEASE, checksum, fetch, sources
from .provision import acquire_alternate, acquire_models
from .quick_inputs import FILES, PUBLIC_PANELS, hardware
from .quick_process import NS, atomic_json, run_owned
from .quick_work import prepare_development

DEVELOPMENT = ("development.public.json", "development.truth.json")
ASSETS = (*DEVELOPMENT, "census.json", "exposure.json")
RAW = "wikifactdiff/legacy.parquet"
OPTIONAL = ("SciFact", "NFCorpus", "FiQA", "MuSiQue")


def read(path):
    return json.loads(path.read_bytes())


def pinned_dataset(root, name, offline):
    url, method, expected, _ = sources()[name]
    path = root / name
    if not path.exists():
        require(not offline, f"offline cache needs {name}")
        restartable(lambda: fetch(path, url, method, expected))
    require(checksum(path, method) == expected, f"source checksum mismatch: {name}")
    return path


def restartable(operation):
    for attempt in range(3):
        try:
            return operation()
        except OSError:
            if attempt == 2:
                raise
            sleep(2**attempt)


def development_pins(prepared):
    census = read(prepared / "census.json")
    require(census["dataset"] == "Orange/WikiFactDiff" and census["configuration"] == WIKI_CONFIG
            and census["release"] == WIKI_RELEASE and census["raw_sha256"] == sources()[RAW][2],
            "development census belongs to a different source release")
    pins = {name: file_hash(prepared / name) for name in DEVELOPMENT}
    require(all(census["hashes"][name] == sha for name, sha in pins.items()), "development file checksum differs")
    public, truth = (read(prepared / name)["units"] for name in DEVELOPMENT)
    identities = [unit["id"] for unit in public]
    require(len(set(identities)) == len(identities) == len(truth)
            and set(identities) == {unit["id"] for unit in truth}
            and len({unit["group"] for unit in public}) >= 100, "development lineage coverage or labels differ")
    return census, pins


def exposure(path):
    registry = read(path)
    require(registry.keys() == COHORTS and all(values is None or isinstance(values, list) and
            all(type(item) is str for item in values) for values in registry.values()), "invalid exposure registry")
    return registry


def reservations(path):
    value = read(path)
    require(value["kind"] == "prima-act-development-reservations" and value["seed"] == 17
            and isinstance(value["panels"], dict), "reservation file lacks the development contract")
    return path


def verify_kit(root):
    manifest = read(root / "manifest.json")
    pins = manifest["files"]
    required = {"prepared/" + name for name in ASSETS}
    require(manifest["kind"] == "prima-act-bootstrap-inputs" and manifest["schema"] == 1
            and manifest["release"] == WIKI_RELEASE and required <= pins.keys() <= required | {"reservations.json"},
            "unknown or incomplete portable input kit")
    for name, row in pins.items():
        path = root / name
        require(path.resolve().is_relative_to(root.resolve()) and path.is_file() and not path.is_symlink()
                and path.stat().st_size == row["bytes"] and file_hash(path) == row["sha256"],
                f"portable input hash differs: {name}")
    prepared = root / "prepared"
    census, public = development_pins(prepared)
    require(census["exposure_registry_sha256"] == file_hash(prepared / "exposure.json")
            and manifest["development_pins"] == public and manifest["parent_census_sha256"] == census["parent_census_sha256"],
            "portable census, exposure or cohort differs")
    exposure(prepared / "exposure.json")
    return prepared, reservations(root / "reservations.json") if "reservations.json" in pins else None


def make_kit(prepared, registry, out, panels):
    census, pins = development_pins(prepared)
    exposure(registry)
    parent = file_hash(prepared / "census.json")
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".prepared-") as scratch:
        kit = Path(scratch) / out.name
        target = kit / "prepared"
        target.mkdir(parents=True)
        shutil.copyfile(registry, target / "exposure.json")
        for name in DEVELOPMENT:
            shutil.copyfile(prepared / name, target / name)
        compact = {key: census[key] for key in ("dataset", "configuration", "release", "raw_sha256", "salt")}
        write_json(target / "census.json", dict(compact, hashes=pins, parent_census_sha256=parent,
                                              exposure_registry_sha256=file_hash(registry)))
        if panels:
            shutil.copyfile(reservations(panels), kit / "reservations.json")
        files = {item.relative_to(kit).as_posix(): dict(bytes=item.stat().st_size, sha256=file_hash(item))
                 for item in kit.rglob("*") if item.is_file()}
        write_json(kit / "manifest.json", dict(kind="prima-act-bootstrap-inputs", schema=1, release=WIKI_RELEASE,
                                              parent_census_sha256=parent, files=files, development_pins=pins))
        verify_kit(kit)
        if out.exists():
            verify_kit(out)
            require((out / "manifest.json").read_bytes() == (kit / "manifest.json").read_bytes(),
                    "different inputs already use this kit directory")
        else:
            kit.rename(out)
    print(f"Verified development kit {out / 'manifest.json'}")


def model_files(root, device, offline):
    if (root / f"models-{device}-alternate.json").is_file():
        restartable(lambda: acquire_alternate(root, device, offline=offline))
        return root / f"models-{device}.json"
    return restartable(lambda: acquire_models(root, device, offline=offline))


def resolve_paths(args, device):
    root = args.data.resolve()
    prepared, panels = args.prepared, args.panels
    if args.kit:
        require(prepared is None, "pick either an input kit or a prepared development path")
        prepared, supplied = verify_kit(args.kit)
        panels = panels or supplied
    default_panels = root / "quick-development-reservations.json"
    if panels is None and default_panels.is_file():
        panels = default_panels
    if prepared is None:
        candidate = root / "prepared/wikifactdiff"
        possible = sorted(candidate.glob("*/census.json"))
        if (candidate / "census.json").is_file():
            prepared = candidate
        elif len(possible) == 1:
            prepared = possible[0].parent
        else:
            require(not possible, "several prepared versions exist; supply -Prepared explicitly")
            registry = root / "exposure.json"
            require(registry.is_file(), "supply the approved bootstrap-inputs kit or datasets/exposure.json")
            cohorts = exposure(registry)
            raw = pinned_dataset(root, RAW, args.offline)
            prepared = Path(prepare_wiki(raw, candidate, WIKI_RELEASE, cohorts, cache=True)["prepared"])
    census, pins = development_pins(prepared)
    model = model_files(root / "models", device, args.offline)
    optional = {}
    for card, files in (() if getattr(args, "scoped_development", False) else FILES.items()):
        if card in PUBLIC_PANELS and not panels:
            optional[card] = "development reservations unavailable"
            continue
        try:
            if card in OPTIONAL or card in PUBLIC_PANELS:
                for file in files:
                    pinned_dataset(root, file, args.offline)
            else:
                require(all((root / file).is_file() for file in files), "local optional input unavailable")
        except (OSError, ValueError) as exc:
            optional[card] = str(exc)
        else:
            optional[card] = None
    if panels:
        reservations(panels)
    return dict(prepared=str(prepared.resolve()), panels=str(panels.resolve()) if panels else None, optional=optional,
                release=census["release"], development_pins=pins, prepared_census_sha256=file_hash(prepared / "census.json"),
                model=str(model.resolve()), model_sha256=file_hash(model))


def qualification(args):
    from .vm_checks import sample, validate_device

    require(args.device == "cuda" and not any((args.prepared, args.kit, args.panels)), "qualification only")
    config = dict(sample=str(args.qualification_sample.resolve()), sample_sha256=args.sample_sha256,
                  worker_python=str(args.worker), library=str(args.library))
    sample(config)
    validate_device(hardware())
    model = restartable(lambda: acquire_models(args.data.resolve() / "models", "cuda", offline=args.offline))
    config["models"] = str(model)
    atomic_json(args.out / "probe.json", config)
    usage = {}
    command = [args.controller, "-B", "-m", "prima_act.benchmarks.bootstrap_data", "probe", args.out]
    code = run_owned(command, perf_counter_ns() + 900 * NS, args.out / "callback.log", usage=usage)
    require(code == 0 and not usage.get("remaining_job_processes"), "qualification probe failed, see callback.log")
    result = read(args.out / "probe-result.json")
    require(result["model_sha256"] == file_hash(model), "qualification model changed")
    atomic_json(args.out / "inputs.json", dict(model=str(model), model_sha256=file_hash(model),
                callback_contract="qualification-only", sample_sha256=args.sample_sha256,
                library_sha256=file_hash(args.library), job=usage, callback_exit=code))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    kit = commands.add_parser("make-kit")
    for field in ("prepared", "exposure", "out", "panels"):
        kit.add_argument("--" + field, type=Path, required=field != "panels")
    commands.add_parser("verify-kit").add_argument("kit", type=Path)
    commands.add_parser("device").add_argument("device", choices=("auto", "cpu", "cuda"))
    ready = commands.add_parser("ready")
    commands.add_parser("probe").add_argument("folder", type=Path)
    ready.add_argument("--qualification-sample", type=Path)
    ready.add_argument("--scoped-development", action="store_true")
    ready.add_argument("--sample-sha256")
    ready.add_argument("--device", choices=("cpu", "cuda"), required=True)
    ready.add_argument("--offline", action="store_true")
    for field in ("data", "prepared", "kit", "panels", "out", "controller", "worker", "library", "readiness-cache"):
        ready.add_argument("--" + field, type=Path, required=field not in {"prepared", "kit", "panels", "readiness-cache"})
    args = parser.parse_args()
    if args.action == "probe":
        from .vm_checks import probe

        atomic_json(args.folder / "probe-result.json", probe(read(args.folder / "probe.json"), args.folder))
    elif args.action == "make-kit":
        make_kit(args.prepared, args.exposure, args.out, args.panels)
    elif args.action == "verify-kit":
        verify_kit(args.kit)
    elif args.action == "device":
        caps = hardware()
        cuda = bool(caps["gpu"] and caps["gpu"][0]["free_mib"] >= 3072)
        require(args.device != "cuda" or cuda, "CUDA requires a compatible NVIDIA GPU with at least 3072 MiB free")
        print(("cuda" if cuda else "cpu") if args.device == "auto" else args.device)
    elif args.qualification_sample:
        qualification(args)
    else:
        state = resolve_paths(args, args.device)
        host = hardware()
        require(host["ram_available_bytes"] >= 4 * 1024**3, "need at least 4 GiB of available host memory")
        library_sha = file_hash(args.library)
        from ..project import project_root

        project = project_root()
        pinned_code = [*sorted((project / "src/prima_act").rglob("*.py")), project / "tools/model_worker.py"]
        installed = {}
        for key in ("controller", "worker"):
            python = getattr(args, key)
            packages = subprocess.check_output([python, "-I", "-m", "pip", "list", "--format", "json"], timeout=45)
            installed[key] = (file_hash(python), digest(packages))
        fingerprint = digest(encode(dict(models=state["model_sha256"], library=library_sha, corpus=state["development_pins"],
                                         code=[file_hash(path) for path in pinned_code], installed=installed,
                                         effective_device=args.device, cpu=host["cpu"], windows=host["windows"],
                                         gpu=[{k: v for k, v in row.items() if k != "free_mib"} for row in host["gpu"]])))
        cached = False
        cached_from = None
        cpu = args.device == "cpu"
        callback_status = "cpu_readiness_callbacks_verified" if cpu else "model_callbacks_verified"
        # Cold CUDA startup includes hashing the model files and loading quantized shards.
        callback_budget = 600 if cpu else 900
        if args.readiness_cache and args.readiness_cache.is_file():
            prior = read(args.readiness_cache)
            prior_receipt = Path(prior["receipt"])
            cached = (prior["fingerprint"] == fingerprint and prior_receipt.is_file()
                      and file_hash(prior_receipt) == prior["sha256"]
                      and read(prior_receipt)["status"] == callback_status)
            if cached:
                cached_from = str(prior_receipt)
        usage, code = {}, 0
        if not cached:
            prepared = args.out / "development"
            prepare_development(Path(state["prepared"]), prepared, v2=True)
            command = [args.controller, "-B", "-m", "prima_act.benchmarks.quick_work", "Model", "--out",
                              args.out / "Model", "--models", state["model"], "--development", prepared,
                              "--worker-python", args.worker, "--device", args.device, "--library", args.library]
            if cpu:
                command.append("--cpu-readiness")
            code = run_owned(command, perf_counter_ns() + callback_budget * NS, args.out / "callback.log", usage=usage)
            if code == 0 and args.readiness_cache:
                callback = (args.out / "Model/receipt.json").resolve()
                atomic_json(args.readiness_cache, dict(fingerprint=fingerprint, receipt=str(callback), sha256=file_hash(callback)))
        state.update(device=args.device, library_sha256=library_sha, hardware=host, callback_exit=code, job=usage,
                     callback_budget_seconds=callback_budget, callback_contract=callback_status,
                     callback_reused=cached, callback_receipt=cached_from, readiness_fingerprint=fingerprint)
        atomic_json(args.out / "inputs.json", state)
        require(code == 0 and not usage.get("remaining_job_processes"), "paid readiness callback failed; see callback.log")


if __name__ == "__main__":
    main()
