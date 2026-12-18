"""Regenerate release tables and registered decisions from retained artifacts."""
import csv
from collections import Counter, defaultdict
from math import isclose
from pathlib import Path, PurePosixPath
import re

from ..wire import digest, encode, read_json, require
from .cells import audit_inference, audit_panel_trace, score_cell, sealed_trace_prefix
from .components import (HOTPOT_PACKERS, confirmation_totals, evidence_outcome, hotpot_cell, hotpot_grid, hotpot_inputs, hotpot_serving_id,
                         hotpot_tracks, timed_decision, verify_reviewed_correction)
from .data import file_hash, write_json
from .musique import musique_report
from .natural import natural_tables
from .paired_design import contrast_registration
from .pilot import wiki_labels
from .pilot_audit import audit_pilot
from .registration import calibration_report
from .replay import NS
from .research_assurance import verify_claim_approval
from .secondary import FACTORIAL_ANALYSIS, factorial_contrasts, load_metrics, reference_prompts
from .serve import ARMS
from .statistics import PRIMARY_ANALYSIS, bootstrap_cluster, paired_primary
from .trace_audit import audit_trace
from .terminal_audit import partial_terminal_rows, partial_terminals
from .transfer import published_versionrag, scoped_transfer_pairs, verify_transfer_inference


def read(path):
    return read_json(path.read_bytes())


def table(path, rows):
    if not rows:
        return
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        writer.writerows(rows)


def scored_receipt(path, verified):
    """Join a completed stage to exactly one sealed result per planned cell."""
    rows = read(path)["cells"]
    keys = [row["key"] for row in rows]
    require(len(keys) == len(set(keys)) and set(keys) == verified.keys(), "receipt does not cover its sealed grid")
    for row in rows:
        spec, score, seal_sha = verified[row["key"]]
        require(row["arm"] == spec["arm_name"] and row["block"] == spec["block"] and row["seed"] == spec["seed"]
                and row["offered"] == score["offered"] and row["rows"] == score["rows"]
                and row["goodput"] == score["goodput_per_second"]
                and row.get("seal_sha256", row.get("sha256")) == seal_sha,
                f"receipt differs from sealed inputs and score for {row['key']}")
    return rows


def budget_stop(row):
    return (row.get("status"), row.get("reason")) in {
        ("blocked", "campaign wall budget exhausted"), ("partial", "deadline")}


def reuse_pairs(cells, totals):
    """Compare the same scheduled offers within a block, including misses."""
    blocks = defaultdict(dict)
    for cell in cells:
        arms = blocks[cell["seed"], cell["block"]]
        require(cell["arm"] not in arms, "duplicate development arm")
        arms[cell["arm"]] = cell
    for (seed, _), arms in blocks.items():
        for candidate, base in contrast_registration():
            if candidate not in arms or base not in arms:
                continue
            left, right = arms[candidate], arms[base]
            require(left["offered"] == right["offered"] == len(left["rows"]) == len(right["rows"]),
                    "different development offer counts")
            counts = totals[seed, candidate, base]
            for a, b in zip(left["rows"], right["rows"], strict=True):
                require(all(a[k] == b[k] for k in ("group", "id", "scheduled_at", "deadline")),
                        "different development offers")
                counts.update(offered=1, wins=int(a["success"] and not b["success"]),
                              losses=int(b["success"] and not a["success"]),
                              ties=int(a["success"] == b["success"]),
                              unknown_labels=int(a["ambiguous"] or b["ambiguous"]),
                              candidate_successes=int(a["success"]), baseline_successes=int(b["success"]),
                              reader_calls_delta=a["used"].get("reader_calls", 0) - b["used"].get("reader_calls", 0))


def audit_stage_artifacts(run, matrix):
    artifacts = {}
    root = run.resolve()
    for receipt in matrix:
        if "artifact_scope" not in receipt:
            continue
        stage = receipt["id"]
        artifact, sha = receipt["artifact"], receipt["sha256"]
        require(receipt["artifact_scope"] == "run" and re.fullmatch(r"[A-Za-z0-9_-]+", stage),
                f"invalid stage identifier or artifact scope: {stage}")
        reported = {key: receipt.get(key) for key in ("controller_cpu_seconds", "worker_operation_cpu_seconds",
                                                     "reader_cuda_stream_seconds")}
        measured = defaultdict(int)
        if pin := receipt.get("worker_resources_sha256"):
            resource = (root / "logs" / f"{stage}.resources.jsonl").resolve()
            require(resource.is_relative_to(root) and resource.is_file() and file_hash(resource) == pin,
                    f"stage worker resource record differs from the matrix: {stage}")
            raw = resource.read_bytes()
            lines = raw.splitlines()
            unparsed = 0
            for index, line in enumerate(lines):
                try:
                    worker = read_json(line)
                except ValueError:
                    # A deadline can terminate a writer during its final JSON record.
                    if not (budget_stop(receipt) and index == len(lines) - 1 and not raw.endswith(b"\n")):
                        raise
                    unparsed += 1
                    continue
                if "controller_cpu_ns" in worker:
                    value = worker["controller_cpu_ns"]
                    require(type(value) is int and value >= 0 and "controller_cpu_seconds" not in measured,
                            f"invalid controller CPU record: {stage}")
                    measured["controller_cpu_seconds"] = value
                    continue
                for metric, value in worker["compute_ns"].items():
                    require(type(value) is int and value >= 0, f"invalid worker resource value: {stage}")
                    if metric.endswith("_cpu_ns"):
                        measured["worker_operation_cpu_seconds"] += value
                    if metric == "reader_cuda_stream_ns" and worker["device"] == "cuda":
                        measured["reader_cuda_stream_seconds"] += value
            require(unparsed == receipt.get("worker_resource_rows_unparsed", 0), "unparsed resource count differs")
        require(all((type(value) in (int, float) and isclose(value, measured[key] / NS, abs_tol=1e-12)) if key in measured
                    else value is None for key, value in reported.items()), f"stage resource totals differ from worker records: {stage}")
        if artifact is None:
            require(sha is None and receipt["status"] not in ("complete/audited", "partial"),
                    f"stage needs a retained artifact: {stage}")
            continue
        name = PurePosixPath(artifact)
        require(artifact and name.as_posix() == artifact and not name.is_absolute()
                and ".." not in name.parts and ":" not in artifact and "\\" not in artifact,
                f"invalid portable artifact path: {stage}")
        path = (root / name).resolve()
        require(path.is_relative_to(root) and path.is_file() and file_hash(path) == sha,
                f"stage artifact differs from the matrix: {stage}")
        artifacts[stage] = path
    return artifacts


def verify_primary_grid(grid, design):
    config = design["primary"]
    seeds = design["expected"]["primary_repeats"]
    arms = {name: ARMS[name] for name in ("A", "B", "C", "D")}
    arms["B"] = ARMS["B"] | {"retrieval": config["fixed"]}
    if config["fixed"] != "full100":
        arms["Full100"] = ARMS["Full100"]
    pin = digest(encode(design))
    blocks = defaultdict(list)
    for spec in grid:
        block, seed, arm = (spec[key] for key in ("block", "seed", "arm_name"))
        require(arm in arms and spec["key"] == f"{block}-{seed}-{arm}" and spec["arm"] == arms[arm]
                and spec["caps"] == design["caps"] and spec["registration_sha256"] == pin,
                "primary cell differs from the frozen arm or registration")
        blocks[block].append(spec)
    pairings = {(seed, arm) for seed in seeds for arm in arms}
    interval = max(1, round(NS / config["rate"]))
    groups, identities, offered = set(), set(), 0
    require(grid and len({spec["corpus_sha256"] for spec in grid}) == 1, "primary grid varies its initial corpus")
    for cells in blocks.values():
        first = cells[0]
        require(len(cells) == len(pairings) and {(cell["seed"], cell["arm_name"]) for cell in cells} == pairings
                and all(cell["demands"] == first["demands"] and cell["events"] == first["events"] for cell in cells),
                "primary arms or repeats vary the planned offers or updates")
        demands = first["demands"]
        members = {row["group"] for row in demands}
        ids = {row["id"] for row in demands}
        first_arms = {next(cell["arm_name"] for cell in cells if cell["seed"] == seed) for seed in seeds}
        require(len(first_arms) == len(seeds), "primary repeats must rotate their first arm")
        require(0 < len(demands) == len(members) <= config["block_size"] and not groups.intersection(members)
                and len(ids) == len(demands) and not identities.intersection(ids)
                and all(row["arrival"] == i * interval and row["deadline"] == row["arrival"] + config["deadline_ns"]
                        for i, row in enumerate(demands, 1)), "primary lineage or timing differs from the frozen design")
        groups.update(members)
        identities.update(ids)
        offered += len(demands)
    require(offered == config["count"] and offered * len(pairings) == design["expected"]["primary_demands"],
            "primary offers differ from the frozen denominator")


def partial_primary_bounds(directory, grid, mixture):
    cells = []
    terminals = 0
    for spec in grid:
        if spec["arm_name"] not in {"B", "C"}:
            continue
        target = directory / spec["key"]
        if (target / "sealed.json").is_file():
            observed = read(target / "trace.json")["rows"]
            rows = {row["id"]: row for row in observed}
            require(len(observed) == len(rows) == len(spec["demands"]) and rows.keys() == {row["id"] for row in spec["demands"]},
                    "primary sealed terminals differ from the frozen offers")
        else:
            rows = partial_terminal_rows(target, spec)
        terminals += len(rows)
        observations = []
        for demand in spec["demands"]:
            failure = demand["id"] in rows and rows[demand["id"]]["artifact"] is None
            observations.append(dict(id=demand["id"], group=demand["group"], stratum=demand.get("stratum", "all"),
                                     missing=not failure, success=False if failure else None, published=False, fresh=None, timely=None))
        cells.append(dict(block=spec["block"], seed=spec["seed"], arm=spec["arm_name"], rows=observations))
    result = paired_primary(cells, draws=1, claim_resolution=False, mixture=mixture, analysis=PRIMARY_ANALYSIS)["contrast"]
    return dict(analysis=PRIMARY_ANALYSIS, truth_join="UNJOINED", terminal_records=terminals, offered_pairs=result["offered_pairs"],
                observed_pairs=result["observed_pairs"], strict_yield_delta_bounds=result["bounds"],
                equal_block_bounds=result["equal_block_bounds"], independent_blocks=result["clusters"])


def replay_primary_scores(directory, cells, design, prepared):
    prepared = Path(prepared)
    corpus, truth = (prepared / name for name in ("corpus.public.json", "final.truth.json"))
    require(all(file_hash(path) == design["data"][path.name] for path in (corpus, truth)),
            "primary score replay inputs differ from the frozen study")
    records, labels = read(corpus), wiki_labels(truth)
    for key, (_, archived, _) in cells.items():
        require(score_cell(directory / key, records, labels, persist=False) == archived,
                "primary score differs from independent replay")


def primary_observations(directory, cells, verified, *, measure_cuda, historical_analysis=False):
    enriched = []
    for cell in cells:
        spec, score, _ = verified[cell["key"]]
        demands = {row["id"]: row for row in spec["demands"]}
        trace = read(directory / cell["key"] / "trace.json")
        terminals = {row["id"]: row for row in trace["rows"]}
        require(len(terminals) == len(trace["rows"]) and terminals.keys() == demands.keys(),
                "primary trace does not reconcile scored offers")
        rows = []
        for scored in score["rows"]:
            demand = demands[scored["id"]]
            terminal = terminals[scored["id"]]
            require(scored["group"] == demand["group"], "scored lineage differs from primary grid")
            reader_calls = [reply for attempt in terminal["attempts"] for reply in attempt.get("reader", ())]
            if not historical_analysis:
                reader_calls = [reply for reply in reader_calls if "reused_sha256" not in reply]
            times = [reply.get("cuda_stream_ns") for reply in reader_calls]
            if not historical_analysis and any("reader_error" in attempt for attempt in terminal["attempts"]):
                times.append(None)
            measured = sum(times) if measure_cuda and all(type(value) is int and value >= 0 for value in times) else None
            rows.append(dict(scored, stratum=demand.get("stratum", "all"), reader_cuda_stream_ns=measured))
        enriched.append(dict(cell, rows=rows, window_ns=trace["observation_window_ns"]))
    return enriched


def hotpot_prefix(directory, cohort):
    cases, expansion, census = cohort
    grid_path, traces = directory / "public-grid.json", directory / "traces"
    grid = hotpot_grid(census)
    planned = census["offered"]
    has_grid = grid_path.is_file()
    if has_grid:
        require(read(grid_path) == grid and read(directory / "census.json") == census,
                "interrupted Hotpot public grid or census differs from the approved cohort")
    keys = {hotpot_serving_id(key): key for key in planned}
    filenames = [digest(encode([keys[key], track, packing])) + ".json" for key, track, packing in grid["cells"]]
    prefix = sealed_trace_prefix(traces, filenames if has_grid else [])
    outcomes = {(track, packing): Counter() for track in ("native", "expanded") for packing in HOTPOT_PACKERS}
    for (key, track, packing), filename in zip(grid["cells"], prefix):
        identity = keys[key]
        item, records, _, _ = cases[identity]
        corpus, policy = next((list(corpus.values()), policy) for name, corpus, policy in
                              hotpot_tracks(records, identity, expansion) if name == track)
        demand = dict(id=key, question=item["question"], arrival=0, deadline=24 * 3600 * NS)
        terminal = audit_panel_trace(traces / filename, hotpot_cell(demand, track, policy, packing, corpus), corpus)
        outcomes[track, packing][terminal["outcome"]] += 1
    return dict(planned_offers=len(planned), planned_cells=len(filenames), retained_cells=len(prefix),
                public_grid_sha256=file_hash(grid_path) if has_grid else None,
                arms=[dict(track=track, packing=packing, planned_offers=len(planned),
                           retained_offers=sum(counts.values()), outcomes=dict(counts)) for (track, packing), counts in outcomes.items()])


def hotpot_report(directory, *, legacy_partial=False, approved_cohort=None):
    panel = read(directory / "receipt.json")
    fields = ("required_coordinates", "retrieved_coordinates", "packed_coordinates", "cited_coordinates", "strict_success")
    if "packing_metrics" not in panel:
        return {"evidence": [{key: row[key] for key in ("id", "track", *fields)} for row in panel["rows"]]}
    gold_path = directory / "gold-subset.json"
    census_path = directory / "census.json"
    census_pin = panel.get("census_sha256")
    census_matches = file_hash(census_path) == census_pin or (
        census_pin is None and legacy_partial)
    require(file_hash(gold_path) == panel["gold_sha256"] and census_matches,
            "Hotpot gold subset or exposure census changed")
    gold = {item["_id"]: item for item in read(gold_path)}
    census = read(census_path)
    expected = {(identity, track) for identity in gold for track in ("native", "expanded")}
    require(len(gold) == panel["offered"] and len(panel["rows"]) == len(expected)
            and {(row["id"], row["track"]) for row in panel["rows"]} == expected
            and len(census["offered"]) == len(gold) and set(census["offered"]) == gold.keys(),
            "Hotpot offers and gold subset differ")
    methods = HOTPOT_PACKERS
    blinded = panel.get("public_grid_sha256") is not None
    if approved_cohort is not None:
        cases, expansion, expected_census = approved_cohort
        require(blinded and census == expected_census
                and read(gold_path) == [cases[key][0] for key in expected_census["offered"]],
                "Hotpot gold and census differ from the approved release cohort")
    if blinded:
        grid_path = directory / "public-grid.json"
        require(file_hash(grid_path) == panel["public_grid_sha256"] and read(grid_path) == hotpot_grid(census),
            "Hotpot public grid differs from its sealed roster")
    predictions = {}
    for track in ("native", "expanded"):
        for method in methods:
            name = track if method == "closure" else f"{track}.{method}"
            path = directory / f"{name}.predictions.json"
            require(file_hash(path) == panel["prediction_hashes"][path.name], "Hotpot prediction file changed")
            predicted = read(path)
            require(predicted["answer"].keys() == predicted["sp"].keys() == gold.keys(), "Hotpot predictions omit offers")
            predictions[track, method] = predicted
    evidence, by_arm = [], defaultdict(list)
    for row in panel["rows"]:
        identity, track = row["id"], row["track"]
        item = gold[identity]
        _, sentences, support = hotpot_inputs(item)
        if approved_cohort is not None:
            records = cases[identity][1]
            public, policy = next((list(corpus.values()), policy) for name, corpus, policy in
                                  hotpot_tracks(records, identity, expansion) if name == track)
            demand = dict(id=hotpot_serving_id(identity), question=item["question"], arrival=0, deadline=24 * 3600 * NS)
        require(row["arms"].keys() == set(methods) and row["group"] == census["grouped"][identity],
                "Hotpot packing arms or paired lineage differ from the plan")
        for method in methods:
            arm = row["arms"][method]
            filename = digest(encode([identity, track, method])) + ".json"
            trace_path = directory / "traces" / filename
            require(arm["trace"] == filename and file_hash(trace_path) == arm["trace_sha256"], "Hotpot release trace changed")
            artifact = read(trace_path)
            spec, trace = artifact["inputs"], artifact["trace"]
            serving_id = hotpot_serving_id(identity) if blinded else identity
            require(len(spec["demands"]) == 1 and spec["demands"][0]["id"] == serving_id
                    and spec["arm"]["strict"] and spec["arm"]["packing"] == method
                    and spec["arm"]["retrieval"] == ("native_dense" if track == "native" else "prefix")
                    and audit_trace(trace, spec["demands"], spec["events"], spec["arm"], spec["caps"]) == artifact["audit"],
                    "Hotpot release trace differs from its static audit")
            if approved_cohort is not None:
                require(spec == hotpot_cell(demand, track, policy, method, public),
                        "Hotpot inference inputs differ from the pinned corpus, question or packer")
                audit_inference(trace, spec, public)
            terminal, = trace["rows"]
            diagnostic = arm["diagnostics"].get("coalesced" if method == "coalesced" else "per_atom")
            recomputed = evidence_outcome(terminal, item, sentences, support, diagnostic, packing=method)
            prediction = predictions[track, method]
            require(all(encode(arm[key]) == encode(value) for key, value in recomputed.items())
                    and prediction["answer"][identity] == recomputed["answer"]
                    and encode(prediction["sp"][identity]) == encode(recomputed["supports"]),
                    "Hotpot prediction or failure attribution differs from its release trace")
            by_arm[track, method].append(recomputed)
            extra = ("unrestricted_coordinates", "closed_coordinates", "reader_correct", "published", "published_correct",
                     "category", "prompt_tokens", "greedy_utility", "optimal_utility")
            evidence.append(dict(id=identity, group=row["group"], track=track, packing=method,
                                 **{key: recomputed[key] for key in (*fields, *extra)}))
    rows = []
    for (track, method), arms in sorted(by_arm.items()):
        metrics = {key: sum(arm["metrics"][key] for arm in arms) / len(arms) for key in arms[0]["metrics"]}
        categories = dict(Counter(arm["category"] for arm in arms))
        strict = sum(arm["strict_success"] for arm in arms)
        require(panel["packing_metrics"][track][method] == dict(metrics, categories=categories, strict_successes=strict),
                "Hotpot packing totals do not reconcile")
        rows.append(dict(track=track, packing=method, offered=len(arms), strict_successes=strict, **metrics,
                         **{f"count_{key}": value for key, value in categories.items()}))
    indexed = {(row["track"], row["packing"], row["id"]): row for row in evidence}
    contrasts = []
    for track in ("native", "expanded"):
        for comparator in ("sentence", "coalesced"):
            pairs = [(indexed[track, "closure", identity], indexed[track, comparator, identity]) for identity in sorted(gold)]
            matched = [dict(block=candidate["group"], weight=1,
                            delta=int(candidate["strict_success"]) - int(base["strict_success"]))
                       for candidate, base in pairs if candidate["prompt_tokens"] == base["prompt_tokens"] > 0]
            interval = bootstrap_cluster(matched) if matched else None
            ci = interval["ci95"] if interval and interval["clusters"] > 1 else None
            contrasts.append(dict(track=track, comparator=comparator, offered_pairs=len(pairs),
                equal_measured_token_pairs=len(matched), independent_groups=len({row["group"] for row, _ in pairs}),
                strict_yield_delta=sum(int(c["strict_success"]) - int(b["strict_success"]) for c, b in pairs) / len(pairs),
                mean_prompt_token_delta=sum(c["prompt_tokens"] - b["prompt_tokens"] for c, b in pairs) / len(pairs),
                equal_token_strict_delta=interval["point"] if interval else None,
                equal_token_ci95_lower=ci[0] if ci else None, equal_token_ci95_upper=ci[1] if ci else None))
    require(panel["metrics"] == {track: arms["closure"] for track, arms in panel["packing_metrics"].items()},
            "Hotpot primary packing metrics differ from the audited arms")
    return dict(evidence=evidence, evidence_arms=rows, evidence_comparisons=contrasts)


def campaign_report(run, out, registration=None, *, historical_analysis=False, claim_approval=None, claim_approval_sha256=None,
                    primary_inputs=None):
    run, out = Path(run), Path(out)
    quick_plan = run / "plan.json"
    if quick_plan.is_file():
        require(read(quick_plan).get("purpose") != "development_only",
                "quick development evidence must use the quick report")
    matrix = read(run / "matrix.json")
    require(len({row["id"].casefold() for row in matrix}) == len(matrix), "duplicate campaign benchmark receipt")
    artifacts = audit_stage_artifacts(run, matrix)
    matrix = [row for row in matrix if row["id"] != "Report"]
    expected = {row["id"]: row for row in matrix}
    if census := artifacts.get("Prepared-Census"):
        require("Prepare" in artifacts and read(artifacts["Prepare"])["census_sha256"] == file_hash(census),
                "archived WikiFactDiff census differs from the verified split")
    if archived := artifacts.get("Registration"):
        require(registration is None or file_hash(registration) == file_hash(archived),
                "supplied registration differs from the archived run registration")
        registration = archived
    out.mkdir(parents=True)
    figures = out / "exhibits"
    figures.mkdir()
    summary = dict(benchmarks={key: row["status"] for key, row in expected.items()}, tables={}, primary=None)
    if "B06-Controlled" in expected or any(key.startswith("Dev-") for key in expected):
        summary.update(scope="exploratory_development", independent_review=False,
                       deferred=[key for key, row in expected.items() if row["status"] == "deferred"])
        panels, comparisons = [], []
        totals = defaultdict(Counter)
        paired = defaultdict(Counter)
        for stage, path in artifacts.items():
            if not stage.startswith("Dev-") or expected[stage]["status"] != "complete/audited":
                continue
            panel = read(path)
            require(panel.get("purpose") == "development_only", "wrong scope for development receipt")
            row = dict(stage=stage, receipt=expected[stage]["artifact"], seconds=panel["elapsed_seconds"])
            for key in ("queries", "timed_queries", "histories", "offered", "groups", "harms", "strict_labeled", "split", "corpus",
                        "metrics", "integrity", "toggle_effects", "retrieval_retry_interaction"):
                if key in panel:
                    value = panel[key]
                    row[key] = encode(value).decode() if isinstance(value, (dict, list)) else value
            panels.append(row)
            if stage.startswith("Dev-Reuse"):
                reuse_pairs(panel["cells"], paired)
            if stage.startswith("Dev-B07-") and budget_stop(expected.get(stage.replace("Dev-B07-", "Dev-Reuse-"), {})):
                continue  # Keep the raw receipt, exclude a cutoff tail from matched totals.
            for cell in panel.get("cells", []):
                comparisons.append(dict(stage=stage, cell=cell["key"], block=cell["block"]) | cell["load"])
                if stage.startswith(("Dev-B07", "Dev-Reuse")) and "rows" in cell:
                    key = (stage.split("-")[1], cell["arm"], cell["seed"])
                    totals[key].update(offered=cell["offered"], successes=cell["successes"],
                                       reader_calls=sum(r["used"].get("reader_calls", 0) for r in cell["rows"]),
                                       published=sum(r["published"] for r in cell["rows"]),
                                       unknown_labels=sum(r["ambiguous"] for r in cell["rows"]))
        if panels:
            summary["tables"]["development_panels"] = panels
        if comparisons:
            summary["tables"]["development_cells"] = comparisons
        if paired:
            summary["tables"]["development_pairs"] = [
                dict(seed=seed, candidate=candidate, baseline=base, **counts,
                     success_delta=(counts["wins"] - counts["losses"]) / counts["offered"])
                for (seed, candidate, base), counts in sorted(paired.items())]
        if totals:
            summary["tables"]["development_methods"] = [
                dict(panel=card, arm=arm, seed=seed, **counts,
                     success_fraction=counts["successes"] / counts["offered"])
                for (card, arm, seed), counts in sorted(totals.items())]
    design = read(registration) if registration else {}
    if design:
        summary["registration_sha256"] = file_hash(registration)
        if "power" in design:
            summary["power"] = design["power"]
    if any("artifact_scope" in row for row in matrix):
        summary["tables"]["stages"] = [dict(row, argv=encode(row.get("argv", [])).decode("utf-8")) for row in matrix]
    pilot = run / "B02"
    pilot_complete = expected.get("B02-Audit", {}).get("status") == "complete/audited"
    if pilot_complete or ((pilot / "inputs").is_dir() and (pilot / "pilot-plan.json").is_file()):
        public_vm = summary.get("scope") == "exploratory_development" and read(pilot / "pilot-plan.json").get("public_vm")
        progress = audit_pilot(pilot / "inputs", pilot, require_full=pilot_complete and not public_vm)
        if public_vm and pilot_complete:
            require(progress["status"] == "complete/audited" and progress["distinct_units"] in (16, 32, 128),
                    "VM pilot did not replay completely")
        summary["tables"]["pilot_cells"] = progress.pop("cells")
        summary["tables"]["pilot_progress"] = [progress]
    calibration = run / "Calibration"
    calibration_complete = expected.get("Calibration", {}).get("status") == "complete/audited"
    if calibration_complete or (calibration / "plan.json").is_file():
        result = calibration_report(calibration)
        require(not calibration_complete or (result["status"] == "complete/audited" and result["full_cohort"]),
                "completed calibration is missing its audited 512-group cohort")
        summary["tables"]["calibration"] = [result]
    cases = []
    verified = defaultdict(dict)
    for card in ("B07", "B09", "B10", "B11", "B12"):
        base = run / card
        planned = base / "grid.json"
        complete = expected.get(card, {}).get("status") == "complete/audited"
        require(not complete or (planned.is_file() and (base / "receipt.json").is_file()),
                f"completed benchmark lacks its grid or receipt: {card}")
        if not planned.is_file():
            continue
        grid = read(planned)
        keys = [spec["key"] for spec in grid]
        require(len(keys) == len({key.casefold() for key in keys})
                and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", key) and not key.endswith(".") for key in keys),
                f"invalid or duplicate cell key for {card}")
        if card == "B07" and design and "primary_repeats" in design["expected"]:
            verify_primary_grid(grid, design)
        if design and card in ("B09", "B10", "B11"):
            registration_sha = digest(encode(design))
            for spec in grid:
                model = spec["model"]
                if spec["worker"] == "alternate":
                    model_matches = (card == "B11" and spec["settings"]["changed_role"] in ("reader", "reranker")
                                     and model["manifest_sha256"] == design["secondary"]["alternate_manifest_sha256"])
                else:
                    model_matches = spec["worker"] == "registered" and model == design["model"]
                require(spec["registration_sha256"] == registration_sha and model_matches,
                        f"secondary grid does not match frozen registration: {card}")
        for spec in grid:
            directory = base / spec["key"]
            sealed = directory / "sealed.json"
            row = dict(card=card, key=spec["key"], planned=len(spec["demands"]), status="planned")
            if sealed.is_file():
                receipt = read(sealed)
                require(receipt["status"] == "complete/audited"
                        and receipt["files"].keys() == {"inputs.json", "trace.json", "audit.json"}
                        and digest(encode(spec)) == receipt["inputs_sha256"] == receipt["files"]["inputs.json"]
                        and all(file_hash(directory / name) == sha for name, sha in receipt["files"].items()),
                        f"release audit digest differs for {card}/{spec['key']}")
                row.update(status="complete/audited", sha256=file_hash(sealed))
                score_path = directory / "score.json"
                if score_path.exists():
                    score = read(score_path)
                    offered = {item["id"] for item in spec["demands"]}
                    require(score["offered"] == row["planned"] == len(score["rows"]) == len(offered)
                            and offered == {item["id"] for item in score["rows"]}
                            and all(type(item["success"]) is bool for item in score["rows"])
                            and score["successes"] == sum(item["success"] for item in score["rows"]),
                            f"score denominator does not reconcile for {spec['key']}")
                    row.update(successes=score["successes"], offered=score["offered"], score_sha256=file_hash(score_path))
                    verified[card][spec["key"]] = spec, score, row["sha256"]
                else:
                    row["status"] = "sealed_unscored"
            elif directory.exists():
                row.update(status="incomplete", **partial_terminals(directory, spec))
            cases.append(row)
        require(not complete or len(verified[card]) == len(grid) > 0,
                f"completed benchmark has an incomplete grid: {card}")
    summary["cells"] = len(cases)
    table(figures / "cells.csv", cases)

    primary = run / "B07" / "receipt.json"
    if claim_approval is not None or claim_approval_sha256 is not None:
        require(primary.is_file() and design and not historical_analysis and primary_inputs is not None,
                "claim approval requires a current B07 report with independent replay from frozen inputs")
    if primary.is_file():
        cells = scored_receipt(primary, verified["B07"])
        require(len(cells) == sum(row["card"] == "B07" for row in cases), "primary planned grid is incomplete")
        if design:
            require(all(spec["registration_sha256"] == digest(encode(design)) for spec, _, _ in verified["B07"].values())
                    and sum(cell["offered"] for cell in cells) == design["expected"]["primary_demands"],
                    "primary grid does not match frozen registration")
        if primary_inputs is not None:
            require(design and "data" in design, "primary score replay needs the original frozen registration")
            replay_primary_scores(primary.parent, verified["B07"], design, primary_inputs)
        if not historical_analysis:
            summary["primary_replay"] = "PASS" if primary_inputs is not None else "UNVERIFIABLE"
        primary_spec = design.get("primary", {})
        measure_cuda = design.get("model", {}).get("device") == "cuda"
        cells = primary_observations(primary.parent, cells, verified["B07"], measure_cuda=measure_cuda,
                                     historical_analysis=historical_analysis)
        eligible = (design.get("inference") == "superiority_then_efficiency_then_transfer" and
                    (design.get("power", {}).get("status") != "inconclusive" if historical_analysis else
                     design.get("power", {}).get("powered") is True and design.get("unknown_overlap") == [] and primary_inputs is not None))
        support = primary_spec.get("decision_support") or {}
        analysis = "historical-v1" if historical_analysis else support.get("decision_rule", PRIMARY_ANALYSIS)
        summary["primary"] = paired_primary(cells, draws=primary_spec.get("bootstrap_draws", 10_000),
                                           seed=primary_spec.get("bootstrap_seed", 20261201),
                                           mixture=primary_spec.get("mixture"), point_gain=primary_spec.get("point_gain", 0.03),
                                           efficiency=primary_spec.get("efficiency"),
                                           analysis=analysis, decision_support=support, claim_resolution=eligible)
        if not historical_analysis:
            result = summary["primary"]
            subject = dict(claim_id="B07-C-B-v1", analysis=analysis, scope=["B07"],
                           source_revision=design.get("code_revision"), registration_sha256=summary.get("registration_sha256"),
                           evidence_sha256=digest(encode([file_hash(primary.parent / "grid.json"),
                               [[key, file_hash(primary.parent / key / "sealed.json"), digest(encode(score))]
                                for key, (_, score, _) in sorted(verified["B07"].items())]])),
                           recomputed_decision_sha256=digest(encode(result)))
            approved = verify_claim_approval(claim_approval, claim_approval_sha256, subject)
            decision = ("useful_gain" if result["useful_gain"] else "efficiency"
                        if result["efficiency"] and result["efficiency"]["supported"] else None)
            if approved is None:
                result["useful_gain"] = False
                if result["efficiency"]:
                    result["efficiency"]["supported"] = False
                result["decision_reasons"].append("independent_claim_approval_missing")
            if primary_inputs is None:
                result["decision_reasons"].append("primary_score_replay_unverified")
            status = ("OBSERVED HARM" if result["invalid_strict_certifications"] or result["semantic_harm"] else
                      "RULE PASSED" if approved and decision else "INSUFFICIENT EVIDENCE" if result["decision_reasons"] else
                      "RULE FAILED")
            summary["claim_decision"] = dict(schema=1, status=status, eligible=eligible, subject=subject,
                claim_approval_sha256=approved, decision=decision if approved else None,
                reasons=result["decision_reasons"], thresholds=dict(point_gain=primary_spec.get("point_gain", 0.03),
                    efficiency=primary_spec.get("efficiency")), counts=result["arms"], uncertainty=result["contrast"])
        rows = []
        for arm, values in summary["primary"]["arms"].items():
            matching = [cell for cell in cells if cell["arm"] == arm]
            scored = [row for cell in matching for row in cell["rows"]]
            resource = Counter()
            for row in scored:
                resource.update(row["used"])
            failure = Counter(reason for row in scored for reason in row["failures"] if row["published"])
            measured = [row["reader_cuda_stream_ns"] for row in scored]
            rows.append(dict(arm=arm, **values, strict_fraction=values["success"] / values["offered"],
                             goodput_per_second=values["success"] * NS / sum(cell["window_ns"] for cell in matching),
                             unsafe_per_offered=values["unsafe"] / values["offered"],
                             unsafe_per_publication=values["unsafe"] / values["publication"] if values["publication"] else None,
                             reader_cuda_seconds_per_offer=(sum(measured) / (NS * values["offered"])
                                                            if all(value is not None for value in measured) else None),
                             **{f"cost_per_offer_{key}": total / values["offered"] for key, total in resource.items()},
                             **{f"release_{key}": total for key, total in failure.items()}))
        summary["tables"]["primary"] = rows
        summary["tables"]["primary_strata"] = [dict(stratum=stratum, arm=arm, **counts,
                                                  strict_fraction=counts["success"] / counts["offered"])
                                              for stratum, group in summary["primary"]["strata"].items()
                                              for arm, counts in group.items()]
    elif not historical_analysis and "primary_repeats" in design.get("expected", {}) and (primary.parent / "grid.json").is_file():
        summary["tables"]["primary_partial"] = [partial_primary_bounds(primary.parent, read(primary.parent / "grid.json"),
                                                                       design["primary"].get("mixture"))]

    load = run / "B09" / "receipt.json"
    if load.is_file():
        rows = []
        expiry = defaultdict(lambda: defaultdict(list))
        for row in scored_receipt(load, verified["B09"]):
            spec, score, _ = verified["B09"][row["key"]]
            trace = read(load.parent / row["key"] / "trace.json")
            metrics = load_metrics(spec, score, trace)
            rows.append(metrics)
            expiry[metrics["arm"], metrics["deadline_multiple"]][metrics["load_multiple"]].append(
                metrics["expired_before_start"])
        require(len(rows) == sum(row["card"] == "B09" for row in cases), "load planned grid is incomplete")
        summary["tables"]["load_deadline"] = rows
        bounds = []
        for (arm, deadline), loads in sorted(expiry.items()):
            clear = [value for value, counts in loads.items() if not any(counts)]
            overflow = [value for value, counts in loads.items() if any(counts)]
            lower, upper = max(clear, default=None), min(overflow, default=None)
            bounds.append(dict(arm=arm, deadline_multiple=deadline, lowest_tested_load=min(loads),
                               highest_tested_load=max(loads), highest_load_without_expiry=lower,
                               lowest_load_with_expiry=upper,
                               consistent_bracket=lower is None or upper is None or lower < upper))
        summary["tables"]["load_expiry_bounds"] = bounds
    factorial = run / "B10" / "receipt.json"
    if factorial.is_file():
        cells = scored_receipt(factorial, verified["B10"])
        require(len(cells) == sum(row["card"] == "B10" for row in cases), "factorial planned grid is incomplete")
        settings = design.get("primary", {})
        receipt = read(factorial)
        sealed_analysis = receipt.get("factorial_analysis", "historical-v1")
        inference = dict(draws=settings.get("bootstrap_draws", 10_000), seed=settings.get("bootstrap_seed", 20261201))
        effects, interaction = factorial_contrasts(cells, analysis=sealed_analysis, **inference)
        require(effects == receipt["toggle_effects"] and interaction == receipt["retrieval_x_retry"],
                "factorial receipt differs from paired sealed scores or the frozen bootstrap")
        if sealed_analysis == "historical-v1" and not historical_analysis:
            effects, interaction = factorial_contrasts(cells, analysis=FACTORIAL_ANALYSIS, **inference)
        summary["tables"]["factorial_toggles"] = effects
        ci = interaction["ci95"] or (None, None)
        summary["tables"]["factorial_interaction"] = [dict(contrast="retrieval_x_retry", point=interaction["point"],
            ci95_lower=ci[0], ci95_upper=ci[1], clusters=interaction["clusters"],
            draws=interaction["draws"], seed=interaction["seed"])]
        if "bounds" in interaction:
            summary["tables"]["factorial_interaction"][0].update(analysis=FACTORIAL_ANALYSIS, offered=interaction["offered"],
                observed=interaction["observed"], bounds=interaction["bounds"], equal_block_bounds=interaction["equal_block_bounds"],
                leave_one_out_range=interaction["leave_one_out_range"])
    robustness = run / "B11" / "receipt.json"
    if robustness.is_file():
        cells = scored_receipt(robustness, verified["B11"])
        require(len(cells) == sum(row["card"] == "B11" for row in cases), "robustness planned grid is incomplete")
        pairs = defaultdict(dict)
        for cell in cells:
            spec, score, _ = verified["B11"][cell["key"]]
            demands = {row["id"]: row for row in spec["demands"]}
            trace = read(robustness.parent / cell["key"] / "trace.json")
            terminals = {row["id"]: row for row in trace["rows"]}
            require(len(terminals) == len(trace["rows"]) and terminals.keys() == demands.keys(),
                    "robustness trace does not reconcile the planned offers")
            for row in score["rows"]:
                demand = demands[row["id"]]
                require(row["group"] == demand["group"], "robustness score differs from planned lineage")
                group = pairs[cell["block"], cell["seed"], row["id"]]
                require(cell["arm"] not in group, "duplicate robustness pair")
                attempts = terminals[row["id"]]["attempts"]
                rank = next((i for i, pair in enumerate(attempts[0]["dense_pool"], 1)
                             if pair[0] == demand["lineage"]), None) if attempts else None
                rank_band = "not_attempted" if not attempts else ("outside_pool" if rank is None else
                             "ranks_65_100" if rank > 64 else "ranks_1_64")
                group[cell["arm"]] = demand, row, cell["key"], rank, rank_band
        arms = {cell["arm"] for cell in cells}
        require("reference" in arms and len(arms) > 1 and all(group.keys() == arms for group in pairs.values()),
                "incomplete robustness pairing")
        strata, retrieval_strata = defaultdict(Counter), defaultdict(Counter)
        witnesses = {}
        for (block, seed, identity), group in sorted(pairs.items()):
            demand, reference, reference_key, reference_rank, reference_band = group["reference"]
            for arm, (variant, result, variant_key, variant_rank, variant_band) in sorted(group.items()):
                if arm == "reference":
                    continue
                require(all(variant[key] == demand[key] for key in ("lineage", "group", "stratum", "arrival", "deadline")),
                        "robustness comparison changes the paired workload")
                delta = int(result["success"]) - int(reference["success"])
                index = arm, demand["stratum"]
                strata[index].update(pairs=1, reference_success=reference["success"], alternate_success=result["success"],
                                     wins=delta > 0, losses=delta < 0, ties=delta == 0)
                retrieval_strata[arm, reference_band, variant_band].update(pairs=1, reference_success=reference["success"],
                    alternate_success=result["success"], wins=delta > 0, losses=delta < 0, ties=delta == 0)
                if delta < 0:
                    previous = witnesses.get(index)
                    penalty = result["terminal_ns"] - reference["terminal_ns"]
                    if previous is None or penalty > previous["terminal_delta_ns"]:
                        witnesses[index] = dict(arm=arm, stratum=index[1], block=block, seed=seed, demand=identity,
                                                reference_cell=reference_key, alternate_cell=variant_key,
                                                reference_dense_rank=reference_rank, alternate_dense_rank=variant_rank,
                                                alternate_outcome=result["outcome"],
                                                alternate_failures="; ".join(result["failures"]), terminal_delta_ns=penalty)
        summary["tables"]["robustness_slices"] = [dict(arm=arm, stratum=stratum, **counts,
            yield_delta=(counts["alternate_success"] - counts["reference_success"]) / counts["pairs"])
            for (arm, stratum), counts in sorted(strata.items())]
        summary["tables"]["robustness_witnesses"] = [row for _, row in sorted(witnesses.items())]
        summary["tables"]["robustness_retrieval_slices"] = [dict(arm=arm, reference_rank=base, alternate_rank=variant,
            **counts, yield_delta=(counts["alternate_success"] - counts["reference_success"]) / counts["pairs"])
            for (arm, base, variant), counts in sorted(retrieval_strata.items())]
        tokenizer = read(robustness).get("tokenizer")
        if tokenizer:
            pin = tokenizer["alternate_manifest_sha256"]
            require({spec["model"]["manifest_sha256"] for spec, _, _ in verified["B11"].values()
                     if spec["settings"].get("changed_role") == "reader"} == {pin},
                    "alternate tokenizer differs from the B11 reader grid")
            expected = [item for item, _ in reference_prompts(robustness.parent, cells)]
            require(len(expected) == len(tokenizer["rows"]), "tokenizer panel does not cover the retained reference prompts")
            by_cap, counts = defaultdict(list), {}
            for source, row in zip(expected, tokenizer["rows"], strict=True):
                alternate_tokens = row["alternate_tokens"]
                require(row == dict(source, alternate_tokens=alternate_tokens) and type(alternate_tokens) is int
                        and alternate_tokens > 0 and counts.setdefault(source["prompt_sha256"], alternate_tokens) == alternate_tokens,
                        "alternate tokenizer count does not match the retained prompt")
                by_cap[source["cap"]].append((source["reference_tokens"], alternate_tokens))
            summary["tables"]["robustness_tokenizer"] = [dict(cap=cap, prompts=len(tokens),
                alternate_over_cap=sum(alternate > cap for _, alternate in tokens),
                mean_token_delta=sum(alternate - reference for reference, alternate in tokens) / len(tokens),
                max_alternate_tokens=max(alternate for _, alternate in tokens), alternate_manifest_sha256=pin)
                for cap, tokens in sorted(by_cap.items())]
    natural = run / "B12" / "receipt.json"
    if natural.is_file():
        rows, contrasts = natural_tables(natural.parent, scored_receipt(natural, verified["B12"]), verified["B12"], design,
                                         historical_analysis=historical_analysis)
        summary["tables"]["natural_replay"] = rows
        summary["tables"]["natural_contrast"] = contrasts
    retrieval, retrieval_slices = [], []
    for domain in ("scifact", "nfcorpus", "fiqa"):
        path = run / "B04" / domain / "receipt.json"
        if path.is_file():
            from .components import verify_beir_capture

            receipt = read(path)
            capture = verify_beir_capture(path.parent, receipt)
            retrieval.extend(dict(dataset=domain, arm=arm, queries=receipt["queries"], pool_recall=receipt.get("pool_recall"),
                                  no_positive_queries=receipt.get("no_positive_queries"),
                                  timing_profile=capture["profile"] if capture else "legacy-v1",
                                  quality_basis="offline cached-logit projection", **value)
                             for arm, value in receipt["fixtures"].items())
            groups = defaultdict(list)
            for row in receipt["rows"]:
                if "lexical_overlap" not in row:
                    continue
                rank = row["first_relevant"]
                bands = dict(dense_rank=("absent" if rank is None else "1-10" if rank <= 10 else
                                        "11-32" if rank <= 32 else "33-64" if rank <= 64 else "65-100"),
                             lexical_overlap=("none" if row["lexical_overlap"] == 0 else
                                              "below_half" if row["lexical_overlap"] < 0.5 else "at_least_half"),
                             question_length=("1-6" if row["length"] <= 6 else "7-12" if row["length"] <= 12 else "13_or_more"),
                             positives=(str(row["positives"]) if row["positives"] < 2 else "2_or_more"))
                for kind, band in bands.items():
                    groups[kind, band].append(row)
            for (kind, band), queries in sorted(groups.items()):
                for arm in sorted(receipt["fixtures"]):
                    n = len(queries)
                    retrieval_slices.append(dict(dataset=domain, slice=kind, band=band, arm=arm, queries=n,
                        pool_recall=sum(row["pool_recall"] for row in queries) / n,
                        **{key: sum(row["metrics"][arm][key] for row in queries) / n for key in ("recall", "ndcg", "mrr", "pairs")}))
    if retrieval:
        summary["tables"]["retrieval"] = retrieval
        arms = defaultdict(list)
        for row in retrieval:
            arms[row["arm"]].append(row)
        summary["tables"]["retrieval_domains"] = [dict(arm=arm, domains=len(rows),
            macro_recall=sum(row["recall"] for row in rows) / len(rows), macro_ndcg=sum(row["ndcg"] for row in rows) / len(rows),
            worst_recall_domain=min(rows, key=lambda row: row["recall"])["dataset"],
            worst_ndcg_domain=min(rows, key=lambda row: row["ndcg"])["dataset"],
            efficient_on_all_three=(len(rows) == 3 and all(row.get("efficient_quality_preservation", False) for row in rows))
                if arm in ("prefix", "probe68") else None) for arm, rows in sorted(arms.items())]
    if retrieval_slices:
        summary["tables"]["retrieval_slices"] = retrieval_slices
    packing = run / "B05"
    if (packing / "receipt.json").is_file():
        summary["tables"].update(hotpot_report(packing, legacy_partial=expected.get("B05", {}).get("status") == "partial"))
    musique = run / "B05-MuSiQue"
    if (musique / "receipt.json").is_file():
        summary["tables"]["musique_sufficiency"] = [musique_report(musique)]
    verification = run / "B06" / "receipt.json"
    if verification.is_file():
        receipt = read(verification)
        reviewed = "natural_inference_sha256" in receipt
        if reviewed:
            verify_reviewed_correction(verification.parent, receipt)
        confirmation, risk = [], []
        if "by_track" in receipt:
            require(receipt["cases"] == len(receipt["rows"])
                    and receipt["by_track"].keys() == {row["track"] for row in receipt["rows"]},
                    "confirmation coverage differs from retained proposals")
        for track, arms in receipt.get("by_track", {"combined": receipt["totals"]}).items():
            if "by_track" in receipt:
                require(arms == confirmation_totals([row for row in receipt["rows"] if row["track"] == track],
                                                    reviewed=reviewed),
                        "confirmation totals differ from retained proposals and decisions")
            for arm, item in arms.items():
                confirmation.append(dict(track=track, arm=arm, harm=item["harm"], repair=item["repair"],
                    correct_starts=item["correct_starts"], faulty_starts=item["faulty_starts"], offered=item.get("offered"),
                    correct_publications=item.get("correct_publications"), wrong_publications=item.get("wrong_publications"),
                    work_per_repair=item.get("work_per_repair"), elapsed_ns=item.get("elapsed_ns"),
                    **{key: item[key] for key in ("precision", "refusals") if key in item},
                    **{f"count_{key}": value for key, value in item["transitions"].items()},
                    **{f"false_approval_{key}": value for key, value in item.get("false_approvals_by_perturbation", {}).items()},
                    **{f"semantic_{key}": value for key, value in item.get("semantic_confusion", {}).items()},
                    **{f"used_{key}": value for key, value in item["used"].items()}))
                risk.extend(dict(track=track, arm=arm, **row) for row in item.get("threshold_risk", []))
        summary["tables"]["confirmation"] = confirmation
        if risk:
            summary["tables"]["confirmation_risk"] = risk
        timed = defaultdict(Counter)
        trace_directory = verification.parent / "timed-traces"
        for row in receipt.get("rows", []):
            if "timed" not in row:
                continue
            labels = {encode(item): correct for item, correct in zip(row["candidates"], row["proposal_labels"], strict=True)}
            records = read(trace_directory / (digest(encode(row["id"])) + ".public.json"))
            require({item["arm"] for item in row["timed"]} == {"ordinary", "recheck"} and len(row["timed"]) == 2,
                    "timed confirmation does not cover both matched arms")
            for item in row["timed"]:
                filename = digest(encode([row["id"], item["arm"]])) + ".json"
                trace_path = trace_directory / filename
                require(item["trace"] == filename and item["sha256"] == file_hash(trace_path), "timed confirmation trace differs")
                retained = read(trace_path)
                spec, trace = retained["inputs"], retained["trace"]
                require(spec["corpus_sha256"] == digest(encode(records))
                        and spec["demands"][0]["id"] == row["id"] and spec["arm"]["recheck"] == (item["arm"] == "recheck")
                        and audit_trace(trace, spec["demands"], spec["events"], spec["arm"], spec["caps"]) == retained["audit"],
                        "timed confirmation differs from its retained audit")
                audit_inference(trace, spec, records)
                decision = timed_decision(trace, labels)
                require(all(item[key] == value for key, value in decision.items()), "timed confirmation score differs")
                timed[item["arm"]].update(offered=1, published=decision["published"], elapsed_ns=decision["elapsed_ns"],
                    correct_publications=decision["final_correct"] is True, wrong_publications=decision["final_correct"] is False,
                    needs_adjudication=decision["needs_adjudication"], **{f"outcome_{decision['outcome']}": 1},
                    **{f"used_{key}": value for key, value in decision["used"].items()})
        if timed:
            summary["tables"]["confirmation_timed"] = [dict(arm=arm, **counts) for arm, counts in sorted(timed.items())]
    transfer, version_routes, upstream_versionrag, transfer_pairs, original_coordinates = [], [], [], [], []
    for card in ("B08a-Software", "B08a-Legal", "B08b"):
        path = run / card / "receipt.json"
        if not path.exists():
            grid_path = path.with_name("public-grid.json")
            if grid_path.is_file():
                grid = read(grid_path)
                arms = ("B", "C") if card == "B08b" else ("B", "C", "version_hint_hybrid", "no_version_filter", "local_version_graph")
                roster = {(identity, track, arm) for identity in grid["scope"] for track in ("static", "stream") for arm in arms}
                require(roster == {tuple(cell) for cell in grid["cells"]} and len(roster) == len(grid["cells"]),
                        "incomplete planned transfer grid")
                pending = [dict(id=identity, track=track, arm=arm, strict=None,
                                group=grid["scope"][identity].get("group", identity)) for identity, track, arm in grid["cells"]]
                transfer_pairs.extend(dict(dataset=card, status="PARTIAL", **row) for row in scoped_transfer_pairs(pending))
            continue
        receipt = read(path)
        sealed_transfer = False
        if "strict_offers" in receipt:
            plan = read(path.with_name("transfer-plan.json"))
            expected_rows = {(identity, track, arm) for identity in plan["selected"]
                             for track in ("static", "stream") for arm in plan["arms"]}
            actual_rows = {(row["id"], row["track"], row["arm"]) for row in receipt["rows"]}
            require(expected_rows == actual_rows and len(receipt["rows"]) == len(expected_rows)
                    and receipt["annotation_sha256"] == plan["annotation_sha256"], f"incomplete transfer plan for {card}")
            sealed_transfer = "inference_sha256" in receipt or "inference_sha256" in plan or (
                path.parent / "transfer-inference.json").is_file()
            if sealed_transfer:
                verify_transfer_inference(path.parent, receipt, plan)
            projection = None
            original_path = path.with_name("original-citations.json")
            if "original_citations_sha256" in receipt or original_path.is_file():
                raw = original_path.read_bytes()
                require(sealed_transfer and card != "B08b" and digest(raw) == receipt.get("original_citations_sha256"),
                        "VersionQA original citation projection changed")
                projection = read_json(raw)
                originals = {(row["id"], row["track"], row["arm"]): row for row in projection["publications"]}
                statuses = Counter()
                authority_statuses = Counter()
                require(type(projection["schema"]) is int and projection["schema"] in (1, 2)
                        and projection["schema"] == receipt.get("original_citation_schema", 1)
                        and len(originals) == len(projection["publications"]), "invalid VersionQA original citation grid")
            if plan.get("oracle_sha256"):
                oracle = receipt["oracle"]
                require([row["id"] for row in oracle] == plan["selected"]
                        and all(0 <= row["oracle_support"] <= row["oracle_sessions"] for row in oracle),
                        "LongMemEval oracle differs from the matched history cohort")
                summary["tables"]["history_oracle_bound"] = oracle
            for row in receipt["rows"]:
                filename = "traces/" + digest(encode([row["id"], row["track"], row["arm"]])) + ".json"
                retained = path.parent / filename
                require(row["trace_path"] == filename and file_hash(retained) == row["trace_sha256"],
                        f"transfer trace differs for {card}/{row['id']}")
                if sealed_transfer or row["arm"] == "local_version_graph":
                    terminal, = read(retained)["rows"]
                if sealed_transfer:
                    identity = (digest(encode(["longmemeval-public-v1", row["id"]])) if card == "B08b" else row["id"])
                    strict = row["strict"]
                    require(terminal["id"] == identity and row["published"] is (terminal["artifact"] is not None)
                            and (strict is None or type(strict["success"]) is bool and (not strict["success"] or row["published"])),
                            "transfer endpoint contradicts its sealed release trace")
                if row["arm"] == "local_version_graph":
                    attempts = terminal["attempts"]
                    require(row["version_graph"] == (attempts[-1].get("version_graph") if attempts else None),
                            "version routing differs from its retained attempt")
                if projection is not None and row["published"]:
                    projected = originals.pop((row["id"], row["track"], row["arm"]), None)
                    require(projected is not None and projected["trace_sha256"] == row["trace_sha256"],
                            "VersionQA original projection differs from the sealed publication")
                    artifact = read_json(terminal["artifact"])
                    require(len(projected["citations"]) == len(artifact["citations"]),
                            "VersionQA original projection omits a published citation")
                    for span, original in zip(artifact["citations"], projected["citations"], strict=True):
                        if original["status"] == "exact":
                            start, end = original["codepoints"]
                            first, last = original["bytes"]
                            require(all(type(offset) is int for offset in (start, end, first, last))
                                    and original["revision"] == span["revision"] and 0 <= start < end and 0 <= first < last
                                    and end - start == len(span["text"]) and last - first == len(span["text"].encode("utf-8")),
                                    "VersionQA original projection contradicts its published subspan")
                        else:
                            require(original["status"] == "UNKNOWN" and original["reason"], "invalid original citation status")
                        statuses[original["status"]] += 1
                        if projection["schema"] == 2:
                            authority = original["authority"]
                            require((authority["status"] == "bound" and authority["lineage"] and authority["source_group"]
                                     and authority["effective_at"] is None and authority["time_basis"] in
                                     ("source_snapshot_without_provision_commencement", "version_only_without_release_date"))
                                    or (authority["status"] == "UNKNOWN" and authority["reason"]),
                                    "invalid VersionQA original source lineage")
                            authority_statuses[authority["status"]] += 1
                        original_coordinates.append(dict(dataset=card, id=row["id"], track=row["track"], arm=row["arm"],
                                                         mapping_sha256=projection["mapping_sha256"], **original))
            if projection is not None:
                require(not originals and projection["citation_status"] == dict(statuses),
                        "VersionQA original citation totals differ from the sealed publications")
                if projection["schema"] == 2:
                    authority_sha = projection["authority_catalog_sha256"]
                    require(len(authority_sha) == 64 and set(authority_sha) <= set("0123456789abcdef")
                            and projection["authority_status"] == dict(authority_statuses),
                            "VersionQA source lineage totals differ from the sealed publications")
            if upstream := receipt.get("published_versionrag"):
                directory = path.parent
                source, gold = directory / "published-versionrag.json", directory / "published-versionrag-gold.json"
                require(file_hash(source) == plan["published_versionrag_sha256"]
                        and file_hash(gold) == plan["published_gold_sha256"], "VersionRAG comparison inputs changed")
                truth = read(gold)
                queries = read(directory / "public-questions.json")
                require([query["id"] for query in queries] == plan["selected"]
                        and upstream == published_versionrag(source.read_bytes(), plan["raw_files"], truth["answers"], queries, truth["audited"]),
                        "VersionRAG comparison changed during report replay")
                groups = defaultdict(list)
                for row in upstream["rows"]:
                    groups[row["category"]].append(row)
                for category, observations in sorted(groups.items()):
                    reviewed = [row for row in observations if row["released_reference_audit"] == "correct"]
                    transport = upstream.get("transport", {})
                    upstream_versionrag.append(dict(dataset=card, category=category, matched_questions=len(observations),
                        native_exact=sum(row["native_normalized_exact"] for row in observations),
                        author_reviewed=len(reviewed), author_reviewed_exact=sum(row["native_normalized_exact"] for row in reviewed),
                        generation_model=upstream["models"]["generation"], embedding_model=upstream["models"]["embeddings"],
                        **{key: transport[key] for key in ("receipt_sha256", "indexed_originals", "index_logged_calls",
                            "index_logged_input_tokens", "index_logged_output_tokens") if key in transport},
                        index_ns=upstream["index_ns"], **{key: sum(row[key] for row in observations)
                        for key in ("wall_ns", "input_tokens", "output_tokens")}))
        strata = defaultdict(list)
        for row in receipt["rows"]:
            strata[row["track"], row["arm"], row["category"]].append(row)
        for (track, arm, category), rows in sorted(strata.items()):
            scored = [item["strict"] for item in rows if item["strict"] is not None]
            reviewed = [row for row in rows if row.get("released_reference_audit") == "correct"]
            native = [row for row in rows if row["native_normalized_exact"] is not None]
            wrong_version = [row["wrong_version"] for row in rows if row.get("wrong_version") is not None]
            answerability = [row for row in rows if "strict_offers" in receipt and type(row.get("answerable")) is bool]
            predicted = sum(bool(row["abstained"]) for row in answerability)
            unanswerable = sum(not row["answerable"] for row in answerability)
            correct_abstentions = sum(row["abstained"] and not row["answerable"] for row in answerability)
            recall = {}
            for field in ("session_recall", "session_recall_before_deadline", "native_turn_recall", "turn_recall"):
                known = [row[field] for row in rows if row.get(field) is not None]
                recall[field] = sum(known) / len(known) if known else None
                recall[f"{field}_offers"] = len(known)
            routed = defaultdict(list)
            for row in rows:
                if route := row.get("version_graph"):
                    routed[route["intent"]].append(route)
            for intent, matches in sorted(routed.items()):
                version_routes.append(dict(dataset=card, track=track, category=category, intent=intent, offers=len(matches),
                    routed_chunks=sum(row["routed_chunks"] for row in matches), routing_ns=sum(row["routing_ns"] for row in matches),
                    change_pairs=sum(row["change_pairs"] for row in matches)))
            replication = [row for row in rows if row.get("replication")]
            transfer.append(dict(dataset=card, track=track, arm=arm, category=category, offered=len(rows),
                                 known_groups=len({row["group"] for row in rows if row["group"]}),
                                 native_offers=len(native), native_exact=sum(row["native_normalized_exact"] for row in native),
                                 author_reviewed_count=len(reviewed),
                                 author_reviewed_exact=sum(row["native_normalized_exact"] is True for row in reviewed),
                                 version_assessed=len(wrong_version), wrong_version_citations=sum(wrong_version),
                                 abstention_offers=len(answerability), predicted_abstentions=predicted,
                                 unanswerable=unanswerable, correct_abstentions=correct_abstentions,
                                 abstention_precision=correct_abstentions / predicted if predicted else None,
                                 abstention_recall=correct_abstentions / unanswerable if unanswerable else None,
                                 replication_offers=len(replication),
                                 replication_native_offers=sum(row["native_normalized_exact"] is not None for row in replication),
                                 replication_native_exact=sum(row["native_normalized_exact"] is True for row in replication),
                                 strict_labeled=len(scored), strict_successes=sum(row["success"] for row in scored),
                                 cited_support_complete=sum(row.get("complete") is True for row in scored), **recall))
        if sealed_transfer:
            transfer_pairs.extend(dict(dataset=card, status="DESCRIPTIVE", **row) for row in scoped_transfer_pairs(receipt["rows"]))
            continue
        pairs = defaultdict(dict)
        for row in receipt["rows"]:
            if row["arm"] in ("B", "C") and row["strict"] is not None:
                pairs[row["track"], row["id"]][row["arm"]] = row
        for track in sorted({track for track, _ in pairs}):
            matched = [arms for (kind, _), arms in pairs.items() if kind == track]
            require(all(arms.keys() == {"B", "C"} and arms["B"]["group"] == arms["C"]["group"] for arms in matched),
                    "transfer strict results do not match the paired offers")
            sample = [dict(block=arms["C"]["group"], weight=1,
                           delta=int(arms["C"]["strict"]["success"]) - int(arms["B"]["strict"]["success"])) for arms in matched]
            if all(row["block"] for row in sample):
                interval = bootstrap_cluster(sample)
                ci = interval["ci95"] if interval["clusters"] > 1 else None
                transfer_pairs.append(dict(dataset=card, track=track, matched=len(sample), independent_groups=interval["clusters"],
                    strict_delta=interval["point"], lower95=ci[0] if ci else None, upper95=ci[1] if ci else None))
    if transfer:
        summary["tables"]["transfer"] = transfer
    if transfer_pairs:
        summary["tables"]["transfer_paired"] = transfer_pairs
    if version_routes:
        summary["tables"]["local_version_graph"] = version_routes
    if original_coordinates:
        summary["tables"]["versionqa_original_coordinates"] = original_coordinates
    if upstream_versionrag:
        summary["tables"]["published_versionrag"] = upstream_versionrag
    for name, rows in summary["tables"].items():
        table(figures / f"{name}.csv", rows)
    if any(summary["tables"].get(key) for key in ("load_deadline", "retrieval", "evidence")):
        from .plots import render_tables
        render_tables(summary["tables"], figures)
    summary["exhibit_sha256"] = {path.name: file_hash(path) for path in sorted(figures.iterdir())}
    write_json(out / "summary.json", summary)
    return {"benchmarks": summary["benchmarks"], "cells": len(cases), "exhibits": sorted(summary["tables"])}
