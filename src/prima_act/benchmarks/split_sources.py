"""Derive redacted split schedules from public inputs without reading labels."""

from random import Random

from ..wire import digest, read_json, require
from .pilot import PILOT_ARMS, SEEDS, select_units
from .split_balance import uint
from .split_inventory import hash_json, pin


def named_input_pin(name, binding):
    # The later decision and original preflight still bind every byte, including new results.
    later = {"historical-freeze": {"pilot_plan", "calibration", "race_gate"},
             "historical-primary": {"registration"}}.get(name, set())
    if later:
        return hash_json([name, binding["parameters"], {k: v for k, v in binding["inputs"].items() if k not in later}])
    return hash_json(binding)


def calibration_frame(path):
    from .registration import CALIBRATION_GROUPS

    units = select_units(read_json(path.read_bytes()), CALIBRATION_GROUPS, seed=29)
    return [dict(group=hash_json(row["group"]), demands=[hash_json(row["id"])],
                 seed=29, order=["prefix", "full100"]) for row in units]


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


def certificate_frame(grid):
    """Project public group and demand identities, omitting questions and answers."""
    blocks = []
    for spec in grid:
        group = hash_json(spec["block"])
        demands = [hash_json([d["id"], d["group"]]) for d in spec["demands"]]
        if not blocks or blocks[-1]["group"] != group:
            blocks.append(dict(group=group, demands=demands, seed=spec["seed"], order=[]))
        block = blocks[-1]
        require(block["demands"] == demands and block["seed"] == spec["seed"], "unmatched certificate controls")
        block["order"].append(spec["arm_name"])
    return blocks


def check_protocol(unit, blocks):
    from . import campaign
    from .certificate_panel import GATE_AUTHORITY_MODES, GATE_BLOCKS
    from .paired_design import orders
    from .quick_plan import SEED, V2_STRESS_OFFERS

    route = unit.get("route")
    if unit.get("operation") == "protected-calibration":
        from .registration import CALIBRATION_GROUPS

        require(len(blocks) == len({b["group"] for b in blocks}) == CALIBRATION_GROUPS
                and all(b["seed"] == 29 and b["order"] == ["prefix", "full100"]
                        and len(b["demands"]) == 1 for b in blocks)
                and len({b["demands"][0] for b in blocks}) == CALIBRATION_GROUPS,
                "expected the complete disjoint calibration roster")
    if route == campaign.PAIRED_REHEARSAL:
        require(len(blocks) == 1 and blocks[0]["order"] == next(orders(blocks, 17))[1]
                and blocks[0]["seed"] == 17 and len(blocks[0]["demands"]) == 1,
                "expected the seeded intact nine-arm rehearsal")
    if route == campaign.BEIR_WIRE:
        require([b["group"] for b in blocks] == list(map(hash_json, campaign.QUALIFICATION_WIRE_CAPS))
                and all(b["seed"] == 17 and b["order"] == ["wire-batches-top100"]
                        and len(set(b["demands"])) == len(b["demands"]) == 3 for b in blocks),
                "expected three ordered wire queries for each corpus")
    if route not in campaign.CERTIFICATE_ROUTES:
        return
    panel = campaign.CERTIFICATE_ROUTES[route]
    level = unit["coordinates"].get("stress_level", 0)
    names = {"core": ("00", "01", "02"), "gate": GATE_BLOCKS, "depth": ("tail",),
             "refresh": ("safe",), "stress": (f"{level:02d}",), "corpus": ("size100", None)}.get(panel, ("00",))
    require(len(blocks) == len(names) == len({b["group"] for b in blocks}), "missing certificate block")
    for i, (name, block) in enumerate(zip(names, blocks)):
        arms = list(unit["variants"]["arm"])
        if panel == "gate" and name != "authority":
            arms = [a for a in arms if a not in GATE_AUTHORITY_MODES]
        if panel == "core":
            offset = 2 * i % len(arms)
            arms = arms[offset:] + arms[:offset]
        elif (i + level) % 2:
            arms.reverse()
        require((name is None or block["group"] == hash_json(name)) and block["order"] == arms
                and block["seed"] == SEED + level + i and len(set(block["demands"])) == len(block["demands"])
                == (V2_STRESS_OFFERS if panel == "stress" else 1), "certificate block, seed, order or offers differ")


def executed_frame(out, unit):
    from . import campaign

    route = unit["route"]
    if route in campaign.CERTIFICATE_ROUTES:
        folder = out / route
        if route == campaign.STRESS:
            folder /= f"level-{unit['coordinates']['stress_level']:02d}"
        return certificate_frame(read_json((folder / "grid.json").read_bytes()))
    if route == campaign.PAIRED_REHEARSAL:
        blocks = read_json((out / "paired-rehearsal/public.json").read_bytes())["blocks"]
        return [dict(group=b["id"], seed=b["seed"], order=b["order"], demands=[d["id"] for d in b["demands"]])
                for b in blocks]
    if route == campaign.BEIR_WIRE:
        return [dict(group=hash_json(name), seed=17, order=["wire-batches-top100"],
                     demands=[q["query_sha256"] for q in read_json((out / route / f"{name}.json").read_bytes())
                              ["ranking_parity"]["queries"]]) for name in campaign.QUALIFICATION_WIRE_CAPS]


def frame_cells(unit, blocks):
    """Keep comparison arms together and count every repeated demand in source order."""
    from collections import Counter

    from .split_inventory import TRANSFER

    if blocks:
        check_protocol(unit, blocks)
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
        if "arm" in unit["variants"] and "witness" not in unit["variants"]:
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
            work[label] = dict(covers={"fixture": unit["variants"]["fixture"]})
            continue
        row = sources.get(label, {})
        require(row.keys() <= {"assets", "observations", "frame", "exposure", "operation_sha256", "eligible",
                               "outside_command"},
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
        variants = unit["variants"]
        if unit["route"] == campaign.PAIRED_REHEARSAL:
            variants = dict(arm=variants["arm"], load=[], deadline=["1"],
                            workflow=["supervised", "offline-scoring"])
        elif unit["route"] == "Calibration":
            variants = {"scope": ["diagnostic"]}
        elif unit["route"] == "B06":
            variants = {"review": ["controlled"]}
        elif unit["route"] not in {"B02", "B03", campaign.BEIR_SWEEP, campaign.BEIR_WIRE, *campaign.CERTIFICATE_ROUTES}:
            variants = {axis: values for axis, values in variants.items()
                        if axis == "arm" and cells and {c["arm"] for c in cells} == set(values)}
        outside = {axis: [v for v in values if v not in variants.get(axis, ())]
                   for axis, values in unit["variants"].items() if values != variants.get(axis)}
        if outside != row.get("outside_command", {}):
            missing.append(f"{label}: separately account for variants outside this command {outside}")
        elif outside:
            detail["outside_command_sha256"] = hash_json(outside)
        detail.update(cells=cells, covers=variants, schedule_sha256=hash_json(cells),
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
