"""Generate a private qualification config from verified local Windows inputs."""
import argparse
from pathlib import Path
import subprocess
import sys

from prima_act.benchmarks import approved_campaign, campaign, reviewed_qualification
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.quick_panels import BEIR_SWEEP_CAPS, BEIR_SWEEP_OFFERS
from prima_act.project import project_root
from prima_act.wire import encode, read_json, require


def schema():
    path = {"type": "string", "pattern": r"\S"}
    sha = {"type": "string", "pattern": "^[0-9a-f]{64}$"}

    def fields(names, *, required=(), value=path):
        return dict(type="object", properties={name: value for name in sorted(names)}, required=sorted(required),
                    additionalProperties=False)

    sweep_assets = campaign.BEIR_WIRE_PATHS | {"pilot"}
    sweep = fields(sweep_assets, required=sweep_assets)
    sweep["properties"].update(protocol=dict(enum=list(BEIR_SWEEP_CAPS)),
                               corpora=dict(type="array", minItems=1, uniqueItems=True, items={"enum": list(BEIR_SWEEP_OFFERS)}))
    pairs = fields(campaign.PAIRED_PATHS)
    pairs["properties"].update({name: sha for name in campaign.PAIRED_DIGESTS})
    pairs["properties"]["device"] = dict(enum=["cpu", "cuda"])
    spec = fields(campaign.OPERATOR_PATHS)
    spec.update({"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "PRIMA-ACT private operator config v1",
                 "required": ["schema"]})
    spec["properties"].update({name: fields(names, required=names) for name, names in campaign.OPERATOR_GROUPS.items()})
    for name in ("dedicated_development", "packing_development"):
        spec["properties"][name]["properties"]["source_checkout"] = path
    spec["properties"].update(schema={"const": 1, "type": "integer"}, paired=pairs, beir_sweep=sweep,
                              minimum_output_free_bytes={"type": "integer", "minimum": 1},
                              certificate_stress_indices=dict(type="array", minItems=1, uniqueItems=True,
                                                              items={"type": "integer", "enum": campaign.ALL_STRESS_INDICES}),
                              reviewed_samples=fields(reviewed_qualification.ROUTES),
                              final_operations=dict(type="object", additionalProperties=False, properties={
                                  name: fields(operation.options | approved_campaign.APPROVAL | {approved_campaign.ANCHOR},
                                               value={"type": ["string", "number"]})
                                  for name, operation in approved_campaign.OPERATIONS.items()}))
    for operation in spec["properties"]["final_operations"]["properties"].values():
        operation["properties"][approved_campaign.ANCHOR] = path
    return spec


def build(root, *, setup_receipt=None, wheelhouse=None, library=None, minimum=1024**3):
    require(type(minimum) is int and minimum > 0, "output disk headroom must be positive bytes")
    if setup_receipt:
        require(wheelhouse is None and library is None, "choose one source for the Windows input paths")
        receipt = read_json(setup_receipt.read_bytes())
        revision, tree = subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=root, text=True,
                                                 timeout=10).splitlines()
        require(receipt["status"] == "ready" and receipt["exit_code"] == 0 and receipt["dirty"] is False
                and receipt["revision"] == revision and receipt["tree"] == tree,
                "setup receipt must be ready on the exact clean checkout")
        require("native_library" in receipt, "older setup receipts need explicit library and wheelhouse paths")
        wheelhouse, library = Path(receipt["wheelhouse"]), Path(receipt["native_library"])
        require(file_hash(library) == receipt["inputs"]["library_sha256"], "native library changed since setup")
    require(wheelhouse and wheelhouse.is_dir() and library and library.is_file(), "provide the existing verified wheelhouse and native library")
    subprocess.run([sys.executable, "-B", root / "tools/verify_wheelhouse.py", str(wheelhouse.resolve()),
                    root / "requirements-dev.txt"], cwd=root, check=True, timeout=120,
                   stdout=subprocess.DEVNULL)
    from prima_act.native import Native

    require(Native(library.resolve()).lib.prima_confirm_lazy_v2, "native library lacks the installed controller interface")
    return dict(schema=1, wheelhouse=str(wheelhouse.resolve()), native_library=str(library.resolve()),
                minimum_output_free_bytes=minimum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", action="store_true")
    for name in ("setup-receipt", "wheelhouse", "library", "out"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--minimum-output-free-bytes", type=int, default=1024**3)
    args = parser.parse_args()
    if args.schema:
        print(encode(schema()).decode())
        return
    root = project_root().resolve()
    require(args.out and not args.out.exists(), "choose a new private operator config path")
    out = args.out.resolve()
    if out.is_relative_to(root):
        require(subprocess.run(["git", "check-ignore", "-q", "--", out], cwd=root, timeout=10).returncode == 0,
                "operator config inside the checkout must use an ignored path")
    value = build(root, setup_receipt=args.setup_receipt, wheelhouse=args.wheelhouse, library=args.library,
                  minimum=args.minimum_output_free_bytes)
    write_json(out, value)
    campaign.config(out)


if __name__ == "__main__":
    main()
