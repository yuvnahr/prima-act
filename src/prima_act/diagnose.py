"""Compare audited attempt evidence and publications with offline gold."""
from collections import Counter

from ._vendor.diagnostics import diagnose as diagnose_rows, enumerate_subsets, is_complete
from .annotations import coordinates, evaluation_inputs, span_key
from .evidence import count
from .wire import read_json


def diagnose(path, annotations):
    run_schema, annotation_schema, _, demands, _ = evaluation_inputs(path, annotations)
    reports = []
    for scenario, demand, _, attempts in demands:
        for attempt, gold in attempts:
            if "evidence" not in attempt:
                continue
            case = attempt["evidence"]
            available = {}
            for atom in case["atoms"]:
                source = case["sources"][atom["source"]]
                available[source["source_id"], source["version"], atom["start"], atom["end"]] = atom["key"]
            required, missing = [], []
            for span in gold["required"]:
                key = span_key(span)
                if key in available:
                    required.append(available[key])
                else:
                    missing.append(span)
            rows, graph, _, pool_coordinates = enumerate_subsets(case, {"required": required}, count, "per_atom")
            required_spans = len(gold["required"])
            required_coordinates = len(coordinates(gold["required"]))
            report = diagnose_rows(rows, graph, demand["caps"]["prompt_tokens"], required_spans, required_coordinates)

            def selection(index):
                candidate = attempt["candidates"][index]
                mask = sum(1 << key for key in candidate["keys"])
                return dict(mask=mask, support=rows[mask].atom_support,
                            coordinate_support=rows[mask].coordinate_support,
                            complete=is_complete(rows[mask], required_spans, required_coordinates),
                            answer_matches=read_json(candidate["wire"])["answer"] == gold["answer"])

            incumbent = selection(0) if attempt["candidates"] else None
            selector_missed = report["closed_complete"] and (incumbent is None or not incumbent["complete"])
            if "representation" in report["failures"]:
                report["failures"].remove("representation")
                report["failures"].insert(0, "candidate_omission" if missing else "packing_infeasible")
            if selector_missed:
                report["failures"].append("selector_missed_feasible_support")
            report.update(report_schema=2, run_schema=run_schema, annotation_schema=annotation_schema,
                          scenario=scenario, request=demand["id"], attempt=attempt["number"],
                          frontier=attempt["snapshot"], attempt_result=attempt["result"],
                          required_spans=required_spans,
                          pool_required_spans=len(required), pool_required_coordinates=pool_coordinates,
                          candidate_omission=missing, feasible_support=report["closed_complete"],
                          packing_infeasible=not missing and not report["unrestricted_complete"],
                          selector_missed_feasible_support=selector_missed,
                          packing=attempt.get("packing"), actual_incumbent=incumbent, actual_approved=(
                              selection(attempt["confirmation"]["selected"])
                              if attempt.get("confirmation", {}).get("approved") else None))
            reports.append(report)
    return reports


def summary(path, annotations):
    run_schema, annotation_schema, contents, demands, unvisited = evaluation_inputs(path, annotations)
    rows = []
    for scenario, demand, terminal, attempts in demands:
        last, gold = attempts[-1] if attempts else ({}, None)
        row = dict(scenario=scenario, request=demand["id"], frontier=terminal["frontier"],
                   attempt=last.get("number"), attempt_frontier=last.get("snapshot"),
                   attempt_result=last.get("result"), attempts=terminal["attempts"],
                   offered_at=terminal["offered_at"], deadline=terminal["deadline"],
                   checked_at=terminal["checked_at"], used=terminal["used"],
                   terminal_reason=terminal["reason"], served=terminal["served"],
                   before_deadline=terminal["checked_at"] < demand["deadline"], fresh=None,
                   publication=None, expected_answer=None, answer_matches=None, citations_cover_required=None)
        if terminal["served"]:
            filename = terminal["file"]
            artifact = read_json(contents[filename])
            required = coordinates(gold["required"])
            published_coordinates = coordinates(artifact["citations"])
            cited = required & published_coordinates
            row.update(fresh=artifact["frontier"] == terminal["frontier"] == last["applied"] == last["accepted"],
                       publication=dict(file=filename, sha256=terminal["sha256"], answer=artifact["answer"]),
                       expected_answer=gold["answer"],
                       answer_matches=artifact["answer"] == gold["answer"],
                       citations_cover_required=required == cited,
                       required_coordinates=len(required), cited_required_coordinates=len(cited),
                       cited_coordinates=len(published_coordinates),
                       citation_precision=len(cited) / len(published_coordinates) if published_coordinates else None)
            row["failures"] = [reason for condition, reason in (
                ("fresh", "stale_publication"), ("before_deadline", "deadline"),
                ("answer_matches", "wrong_answer"), ("citations_cover_required", "insufficient_citations"),
            ) if not row[condition]]
        else:
            row["failures"] = [terminal["reason"] if attempts else "expired_before_attempt"]
        row["success"] = not row["failures"]
        rows.append(row)
    numerator = sum(row["success"] for row in rows)
    denominator = len(rows)
    published = sum(row["served"] for row in rows)
    unsafe = sum(row["served"] and not row["success"] for row in rows)
    resources = Counter()
    for row in rows:
        resources.update(row["used"])
    return dict(summary_schema=1, run_schema=run_schema, annotation_schema=annotation_schema,
                clock="simulated_fixture_ticks", costs=dict(pairs="physical fixture scorer pairs",
                    confirmation="simulated verifier work and serialized wire bytes"),
                unvisited_labels=unvisited,
                numerator=numerator, denominator=denominator, fraction=numerator / denominator,
                published=published, publication_coverage=published / denominator,
                unsafe_publications=unsafe, unsafe_per_offered=unsafe / denominator,
                unsafe_per_published=unsafe / published if published else None,
                failure_counts=dict(Counter(reason for row in rows for reason in row["failures"])),
                deadline_misses=sum(not row["before_deadline"] for row in rows),
                resource_totals=dict(resources),
                resources_per_offered={key: total / denominator for key, total in resources.items()},
                resources_per_success={key: total / numerator for key, total in resources.items()} if numerator else None,
                demands=rows)
