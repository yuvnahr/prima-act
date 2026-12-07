"""Replay the sealed B02 pilot and recompute the proposed primary settings."""
from collections import Counter
from functools import cache
from math import ceil
from pathlib import Path
from platform import node, processor
from shutil import copyfile
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .cells import verify_cell
from .data import file_hash
from .pilot import FIXED, PILOT_ARMS, SEEDS, pilot_measurement, pilot_trace, quantile, select_units, wiki_labels
from .replay import NS
from .scoring import score_trace
from .terminal_audit import partial_terminals

INPUTS = ("corpus.public.json", "development.public.json", "development.truth.json")


def archive_pilot_inputs(prepared, root):
    prepared, root = Path(prepared), Path(root)
    target = root / "inputs"
    payload = {name: (prepared / name).read_bytes() for name in INPUTS}
    hashes = {name: digest(raw) for name, raw in payload.items()}
    if (plan := root / "pilot-plan.json").is_file():
        require(read_json(plan.read_bytes())["data"] == hashes, "pilot archive inputs differ from its plan")
    if not target.exists():
        stage = root / f".inputs.{uuid4().hex}.partial"
        stage.mkdir(parents=True)
        try:
            for name, raw in payload.items():
                (stage / name).write_bytes(raw)
            try:
                stage.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
        finally:
            if stage.is_dir():
                for name in INPUTS:
                    (stage / name).unlink(missing_ok=True)
                stage.rmdir()
    require(all(file_hash(target / name) == sha for name, sha in hashes.items()), "archived pilot inputs changed")


def archive_pilot_library(library, root):
    root = Path(root)
    target = root / "native.dll"
    sha = file_hash(library)
    if (plan := root / "pilot-plan.json").is_file():
        require(read_json(plan.read_bytes())["library_sha256"] == sha, "pilot library differs from its plan")
    if not target.exists():
        stage = root / f".native.{uuid4().hex}.partial"
        try:
            copyfile(library, stage)
            require(file_hash(stage) == sha, "pilot library changed during archive")
            try:
                stage.rename(target)
            except FileExistsError:
                pass
        finally:
            stage.unlink(missing_ok=True)
    require(file_hash(target) == sha, "archived pilot library changed")


def import_pilot(prepared, checkpoint, out, models, device):
    checkpoint, out = Path(checkpoint), Path(out)
    require(not out.exists(), "pilot checkpoint destination already exists")
    checked = audit_pilot(prepared, checkpoint)
    captured = {row["key"]: row["status"] for row in checked["cells"] if row["status"] in {"capture/audited", "complete/audited"}}
    require(captured, "pilot checkpoint has no completed, audited block")
    plan_file = checkpoint / "pilot-plan.json"
    plan = read_json(plan_file.read_bytes())
    require(plan["host"] == {"name": node(), "cpu": processor()} and plan["model"]["device"] == device
            and plan["model"]["manifest_sha256"] == file_hash(models), "pilot checkpoint host, device, or model differs")
    require(file_hash(checkpoint / "native.dll") == plan["library_sha256"], "pilot checkpoint library differs from its plan")

    stage = out.with_name(f".{out.name}.{uuid4().hex}.partial")
    stage.mkdir(parents=True)
    copyfile(plan_file, stage / plan_file.name)
    archive_pilot_inputs(prepared, stage)
    archive_pilot_library(checkpoint / "native.dll", stage)
    for key, status in captured.items():
        cell = stage / "cells" / key
        cell.mkdir(parents=True)
        for name in ("inputs.json", "trace.json", "audit.json", "sealed.json"):
            copyfile(checkpoint / "cells" / key / name, cell / name)
        if status == "complete/audited":
            copyfile(checkpoint / "cells" / key / "score.json", cell / "score.json")
            copyfile(checkpoint / f"{key}.json", stage / f"{key}.json")
    if checked["status"] == "complete/audited":
        copyfile(checkpoint / "pilot.json", stage / "pilot.json")
    imported = audit_pilot(stage / "inputs", stage)
    require({row["key"]: row["status"] for row in imported["cells"] if row["status"] in {"capture/audited", "complete/audited"}}
            == captured, "imported pilot cells differ from the audited checkpoint")
    stage.rename(out)
    return dict(checkpoint_sha256=file_hash(out / plan_file.name), imported_blocks=len(captured), imported_offers=imported["retained_offers"])


def audit_pilot(prepared, root, *, require_full=False, historical_plan_sha256=None):
    prepared, root = Path(prepared), Path(root)
    plan_path = root / "pilot-plan.json"
    plan_bytes = plan_path.read_bytes()
    plan = read_json(plan_bytes)
    pin = digest(plan_bytes)
    count = plan["count"]
    implementation = ("pilot.py", "replay.py", "serve.py", "retrieval.py", "cells.py", "trace_audit.py", "scoring.py")
    source_matches = plan["implementation"] == {name: file_hash(Path(__file__).with_name(name)) for name in implementation}
    if historical_plan_sha256 is not None:
        require(not require_full and historical_plan_sha256 == pin, "historical pilot needs the exact trusted plan digest for offline audit")
    require(plan["schema"] == 2 and type(count) is int and 0 < count <= 128 and plan["seeds"] == list(SEEDS)
            and plan["arms"] == PILOT_ARMS and plan_bytes == encode(plan)
            and plan["implementation"].keys() == set(implementation)
            and all(type(value) is str and len(value) == 64 and set(value) <= set("0123456789abcdef")
                    for value in plan["implementation"].values())
            and (source_matches or historical_plan_sha256 is not None),
            "pilot plan differs from the audited implementation")
    data = plan["data"]
    require(data.keys() == set(INPUTS) and all(file_hash(prepared / name) == data[name] for name in INPUTS[:2]),
            "pilot audit inputs differ from its plan")
    corpus = read_json((prepared / INPUTS[0]).read_bytes())
    units = select_units(read_json((prepared / INPUTS[1]).read_bytes()), count)
    index = {record["source_id"]: record for record in corpus}
    require(len(index) == len(corpus) >= 100 and len(units) == count, "invalid pilot corpus or development cohort")
    draft_path = root / "pilot.json"
    draft = draft_path.read_bytes() if draft_path.is_file() else None
    cells = []

    @cache
    def labels():
        require(file_hash(prepared / INPUTS[2]) == data[INPUTS[2]], "pilot audit truth differs from its plan")
        return wiki_labels(prepared / INPUTS[2])

    def slot(key, policy, count):
        row = dict(key=key, arm=policy, planned=count, status="planned", terminal_rows=0, success_lower=0, success_upper=count)
        cells.append(row)
        return row

    def audit_block(policy, name, seed, block, interval, *, instrument=True):
        path = root / "cells" / f"{policy}-{name}"
        row = slot(path.name, policy, len(block))
        seal = path / "sealed.json"
        exhibit = root / f"{path.name}.json"
        inputs = path / "inputs.json"
        if not inputs.is_file() or interval is None:
            return None
        records, demands = pilot_trace(index, block, seed, interval)
        spec = dict(demands=demands, events=[], arm=PILOT_ARMS[policy], caps=plan["caps"], drain=False,
                    corpus_sha256=digest(encode(records)), plan_sha256=pin, instrumentation=instrument)
        require(inputs.read_bytes() == encode(spec), f"pilot cell inputs changed: {path.name}")
        score_file = path / "score.json"
        if not seal.is_file() or exhibit.is_file() != score_file.is_file():
            row.update(status="incomplete", **partial_terminals(path, dict(spec, key=path.name)))
            return None
        receipt = read_json(seal.read_bytes())
        require(receipt["status"] == "complete/audited" and receipt["inputs_sha256"] == digest(encode(spec))
                and receipt["files"].keys() == {"inputs.json", "trace.json", "audit.json"}
                and all(file_hash(path / filename) == sha for filename, sha in receipt["files"].items()),
                f"pilot cell inputs or seal changed: {path.name}")
        verify_cell(path, records)
        trace = read_json((path / "trace.json").read_bytes())
        if not exhibit.is_file():
            row.update(status="capture/audited", terminal_rows=len(trace["rows"]),
                       success_upper=sum(row["artifact"] is not None for row in trace["rows"]))
            return trace, pilot_measurement(trace, None, 0), None
        score = score_trace(trace, demands, [], records, labels())
        measurement = pilot_measurement(trace, score, interval)
        summary = dict(score=score, measurement=measurement, arm=spec["arm"], seal_sha256=digest(encode(receipt)))
        require(receipt["clock"] == trace["clock"] and encode(score) == (path / "score.json").read_bytes()
                and encode(summary) == exhibit.read_bytes(), f"pilot cell summary changed: {path.name}")
        row.update(status="complete/audited", terminal_rows=score["offered"],
                   success_lower=score["successes"], success_upper=score["successes"])
        return trace, measurement, score

    def progress(status):
        return dict(status=status, distinct_units=count, planned_blocks=len(cells),
                    audited_blocks=sum(row["status"] == "complete/audited" for row in cells),
                    planned_offers=sum(row["planned"] for row in cells), retained_offers=sum(row["terminal_rows"] for row in cells),
                    cold_offers=len(cold[0]["rows"]) if cold else 0, peak_gpu_bytes=cold[1]["peak_gpu_bytes"] if cold else None,
                    success_lower=sum(row["success_lower"] for row in cells), success_upper=sum(row["success_upper"] for row in cells),
                    cells=cells, **({"historical_plan_sha256": pin, "source_bytes_match": source_matches}
                                    if historical_plan_sha256 is not None else {}))

    ordered = sorted(units, key=lambda unit: (len(unit["initial"]["text"]), unit["id"]))
    lower, upper = min(16, (count + 1) // 2), min(16, count // 2)
    cold_units = ordered[:lower] + ordered[len(ordered) - upper:]
    cold = audit_block("full100", "cold", 0, cold_units, 0)
    require(not require_full or draft is not None, "freeze requires the completed B02 development pilot")
    require(not require_full or count == 128, "pilot lacks its required development cohort")
    interval = None
    if cold is not None:
        cold_service = cold[1]["service_ns"][1:] or cold[1]["service_ns"]
        interval = max(1, ceil(1.25 * quantile(cold_service, 0.90)))
    warm, results = {}, {}
    for policy in PILOT_ARMS:
        blocks = [audit_block(policy, f"warm-{seed}", seed, units, interval) for seed in SEEDS]
        if any(block is None or block[2] is None for block in blocks):
            continue
        warm[policy] = blocks
        timings = [ns for _, measured, _ in blocks for ns in measured["low_load_ns"]]
        costs = Counter()
        for _, measured, _ in blocks:
            costs.update(measured["stage_totals"])
        results[policy] = dict(paid_stages_ns=dict(costs), low_load_offers=len(timings),
                               p75_reference_ns=quantile(timings, 0.75) if timings else None,
                               successful=sum(score["successes"] for _, _, score in blocks),
                               offered=sum(score["offered"] for _, _, score in blocks))
    if warm.keys() != PILOT_ARMS.keys():
        require(draft is None, "pilot draft lacks its complete warm blocks")
        slot("saturated", None, len(cold_units))
        slot("without-journal", None, count)
        return progress("incomplete")
    eligible = [policy for policy in FIXED if results[policy]["low_load_offers"]]
    require(eligible, "pilot has no audited low-load fixed reference")
    chosen = max(eligible, key=lambda key: (results[key]["successful"], -results[key]["p75_reference_ns"], key))
    saturated = audit_block(chosen, "saturated", 0, cold_units, 0)
    light = audit_block(chosen, "without-journal", SEEDS[0], units, interval, instrument=False)
    if draft is None:
        return progress("incomplete")
    require(cold and cold[2] and saturated and saturated[2] and light and light[2], "pilot lacks its scored capacity or instrumentation control")
    rate = len(saturated[0]["rows"]) * NS / saturated[0]["elapsed_ns"]
    verified = dict(schema=2, status="development_draft", selected_fixed=chosen, results=results, caps=plan["caps"],
                    seeds=SEEDS, plan_sha256=pin, primary_deadline_ns=results[chosen]["p75_reference_ns"],
                    primary_rate=0.7 * rate, service_rate=rate, rate_reference="selected fixed depth saturated warm block",
                    warm_offer_interval_ns=interval, data=data, model=plan["model"], distinct_units=count,
                    instrumentation=dict(detailed_p50_ns=quantile(warm[chosen][0][1]["service_ns"], 0.50),
                                         without_journal_p50_ns=quantile(light[1]["service_ns"], 0.50)))
    require(draft == encode(verified), "pilot draft settings differ from the audited blocks")
    mismatches = 0
    for fixed, adaptive in zip(warm[chosen], warm["prefix"], strict=True):
        for left, right in zip(fixed[2]["rows"], adaptive[2]["rows"], strict=True):
            require(left["id"] == right["id"], "development pilot arms do not reconcile")
            mismatches += left["success"] != right["success"]
    return dict(progress("complete/audited"),
                primary_deadline_ns=verified["primary_deadline_ns"], primary_rate=verified["primary_rate"],
                selected_fixed=chosen, discordance=mismatches / (count * len(SEEDS)))
