"""Optional B12 paired natural-timing replays from independently labeled revision traces."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from random import Random
import re
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .cells import materialize_cell, score_cell, seal
from .data import file_hash, valid_citation, validate_source
from .pilot import SEEDS, quantile
from .replay import NS
from .serve import ARMS
from .statistics import PRIMARY_ANALYSIS, paired_primary


def timestamp(value):
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value),
            "natural replay timestamps must use provider UTC seconds")
    return datetime.fromisoformat(value)


def natural_grid(dataset, labels, registration, public_sha):
    require(dataset["provenance"] and dataset["frame"] and dataset["capture_policy"] and dataset["trace_blocks"],
            "B12 needs a predeclared sampling frame, capture policy and trace blocks")
    excluded = dataset["excluded_revisions"]
    require(re.fullmatch(r"[a-f0-9]{64}", dataset["renderer_sha256"]) and isinstance(excluded, dict)
            and all(row["reason"] for row in excluded.values()),
            "B12 needs revision renderer and exclusion receipts")
    acceleration = dataset["acceleration"]
    require(type(acceleration) is int and acceleration > 1, "invalid registered acceleration")
    deadline = registration["primary"]["deadline_ns"]
    require(type(deadline) is int and deadline > 0, "invalid registered natural replay deadline")
    seeds = registration.get("seeds", SEEDS)
    require(len(seeds) == len(set(seeds)) == 3, "natural replay requires three paired repeats")
    design_hash = digest(encode(registration))
    grid, block_records = [], {}
    all_demands, page_blocks, group_blocks = set(), {}, {}
    for block in dataset["trace_blocks"]:
        name = block["id"]
        require(re.fullmatch(r"[a-z0-9]+", name) and name not in block_records, "invalid or duplicate natural block")
        origin, end = (timestamp(block[key]) for key in ("origin_timestamp", "end_timestamp"))
        require(origin < end and block["demands"], "empty natural replay window or demand list")
        window = (end - origin) // timedelta(seconds=1) * NS
        records = block_records[name] = block["records"]
        current, archive, versions = {}, {}, defaultdict(set)
        for record in records:
            validate_source(record)
            page, revision = record["source_id"], record["revision"]
            require(page not in current and timestamp(record["effective_at"]) <= origin,
                    "B12 baseline must contain one revision per page as of the window start")
            current[page] = record
            archive[page, revision] = record
            versions[page].add(revision)
        require(len(current) >= 100, "B12 needs at least 100 visible pages per block for matched reranking")
        events, event_ids = [], set()
        for event in block["events"]:
            record = event["record"]
            validate_source(record)
            page, revision = record["source_id"], record["revision"]
            at = timestamp(event["source_timestamp"])
            arrival = (at - origin) // timedelta(seconds=1) * NS
            require(origin <= at < end and record["effective_at"] == event["source_timestamp"]
                    and str(event["revision_id"]) == revision and (page, revision) not in archive
                    and event["id"] not in event_ids and event.get("arrival", arrival) == arrival,
                    "natural edit differs from its immutable provider revision or timestamp")
            require(page in current and current[page]["effective_at"] < record["effective_at"],
                    "natural edits must advance the captured page history")
            require(page_blocks.setdefault(page, name) == name, "natural edited page crosses trace blocks")
            require(not events or events[-1]["arrival"] <= arrival, "natural edit sequence is out of timestamp order")
            parent = str(event["parent_id"])
            skipped = set()
            while parent != current[page]["revision"]:
                omission = excluded.get(parent)
                require(omission and omission["source_id"] == page and parent not in skipped,
                        "natural edit parent is missing from the captured history and exclusions")
                skipped.add(parent)
                parent = str(omission["parent_id"])
            events.append(dict(event, arrival=arrival))
            event_ids.add(event["id"])
            current[page] = archive[page, revision] = record
            versions[page].add(revision)
        stable = {item: archive[item, next(iter(revisions))] for item, revisions in versions.items() if len(revisions) == 1}
        stable_visible = {(item, record["revision"]): record for item, record in stable.items()}
        for demand in block["demands"]:
            key = demand["id"]
            require(set(demand) == {"id", "group", "question", "arrival"}
                    and key not in all_demands and type(demand["arrival"]) is int and 0 <= demand["arrival"] < window
                    and demand["group"] and demand["question"].strip(), "invalid or duplicate natural demand")
            all_demands.add(key)
            require(group_blocks.setdefault(demand["group"], name) == name, "natural lineage crosses trace blocks")
            if labels is None:
                continue
            oracle = labels[key]
            page = oracle["reference_source"]
            annotators = oracle["provenance"]["annotators"]
            require(isinstance(annotators, list) and all(isinstance(a, str) and a.strip() for a in annotators)
                    and len(set(annotators)) >= 2, "natural labels need two distinct annotator IDs")
            require(page_blocks.setdefault(page, name) == name,
                    "natural bootstrap page or lineage crosses trace blocks")
            require(page in versions and oracle["by_revision"].keys() == versions[page],
                    "natural labels must cover every replayed revision of the reference page")
            for revision, label in oracle["by_revision"].items():
                visible = stable_visible | {(page, revision): archive[page, revision]}
                require(isinstance(label["aliases"], list) and label["aliases"]
                        and all(isinstance(alias, str) and alias.strip() for alias in label["aliases"])
                        and isinstance(label["support_sets"], list) and label["support_sets"]
                        and all(isinstance(spans, list) and spans and all(valid_citation(span, visible) for span in spans)
                                for spans in label["support_sets"]),
                        "natural answer support must match the reference revision or stable public evidence")

        for mode, scale in (("natural", 1), ("accelerated", acceleration)):
            demands = [row | {"arrival": row["arrival"] // scale, "deadline": row["arrival"] // scale + deadline}
                       for row in block["demands"]]
            scheduled_edits = [row | {"arrival": row["arrival"] // scale} for row in events]
            for seed in seeds:
                order = ["B", "C"]
                Random(seed).shuffle(order)
                for arm in order:
                    arm_spec = ARMS[arm] | {"retrieval": registration["primary"]["fixed"]} if arm == "B" else ARMS[arm]
                    grid.append(dict(key=f"{mode}-{name}-{seed}-{arm}", block=name, mode=mode, seed=seed, arm_name=arm,
                                     arm=arm_spec, demands=demands, events=scheduled_edits, caps=registration["caps"],
                                     corpus_sha256=digest(encode(records)), source_manifest_sha256=public_sha,
                                     source_window_ns=window // scale, registration_sha256=design_hash))
    require(0 < len(all_demands) <= 100 and (labels is None or all_demands == labels.keys()),
            "natural cohort and independent labels differ")
    return grid, block_records


def natural_label(labels):
    def label(demand, latest, _):
        oracle = labels[demand["id"]]
        revision = latest[oracle["reference_source"]]["revision"]
        return dict(oracle["by_revision"][revision], provenance=oracle["provenance"])
    return label


def attribution_pin(dataset):
    provenance = dataset["provenance"]
    return provenance.get("source_manifest_sha256") if isinstance(provenance, dict) else None


def natural_panel(public, truth, registration, out, serving, *, source_manifest=None, review_manifest=None):
    require(registration["status"] == "frozen" and serving.worker.provenance == registration["model"],
            "natural replay needs the frozen model and registration")
    public_path = Path(public)
    public = public_path.read_bytes()
    require(registration["natural"]["public_sha256"] == digest(public), "natural public inputs differ from the frozen registration")
    dataset = read_json(public)
    grid, block_records = natural_grid(dataset, None, registration, digest(public))
    inputs = {"source-public.json": public, "source-registration.json": encode(registration)}
    if review_pin := registration.get("natural_review_sha256"):
        require(review_manifest is not None, "B12 frozen study needs its reviewed import manifest")
        review = review_manifest.read_bytes()
        require(digest(review) == review_pin, "natural review import differs from the frozen digest")
        inputs["source-review.json"] = review
    if pin := attribution_pin(dataset):
        if source_manifest is None and review_manifest is not None:
            source_manifest = review_manifest.parent / "development-attribution.json"
        manifest = Path(source_manifest) if source_manifest else public_path.parent / "capture" / "source-manifest.json"
        attribution = manifest.read_bytes()
        require(digest(attribution) == pin, "natural attribution differs from the frozen public trace")
        inputs["source-manifest.json"] = attribution
    out.mkdir(parents=True, exist_ok=True)
    for name, data in inputs.items():
        target = out / name
        if target.exists():
            require(target.read_bytes() == data, f"natural replay input changed: {name}")
        else:
            pending = out / f".{name}.{uuid4().hex}.partial"
            pending.write_bytes(data)
            pending.replace(target)
    grid_path = out / "grid.json"
    if grid_path.exists():
        require(grid_path.read_bytes() == encode(grid), "B12 grid differs from frozen trace")
    else:
        seal(out, "grid.json", grid)

    for ordinal, spec in enumerate(grid, 1):
        print(f"Progress {ordinal}/{len(grid)} {spec['key']}", flush=True)
        path = out / spec["key"]
        records = block_records[spec["block"]]
        materialize_cell(path, spec, records, serving)
    truth = Path(truth).read_bytes()
    require(registration["natural"]["truth_sha256"] == digest(truth), "natural truth differs from the frozen registration")
    labels = read_json(truth)
    natural_grid(dataset, labels, registration, digest(public))
    truth_path = out / "source-truth.json"
    if truth_path.exists():
        require(truth_path.read_bytes() == truth, "natural offline truth changed")
    else:
        pending = out / f".source-truth.{uuid4().hex}.partial"
        pending.write_bytes(truth)
        pending.replace(truth_path)

    cells = []
    label = natural_label(labels)
    for spec in grid:
        path = out / spec["key"]
        records = block_records[spec["block"]]
        score = score_cell(path, records, label)
        cells.append(dict(key=spec["key"], track=spec["mode"], arm=spec["arm_name"], seed=spec["seed"], block=spec["block"],
                          offered=score["offered"], successes=score["successes"],
                          goodput=score["goodput_per_second"], rows=score["rows"], seal_sha256=file_hash(path / "sealed.json")))
    coverage = f"a {len(labels)}-demand replication pilot; the registered full panel calls for 100 demands" if len(labels) < 100 else None
    receipt = dict(cells=cells, truth_sha256=digest(truth), trace_sha256=digest(public), coverage_reason=coverage,
                   independence="natural edit arrival timing with independently scheduled demands")
    seal(out, "receipt.json", receipt)
    return dict(cells=len(cells), offered=sum(cell["offered"] for cell in cells))


def natural_tables(directory, cells, verified, registration, *, historical_analysis=False):
    public, truth = (directory / f"source-{kind}.json" for kind in ("public", "truth"))
    frozen = read_json((directory / "source-registration.json").read_bytes())
    publication = read_json((directory / "receipt.json").read_bytes())
    require(frozen["status"] == "frozen" and (not registration or frozen == registration),
            "natural report does not match its frozen registration")
    require(frozen["natural"] == {"public_sha256": file_hash(public), "truth_sha256": file_hash(truth)}
            == {"public_sha256": publication["trace_sha256"], "truth_sha256": publication["truth_sha256"]},
            "natural report inputs do not match their frozen digests")
    if review_pin := frozen.get("natural_review_sha256"):
        require(file_hash(directory / "source-review.json") == review_pin, "natural review import differs from the frozen digest")
    dataset, labels = read_json(public.read_bytes()), read_json(truth.read_bytes())
    if pin := attribution_pin(dataset):
        require(file_hash(directory / "source-manifest.json") == pin, "natural attribution differs from the frozen public trace")
    grid, records = natural_grid(dataset, labels, frozen, publication["trace_sha256"])
    require((directory / "grid.json").read_bytes() == encode(grid) and len(cells) == len(grid),
            "retained natural grid differs from provider timestamps and the frozen design")
    paired, counts, admission, visibility = defaultdict(list), defaultdict(Counter), defaultdict(list), defaultdict(list)
    label = natural_label(labels)
    for cell in cells:
        spec, score, _ = verified[cell["key"]]
        require(cell["track"] == spec["mode"], "natural receipt changes the assigned timing track")
        path = directory / cell["key"]
        require(score_cell(path, records[spec["block"]], label, persist=False) == score,
                "natural offline score changed on regeneration")
        trace = read_json((path / "trace.json").read_bytes())
        require(trace["observation_window_ns"] >= spec["source_window_ns"], "natural replay ended before its source window")
        arm = (spec["mode"], spec["arm_name"])
        paired[spec["mode"]].append(cell)
        stats = counts[arm]
        stats.update(offered=score["offered"], strict_success=score["successes"], publications=score["published"],
                     stale_releases=score["failure_counts"].get("stale_publication", 0),
                     invalidated_attempts=0, irrelevant_invalidations=0,
                     window_ns=trace["observation_window_ns"])
        pages = {edit["id"]: edit["record"]["source_id"] for edit in spec["events"]}
        offered, accepted = {}, []
        for event in trace["history"]:
            kind = event["kind"]
            if kind == "edit_offered":
                offered[event["event"]] = event["time"]
            elif kind == "accepted":
                accepted.append(event)
                admission[arm].append(event["time"] - offered[event["event"]])
            elif kind == "applied":
                visibility[arm].append(event["time"] - offered[event["event"]])
        stats.update(offered_edits=len(offered), accepted_edits=len(accepted))
        for terminal in trace["rows"]:
            conflict = False
            for attempt in terminal["attempts"]:
                intervening = accepted[attempt["frontier"]:attempt["accepted"]]
                conflict |= any(attempt["started_at"] <= edit["time"] <= attempt["checked_at"] for edit in intervening)
                if attempt["outcome"] == "stale_frontier":
                    relevant = {labels[terminal["id"]]["reference_source"],
                                *(span["source_id"] for span in (attempt["approved"] or {}).get("citations", ()))}
                    stats.update(invalidated_attempts=1,
                                 irrelevant_invalidations=all(pages[edit["event"]] not in relevant for edit in intervening))
            stats.update(offers_with_inflight_conflict=conflict)
    rows = []
    for (track, arm), stats in sorted(counts.items()):
        timing = {}
        for prefix, values in (("edit_admission", admission[track, arm]), ("edit_visibility", visibility[track, arm])):
            for percent in (50, 95):
                timing[f"{prefix}_p{percent}_ns"] = quantile(values, percent / 100) if values else None
        rows.append(dict(track=track, arm=arm, **stats, **timing, visible_edits=len(visibility[track, arm]),
                         goodput_per_second=stats["strict_success"] * NS / stats["window_ns"],
                         stale_per_offer=stats["stale_releases"] / stats["offered"],
                         stale_per_publication=(stats["stale_releases"] / stats["publications"] if stats["publications"] else None)))
    contrasts = []
    settings = frozen["primary"]
    for mode, matches in sorted(paired.items()):
        stats = paired_primary(matches, draws=settings.get("bootstrap_draws", 10_000),
                               seed=settings.get("bootstrap_seed", 20261201), claim_resolution=False,
                               analysis="historical-v1" if historical_analysis else PRIMARY_ANALYSIS)
        interval = stats["contrast"]
        lower, upper = interval["ci95"] or (None, None)
        contrasts.append(dict(track=mode, strict_yield_delta=interval["point"], ci95_lower=lower,
                              ci95_upper=upper, independent_blocks=interval["clusters"],
                              wins=stats["wins"], losses=stats["losses"], ties=stats["ties"]))
        if not historical_analysis:
            contrasts[-1].update(analysis=PRIMARY_ANALYSIS, offered_pairs=interval["offered_pairs"],
                                 observed_pairs=interval["observed_pairs"], strict_yield_delta_bounds=interval["bounds"],
                                 equal_block_bounds=interval["equal_block_bounds"], leave_one_out_range=interval["leave_one_out_range"])
    return rows, contrasts
