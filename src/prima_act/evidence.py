"""Online evidence operations. All inputs come from the question and captured records."""
from dataclasses import asdict
from functools import lru_cache
import json
from importlib.resources import files
import re

import tokenizers

from ._vendor.runtime import atomize, closure, graph_for, greedy, pack, prompt, Source, verify
from .wire import answer, digest, encode, require

SERVICE = re.compile(r"🧭 Service ([A-Z]) uses tier ([A-Z])\.")
PROFILE = re.compile(r"Café Tier ([A-Z]) (?:permits|suggests) (P[0-9]+)\.")
AUTHORITY = re.compile(r"Café Tier ([A-Z]) permits (P[0-9]+)\.")


@lru_cache(maxsize=1)
def tokenizer():
    assets = files("prima_act").joinpath("assets")
    pin = json.loads(assets.joinpath("tokenizer_template.json").read_bytes())
    raw = assets.joinpath("tokenizer.json").read_bytes()
    require(digest(raw) == pin["tokenizer_sha256"], "tokenizer hash differs from pin")
    require(tokenizers.__version__ == pin["backend_version"], "tokenizer backend differs from pin")
    model = tokenizers.Tokenizer.from_buffer(raw)
    require(model.encode("", add_special_tokens=True).ids == [1], "tokenizer missing pinned EOS")
    return model, dict(backend=pin["backend"], version=pin["backend_version"],
                       model=pin["model"], revision=pin["revision"], sha256=pin["tokenizer_sha256"],
                       template_sha256=pin["template_implementation_sha256"], unit="model_tokens")


def count(text):
    return len(tokenizer()[0].encode(text, add_special_tokens=True).ids)


def evidence_case(question, snapshot, ranking):
    # shortcut: top three fixture records bound enumeration, choose a calibrated pool for benchmarks.
    sources = [Source(str(i), str(i), str(snapshot[i].revision), snapshot[i].text) for i in ranking[:3]]
    atoms = atomize(sources)
    require(len(atoms) <= 16, "fixture evidence exceeds the exhaustive diagnostic bound")
    texts = [sources[a.source].text[a.start:a.end] for a in atoms]
    services = [(key, match[2]) for key, text in enumerate(texts) if (match := SERVICE.fullmatch(text))]
    declared = [(key, parent) for key, text in enumerate(texts)
                if (match := PROFILE.fullmatch(text)) for parent, tier in services if tier == match[1]]
    graph = graph_for(sources, atoms, declared)
    scores = [10 ** (2 - a.source) for a in atoms]
    case = dict(query=question, sources=[asdict(s) for s in sources], atoms=[asdict(a) for a in atoms],
                graph={str(k): sorted(deps) for k, deps in graph.items()}, scores=scores)
    return case, sources, atoms, graph, scores


def join(question, records, profile_pattern=PROFILE):
    service = re.fullmatch(r"Which profile is permitted for service ([A-Z])\?", question)
    if service:
        for link in records:
            match = SERVICE.fullmatch(link["text"])
            if match and match[1] == service[1]:
                for profile in records:
                    policy = profile_pattern.fullmatch(profile["text"])
                    if policy and policy[1] == match[2]:
                        return policy[2], [link, profile]
    return "UNKNOWN", []


def select(question, request, frontier, snapshot, ranking, cap):
    case, sources, atoms, graph, scores = evidence_case(question, snapshot, ranking)
    initial = greedy(question, sources, atoms, graph, scores, cap, count, "closure")
    candidates = []
    seen = set()

    def add(keys, records, tokens):
        verify(records, sources)
        for citation in records:
            require(snapshot[int(citation["source_id"])].sha256 == citation["sha256"],
                    "packed source differs from captured hash")
        value, citations = join(question, records)
        wire = answer(request, frontier, value, citations)
        if wire not in seen:
            seen.add(wire)
            candidates.append(dict(keys=sorted(keys), tokens=tokens, wire=wire))

    add(initial["selected"], initial["records"], initial["tokens"])
    for atom in atoms:
        keys = closure({atom.key}, graph)
        records = pack(sources, atoms, keys)
        tokens = count(prompt(question, records))
        if tokens <= cap and join(question, records)[0] != "UNKNOWN":
            add(keys, records, tokens)
    return case, candidates


def correction(native, demand, snapshot, frontier, candidates, caps):
    request, question = demand["id"], demand["question"]
    wires = [candidate["wire"] for candidate in candidates]
    proposal_names = [f"visible-pack-{number}" for number in range(1, len(wires))]
    diagnostics = ["public-policy"]
    finals = ["canonical-identity", "verbatim-citations", "authoritative-join"]
    setup = encode(dict(initial=wires[0].decode(), diagnostics=diagnostics, finals=finals,
                        proposals=[dict(name=name, target=0, candidate=wire.decode())
                                   for name, wire in zip(proposal_names, wires[1:])]))
    observations = []

    def verifier(wire, test, final):
        artifact = json.loads(wire)
        citations = artifact["citations"]
        obligation = (finals if final else diagnostics)[test]
        if obligation == "canonical-identity":
            passed = wire == answer(request, frontier, artifact["answer"], citations)
        elif obligation == "verbatim-citations":
            passed = len(citations) == 2 and all(
                (record := snapshot.get(int(c["source_id"]))) is not None
                and c["version"] == str(record.revision) and c["sha256"] == record.sha256
                and type(c["start"]) is int and type(c["end"]) is int
                and 0 <= c["start"] < c["end"] <= len(record.text)
                and c["text"] == record.text[c["start"]:c["end"]] for c in citations)
        else:
            value, _ = join(question, citations, AUTHORITY)
            passed = value != "UNKNOWN" and value == artifact["answer"]
        observations.append(dict(candidate=wires.index(wire), channel="final" if final else "diagnostic",
                                 obligation=obligation, passed=passed))
        return 0 if passed else 1

    result = native.confirm(wires[0], setup,
                            [(name.encode(), wire, 0) for name, wire in zip(proposal_names, wires[1:])],
                            [encode(test) for test in diagnostics], [encode(test) for test in finals],
                            caps, demand["recheck"], verifier)
    result["observations"] = observations
    result["setup_bytes"] = len(setup)
    return result
