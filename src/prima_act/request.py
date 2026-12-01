"""Request handling over the native scheduler's synchronous fixture callbacks."""
from math import isfinite

from ._vendor import probe_policy
from .evidence import correction, select
from .native import Usage
from .wire import Record, digest, require

CAPS = ("pairs", "prompt_tokens", *Usage.keys)
DENSE = tuple(5.0 - i * 0.025 for i in range(100))
IDS = tuple(range(1, 101))


def probe_tail(snapshot, question):
    index = probe_policy.BM25Index([{"text": snapshot[i].text} for i in IDS])
    return index.select(question, tuple(i - 1 for i in IDS), 4)


def load_plan(config):
    require(config["schema"] == 1 and config["fixture"] == "versioned-join-v1", "unknown fixture")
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
    require(set(config["caps"]) == set(CAPS), "explicit default caps required")
    scenario_names = set()
    request_ids = set()
    plan = []
    for scenario in config["scenarios"]:
        name = scenario["name"]
        require(isinstance(name, str) and name and name not in scenario_names, "duplicate scenario")
        scenario_names.add(name)
        demands = []
        for demand in scenario["demands"]:
            request_id = demand["id"]
            require(isinstance(request_id, str) and 0 < len(request_id) <= 80 and request_id not in request_ids,
                    "invalid or duplicate demand ID")
            request_ids.add(request_id)
            arrival, deadline = demand["arrival"], demand["deadline"]
            require(type(arrival) is int and type(deadline) is int and 0 <= arrival <= deadline <= 1_000_000,
                    "invalid demand time")
            caps = config["caps"] | demand.get("caps", {})
            require(set(caps) == set(CAPS) and all(type(v) is int and 0 <= v <= 2**63 - 1 for v in caps.values())
                    and caps["pairs"] <= 10_000, "invalid caps")
            policy = demand.get("policy", "prefix")
            recheck = demand.get("recheck", False)
            require(policy in ("prefix", "full100", "probe68") and type(recheck) is bool, "invalid policy")
            question = demand["question"]
            require(isinstance(question, str) and 0 < len(question.encode("utf-8")) <= 512, "invalid question")
            demands.append(dict(id=request_id, question=question, arrival=arrival, deadline=deadline,
                                policy=policy, recheck=recheck, caps=caps))
        require(0 < len(demands) <= 64, "invalid demand count")
        events = []
        for index, edit in enumerate(scenario.get("events", []), 1):
            record = Record(**edit["record"])
            hook = edit.get("encoding")
            if hook is not None:
                require(hook["request"] in {d["id"] for d in demands}
                        and type(hook["attempt"]) is int and 1 <= hook["attempt"] <= 8, "invalid encoding hook")
            require(index <= 64 and record.id <= 3, "invalid fixture edit")
            events.append((index, record, hook))
        logits = {int(k): float(v) for k, v in scenario.get("logits", {}).items()}
        require(all(k in IDS and isfinite(v) for k, v in logits.items()), "invalid fixture logit")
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
        trigger = dict(request=self.demands[reader]["id"], attempt=number)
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
