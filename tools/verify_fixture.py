"""Build a clean Windows Git export and retain B00/B01 verification receipts."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import disk_usage, which
import subprocess
import sys
from tempfile import gettempdir
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
BASELINE = "b5ec46dc6809afebf80146a57592350099a1f377"
FIXTURES = {"smoke": ("expected", 3, 8), "probe68": ("expected-probe68", 1, 5)}
MANIFEST_HASH = {
    "smoke": "624896aaa818de5357a5e6c05b9c20412d757c93d0b02c831ead04b0bdfd14df",
    "probe68": "aaaa4d6b863d7a9368d5047a0ee0f3225018edef0db702802067f6159fc28b52",
}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def independent_score(bundle, gold):
    """Join the offered input and owned files without importing prima_act."""
    config = json.loads((bundle / "input.json").read_bytes())
    labels = {(r["scenario"], r["request"], r["frontier"]): r for r in gold["labels"]}
    results = []
    for index, scenario in enumerate(config["scenarios"]):
        data = json.loads((bundle / f"scenario-{index}.json").read_bytes())
        edits = [event["record"] for event in scenario.get("events", [])]
        for offer, terminal, attempts in zip(scenario["demands"], data["terminals"], data["attempts"], strict=True):
            check(offer["id"] == terminal["request"], "offer and terminal differ")
            row = dict(scenario=scenario["name"], request=offer["id"], success=False)
            results.append(row)
            if not terminal["served"]:
                continue
            payload = (bundle / terminal["file"]).read_bytes()
            artifact = json.loads(payload)
            frontier = artifact["frontier"]
            last = attempts[-1]
            label = labels[scenario["name"], offer["id"], frontier]
            snapshot = {str(record["id"]): record for record in config["records"]}
            applied = [event for event in data["history"] if event["kind"] == "applied"]
            for event in applied[:frontier]:
                edit = edits[event["event"] - 1]
                snapshot[str(edit["id"])] = edit
            missing = {tuple(span[key] for key in ("source_id", "version", "start", "end"))
                       for span in label["required"]}
            for span in artifact["citations"]:
                source = snapshot[span["source_id"]]
                start, end = span["start"], span["end"]
                check(span["version"] == str(source["revision"]) and span["sha256"] == source["sha256"]
                      and 0 <= start < end <= len(source["text"]) and source["text"][start:end] == span["text"],
                      "published source coordinates differ from the captured revision")
                missing.discard((span["source_id"], span["version"], start, end))
            row["success"] = (sha256(payload).hexdigest() == terminal["sha256"]
                              and artifact["request"] == offer["id"]
                              and frontier == terminal["frontier"] == last["snapshot"]
                              == last["accepted"] == last["applied"]
                              and terminal["checked_at"] < offer["deadline"]
                              and artifact["answer"] == label["answer"] and not missing)
    return results


def fixture_storage(out, revision, wheelhouse):
    # Both exports retain the ZIP and its uncompressed files. The stage installs
    # the wheels into a new venv and pip may unpack another copy in TEMP.
    tree_bytes = 0
    for ref in (revision, BASELINE):
        listing = subprocess.check_output(["git", "ls-tree", "-rlz", ref], cwd=ROOT)
        tree_bytes += sum(int(fields[3]) for item in listing.split(b"\0") if item
                          for fields in [item.split(b"\t", 1)[0].split()] if fields[1] == b"blob")
    unpacked = 0
    if wheelhouse:
        for path in wheelhouse.glob("*.whl"):
            with ZipFile(path) as wheel:
                unpacked += sum(member.file_size for member in wheel.infolist())
    # Use the controller's actual installed environment as an additional floor
    # for build tools, Python bytecode and wheel variants absent from the wheelhouse.
    installed = sum(path.stat().st_size for path in Path(sys.prefix).rglob("*") if path.is_file())
    destination = next(path for path in out.parents if path.is_dir())
    temporary = Path(gettempdir())
    output_peak = 2 * tree_bytes + max(unpacked, installed)
    temporary_peak = max(unpacked, installed)
    if destination.stat().st_dev == temporary.stat().st_dev:
        output_peak += temporary_peak
        temporary_peak = 0
    for path, needed in ((destination, output_peak), (temporary, temporary_peak)):
        free = disk_usage(path).free
        check(free >= needed, f"fixture export or package staging needs {needed - free} additional free bytes")


def verify(out, revision="HEAD", wheelhouse=None):
    out = out.resolve()
    fixture_storage(out, revision, wheelhouse)
    out.mkdir(parents=True)
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env["PYTHONNOUSERSITE"] = "1"
    env["PRIMA_SOURCE_ROOT"] = str(out / "absent-upstream")
    commands = []

    def run(name, *args, cwd=ROOT, environment=None):
        child_env = env if environment is None else environment
        command = list(map(str, args))
        print(name, flush=True)
        receipt = dict(name=name, argv=command, cwd=str(cwd))
        commands.append(receipt)
        try:
            executable = which(command[0], path=child_env["PATH"])
            check(executable is not None, f"executable not found: {command[0]}")
            result = subprocess.run(command, executable=executable, cwd=cwd, env=child_env, capture_output=True)
            receipt["exit_code"] = result.returncode
            (out / f"{name}.stdout").write_bytes(result.stdout)
            (out / f"{name}.stderr").write_bytes(result.stderr)
            result.check_returncode()
            return result.stdout
        finally:
            (out / "commands.json").write_text(json.dumps(commands, indent=2), encoding="utf-8")

    def export(name, ref):
        destination = out / name
        archive = out / f"{name}.zip"
        run(f"export-{name}", "git", "archive", "--format=zip", f"--output={archive}", ref)
        with ZipFile(archive) as source:
            source.extractall(destination)
        return destination

    def build(name, source, *, tests):
        build_dir = out / f"build-{name}"
        run(f"configure-{name}", "cmake", "-S", "native", "-B", build_dir, "-G", "Ninja",
            "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_CXX_COMPILER=g++", f"-DPython3_EXECUTABLE={python}",
            f"-DBUILD_TESTING={'ON' if tests else 'OFF'}", cwd=source)
        run(f"build-{name}", "cmake", "--build", build_dir, cwd=source)
        return build_dir

    (out / "b00").mkdir()
    (out / "b01").mkdir()
    commit = run("revision", "git", "rev-parse", "--verify", f"{revision}^{{commit}}").decode().strip()
    run("worktree-status", "git", "status", "--short")
    source = export("candidate", commit)
    env["PRIMA_PROJECT_ROOT"] = str(source)
    check(subprocess.run(["git", "cat-file", "-e", f"{BASELINE}^{{commit}}"], cwd=ROOT).returncode == 0,
          f"historical fixture baseline {BASELINE} is missing; fetch full main history or import an authorized Git bundle")
    baseline = export("baseline", BASELINE)
    run("create-venv", sys.executable, "-m", "venv", out / "venv")
    python = out / "venv" / "Scripts" / "python.exe"
    env["PATH"] = str(python.parent) + os.pathsep + env["PATH"]
    pip_options = ["--no-index", "--find-links", wheelhouse.resolve()] if wheelhouse else []
    run("interpreter", python, "-VV")
    pip = (python, "-I", "-m", "pip", "--isolated", "--no-cache-dir", "--disable-pip-version-check", "install")
    # Disposable export. Compile imported modules on demand instead of the entire wheelhouse.
    run("install-lock", *pip, *pip_options, "--no-compile", "--only-binary=:all:", "-r", "requirements-dev.txt", cwd=source)
    run("install-package", *pip, *pip_options, "--no-build-isolation", ".[test,report]", cwd=source)
    run("dependency-check", python, "-m", "pip", "check")
    run("installed-dependencies", python, "-m", "pip", "freeze")
    run("installed-project", python, "-I", "-c",
        "import sys, prima_act; from pathlib import Path; from prima_act.project import project_root; "
        "assert Path(prima_act.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()); print(project_root())", cwd=out)
    for command in ("g++", "cmake", "ninja"):
        run(f"version-{command}", command, "--version")
    current_build = build("candidate", source, tests=True)
    old_build = build("baseline", baseline, tests=False)
    env["PRIMA_NATIVE_LIBRARY"] = str(current_build / "libprima_act_native.dll")
    run("native-interface", python, "-I", "-m", "prima_act.benchmarks.local_preflight", cwd=source)
    run("ctest", "ctest", "--test-dir", current_build, "-C", "Release", "--output-on-failure")
    # The outer job still owns pytest; its fixtures exercise their own clocks and deadlines.
    test_env = env.copy()
    test_env.pop("PRIMA_CAMPAIGN_PARENT_STOP_NS", None)
    run("pytest", python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests", cwd=source, environment=test_env)
    run("cli-help", python, "-m", "prima_act", "--help", cwd=source)
    run("source-provenance", python, "tools/check_sources.py", cwd=source)
    for name in FIXTURES:
        env["PRIMA_NATIVE_LIBRARY"] = str(current_build / "libprima_act_native.dll")
        bundle = out / "b00" / name
        old_bundle = out / "b00" / f"baseline-{name}"
        run(f"run-{name}", python, "-m", "prima_act", "run", "--config", f"configs/{name}.json",
            "--out", bundle, cwd=source)
        env["PYTHONPATH"] = str(baseline / "src")
        env["PRIMA_NATIVE_LIBRARY"] = str(old_build / "libprima_act_native.dll")
        run(f"baseline-run-{name}", python, "-m", "prima_act", "run", "--config", f"configs/{name}.json",
            "--out", old_bundle, cwd=baseline)
        env.pop("PYTHONPATH")
        current = {file.name: file.read_bytes() for file in bundle.iterdir()}
        previous = {file.name: file.read_bytes() for file in old_bundle.iterdir()}
        check(sha256(previous["manifest.json"]).hexdigest() == MANIFEST_HASH[name], f"baseline {name} manifest changed")
        check(current == previous, f"{name} differs from the reviewed baseline bytes")
    env["PRIMA_NATIVE_LIBRARY"] = str(out / "missing-native.dll")
    for folder in (current_build, old_build):
        library = folder / "libprima_act_native.dll"
        library.rename(library.with_suffix(".disabled"))
    env["PYTHONPATH"] = str(baseline / "src")
    old_report = run("baseline-omission", python, "-m", "prima_act", "diagnose", "--run", out / "b00/baseline-smoke",
                     "--annotations", "configs/expected.json", cwd=baseline)
    env.pop("PYTHONPATH")
    (out / "b01/baseline-diagnose.json").write_bytes(old_report)
    old_omission = next(row for row in json.loads(old_report) if row["request"] == "omission")
    check(old_omission["required_atoms"] == 1 and old_omission["closed_complete"], "baseline omission defect missing")
    sums = {}
    for name, (gold_name, numerator, denominator) in FIXTURES.items():
        bundle = out / "b00" / name
        truth = source / "configs" / f"{gold_name}.json"
        args = ("--run", bundle, "--annotations", truth)
        run(f"audit-{name}", python, "-m", "prima_act", "audit", "--run", bundle, cwd=source)
        report = run(f"diagnose-{name}", python, "-m", "prima_act", "diagnose", *args, cwd=source)
        score = run(f"summary-{name}", python, "-m", "prima_act", "summary", *args, cwd=source)
        rows = independent_score(bundle, json.loads(truth.read_bytes()))
        result = json.loads(score)
        check((result["numerator"], result["denominator"]) == (numerator, denominator)
              and rows == [{key: row[key] for key in ("scenario", "request", "success")} for row in result["demands"]],
              f"{name} independent scoring disagrees")
        if name == "smoke":
            omission = next(row for row in json.loads(report) if row["request"] == "omission")
            check((omission["required_spans"], omission["required_coordinates"], omission["pool_required_spans"],
                   omission["pool_required_coordinates"], omission["closed_complete"])
                  == (2, 47, 1, 24, False), "gold omission denominator is incorrect")
            altered = json.loads(truth.read_bytes())
            next(row for row in altered["labels"] if row["request"] == "stable")["answer"] = "P2"
            changed_truth = out / "b01/changed-gold.json"
            changed_truth.write_text(json.dumps(altered), encoding="utf-8")
            changed = json.loads(run("summary-changed-gold", python, "-m", "prima_act", "summary", "--run", bundle,
                                     "--annotations", changed_truth, cwd=source))
            check((changed["numerator"], changed["denominator"], changed["published"]) == (2, 8, 3),
                  "gold-only change did not lower scored success")
        (out / "b01" / f"{name}-diagnose.json").write_bytes(report)
        (out / "b01" / f"{name}-summary.json").write_bytes(score)
        (out / "b01" / f"{name}-independent.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        sums[name] = dict(numerator=numerator, denominator=denominator, manifest_sha256=MANIFEST_HASH[name])
    receipt = dict(revision=commit, baseline=BASELINE, fixtures=sums,
                   lock_sha256=sha256((source / "requirements-dev.txt").read_bytes()).hexdigest())
    (out / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--wheelhouse", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.out, args.revision, args.wheelhouse), indent=2))


if __name__ == "__main__":
    main()
