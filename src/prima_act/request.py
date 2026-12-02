"""Request handling over the native scheduler's synchronous fixture callbacks."""
from ._vendor import probe_policy
from .evidence import correction, select
from .native import MAX_TICK, Usage
from .wire import Record, digest, finite_number, require

CAPS = ("pairs", "prompt_tokens", *Usage.keys)
DENSE = tuple(5.0 - i * 0.025 for i in range(100))
IDS = tuple(range(1, 101))
ID_KEYS = {str(i): i for i in IDS}


def probe_tail(snapshot, question):
    index = probe_policy.BM25Index([{"text": snapshot[i].text} for i in IDS])
    return index.select(question, tuple(i - 1 for i in IDS), 4)


def fields(value, where, required, optional=()):
    require(isinstance(value, dict), f"{where} must be an object")
    extra = value.keys() - set(required) - set(optional)
    missing = set(required) - value.keys()
    require(not extra and not missing, f"{where}: unexpected keys {extra!r}, missing keys {missing!r}")


def validate_caps(caps, where):
    require(isinstance(caps, dict), f"{where} caps must be an object")
    for key, value in caps.items():
        limit = 10_000 if key == "pairs" else 2**63 - 1
        require(key in CAPS and type(value) is int and 0 <= value <= limit, f"{where}: invalid cap {key!r}")


def load_plan(config):
    fields(config, "config", ("schema", "fixture", "records", "caps", "scenarios"), ("tail_text",))
    require(type(config["schema"]) is int and config["schema"] == 1
            and config["fixture"] == "versioned-join-v1", "unknown fixture schema or name")
    records = [Record(**row) for row in config["records"]]
    initial = {record.id: record for record in records}
    require(len(initial) == len(config["records"]) == 3 and set(initial) == {1, 2, 3},
            "fixture requires exactly three distinct seed records")
    tail_text = config.get("tail_text", {})
    require(isinstance(tail_text, dict) and set(tail_text) <= {str(i) for i in IDS[64:]}
            and all(isinstance(text, str) and text for text in tail_text.values()), "invalid lexical tail text")
    for i in IDS[3:]:
        text = tail_text.get(str(i), f"Document {i} has no service rules.")
        initial[i] = Record(i, 1, text, digest(text.encode()))
    validate_caps(config["caps"], "config")
    require(set(config["caps"]) == set(CAPS), "explicit default caps required")
    scenario_names = set()
    request_ids = set()
    plan = []
    for scenario in config["scenarios"]:
        require(isinstance(scenario, dict), "scenario must be an object")
        fields(scenario, f"scenario {scenario.get('name')!r}", ("name", "demands"), ("events", "logits"))
        name = scenario["name"]
        require(isinstance(name, str) and name and name not in scenario_names, "duplicate scenario")
        scenario_names.add(name)
        demands = []
        for demand in scenario["demands"]:
            require(isinstance(demand, dict), f"scenario {name!r} demand must be an object")
            where = f"scenario {name!r} demand {demand.get('id')!r}"
            fields(demand, where, ("id", "arrival", "deadline", "question"), ("caps", "policy", "recheck"))
            request_id = demand["id"]
            require(isinstance(request_id, str) and 0 < len(request_id) <= 80 and request_id not in request_ids,
                    f"{where}: invalid or duplicate demand ID")
            request_ids.add(request_id)
            arrival, deadline = demand["arrival"], demand["deadline"]
            require(type(arrival) is int and type(deadline) is int and 0 <= arrival <= deadline <= MAX_TICK,
                    f"{where}: invalid demand time")
            overrides = demand.get("caps", {})
            validate_caps(overrides, where)
            caps = config["caps"] | overrides
            policy = demand.get("policy", "prefix")
            recheck = demand.get("recheck", False)
            require(policy in ("prefix", "full100", "probe68"), f"{where}: invalid policy")
            require(type(recheck) is bool, f"{where}: recheck must be a boolean")
            question = demand["question"]
            require(isinstance(question, str) and 0 < len(question.encode("utf-8")) <= 512, f"{where}: invalid question")
            demands.append(dict(id=request_id, question=question, arrival=arrival, deadline=deadline,
                                policy=policy, recheck=recheck, caps=caps))
        require(0 < len(demands) <= 64, "invalid demand count")
        raw_events = scenario.get("events", [])
        require(isinstance(raw_events, list), f"scenario {name!r} events must be an array")
        events = []
        demand_ids = {demand["id"] for demand in demands}
        for index, edit in enumerate(raw_events, 1):
            where = f"scenario {name!r} event {index}"
            fields(edit, where, ("record",), ("encoding",))
            record = Record(**edit["record"])
            hook = None
            if "encoding" in edit:
                trigger = edit["encoding"]
                fields(trigger, f"{where} encoding hook", ("request", "attempt"))
                request, attempt = trigger["request"], trigger["attempt"]
                require(isinstance(request, str) and request in demand_ids
                        and type(attempt) is int and 1 <= attempt <= 8, f"{where}: invalid encoding hook")
                hook = (request, attempt)
            require(index <= 64 and record.id <= 3, f"{where}: invalid fixture edit")
            events.append((index, record, hook))
        raw_logits = scenario.get("logits", {})
        require(isinstance(raw_logits, dict), f"scenario {name!r}: logits must be an object")
        logits = {}
        for key, value in raw_logits.items():
            where = f"scenario {name!r} logits[{key!r}]"
            require(isinstance(key, str) and key in ID_KEYS, f"{where}: expected a canonical corpus ID (1–100)")
            logits[ID_KEYS[key]] = finite_number(value, where)
        plan.append((name, demands, events, logits))
    require(plan, "fixture requires at least one scenario")
    return initial, plan


class RequestHandler:
    def __init__(self, native, snapshot, demands, events, logits):
        self.native = native
        self.snapshot = snapshot.copy()
        self.demands = demands
        self.events = events
        self.logits = {2: 12.0, 1: 11.0, 3: 10.0} | logits
        self.attempts = [[] for _ in demands]
        self.spent = [{key: 0 for key in ("pairs", *Usage.keys)} for _ in demands]
        self.frontier = 0
        self.history = []
        self.accepted = {}

    def connect(self, offer, _deliver):
        self.offer = offer
        for event, record, hook in self.events:
            if hook is None:
                self.accept(event, record, 0)

    def accept(self, event, record, time):
        require(event not in self.accepted, "duplicate event")
        self.history.append(dict(kind="offered", event=event, time=time))
        sequence, accepted = self.offer(event, True)
        self.history.append(dict(kind="accepted", event=event, sequence=sequence, time=accepted))
        self.accepted[event] = (sequence, record)

    def apply(self, event, frontier, time):
        sequence, record = self.accepted[event]
        require(sequence == frontier == self.frontier + 1, "native admission skipped a sequence")
        require(record.revision > self.snapshot[record.id].revision, "source revision must increase")
        self.snapshot[record.id] = record
        self.frontier = frontier
        self.history.append(dict(kind="applied", event=event, sequence=sequence, time=time))
        return 0

    def query(self, reader, frontier, time):
        demand, spent = self.demands[reader], self.spent[reader]
        require(frontier == self.frontier, "snapshot differs from applied frontier")
        snapshot = self.snapshot.copy()
        number = len(self.attempts[reader]) + 1
        left = {key: demand["caps"][key] - spent[key] for key in spent}
        attempt = dict(number=number, snapshot=frontier, query_at=time, remaining_before=left)
        self.attempts[reader].append(attempt)
        self.history.append(dict(kind="query", reader=reader, attempt=number, time=time, frontier=frontier))
        batches = []

        def score_ids(begin, ids):
            logits = [self.logits[i] if i in self.logits else 1.0 + (i % 5) / 10 for i in ids]
            batches.append(dict(begin=begin, pairs=list(zip(ids, logits))))
            return logits

        if demand["policy"] == "probe68":
            tail = probe_tail(snapshot, demand["question"])

            def charge(positions):
                spent["pairs"] += len(positions)

            def score_probe(positions):
                begin = sum(len(batch["pairs"]) for batch in batches)
                return score_ids(begin, tuple(IDS[i] for i in positions))

            probe = probe_policy.run(IDS, tail, min(left["pairs"], len(IDS)), score_probe, charge)
            result = dict(paid=probe["pairs"], target=probe["target_pairs"], incomplete=probe["incomplete"],
                          pool_complete=False, ranking=probe["ids"], tail_ids=[IDS[i] for i in tail])
        else:
            def score_suffix(begin, count):
                spent["pairs"] += count
                return score_ids(begin, IDS[begin:begin + count])

            threshold = -1 if demand["policy"] == "full100" else 0.30
            result = self.native.retrieve(DENSE, IDS, threshold, left["pairs"], score_suffix)
            result["threshold"] = threshold
        attempt["retrieval"] = result | dict(batches=batches)
        if result["incomplete"]:
            attempt["decision"] = "probe_incomplete" if demand["policy"] == "probe68" else "prefix_incomplete"
            return b""
        case, packing, candidates = select(demand["question"], demand["id"], frontier, snapshot,
                                           result["ranking"], demand["caps"]["prompt_tokens"])
        attempt["evidence"] = case
        attempt["packing"] = packing
        attempt["candidates"] = [candidate | dict(wire=candidate["wire"].decode()) for candidate in candidates]
        if packing["status"] == "base_prompt_overflow":
            attempt["decision"] = packing["status"]
            return b""
        approval = correction(self.native, demand, snapshot, frontier, candidates,
                              {key: left[key] for key in Usage.keys})
        for key, amount in approval["used"].items():
            spent[key] += amount
        attempt["confirmation"] = approval
        if approval["approved"]:
            wire = candidates[approval["selected"]]["wire"]
            attempt.update(decision="approved", artifact_sha256=digest(wire))
            return wire
        attempt["decision"] = "confirmation_budget" if approval["exhausted"] else "proposal_exhaustion"
        return b""

    def encoding(self, reader, time):
        number = len(self.attempts[reader])
        self.history.append(dict(kind="encoding", reader=reader, attempt=number, time=time))
        trigger = (self.demands[reader]["id"], number)
        for event, record, hook in self.events:
            if hook == trigger:
                self.accept(event, record, time)
        return 0

    def checked(self, reader, applied, accepted, time, approved, encoded):
        attempt = self.attempts[reader][-1]
        demand = self.demands[reader]
        require(applied == attempt["snapshot"] == self.frontier, "check snapshot changed")
        require(bool(approved) == (attempt["decision"] == "approved") and approved == encoded,
                "native result differs from candidate ownership")
        reason = ("deadline" if time >= demand["deadline"] else
                  attempt["decision"] if not approved else
                  "stale_frontier" if accepted != applied else "certified")
        attempt.update(check_at=time, applied=applied, accepted=accepted, encoded=bool(encoded), result=reason)
        self.history.append(dict(kind="check", reader=reader, attempt=attempt["number"], time=time))
        return 0
