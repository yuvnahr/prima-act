"""Private steward only. Inventory, acquire, derive, compile and publish reviewed releases."""
import argparse
from pathlib import Path
import subprocess
import sys

from ..wire import digest, encode, read_json, require
from . import datasets, split_campaign as split
from .input_split import CONTROL, authorize
from .input_store import ROOT, Store, capacity, pin, private, retry, save, sha, valid
from .prepare_inputs import invoke, qualification_config, release, validate
from .vm_checks import sample


def select(source):
    require(source.keys() == {"passages", "question"} and len(source["passages"]) >= 2,
            "supply a reviewed pool of previously exposed texts and one question")
    unique = sorted(set(source["passages"]), key=lambda s: digest(s.encode("utf-8")))
    require(len(unique) >= 2 and all(isinstance(s, str) and 0 < len(s.strip()) <= 512
                                    for s in [*unique, source["question"]]), "invalid exposed material")
    return dict(purpose="exposed-development", texts=unique[:2], question=source["question"])


def derive(recipe, work, data):
    from .bootstrap_data import RAW, development_pins, exposure
    from .data import normalize, prepare_wiki
    from .provision import acquire_alternate, acquire_models
    from .research_reservations import build
    from .versionqa_sources import coordinates, verify_saved

    steps = recipe.get("derive", [])
    for step in steps:
        print("Preparing", step, flush=True)
        if step == "wiki":
            registry = data / "exposure.json"
            require(valid(registry, recipe["exposure_sha256"]) and valid(data / RAW, datasets.sources()[RAW][2]),
                    "missing reviewed exposure or WikiFactDiff")
            out = data / "prepared/wikifactdiff"
            cohorts = exposure(registry)
            if not (out / "census.json").exists():
                prepare_wiki(data / RAW, out, datasets.WIKI_RELEASE, cohorts)
            census, _ = development_pins(out)
            normalized = {name: sorted({*rows, *(normalize(x) for x in rows)}) if rows is not None else None
                          for name, rows in cohorts.items()}
            require(census.get("exposure_registry_sha256") == digest(encode(normalized)),
                    "cached partitions use a different exposure registry, prepare a fresh work directory")
        elif step in datasets.VERSIONQA:
            folder = data / step
            target = folder / "original-coordinates.json"
            if not target.exists():
                save(target, coordinates(step, folder, work / "originals" / step, offline=False))
            verify_saved(step, folder)
        elif step == "reservations":
            build(data, work / "unapproved-reservations")
        elif step == "profile":
            subprocess.run([sys.executable, "-m", "prima_act.benchmarks.paired_registration", "profile",
                            "--device", "cuda", "--worker-python", recipe["worker_python"],
                            "--library", recipe["library"], "--models", data / "models/models-cuda.json",
                            "--out", work / "profile"], check=True)
        elif step in ("models", "alternate"):
            (acquire_models if step == "models" else acquire_alternate)(data / "models", "cuda")
        elif step in datasets.BEIR:
            subprocess.run([sys.executable, "-m", "prima_act.benchmarks.beir_index", step, "--data", data,
                            "--models", data / "models/models-cuda.json", "--device", "cuda", "--worker-python",
                            recipe["worker_python"], "--storage-bytes", str(recipe["index_bytes"]),
                            "--log", work / (step + ".log"), "--out", work / (step + ".json")], check=True)
        elif step == "bill":
            subprocess.run([sys.executable, ROOT / "tools/final_asset_bill.py", "--data", data, "--release",
                            ROOT / "benchmark-readiness/20261205-final-engineering", "--out", work / "bill.json"],
                           check=True)
        elif step == "compile":
            options = recipe["compile"]
            require(options.keys() <= {"SplitInputs", "TrustedDigest", "ObservationDigest", "Bundle",
                                       "PublicSchedule", "Registration"} and options["ObservationDigest"]
                    and options["TrustedDigest"], "supply independently pinned split sources")
            options = options | dict(ControllerPython=sys.executable)
            compiled = work / "compiled.json"
            report = invoke("A", options | dict(Mode="CompileSplit", Destination=str(compiled)))
            print("Missing evidence", report["missing"])
            plan = invoke("A", options | dict(Mode="BuildSplit", SplitInputs=str(compiled),
                          TrustedDigest=report["input_sha256"], Destination=str(work / "split.json")))
            print("Review split", plan["digest"], plan["gates"])
        else:
            raise ValueError("unknown preparation step")


def package(recipe, work, side, spec, revision, publish):
    scope = recipe["scope"]
    settings = spec["settings"]
    objects = {}
    files = {}
    if scope == "qualification" and side != "verifier":
        source = recipe["sample"]
        raw = private(source["path"]).read_bytes()
        require(digest(raw) == pin(source["sha256"]), "sample source changed")
        selected = select(read_json(raw))
        key = digest(encode(selected))
        require(key == pin(settings["sample_sha256"]), "sample differs from retained review")
        path = work / "exposed.json"
        if publish:
            save(path, selected)
            sample(dict(sample=str(path), sample_sha256=key))
        objects[key] = path
        files["exposed.json"] = dict(sha256=key, bytes=len(encode(selected)), license=source["license"],
                                      source=source["sha256"], version=source["version"])
    if scope == "benchmark":
        for name, row in spec["files"].items():
            path = private(row["path"])
            require(valid(path, row["sha256"]), "missing reviewed source")
            objects[row["sha256"]] = path
            files[name] = {k: row[k] for k in ("license", "source", "version", "sha256", "release")}
            files[name]["bytes"] = path.stat().st_size
            require(row["release"] == "runner-" + side, "unapproved release")
        require(CONTROL <= files.keys(), "missing control records")
        plan = split.load_plan(objects[files["split.json"]["sha256"]], recipe["split_digest"])
        require(settings["split_digest"] == plan["digest"] and recipe["allocation_sha256"] == files["allocation.json"]["sha256"]
                and files["profile.json"]["sha256"] == plan["profiles"][side]["profile_sha256"], "split pins differ")
        terms, _ = split.allocation(plan, objects[recipe["allocation_sha256"]], recipe["allocation_sha256"], side)
        operations = terms["operations"]
        if spec.get("custody_snapshot"):
            local = dict(binding=split.binding(plan, side), allocation_sha256=recipe["allocation_sha256"])
            ledger = split.Reservations(private(spec["custody_snapshot"]), local["binding"] |
                                        dict(allocation_sha256=recipe["allocation_sha256"]), spec["head_sha256"])
            operations = split.decision_scope(plan, ledger, operations)["operations"]
        authorize(plan, side, settings | dict(expires=recipe["expires"]), files, operations)
        if settings["action"]["Mode"] in ("Run", "Resume"):
            key = settings["action"]["WorkId"]
            require(split.config_digest(objects[files["operator.json"]["sha256"]]) == operations[key]["config_sha256"],
                    "operation config differs")
    manifest = dict(schema=1, scope=scope, side=side, revision=revision, expires=recipe["expires"],
                    settings=settings, files=files)
    validate(manifest, scope, side, revision)
    key = digest(encode(manifest))
    print(side, len(files), "files", sum(row["bytes"] for row in files.values()), "bytes, manifest", key)
    ref = dict(side=side, home=spec["home"], revision=revision, store=spec["store"], manifest_sha256=key)
    store = Store(spec["store"])
    if store.drive:
        export = private(work / "drive-export" / side / key)
        if export.exists():
            require(all(p.name in {*objects, key} and p.is_file() and not p.is_symlink()
                        for p in export.iterdir()), "unexpected files in Drive export")
        store = Store(str(export))
        print(side, "upload only the contents of", export, "to the reviewed Drive release folder")
    if scope == "benchmark":
        ref.update(split_digest=recipe["split_digest"], allocation_sha256=recipe["allocation_sha256"],
                   head_sha256=pin(spec["head_sha256"]))
    if publish:
        for obj, path in objects.items():
            require(sha(path) == obj, "source changed during review")
            store.put(obj, path)
        store.put(key, save(work / (key + ".json"), manifest))
        save(work / (side + "-" + key + ".json"), {scope: ref})
    return ref


def planned_configs(roles, references):
    """Compute both expected Plans at the steward before a fresh deployment."""
    plans = {}
    for side in ("A", "B"):
        spec, ref = roles[side], references[side]
        home = Path(ref["home"])
        folder = home / "packages" / ref["manifest_sha256"]
        library = spec["settings"].get("setup", {}).get("Library")
        if not library:
            compiler = pin(spec["compiler_sha256"])[:12].upper()
            library = home / "runs/bootstrap" / ("native-" + compiler) / "libprima_act_native.dll"
        record = dict(native_library=str(Path(library)),
                      worker=dict(executable=str(home / ".model-venv/Scripts/python.exe")),
                      inputs=dict(model=str(home / "data/models/models-cuda.json")))
        config = qualification_config(side, home, folder, spec["settings"], record)
        plans[side] = split.hash_json(config)
    return plans


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recipe", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    recipe = read_json(private(args.recipe).read_bytes())
    work = private(recipe["work"])
    data = work / "data"
    revision = release()
    require(recipe["revision"] == revision, "review current release")
    if args.apply:
        work.mkdir(parents=True, exist_ok=True)
    bill = read_json((ROOT / "benchmark-readiness/20261205-final-engineering/asset-bill-v1.json").read_bytes())
    for name in recipe.get("acquire", []):
        url, method, expected, provenance = datasets.sources()[name]
        path = private(data / name)
        item = bill["assets"]["datasets/" + name]
        require(item["release_pin"] == dict(method=method, value=expected), "asset bill needs review")
        print(name, provenance, "cached" if path.is_file() else "missing", item["bytes"], item["sha256"])
        if path.is_file():
            require(valid(path, item["sha256"], item["bytes"]), "cached release differs")
        elif args.apply:
            capacity(path, item["bytes"])
            retry(lambda: datasets.fetch(path, url, "sha256", item["sha256"], max_bytes=item["bytes"]))
        if path.exists():
            require(datasets.checksum(path, method) == expected, "upstream pin differs")
    for row in recipe.get("recover", []):
        target = private(row["destination"])
        if not valid(target, row["sha256"], row["bytes"]):
            print("Missing private input from", row["supplier"])
            if args.apply:
                Store(row["store"]).get(row["sha256"], target, row["sha256"], row["bytes"])
    if args.apply:
        derive(recipe, work, data)
    if "sample" in recipe:
        raw = private(recipe["sample"]["path"]).read_bytes()
        require(digest(raw) == pin(recipe["sample"]["sha256"]), "sample source differs")
        print("Retain after independent review", digest(encode(select(read_json(raw)))))
    roles = recipe.get("roles", {})
    require(roles.keys() <= ({"A", "B", "verifier"} if recipe.get("scope") == "qualification" else {"A", "B"})
            and len({s["store"] for s in roles.values()}) == len(roles), "use separate role stores")
    if recipe.get("scope") == "qualification" and roles:
        require(len({encode(s["settings"]["session"]) for s in roles.values()}) == 1, "session disagreement")
    for publish in ([False, True] if args.publish else [False]):
        refs = {side: package(recipe, work, side, spec, revision, publish) for side, spec in roles.items()}
        if recipe.get("plan_fresh_installations"):
            require(recipe["scope"] == "qualification", "fresh Plan pins are qualification only")
            plans = planned_configs(roles, refs)
            print("Review expected Plan pins", plans)
            if publish:
                for side, peer in (("A", "B"), ("B", "A")):
                    ref = refs[side] | dict(config_sha256=plans[side], peer_config_sha256=plans[peer])
                    save(work / (side + "-bound-" + split.hash_json(ref) + ".json"), dict(qualification=ref))


if __name__ == "__main__":
    main()
