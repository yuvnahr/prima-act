"""B03 barrier matrix and live open-loop stress with a deterministic reader."""
from collections import Counter
from itertools import product
from random import Random
from time import sleep

from ..wire import require
from .data import citation, source, write_json
from .replay import Stream, run_trace
from .trace_audit import audit_trace

PHASES = ("pre_retrieval", "post_selection", "post_final", "during_encode", "certificate_sample")
ARMS = {
    "eager": dict(strict=False, retry=False),
    "strict_no_retry": dict(strict=True, retry=False),
    "strict_retry": dict(strict=True, retry=True),
}
INITIAL = [source("authority", "1", "P1", "2021-01-01"), source("other", "1", "control", "2021-01-01")]


def fixture_attempt(demand, selected, frontier, arm, caps, used, barrier):
    for phase in PHASES[:3]:
        barrier(phase)
    if caps["pairs"] - used["pairs"] < 32:
        return dict(frontier=frontier, charges={}, approved=None, reason="pair_budget")
    authority = next(record for (identity, _), record in selected.items() if identity == "authority")
    charges = dict(pairs=32, work=4, applications=0, verifications=2, primitives=2, bytes=32)
    used.update(charges)
    return dict(frontier=frontier, charges=charges, reason="approved",
                approved=dict(request=demand["id"], frontier=frontier, answer=authority["text"],
                              citations=[citation(authority)]))


def race(phase, deadline, edit_type, pair_cap, arm, *, same_snapshot=False):
    clock = 0
    trace = dict(rows=[], clock="simulated_ticks")
    stream = Stream(INITIAL, lambda: clock)
    trace["history"] = stream.history
    caps = dict(pairs=pair_cap, work=8, applications=0, verifications=4, primitives=4, bytes=64)
    demands = [dict(id="r1", question="What is the profile?", arrival=0, deadline=deadline)]
    if same_snapshot:
        demands.append(demands[0] | {"id": "r2"})
    phases = dict(zip(PHASES, (1, 3, 5, 7, 9), strict=True))
    edits = []
    if edit_type != "none":
        edit_at = phases[phase]
        edit_record = source("other" if edit_type == "unrelated" else "authority", "2", "P2", "2021-01-02")
        edits.append(dict(id="e1", arrival=edit_at, record=edit_record))
        if edit_type == "repeated":
            edits.append(dict(id="e2", arrival=edit_at, record=source("authority", "3", "P3", "2021-01-03")))

    def barrier(name, request, number):
        nonlocal clock
        clock += 1 if name == PHASES[0] else 2
        if name == phase and request == "r1" and number == 1:
            for event in edits:
                stream.edit(event)

    for demand in demands:
        stream.offer(demand)
    while stream.queue:
        stream.admit()
        stream.turn(stream.queue.popleft(), fixture_attempt, arm, caps, barrier, trace["rows"].append)
    audit_trace(trace, demands, edits if deadline > 0 else [], arm, caps)
    return trace


def run_races(out, *, stress_offers=2048, seed=17):
    out.mkdir(parents=True)
    cells = []
    for phase, deadline, edit_type, cap, name in product(PHASES, (8, 9, 30), ("relevant", "unrelated", "repeated"),
                                                         (32, 64), ARMS):
        trace = race(phase, deadline, edit_type, cap, ARMS[name])
        cells.append(dict(phase=phase, deadline=deadline, edit_type=edit_type, pair_cap=cap, arm=name, trace=trace))
    for deadline, shared in ((0, False), (30, False), (30, True)):
        for name in ARMS:
            cells.append(dict(phase=None, deadline=deadline, edit_type="none", pair_cap=64, arm=name,
                              trace=race(None, deadline, "none", 64, ARMS[name], same_snapshot=shared)))
    totals = Counter()
    for cell in cells:
        for row in cell["trace"]["rows"]:
            approved = row["artifact"] is not None
            stale = approved and row["attempts"][-1]["accepted"] != row["attempts"][-1]["frontier"]
            require(not approved or row["checked_at"] < row["deadline"], "late fixture release")
            require(not stale or cell["arm"] == "eager", "stale strict fixture release")
            totals["offered"] += 1
            totals["loose_stale"] += bool(stale)
            totals["strict_recovered"] += cell["arm"] == "strict_retry" and approved and len(row["attempts"]) == 2
            totals["strict_unrelated_invalidated"] += cell["arm"] != "eager" and cell["edit_type"] == "unrelated" and any(
                attempt["outcome"] == "stale_frontier" for attempt in row["attempts"])
    require(totals["loose_stale"] and totals["strict_recovered"] and totals["strict_unrelated_invalidated"],
            "matrix failed to expose stale loose publication, strict recovery and unrelated invalidation")
    write_json(out / "matrix.json", cells)
    rng = Random(seed)
    demands = []
    for i in range(stress_offers):
        arrival = i * 50_000
        demands.append(dict(id=f"d-{i:05d}", question="What is the profile?", arrival=arrival,
                            deadline=arrival + (500_000_000 if i % 8 == 0 else rng.randint(0, 3_000_000))))
    edits = [dict(id=f"e-{i:05d}", arrival=i * 1_000_000 + rng.randint(0, 50_000),
                  record=source("authority", str(i + 1), f"P{i + 1}", f"2022-01-{i:02d}"))
             for i in range(1, min(28, stress_offers // 20 + 1))]
    caps = dict(pairs=64, work=8, applications=0, verifications=4, primitives=4, bytes=64)

    def interleaved(demand, records, snapshot, arm, limits, account, barrier):
        sleep(0.00005)
        return fixture_attempt(demand, records, snapshot, arm, limits, account, barrier)

    stress = run_trace(INITIAL, demands, edits, interleaved, ARMS["strict_retry"], caps)
    stress_result = audit_trace(stress, demands, edits, ARMS["strict_retry"], caps)
    require(0 < stress_result["publications"] < stress_offers, "stress must include releases and deadline misses")
    write_json(out / "stress.json", dict(seed=seed, demands=demands, edits=edits, trace=stress, audit=stress_result))
    result = dict(matrix_conditions=270, controls=len(cells) - 270, witnesses=dict(totals), stress=stress_result)
    write_json(out / "receipt.json", result)
    return result
