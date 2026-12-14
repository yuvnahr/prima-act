from base64 import b64encode
from collections import Counter, deque
from copy import deepcopy
from itertools import product
from math import sqrt
from random import Random
from struct import pack
from threading import Event, Thread

import pytest

from prima_act._vendor.runtime import Source, pack as pack_citations, prompt
from prima_act.benchmarks import cells, paired_study
from prima_act.benchmarks.authority import Authority
from prima_act.benchmarks.certificate import DIMENSIONS, PROFILE, configuration, with_certificate
from prima_act.benchmarks.data import citation, source
from prima_act.benchmarks.packing import RANKED_CONTEXT, candidates as packing_candidates, select as select_evidence
from prima_act.benchmarks.replay import Stream
from prima_act.benchmarks.scoring import score_trace
from prima_act.benchmarks.serve import ARMS, LIMITS, Serving
from prima_act.benchmarks.serving_v2 import ALTERNATE
from prima_act.benchmarks.trace_audit import audit_trace
from prima_act.native import Native
from prima_act.prefix_replay import stage_features, stage_probability
from prima_act.wire import digest, encode, read_json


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
            assert expected_ids is None or expected_ids == self.reader_ids(prompt)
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


def test_crossed_study_executes_and_audits_all_registered_arms(tmp_path):
    public, registration, private, Reader = crossed_fixture()
    truth_path = tmp_path / "truth.json"
    truth_path.write_bytes(encode(private))
    grid = paired_study.study_grid(public, registration)
    cells.seal(tmp_path, "grid.json", grid)
    sessions = tmp_path / "executions"
    sessions.mkdir()
    session = "a" * 32
    cells.seal(sessions, f"{session}.json", dict(session=session, grid_sha256=digest(encode(grid))))
    result = paired_study.run_study(public, registration, tmp_path, Serving(Reader(), Native()), session)
    assert result["cells"] == 9
    report = paired_study.audit_study(public, registration, truth_path, tmp_path)
    assert report["analysis"] == "cluster-estimation-v3" and report["audited_cells"] == report["offered_cells"] == 9
    assert report["depth_by_reuse"]["bounds"] == [0, 0]
    assert all(row["ties"] == 1 and row["outcomes"]["candidate"]["strict"] == 1 for row in report["estimates"])
    assert {row["candidate"] for row in report["estimates"] if row["reference"] == "ranked-context"} == {"restart", "independent"}
    assert report["execution"]["status"] == "historical-content-only"
    assert not (tmp_path / "report.json").exists()


def test_crossed_anchored_windows_watchdog_restarts_interrupted_arm_eight(tmp_path, monkeypatch):
    import ctypes
    import os
    from pathlib import Path
    from shutil import copytree
    import sys
    from time import perf_counter_ns

    from prima_act.benchmarks.data import file_hash
    from prima_act.benchmarks.paired_design import INTERACTION, NINE_ARMS, contrast_registration, orders
    from prima_act.benchmarks.paired_exhibits import projection
    from prima_act.benchmarks.quick_process import run_owned

    if os.name != "nt":
        pytest.skip("paired measured watchdog requires Windows Job Objects")
    public, registration, private, _ = crossed_fixture()
    block = public["blocks"][0]
    block["order"] = next(orders([block], 17))[1]
    registration["data"]["public_sha256"] = digest(encode(public))
    registration.update(design_schema=1, public_schedule_schema=2, arms=list(NINE_ARMS), estimand="STRICT-REUSE-DELIVERY-v1",
                        superiority_margin=None, contrasts=contrast_registration(), interaction=[list(term) for term in INTERACTION],
                        analysis_seed=29, analysis_draws=10, mixture={"stable": 1}, seed=17, reference_offers_per_second=1,
                        deadline_ns=750_000_000, deadline_multiples=[1], load_multiples=[1], repeat_count=1,
                        block_factors={block["id"]: dict(load_multiple=1, deadline_multiple=1, repeat=0)},
                        execution=dict(wall_seconds=70, minimum_output_free_bytes=1))
    out, anchor = tmp_path / "run é", tmp_path / "independent witness"
    public_path, registration_path, truth_path = (tmp_path / name for name in ("public.json", "registration.json", "truth.json"))
    for path, data in ((public_path, public), (registration_path, registration), (truth_path, private)):
        path.write_bytes(encode(data))
    approval = "a" * 64
    initial = paired_study.initialize_execution(public, registration, out, approval, anchor)["head_sha256"]
    tick = ctypes.WinDLL("kernel32").GetTickCount64
    tick.restype = ctypes.c_uint64
    entered = perf_counter_ns() - 2_000_000_000
    boot_tick = (tick() - 2000) & 0xFFFFFFFF
    with pytest.raises(ValueError, match="no paired work time remains"):
        paired_study.supervise_study(public, registration, out, 2, approval, [], anchor=anchor, trusted_head=initial,
                                     campaign_clock=(entered, boot_tick))
    test_folder = str(Path(__file__).resolve().parent)
    script = f"""import sys
from pathlib import Path
from time import sleep
sys.path.insert(0, {test_folder!r})
from test_certificate import crossed_fixture, Serving, Native, paired_study
from prima_act.benchmarks.campaign import main
from prima_act.wire import read_json
public, registration, out, anchor = map(Path, sys.argv[1:5])
public, registration = read_json(public.read_bytes()), read_json(registration.read_bytes())
session, head, approval, stop = sys.argv[5:]
paired_study.verify_execution(public, registration, out, approval, anchor, head, active_session=session)
original = paired_study.materialize_cell
def cell(path, spec, *args, **kwargs):
    if spec['storage'][1] == '7' and stop == 'yes':
        assert main(['stop', '--profile', 'final-campaign-v1', '--phase', 'D', '--run-path', str(out)]) == 0
        sleep(60)
    return original(path, spec, *args, **kwargs)
paired_study.materialize_cell = cell
paired_study.run_study(public, registration, out, Serving(crossed_fixture()[3](), Native()), session)
"""
    modes = iter(("yes", "no"))
    deadlines = []

    def launch(_argv, deadline, log, **kwargs):
        deadlines.append(deadline)
        active, = (row for row in (read_json(p.read_bytes()) for p in (out / "executions").glob("*.json"))
                   if "exit_code" not in row)
        head = file_hash(sorted(anchor.glob("*.json"))[-1])
        return run_owned([sys.executable, "-c", script, public_path, registration_path, out, anchor,
                          active["session"], head, approval, next(modes)], deadline, log, **kwargs)

    monkeypatch.setattr(paired_study, "run_owned", launch)
    with pytest.raises(SystemExit) as stopped:
        paired_study.supervise_study(public, registration, out, 25, approval, [], anchor=anchor, trusted_head=initial)
    assert stopped.value.code == 124
    first_head = file_hash(sorted(anchor.glob("*.json"))[-1])
    partial = paired_study.verify_execution(public, registration, out, approval, anchor, first_head)
    assert partial["status"] == "interrupted" and partial["audited_cells"] == 0 and partial["sessions"] == 1
    first_session, = (out / "b/000000").iterdir()
    assert len(list(first_session.glob("*/sealed.json"))) == 7
    marker = f"stop.{first_session.name}.request"
    assert (out / marker).is_file()
    out = copytree(out, tmp_path / "restored run Ω")
    anchor = copytree(anchor, tmp_path / "restored witness")
    entered = perf_counter_ns() - 2_000_000_000
    boot_tick = (tick() - 2000) & 0xFFFFFFFF
    result = paired_study.supervise_study(public, registration, out, 25, approval, [], anchor=anchor, trusted_head=first_head,
                                         campaign_clock=(entered, boot_tick), startup_ns=0)
    assert deadlines[-1] == entered + 22_500_000_000
    terminal, = (read_json(path.read_bytes()) for path in (out / "executions").glob("*.json") if path.stem != first_session.name)
    assert terminal["elapsed_ns"] >= 2_000_000_000
    assert (out / marker).is_file()
    with pytest.raises(ValueError, match="one active execution"):
        paired_study.request_study_stop(out)
    options = dict(approval=approval, anchor=anchor, trusted_head=result["head_sha256"])
    marker = out / "measurement.json"
    raw = marker.read_bytes()
    marker.unlink()
    with pytest.raises(ValueError, match="execution inventory changed"):
        paired_study.audit_study(public, registration, truth_path, out, **options)
    marker.write_bytes(raw)
    report = paired_study.audit_study(public, registration, truth_path, out, **options)
    assert report["execution"]["status"] == "complete" and report["execution"]["sessions"] == 2
    assert report["audited_cells"] == 9 and len(report["estimates"]) == 13 and report["depth_by_reuse"]["bounds"] == [0, 0]
    compact = projection(report, read_json((out / "offers.json").read_bytes()))
    assert all(arm["scheduled"] == arm["audited"] == 1 and arm["terminal_ns_p99"] >= arm["queue_ns_p99"]
               for arm in compact["arms"])
    options["trusted_head"] = report["execution"]["head_sha256"]
    assert paired_study.audit_study(public, registration, truth_path, out, **options) == report
    receipt = out / "executions" / (first_session.name + ".json")
    receipt.unlink()
    with pytest.raises(ValueError, match="execution inventory changed"):
        paired_study.audit_study(public, registration, truth_path, out, **options)


def test_ranked_context_skips_large_passages_and_cites_the_exact_fitting_version():
    sources = [Source("S0", "large", "2", "Very long. " * 100), Source("S1", "small", "3", "Café 3 🧭.")]
    atoms, graph = packing_candidates(sources, method=RANKED_CONTEXT)
    count = lambda text: len(text.encode("utf-8"))
    budget = count(prompt("What is current?", pack_citations(sources, atoms, [1])))
    result = select_evidence("What is current?", sources, atoms, graph, [0, 0], budget, count, RANKED_CONTEXT)
    assert result["selected"] == [1] and result["tokens"] == budget and result["count_calls"] == 3
    record, = result["records"]
    assert (record["source_id"], record["version"], record["start"], record["end"], record["text"]) == (
        "small", "3", 0, len(sources[1].text), sources[1].text)
    overflow = select_evidence("What is current?", sources, atoms, graph, [0, 0], 0, count, RANKED_CONTEXT)
    assert overflow["status"] == "base_prompt_overflow" and overflow["records"] == []


def audit(trace, demands, events, arm, caps=CAPS):
    return audit_trace(trace, demands, events, arm, caps, records=RECORDS)


@pytest.mark.parametrize("first,mode,calls,decision", [
    ("ok", "lazy", 1, "first_approved"),
    ("bad json", "one", 1, "one_only"),
    ("bad json", "lazy", 2, "alternate"),
    ("bad json", "targeted", 2, "alternate"),
    ('{"answer":"UNKNOWN","claims":[],"citations":[]}', "targeted", 1, "unknown"),
    ('{"answer":"X","claims":["X"],"citations":["E1"]}', "targeted", 2, "alternate"),
])
def test_deferred_generation_replays_single_ledger(first, mode, calls, decision):
    class Reader(Model):
        count_calls = 0

        def generate(self, prompt, max_new_tokens):
            self.count_calls += 1
            answer = super().generate(prompt, max_new_tokens)
            if self.count_calls == 1 and first != "ok":
                answer["text"] = first
            return answer

        def entailment(self, premise, claims):
            return [float(claim != "X") for claim in claims]

    arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=dict(generation=mode, efficient=True,
                                                             min_reader_ns=0, strict_reuse=False))
    engine = Serving(Reader(), Native())
    trace, demands = controlled([], arm, engine=engine)
    attempt, = trace["rows"][0]["attempts"]
    assert len(attempt["reader"]) == calls
    assert attempt["generation_v2"]["decision"] == decision
    assert attempt["charges"]["applications"] == (calls == 2)
    assert bool(attempt["approved"]) is (decision in {"first_approved", "alternate"})
    spec = dict(demands=demands, events=[], arm=arm, caps=CAPS, reader_output_cap=48,
                certificate=configuration(arm, CAPS))
    cells.audit_inference(trace, spec, RECORDS)
    attempt["generation_v2"]["decision"] = "fabricated"
    with pytest.raises(ValueError, match="disposition|schedule|reproduce"):
        cells.audit_inference(trace, spec, RECORDS)


@pytest.mark.parametrize("changes,seconds,reason", [
    ({"reader_calls": 1}, 0, "reader_budget"),
    ({"output_tokens": 10}, 0, "reader_budget"),
    ({"work": 2}, 0, "confirmation_budget"),
    ({"bytes": 560}, 0, "confirmation_budget"),
    ({}, 90, "reader_slack"),
    ({}, 91, "reader_slack"),
])
def test_deferred_candidate_respects_remaining_limits(changes, seconds, reason):
    class Reader(Model):
        def generate(self, prompt, max_new_tokens):
            return dict(super().generate(prompt, max_new_tokens), text="malformed")

    arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=dict(generation="targeted", efficient=True,
                                                             min_reader_ns=seconds, strict_reuse=False))
    caps = CAPS | changes
    trace, demands = controlled([], arm, caps, engine=Serving(Reader(), Native()))
    attempt, = trace["rows"][0]["attempts"]
    assert attempt["generation_v2"]["decision"] == reason
    assert len(attempt["reader"]) == 1
    cells.audit_inference(trace, dict(demands=demands, events=[], arm=arm, caps=caps, reader_output_cap=48,
                                     certificate=configuration(arm, caps)), RECORDS)


def test_paid_alternate_has_room_one_tick_below_the_deadline():
    class Reader(Model):
        def generate(self, prompt, max_new_tokens):
            answer = super().generate(prompt, max_new_tokens)
            return answer if ALTERNATE in prompt else answer | {"text": "malformed"}

    arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=dict(generation="lazy", efficient=True,
                                                             min_reader_ns=89, strict_reuse=False))
    trace, _ = controlled([], arm, engine=Serving(Reader(), Native()))
    attempt, = trace["rows"][0]["attempts"]
    assert len(attempt["reader"]) == 2 and attempt["generation_v2"]["admission"][1]["denial"] is None


@pytest.mark.parametrize("retrieval,index,expected", [
    ("fixed32", None, True), ("fixed32", "s085", True), ("prefix", "s085", False),
    ("fixed32", "s000", False),
])
def test_strict_retry_rebuilds_snapshot_and_replays_reuse(retrieval, index, expected):
    arm = dict(FIXED, retrieval=retrieval, scoring_profile=PROFILE,
               serving_v2=dict(generation="lazy", efficient=True, min_reader_ns=0, strict_reuse=True))
    caps = dict(CAPS, pairs=32, reader_calls=1) if index is None else CAPS
    edit_event = edit(identity=index)

    class Reader(Model):
        def rerank(self, question, texts):
            return [float("Service profile is" in text) for text in texts]

        def generate(self, prompt, max_new_tokens):
            generated = super().generate(prompt, max_new_tokens)
            if "Service profile is P2." in prompt:
                generated["text"] = generated["text"].replace("P1", "P2")
            return generated

    if index == "s000":
        edit_event["record"] = source(index, "2", "Service profile is P2.", "2023-01-01")
    trace, demands = controlled([edit_event], arm, caps, engine=Serving(Reader(), Native()))
    row, = trace["rows"]
    first, second = row["attempts"]
    assert first["outcome"] == "stale_frontier" and first["approved"]["frontier"] == 0
    assert not first.get("release_receipt")
    assert bool(second["reuse"]["reused_pairs"]) is expected
    assert ("reused_sha256" in second["reader"][0]) is expected
    assert second["approved"]["frontier"] == second["frontier"] == second["applied"] == second["accepted"] == 1
    assert second["charges"]["verifications"] == 2
    assert bool(second["charges"].get("reader_calls")) is not expected
    assert row["outcome"] == "published"
    assert second["approved"]["answer"] == ("P2" if index == "s000" else "P1")
    spec = dict(demands=demands, events=[edit_event], arm=arm, caps=caps, reader_output_cap=48,
                certificate=configuration(arm, caps), corpus_sha256=digest(encode(RECORDS)), model=Model.provenance)
    cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))
    second["reuse"]["source_approval_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="reuse receipt"):
        cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))


class TokenReader(Model):
    def reader_ids(self, prompt):
        return [int(digest(word.encode())[:8], 16) for word in prompt.split()]

    def generate(self, prompt, max_new_tokens, *, expected_ids=None):
        assert expected_ids is None or expected_ids == self.reader_ids(prompt)
        return super().generate(prompt, max_new_tokens) | {"stop": "eos"}


@pytest.mark.parametrize("mode,expected", [
    (None, (64, 2)), ("independent-v2", (64, 1)), ("reader-only-v2", (64, 1)), ("retrieval-only-v2", (64, 2)),
])
def test_paid_reranking_keeps_exact_reader_opportunity(mode, expected):
    serving = dict(generation="lazy", efficient=True, min_reader_ns=0, strict_reuse=True,
                   early_exit=True, journal_reader=True)
    if mode:
        serving["reuse_policy"] = mode
    arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=serving)
    change = edit(identity="s020")

    trace, demands = controlled([change], arm, engine=Serving(TokenReader(), Native()))
    row, = trace["rows"]
    first, second = row["attempts"]
    assert first["dense_pool"] != second["dense_pool"]
    assert first["reuse_inputs"] != second["reuse_inputs"] or mode == "reader-only-v2"
    assert first["prompt"] == second["prompt"] and first["packed_records"] == second["packed_records"]
    assert (row["used"]["pairs"], row["used"]["reader_calls"]) == expected
    assert second["charges"]["verifications"] == 2
    assert row["outcome"] == "published" and second["approved"]["frontier"] == 1
    spec = dict(demands=demands, events=[change], arm=arm, caps=CAPS, reader_output_cap=48,
                certificate=configuration(arm, CAPS), corpus_sha256=digest(encode(RECORDS)), model=Model.provenance)
    cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))
    if expected[1] == 1:
        second["generation_v2"]["admission"][0]["token_ids"][0] += 1
        with pytest.raises(ValueError, match="exact reader dependencies"):
            cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))


@pytest.mark.parametrize("phase,first_reader_calls", [
    ("pre_retrieval", 0), ("post_retrieval", 0), ("post_selection", 0),
    ("reader_admission_0", 1), ("paid_reader_0", 1), ("post_final", 1),
    ("during_encode", 1), ("certificate_sample", 1),
    ("reader_admission_1", 2), ("paid_reader_1", 2),
])
def test_independent_retry_edit_interleavings_keep_frontier_and_paid_budget(phase, first_reader_calls):
    serving = dict(generation="lazy", efficient=True, min_reader_ns=0, strict_reuse=True,
                   early_exit=True, journal_reader=True, reuse_policy="independent-v2")
    arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=serving)
    required_calls = 2 if first_reader_calls == 2 else 1
    caps = dict(CAPS, pairs=32, reader_calls=required_calls)
    change = edit()

    class AlternateReader(TokenReader):
        def generate(self, prompt, *args, **kwargs):
            reply = super().generate(prompt, *args, **kwargs)
            return reply if ALTERNATE in prompt else reply | {"text": "bad json"}

    def accept_edit(name, number, stream, _clock):
        if name == phase and number == 1:
            stream.edit(change)

    reader = AlternateReader() if required_calls == 2 else TokenReader()
    trace, demands = controlled([], arm, caps, engine=Serving(reader, Native()), on_phase=accept_edit)
    row, = trace["rows"]
    first, retry = row["attempts"]
    assert first["outcome"] == "stale_frontier" and first["frontier"] == 0 and first["accepted"] == 1
    assert retry["approved"]["frontier"] == retry["frontier"] == retry["applied"] == retry["accepted"] == 1
    assert row["outcome"] == "published" and row["checked_at"] < row["deadline"]
    assert first["charges"].get("reader_calls", 0) == first_reader_calls
    assert retry["charges"].get("reader_calls", 0) == required_calls - first_reader_calls
    assert row["used"]["pairs"] == 32 and row["used"]["reader_calls"] == required_calls
    assert retry["charges"]["verifications"] >= 2
    spec = dict(demands=demands, events=[change], arm=arm, caps=caps, reader_output_cap=48,
                certificate=configuration(arm, caps), corpus_sha256=digest(encode(RECORDS)), model=Model.provenance)
    cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))


def test_open_loop_follower_keeps_its_deadline_when_retry_reuses_the_reader():
    first = dict(DEMAND, deadline=100)
    follower = dict(DEMAND, id="follower", arrival=24, deadline=48)
    change = edit(arrival=6)
    demands, events = [first, follower], [change]
    observed = {}
    for reuse in (False, True):
        clock = [0]
        stream = Stream(RECORDS, lambda: clock[0])
        pending = deque([(change["arrival"], stream.edit, change), (follower["arrival"], stream.offer, follower)])

        def advance(ticks):
            until = clock[0] + ticks
            while pending and pending[0][0] <= until:
                arrival, submit, value = pending.popleft()
                clock[0] = arrival
                submit(value)
            clock[0] = until

        class ClockedReader(TokenReader):
            def generate(self, *args, **kwargs):
                advance(10)
                return super().generate(*args, **kwargs)

        serving = dict(generation="lazy", efficient=True, min_reader_ns=0, strict_reuse=reuse,
                       early_exit=True, journal_reader=True)
        if reuse:
            serving["reuse_policy"] = "independent-v2"
        arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=serving)
        engine = Serving(ClockedReader(), Native())
        canonical = engine.prepare_canonical(RECORDS, arm)
        rows = []
        stream.offer(first)
        while stream.queue:
            stream.admit()
            stream.turn(stream.queue.popleft(), engine.attempt, arm, CAPS, lambda *_: advance(1), rows.append, canonical)
        assert not pending
        trace = dict(rows=rows, history=stream.history, clock="simulated_ticks", certificate_configuration=configuration(arm, CAPS),
                     certificate_arm=arm, certificate_caps=CAPS, canonical_evidence=canonical.evidence,
                     certificate_entailment_threshold=0.5)
        spec = dict(demands=demands, events=events, arm=arm, caps=CAPS, reader_output_cap=48,
                    certificate=configuration(arm, CAPS), corpus_sha256=digest(encode(RECORDS)), model=Model.provenance)
        cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))
        owner, queued = rows
        assert owner["outcome"] == "published" and len(owner["attempts"]) == 2
        assert owner["used"]["reader_calls"] == (1 if reuse else 2)
        assert queued["offered_at"] == 24 and queued["deadline"] == 48
        observed[reuse] = queued["outcome"], queued["attempts"][0]["started_at"], queued["checked_at"]

    assert observed[False] == ("deadline", 36, 54)
    assert observed[True] == ("published", 25, 43)


@pytest.mark.parametrize("change,out_cap,stop,expected", [
    ("none", 192, "eos", "hit"),
    ("version", 192, "eos", "changed_dependencies"),
    ("none", 52, "eos", "changed_dependencies"),
    ("none", 192, "other", "source_call_incomplete"),
])
def test_exact_reader_reuse_refusals_keep_original_ledger(change, out_cap, stop, expected):
    arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=dict(
        generation="lazy", efficient=True, min_reader_ns=0, strict_reuse=True, early_exit=True,
        journal_reader=True, reuse_policy="independent-v2"))

    class Reader(Model):
        def reader_ids(self, prompt):
            return list(range(self.count(prompt)))

        def generate(self, prompt, max_new_tokens, *, expected_ids=None):
            assert expected_ids == self.reader_ids(prompt)
            return super().generate(prompt, max_new_tokens) | {"stop": stop}

    event = edit()
    if change == "version":
        event["record"] = source("s000", "2", RECORDS[0]["text"], "2023-01-01")
    caps = dict(CAPS, reader_calls=1, output_tokens=out_cap)
    trace, demands = controlled([event], arm, caps, engine=Serving(Reader(), Native()))
    row, = trace["rows"]
    second = row["attempts"][1]
    receipt = second["generation_v2"]["admission"][0]
    assert receipt["reuse_decision"] == expected
    assert row["used"]["reader_calls"] == 1
    assert row["outcome"] == ("published" if expected == "hit" else "reader_budget")
    spec = dict(demands=demands, events=[event], arm=arm, caps=caps, reader_output_cap=48,
                certificate=configuration(arm, caps), corpus_sha256=digest(encode(RECORDS)), model=Model.provenance)
    cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))


def test_candidate_order_is_replayed_from_current_sources():
    arm = dict(FIXED, scoring_profile=PROFILE, candidate_order="source-balanced-v1")
    trace, demands = controlled([], arm)
    row, = trace["rows"]
    attempt, = row["attempts"]
    assert attempt["packing"]["candidate_order"] == "source-balanced-v1"
    spec = dict(demands=demands, events=[], arm=arm, caps=CAPS, reader_output_cap=48,
                certificate=configuration(arm, CAPS), corpus_sha256=digest(encode(RECORDS)), model=Model.provenance)
    cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))
    attempt["packing"]["candidate_order"] = "rank-only-v1"
    with pytest.raises(ValueError, match="candidate order differs"):
        cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))


def test_shared_embedding_setup_is_bounded_and_order_independent(tmp_path):
    preflight = dict(FIXED, scoring_profile=PROFILE)
    arm = dict(preflight, serving_v2=dict(generation="lazy", efficient=True, min_reader_ns=0, strict_reuse=False))
    left = Serving(Model(), Native(), embedding_cache=tmp_path)
    cold = left.prepare_canonical(RECORDS, preflight)
    assert not left.embedding_setup["hit"] and left.embedding_setup["document_encodes"] == len(RECORDS)
    right = Serving(Model(), Native(), embedding_cache=tmp_path)
    warm = right.prepare_canonical(list(reversed(RECORDS)), arm)
    assert right.embedding_setup["hit"] and not right.worker.compute
    assert cold.evidence == warm.evidence and cold.bytes == warm.bytes
    file, = tmp_path.glob("*.json")
    file.write_bytes(b"invalid")
    cold_again = right.prepare_canonical(RECORDS, arm)
    assert not right.embedding_setup["hit"] and right.embedding_setup["reason"] == "invalid_shard"
    assert cold_again.evidence == cold.evidence


def test_early_strict_retry_preserves_paid_ranking_without_buying_stale_reader_work():
    arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=dict(generation="lazy", efficient=True,
                                                             min_reader_ns=0, strict_reuse=True, early_exit=True))
    unexpected = edit()

    def accept_after_ranking(name, number, stream, _clock):
        if name == "post_retrieval" and number == 1:
            stream.edit(unexpected)

    caps = dict(CAPS, pairs=32)
    trace, demands = controlled([], arm, caps, on_phase=accept_after_ranking)
    first, second = trace["rows"][0]["attempts"]
    assert first["reason"] == "stale_before_reader" and first["approved"] is None and not first["reader"]
    assert first["charges"]["pairs"] == second["reuse"]["reused_pairs"] == 32
    assert second["outcome"] == "published" and second["charges"]["reader_calls"] == 1
    spec = dict(demands=demands, events=[unexpected], arm=arm, caps=caps, reader_output_cap=48,
                certificate=configuration(arm, caps), corpus_sha256=digest(encode(RECORDS)), model=Model.provenance)
    cells._replay_cell(spec, trace, RECORDS, digest(encode(spec)), digest(encode(trace)))


def test_failed_reader_dispatch_is_charged_and_replayable():
    class BrokenReader(Model):
        def generate(self, *_):
            raise BrokenPipeError("mock interrupted worker")

    arm = dict(FIXED, scoring_profile=PROFILE, serving_v2=dict(generation="lazy", efficient=True,
                                                             min_reader_ns=0, strict_reuse=False, journal_reader=True))
    trace, demands = controlled([], arm, engine=Serving(BrokenReader(), Native()))
    attempt, = trace["rows"][0]["attempts"]
    assert attempt["reason"] == "reader_error" and not attempt["reader"] and attempt["charges"]["reader_calls"] == 1
    assert sum(item["kind"] == "reader_dispatch" for item in trace["history"]) == 1
    spec = dict(demands=demands, events=[], arm=arm, caps=CAPS, reader_output_cap=48,
                certificate=configuration(arm, CAPS), model=Model.provenance)
    cells.audit_inference(trace, spec, RECORDS)
    audit(trace, demands, [], arm)


@pytest.mark.parametrize("mode", ["guard", "metadata"])
def test_authority_blocks_low_score_public_correction(mode):
    events = [edit()]
    base, revised = RECORDS[0], events[0]["record"]
    keys = ("source_id", "revision", "sha256", "effective_at")
    scoped = dict(version=1, mode=mode, complete=True, scopes={"offer": "service-profile"}, records=[
        {key: base[key] for key in keys} | dict(scope="service-profile", kind="authority"),
        {key: revised[key] for key in keys} | dict(scope="service-profile", kind="correction",
                                                   supersedes=[base["source_id"], base["revision"]]),
    ])
    arm = with_certificate(FIXED)
    trace, demands = controlled(events, arm, authority=scoped)
    result = audit(trace, demands, events, arm)
    assert result["certified_releases"] == 0
    row, = trace["rows"]
    first, second = row["attempts"]
    assert first["authority"] == ("required_authority_missing" if mode == "guard" else "metadata_change")
    assert not first["charges"].get("certificate_pairs") and first["outcome"] == "stale_frontier"
    assert second["authority"] == "required_authority_missing" and row["outcome"] == "authority_refused"
    first["authority"] = "covered"
    with pytest.raises(ValueError, match="authority disposition"):
        audit(trace, demands, events, arm)


def test_confirmation_decodes_each_wire_once_without_reusing_verdicts(monkeypatch):
    from prima_act.benchmarks import serve
    from prima_act.native import Usage

    record = RECORDS[0]
    records = {(record["source_id"], record["revision"]): record}
    artifact = dict(request="offer", frontier=0, answer="P1", claims=[record["text"]], citations=[citation(record)])
    decoded = []
    monkeypatch.setattr(serve, "read_json", lambda wire: decoded.append(wire) or read_json(wire))
    engine = Serving(Model(), Native())
    limits = {key: LIMITS[key] for key in Usage.keys}
    result, receipt = engine.confirm("Profile?", [artifact], records, FIXED, limits)
    assert result == artifact and len(receipt["observations"]) >= 4
    assert decoded == [encode(artifact)]
    assert engine.confirm("Profile?", [artifact], {}, FIXED, limits)[0] is None
    assert decoded == [encode(artifact)] * 2
    oversized = artifact | dict(answer="x" * 4097)
    assert engine.confirm("Profile?", [oversized], records, FIXED, limits)[1]["reason"] == "candidate_wire_limit"


def test_material_authority_amendment_keeps_the_unsafe_arm_and_both_abstaining_controls():
    amendment, safe = edit(), edit(1)
    base = RECORDS[0]
    fields = ("source_id", "revision", "sha256", "effective_at")
    authority = dict(version=1, complete=True, scopes={"offer": "service-profile"}, records=[
        {key: base[key] for key in fields} | dict(scope="service-profile", kind="authority"),
        {key: amendment["record"][key] for key in fields} | dict(
            scope="service-profile", kind="correction", supersedes=[base["source_id"], base["revision"]]),
    ])
    arm = with_certificate(FIXED)
    original, demands = controlled([amendment], arm)
    assert audit(original, demands, [amendment], arm)["certified_releases"] == 1
    assert original["rows"][0]["attempts"][0]["frontier"] < original["rows"][0]["attempts"][0]["accepted"]
    for mode in ("guard", "metadata"):
        trace, demands = controlled([amendment], arm, authority=authority | {"mode": mode})
        assert audit(trace, demands, [amendment], arm)["certified_releases"] == 0
        assert trace["rows"][0]["artifact"] is None
    safe_metadata = authority | {"mode": "guard", "records": [
        authority["records"][0], {key: safe["record"][key] for key in fields} | dict(scope="other", kind="unrelated")
    ]}
    trace, demands = controlled([safe], arm, authority=safe_metadata)
    assert audit(trace, demands, [safe], arm)["certified_releases"] == 1
    score = score_trace(trace, demands, [safe], RECORDS, truth)
    assert score["endpoints"]["global_strict"] == 0


def test_certificate_seals_real_pool_and_scores_accepted_unapplied_truth(tmp_path, monkeypatch):
    event = edit()
    arm = with_certificate(FIXED)
    case = dict(demands=[DEMAND], events=[event], arm=arm, caps=CAPS, corpus_sha256=digest(encode(RECORDS)),
                certificate=configuration(arm, CAPS), model=Model.provenance)
    engine = Serving(Model(), Native())

    def test_schedule(*_args, **_kwargs):
        return controlled([event], arm, engine=engine)[0]

    monkeypatch.setattr(cells, "run_trace", test_schedule)
    cells.materialize_cell(tmp_path / "cell", case, RECORDS, engine)
    receipt = cells.verify_cell(tmp_path / "cell", RECORDS)
    assert receipt["certified_releases"] == 1 and receipt["reference"][0]["depth"] == 100
    score = cells.score_cell(tmp_path / "cell", RECORDS, truth)
    row, = score["rows"]
    assert score["false_certifications"] == 0 and score["harmful_releases"] == 1
    assert row["capture_correct"] and not row["correct"] and row["accepted_frontier"] == 1
    assert score["endpoints"] == {"global_strict": 0, "validated": 0, "application": 0}


@pytest.mark.parametrize("mode,depth,cross", [("cert100", 100, 0), ("certFixed", 32, 1), ("refresh", 100, 0)])
def test_tail_edit_distinguishes_consumed_prefix_from_top100(mode, depth, cross):
    arm = with_certificate(FIXED, mode)
    events = [edit(identity="s085")]
    trace, demands = controlled(events, arm)
    result = audit(trace, demands, events, arm)
    proof = trace["rows"][0]["attempts"][0]["release_proof"]
    assert proof["depth"] == depth and result["certified_releases"] == cross
    if cross:
        assert result["reference"][0]["full_pool_changed"]
    else:
        assert len(trace["rows"][0]["attempts"]) == 2


@pytest.mark.parametrize("n,cross", [(7, 1), (8, 1), (9, 0)])
def test_round_eight_allows_one_final_resample(n, cross):
    arm = with_certificate(FIXED)
    events = [edit(i) for i in range(n)]
    trace, demands = controlled(events, arm, stagger=True)
    assert audit(trace, demands, events, arm)["certified_releases"] == cross
    attempt = trace["rows"][0]["attempts"][0]
    assert attempt["charges"]["certificate_pairs"] == min(n, 8)
    assert len(attempt["release_proof"]["rounds"]) == min(n, 8)
    if not cross:
        assert next(row for row in trace["history"] if row["kind"] == "certificate")["stop"] == "round_limit"


@pytest.mark.parametrize("cap,charged,cross", [(0, 0, 0), (1, 0, 0), (2, 2, 1), (3, 2, 1)])
def test_dense_pair_cap_is_independent_of_reranking(cap, charged, cross):
    arm = with_certificate(FIXED)
    caps = dict(CAPS, certificate_pairs=cap)
    events = [edit(0), edit(1)]
    trace, demands = controlled(events, arm, caps)
    assert audit(trace, demands, events, arm, caps)["certified_releases"] == cross
    assert trace["rows"][0]["used"].get("certificate_pairs", 0) == charged
    assert trace["rows"][0]["used"]["pairs"] == (32 if cross else 64)


@pytest.mark.parametrize("tick,cross", [(89, 1), (90, 0), (91, 0)])
def test_deadline_is_checked_after_probe(tick, cross):
    arm, events = with_certificate(FIXED), [edit()]

    def phase(name, number, stream, clock):
        if name == "certificate_round_done":
            clock[0] = tick

    trace, demands = controlled(events, arm, on_phase=phase)
    assert audit(trace, demands, events, arm)["certified_releases"] == cross
    assert trace["rows"][0]["checked_at"] == tick


def test_producer_advances_while_probe_is_blocked():
    begin, done = Event(), Event()
    arm, events = with_certificate(FIXED), [edit(0), edit(1)]
    worker = None

    def waiting():
        begin.set()
        assert done.wait(2)

    def phase(name, number, stream, clock):
        nonlocal worker
        if name == "certificate_probe" and worker is None:
            def producer():
                assert begin.wait(2)
                stream.edit(events[1])
                done.set()
            worker = Thread(target=producer)
            worker.start()

    trace, demands = controlled(events[:1], arm, engine=Serving(Model(waiting), Native()), on_phase=phase)
    worker.join(timeout=2)
    assert not worker.is_alive() and audit(trace, demands, events, arm)["certified_releases"] == 1
    assert len(trace["rows"][0]["attempts"][0]["release_proof"]["rounds"]) == 2


def test_forged_below_floor_score_fails_after_redigest_and_in_direct_scoring():
    arm, events = with_certificate(FIXED), [edit()]
    trace, demands = controlled(events, arm)
    assert score_trace(trace, demands, events, RECORDS, truth)["certified_releases"] == 1
    forged = deepcopy(trace)
    proof = forged["rows"][0]["attempts"][0]["release_proof"]
    proof["rounds"][0]["rows"][0]["score"] = -0.4
    next(row for row in forged["history"] if row["kind"] == "certificate")["proof_sha256"] = digest(encode(proof))
    with pytest.raises(ValueError, match="certificate row, score"):
        score_trace(forged, demands, events, RECORDS, truth)


def test_exhaustive_three_edit_oracle():
    initial = dict(enumerate((4, 2, 1, 0)))
    accepted = Counter()
    for sequence in product(product(range(5), repeat=2), repeat=3):
        revisions = {k: (0, v) for k, v in initial.items()}
        for index, (k, value) in enumerate(sequence, 1):
            revisions[k] = (index, value)
        rebuilt = sorted(revisions, key=lambda k: (-revisions[k][1], k))
        for depth in (1, 2):
            safe = all(k >= depth and value < initial[depth - 1] for k, value in sequence)
            unchanged = [(k, revisions[k][0]) for k in rebuilt[:depth]] == [(k, 0) for k in range(depth)]
            assert not safe or unchanged
            accepted[depth] += safe
            accepted["conservative"] += depth == 2 and unchanged and not safe
    assert accepted == {1: 4096, 2: 216, "conservative": 981}


def test_unknown_or_lexical_policy_refused_on_opt_in():
    for policy in ("probe68", "native_dense", "hybrid", "random68", "unknown"):
        with pytest.raises(ValueError, match="unsupported canonical arm"):
            with_certificate(dict(FIXED, retrieval=policy))
    assert configuration(dict(FIXED, scoring_profile=PROFILE), CAPS)["version"] == 1


@pytest.mark.parametrize("failure,reason", [("admission", "admission_slack"), ("missing", "no_timing_bin"),
                                            ("worker", "probe_error"), ("short", "probe_error")])
def test_admission_and_failed_dispatch_preserve_work(failure, reason):
    table = None
    if failure in {"admission", "missing"}:
        table = dict(version=1, final_ns=1, bins={"miss:1": 90} if failure == "admission" else {})
    arm = with_certificate(FIXED, admission=table)
    events = [edit()]

    class FaultModel(Model):
        failed = False

        def canonical_encode(self, *, question=None, texts=()):
            if not question and any(text.startswith("Edit ") for text in texts) and not self.failed:
                self.failed = True
                self.compute["canonical_encode_cpu_ns"] += 1
                if failure == "worker":
                    raise BrokenPipeError("model exited")
                return []
            return super().canonical_encode(question=question, texts=texts)

    model = FaultModel() if failure in {"worker", "short"} else Model()
    trace, demands = controlled(events, arm, engine=Serving(model, Native()))
    assert audit(trace, demands, events, arm)["certified_releases"] == 0
    attempt = trace["rows"][0]["attempts"][0]
    row, = attempt["release_proof"]["rounds"]
    assert row["stop"] == reason
    assert row["charged"] == int(failure in {"worker", "short"})
    if row["charged"]:
        assert attempt["release_compute"]["canonical_encode_cpu_ns"] == 2


@pytest.mark.parametrize("identity,cross", [("a-first", 0), ("z-last", 0)])
def test_both_exact_tie_orders_fail_closed(identity, cross):
    arm, events = with_certificate(FIXED), [edit(identity=identity, score=0.505)]
    trace, demands = controlled(events, arm)
    assert audit(trace, demands, events, arm)["certified_releases"] == cross
    assert trace["rows"][0]["attempts"][0]["release_proof"]["rounds"][0]["rows"][0]["kind"] == "entrant"


def test_frozen_prefixrisk_flips_on_tail_only_change():
    rng = Random(3109)
    for i in range(588):
        n = 32 if i % 2 else 64
        top, gap = rng.uniform(.25, .95), rng.uniform(.001, .5)
        head = [top - gap * j / n for j in range(n)]
        low = rng.uniform(-.98, head[-1] - .002)
        center, spread = rng.uniform(-10, 10), rng.uniform(.0001, 8)
        logits = [rng.gauss(center, spread) for _ in range(n)]
    before, after = head + [head[-1] - .001] * (100 - n), head + [low] * (100 - n)
    assert n == 32 and before[:n] == after[:n]
    assert stage_features(before, logits)[3:5] != stage_features(after, logits)[3:5]
    assert stage_probability(before, logits) > .30 >= stage_probability(after, logits)


def test_transient_entrant_cannot_be_erased_by_later_revision():
    arm = with_certificate(FIXED)
    first = edit(score=.9, identity="transient")
    second = edit(1, identity="transient")
    second["record"] = source("transient", "3", second["record"]["text"], "2023-01-02")
    trace, demands = controlled([first, second], arm)
    assert audit(trace, demands, [first, second], arm)["certified_releases"] == 0
    attempt = trace["rows"][0]["attempts"][0]
    assert [row["kind"] for row in attempt["release_proof"]["rounds"][0]["rows"]] == ["entrant", "below_floor"]
