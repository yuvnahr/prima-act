"""Independent ordering, deadline, owned-byte and resource checks for replay."""
from collections import Counter, defaultdict, deque

from ..wire import digest, encode, read_json, require


def audit_trace(trace, demands, events, arm, caps):
    offers = {row["id"]: row for row in demands}
    edits = {row["id"]: row for row in events}
    require(len(offers) == len(demands) and len(edits) == len(events), "duplicate public trace key")
    offered, edit_offers, accepted, applied = {}, {}, [], 0
    queue, encountered, captures, certificates, finished = deque(), defaultdict(list), defaultdict(list), defaultdict(list), {}
    previous = -1
    active = None
    for index, item in enumerate(trace["history"]):
        time, kind = item["time"], item["kind"]
        require(type(time) is int and previous <= time and item["order"] == index, "invalid trace event order")
        previous = time
        demand, event = item.get("demand"), item.get("event")
        if kind == "offer":
            require(demand not in offered and demand in offers and item["scheduled"] == offers[demand]["arrival"] <= time,
                    "offer differs from exogenous demand trace")
            offered[demand] = time
            queue.append(demand)
        elif kind == "edit_offered":
            require(event not in edit_offers and event in edits and item["scheduled"] == edits[event]["arrival"] <= time,
                    "edit differs from exogenous event trace")
            edit_offers[event] = time
        elif kind == "accepted":
            require(event in edit_offers and event not in accepted and item["sequence"] == len(accepted) + 1,
                    "edit accepted out of order")
            accepted.append(event)
        elif kind == "applied":
            require(active is None and applied < len(accepted) and event == accepted[applied]
                    and item["sequence"] == applied + 1, "edit applied out of order")
            applied += 1
        elif kind == "dequeue":
            require(active is None and queue and queue.popleft() == demand
                    and item["attempt"] == len(encountered[demand]) + 1, "demand dequeued out of order")
            active = demand
            encountered[demand].append(time)
        elif kind == "capture":
            require(active == demand and item["snapshot"] == applied
                    and len(captures[demand]) == len(certificates[demand]), "invalid capture")
            captures[demand].append(applied)
        elif kind == "certificate":
            require(active == demand and len(captures[demand]) == len(certificates[demand]) + 1
                    and item["snapshot"] == captures[demand][-1] and item["applied"] == applied
                    and item["accepted"] == len(accepted), "certification frontier differs from event replay")
            certificates[demand].append(item)
        elif kind in {"retry", "terminal"}:
            require(active == demand and demand not in finished, "unexpected demand disposition")
            active = None
            if kind == "retry":
                require(arm["strict"] and arm["retry"] and certificates[demand], "ineligible retry")
                check = certificates[demand][-1]
                require(check["time"] < offers[demand]["deadline"] and check["accepted"] != check["snapshot"]
                        and check["artifact_sha256"], "retry had no timely stale approval")
                queue.append(demand)
            else:
                finished[demand] = item
        else:
            raise ValueError(f"unknown trace entry: {kind}")
    require(offers.keys() == offered.keys() == finished.keys() and edits.keys() == set(accepted) == edit_offers.keys(),
            "offered, accepted and terminal ledger did not reconcile")
    rows = {row["id"]: row for row in trace["rows"]}
    require(offers.keys() == rows.keys() and len(rows) == len(trace["rows"]), "missing or duplicate terminal rows")
    for key, offer in offers.items():
        row, terminal = rows[key], finished[key]
        attempts = row["attempts"]
        require(row["offered_at"] == offered[key] and row["arrival"] == offer["arrival"]
                and row["deadline"] == offer["deadline"] and row["terminal_at"] == terminal["time"]
                and row["outcome"] == terminal["outcome"] and len(attempts) <= 8, "terminal metadata differs")
        used = Counter()
        for i, (attempt, item) in enumerate(zip(attempts, certificates[key], strict=True)):
            artifact = attempt["approved"]
            payload = encode(artifact) if artifact is not None else b""
            require(attempt["started_at"] == encountered[key][i] < offer["deadline"]
                    and attempt["checked_at"] == item["time"] and attempt["frontier"] == item["snapshot"]
                    and attempt["accepted"] == item["accepted"] and attempt["applied"] == item["applied"]
                    and attempt["wire_bytes"] == len(payload)
                    and item["artifact_sha256"] == (digest(payload) if payload else None), "attempt bytes or clock differ")
            require(all(attempt["started_at"] <= time <= attempt["checked_at"]
                        for time in attempt.get("phase_times", {}).values()), "attempt barrier timestamp is out of bounds")
            if payload:
                require(artifact["request"] == key and artifact["frontier"] == item["snapshot"], "wrong artifact identity")
            if item["time"] >= offer["deadline"]:
                outcome = "deadline"
            elif not payload:
                outcome = attempt["reason"]
            elif arm["strict"] and item["accepted"] != item["snapshot"]:
                outcome = "stale_frontier"
            else:
                outcome = "published"
            require(attempt["outcome"] == outcome and (i == len(attempts) - 1 or outcome == "stale_frontier"),
                    "attempt disposition differs from certification")
            charges = attempt["charges"]
            require(all(field in caps and type(value) is int and value >= 0 for field, value in charges.items()),
                    "invalid resource charge")
            used.update(charges)
        require(all(value <= caps[field] for field, value in used.items()) and dict(used) == row["used"],
                "terminal resources do not reconcile")
        if len(encountered[key]) > len(attempts):
            require(len(encountered[key]) == len(attempts) + 1 and encountered[key][-1] >= offer["deadline"]
                    and row["outcome"] == "expired_in_queue", "missing eligible attempt")
            checked = encountered[key][-1]
        else:
            require(row["outcome"] == attempts[-1]["outcome"], "terminal outcome differs from last attempt")
            checked = certificates[key][-1]["time"]
        require(row["checked_at"] == checked, "incorrect terminal check time")
        wire = row["artifact"]
        if row["outcome"] == "published":
            require(wire is not None and wire.encode() == encode(attempts[-1]["approved"])
                    and terminal["artifact_sha256"] == digest(wire.encode()) and read_json(wire)["request"] == key,
                    "released bytes differ from the approved object")
        else:
            require(wire is None and terminal["artifact_sha256"] is None, "miss contains publication bytes")
    return dict(offered=len(offers), edits=len(accepted), publications=sum(row["artifact"] is not None for row in rows.values()))
