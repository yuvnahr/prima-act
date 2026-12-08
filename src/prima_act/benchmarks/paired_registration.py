"""Capture a target host and assemble review inputs for the crossed study."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter

from ..native import Native
from ..project import project_root
from ..wire import digest, encode, read_json, require
from .data import file_hash, write_json
from .models import Worker
from .paired_design import INTERACTION, NINE_ARMS, contrast_registration, orders
from .paired_exposure import verify_paired_exposure
from .quick_inputs import hardware


def paths(args, root):
    return dict(models=args.models, worker_python=args.worker_python, library=args.library,
                worker_script=root / "tools/model_worker.py")


def installation_sha256():
    if os.name == "nt":
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            identity = winreg.QueryValueEx(key, "MachineGuid")[0]
    else:
        identity = Path("/etc/machine-id").read_text(encoding="ascii")
    identity = identity.strip().lower().replace("-", "")
    require(re.fullmatch(r"[0-9a-f]{32}", identity) and int(identity, 16), "host installation identity is unavailable")
    return digest(encode(["prima-act-paired-host-v1", identity]))


def host_identity(args, *, include_installation=True):
    root = project_root()
    revision, tree = subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=root, text=True).splitlines()
    require(not subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=root),
            "paired host identity requires a clean source checkout")
    info = hardware()

    def interpreter(path):
        raw = subprocess.check_output([path, "-I", "-m", "pip", "list", "--format=json"], timeout=45)
        versions = sorted((row["name"].lower(), row["version"]) for row in read_json(raw))
        return dict(executable_sha256=file_hash(path), packages_sha256=digest(encode(versions)))

    identity = dict(source_revision=revision, source_tree=tree,
                    assets={name: file_hash(path) for name, path in paths(args, root).items()},
                    controller=interpreter(sys.executable), worker=interpreter(args.worker_python),
                    tokenizer_sha256=file_hash(root / "src/prima_act/assets/tokenizer.json"),
                    hardware={key: value for key, value in info.items() if key not in {"ram_available_bytes", "gpu"}}
                    | {"gpu": [{k: v for k, v in gpu.items() if k != "free_mib"} for gpu in info["gpu"]]},
                    device=args.device, runtime_environment={key: os.environ.get(key) for key in
                                                            ("CUDA_VISIBLE_DEVICES", "OMP_NUM_THREADS", "MKL_NUM_THREADS")})
    if include_installation:
        identity["installation_sha256"] = installation_sha256()
    return identity


def field_differences(expected, actual, prefix=""):
    if type(expected) is type(actual) is dict:
        different = []
        for key in sorted(expected.keys() | actual.keys()):
            field = prefix + key
            if key in expected and key in actual:
                different.extend(field_differences(expected[key], actual[key], field + "."))
            else:
                different.append(field)
        return different
    return [] if type(actual) is type(expected) and expected == actual else [prefix.rstrip(".")]


def require_pins(expected, actual, message):
    fields = field_differences(expected, actual)
    require(not fields, f"{message}: {', '.join(fields)}")


def capture(args):
    start = perf_counter()
    host = host_identity(args)
    Native(args.library)
    args.out.mkdir(parents=True)
    with Worker(args.worker_python, project_root() / "tools/model_worker.py", args.models, args.out / "worker.log",
                args.device) as worker:
        model = worker.provenance
    require_pins({"manifest_sha256": host["assets"]["models"], "worker_sha256": host["assets"]["worker_script"],
                  "device": host["device"]}, {k: v for k, v in model.items() if k != "runtime"},
                 "worker profile differs from the verified assets")
    profile = dict(schema=1, host=host, model=model, profile_seconds=perf_counter() - start)
    write_json(args.out / "profile.json", profile)


def build(draft, authored, profile, truth_sha256):
    from .paired_study import study_grid

    require(profile["schema"] == 1 and type(profile["schema"]) is int
            and profile["model"].keys() == {"manifest_sha256", "worker_sha256", "device", "runtime"}
            and bool(profile["model"]["runtime"]), "registration needs a captured worker runtime")
    model, host = profile["model"], profile["host"]
    require_pins(dict(manifest_sha256=host["assets"]["models"], worker_sha256=host["assets"]["worker_script"],
                      device=host["device"]), {k: v for k, v in model.items() if k != "runtime"},
                 "captured model and host pins differ")
    seed = draft["seed"]
    public = authored | {"blocks": [block | dict(order=order, seed=seed + index)
                                    for index, (block, order) in enumerate(orders(authored["blocks"], seed))]}
    registration = draft | dict(schema=2, design_schema=1, mode="estimation", status="frozen", scope=["B07"],
                                estimand="STRICT-REUSE-DELIVERY-v1", public_schedule_schema=2,
                                arms=list(NINE_ARMS), ranked_context_control=True, superiority_margin=None,
                                contrasts=contrast_registration(), interaction=[list(term) for term in INTERACTION],
                                host=host, model=model, approval=None, operations={},
                                data=dict(public_sha256=digest(encode(public)), truth_sha256=truth_sha256))
    return public, registration, approval_request(registration, study_grid(public, registration))


def approval_request(registration, grid):
    host = registration["host"]
    inputs = host["assets"] | dict(public=registration["data"]["public_sha256"], truth=registration["data"]["truth_sha256"],
                                   registration=digest(encode(registration)))
    return dict(schema=1, status="pending independent approval", source_revision=host["source_revision"],
                scope=["B07"], mode="estimation", study=registration["id"],
                operations={"paired-study": dict(inputs=inputs, parameters={"device": registration["model"]["device"]})},
                counts=dict(cells=len(grid), scheduled_arm_offers=sum(len(cell["demands"]) for cell in grid),
                            independent_groups=registration["independent_groups"]), execution=registration["execution"])


def bind_exposure(public, registration, request, frame, journal):
    from .paired_study import study_grid

    require(registration.get("study_scope") != "previously exposed engineering rehearsal",
            "exposed rehearsals cannot request protected approval")
    grid = study_grid(public, registration)
    require(request == approval_request(registration, grid), "approval request differs from the frozen registration and schedule")
    proof = verify_paired_exposure(frame, file_hash(frame), journal, public, grid, registration["id"])
    operation = request["operations"]["paired-study"]
    return dict(request, operations={"paired-study": dict(operation, inputs=dict(
                    operation["inputs"], exposure_registry=proof["frame_sha256"]))},
                exposure_review=dict(identity_frame_sha256=proof["frame_sha256"], journal_sha256=proof["journal_sha256"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    profile = commands.add_parser("profile", help="start the exact model worker for a runtime profile without evaluating any offer")
    profile.add_argument("--device", choices=("cpu", "cuda"), required=True)
    for key in ("worker-python", "models", "library", "out"):
        profile.add_argument("--" + key, type=Path, required=True)
    register = commands.add_parser("build", help="produce unsigned inputs and a request for independent authorization")
    for key in ("design", "public-draft", "truth", "profile", "out"):
        register.add_argument("--" + key, type=Path, required=True)
    bind = commands.add_parser("bind-exposure", help="attach the custodian's exposure commitments to a pending request")
    for key in ("public", "registration", "request", "exposure-registry", "development-use-journal", "out"):
        bind.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    if args.command == "profile":
        capture(args)
        return
    if args.command == "bind-exposure":
        public, registration, request = (read_json(path.read_bytes()) for path in (args.public, args.registration, args.request))
        require(args.public.read_bytes() == encode(public) and args.registration.read_bytes() == encode(registration),
                "approval binding needs the canonical public and registration files")
        result = bind_exposure(public, registration, request, args.exposure_registry, args.development_use_journal)
        write_json(args.out, result)
        return
    public, registration, request = build(read_json(args.design.read_bytes()), read_json(args.public_draft.read_bytes()),
                                          read_json(args.profile.read_bytes()), file_hash(args.truth))
    args.out.mkdir(parents=True)
    write_json(args.out / "public.json", public)
    write_json(args.out / "registration.json", registration)
    write_json(args.out / "approval-request.json", request)
    counts = request["counts"]
    (args.out / "summary.md").write_text(
        f"# Paired estimation design\n\n{counts['cells']} arm cells across {counts['independent_groups']} connected histories. "
        f"{counts['scheduled_arm_offers']} scheduled arm offers. Independent authorization pending.\n",
        encoding="utf-8")


if __name__ == "__main__":
    main()
