"""Independent ordering, deadline, owned-byte and resource checks for replay."""
from collections import Counter, defaultdict, deque

from ..wire import digest, encode, read_json, require
from .authority import Authority, DENIED
from .certificate import configuration
from .certificate_audit import CertificateAudit
from .serving_v2 import policy


def audit_trace(trace, demands, events, arm, caps, *, records=None):
    config = configuration(arm, caps)
    v2 = policy(arm)
    early = v2 and v2.get("early_exit") and arm["strict"] and not arm.get("certificate_mode")
    if config is None:
        require(not {"certificate_configuration", "canonical_evidence", "certificate_arm", "certificate_caps"} & trace.keys(),
                "experimental evidence requires an experimental arm")
    offers = {row["id"]: row for row in demands}
    edits = {row["id"]: row for row in events}
    require(len(offers) == len(demands) and len(edits) == len(events), "duplicate public trace key")
    offered, edit_offers, accepted, applied = {}, {}, [], 0
    queue, encountered, captures, certificates, finished = deque(), defaultdict(list), defaultdict(list), defaultdict(list), {}
    slices, retries, eligibility, dispatches = defaultdict(list), defaultdict(set), defaultdict(list), defaultdict(list)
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
            if config:
                prior = trace["history"][index - 1]
                require(prior["kind"] == "edit_offered" and prior["event"] == event, "edit acceptance is not atomic")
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
        elif kind == "certificate_slice":
            require(config and arm.get("certificate_mode") and active == demand
                    and len(captures[demand]) == len(certificates[demand]) + 1
                    and item["applied"] == applied and item["accepted"] == len(accepted)
                    and type(item["attempt"]) is int and item["attempt"] == len(encountered[demand])
                    and type(item["lock_wait_ns"]) is int and 0 <= item["lock_wait_ns"] <= time,
                    "probe slice is inconsistent with the sequencer")
            slices[demand, item["attempt"]].append(item)
        elif kind == "reader_eligibility":
            require(early and active == demand and len(captures[demand]) == len(certificates[demand]) + 1
                    and item["accepted"] == len(accepted), "reader eligibility differs from the sequencer")
            eligibility[demand, len(encountered[demand])].append(item)
        elif kind == "reader_dispatch":
            require(v2 and v2.get("journal_reader") and active == demand
                    and len(captures[demand]) == len(certificates[demand]) + 1, "unexpected paid reader dispatch")
            dispatches[demand, len(encountered[demand])].append(item)
        elif kind == "certificate":
            require(active == demand and len(captures[demand]) == len(certificates[demand]) + 1
                    and item["snapshot"] == captures[demand][-1] and item["applied"] == applied
                    and item["accepted"] == len(accepted), "certification frontier differs from event replay")
            if "proof_sha256" in item:
                require(config and type(item["attempt"]) is int and item["attempt"] == len(encountered[demand])
                        and type(item["final_lock_wait_ns"]) is int and 0 <= item["final_lock_wait_ns"] <= time,
                        "final proof sample is inconsistent with the sequencer")
            certificates[demand].append(item)
        elif kind in {"retry", "terminal"}:
            require(active == demand and demand not in finished, "unexpected demand disposition")
            active = None
            if kind == "retry":
                require(arm["strict"] and arm["retry"] and certificates[demand], "ineligible retry")
                check = certificates[demand][-1]
                require(check["time"] < offers[demand]["deadline"] and check["accepted"] != check["snapshot"]
                        and (check["artifact_sha256"] or check.get("early_stale")), "retry had no timely stale attempt")
                retries[demand].add(len(encountered[demand]))
                queue.append(demand)
            else:
                finished[demand] = item
        else:
            raise ValueError(f"unknown trace entry: {kind}")
    require(offers.keys() == offered.keys() == finished.keys() and edits.keys() == set(accepted) == edit_offers.keys(),
            "offered, accepted and terminal ledger did not reconcile")
    rows = {row["id"]: row for row in trace["rows"]}
    require(offers.keys() == rows.keys() and len(rows) == len(trace["rows"]), "missing or duplicate terminal rows")
    cross = set()
    guard = None
    if "authority_v1" in trace:
        require(config and arm.get("certificate_mode"), "authority guard needs a canonical certificate arm")
        guard = Authority(trace["authority_v1"], list(records), events)
    if config:
        ordered = [edits[event] for event in accepted]
        scorer = CertificateAudit(trace, records, ordered, arm, caps)
        checked = sorted((item["order"], key, i, item) for key in offers for i, item in enumerate(certificates[key], 1))
        spent = Counter()
        for order, key, number, sample in checked:
            attempt = rows[key]["attempts"][number - 1]
            expected = (guard.verdict(key, sample["snapshot"], ordered[:sample["accepted"]], attempt["approved"],
                                      sample["time"])
                        if guard and attempt["approved"] and sample["time"] < offers[key]["deadline"] else None)
            require(sample.get("authority") == attempt.get("authority") == expected, "authority disposition did not replay")
            if scorer.attempt(attempt, offers[key], sample, slices[key, number], ordered, spent[key]):
                cross.add(order)
            spent[key] += attempt["charges"].get("certificate_pairs", 0)
        require(scorer.seen_queries == scorer.queries.keys(), "unbound canonical query evidence")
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
            admissions = attempt.get("generation_v2", {}).get("admission", ())
            evidence = [(entry["time"], entry["accepted"], entry["phase"]) for entry in eligibility[key, i + 1]]
            require(evidence == [(row["tick"], row["accepted"], f"reader_admission_{j}")
                                 for j, row in enumerate(admissions) if "accepted" in row]
                    and (not early or len(evidence) == len(admissions)), "reader admission lacks its atomic frontier")
            if v2 and v2.get("journal_reader"):
                physical = [j for j, reader in enumerate(attempt.get("reader", ())) if "reused_sha256" not in reader]
                if failed := attempt.get("reader_error"):
                    physical.append(failed["index"])
                phases = attempt["phase_times"]
                require([(entry["phase"], entry["time"]) for entry in dispatches[key, i + 1]]
                        == [(f"paid_reader_{j}", phases[f"paid_reader_{j}"]) for j in physical]
                        and all(phases[f"paid_reader_{j}"] >= admissions[j]["tick"] for j in physical),
                        "paid reader dispatch did not reconcile")
            stale = bool(early and any(row["denial"] == "stale_before_reader" and row["accepted"] > item["snapshot"]
                                       for row in admissions))
            require(bool(item.get("early_stale")) == stale == (attempt["reason"] == "stale_before_reader")
                    and (not stale or not payload), "unaudited early stale outcome")
            if item["time"] >= offer["deadline"]:
                outcome = "deadline"
            elif not payload:
                outcome = "stale_frontier" if stale else attempt["reason"]
            elif arm["strict"] and item["accepted"] != item["snapshot"] and item["order"] not in cross:
                outcome = "stale_frontier"
            elif attempt.get("authority") in DENIED:
                outcome = "authority_refused"
            else:
                outcome = "published"
            require(attempt["outcome"] == outcome and (i == len(attempts) - 1 or outcome == "stale_frontier"),
                    "attempt disposition differs from certification")
            charges = attempt["charges"]
            require(all(field in caps and type(value) is int and value >= 0 for field, value in charges.items()),
                    "invalid resource charge")
            used.update(charges)
            if config:
                reusable = arm.get("serving_v2", {}).get("strict_reuse") and attempt.get("reuse_inputs")
                expect_retry = (outcome == "stale_frontier" and arm["retry"] and i + 1 < 8
                                and (used["pairs"] < caps["pairs"] or bool(reusable)))
                require((i + 1 in retries[key]) == expect_retry, "experimental retry differs from its cap or release decision")
                release = None
                if item["order"] in cross:
                    release = dict(version=1, contract="retrieval-invariance-v1", sample=item["order"],
                                   snapshot=item["snapshot"], accepted=item["accepted"], checked_at=item["time"],
                                   approved_sha256=item["artifact_sha256"], proof_sha256=item["proof_sha256"])
                require(attempt.get("release_receipt") == release and
                        (i != len(attempts) - 1 or row.get("release_receipt") == release),
                        "published bytes lack their own release receipt")
                if "release_proof" in attempt:
                    require(type(attempt.get("final_lock_ns")) is int and
                            0 <= attempt["final_lock_ns"] <= terminal["time"] - item["time"],
                            "invalid final certificate lock interval")
            else:
                require("release_proof" not in attempt and "canonical" not in attempt, "unexpected experimental attempt evidence")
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
    result = dict(offered=len(offers), edits=len(accepted), publications=sum(row["artifact"] is not None for row in rows.values()))
    if config:
        result.update(certificate_version=1, certified_releases=len(cross), reference=scorer.reference, adaptive=scorer.adaptive)
    return result
