"""Compile the campaign roster and redacted schedules before assigning work."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
import re
import subprocess

from ..wire import digest, encode, read_json, require
from . import approved_campaign, campaign
from .data import file_hash
from .paired_study import study_grid
from .split_balance import budgeted_units, ceil_div
from .split_balance import ASSET_FIELDS, COST_FIELDS, HOST_FIELDS, METRICS, SIDES, components, solve, topological, uint


SCHEMA = 1
EXECUTION_CONTRACT = 11
PIN = re.compile("[0-9a-f]{64}")
GIT_PIN = re.compile("[0-9a-f]{40}")
LOCAL = {"B00", "B01", "B03", campaign.CLOUD_TARGET, campaign.PRIVATE_REPLAY}
REPLAYS = {"B07", "B09", "B10", "B11", campaign.VERSIONQA, campaign.PRIVATE_REPLAY, campaign.MUSIQUE}
TRANSFER = ("B04-scifact", "B04-nfcorpus", "B04-fiqa", "B05", "B05-MuSiQue", "B08a-Software",
            "B08a-Legal", "B08b", "B12")
NAMED = {"protected-calibration", "B09", "B10", "B11", *TRANSFER, "historical-freeze", "historical-primary"}
SOURCE_FILES = (
    "Run-PrimaAct.ps1", "Run-Benchmarks.ps1", "Run-QuickBenchmarks.ps1", "tools/configure_campaign.py",
    "Run-PrimaAct-A.ps1", "Run-PrimaAct-B.ps1", "src/prima_act/benchmarks/split_display.py",
    "src/prima_act/benchmarks/split_progress.py", "src/prima_act/benchmarks/split_side_evidence.py",
    "src/prima_act/benchmarks/split_sources.py",
    "src/prima_act/benchmarks/campaign.py", "src/prima_act/benchmarks/campaign_watchdog.py",
    "src/prima_act/benchmarks/approved_campaign.py", "src/prima_act/benchmarks/paired_study.py",
    "src/prima_act/benchmarks/paired_registration.py", "src/prima_act/benchmarks/split_inventory.py",
    "src/prima_act/benchmarks/split_balance.py", "src/prima_act/benchmarks/split_campaign.py",
    "src/prima_act/benchmarks/split_receipts.py", "src/prima_act/benchmarks/split_paired.py",
    "src/prima_act/benchmarks/__main__.py", "src/prima_act/benchmarks/split_capture_archive.py",
)


def pin(value):
    return isinstance(value, str) and PIN.fullmatch(value) is not None


def hash_json(value):
    return digest(encode(value))


def source_state(root):
    revision, tree = subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=root,
                                             text=True, timeout=10).splitlines()
    return dict(revision=revision, tree=tree, files={name: file_hash(root / name) for name in SOURCE_FILES})


def paired_contract(public, registration):
    grid = study_grid(public, registration)
    positions = {row["id"]: {arm: index for index, arm in enumerate(row["order"])} for row in public["blocks"]}
    groups = defaultdict(list)
    for index, cell in enumerate(grid):
        occurrence = Counter()
        offers = []
        for offer in cell["demands"]:
            repeated = occurrence[offer["id"]]
            occurrence[offer["id"]] += 1
            offers.append(dict(id=hash_json([cell["registration_sha256"], cell["key"], offer["id"], repeated]), stratum=offer["stratum"],
                               occurrence=repeated))
        arm = cell["key"].removeprefix(cell["block"] + "-")
        groups[cell["group"]].append(dict(id=hash_json([cell["registration_sha256"], cell["key"], index]),
                                         index=index, seed=cell["seed"], offers=offers,
                                         arm=arm, order=positions[cell["block"]][arm]))
    return dict(schema=SCHEMA, registration_sha256=hash_json(registration), grid_sha256=hash_json(grid),
                public_sha256=hash_json(public), components={hash_json(key): values for key, values in groups.items()},
                cells=len(grid), offers=sum(len(cell["demands"]) for cell in grid))


def inventory(root, study, paired=None, *, split_paired=False, configured=None):
    coverage, roster = campaign.coverage(root)
    finals = campaign.final_plan(root, configured)
    require(len(coverage) == 45 and set(approved_campaign.OPERATIONS) == NAMED and tuple(campaign.PHASES) == tuple("ABCDEFGH")
            and len(campaign.ALL_STRESS_INDICES) == 6, "campaign baseline roster changed; review the split ownership rules")
    qualification = campaign.qualification_plan(root, root / "runs/qualification-preview", {}, campaign.FIVE_HOURS)
    rows = {row["route"]: row for row in qualification["rows"]}
    units, links = {}, []

    def add(label, phase, namespace, *, route=None, operation=None, parents=(), eligible=SIDES,
            replicate=False, coordinates=None, variants=None, cells=None, excluded=False, reason=None, alias=None):
        unit = dict(label=label, phase=phase, scope=namespace, route=route, operation=operation,
                    coordinates=coordinates or {}, variants=variants or {}, parents=list(parents),
                    eligible=list(eligible), replicated=replicate, cells=cells, excluded=excluded, alias=alias)
        unit["reason"] = reason
        units[label] = unit
        return label

    for source in coverage:
        route = source["route"]
        dimensions = source["variant_dimensions"]
        row = rows[route]
        scope = ("historical-replay" if route in REPLAYS else "software-check"
                 if route in campaign.FIXTURES or route in campaign.GATES else "fresh-development")
        if route in campaign.GATES:
            dimensions = dimensions | {"gate": ["rehearsal-denial"]}
        common = dict(route=route, replicate=route in LOCAL, reason=row.get("reason"),
                      variants=dimensions, parents=() if route in LOCAL else ("verify:A",))
        label = f"qualification:{route}"
        if route == campaign.STRESS:
            for index, level in enumerate(dimensions["unit"]):
                add(f"{label}:{index}", "B", scope, **(common | {
                    "coordinates": {"stress_level": index}, "variants": dimensions | {"unit": [level]},
                    "reason": "one complete level with all four arms and histories; drift uses its own uncached route",
                }))
        elif route == campaign.BEIR_SWEEP:
            for corpus in dimensions["corpus"]:
                for protocol in dimensions["timing"]:
                    add(f"{label}:{corpus}:{protocol}", "B", scope, **(common | {
                        "coordinates": {"corpus": corpus, "timing_protocol": protocol},
                        "variants": {"corpus": [corpus], "timing": [protocol]},
                    }))
        elif route == "B01":
            add(label, "A", scope, **(common | {"parents": ("qualification:B00",), "alias": "qualification:B00"}))
        else:
            add(label, "A" if route in LOCAL else "B", scope, **common, excluded=route == campaign.LIVE_VERSIONRAG)
    add("verify:A", "A", "offline-verification", parents=tuple(f"qualification:{route}" for route in sorted(LOCAL)),
        replicate=True, reason="each target verifies its own build and prerequisite evidence")
    add("verify:B", "B", "offline-verification", parents=("verify:A",), replicate=True,
        reason="each target verifies its own development feasibility evidence")
    add("eligibility:C", "C", "independent-checkpoint", eligible=("A",), parents=("verify:B",),
        reason="independent eligibility and design checkpoint coordinated by A")
    for name, spec in approved_campaign.OPERATIONS.items():
        parents = ["eligibility:C"]
        if name != "protected-calibration":
            parents.append("operation:protected-calibration")
        if name == "historical-primary":
            parents.append("operation:historical-freeze")
        add(f"operation:{name}", spec.phase, "protected-capture" if name != "historical-freeze" else "custody",
            operation=name, parents=parents, eligible=("A",) if name == "protected-calibration" else SIDES,
            reason="separate confirmation authorization required" if spec.confirmation
            else "exact independent approval, reviewed inputs and custody required")
    links.extend([("operation:historical-freeze", "operation:historical-primary"),
                  ("qualification:VersionQA mapping", "qualification:B08a-Software"),
                  ("qualification:VersionQA mapping", "qualification:B08a-Legal")])
    # In a whole study the connected components remain explicit for inventory and custody.
    phase_d = []
    if paired:
        for group, cells in paired["components"].items():
            phase_d.append(add(f"paired:{group}", "D", "protected-capture", cells=cells,
                               coordinates={"component": group, "registration": paired["registration_sha256"]},
                               parents=("eligibility:C", "operation:protected-calibration"),
                               reason="complete connected component of the registered global grid"))
        if not split_paired:
            links.extend((phase_d[0], key) for key in phase_d[1:])
    else:
        phase_d.append(add("paired:pending", "D", "protected-capture",
                           parents=("eligibility:C", "operation:protected-calibration"),
                           reason="frozen public schedule and registration required"))
    add("paired:closure", "D", "independent-checkpoint", parents=phase_d, eligible=("A",),
        reason="independent global capture closure before the truth join")
    add("paired:score", "D", "offline-scoring", parents=("paired:closure",), eligible=("A",),
        reason="retain all original offers after independently authorized closure")
    release = ["paired:score", *(f"operation:{name}" for name, spec in approved_campaign.OPERATIONS.items()
                               if spec.phase in ("E", "F"))]
    add("release:inventory", "H", "release", eligible=("A",), parents=release,
        reason="include applicable authorized confirmation separately")
    add("release:independent", "H", "release", eligible=("A",), parents=("release:inventory",),
        reason="portable audit package; requires distinct-host reproduction and independent approval")
    return units, links, dict(roster_sha256=roster, qualification_families=[row["route"] for row in coverage],
                              variant_inventory=[
                                  dict(route=row["route"], historical_status=row["status"],
                                       required=row["variant_dimensions"], selected=rows[row["route"]].get("tested_variant"),
                                       pending=rows[row["route"]].get("blocked_variants", []),
                                       reason=rows[row["route"]].get("reason") or "exact coverage needs a scoped manifest")
                                  for row in coverage],
                              phases=finals["phases"], operations=finals["protected_operations"],
                              paired_missing_fields=finals["paired_operation"]["missing_fields"])


def sweep_cells(coordinates):
    """A query is identified by its ordinal within the independently pinned sorted train roster."""
    from .components import beir_arms, beir_timing_order

    corpus, protocol = coordinates["corpus"], coordinates["timing_protocol"]
    roster = campaign.BEIR_SWEEP_OFFERS[corpus]
    profile = "counterbalanced-v2"
    arms = beir_arms(profile)
    require(corpus in campaign.BEIR_SWEEP_CAPS[protocol] and roster["projected"] == 2 * roster["timed"] == 18,
            "unreviewed timing protocol")
    cells = []
    for index in range(roster["projected"]):
        query = hash_json([corpus, roster["roster_sha256"], index])
        live = beir_timing_order(arms, index // 2, profile) if index % 2 == 0 else []
        for stage, order in (("projection", list(arms)), ("timed", live)):
            for position, arm in enumerate(order):
                seed = arms[arm][1]
                identity = hash_json([campaign.BEIR_SWEEP, protocol, query, stage, arm, seed, position])
                cells.append(dict(id=identity, index=index, arm=arm, seed=seed, order=position,
                                  offers=[dict(id=hash_json([identity, query]), occurrence=0, stratum=stage)]))
    return cells


def asset_closure(assets):
    for key, row in assets.items():
        require(pin(key) and row.keys() <= {*ASSET_FIELDS, "depends", "kind", "source_sha256"}
                and row["kind"] in {"public-data", "runtime", "model", "index", "restricted"}
                and pin(row["source_sha256"]), "invalid redacted asset declaration")
    graph = {key: row["depends"] for key, row in assets.items()}
    closed = {}
    for key in topological(graph):
        closed[key] = {key}.union(*(closed[dep] for dep in graph[key]))
    return closed


def build(root, inputs, *, public=None, registration=None, configured=None, trusted_inputs=None,
          sources=None, trusted_sources=None):
    require(inputs.keys() <= {"schema", "study", "profiles", "assets", "work", "node_limit", "tolerance_ppm",
                              "stratum_limits", "paired_mode", "same_owner", "approval_references", "synthetic", "pilot_source"}
            and type(inputs.get("schema")) is int and inputs["schema"] == SCHEMA
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", inputs["study"]), "invalid split inputs")
    synthetic = inputs.get("synthetic", False)
    node_limit = inputs.get("node_limit", 50_000)
    strata = inputs.get("stratum_limits", {})
    tolerance = inputs.get("tolerance_ppm")
    require(type(synthetic) is bool and uint(node_limit) and 0 < node_limit <= 1_000_000
            and all(uint(value) for value in strata.values())
            and (tolerance is None or (tolerance.keys() == set(METRICS)
                 and all(uint(value) and value <= 1_000_000 for value in tolerance.values()))), "invalid optimizer constraints")
    require((public is None) == (registration is None), "supply both the full public schedule and frozen registration")
    paired = paired_contract(public, registration) if public is not None else None
    paired_mode = inputs.get("paired_mode", "whole")
    require(paired_mode in {"whole", "two-host-candidate"}, "unknown paired custody mode")
    if paired_mode == "two-host-candidate" and not synthetic:
        require(paired is not None and not registration.get("approval") and not registration.get("operations"),
                "a registered approval or exact operation cannot be reinterpreted as a sharding approval")
    profiles = inputs["profiles"]
    require(profiles.keys() == set(SIDES), "provide profiles for A and B")
    assets = inputs["assets"]
    closed = asset_closure(assets)

    def expand(keys):
        require(type(keys) is list and len(keys) == len(set(keys)) and set(keys) <= assets.keys(),
                "asset lists must contain unique declared content hashes")
        return sorted(set().union(*(closed[key] for key in keys)))

    for side, profile in profiles.items():
        require(profile.keys() <= {*HOST_FIELDS, "identity_sha256", "runtime_sha256", "authorization_sha256",
                                   "profile_sha256", "cache", "common_assets", "start_utc", "stop_utc", "campaign_host_sha256"}
                and all(profile.get(key) is None or pin(profile[key]) for key in ("identity_sha256", "runtime_sha256"))
                and all(profile.get(key) is None or pin(profile[key]) for key in
                        ("authorization_sha256", "profile_sha256", "campaign_host_sha256")),
                f"invalid or non-redacted host profile for {side}")
        for key in ("common_assets", "cache"):
            if profile.get(key) is not None:
                expand(profile[key])
        if profile.get("start_utc") or profile.get("stop_utc"):
            start, stop = (datetime.fromisoformat(profile[key]) for key in ("start_utc", "stop_utc"))
            require(start.utcoffset() == stop.utcoffset() == timedelta(0) and stop > start
                    and (profile.get("wall_ms") is None or stop - start >= timedelta(milliseconds=profile["wall_ms"])),
                    f"profile {side} needs a bounded UTC window that fits the authorized wall")
    require(not all(profiles[side].get("identity_sha256") for side in SIDES)
            or profiles["A"]["identity_sha256"] != profiles["B"]["identity_sha256"],
            "profiles must bind distinct installations")
    require(not all(profiles[side].get("runtime_sha256") for side in SIDES)
            or profiles["A"]["runtime_sha256"] == profiles["B"]["runtime_sha256"],
            "profiles must bind distinct installations and equivalent runtime")
    require(not all(profiles[side].get("start_utc") for side in SIDES)
            or datetime.fromisoformat(profiles["A"]["start_utc"]) == datetime.fromisoformat(profiles["B"]["start_utc"]),
            "the finish-time comparison needs the same approved start on both hosts")
    normalized_profiles = {side: row | {"common_assets": expand(row["common_assets"])
                                       if row.get("common_assets") is not None else None}
                           for side, row in profiles.items()}
    raw_units, links, roster = inventory(root, inputs["study"], paired, split_paired=paired_mode != "whole",
                                        configured=configured)
    host_pin = (registration or {}).get("host", {}).get("installation_sha256") if paired_mode == "whole" else None
    pinned_sides = [side for side in SIDES if host_pin and profiles[side].get("identity_sha256") == host_pin]
    if pinned_sides:
        for unit in raw_units.values():
            if "component" in unit["coordinates"]:
                unit["eligible"] = pinned_sides
    work = inputs["work"]
    approvals = inputs.get("approval_references", {})
    require(all(pin(value) for value in approvals.values()), "approval references must be digests")
    require(work.keys() <= raw_units.keys(), "cost inventory contains unknown work; check the frozen roster")
    ids = {}
    parents = {}
    for label, unit in raw_units.items():
        scope = {key: unit[key] for key in ("scope", "phase", "route", "operation")}
        parent = ("paired-estimation" if "component" in unit["coordinates"] else label.split(":")[0]
                  if unit["route"] or unit["operation"] else label)
        parents[label] = hash_json([inputs["study"], scope, parent])
        extra = work.get(label, {})
        ids[label] = hash_json([parents[label], label, unit["coordinates"], extra.get("schedule_sha256"),
                                extra.get("dataset_sha256"), extra.get("protocol_sha256")])
    require(len(set(ids.values())) == len(ids), "duplicate work IDs")
    units = {}
    for label, unit in raw_units.items():
        detail = work.get(label, {})
        require(detail.keys() <= {"schedule_sha256", "dataset_sha256", "protocol_sha256", "measurement_sha256",
                                  "assets", "cells", "costs", "eligible", "earliest_ms", "covers", "disposition",
                                  "reason_sha256", "operation_sha256", "outside_command_sha256"}, f"invalid work manifest for {label}")
        for name, value in detail.items():
            if name.endswith("_sha256"):
                require(pin(value), f"invalid {name} for {label}")
        disposition = detail.get("disposition", "scheduled")
        require(disposition in {"scheduled", "excluded", "unsupported"}, "unknown workload disposition")
        require(disposition == "scheduled" or pin(detail.get("reason_sha256")), "omitted work needs a pinned reason")
        cells = unit["cells"] if unit["cells"] is not None else detail.get("cells")
        require(cells is None or (type(cells) is list and all(
            row.keys() <= {"id", "offers", "index", "seed", "arm", "order"} and pin(row["id"])
            and type(row.get("offers")) is list and all(offer.keys() == {"id", "stratum", "occurrence"}
                and pin(offer["id"]) and isinstance(offer["stratum"], str) and uint(offer["occurrence"])
                for offer in row["offers"]) for row in cells)), f"invalid redacted cells for {label}")
        eligible = detail.get("eligible", unit["eligible"])
        honor_calibration_pin = label == "operation:protected-calibration" and eligible == ["B"]
        require(type(eligible) is list and eligible and len(set(eligible)) == len(eligible)
                and (set(eligible) <= set(unit["eligible"]) or honor_calibration_pin)
                and (not unit["replicated"] or eligible == list(SIDES)), f"invalid host pin for {label}")
        costs = detail.get("costs", {})
        require(costs.keys() <= set(SIDES) and all(cost.keys() <= set(COST_FIELDS) for cost in costs.values()),
                f"invalid measured cost fields for {label}")
        covers = detail.get("covers", {})
        require(covers.keys() <= unit["variants"].keys()
                and all(set(values) <= set(unit["variants"][axis]) for axis, values in covers.items()),
                f"manifest contains incompatible variants for {label}")
        alias = unit["alias"]
        strata_counts = Counter(offer["stratum"] for cell in cells or () for offer in cell["offers"])
        strata_counts.update(f"order:{cell['arm']}:{cell['order']}" for cell in cells or ()
                             if "arm" in cell and "order" in cell)
        parents_for_unit = unit["parents"]
        if label == "release:inventory" and (synthetic or "confirmation" in approvals):
            parents_for_unit = [*parents_for_unit, "operation:historical-primary"]
        state = "excluded" if unit["excluded"] else disposition
        if unit["phase"] == "G" and not synthetic and "confirmation" not in approvals:
            state = "pending-approval"
        units[ids[label]] = unit | dict(
            parent_id=parents[label], depends=[ids[parent] for parent in parents_for_unit],
            eligible=sorted(eligible), assets=[] if alias else expand(detail["assets"]) if "assets" in detail else None,
            cell_count=0 if alias else len(cells) if cells is not None else None, cells=[] if alias else cells,
            earliest_ms=detail.get("earliest_ms", 0), costs={side: dict.fromkeys(COST_FIELDS, 0) for side in SIDES}
            if alias else costs, covers=covers,
            uncovered={axis: [value for value in values if value not in covers.get(axis, ())]
                       for axis, values in unit["variants"].items() if covers.get(axis) != values},
            strata=dict(strata_counts),
            manifest={key: value for key, value in detail.items() if key.endswith("_sha256")},
            state=state,
            expected_receipts=["original-scope-verification", "terminal-custody"] if unit["scope"] == "protected-capture"
            else ["verified-campaign-evidence"],
        )
    topological({key: row["depends"] for key, row in units.items()})
    cells = [cell["id"] for row in units.values() for cell in row["cells"] or ()]
    offers = [offer["id"] for row in units.values() for cell in row["cells"] or () for offer in cell["offers"]]
    require(len(cells) == len(set(cells)) and len(offers) == len(set(offers)), "duplicate global cell or offer occurrence")
    links.extend(inputs.get("same_owner", ()))
    active = {key: row for key, row in units.items() if row["state"] == "scheduled"}
    require(all(set(row["depends"]) <= active.keys() for row in active.values()), "a scheduled unit needs excluded work")
    link_ids = [[ids[left], ids[right]] for left, right in links if ids[left] in active and ids[right] in active]
    for owner_key, keys in components(active, link_ids).items():
        for key in keys:
            active[key]["ownership_id"] = owner_key
    paired_keys = [key for key, row in active.items() if "component" in row["coordinates"]]
    gates = []
    if not synthetic:
        from .split_sources import asset_gaps, compile_work

        if sources is None or trusted_sources != hash_json(sources):
            gates.append("independently retained redacted source manifest")
        if sources is not None:
            gates.extend(asset_gaps(active, assets, closed, sources.get("assets", {})))
            expected_work, missing = compile_work(raw_units, inputs | {"sources": sources})
            gates.extend(missing)
            for label in sorted(work.keys() | expected_work.keys()):
                if hash_json(work.get(label)) != hash_json(expected_work.get(label)):
                    gates.append(f"{label}: supplied work differs from the approved source schedule or observations")
        for key, row in active.items():
            if row["route"] == "B02":
                from .split_sources import pilot_cells

                source = inputs.get("pilot_source")
                if not source or (row["cells"] != pilot_cells(source)
                                  or row["manifest"].get("dataset_sha256") != source["public_sha256"]
                                  or row["manifest"].get("schedule_sha256") != hash_json(row["cells"])
                                  or source["public_sha256"] not in (row["assets"] or [])):
                    gates.append("qualification:B02: pinned public histories, asset and complete seeded pilot schedule")
            if row["route"] != campaign.BEIR_SWEEP:
                continue
            expected = sweep_cells(row["coordinates"])
            if row["cells"] != expected or row["manifest"].get("schedule_sha256") != hash_json(expected):
                gates.append(f"{row['label']}: expected 18 projections and nine timed queries across the registered arms")
            kinds = {assets[asset]["kind"] for asset in row["assets"] or ()}
            for kind in sorted({"public-data", "model", "index"} - kinds):
                gates.append(f"{row['label']}: missing {kind} asset")
    if synthetic:
        gates.append("synthetic evidence")
    if paired is None:
        gates.append("frozen paired public schedule and registration")
    if host_pin and not pinned_sides:
        gates.append("whole-study registration requires its eligible pinned installation")
    if paired_mode == "two-host-candidate" and synthetic:
        gates.append("independent two-host execution authorization and verified side capture")
    for side, profile in profiles.items():
        for key in ("profile_sha256", "campaign_host_sha256", "authorization_sha256", "identity_sha256",
                    "runtime_sha256", "start_utc", "stop_utc"):
            if not profile.get(key):
                gates.append(f"profiles.{side}.{key}")
    if not synthetic:
        if trusted_inputs != hash_json(inputs):
            gates.append("independently retained canonical workload and cost input digest")
        for row in units.values():
            label = row["label"]
            if row["excluded"] or row["state"] == "pending-approval":
                continue
            if row["state"] != "scheduled":
                gates.append(f"{label}: required work cannot be omitted")
            unpriced = row["uncovered"] and row["manifest"].get("outside_command_sha256") != hash_json(row["uncovered"])
            if not row["alias"] and ("measurement_sha256" not in row["manifest"] or unpriced):
                gates.append(f"{row['label']}: comparable measurements and complete variants")
            # Engineering checks, custody, replay and independent gates can have zero new offers.
            measured = row["scope"] in {"fresh-development", "protected-capture"}
            if measured and (not row["cells"] or any(not cell["offers"] for cell in row["cells"])):
                gates.append(f"{label}: complete scheduled cells and offer occurrences")
            if measured and "component" not in row["coordinates"] and not {
                    "dataset_sha256", "protocol_sha256", "schedule_sha256", "operation_sha256"
                    } <= row["manifest"].keys():
                gates.append(f"{label}: frozen dataset, protocol, schedule and operation bindings")
            if row["route"] == "B02" and (row["cell_count"] != 21
                    or any(len(cell["offers"]) != 3 for cell in row["cells"] or ())):
                gates.append(f"{label}: full 21-block, 63-offer pilot")
            if row["route"] in {campaign.STRESS, campaign.PAIRED_REHEARSAL}:
                arms = row["variants"]["arm"]
                each = 3 if row["route"] == campaign.STRESS else 1
                cells_by_arm = Counter(cell.get("arm") for cell in row["cells"] or ())
                if cells_by_arm != dict.fromkeys(arms, 1) or any(len(cell["offers"]) != each for cell in row["cells"] or ()):
                    gates.append(f"{label}: complete intact registered arm group")
            if (row["route"] or row["operation"] or "component" in row["coordinates"]) and not row["alias"] and any(
                    row["costs"].get(side, {}).get("reservation_ms") == 0 for side in row["eligible"]):
                gates.append(f"{label}: positive measured reservation required")
    priced = budgeted_units(active)
    result = solve(priced, assets, normalized_profiles, link_ids, node_limit=node_limit, tolerance=tolerance,
                   stratum_limits=strata, both_sides=paired_keys if paired_mode == "two-host-candidate" else (),
                   missing_inputs=() if synthetic else gates)
    # All connected D components on one side consume a single capture reservation.
    for key, row in priced.items():
        active[key]["task_seconds"] = {side: ceil_div(cost["reservation_ms"], 1000)
                                      for side, cost in row["costs"].items() if uint(cost.get("reservation_ms"))}
    for side in SIDES:
        keys = [key for key in paired_keys if side in result["assignments"].get(key, [])]
        if keys and all(side in active[key]["task_seconds"] for key in keys):
            seconds = ceil_div(sum(priced[key]["costs"][side]["reservation_ms"] for key in keys), 1000)
            for key in keys:
                active[key]["task_seconds"][side] = seconds
    if paired_mode == "two-host-candidate" and (len(paired_keys) < 2 or result["status"] == "NO_CAPACITY"):
        gates.append("two nonempty legal capture views required; consider the eligible whole-study route")
    if result["status"] != "EXACT_ESTIMATE" and not result.get("within_tolerance"):
        gates.append("exact feasibility or approved explicit tolerance")
    source = source_state(root)
    plan = dict(schema=SCHEMA, execution_contract=EXECUTION_CONTRACT, kind="prima-act-two-vm-plan",
                study=inputs["study"], synthetic=synthetic, source=source,
                inventory=roster, units=units, ownership_links=link_ids, assets=assets, profiles=normalized_profiles,
                profile_fingerprints={side: hash_json(profile) for side, profile in profiles.items()},
                input_sha256=hash_json(inputs), input_pin_verified=trusted_inputs == hash_json(inputs),
                sources_sha256=hash_json(sources) if sources is not None else None,
                assets_sha256=hash_json(assets), cost_sha256=hash_json(work),
                paired=paired, paired_mode=paired_mode, approval_references=approvals,
                optimizer=dict(version=3, task_margin_percent=20, node_limit=node_limit,
                               tolerance_ppm=tolerance, stratum_limits=strata),
                gates=sorted(gates), feasibility=result)
    if paired and paired_mode == "two-host-candidate":
        plan["paired_approval_request"] = dict(status="pending independent approval", **{
            key: paired[key] for key in ("registration_sha256", "grid_sha256", "public_sha256")
        }, hosts={side: profiles[side].get("identity_sha256") for side in SIDES},
            components={row["coordinates"]["component"]: result["assignments"].get(key, [])
                        for key, row in active.items() if row["phase"] == "D" and "component" in row["coordinates"]},
            required=["independent consent for both operation hashes", "external anchors", "global capture closure"])
    return plan | {"digest": hash_json(plan)}


def load_plan(path, trusted):
    raw = Path(path).read_bytes()
    plan = read_json(raw)
    require(raw == encode(plan) and plan.get("schema") == SCHEMA and plan.get("kind") == "prima-act-two-vm-plan"
            and pin(trusted) and plan.get("digest") == trusted
            and hash_json({key: value for key, value in plan.items() if key != "digest"}) == trusted,
            "split plan differs from the independently retained digest or canonical schema")
    return plan
