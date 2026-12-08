"""Recompute frozen historical simulations and the crossed precision smoke."""
import argparse
from pathlib import Path

from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.final_power import prospective_protocol
from prima_act.benchmarks.paired_precision import project
from prima_act.benchmarks.planning_family import prospective_family
from prima_act.wire import digest, encode, read_json, require


ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "benchmark-readiness/20261205-final-engineering"
FROZEN = ("full-decision-guarded-v3-smoke.json", "shared-family-simulation-guarded-v3.json")


def verify(out):
    out.mkdir(parents=True)
    verified = {}
    for name in FROZEN:
        protocol = ROOT / "configs" / name
        parameters = read_json(protocol.read_bytes())
        result = prospective_family(parameters) if parameters["schema"] == 3 else prospective_protocol(parameters)
        pin = digest(encode(result))
        require(pin == file_hash(RELEASE / name), "frozen simulation output differs: " + name)
        write_json(out / name, result)
        verified[name] = {"protocol_sha256": file_hash(protocol), "result_sha256": pin}
    protocol = ROOT / "configs/crossed-precision-smoke-v1.json"
    result = project(read_json(protocol.read_bytes()))
    write_json(out / "crossed-precision-smoke-v1.json", result)
    receipt = dict(schema=1, evidence_class="synthetic planning", historical=verified,
                   crossed=dict(protocol_sha256=file_hash(protocol), result_sha256=digest(encode(result))))
    write_json(out / "receipt.json", receipt)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    verify(parser.parse_args().out)
