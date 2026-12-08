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
SHARED = FROZEN[1]


def qualification_protocol(parameters):
    planned = parameters["design"]["planned_blocks"]
    return parameters | dict(
        design=parameters["design"] | dict(trials=3, bootstrap_draws=160, planned_blocks=12,
                                           minimum_independent_blocks=12),
        scenarios=[row | {"available_blocks": round(12 * row["available_blocks"] / planned)}
                   for row in parameters["scenarios"]])


def verify(out, *, qualification=False):
    out.mkdir(parents=True)
    verified = {}
    for name in FROZEN:
        protocol = ROOT / "configs" / name
        parameters = read_json(protocol.read_bytes())
        protocol_pin = digest(encode(parameters)) if qualification else file_hash(protocol)
        sampled = qualification and name == SHARED
        if sampled:
            parameters = qualification_protocol(parameters)
        result = prospective_family(parameters) if parameters["schema"] == 3 else prospective_protocol(parameters)
        pin = digest(encode(result))
        if not sampled:
            require(pin == file_hash(RELEASE / name), "frozen simulation output differs: " + name)
        write_json(out / name, result)
        verified[name] = {"protocol_sha256": protocol_pin, "result_sha256": pin}
        if sampled:
            verified[name]["executed_protocol_sha256"] = digest(encode(parameters))
    protocol = ROOT / "configs/crossed-precision-smoke-v1.json"
    parameters = read_json(protocol.read_bytes())
    result = project(parameters)
    write_json(out / "crossed-precision-smoke-v1.json", result)
    protocol_pin = digest(encode(parameters)) if qualification else file_hash(protocol)
    receipt = dict(schema=1, evidence_class="synthetic planning", historical=verified,
                   crossed=dict(protocol_sha256=protocol_pin, result_sha256=digest(encode(result))))
    if qualification:
        receipt["scope"] = "sampled shared-family protocol"
    write_json(out / "receipt.json", receipt)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--qualification", action="store_true", help="exercise all shared-family scenarios at sampled size")
    args = parser.parse_args()
    verify(args.out, qualification=args.qualification)
