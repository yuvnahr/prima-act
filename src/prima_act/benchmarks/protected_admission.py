"""Exercise protected production CLI admission with deliberately absent inputs."""
import argparse
from pathlib import Path
import subprocess
import sys

from ..wire import read_json, require
from .paired_inventory import durable_json
from .research_assurance import STAGE_REQUIREMENTS


CALIBRATION = "Protected calibration and confirmation"
TRANSFER = "Protected transfer production routes"
GATES = {
    CALIBRATION: {
        "calibration": ("calibrate", "--prepared"),
        "confirmation-freeze": ("freeze", "--prepared", "--pilot", "--calibration", "--race-gate",
                                "--study=admission-probe", "--approved-by=admission-probe"),
        "confirmation-primary": ("primary", "--prepared", "--registration"),
    },
    TRANSFER: {
        "HotpotQA": ("hotpot", "--dataset"),
        "MuSiQue": ("musique", "--dataset-root"),
        "SciFact": ("beir", "--dataset", "--name=scifact"),
        "NFCorpus": ("beir", "--dataset", "--name=nfcorpus"),
        "FiQA": ("beir", "--dataset", "--name=fiqa"),
        "VersionQA Software": ("versionqa", "--dataset", "--transfer-schedule", "--registration"),
        "VersionQA Legal": ("versionqa", "--dataset", "--transfer-schedule", "--registration", "--legal"),
        "LongMemEval": ("history", "--dataset", "--transfer-schedule", "--registration"),
        "B12": ("natural", "--public", "--truth", "--registration"),
    },
}


def cases(route, out):
    absent = str(out / "absent-input")
    for index, (name, (operation, *options)) in enumerate(GATES[route].items()):
        output = out / str(index)
        worker = () if operation == "freeze" else ("--worker-python", "--models", "--device=cuda")
        argv = [operation, "--out", str(output)]
        for option in (*options, *worker):
            argv.append(option)
            if "=" not in option and option != "--legal":
                argv.append(absent)
        denial = f"{operation} failed: {STAGE_REQUIREMENTS['approval to execute']}"
        yield name, argv, output, denial


def probe(route, out):
    out.mkdir(parents=True)
    observations = {}
    for name, argv, output, denial in cases(route, out):
        completed = subprocess.run([sys.executable, "-B", "-m", "prima_act.benchmarks", *argv],
                                   capture_output=True, text=True, timeout=15)
        require(completed.returncode == 1 and completed.stderr.strip() == denial and not completed.stdout
                and not output.exists(), f"{name} did not deny before creating measurement output: {completed.stderr.strip()}")
        observations[name] = dict(argv=argv, exit_code=1, denial=denial)
    durable_json(out / "receipt.json", dict(schema=1, route=route, checks=observations))


def verify(route, out, *, recorded_out=None):
    # Compare the original argv as data. Only inspect files in the restored directory.
    expected = {name: dict(argv=argv, exit_code=1, denial=denial)
                for name, argv, _, denial in cases(route, recorded_out or out)}
    path = out / "receipt.json"
    require(read_json(path.read_bytes()) == dict(schema=1, route=route, checks=expected)
            and set(out.iterdir()) == {path}, "protected admission receipt, output or case roster differs")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--route", choices=tuple(GATES), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    probe(args.route, args.out.resolve())


if __name__ == "__main__":
    main()
