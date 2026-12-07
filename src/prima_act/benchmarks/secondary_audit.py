"""Replay sealed secondary development cells and export aggregate-safe ledgers."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from ..wire import digest, encode, read_json, require
from .cells import score_cell
from .data import file_hash
from .pilot import select_units, wiki_labels
from .quick_plan import SEED
from .quick_process import atomic_json
from .quick_work import DevelopmentDesign, matched_specs, verify_partition
from .secondary import FACTORIAL_ANALYSIS, cell_corpus, cell_labels, factorial_contrasts, load_metrics


def read(path):
    return read_json(path.read_bytes())


def compare(left, right):
    require(left["planned_ids"] == right["planned_ids"], "secondary paired schedules differ")
    first, second = ({row["id"]: row["success"] for row in cell["rows"]} for cell in (left, right))
    deltas = [int(second[key]) - int(first[key]) for key in first.keys() & second.keys()]
    directions = Counter(deltas)
    planned = len(left["planned_ids"])
    require(planned > 0, "empty paired secondary schedule")
    known = sum(second.values()) - sum(first.values())
    return dict(reference=left["arm"], candidate=right["arm"], planned=planned, audited=len(deltas),
                wins=directions[1], losses=directions[-1], ties=directions[0],
                absolute_delta_bounds=[(known - (planned - len(first))) / planned,
                                       (known + (planned - len(second))) / planned])


def summarize(card, cells, *, factorial_analysis="historical-v1"):
    completed = [cell for cell in cells if cell["audited"]]
    summary = dict(planned_cells=len(cells), sealed_cells=len(completed),
                   offered=sum(len(cell["planned_ids"]) for cell in cells),
                   audited_offers=sum(len(cell["rows"]) for cell in cells),
                   strict_successes=sum(row["success"] for cell in completed for row in cell["rows"]),
                   publications=sum(row["published"] for cell in completed for row in cell["rows"]),
                   independently_audited_groups=len({row["group"] for cell in completed for row in cell["rows"]}))
    if card == "B09":
        by_point = defaultdict(dict)
        for cell in cells:
            key = cell["settings"]["load_multiple"], cell["settings"]["deadline_multiple"]
            require(cell["arm"] not in by_point[key], "duplicate secondary load arm")
            by_point[key][cell["arm"]] = cell
        summary["pairs"] = [dict(load=point[0], deadline=point[1], **compare(arms["B"], arms["C"]))
                            for point, arms in sorted(by_point.items())]
    elif card == "B10" and factorial_analysis == FACTORIAL_ANALYSIS and cells:
        factorial = [cell if cell["audited"] else cell | {"rows": [dict(id=key, group=group, success=None, used=None)
                     for key, group in cell["planned_groups"].items()]} for cell in cells]
        summary["factorial_analysis"] = factorial_analysis
        summary["effects"], summary["interaction"] = factorial_contrasts(factorial, draws=500, analysis=factorial_analysis)
    elif card == "B10" and completed and len(completed) == len(cells):
        summary["effects"], summary["interaction"] = factorial_contrasts(completed, draws=500, analysis=factorial_analysis)
    elif card == "B11" and cells:
        reference, = [cell for cell in cells if cell["arm"] == "reference"]
        summary["pairs"] = [compare(reference, cell) for cell in cells if cell != reference]
    return summary


def audit(run, development, plan_path, recovered=None, *, factorial_analysis=None):
    config = read(plan_path)
    factorial_analysis = factorial_analysis or config.get("factorial_analysis", "historical-v1")
    require(factorial_analysis in {"historical-v1", FACTORIAL_ANALYSIS}, "unknown factorial audit analysis")
    require(file_hash(development / "manifest.json") == config["development_sha256"], "secondary development input differs")
    execution = read(run / "execution.json")
    require(file_hash(plan_path) == execution["plan_sha256"], "secondary execution plan differs")
    retry = read(recovered / "execution.json") if recovered else None
    if retry:
        require(retry["prior_execution_sha256"] == file_hash(run / "execution.json")
                and retry["plan_sha256"] == execution["plan_sha256"]
                and set(retry["stages"]) <= config["stages"].keys(), "secondary retry does not bind the original execution")
    partition = verify_partition(development, "comparison")
    corpus = read(partition / "corpus.public.json")
    public = read(partition / "development.public.json")
    units = select_units(public, len(public["units"]), seed=SEED)
    labels = wiki_labels(partition / "development.truth.json")
    anchor = config["historical_schedule"]
    design = DevelopmentDesign(anchor["selected_fixed"], anchor["primary_deadline_ns"], anchor["service_rate"],
                               {}, config["development_sha256"])
    cards = {}
    for card, spec_plan in config["stages"].items():
        stage = execution["stages"][card]
        require(stage["remaining_job_processes"] == 0 and stage["cap_seconds"] == spec_plan["seconds"], "invalid secondary stage receipt")
        root = run / card
        recovery = retry["stages"].get(card) if retry else None
        retry_root = recovered / card if recovery else None
        if recovery:
            require(stage["exit_code"] is None and recovery["remaining_job_processes"] == 0,
                    "secondary recovery is not a reaped expiration")
        planned = matched_specs(card, units, design, spec_plan["index"], spec_plan["count"])
        planned.sort(key=lambda spec: spec["worker"] == "alternate")
        grid_path = root / "grid.json"
        retry_grid = retry_root / "grid.json" if retry_root else None
        if retry_grid and retry_grid.is_file():
            require(not grid_path.is_file() or grid_path.read_bytes() == retry_grid.read_bytes(),
                    "secondary recovered grid differs from the original")
            if not grid_path.is_file():
                grid_path = retry_grid
        if grid_path.is_file():
            grid = read(grid_path)
            require(len(grid) == len(planned) and all(all(spec.get(key) == value for key, value in want.items())
                    for spec, want in zip(grid, planned, strict=True)), "secondary grid differs from the precommitted design")
        else:
            grid = planned
        cells = []
        for spec in grid:
            key = spec["key"]
            path = root / key
            require(path.resolve().parent == root.resolve() and len(Path(key).parts) == 1, "invalid secondary cell identifier")
            session = "original"
            if retry_root:
                candidate = retry_root / key
                require(candidate.resolve().parent == retry_root.resolve(), "invalid recovered secondary cell identifier")
                if (candidate / "sealed.json").is_file():
                    require(not (path / "sealed.json").is_file(), "secondary recovery repeated a completed timed cell")
                    path, session = candidate, "recovery"
            identifiers = [digest(encode(demand["id"])) for demand in spec["demands"]]
            cell = dict(key=key, block=spec["block"], seed=spec["seed"], arm=spec["arm_name"], settings=spec["settings"],
                        worker=spec["worker"], planned_ids=identifiers, audited=False, rows=[])
            current_factorial = card == "B10" and factorial_analysis == FACTORIAL_ANALYSIS
            if current_factorial:
                cell["planned_groups"] = {key: digest(encode(demand.get("group", demand["id"])))
                                          for key, demand in zip(identifiers, spec["demands"], strict=True)}
            if (path / "sealed.json").is_file():
                require((path / "inputs.json").read_bytes() == encode(spec), "secondary sealed input differs from grid")
                score = score_cell(path, cell_corpus(spec, corpus), cell_labels(spec, labels))
                trace = read(path / "trace.json")
                cell["load"] = load_metrics(spec, score, trace)
                cell["index_prepare_ns"] = trace["index_prepare_ns"]
                by_demand = {row["id"]: row for row in trace["rows"]}
                accepted_times = [event["time"] for event in trace["history"] if event["kind"] == "accepted"]
                for row in score["rows"]:
                    attempts = by_demand[row["id"]]["attempts"]
                    stages = Counter()
                    for attempt in attempts:
                        stages.update(attempt.get("stages_ns", {}))
                    paid = dict(id=digest(encode(row["id"])), group=digest(encode(row["group"])),
                                reader_cuda_ns=sum(attempt.get("compute", {}).get("reader_cuda_stream_ns", 0) for attempt in attempts),
                                reader_input_tokens=sum(reply["input_tokens"] for attempt in attempts
                                                        for reply in attempt.get("reader", [])),
                                service_ns=sum(attempt["checked_at"] - attempt["started_at"] for attempt in attempts),
                                stages_ns=dict(stages),
                                overlaps=sum(any(attempt["started_at"] <= tick < attempt["checked_at"] for tick in accepted_times)
                                             for attempt in attempts),
                                retries=max(0, row["attempt_count"] - 1))
                    fields = ("success", "published", "used", "outcome", "queue_ns", "terminal_ns", "failures", "offered_at", "deadline")
                    if current_factorial:
                        fields += ("ambiguous", "fresh", "timely")
                    cell["rows"].append(paid | {field: row[field] for field in fields})
                require([row["id"] for row in cell["rows"]] == identifiers, "secondary scored offer coverage differs")
                cell.update(audited=True, session=session, seal_sha256=file_hash(path / "sealed.json"))
            cells.append(cell)
        require(len({cell["key"] for cell in cells}) == len(cells), "duplicate secondary cells")
        if (recovery or stage)["exit_code"] == 0:
            require(cells and all(cell["audited"] for cell in cells), "completed secondary stage has unsealed cells")
        cards[card] = dict(execution=stage, recovery=recovery, grid_sha256=file_hash(grid_path) if grid_path.is_file() else None,
                           cells=cells, summary=summarize(card, cells, factorial_analysis=factorial_analysis))
        receipt_path = (retry_root or root) / "quick-receipt.json"
        if card == "B11" and receipt_path.is_file():
            receipt = read(receipt_path)
            if alternate := receipt.get("alternate_model"):
                cards[card]["alternate_model"] = {key: alternate[key] for key in ("device", "manifest_sha256", "worker_sha256")}
                cards[card]["alternate_role"] = receipt["alternate"]
    return dict(schema=1, source_revision=execution["source_revision"], retry_revision=retry["source_revision"] if retry else None,
                plan_sha256=execution["plan_sha256"], cards=cards)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--recovered", type=Path)
    parser.add_argument("--development", type=Path, required=True)
    parser.add_argument("--plan", type=Path, default=Path("configs/research-secondary-live.json"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--factorial-analysis", choices=("historical-v1", FACTORIAL_ANALYSIS))
    args = parser.parse_args()
    result = audit(args.run, args.development, args.plan, args.recovered, factorial_analysis=args.factorial_analysis)
    atomic_json(args.out, result)
    print({card: row["summary"]["sealed_cells"] for card, row in result["cards"].items()})


if __name__ == "__main__":
    main()
