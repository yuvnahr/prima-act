"""Deterministic synthetic cases shared by certificate tests and VM qualification."""
from base64 import b64encode
from collections import Counter
from math import sqrt
from struct import pack

from ..native import Native
from ..wire import digest, encode, require
from . import paired_study
from .authority import Authority
from .certificate import DIMENSIONS, configuration
from .data import citation, source
from .replay import Stream
from .serve import ARMS, LIMITS, Serving


RECORDS = [source(f"s{i:03}", "1", "Service profile is P1." if not i else f"Distractor {i}.", "2022-01-01")
           for i in range(103)]
DEMAND = dict(id="offer", question="What is the service profile?", arrival=0, deadline=90)
CAPS = dict(LIMITS, certificate_pairs=32)
FIXED = dict(ARMS["B"], retrieval="fixed32")


def blob(score):
    return b64encode(pack(f"<{DIMENSIONS}f", score, sqrt(1 - score * score), *([0] * (DIMENSIONS - 2)))).decode()


class Model:
    provenance = {"model": "deterministic test encoder"}

    def __init__(self, hook=lambda: None):
        self.compute = Counter()
        self.hook = hook

    def canonical_encode(self, *, question=None, texts=()):
        self.compute["canonical_encode_cpu_ns"] += 1
        values = [1] if question else []
        for text in texts:
            if text.startswith("Edit "):
                self.hook()
                values.append(float(text.split()[1]))
            elif text.startswith("Distractor "):
                values.append((200 - int(text.split()[1][:-1])) / 200)
            else:
                values.append(1)
        return [blob(score) for score in values]

    def rerank(self, question, texts):
        return [float(text == RECORDS[0]["text"]) for text in texts]

    def count(self, prompt):
        return len(prompt.split())

    def generate(self, prompt, max_new_tokens):
        return dict(text='{"answer":"P1","claims":["Service profile is P1."],"citations":["E1"]}',
                    input_tokens=self.count(prompt), output_tokens=10)

    def entailment(self, premise, claims):
        return [1.0] * len(claims)


def edit(i=0, *, score=-0.5, identity=None, arrival=0):
    return dict(id=f"edit-{i}", arrival=arrival,
                record=source(identity or f"new-{i}", str(i + 2), f"Edit {score} public passage.", "2023-01-01"))


def controlled(events, arm, caps=CAPS, *, engine=None, on_phase=None, stagger=False, deadline=90, authority=None):
    request = dict(DEMAND, deadline=deadline)
    rows = []
    counter = [0]
    stream = Stream(RECORDS, lambda: counter[0], authority=Authority(authority, RECORDS, events) if authority else None)
    engine = engine or Serving(Model(), Native())
    canonical = engine.canonical or engine.prepare_canonical(RECORDS, arm)
    rest = iter(events)

    def barrier(name, _request, n):
        if n == 1 and name == "during_encode":
            for event in next_batch():
                stream.edit(event)
        if n == 1 and stagger and name == "certificate_round_done":
            for event in next_batch():
                stream.edit(event)
        if on_phase:
            on_phase(name, n, stream, counter)

    def next_batch():
        if stagger:
            event = next(rest, None)
            return [event] if event else []
        return rest

    stream.offer(request)
    while stream.queue:
        stream.admit()
        stream.turn(stream.queue.popleft(), engine.attempt, arm, caps, barrier, rows.append, canonical)
    stream.admit()
    return (dict(rows=rows, history=stream.history, clock="simulated_ticks", certificate_configuration=configuration(arm, caps),
                certificate_arm=arm, certificate_caps=caps, canonical_evidence=canonical.evidence,
                certificate_entailment_threshold=0.5) | ({"authority_v1": authority} if authority else {})), [request]


def truth(_demand, latest, _eligible):
    return dict(aliases=["P2" if "new-0" in latest else "P1"], support_sets=[[citation(latest["s000"])]])


def crossed_fixture():
    class Reader(Model):
        def reader_ids(self, prompt):
            return list(range(self.count(prompt)))

        def generate(self, prompt, max_new_tokens, *, expected_ids=None):
            require(expected_ids is None or expected_ids == self.reader_ids(prompt), "synthetic reader tokens changed")
            return super().generate(prompt, max_new_tokens) | {"stop": "eos"}

    stream, family, offer = (digest(value.encode()) for value in ("private stream", "private family", "private offer"))
    demand = dict(DEMAND, id=offer, group=family, stratum="stable", deadline=750_000_000)
    public = dict(schema=2, purpose="paired-strict-estimation", schedule="open-loop", initial=RECORDS,
                  blocks=[dict(id=stream, source_families=[family], demands=[demand], events=[], seed=17,
                               window_ns=demand["deadline"], order=[*paired_study.CROSSED_ARMS, "fixed32-ranked-context"])])
    record = RECORDS[0]
    snapshot = digest(encode([[record["source_id"], record["revision"], record["sha256"]]]))
    gold = truth(demand, {record["source_id"]: record}, None) | {"provenance": "synthetic independent scoring fixture"}
    private = dict(schema=1, cases={offer: dict(demand_sha256=digest(encode([family, demand["question"]])),
                                               sources=[record["source_id"]], by_snapshot={snapshot: gold})})
    registration = dict(mode="estimation", status="frozen", model=Model.provenance, reader_output_cap=48,
                        min_alternate_reader_ns=0, independent_groups=1, caps=dict(CAPS, certificate_pairs=0),
                        ranked_context_control=True,
                        data={"public_sha256": digest(encode(public)), "truth_sha256": digest(encode(private))})
    return public, registration, private, Reader
