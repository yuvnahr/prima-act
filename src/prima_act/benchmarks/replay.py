"""Open-loop producer, immutable capture, owned bytes and post-encode release."""
from collections import Counter, deque
from threading import Condition, Event, Thread
from time import perf_counter_ns, sleep

from ..wire import digest, encode, require
from .authority import Authority, DENIED
from .certificate import BATCH_RECORDS, MAX_ROUNDS, PROOF_BYTES, ReleaseCheck, configuration
from .data import validate_source
from .serving_v2 import policy

NS = 1_000_000_000


class Stream:
    def __init__(self, records, now, *, journal=None, authority=None):
        for record in records:
            validate_source(record)
        self.archive = {(record["source_id"], record["revision"]): record for record in records}
        self.authority = authority
        require(len(self.archive) == len(records), "duplicate immutable source revision")
        self.latest = {}
        for record in sorted(records, key=lambda item: (item["effective_at"], item["source_id"])):
            previous = self.latest.get(record["source_id"])
            require(previous is None or previous["effective_at"] < record["effective_at"], "ambiguous revision order")
            self.latest[record["source_id"]] = record
        self.current = {(record["source_id"], record["revision"]): record for record in self.latest.values()}
        self.known = self.latest.copy()
        self.revision_keys = set(self.archive)
        self.events, self.history, self.queue = [], [], deque()
        self.applied = 0
        self.demand_ids = set()
        self.event_ids = set()
        self.ready = Condition()
        self.now = now
        self.journal = journal

    def log(self, kind, *, tick=None, **fields):
        row = dict(kind=kind, order=len(self.history), time=self.now() if tick is None else tick, **fields)
        self.history.append(row)
        if self.journal:
            self.journal(row)
        return row["time"]

    def offer(self, demand):
        with self.ready:
            identity = demand["id"]
            require(identity not in self.demand_ids, "duplicate offered demand")
            self.demand_ids.add(identity)
            offered = self.log("offer", demand=identity, scheduled=demand["arrival"])
            self.queue.append((demand, offered, [], Counter()))
            self.ready.notify()

    def edit(self, event):
        with self.ready:
            record = event["record"]
            validate_source(record)
            identity = record["source_id"]
            previous = self.known.get(identity)
            require(event["id"] not in self.event_ids, "duplicate offered edit")
            require(previous is None or previous["effective_at"] < record["effective_at"], "edit did not advance effective time")
            require(previous is None or previous["revision"] != record["revision"], "edit reused immutable revision")
            key = identity, record["revision"]
            require(key not in self.revision_keys, "edit reused archived revision")
            self.revision_keys.add(key)
            self.event_ids.add(event["id"])
            self.log("edit_offered", event=event["id"], scheduled=event["arrival"])
            self.events.append(event)
            self.known[identity] = record
            self.log("accepted", event=event["id"], sequence=len(self.events))
            self.ready.notify()

    def admit(self):
        with self.ready:
            if self.applied == len(self.events):
                return
            self.archive = self.archive.copy()
            self.latest = self.latest.copy()
            self.current = self.current.copy()
            for event in self.events[self.applied:]:
                record = event["record"]
                identity = record["source_id"]
                old = self.latest.get(identity)
                if old:
                    del self.current[identity, old["revision"]]
                key = identity, record["revision"]
                self.latest[identity] = self.archive[key] = self.current[key] = record
                self.applied += 1
                self.log("applied", event=event["id"], sequence=self.applied)

    def turn(self, work, attempt, arm, caps, barrier, terminal, canonical=None):
        demand, offered, attempts, account = work
        request = demand["id"]
        with self.ready:
            started = self.log("dequeue", demand=request, attempt=len(attempts) + 1)
        outcome = "expired_in_queue"
        payload = None
        checked = started
        if started < demand["deadline"]:
            snapshot = self.applied
            selected = self.archive if demand.get("archive") else self.current
            if demand.get("as_of"):
                eligible = {key: item for key, item in self.archive.items() if item["effective_at"] <= demand["as_of"]}
                if demand.get("archive"):
                    selected = eligible
                else:
                    latest = {}
                    for key in sorted(eligible, key=lambda key: eligible[key]["effective_at"]):
                        latest[key[0]] = key
                    selected = {key: eligible[key] for key in latest.values()}
            with self.ready:
                self.log("capture", demand=request, snapshot=snapshot)
            phases = {}
            v2 = policy(arm)
            early = v2 and v2.get("early_exit") and arm["strict"] and not arm.get("certificate_mode")

            def phase(name):
                if v2 and v2.get("journal_reader") and name.startswith("paid_reader_"):
                    with self.ready:
                        phases[name] = self.log("reader_dispatch", demand=request, phase=name)
                    barrier(name, request, len(attempts) + 1)
                    return phases[name]
                if early and name.startswith("reader_admission_"):
                    with self.ready:
                        accepted = len(self.events)
                        tick = self.log("reader_eligibility", demand=request, accepted=accepted, phase=name)
                    phases[name] = tick
                    barrier(name, request, len(attempts) + 1)
                    return tick, accepted
                phases[name] = self.now()
                barrier(name, request, len(attempts) + 1)
                return phases[name]
            reuse = v2 and v2["strict_reuse"]
            if reuse and attempts:
                result = attempt(demand, selected, snapshot, arm, caps, account, phase, previous=attempts[-1])
            else:
                result = attempt(demand, selected, snapshot, arm, caps, account, phase)
            artifact = result["approved"]
            before_encode = self.now()
            if artifact is not None:
                phase("during_encode")
                payload = encode(artifact)
            after_encode = self.now()
            phase("certificate_sample")
            approval = digest(payload) if payload else None
            if arm.get("certificate_mode"):
                checked, applied, accepted, across = self.check_release(
                    canonical, work, arm, caps, snapshot, selected, result, approval, phase)
            else:
                across = False
                with self.ready:
                    accepted, applied = len(self.events), self.applied
                    early_stale = result["reason"] == "stale_before_reader"
                    checked = self.log("certificate", demand=request, applied=applied, accepted=accepted, snapshot=snapshot,
                                       artifact_sha256=approval, **({"early_stale": True} if early_stale else {}))
            result.update(started_at=started, checked_at=checked, accepted=accepted, applied=applied,
                          encoding_ns=after_encode - before_encode, wire_bytes=len(payload or b""), phase_times=phases)
            attempts.append(result)
            if checked >= demand["deadline"]:
                outcome = "deadline"
                payload = None
            elif artifact is None:
                outcome = "stale_frontier" if result["reason"] == "stale_before_reader" else result["reason"]
            elif arm["strict"] and snapshot != accepted and not across:
                outcome = "stale_frontier"
                payload = None
            elif result.get("authority") in DENIED:
                outcome = "authority_refused"
                payload = None
            else:
                outcome = "published"
            result["outcome"] = outcome
            if (outcome == "stale_frontier" and arm["retry"] and len(attempts) < 8
                    and (account["pairs"] < caps["pairs"] or (reuse and result.get("reuse_inputs")))):
                with self.ready:
                    self.log("retry", demand=request)
                    self.queue.append(work)
                return
        with self.ready:
            complete = self.log("terminal", demand=request, outcome=outcome,
                                artifact_sha256=digest(payload) if payload else None)
        row = dict(id=request, arrival=demand["arrival"], offered_at=offered, deadline=demand["deadline"],
                   attempts=attempts, outcome=outcome, checked_at=checked, terminal_at=complete, used=dict(account),
                   artifact=payload.decode("utf-8") if payload else None)
        if attempts and payload and "release_receipt" in attempts[-1]:
            row["release_receipt"] = attempts[-1]["release_receipt"]
        terminal(row)

    def check_release(self, canonical, work, arm, caps, snapshot, visible, attempt, approval, phase):
        demand, _, attempts, account = work
        number, request = len(attempts) + 1, demand["id"]
        check, proof_sha = None, None
        while True:
            wait_start = self.now()
            with self.ready:
                tick = self.now()
                accepted, applied = len(self.events), self.applied
                verdict = None
                if self.authority and approval and tick < demand["deadline"]:
                    verdict = self.authority.verdict(request, snapshot, self.events, attempt["approved"], tick)
                ordinary = tick >= demand["deadline"] or approval is None or snapshot == accepted or verdict in DENIED
                across = bool(check and not ordinary and applied == snapshot and check.covered == accepted and not check.stop)
                reason = None
                if check:
                    reason = ("deadline" if tick >= demand["deadline"] else "covered" if across else
                              "authority_refused" if verdict in DENIED else
                              "applied_changed" if applied != snapshot else check.stop or
                              ("round_limit" if len(check.rounds) == MAX_ROUNDS else None))
                if ordinary or across or reason:
                    fields = {"authority": verdict} if verdict is not None else {}
                    if verdict is not None:
                        attempt["authority"] = verdict
                    if check:
                        fields.update(attempt=number, proof_sha256=proof_sha, covered=check.covered, stop=reason,
                                      contract="retrieval-invariance-v1" if across else "global-strict",
                                      final_lock_wait_ns=tick - wait_start)
                    order = len(self.history)
                    self.log("certificate", tick=tick, demand=request, applied=applied, accepted=accepted,
                             snapshot=snapshot, artifact_sha256=approval, **fields)
                    if check:
                        attempt["final_lock_ns"] = self.now() - tick
                    if across:
                        attempt["release_receipt"] = dict(version=1, contract=fields["contract"], sample=order,
                                                          snapshot=snapshot, accepted=accepted, checked_at=tick,
                                                          approved_sha256=approval, proof_sha256=proof_sha)
                    return tick, applied, accepted, across
                if check:
                    through = min(accepted, check.covered + BATCH_RECORDS)
                    events = self.events[check.covered:through]
                    sample = len(self.history)
                    self.log("certificate_slice", tick=tick, demand=request, attempt=number, accepted=accepted,
                             after=check.covered, through=through, applied=applied, lock_wait_ns=tick - wait_start)
            if check is None:
                check = ReleaseCheck(canonical, configuration(arm, caps), demand, attempt, arm, snapshot, visible,
                                     number, approval)
                attempt["release_proof"] = check.proof
            else:
                phase("certificate_probe")
                check.extend(events, sample, caps, account, self.now)
                phase("certificate_round_done")
                charges = sum(row["charged"] for row in check.rounds)
                if charges:
                    attempt["charges"]["certificate_pairs"] = charges
                totals = Counter(attempt.get("compute", {}))
                for row in check.rounds:
                    totals.update(row.get("compute", {}))
                attempt["release_compute"] = dict(totals)
            proof_bytes = encode(check.proof)
            require(len(proof_bytes) <= PROOF_BYTES, "certificate proof evidence limit")
            proof_sha = digest(proof_bytes)


def run_trace(records, demands, events, attempt, arm, caps, *, journal=None, on_terminal=None, ready_delay_ns=50_000_000,
              drain=True, observation_ns=0, canonical=None, phase_edits=None, authority=None):
    config = configuration(arm, caps)
    if config:
        require(canonical is not None, "canonical evidence is unavailable")
        require(not any(row.get("archive") or row.get("as_of") for row in demands),
                "canonical cells require latest-only demands")
        identifiers = [row["id"] for row in [*demands, *events]] + [event["record"][field] for event in events
                                                                 for field in ("source_id", "revision")]
        require(all(type(value) is str and 0 < len(value.encode()) <= 256 for value in identifiers),
                "canonical identifier exceeds evidence capacity")
    require(demands and all(type(row["arrival"]) is int and 0 <= row["arrival"] <= row["deadline"] for row in demands),
            "invalid demand times")
    require(all(type(row["arrival"]) is int and 0 <= row["arrival"] for row in events), "invalid edit times")
    if phase_edits is not None:
        require(config and len(demands) == 1 and phase_edits == "during_encode" and
                all(event["arrival"] == 0 for event in events), "invalid forced certificate timing")
    schedule = sorted([(row["arrival"], 0, i, row) for i, row in enumerate(events) if phase_edits is None] +
                      [(row["arrival"], 1, i, row) for i, row in enumerate(demands)])
    require(type(observation_ns) is int and observation_ns >= 0, "invalid observation duration")
    origin = 0
    require(authority is None or arm.get("certificate_mode"), "authority guard needs a canonical certificate arm")
    guard = Authority(authority, list(records), events) if authority else None
    stream = Stream(records, lambda: perf_counter_ns() - origin, journal=journal, authority=guard)
    rows, errors = [], []
    cancelled = Event()
    producer_done = False

    def produce():
        nonlocal producer_done
        try:
            for arrival, kind, _, row in schedule:
                target = origin + arrival
                while (delay := target - perf_counter_ns()) > 0:
                    if cancelled.wait(delay / NS):
                        return
                if cancelled.is_set():
                    return
                (stream.edit if kind == 0 else stream.offer)(row)
        except BaseException as exc:
            with stream.ready:
                errors.append(exc)
        finally:
            with stream.ready:
                producer_done = True
                stream.ready.notify_all()

    thread = Thread(target=produce, name="benchmark-producer", daemon=True)
    origin = perf_counter_ns() + ready_delay_ns
    thread.start()

    def finish(row):
        rows.append(row)
        if on_terminal:
            on_terminal(row)

    def barrier(name, request, number):
        if number == 1 and phase_edits and (name == phase_edits or
                (name == "certificate_sample" and policy(arm) and not stream.events)):
            for event in events:
                stream.edit(event)

    try:
        while True:
            with stream.ready:
                stream.ready.wait_for(lambda: stream.queue or errors or stream.applied < len(stream.events) or producer_done)
                if errors:
                    raise errors[0]
                stream.admit()
                if producer_done and not stream.queue:
                    require(len(rows) == len(demands), "producer finished without a terminal for every demand")
                    break
                work = stream.queue.popleft() if stream.queue else None
            if work:
                stream.turn(work, attempt, arm, caps, barrier, finish, canonical)
        thread.join()
    finally:
        cancelled.set()
        thread.join()
    if errors:
        raise errors[0]
    window_end = max(observation_ns, max(row["deadline"] for row in demands),
                     max((row["arrival"] for row in events), default=0))
    delay = origin + window_end - perf_counter_ns()
    if drain and delay > 0:
        sleep(delay / NS)
    result = dict(rows=rows, history=stream.history, observation_window_ns=window_end,
                  elapsed_ns=perf_counter_ns() - origin, clock="perf_counter_ns")
    if config:
        result.update(certificate_configuration=config, canonical_evidence=canonical.evidence,
                      certificate_arm=arm, certificate_caps=caps)
    if guard:
        result["authority_v1"] = authority
    return result
