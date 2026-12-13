"""Generate a private qualification config from verified local Windows inputs."""
import argparse
from json import dumps
from os import fspath
from pathlib import Path
import subprocess
import sys

from prima_act.benchmarks import approved_campaign, campaign, reviewed_qualification
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.local_preflight import native_probe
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
                              beir_wire_corpora=sweep["properties"]["corpora"],
                              timing_history=path,
                              resource_profile=dict(type="object", additionalProperties=False, required=["path", "sha256"],
                                                    properties={"path": path, "sha256": sha}),
                              provider_stop_utc={"type": "string", "format": "date-time"},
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
    native_probe(library.resolve(), root)
    return dict(schema=1, wheelhouse=str(wheelhouse.resolve()), native_library=str(library.resolve()),
                minimum_output_free_bytes=minimum)


def qualification_series(root, source, out, *, budget=campaign.FIVE_HOURS):
    """Prepare the first qualification and every disjoint budget follow-up."""
    require(not out.exists(), "choose a new private series directory")
    identity = campaign.merge_identity(root)
    require(identity is not None, "qualification series needs a clean Windows checkout")
    paths = {key: value for key, value in campaign.config(source).items() if key not in {"paired", "final_operations"}}
    first = campaign.qualification_plan(root, out / "runs/01-five-hour", paths, budget)
    require(first["launch_readiness"] != "BLOCKED", "series output volume lacks qualification disk headroom")
    prepared = [(first, paths, [], "01-five-hour")]
    for group in first["overflow_followups"] + first["variant_followups"]:
        name = f"{len(prepared) + 1:02d}-followup"
        routes = group["routes"]
        options = paths.copy()
        for key, value in group.get("operator_overrides", {}).items():
            options[key] = options[key] | value if isinstance(value, dict) else value
        plan = campaign.qualification_plan(root, out / "runs" / name, options, group["budget_seconds"], routes)
        require(set(plan["execution_order"]) == set(routes) and plan["launch_readiness"] != "BLOCKED",
                f"follow-up no longer fits or lacks prerequisites: {', '.join(routes)}")
        prepared.append((plan, options, routes, name))

    out.mkdir(parents=True)
    sessions = []
    for plan, options, routes, name in prepared:
        cfg = out / f"{name}.local.json"
        serialized = dict(schema=1) | options
        if binding := options.get("resource_profile"):
            serialized["resource_profile"] = dict(path=binding[0], sha256=binding[1])
        with cfg.open("x", encoding="utf-8") as stream:
            stream.write(dumps(serialized, default=fspath, ensure_ascii=False, allow_nan=False))
        require(campaign.config(cfg) == options, "relocated qualification inputs changed")
        preview = out / f"{name}-preview.json"
        write_json(preview, plan)
        sessions.append(dict(run_path=str(out / "runs" / name), config=str(cfg), config_sha256=file_hash(cfg),
                             preview=str(preview), preview_sha256=file_hash(preview), routes=routes,
                             budget_seconds=plan["budget_seconds"], expected_routes=plan["execution_order"]))
    planned = {route for session in sessions for route in session["expected_routes"]}
    unavailable = [dict(route=row["route"], status=row["status"], reason=row.get("reason"),
                        blocked_variants=row.get("blocked_variants", []))
                   for row in first["rows"] if row["route"] not in planned or row.get("blocked_variants")]
    result = dict(schema=1, source_and_platform=identity, roster_sha256=first["roster_sha256"],
                  sessions=sessions, unavailable=unavailable)
    write_json(out / "series.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", action="store_true")
    parser.add_argument("--qualification-series", type=Path, metavar="CONFIG",
                        help="prepare a five-hour plan and all budget follow-ups without running them")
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
    if args.qualification_series:
        require(not (args.setup_receipt or args.wheelhouse or args.library), "provide one source for the operator inputs")
        print(encode(qualification_series(root, args.qualification_series, out)).decode())
        return
    value = build(root, setup_receipt=args.setup_receipt, wheelhouse=args.wheelhouse, library=args.library,
                  minimum=args.minimum_output_free_bytes)
    write_json(out, value)
    campaign.config(out)


if __name__ == "__main__":
    main()
