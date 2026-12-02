"""Offline exact versioned citation scoring across every offered demand."""
from collections import Counter

from ..wire import read_json, require
from .data import normalize, valid_citation
from .replay import NS


def coordinates(spans):
    return {(span["source_id"], span["revision"], span["sha256"], offset) for span in spans
            for offset in range(span["start"], span["end"])}


def score_trace(trace, demands, events, records, label_for):
    """Call only after audit. label_for is offline and receives the sampled history."""
    by_id = {row["id"]: row for row in trace["rows"]}
    initial = {(row["source_id"], row["revision"]): row for row in records}
    edits = {row["id"]: row["record"] for row in events}
    applied = [edits[item["event"]] for item in trace["history"] if item["kind"] == "applied"]
    applied_at = [item["time"] for item in trace["history"] if item["kind"] == "applied"]
    offered = [row for row in trace["history"] if row["kind"] == "edit_offered"]
    accepted = {row["event"]: row["time"] for row in trace["history"] if row["kind"] == "accepted"}
    lag = [accepted[row["event"]] - row["time"] for row in offered]
    dequeued = {}
    for item in trace["history"]:
        if item["kind"] == "dequeue":
            dequeued.setdefault(item["demand"], item["time"])
    snapshots = {}
    rows = []
    for demand in demands:
        terminal = by_id[demand["id"]]
        attempts = terminal["attempts"]
        last = attempts[-1] if attempts else None
        payload = terminal["artifact"]
        wire = read_json(payload) if payload is not None else None
        frontier = (wire["frontier"] if wire else sum(value <= terminal["checked_at"] for value in applied_at))
        as_of = demand.get("as_of")
        archive_key = frontier, as_of
        if archive_key not in snapshots:
            archive = initial | {(item["source_id"], item["revision"]): item for item in applied[:frontier]}
            eligible = {key: item for key, item in archive.items() if not as_of or item["effective_at"] <= as_of}
            latest = {item["source_id"]: item for item in sorted(eligible.values(), key=lambda item: item["effective_at"])}
            snapshots[archive_key] = latest, eligible
        latest, eligible = snapshots[archive_key]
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
            visible = eligible if demand.get("archive") else {(s, v["revision"]): v for s, v in latest.items()}
            row.update(fresh=frontier == last["applied"] == last["accepted"], timely=last["checked_at"] < demand["deadline"])
            if label is None:
                failures.append("unresolved_gold")
                row["ambiguous"] = True
            else:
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
                row.update(correct=normalize(wire["answer"]) in {normalize(value) for value in aliases},
                           complete=valid_all and any(candidate <= covered for candidate in all_support),
                           precision=len(relevant) / len(covered) if covered else None,
                           provenance=label.get("provenance"), answerable=bool(aliases))
                if not valid_all:
                    failures.append("invalid_citations")
            failures.extend(reason for value, reason in ((row["fresh"], "stale_publication"), (row["timely"], "deadline"),
                            (row["correct"], "wrong_answer"), (row["complete"], "incomplete_citations")) if value is False)
        row.update(failures=failures, success=not failures)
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
    return dict(successes=successes, offered=offered_count, published=published, unsafe=unsafe,
                fraction=successes / offered_count, unsafe_per_offered=unsafe / offered_count,
                publication_coverage=published / offered_count, answerability_strata=strata,
                strict_outcome_bounds=[successes / offered_count, (successes + unresolved_publications) / offered_count],
                unsafe_per_published=unsafe / published if published else None,
                goodput_per_second=successes * NS / window if window else None,
                failure_counts=dict(Counter(reason for row in rows for reason in row["failures"])),
                resources=dict(totals), cost_per_offered={field: v / offered_count for field, v in totals.items()},
                cost_per_success={field: v / successes for field, v in totals.items()} if successes else None,
                producer_admission_lag_ns=lag, rows=rows)
