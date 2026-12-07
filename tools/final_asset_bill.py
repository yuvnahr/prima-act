"""Inventory the pinned benchmark inputs from an authorized offline cache."""

import argparse
from pathlib import Path
import re
import subprocess

from prima_act.benchmarks.bootstrap_data import model_files
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.datasets import VERSIONQA, sources
from prima_act.benchmarks.provision import ALTERNATE_READER, MODELS, acquire_alternate
from prima_act.benchmarks.research import capture
from prima_act.benchmarks.versionqa_sources import TREE_SHA256, verify_saved
from prima_act.wire import digest, encode, read_json, require


RUN2_PIN = "f345c228d249ed91bb25fb1fac3e325eb23aa07b8100bb35a0fc3e082f31b5dd"
PUBLIC_RECOVERY = ["python", "-m", "prima_act.benchmarks.research", "All", "--public-only", "--data", "<dataset-root>"]
MODEL_RECOVERY = ["python", "-m", "prima_act.benchmarks", "models", "--root", "<dataset-root>/models", "--device"]
ARCHIVE_RECOVERY = ["python", "-m", "prima_act.benchmarks.research_archive", "--archive", "<authorized-archive>",
                    "--out", "<restricted-directory>", "--sha256"]
ASSETS = ("public release", "local model cache", "upstream source tree", "restricted archive", "Git build input")


def asset(location, revision, recovery, *, status="PASS", size=None, sha=None, license_name=None, **details):
    policies = {
        "public release": "Acquire the payload from the pinned upstream release.",
        "local model cache": "Acquire through the pinned model repositories and their terms.",
        "upstream source tree": "Recover the originals and license inventory from upstream.",
        "restricted archive": "Transfer through the authorized private channel.",
        "Git build input": "Recover from the recorded project revision.",
    }
    return dict(location_class=location, revision=revision, bytes=size, sha256=sha, status=status,
                license=license_name, redistribution=policies[location], recovery_argv=recovery, **details)


def inventory(project, data, release, *, run2=None, final=None):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
    items = {}
    for name, row in capture(data, None, online=False, seconds=0, storage_bytes=0).items():
        pin = row["pin"]
        items["datasets/" + name] = asset("public release", row.get("revision", pin["method"] + ":" + pin["value"]),
            PUBLIC_RECOVERY, status=row["hash_verified"] if row["present"] else "BLOCKED", size=row["bytes"],
            sha=row["sha256"], license_name=row["license"], release_pin=pin, source_url=row["url"])
    for folder, tree in TREE_SHA256.items():
        root = data / folder
        expected_revision = VERSIONQA[folder][1]
        recovery = ["python", "-m", "prima_act.benchmarks.versionqa_sources", "--domain", folder.split("-")[1],
                    "--data", "<dataset-root>", "--git-cache", "<upstream-clone>"]
        try:
            verification = verify_saved(folder, root)
            raw = (root / "original-coordinates.json").read_bytes()
            require(digest(raw) == verification["sha256"], "verified original map changed")
            pins = read_json(raw)["tree"]
            size = sum((root / "originals" / name).stat().st_size for name in pins)
            items[f"{folder}/originals"] = asset("upstream source tree", expected_revision, recovery,
                size=size, sha=tree, digest_scope="canonical pinned tree", coordinate_map_sha256=verification["sha256"],
                source_documents=verification["source_documents"], license_name=VERSIONQA[folder][2])
        except FileNotFoundError:
            items[f"{folder}/originals"] = asset("upstream source tree", expected_revision, recovery,
                status="BLOCKED", digest_scope="canonical pinned tree", sha=tree, license_name=VERSIONQA[folder][2])
    model_root = data / "models"
    for profile in ("cpu", "cuda", "cpu-alternate", "cuda-alternate"):
        device, _, alternate = profile.partition("-")
        name = f"models-{profile}.json"
        path = model_root / name
        if not path.is_file():
            if not alternate:
                items["models/" + name] = asset("local model cache", profile, MODEL_RECOVERY + [device], status="BLOCKED")
            continue
        if alternate:
            acquire_alternate(model_root, device, offline=True)
        else:
            model_files(model_root, device, True)
        raw = path.read_bytes()
        spec = read_json(raw)
        pin = digest(raw)
        recovery = MODEL_RECOVERY + [device] + (["--alternate"] if alternate else [])
        items["models/" + name] = asset("local model cache", pin, recovery, size=len(raw), sha=pin,
            profile=profile, model_revisions={key: row["revision"] for key, row in spec["models"].items()})
        for model in spec["models"].values():
            readme = model_root / model["directory"] / "README.md"
            header = readme.read_text(encoding="utf-8").split("---", 2) if "README.md" in model["files"] else []
            license_match = re.search(r"^license: ([a-zA-Z0-9_.-]+)\s*$", header[1], re.MULTILINE) if len(header) == 3 else None
            license_name = license_match.group(1) if license_match else None
            for filename, pin in sorted(model["files"].items()):
                name = f"models/{model['directory']}/{filename}"
                if name in items:
                    require(items[name]["sha256"] == pin, "model profiles disagree on a shared cache file")
                    items[name]["profiles"].append(profile)
                    continue
                path = data / name
                items[name] = asset("local model cache", model["revision"], recovery, size=path.stat().st_size,
                                    sha=pin, repository=model["repository"], profiles=[profile], license_name=license_name)
    for name in ("tools/requirements-windows-controller.txt", "tools/requirements-windows-worker.txt", "tools/model_worker.py"):
        path = project / name
        items[name] = asset("Git build input", revision, ["git", "restore", "--source", revision, "--", name],
                            size=path.stat().st_size, sha=file_hash(path))
    archived = read_json((release / "inventory.json").read_bytes())["private_archive"]
    for name, path, identifier, pin in (("Run 2 raw", run2, "20261204-031138-d31a4b79", RUN2_PIN),
            ("Final diagnostics raw", final, "20261205-150254-5a5139a5", archived["sha256"])):
        row = items[name] = asset("restricted archive", identifier, ARCHIVE_RECOVERY + [pin],
                                 sha=pin, status="BLOCKED" if path is None else "PASS")
        if path is not None:
            require(file_hash(path) == pin, "authorized raw archive differs from its commitment")
            row["bytes"] = path.stat().st_size
    report = dict(schema=1, kind="benchmark asset bill of materials", verification="offline",
        source_revision=revision, assets=items, storage=dict(download_bytes=0, temporary_download_peak_bytes=0,
            new_retained_download_bytes=0, verified_cache_bytes=cache_size(items),
            final_diagnostics_result_bytes=archived["raw_bytes"], final_diagnostics_archive_bytes=archived["archive_bytes"]))
    verify(report, release)
    return report


def cache_size(items):
    cache = {"public release", "local model cache", "upstream source tree"}
    return sum(row["bytes"] for row in items.values() if row["location_class"] in cache and row["status"] == "PASS")


def verify(report, release):
    require(type(report["schema"]) is int and report["schema"] == 1 and report["verification"] == "offline"
            and report["kind"] == "benchmark asset bill of materials" and re.fullmatch("[0-9a-f]{40}", report["source_revision"]),
            "invalid benchmark asset bill")
    items = report["assets"]
    for name, row in items.items():
        size, sha = row["bytes"], row["sha256"]
        require(row["location_class"] in ASSETS and row["status"] in {"PASS", "BLOCKED", "FAIL"}
                and (size is None or type(size) is int and size >= 0)
                and (sha is None or type(sha) is str and re.fullmatch("[0-9a-f]{64}", sha))
                and (row["status"] != "PASS" or size is not None and sha is not None)
                and row["revision"] and row["redistribution"] and isinstance(row["recovery_argv"], list)
                and all(type(part) is str and part for part in row["recovery_argv"]) and row["recovery_argv"],
                f"invalid asset commitment for {name}")
    public = {name.removeprefix("datasets/"): row for name, row in items.items() if row["location_class"] == "public release"}
    require(public.keys() == sources().keys(), "asset bill omits a pinned public file")
    for name, (url, method, pin, provenance) in sources().items():
        row = public[name]
        require(row["release_pin"] == {"method": method, "value": pin} and row["source_url"] == url
                and row["license"] == provenance["license"]
                and row["revision"] == provenance.get("revision", method + ":" + pin)
                and (method != "sha256" or row["status"] != "PASS" or row["sha256"] == pin),
                f"asset bill contradicts the public release pin for {name}")
    require(all(items[f"{folder}/originals"]["sha256"] == pin for folder, pin in TREE_SHA256.items()),
            "asset bill contradicts the original document trees")
    for profile in ("cpu", "cuda", "cpu-alternate", "cuda-alternate"):
        _, _, alternate = profile.partition("-")
        name = f"models/models-{profile}.json"
        if alternate and name not in items:
            continue
        row = items[name]
        roles = MODELS | ({"reader": ALTERNATE_READER} if alternate else {})
        if row["status"] == "PASS":
            require(row["profile"] == profile and row["revision"] == row["sha256"]
                    and row["model_revisions"] == {role: model[1] for role, model in roles.items()},
                    "asset bill contradicts the pinned model revisions")
            for role, (repository, revision) in roles.items():
                directory = role + "-alternate" if alternate and role == "reader" else role
                prefix = f"models/{directory}/"
                files = {key.removeprefix(prefix) for key, item in items.items() if key.startswith(prefix)
                         and item.get("repository") == repository and item["revision"] == revision and profile in item["profiles"]}
                require({"config.json", "tokenizer_config.json"} <= files and any(key.endswith(".safetensors") for key in files),
                        "asset bill omits a pinned worker input")
    plan = release / "execution-plan.json"
    if plan.is_file():
        frozen = read_json(plan.read_bytes())
        device = frozen["device"]
        model = items[f"models/models-{device}.json"]
        require(model["status"] != "PASS" or model["sha256"] == frozen["models_sha256"],
                "asset bill model differs from the final development execution")
    archived = read_json((release / "inventory.json").read_bytes())["private_archive"]
    require(items["Run 2 raw"]["sha256"] == RUN2_PIN and items["Final diagnostics raw"]["sha256"] == archived["sha256"]
            and (items["Final diagnostics raw"]["status"] != "PASS"
                 or items["Final diagnostics raw"]["bytes"] == archived["archive_bytes"]),
            "asset bill contradicts a restricted archive commitment")
    require(report["storage"] == dict(download_bytes=0, temporary_download_peak_bytes=0, new_retained_download_bytes=0,
            verified_cache_bytes=cache_size(items), final_diagnostics_result_bytes=archived["raw_bytes"],
            final_diagnostics_archive_bytes=archived["archive_bytes"]), "asset storage totals differ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "release", "out", "run2", "final"):
        parser.add_argument(f"--{name}", type=Path, required=name in {"data", "release", "out"})
    args = parser.parse_args()
    result = inventory(Path(__file__).resolve().parents[1], args.data, args.release,
                       run2=args.run2, final=args.final)
    write_json(args.out, result)
    print(f"Recorded {len(result['assets'])} assets, {result['storage']['verified_cache_bytes']} verified cache bytes")


if __name__ == "__main__":
    main()
