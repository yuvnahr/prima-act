"""Derive redacted split schedules from public inputs without reading labels."""

from random import Random

from ..wire import digest, read_json, require
from .pilot import PILOT_ARMS, SEEDS, select_units
from .split_balance import uint
from .split_inventory import hash_json, pin


def pilot_source(path):
    raw = path.read_bytes()
    units = select_units(read_json(raw), 3)
    by_length = sorted(units, key=lambda item: (len(item["initial"]["text"]), item["id"]))
    return dict(public_sha256=digest(raw), histories=[
        dict(item=hash_json(unit["id"]), group=hash_json(unit["group"]), rank=by_length.index(unit))
        for unit in units])


def pilot_cells(source):
    histories = source["histories"]
    require(source.keys() == {"public_sha256", "histories"} and pin(source["public_sha256"])
            and len(histories) == 3 and all(row.keys() == {"item", "group", "rank"}
                and pin(row["item"]) and pin(row["group"]) and uint(row["rank"]) for row in histories)
            and all(len({row[field] for row in histories}) == 3 for field in ("group", "item"))
            and sorted(row["rank"] for row in histories) == [0, 1, 2], "invalid pilot development cohort")
    blocks = [("cold", "full100", 0)]
    for seed in SEEDS:
        arms = list(PILOT_ARMS)
        Random(seed).shuffle(arms)
        blocks.extend(("warm", arm, seed) for arm in arms)
    # audit_pilot independently recomputes this choice from the matched low-load measurements.
    blocks.extend([("saturated", "selected-fixed", 0), ("without-journal", "selected-fixed", SEEDS[0])])
    cells = []
    for index, (regime, arm, seed) in enumerate(blocks):
        items = list(histories)
        if regime in {"cold", "saturated"}:
            items.sort(key=lambda row: row["rank"])
        Random(seed).shuffle(items)
        identity = hash_json(["B02", source["public_sha256"], index, regime, arm, seed])
        cells.append(dict(id=identity, index=index, order=index, seed=seed, arm=arm, offers=[
            dict(id=hash_json([identity, item["item"], item["group"], position]), occurrence=index,
                 stratum="edited" if item["rank"] == 1 else "stable") for position, item in enumerate(items)]))
    return cells


def frame_cells(unit, blocks):
    """Keep comparison arms together and count every repeated demand in source order."""
    from collections import Counter

    from .split_inventory import TRANSFER

    cells = []
    seen = Counter()
    for index, block in enumerate(blocks):
        require(block.keys() == {"group", "order", "seed", "demands"} and pin(block["group"])
                and uint(block["seed"]) and type(block["order"]) is list and block["order"]
                and len(set(block["order"])) == len(block["order"])
                and type(block["demands"]) is list and block["demands"]
                and all(pin(item) for item in block["demands"]), "invalid approved schedule block")
        arms = block["order"]
        if unit["operation"] in TRANSFER:
            require(len(arms) >= 2, "transfer requires intact matched arms")
        if "arm" in unit["variants"]:
            require(set(arms) == set(unit["variants"]["arm"]), "incomplete comparison arm group")
        for position, arm in enumerate(arms):
            require(isinstance(arm, str) and arm and len(arm) <= 80
                    and all(c.isascii() and (c.isalnum() or c in "-_.") for c in arm), "invalid arm identifier")
            identity = hash_json([unit["label"], index, block["group"], arm, block["seed"], position])
            offers = []
            for item in block["demands"]:
                occurrence = seen[arm, item]
                seen[arm, item] += 1
                offers.append(dict(id=hash_json([identity, item, occurrence]), occurrence=occurrence, stratum=block["group"]))
            cells.append(dict(id=identity, index=index, seed=block["seed"], arm=arm, order=position, offers=offers))
    return cells


def asset_gaps(units, assets, closed, approved):
    from . import campaign, datasets
    from .split_balance import ASSET_FIELDS, integer_fields

    catalog = datasets.sources()
    gaps = []
    require(approved.keys() <= assets.keys(), "unassigned source asset declarations")
    for key, asset in assets.items():
        evidence = approved.get(key, {})
        if (evidence.keys() != {"declaration_sha256", "license_sha256", "measurement_sha256"}
                or not all(pin(value) for value in evidence.values())
                or evidence["declaration_sha256"] != hash_json(asset)):
            gaps.append(f"assets.{key}: reviewed dependency, license and measurement record")
        if not integer_fields(asset, ASSET_FIELDS) or not any(asset[field] for field in
                ("download_bytes", "expanded_bytes", "runtime_bytes", "index_bytes")):
            gaps.append(f"assets.{key}: measured nonzero footprint")
        if asset["kind"] == "index" and not (asset["depends"] and asset.get("index_bytes")):
            gaps.append(f"assets.{key}: priced index with dependency inputs")
    for unit in units.values():
        route = unit["route"]
        if route not in {campaign.BEIR_SWEEP, campaign.BEIR_WIRE}:
            continue
        keys = unit["assets"] or []
        for corpus in unit["variants"]["corpus"]:
            name = f"beir/{corpus}.zip"
            _, method, upstream, provenance = catalog[name]
            source = hash_json([name, method, upstream, provenance])
            packages = {key for key in keys if assets[key]["kind"] == "public-data"
                        and assets[key]["source_sha256"] == source
                        and approved.get(key, {}).get("license_sha256") == hash_json(provenance["license"])}
            if len(packages) != 1:
                gaps.append(f"{unit['label']}: catalog release and terms for {corpus}")
            elif not any(assets[key]["kind"] == "index" and packages <= closed[key] and any(
                    assets[dep]["kind"] == "model" for dep in closed[key]) for key in keys):
                gaps.append(f"{unit['label']}: {corpus} index derived from release and model")
    return gaps


def compile_work(units, inputs):
    from . import campaign
    from .split_balance import COST_FIELDS, integer_fields
    from .split_inventory import sweep_cells

    sources = inputs.get("sources", {})
    require(sources.keys() <= units.keys() | {"assets"}, "unknown source label")
    work = {}
    missing = []
    for label, unit in units.items():
        if unit["excluded"] or unit["phase"] == "G" and "confirmation" not in inputs.get("approval_references", {}):
            continue
        if unit["alias"]:
            work[label] = dict(covers=unit["variants"])
            continue
        row = sources.get(label, {})
        require(row.keys() <= {"assets", "observations", "frame", "exposure", "operation_sha256", "eligible"},
                f"{label}: unknown source fields")
        detail = work[label] = {}
        eligible = row.get("eligible", unit["eligible"])
        if "eligible" in row:
            detail["eligible"] = eligible
        observations = row.get("observations", {})
        costs = detail["costs"] = {}
        for side in eligible:
            sample = observations.get(side, {})
            profile = inputs["profiles"][side].get("profile_sha256")
            if not (sample.keys() == {"profile_sha256", "receipt_sha256", "costs"}
                    and pin(profile) and sample["profile_sha256"] == profile and pin(sample["receipt_sha256"])
                    and sample["costs"].keys() == set(COST_FIELDS) and integer_fields(sample["costs"], COST_FIELDS)
                    and sample["costs"]["work_ms"] > 0 and sample["costs"]["inference_ms"] <= sample["costs"]["work_ms"]
                    and sample["costs"]["reservation_ms"] >= sum(sample["costs"][field] for field in
                        ("startup_ms", "work_ms", "audit_ms", "cleanup_ms", "export_ms"))):
                missing.append(f"{label}: comparable measured costs and receipt for {side}")
            else:
                costs[side] = sample["costs"]
        if costs:
            detail["measurement_sha256"] = hash_json(observations)
        measured = unit["scope"] in {"fresh-development", "protected-capture"}
        assets = row.get("assets", [])
        if (measured and not assets) or any(key not in inputs["assets"] for key in assets):
            missing.append(f"{label}: committed input assets")
        else:
            detail["assets"] = sorted(assets)
        if row.get("exposure") != unit["scope"]:
            missing.append(f"{label}: {unit['scope']} exposure classification")
        if (unit["route"] or unit["operation"]) and not unit["replicated"]:
            if pin(row.get("operation_sha256")):
                detail["operation_sha256"] = row["operation_sha256"]
            else:
                missing.append(f"{label}: reviewed command or input binding")
        if unit["route"] == campaign.BEIR_SWEEP:
            cells = sweep_cells(unit["coordinates"])
        elif unit["route"] == "B02":
            if not inputs.get("pilot_source"):
                missing.append(f"{label}: baseline public development projection")
                continue
            cells = pilot_cells(inputs["pilot_source"])
        elif unit["cells"] is not None:
            cells = unit["cells"]
        else:
            cells = frame_cells(unit, row.get("frame", []))
            if measured and not cells:
                missing.append(f"{label}: registered group, seed, ordered arms and demands")
                continue
        detail.update(cells=cells, covers=unit["variants"], schedule_sha256=hash_json(cells),
                      protocol_sha256=hash_json([label, unit["scope"], unit["coordinates"], unit["variants"]]),
                      dataset_sha256=inputs["pilot_source"]["public_sha256"] if unit["route"] == "B02"
                      else hash_json(sorted(assets)))
    return work, sorted(missing)


def compile_inputs(root, template, sources, public=None, registration=None):
    from .split_inventory import inventory, paired_contract

    require((public is None) == (registration is None), "provide both public schedule and registration")
    paired = paired_contract(public, registration) if public is not None else None
    split = template.get("paired_mode", "whole") != "whole"
    units, _, _ = inventory(root, template["study"], paired, split_paired=split)
    if paired and not split:
        host = registration.get("host", {}).get("installation_sha256")
        owners = [side for side, profile in template["profiles"].items() if host and profile.get("identity_sha256") == host]
        for unit in units.values():
            if owners and "component" in unit["coordinates"]:
                unit["eligible"] = owners
    work, missing = compile_work(units, template | {"sources": sources})
    return template | dict(work=work), missing
