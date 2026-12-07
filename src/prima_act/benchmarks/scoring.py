"""Offline exact versioned citation scoring across every offered demand."""
from collections import Counter

from ..wire import read_json, require
from .data import normalize, valid_citation
from .replay import NS


def coordinates(spans):
    return {(span["source_id"], span["revision"], span["sha256"], offset) for span in spans
            for offset in range(span["start"], span["end"])}


def strict_observation(row):
    if row["success"] is None or (row.get("ambiguous") is True
                                 and all(row.get(field) is True for field in ("published", "fresh", "timely"))):
        return None
    return int(row["success"])


def semantic(wire, demand, label, latest, eligible):
    if label is None:
        return {}, ["unresolved_gold"]
    visible = eligible if demand.get("archive") else {(s, v["revision"]): v for s, v in latest.items()}
    aliases, support = label["aliases"], label["support_sets"]
    require(isinstance(aliases, list) and all(isinstance(value, str) and value.strip() for value in aliases)
            and isinstance(support, list) and (not aliases or bool(support))
            and all(spans and all(valid_citation(span, visible) for span in spans) for spans in support),
            f"invalid gold support or aliases for {demand['id']}")
    citations = wire["citations"]
    valid = [span for span in citations if valid_citation(span, visible)]
    covered = coordinates(valid)
    all_support = [coordinates(spans) for spans in support]
    relevant = covered.intersection(set().union(*all_support))
    valid_all = len(citations) == len(valid)
    return dict(correct=normalize(wire["answer"]) in {normalize(value) for value in aliases},
                complete=valid_all and any(candidate <= covered for candidate in all_support),
                precision=len(relevant) / len(covered) if covered else None,
                provenance=label.get("provenance"), answerable=bool(aliases)), ([] if valid_all else ["invalid_citations"])


def score_trace(trace, demands, events, records, label_for, *, reader_output_cap=None, common_history=False):
    """Call only after audit. label_for is offline and receives the sampled history."""
    experimental = "certificate_configuration" in trace
    certified = set()
    if experimental:
        from .cells import audit_inference
        from .trace_audit import audit_trace

        arm, caps = trace["certificate_arm"], trace["certificate_caps"]
        audit = audit_trace(trace, demands, events, arm, caps, records=records)
        audit_inference(trace, dict(demands=demands, events=events, arm=arm, caps=caps, certificate=True,
                                   model=trace["canonical_evidence"]["model"],
                                   reader_output_cap=reader_output_cap or trace.get("v2_reader_output_cap"),
                                   entailment_threshold=trace["certificate_entailment_threshold"]), records)
        certified = {item["demand"] for item in audit["reference"]}
    else:
        require(not {"certificate_arm", "certificate_caps", "canonical_evidence"} & trace.keys() and
                not any("release_proof" in attempt for row in trace["rows"] for attempt in row["attempts"]),
                "unversioned experimental evidence")
    compare = experimental or common_history
    by_id = {row["id"]: row for row in trace["rows"]}
    initial = {(row["source_id"], row["revision"]): row for row in records}
    edits = {row["id"]: row["record"] for row in events}
    applied = [edits[item["event"]] for item in trace["history"] if item["kind"] == "applied"]
    applied_at = [item["time"] for item in trace["history"] if item["kind"] == "applied"]
    offered = [row for row in trace["history"] if row["kind"] == "edit_offered"]
    accepted = {row["event"]: row["time"] for row in trace["history"] if row["kind"] == "accepted"}
    lag = [accepted[row["event"]] - row["time"] for row in offered]
    dequeued, sampled, acceptance = {}, {}, []
    for item in trace["history"]:
        if item["kind"] == "dequeue":
            dequeued.setdefault(item["demand"], item["time"])
            sampled[item["demand"]] = len(acceptance)
        elif item["kind"] == "accepted":
            acceptance.append(edits[item["event"]])
        elif item["kind"] == "certificate":
            sampled[item["demand"]] = item["accepted"]
    snapshots = {}

    def snapshot(frontier, as_of):
        archive_key = frontier, as_of
        if archive_key not in snapshots:
            archive = initial | {(item["source_id"], item["revision"]): item
                                 for item in (acceptance if compare else applied)[:frontier]}
            eligible = {key: item for key, item in archive.items() if not as_of or item["effective_at"] <= as_of}
            latest = {item["source_id"]: item for item in sorted(eligible.values(), key=lambda item: item["effective_at"])}
            snapshots[archive_key] = latest, eligible
        return snapshots[archive_key]

    rows = []
    for demand in demands:
        terminal = by_id[demand["id"]]
        attempts = terminal["attempts"]
        last = attempts[-1] if attempts else None
        payload = terminal["artifact"]
        wire = read_json(payload) if payload is not None else None
        frontier = (wire["frontier"] if wire else sum(value <= terminal["checked_at"] for value in applied_at))
        as_of = demand.get("as_of")
        accepted_frontier = sampled[demand["id"]] if compare else frontier
        latest, eligible = snapshot(accepted_frontier, as_of)
        label = label_for(demand, latest, eligible)
        row = dict(id=demand["id"], group=demand.get("group", demand["id"]), published=payload is not None,
                   offered_at=terminal["offered_at"], scheduled_at=demand["arrival"], deadline=demand["deadline"],
                   offer_lag_ns=terminal["offered_at"] - demand["arrival"],
                   queue_ns=dequeued[demand["id"]] - terminal["offered_at"], terminal_ns=terminal["terminal_at"] - demand["arrival"],
                   attempt_count=len(attempts), used=terminal["used"], outcome=terminal["outcome"],
                   fresh=None, timely=None, correct=None, complete=None, precision=None, ambiguous=label is None,
                   answerable=bool(label["aliases"]) if label is not None else None)
        failures = []
        if payload is None:
            failures.append(terminal["outcome"])
        else:
            row.update(fresh=frontier == last["applied"] == last["accepted"], timely=last["checked_at"] < demand["deadline"])
            meaning, failures = semantic(wire, demand, label, latest, eligible)
            row.update(meaning)
            failures.extend(reason for value, reason in ((row["fresh"], "stale_publication"), (row["timely"], "deadline"),
                            (row["correct"], "wrong_answer"), (row["complete"], "incomplete_citations")) if value is False)
        row.update(failures=failures, success=not failures)
        if compare:
            cross = demand["id"] in certified
            application = bool(row["timely"] and row["correct"] and row["complete"])
            capture = {}
            if wire:
                old_latest, old_eligible = snapshot(frontier, as_of)
                old_gold = label_for(demand, old_latest, old_eligible)
                capture, _ = semantic(wire, demand, old_gold, old_latest, old_eligible)
            harmful = bool((cross or common_history and not row["fresh"]) and capture.get("correct") and capture.get("complete")
                           and (row["correct"] is False or row["complete"] is False))
            row.update(accepted_frontier=accepted_frontier, capture_frontier=frontier if wire else None,
                       capture_correct=capture.get("correct"), capture_complete=capture.get("complete"),
                       certified=cross, harmful=harmful, application_success=application,
                       validated_success=application and bool(row["fresh"] or cross),
                       originally_wrong=bool(cross and capture.get("correct") is False))
            if common_history:
                row["legacy_success"] = bool(row["fresh"] and row["timely"] and
                                             capture.get("correct") and capture.get("complete"))
        rows.append(row)
    offered_count = len(rows)
    published = sum(row["published"] for row in rows)
    successes = sum(row["success"] for row in rows)
    unsafe = sum(row["published"] and not row["success"] for row in rows)
    totals = Counter()
    for row in rows:
        totals.update(row["used"])
    window = trace.get("observation_window_ns")
    strata = {str(value): dict(offered=sum(row["answerable"] is value for row in rows),
                               successes=sum(row["answerable"] is value and row["success"] for row in rows))
              for value in (True, False, None)}
    unresolved_publications = sum(row["ambiguous"] and row["published"] and row["fresh"] and row["timely"] for row in rows)
    result = dict(successes=successes, offered=offered_count, published=published, unsafe=unsafe,
                fraction=successes / offered_count, unsafe_per_offered=unsafe / offered_count,
                publication_coverage=published / offered_count, answerability_strata=strata,
                strict_outcome_bounds=[successes / offered_count, (successes + unresolved_publications) / offered_count],
                unsafe_per_published=unsafe / published if published else None,
                goodput_per_second=successes * NS / window if window else None,
                failure_counts=dict(Counter(reason for row in rows for reason in row["failures"])),
                resources=dict(totals), cost_per_offered={field: v / offered_count for field, v in totals.items()},
                cost_per_success={field: v / successes for field, v in totals.items()} if successes else None,
                producer_admission_lag_ns=lag, rows=rows)
    if compare:
        counts = dict(global_strict=successes, validated=sum(row["validated_success"] for row in rows),
                      application=sum(row["application_success"] for row in rows))
        unknown = {"global_strict": unresolved_publications,
                   "validated": sum(row["published"] and row["timely"] and row["ambiguous"]
                                    and (row["fresh"] or row["certified"]) for row in rows),
                   "application": sum(row["published"] and row["timely"] and row["ambiguous"] for row in rows)}
        selected = [row for row in rows if row["certified"]]
        result.update(endpoints=counts, endpoint_bounds={k: [value / offered_count, (value + unknown[k]) / offered_count]
                                                         for k, value in counts.items()},
                      certified_releases=len(selected), false_certifications=0, unverifiable_certifications=0,
                      unsuccessful_certified=sum(not row["validated_success"] for row in selected),
                      harmful_releases=sum(row["harmful"] for row in rows if common_history or row["certified"]),
                      originally_wrong_certified=sum(row["originally_wrong"] for row in selected),
                      ambiguous_certified=sum(row["ambiguous"] for row in selected),
                      certified_semantics=dict(Counter(reason for row in selected for reason in row["failures"]
                                                       if reason != "stale_publication")))
    return result
