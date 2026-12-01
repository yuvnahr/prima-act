"""Evaluation only. Required spans and expected answers enter after the run seals."""
from ._vendor.diagnostics import diagnose as diagnose_rows, enumerate_subsets, is_complete
from .audit import audit, read_bundle
from .evidence import count
from .wire import read_json, require


def diagnose(path, annotations):
    require(annotations["schema"] == 1, "unknown evaluation annotation")
    audit(path)
    schema, config, contents = read_bundle(path)
    reports = []
    for index, scenario in enumerate(config["scenarios"]):
        data = read_json(contents[f"scenario-{index}.json"])
        for demand, attempts in zip(scenario["demands"], data["attempts"]):
            for attempt in attempts:
                if "evidence" not in attempt:
                    continue
                case = attempt["evidence"]
                labels = annotations["frontiers"][str(attempt["snapshot"])]
                available = {}
                for atom in case["atoms"]:
                    source = case["sources"][atom["source"]]
                    available[(source["source_id"], source["version"], atom["start"], atom["end"])] = atom["key"]
                required, missing = [], []
                for span in labels["required"]:
                    key = (span["source_id"], span["version"], span["start"], span["end"])
                    if key in available:
                        required.append(available[key])
                    else:
                        missing.append(span)
                rows, graph, gold, coordinates = enumerate_subsets(case, {"required": required}, count, "per_atom")
                cap = demand.get("caps", {}).get("prompt_tokens", config["caps"]["prompt_tokens"])
                report = diagnose_rows(rows, graph, cap, len(gold), coordinates)

                def selection(index):
                    candidate = attempt["candidates"][index]
                    mask = sum(1 << key for key in candidate["keys"])
                    return dict(mask=mask, support=rows[mask].atom_support,
                                complete=not missing and is_complete(rows[mask], len(gold), coordinates),
                                answer_matches=read_json(candidate["wire"])["answer"] == labels["answer"])

                report.update(schema=schema, request=demand["id"], attempt=attempt["number"],
                              frontier=attempt["snapshot"], candidate_omission=missing,
                              feasible_support=not missing and report["closed_complete"],
                              packing_infeasible=not missing and not report["closed_complete"],
                              packing=attempt.get("packing"), actual_incumbent=(
                                  selection(0) if attempt["candidates"] else None), actual_approved=(
                                  selection(attempt["confirmation"]["selected"])
                                  if attempt.get("confirmation", {}).get("approved") else None))
                reports.append(report)
    return reports
