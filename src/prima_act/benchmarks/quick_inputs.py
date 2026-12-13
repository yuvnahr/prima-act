"""Inspect optional local caches independently, without provisioning or opening final truth."""
import ctypes as c
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from .quick_process import atomic_json
from .quick_plan import SEED
from .correction_io import open_correction_import
from .natural_review import verify_natural_inputs
from .research_reservations import require_development_approval
from ..wire import read_json, require


FILES = {
    "SciFact": ("beir/scifact.zip",),
    "NFCorpus": ("beir/nfcorpus.zip",),
    "FiQA": ("beir/fiqa.zip",),
    "HotpotQA": ("hotpotqa/dev-distractor.json",),
    "MuSiQue": ("musique/release.zip", "musique/scorer/evaluate_v1.0.py"),
    "VersionQA Software": ("versionqa-software/evaluation.csv", "versionqa-software/chunks.parquet"),
    "VersionQA Legal": ("versionqa-legal/evaluation.csv", "versionqa-legal/chunks.parquet"),
    "LongMemEval": ("longmemeval/s.json",),
    "Natural": ("natural/development-public.json", "natural/development-truth.json", "natural/development-review.json"),
}
PUBLIC_PANELS = {"HotpotQA", "VersionQA Software", "VersionQA Legal", "LongMemEval"}


class MemoryStatus(c.Structure):
    _fields_ = [("length", c.c_uint32), ("load_percent", c.c_uint32),
                ("total", c.c_uint64), ("available", c.c_uint64), ("other", c.c_uint64 * 5)]


def hardware():
    import winreg

    memory = MemoryStatus(length=c.sizeof(MemoryStatus))
    if not c.windll.kernel32.GlobalMemoryStatusEx(c.byref(memory)):
        raise c.WinError()
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
        cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    gpus = []
    if path := shutil.which("nvidia-smi"):
        result = subprocess.run([path, "--query-gpu=name,memory.total,memory.free,compute_cap,driver_version",
                                 "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                name, total, free, capability, driver = (part.strip() for part in line.split(","))
                gpus.append(dict(name=name, total_mib=int(total), free_mib=int(free),
                                 capability=capability, driver=driver))
    return dict(cpu=cpu, logical_processors=os.cpu_count(), gpu=gpus, windows=platform.version(),
                ram_available_bytes=memory.available, ram_total_bytes=memory.total)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git_identity(root):
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
    if result.returncode:
        return None, None
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    diff = subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=root)
    # Include current quick code in a dirty development checkout, including new files.
    files = sorted(root.glob("src/prima_act/benchmarks/quick*.py")) + [root / "Run-QuickBenchmarks.ps1"]
    files += sorted(root.glob("src/prima_act/benchmarks/certificate*.py"))
    return result.stdout.strip(), hashlib.sha256(tracked + diff + b"".join(path.read_bytes() for path in files)).hexdigest()


def inventory(args):
    from .paired_registration import installation_sha256

    host = hardware()
    device = args.device
    if device == "auto":
        fits = host["gpu"] and host["gpu"][0]["free_mib"] >= 3072
        device = "cuda" if fits else "cpu"
    revision, source_fingerprint = git_identity(args.root) if shutil.which("git") else (None, None)
    prepared = args.prepared or args.data / "prepared/wikifactdiff"
    if not (prepared / "census.json").is_file() and prepared.is_dir():
        candidates = sorted(path.parent for path in prepared.glob("*/census.json"))
        if len(candidates) == 1:
            prepared = candidates[0]
    reservations, reserved_panels, reservation_error = None, {}, "development reservation file unavailable"
    panels_file = args.panels or args.data / "quick-development-reservations.json"
    approval_path = getattr(args, "development_approval", None)
    approval_sha = getattr(args, "development_approval_sha256", None)
    if panels_file.is_file():
        try:
            raw = panels_file.read_bytes()
            manifest = read_json(raw)
            if (manifest["kind"] != "prima-act-development-reservations" or manifest["seed"] != SEED
                    or not isinstance(manifest["panels"], dict)):
                raise ValueError("unexpected reservation manifest")
            approval = require_development_approval(approval_path, approval_sha, manifest)
            reservations = args.run / "development-reservations.json"
            reservations.write_bytes(raw)
            reserved_panels = manifest["panels"].keys() & approval["frames"].keys()
        except (OSError, ValueError, TypeError, KeyError) as exc:
            reservation_error = str(exc)
    available = {}
    for name, paths in FILES.items():
        missing = [path for path in paths if not (args.data / path).is_file()]
        if missing:
            available[name] = "missing " + ", ".join(missing)
        elif name in PUBLIC_PANELS and name not in reserved_panels:
            available[name] = f"needs a prospectively reserved development panel ({reservation_error})"
        else:
            available[name] = None
    model = args.data / f"models/models-{device}.json"
    worker_python = args.worker_python or args.root / ".model-venv/Scripts/python.exe"
    library = args.library or args.root / "build/libprima_act_native.dll"
    alternate = args.alternate_models or args.data / f"models/models-{device}-alternate.json"
    explicit_registration = getattr(args, "protected_registration", None)
    registration = explicit_registration or args.data / "registration.json"
    locked = bool(explicit_registration) or registration.is_file()
    journal = getattr(args, "development_use_journal", None)
    natural_pin = getattr(args, "natural_review_manifest_sha256", None)
    natural = []
    if not available["Natural"]:
        try:
            verify_natural_inputs(args.data / "natural", natural_pin)
            public = json.loads((args.data / FILES["Natural"][0]).read_bytes())
            acceleration = public["acceleration"]
            if type(acceleration) is not int or acceleration <= 1:
                raise ValueError("invalid acceleration")
            if locked:
                final_public = args.data / "natural/public.json"
                registration_data = json.loads(registration.read_bytes())
                if registration_data.get("natural"):
                    if not final_public.is_file():
                        raise ValueError("locked natural cohort identities unavailable for disjointness check")
                    final_blocks = json.loads(final_public.read_bytes())["trace_blocks"]
                    final_groups = {demand["group"] for block in final_blocks for demand in block["demands"]}
                    final_edits = {event["record"]["source_id"] for block in final_blocks for event in block["events"]}
                    if any(any(demand["group"] in final_groups for demand in block["demands"]) or
                           any(event["record"]["source_id"] in final_edits for event in block["events"])
                           for block in public["trace_blocks"]):
                        raise ValueError("development source overlaps the locked natural cohort")
            for block in public["trace_blocks"]:
                window = datetime.fromisoformat(block["end_timestamp"]) - datetime.fromisoformat(block["origin_timestamp"])
                id = block["id"]
                if not (isinstance(id, str) and id.isascii() and id.isalnum() and id == id.lower()):
                    raise ValueError("invalid source block ID")
                if window.total_seconds() <= 0 or not block["demands"]:
                    raise ValueError("empty window")
                natural.append(dict(id=id, seconds=window.total_seconds(), offers=len(block["demands"]), acceleration=acceleration))
            if len({row["id"] for row in natural}) != len(natural):
                raise ValueError("duplicate source block ID")
            if not natural:
                raise ValueError("no source blocks")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            available["Natural"] = f"development source metadata unavailable: {exc}"
    known_data = args.data / "datasets.json"
    correction_import = getattr(args, "correction_import", None)
    correction_sha = getattr(args, "correction_import_sha256", None)
    if correction_import or correction_sha:
        cases, _, _ = open_correction_import(correction_import, correction_sha)
        require(cases, "B06 review import contains no adjudicated proposals")
    cache_pins = {name: sha(path) if path.is_file() else None for name, path in
                  {"datasets": known_data, "census": prepared / "census.json", "model": model,
                   "library": library, "panels": reservations, "panel_approval": approval_path, "alternate": alternate,
                   "protected_registration": registration if locked else None}.items() if path}
    if correction_import:
        cache_pins["development_correction"] = correction_sha
    if available["Natural"] is None:
        cache_pins["natural_review_manifest"] = natural_pin
    host_identity = dict(host)
    del host_identity["ram_available_bytes"]
    host_identity["gpu"] = [{key: val for key, val in gpu.items() if key != "free_mib"} for gpu in host["gpu"]]
    tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=args.root, text=True).strip() if revision else None
    fingerprint = dict(schema=1, host=host_identity, code=revision, working_source_sha256=source_fingerprint,
                       source_tree=tree, installation=installation_sha256(), controller=sha(Path(sys.executable)),
                       worker_python=sha(worker_python) if worker_python.is_file() else None,
                       worker_script=sha(args.root / "tools/model_worker.py"),
                       protocol=getattr(args, "profile", "legacy-v1"), caches=cache_pins, device=device, available=available)
    result = dict(hardware=host, fingerprint=fingerprint, device=device, model=str(model), library=str(library),
                worker_python=str(worker_python), prepared=str(prepared), available=available,
                alternate=str(alternate) if alternate.is_file() else None, locked_public_campaign=locked,
                data=str(args.data), panels=str(reservations) if reservations else None, natural_windows=natural,
                protected_registration=str(registration) if locked else None,
                natural_review_manifest_sha256=natural_pin,
                development_approval=str(approval_path) if approval_path else None,
                development_approval_sha256=approval_sha, development_use_journal=str(journal or args.run / "development-use"),
                shared_use_journal=bool(journal),
                correction_import=str(correction_import) if correction_import else None, correction_import_sha256=correction_sha,
                model_available=model.is_file() and worker_python.is_file()
                and host["ram_available_bytes"] >= 4 * 1024**3
                and (device == "cpu" or host["gpu"] and host["gpu"][0]["free_mib"] >= 3072),
                compiler=bool(shutil.which("g++")), git=revision is not None)
    if getattr(args, "include_certificates", False) and revision:
        result["source_tree"] = tree
        result["source_dirty"] = bool(subprocess.check_output(
            ["git", "status", "--porcelain=v1", "--untracked-files=normal"], cwd=args.root))
    if getattr(args, "profile", None) == "development-v2":
        fingerprint["profile"] = args.profile
    return result


if __name__ == "__main__":
    from .quick_process import arguments

    args = arguments().parse_args()
    atomic_json(args.run / "preflight.json", inventory(args))
