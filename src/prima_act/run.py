"""Write a self-contained evidence bundle; seal only after all writes succeed."""
from pathlib import Path

from .evidence import tokenizer
from .native import Native
from .request import RequestHandler, load_plan
from .wire import digest, encode, require


def run(config, out, library=None):
    initial, plan = load_plan(config)
    native = Native(library)
    _, token_pin = tokenizer()
    out = Path(out)
    out.mkdir(parents=True)
    files = {}

    def write(name, data):
        with (out / name).open("xb") as stream:
            stream.write(data)
        files[name] = digest(data)

    write("input.json", encode(config))
    for index, (name, demands, events, logits) in enumerate(plan):
        handler = RequestHandler(native, initial, demands, events, logits)
        results = native.schedule(demands, handler)
        terminals = []
        for reader, (demand, result, attempts) in enumerate(zip(demands, results, handler.attempts)):
            wire = result.pop("wire")
            terminal = result | dict(request=demand["id"], offered_at=demand["arrival"],
                                     deadline=demand["deadline"], used=handler.spent[reader])
            if result["served"]:
                require(attempts[-1]["result"] == "certified" and
                        attempts[-1]["artifact_sha256"] == digest(wire), "certified bytes differ from approval")
                name_on_disk = f"answer-{index}-{reader}.json"
                write(name_on_disk, wire)
                terminal.update(reason="certified", file=name_on_disk, sha256=digest(wire))
            else:
                require(not wire, "miss returned publication bytes")
                reason = "deadline" if result["checked_at"] >= demand["deadline"] else attempts[-1]["result"]
                terminal["reason"] = "retry_limit" if reason == "stale_frontier" else reason
            terminals.append(terminal)
        write(f"scenario-{index}.json",
              encode(dict(name=name, history=handler.history, attempts=handler.attempts, terminals=terminals)))
    manifest = dict(schema=2, status="complete", kind="deterministic_smoke_fixture", fixture=config["fixture"],
                    publication="release_fresh_strict", clock="simulated_fixture_ticks",
                    costs=dict(pairs="physical fixture scorer pairs", confirmation="simulated verifier work and wire bytes",
                               prompt="pinned tokenizer model tokens"), tokenizer=token_pin, files=files)
    with (out / "manifest.json").open("xb") as stream:
        stream.write(encode(manifest))
    return manifest
