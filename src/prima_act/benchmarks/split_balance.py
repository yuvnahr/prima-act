"""Deterministic whole-unit placement and two-host resource accounting."""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import chain, combinations

from ..wire import require


SIDES = ("A", "B")
METRICS = ("download_bytes", "expanded_bytes", "output_bytes", "active_ms", "finish_ms")
ASSET_FIELDS = ("download_bytes", "expanded_bytes", "index_bytes", "runtime_bytes", "temporary_bytes", "cold_ms", "warm_ms")
COST_FIELDS = ("startup_ms", "work_ms", "inference_ms", "audit_ms", "cleanup_ms", "export_ms",
               "reservation_ms", "output_per_cell", "extra_attempts", "logs_bytes", "checkpoint_bytes",
               "sealed_bytes", "archive_bytes", "backup_bytes", "transfer_bytes", "scratch_bytes")
HOST_FIELDS = ("setup_ms", "shutdown_ms", "storage_bytes", "reserve_bytes", "wall_ms", "reservation_ms",
               "download_quota_bytes", "transfer_quota_bytes", "budget_micros", "rate_micros_per_hour",
               "download_bytes_per_second", "transfer_bytes_per_second")
EXACT_LIMIT = 14


def uint(value):
    return type(value) is int and value >= 0


def integer_fields(row, fields):
    return all(uint(row.get(key)) for key in fields)


def ceil_div(numerator, denominator):
    return (numerator + denominator - 1) // denominator


def task_allowance(value):
    """Add one fifth to an operational time, rounding up in its own units."""
    return value + ceil_div(value, 5)


def budgeted_units(units):
    """Price headroom without changing measured costs, inference or the scientific grid."""
    def budget(cost):
        if not integer_fields(cost, COST_FIELDS):
            return cost  # solve reports the missing fields
        return cost | {field: task_allowance(cost[field]) for field in
                       ("startup_ms", "work_ms", "audit_ms", "cleanup_ms", "export_ms", "reservation_ms")}

    return {key: row | {"costs": {side: budget(cost) for side, cost in row["costs"].items()},
                         "whole_seconds": bool(row.get("route") or row.get("operation")
                                               or "component" in row.get("coordinates", {}))}
            for key, row in units.items()}


def components(units, links):
    parent = {key: key for key in units}

    def find(key):
        require(key in parent, "ownership link names unknown work")
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for left, right in links:
        left, right = sorted((find(left), find(right)))
        parent[right] = left
    groups = defaultdict(list)
    for key in sorted(parent):
        groups[find(key)].append(key)
    return groups


def topological(graph):
    pending = {key: set(dependencies) for key, dependencies in graph.items()}
    result = []
    require(all(deps <= pending.keys() for deps in pending.values()), "dependency names unknown work")
    while pending:
        ready = sorted(key for key, deps in pending.items() if not deps)
        require(ready, "dependency graph contains a cycle")
        for key in ready:
            del pending[key]
        for deps in pending.values():
            deps.difference_update(ready)
        result.extend(ready)
    return result


def prerequisites(units, schedule, side, key, *, legacy=False):
    """Expand the two verification barriers after ownership is known."""
    unit = units[key]
    if not legacy and unit["label"] == "verify:B":
        for owner, work in schedule:
            row = units[work]
            if owner == side and row.get("phase") == "B" and row.get("route"):
                yield owner, work
    for dep in unit["depends"]:
        if (legacy or unit["label"] != "eligibility:C") and (side, dep) in schedule:
            yield side, dep
        else:
            owners = [owner for owner in SIDES if (owner, dep) in schedule]
            for owner in owners or [None]:
                yield owner, dep


def accounting(units, assets, profiles, schedule):
    """Count each content hash once per host; use an upper bound for disk coexistence."""
    sides = tuple(profiles)
    needs = {side: set(profiles[side]["common_assets"]) for side in sides}
    for (side, key) in schedule:
        needs[side].update(units[key]["assets"])
    totals = {}
    for side, host in profiles.items():
        hashes = needs[side]
        cold = hashes - set(host["cache"])
        totals[side] = {
            field: sum(assets[key][field] for key in hashes)
            for field in ("download_bytes", "expanded_bytes", "index_bytes", "runtime_bytes")
        }
        totals[side].update(
            assets=sorted(hashes), downloads=sorted(cold),
            remaining_bytes=sum(assets[key]["download_bytes"] for key in cold),
            temporary_bytes=max((assets[key]["temporary_bytes"] for key in hashes), default=0),
            output_bytes=0, useful_output_bytes=0, extra_bytes=0, archive_bytes=0, backup_bytes=0, transfer_bytes=0,
            inference_ms=0, reservation_ms=host["setup_ms"] + host["shutdown_ms"],
        )

    # Dependencies use the local copy of a replicated prerequisite.
    captures = defaultdict(list)
    for side, key in sorted(schedule):
        if "component" in units[key].get("coordinates", {}):
            captures[side].append(key)
    capture_of = {(side, key): (side, keys[0]) for side, keys in captures.items() for key in keys}
    graph = defaultdict(set)
    for side, key in schedule:
        node = capture_of.get((side, key), (side, key))
        dependencies = graph[node]
        for target in prerequisites(units, schedule, side, key):
            target = capture_of.get(target, target)
            if target != node:
                dependencies.add(target)
    order = topological(graph)
    successors = defaultdict(list)
    for node, deps in graph.items():
        for dep in deps:
            successors[dep].append(node)
    critical = {}
    durations = defaultdict(int)
    shared_stages = ("startup_ms", "audit_ms", "cleanup_ms", "export_ms")
    for side, key in sorted(schedule):
        node = capture_of.get((side, key), (side, key))
        host = profiles[side]
        cost = units[key]["costs"][side]
        useful = units[key]["cell_count"] * cost["output_per_cell"]
        row = totals[side]
        row["useful_output_bytes"] += useful
        row["extra_bytes"] += useful * cost["extra_attempts"] + sum(
            cost[field] for field in ("logs_bytes", "checkpoint_bytes", "sealed_bytes"))
        for field in ("archive_bytes", "backup_bytes", "transfer_bytes", "inference_ms"):
            row[field] += cost[field]
        row["temporary_bytes"] = max(row["temporary_bytes"], cost["scratch_bytes"])
        durations[node] += cost["work_ms"]
        if (side, key) not in capture_of:
            durations[node] += sum(cost[field] for field in shared_stages)
        durations[node] += ceil_div(1000 * cost["transfer_bytes"], host["transfer_bytes_per_second"])
    for side, keys in captures.items():
        durations[side, keys[0]] += sum(max(units[key]["costs"][side][field] for key in keys) for field in shared_stages)
    for node in reversed(order):
        critical[node] = durations[node] + max((critical[child] for child in successors[node]), default=0)

    clock = {}
    ready_assets = {}
    for side, row in totals.items():
        host = profiles[side]
        row["prepare_ms"] = sum(assets[key]["warm_ms" if key in host["cache"] else "cold_ms"] for key in needs[side])
        row["download_ms"] = ceil_div(row["remaining_bytes"] * 1000, host["download_bytes_per_second"])
        clock[side] = host["setup_ms"] + row["prepare_ms"] + row["download_ms"]
        ready_assets[side] = set(host["common_assets"])
        row.update(active_ms=host["setup_ms"] + row["prepare_ms"] + host["shutdown_ms"], queue=[])
        row["reservation_ms"] += row["prepare_ms"] + row["download_ms"]

    ends = {}
    pending = set(order)
    while pending:
        ready = [node for node in pending if graph[node] <= ends.keys()]

        def priority(node):
            side, key = node
            keys = captures[side] if node in capture_of else (key,)
            start = max(clock[side], max((ends[dep] for dep in graph[node]), default=0),
                        max(units[member]["earliest_ms"] for member in keys))
            locality = len(set().union(*(units[member]["assets"] for member in keys)) & ready_assets[side])
            return start, -critical[node], -locality, node

        node = min(ready, key=priority)
        side, key = node
        start = priority(node)[0]
        ends[node] = clock[side] = start + durations[node]
        totals[side]["queue"].append(dict(id=key, start_ms=start, end_ms=ends[node]))
        totals[side]["active_ms"] += durations[node]
        keys = captures[side] if node in capture_of else (key,)
        reserved = sum(units[member]["costs"][side]["reservation_ms"] for member in keys)
        totals[side]["reservation_ms"] += ceil_div(reserved, 1000) * 1000 if units[key].get("whole_seconds") else reserved
        ready_assets[side].update(*(units[member]["assets"] for member in keys))
        pending.remove(node)

    limits = []
    for side, row in totals.items():
        host = profiles[side]
        row["finish_ms"] = clock[side] + host["shutdown_ms"]
        row["wait_ms"] = row["finish_ms"] - row["active_ms"] - row["download_ms"]
        row["billed_wall_ms"] = row["finish_ms"]
        row["cost_micros"] = ceil_div(row["billed_wall_ms"] * host["rate_micros_per_hour"], 3_600_000)
        row["output_bytes"] = row["useful_output_bytes"] + row["extra_bytes"]
        margin_bytes = ceil_div(3 * row["output_bytes"], 2)
        row["warm_peak_bytes"] = sum(row[key] for key in (
            "expanded_bytes", "index_bytes", "runtime_bytes", "temporary_bytes", "archive_bytes", "backup_bytes"
        )) + margin_bytes + host["reserve_bytes"]
        row["cold_peak_bytes"] = row["warm_peak_bytes"] + row["download_bytes"]
        row["peak_bytes"] = row["warm_peak_bytes"] + row["remaining_bytes"]
        for measured, cap in (("peak_bytes", "storage_bytes"), ("finish_ms", "wall_ms"),
                              ("reservation_ms", "reservation_ms"), ("remaining_bytes", "download_quota_bytes"),
                              ("transfer_bytes", "transfer_quota_bytes"), ("cost_micros", "budget_micros")):
            if row[measured] > host[cap]:
                limits.append(dict(side=side, measure=measured, required=row[measured], limit=host[cap]))
    unique = set().union(*needs.values())
    physical = {key: sum(row[key] for row in totals.values()) for key in (
        "download_bytes", "expanded_bytes", "index_bytes", "runtime_bytes", "remaining_bytes",
        "output_bytes", "useful_output_bytes", "extra_bytes", "archive_bytes", "backup_bytes", "transfer_bytes", "inference_ms",
        "active_ms", "billed_wall_ms", "cost_micros")}
    unique_download = sum(assets[key]["download_bytes"] for key in unique)
    return dict(hosts=totals, physical=physical, unique_download_bytes=unique_download,
                redundant_download_bytes=physical["download_bytes"] - unique_download,
                makespan_ms=max(row["finish_ms"] for row in totals.values()),
                critical_path_lower_bound_ms=max(critical.values(), default=0), limits=limits)


def ratios(account):
    left, right = (account["hosts"][side] for side in SIDES)
    return tuple(Fraction(abs(left[key] - right[key]), left[key] + right[key] or 1) for key in METRICS)


def solve(units, assets, profiles, links, *, node_limit, tolerance, stratum_limits, both_sides=(), missing_inputs=()):
    topological({key: row["depends"] for key, row in units.items()})
    groups = components(units, links)
    replicated = {key for key, row in units.items() if row["eligible"] == list(SIDES) and row["replicated"]}
    allowed = {}
    for group, keys in groups.items():
        require(not replicated.intersection(keys) or set(keys) <= replicated, "replicated and movable work cannot share custody")
        if set(keys) <= replicated:
            continue
        allowed[group] = sorted(set.intersection(*(set(units[key]["eligible"]) for key in keys)))
        require(allowed[group], f"contradictory host pins in ownership group {group}")

    missing = list(missing_inputs)
    for side, host in profiles.items():
        for field in HOST_FIELDS:
            if not uint(host.get(field)) or field.endswith("_per_second") and not host[field]:
                missing.append(f"profiles.{side}.{field}")
        for field in ("common_assets", "cache"):
            if host.get(field) is None:
                missing.append(f"profiles.{side}.{field}")
    for key, row in units.items():
        for field in ("assets", "cell_count", "earliest_ms"):
            if row[field] is None:
                missing.append(f"work.{row['label']}.{field}")
        for side in row["eligible"]:
            if not integer_fields(row["costs"].get(side, {}), COST_FIELDS):
                missing.append(f"work.{row['label']}.costs.{side}")
    for key, asset in assets.items():
        if not integer_fields(asset, ASSET_FIELDS):
            missing.append(f"assets.{key}.measurements")
    if missing:
        return dict(status="MISSING_INPUTS", missing=sorted(set(missing)), assignments={
            key: list(SIDES) if key in replicated else allowed[owner] if len(allowed[owner]) == 1 else []
            for owner, keys in groups.items() for key in keys
        }, recommendation="collect the listed workload, profile, and capacity measurements")

    def placements(choice):
        return {key: side for group, side in choice.items() for key in groups[group]}

    def measure(choice):
        assigned = placements(choice)
        schedule = {(side, key) for key, side in assigned.items()}
        schedule.update((side, key) for key in replicated for side in SIDES)
        return accounting(units, assets, profiles, schedule)

    def strata_ok(choice):
        delta = defaultdict(int)
        for key, side in placements(choice).items():
            for field, count in units[key]["strata"].items():
                delta[field] += count if side == "A" else -count
        return all(abs(delta[field]) <= limit for field, limit in stratum_limits.items())

    fixed = {group: hosts[0] for group, hosts in allowed.items() if len(hosts) == 1}
    movable = sorted(set(allowed) - fixed.keys())
    best = best_exact = best_tolerated = rejected = None
    nodes = 0
    truncated = False

    def inspect(choice):
        nonlocal best, best_exact, best_tolerated, rejected
        assigned = placements(choice)
        if both_sides and {assigned[key] for key in both_sides} != set(SIDES):
            return
        result = measure(choice)
        imbalance = ratios(result)
        order = (max(imbalance), sum(imbalance), result["makespan_ms"], result["redundant_download_bytes"],
                 tuple(sorted(key for key, side in assigned.items() if side == "A")))
        if result["limits"] or not strata_ok(choice):
            if rejected is None or (len(result["limits"]), order) < rejected[0]:
                rejected = ((len(result["limits"]), order), result["limits"] or [{"measure": "stratum limits"}])
            return None
        candidate = (order, choice.copy(), result)
        if best is None or order < best[0]:
            best = candidate
        if order[0] == 0 and (best_exact is None or order < best_exact[0]):
            best_exact = candidate
        if (tolerance is not None and all(ratio * 1_000_000 <= tolerance[key]
                for key, ratio in zip(METRICS, imbalance)) and (best_tolerated is None or order < best_tolerated[0])):
            best_tolerated = candidate

    group_assets = {group: set().union(*(set(units[key]["assets"]) for key in groups[group])) for group in allowed}
    if len(movable) > EXACT_LIMIT:
        # The seed uses non-additive acquisition and both hosts' measured workloads.
        used = {side: set(profiles[side]["common_assets"]) for side in SIDES}
        totals = {side: [0] * 5 for side in SIDES}

        def weight(group, side):
            keys = groups[group]
            return [sum(units[key]["cell_count"] * units[key]["costs"][side]["output_per_cell"] for key in keys),
                    sum(units[key]["costs"][side]["work_ms"] for key in keys)]

        def increment(group, side):
            unique = group_assets[group] - used[side]
            size = [sum(assets[key][field] for key in unique) for field in METRICS[:2]]
            output, work = weight(group, side)
            return [*size, output, work, work]

        scales = [max(1, *(sum(increment(group, side)[index] for group in allowed if side in allowed[group])
                           for side in SIDES)) for index in range(5)]
        choice = fixed.copy()

        def add(group, side):
            totals[side] = [a + b for a, b in zip(totals[side], increment(group, side))]
            used[side].update(group_assets[group])

        for group, side in fixed.items():
            add(group, side)
        ordered = sorted(movable, key=lambda group: (-max(Fraction(val, scale) for side in SIDES
                         for val, scale in zip(increment(group, side), scales)), group))
        for group in ordered:
            def rank(side):
                peer = "B" if side == "A" else "A"
                values = [Fraction(abs(a + b - c), scale) for a, b, c, scale in
                          zip(totals[side], increment(group, side), totals[peer], scales)]
                return max(values), sum(values), side
            side = choice[group] = min(SIDES, key=rank)
            add(group, side)
        inspect(choice)
        # Evaluate one pass of moves and swaps, then explore a fixed number of search nodes.
        for left, right in chain(((key, None) for key in movable), combinations(movable, 2)):
            if nodes >= node_limit // 4:
                break
            if right is not None and choice[left] == choice[right]:
                continue
            candidate = choice.copy()
            candidate[left] = "B" if choice[left] == "A" else "A"
            if right is not None:
                candidate[right] = choice[left]
            nodes += 1
            inspect(candidate)
            if best:
                choice = (best_exact or best_tolerated or best)[1].copy()

    # Prefix capacities are monotonic as ownership groups are added.
    refs = {side: Counter() for side in SIDES}
    footprint = {key: sum(asset[field] for field in ("expanded_bytes", "index_bytes", "runtime_bytes"))
                 for key, asset in assets.items()}
    caches = {side: set(host["cache"]) for side, host in profiles.items()}
    used = {side: [0, host["reserve_bytes"], host["setup_ms"] + host["shutdown_ms"]]
            for side, host in profiles.items()}
    reservations = {(group, side): sum(units[key]["costs"][side]["reservation_ms"] for key in groups[group])
                    for group, sides in allowed.items() for side in sides}
    caps = {side: [host[field] for field in ("download_quota_bytes", "storage_bytes", "reservation_ms")]
            for side, host in profiles.items()}

    def adjust(side, hashes, reserved, change):
        counts, usage = refs[side], used[side]
        usage[2] += change * reserved
        for key in hashes:
            before = counts[key]
            counts[key] += change
            if not before or not counts[key]:
                usage[0] += change * (0 if key in caches[side] else assets[key]["download_bytes"])
                usage[1] += change * footprint[key]

    common = set().union(*(units[key]["assets"] for key in replicated))
    for side, host in profiles.items():
        adjust(side, common | set(host["common_assets"]),
               sum(units[key]["costs"][side]["reservation_ms"] for key in replicated), 1)
    for group, side in fixed.items():
        adjust(side, group_assets[group], reservations[group, side], 1)

    choice = fixed.copy()
    # Each frame installs one ownership decision and later rolls it back.
    pending = [(0, None, 1)]
    while pending:
        index, side, change = pending.pop()
        if side is not None:
            group = movable[index - 1]
            adjust(side, group_assets[group], reservations[group, side], change)
            if change < 0:
                del choice[group]
                continue
            choice[group] = side
            pending.append((index, side, -1))
        if nodes >= node_limit:
            truncated = True
            break
        nodes += 1
        if index == len(movable):
            inspect(choice)
        elif all(all(value <= cap for value, cap in zip(used[name], caps[name])) for name in SIDES):
            leader = best_exact or best_tolerated or best
            preferred = leader[1][movable[index]] if leader else "A"
            pending.extend(((index + 1, "B" if preferred == "A" else "A", 1), (index + 1, preferred, 1)))
    if not best:
        return dict(status="SEARCH_LIMIT" if truncated else "NO_CAPACITY", nodes=nodes,
                    search_complete=not truncated, limiting_constraints=rejected[1] if rejected else [],
                    assignments={}, recommendation="review authorized capacity or continue the deterministic search")
    best_key, choice, result = best_exact or best_tolerated or best
    deltas = {}
    for metric, ratio in zip(METRICS, ratios(result)):
        left, right = (result["hosts"][side][metric] for side in SIDES)
        deltas[metric] = dict(difference=abs(left - right), imbalance=str(ratio),
                              shares={side: str(Fraction(value, left + right) if left or right else Fraction(1, 2))
                                      for side, value in zip(SIDES, (left, right))},
                              deviation_percentage_points=str(50 * ratio))
    exact = best_key[0] == 0
    relaxed = best_tolerated is not None
    baseline = None
    if all(integer_fields(row["costs"].get("A", {}), COST_FIELDS) for row in units.values()):
        reference = accounting(units, assets, {"A": profiles["A"]},
                               {("A", key) for key in units})
        if not reference["limits"]:
            baseline = reference
    assigned = {key: [side] for key, side in placements(choice).items()}
    assigned.update({key: list(SIDES) for key in replicated})
    return dict(status="EXACT_ESTIMATE" if exact else "SEARCH_LIMIT" if truncated else "PROVEN_INFEASIBLE",
                assignments=assigned, forecast=result, single_host_baseline=baseline,
                estimated_speedup=str(Fraction(baseline["makespan_ms"], result["makespan_ms"]))
                if baseline and result["makespan_ms"] else None,
                objective=dict(max_imbalance=str(best_key[0]), total_imbalance=str(best_key[1]),
                               certified_max_lower_bound=str(best[0][0] if not truncated else Fraction(0))),
                deltas=deltas, nodes=nodes, search_complete=not truncated, within_tolerance=relaxed,
                limiting_groups=sorted(choice, key=lambda group: (-sum(
                    units[key]["costs"][choice[group]]["work_ms"] for key in groups[group]), group))[:5],
                recommendation=("verify target measurements and independent approvals" if exact else
                                "review the achieved deltas and independently approve explicit tolerances before execution"))
