"""Open-loop producer, immutable capture, owned bytes and post-encode release."""
from collections import Counter, deque
from threading import Condition, Event, Thread
from time import perf_counter_ns, sleep

from ..wire import digest, encode, require
from .data import validate_source

NS = 1_000_000_000


class Stream:
    def __init__(self, records, now, *, journal=None):
        for record in records:
            validate_source(record)
        self.archive = {(record["source_id"], record["revision"]): record for record in records}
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

    def log(self, kind, **fields):
        row = dict(kind=kind, order=len(self.history), time=self.now(), **fields)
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

    def turn(self, work, attempt, arm, caps, barrier, terminal):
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

            def phase(name):
                phases[name] = self.now()
                barrier(name, request, len(attempts) + 1)
            result = attempt(demand, selected, snapshot, arm, caps, account, phase)
            artifact = result["approved"]
            before_encode = self.now()
            if artifact is not None:
                phase("during_encode")
                payload = encode(artifact)
            after_encode = self.now()
            phase("certificate_sample")
            with self.ready:
                accepted = len(self.events)
                checked = self.log("certificate", demand=request, applied=self.applied, accepted=accepted, snapshot=snapshot,
                                   artifact_sha256=digest(payload) if payload else None)
            result.update(started_at=started, checked_at=checked, accepted=accepted, applied=self.applied,
                          encoding_ns=after_encode - before_encode, wire_bytes=len(payload or b""), phase_times=phases)
            attempts.append(result)
            if checked >= demand["deadline"]:
                outcome = "deadline"
                payload = None
            elif artifact is None:
                outcome = result["reason"]
            elif arm["strict"] and snapshot != accepted:
                outcome = "stale_frontier"
                payload = None
            else:
                outcome = "published"
            result["outcome"] = outcome
            if outcome == "stale_frontier" and arm["retry"] and len(attempts) < 8 and account["pairs"] < caps["pairs"]:
                with self.ready:
                    self.log("retry", demand=request)
                    self.queue.append(work)
                return
        with self.ready:
            complete = self.log("terminal", demand=request, outcome=outcome,
                                artifact_sha256=digest(payload) if payload else None)
        terminal(dict(id=request, arrival=demand["arrival"], offered_at=offered, deadline=demand["deadline"],
                      attempts=attempts, outcome=outcome, checked_at=checked, terminal_at=complete, used=dict(account),
                      artifact=payload.decode("utf-8") if payload else None))


def run_trace(records, demands, events, attempt, arm, caps, *, journal=None, on_terminal=None, ready_delay_ns=50_000_000,
              drain=True, observation_ns=0):
    require(demands and all(type(row["arrival"]) is int and 0 <= row["arrival"] <= row["deadline"] for row in demands),
            "invalid demand times")
    require(all(type(row["arrival"]) is int and 0 <= row["arrival"] for row in events), "invalid edit times")
    schedule = sorted([(row["arrival"], 0, i, row) for i, row in enumerate(events)] +
                      [(row["arrival"], 1, i, row) for i, row in enumerate(demands)])
    require(type(observation_ns) is int and observation_ns >= 0, "invalid observation duration")
    origin = 0
    stream = Stream(records, lambda: perf_counter_ns() - origin, journal=journal)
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
                stream.turn(work, attempt, arm, caps, lambda *_: None, finish)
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
    return dict(rows=rows, history=stream.history, observation_window_ns=window_end,
                elapsed_ns=perf_counter_ns() - origin, clock="perf_counter_ns")
