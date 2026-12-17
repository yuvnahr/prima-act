"""Plan and execute the primary paired strict-reuse estimation study."""

from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager
import ctypes
import json
from math import isclose, isfinite
import os
from pathlib import Path
import re
from shutil import disk_usage
import sys
from time import perf_counter_ns
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .cells import materialize_cell, score_cell, seal
from .certificate import PROFILE, configuration
from .data import connected_groups, file_hash, normalize, validate_source
from .local_preflight import PARTITION_STORAGE, partition_storage, require_storage, storage_probe, storage_volumes
from .resource_profile import destinations, load_profiles, observed_resources
from .models import CALLBACK_SECONDS
from .packing import RANKED_CONTEXT
from .paired_analysis import reference as reference_estimates
from .paired_design import CROSSED_ARMS, INTERACTION, NINE_ARMS, POLICIES, paired_contrasts, validate_design
from .paired_inventory import SESSION, ExecutionInventory, durable_json, output_inventory, path_pair
from .paired_registration import require_pins
from .quick_plan import V2_POLICY
from .quick_process import (NS, PARENT_STOP, monotonic_clock, owned_work_stop, parent_deadline, run_owned,
                            shortfall_seconds, whole_unit_admission)
from .scoring import strict_observation
from .serve import ARMS, LIMITS
from .statistics import bootstrap_cluster, fixed_mixture_bootstrap


OPAQUE = re.compile(r"[0-9a-f]{64}")
SCORING_SEAL = "scoring-input.json"


def policy_arm(depth, policy, min_reader_ns):
    selected = POLICIES.get(policy)
    settings = dict(V2_POLICY, min_reader_ns=min_reader_ns, strict_reuse=selected is not None)
    if selected not in {None, "legacy"}:
        settings["reuse_policy"] = selected
    arm = dict(ARMS["C" if policy == "c" else "B"], retrieval=depth, scoring_profile=PROFILE, serving_v2=settings)
    if policy == "ranked-context":
        arm["packing"] = RANKED_CONTEXT
    return arm


def study_grid(public, registration):
    """Construct the paid grid from only the frozen public stream inputs."""
    require(type(public["schema"]) is int and public["schema"] in (1, 2) and public["purpose"] == "paired-strict-estimation"
            and public.keys() == {"schema", "purpose", "schedule", "initial", "blocks"}
            and public["schedule"] in {"open-loop", "natural", "scaled-natural"}, "unknown or nonpublic study input")
    require(registration["mode"] == "estimation" and registration["status"] == "frozen" and
            registration["data"]["public_sha256"] == digest(encode(public)), "study inputs differ from the frozen estimation design")
    records = public["initial"]
    require(len({row["source_id"] for row in records}) >= 100 and
            len(records) == len({(row["source_id"], row["revision"]) for row in records}),
            "the comparison requires 100 visible sources and unique original revisions")
    for row in records:
        validate_source(row)
    caps = registration["caps"]
    require(caps.keys() == (LIMITS | {"certificate_pairs": 0}).keys() and all(type(cap) is int and cap >= 0 for cap in caps.values()),
            "invalid frozen study caps")
    blocks = public["blocks"]
    require(blocks and len({row["id"] for row in blocks}) == len(blocks), "duplicate or empty stream blocks")
    crossed = public["schema"] == 2
    roster = CROSSED_ARMS if crossed else POLICIES
    context_control = registration.get("ranked_context_control", False)
    require(type(context_control) is bool and (crossed or not context_control), "ranked context needs the crossed study schema")
    if context_control:
        roster = NINE_ARMS
    block_fields = {"id", "demands", "events", "order", "source_families", "window_ns", "seed"}
    if not crossed:
        block_fields.add("retrieval")
    histories, demand_identity = [], {}
    for block in blocks:
        name, offers, events = block["id"], block["demands"], block["events"]
        require(block.keys() == block_fields and (crossed or block["retrieval"] in {"fixed32", "full100"})
                and OPAQUE.fullmatch(name) and type(block["seed"]) is int
                and type(block["window_ns"]) is int and block["window_ns"] > 0 and len(offers) == len({row["id"] for row in offers}) > 0
                and type(block["source_families"]) is list and block["source_families"]
                and all(OPAQUE.fullmatch(value) for value in block["source_families"])
                and len(block["order"]) == len(roster) and set(block["order"]) == roster.keys(), "invalid stream or policy roster")
        for row in offers:
            require(row.keys() == {"id", "group", "question", "arrival", "deadline", "stratum"}
                    and OPAQUE.fullmatch(row["id"]) and OPAQUE.fullmatch(row["group"]) and type(row["question"]) is str
                    and row["question"].strip() and type(row["arrival"]) is type(row["deadline"]) is int
                    and 0 <= row["arrival"] < row["deadline"] <= block["window_ns"]
                    and type(row["stratum"]) is str and row["stratum"], "invalid public demand or time")
            identity = (row["group"], row["question"])
            require(demand_identity.setdefault(row["id"], identity) == identity, "repeated offer changes its public question or family")
        require(len(events) == len({row["id"] for row in events}), "duplicate public edit identity within a stream")
        for row in events:
            require(row.keys() == {"id", "arrival", "record"} and type(row["arrival"]) is int
                    and 0 <= row["arrival"] < block["window_ns"] and OPAQUE.fullmatch(row["id"]), "invalid public edit")
            validate_source(row["record"])
        histories.append((name, {"family:" + key for key in block["source_families"]} |
            {"family:" + row["group"] for row in offers} | {"query:" + normalize(row["question"]) for row in offers} |
            {"edited:" + row["record"]["source_id"] for row in events}))
    groups = connected_groups([row["id"] for row in blocks], histories)
    expected_groups = registration["independent_groups"]
    require(type(expected_groups) is int and len(set(groups.values())) == expected_groups, "independent study groups differ from the plan")
    validate_design(public, registration, roster, groups)

    result = []
    corpus_pin, registration_pin = digest(encode(records)), digest(encode(registration))
    compact = "design_schema" in registration
    for block_index, block in enumerate(blocks):
        name, offers, events = block["id"], block["demands"], block["events"]
        for position, arm_key in enumerate(block["order"]):
            depth, policy = roster[arm_key] if crossed else (block["retrieval"], arm_key)
            arm = policy_arm(depth, policy, registration["min_alternate_reader_ns"])
            result.append(dict(key=f"{name}-{arm_key}", arm_name=policy, block=name, group=groups[name], seed=block["seed"],
                               arm=arm, events=events, demands=offers, caps=caps, model=registration["model"],
                               reader_output_cap=registration["reader_output_cap"], certificate=configuration(arm, caps),
                               registration_sha256=registration_pin, corpus_sha256=corpus_pin,
                               settings={}, worker="registered", source_window_ns=block["window_ns"], drain=False))
            if compact:
                result[-1]["storage"] = [f"{block_index:06x}", str(position)]
    return result


def study_preflight(args):
    registration = read_json(args.registration.read_bytes())
    assets = {name: bool(path and path.is_file()) for name, path in (
        ("public_schedule", args.public), ("private_truth", args.truth), ("worker_python", args.worker_python),
        ("models", args.models), ("study_attestation", args.study_attestation),
    )}
    library = args.library or os.environ.get("PRIMA_NATIVE_LIBRARY")
    if library is not None:
        assets["native_library"] = Path(library).is_file()
    free = None
    if args.out:
        target = args.out.resolve()
        parent = next(folder for folder in (target, *target.parents) if folder.is_dir())
        free = disk_usage(parent).free
    result = dict(kind="paired-strict-estimation-plan", registration_sha256=digest(encode(registration)),
                  eligibility="requires independent scope, truth and exposure verification", assets_present=assets,
                  missing_assets=sorted(name for name, present in assets.items() if not present),
                  native_lookup="explicit" if library is not None else "automatic at execution",
                  available_output_bytes=free,
                  preparation_reference=dict(ram_bytes=16 * 1024**3, cuda_free_vram_mib=3072,
                                             fresh_cache_bytes=18 * 1024**3))
    if registration.get("status") == "unsigned template":
        require(registration["mode"] == "estimation" and registration["approval"] is None and registration["operations"] == {}
                and not args.public, "template preflight needs the unsigned estimation design without a candidate roster")
        return result | dict(status="awaiting frozen inputs", schedule=None, cells=None, offers=None, independent_groups=None,
                             offers_by_arm=dict.fromkeys(registration["arms"]), grid_sha256=None,
                             scheduled_window_seconds=None, wall_seconds=None, minimum_output_free_bytes=None)
    require(assets["public_schedule"], "frozen paired preflight needs its public schedule")
    public = read_json(args.public.read_bytes())
    grid = study_grid(public, registration)
    offers = Counter()
    for cell in grid:
        offers[cell["key"].removeprefix(cell["block"] + "-")] += len(cell["demands"])
    execution = registration.get("execution", {})
    if args.truth and args.truth.is_file():
        require(file_hash(args.truth) == registration["data"]["truth_sha256"], "private truth bytes differ from the registration")
    if host := registration.get("host"):
        provided = {name: path for name, path in (("models", args.models), ("worker_python", args.worker_python),
                                                 ("library", library)) if path and Path(path).is_file()}
        require_pins({name: host["assets"][name] for name in provided},
                     {name: file_hash(path) for name, path in provided.items()}, "provided host assets differ from the registration")
        require(not args.device or args.device == host["device"], "provided device differs from the registered host")
    return result | dict(status="public schedule verified", schedule=public["schedule"], cells=len(grid),
                         offers=sum(offers.values()), offers_by_arm=dict(sorted(offers.items())),
                         independent_groups=registration["independent_groups"], grid_sha256=digest(encode(grid)),
                         scheduled_window_seconds=sum(cell["source_window_ns"] for cell in grid) / NS,
                         wall_seconds=execution.get("wall_seconds"), minimum_output_free_bytes=execution.get("minimum_output_free_bytes"))


def estimated_interval(sample, weights, draws, seed):
    if len({row["block"] for row in sample}) < 3:
        return None
    result = (fixed_mixture_bootstrap(sample, weights, seed=seed, draws=draws) if weights else
              bootstrap_cluster(sample, seed=seed, draws=draws))
    if result["ci95"] and isclose(*result["ci95"], rel_tol=1e-12, abs_tol=1e-12):
        result.update(ci95=None, lower95=None, upper95=None)
    return result


def reader_estimates(rows, weights, draws, seed):
    observed = []
    for row in rows:
        a, b = ((row[role] or {}).get("reader_cuda_ns") for role in ("base", "candidate"))
        require(all(value is None or type(value) is int and value >= 0 for value in (a, b)), "invalid paired reader CUDA cost")
        if a is not None and b is not None:
            observed.append((row, a, b))
    costs = dict(reader_cuda_estimand="fixed stratum mixture" if weights else "equal offered pairs",
                 reader_cuda_observed_pairs=len(observed), reader_cuda_totals_ns=None, reader_cuda_mean_ns=None,
                 reader_cuda_ns_per_offer_delta=None, reader_cuda_ratio=None,
                 reader_cuda_delta_bootstrap=None, reader_cuda_ratio_bootstrap=None)
    if len(observed) != len(rows):
        return costs
    strata = Counter(row["stratum"] for row in rows)
    sample = [dict(block=row["block"], stratum=row["stratum"], weight=1, a=a, b=b) for row, a, b in observed]
    rates = [weights[row["stratum"]] / strata[row["stratum"]] if weights else 1 / len(rows) for row in rows]
    mean_a = sum(weight * a for weight, (_, a, _) in zip(rates, observed, strict=True))
    mean_b = sum(weight * b for weight, (_, _, b) in zip(rates, observed, strict=True))
    return costs | dict(
        reader_cuda_totals_ns=dict(reference=sum(a for _, a, _ in observed), candidate=sum(b for _, _, b in observed)),
        reader_cuda_mean_ns=dict(reference=mean_a, candidate=mean_b), reader_cuda_ns_per_offer_delta=mean_b - mean_a,
        reader_cuda_ratio=mean_b / mean_a if mean_a else None,
        reader_cuda_delta_bootstrap=estimated_interval([dict(row, delta=row["b"] - row["a"]) for row in sample], weights, draws, seed),
        reader_cuda_ratio_bootstrap=(estimated_interval([dict(row, delta=row["b"], denominator=row["a"]) for row in sample],
                                                       weights, draws, seed) if mean_a else None))


def paired_estimates(grid, scores, *, weights=None, draws=1000, seed=20261201):
    require(type(draws) is int and draws > 0 and type(seed) is int, "invalid frozen analysis draws or seed")
    by_arm = defaultdict(dict)
    for row in grid:
        cohort = by_arm[row["arm"]["retrieval"], row["arm_name"]]
        require(row["block"] not in cohort, "duplicate paired study cell")
        cohort[row["block"]] = row
    output = []
    for base, target in paired_contrasts(by_arm):
        retrieval, reference = base
        target_depth, candidate = target
        require(by_arm[base].keys() == by_arm[target].keys(), "unmatched paired blocks")
        rows = []
        for block, baseline in by_arm[base].items():
            tested = by_arm[target][block]
            require(tested["demands"] == baseline["demands"] and tested["events"] == baseline["events"], "unmatched paired schedule")
            for offer in baseline["demands"]:
                a, b = (scores.get((spec["key"], offer["id"])) for spec in (baseline, tested))
                rows.append(dict(block=baseline["group"], stratum=offer["stratum"], base=a, candidate=b))
        if weights is not None:
            strata = {row["stratum"] for row in rows}
            require(strata == weights.keys() and all(type(w) in (int, float) and isfinite(w) and w > 0 for w in weights.values())
                    and abs(sum(weights.values()) - 1) < 1e-9, "frozen mixture does not cover the offered strata")
        assigned = defaultdict(list)
        for row in rows:
            assigned[row["stratum"] if weights else "all"].append(row)
        mixture = weights or {"all": 1}
        block_sizes = Counter(row["block"] for row in rows)
        winning_blocks = Counter()
        complete, wins, losses, low, high, block_low, block_high = [], 0, 0, 0.0, 0.0, 0.0, 0.0
        for stratum, pairs in assigned.items():
            weight = mixture[stratum] / len(pairs)
            for pair in pairs:
                a, b = (pair[key]["strict"] if pair[key] is not None else None for key in ("base", "candidate"))
                lower = (b or 0) - (a if a is not None else 1)
                upper = (b if b is not None else 1) - (a or 0)
                low += weight * lower
                high += weight * upper
                block_weight = 1 / (len(block_sizes) * block_sizes[pair["block"]])
                block_low += block_weight * lower
                block_high += block_weight * upper
                if a is not None and b is not None:
                    wins += b > a
                    losses += b < a
                    if b > a:
                        winning_blocks[pair["block"]] += 1
                    complete.append(dict(block=pair["block"], stratum=stratum, delta=b - a, weight=1))
        interval = None
        if len(complete) == len(rows) and wins + losses:
            interval = estimated_interval(complete, weights, draws, seed)
        outcomes = {}
        for role in ("base", "candidate"):
            observed = [pair[role] for pair in rows if pair[role] is not None]
            outcomes[role] = dict(observed=len(observed), strict=sum(row["strict"] == 1 for row in observed),
                                  operational=sum(row.get("operational") is True for row in observed),
                                  semantic_harm=sum(row.get("semantic_harm") is True for row in observed),
                                  unresolved_semantic=sum(row.get("semantic_harm") is None for row in observed))
        result = dict(retrieval=retrieval, reference=reference, candidate=candidate, offered_pairs=len(rows),
                      observed_pairs=len(complete), independent_groups=len(block_sizes),
                      wins=wins, losses=losses, ties=len(complete) - wins - losses, bounds=[low, high], outcomes=outcomes,
                      yield_estimand="fixed stratum mixture" if weights else "equal offered pairs",
                      equal_block_bounds=[block_low, block_high], winning_blocks=len(winning_blocks),
                      largest_block_win_share=max(winning_blocks.values()) / wins if wins else None,
                      bootstrap=interval, **reader_estimates(rows, weights, draws, seed))
        if target_depth != retrieval:
            result["candidate_retrieval"] = target_depth
        output.append(result)
    return output


def depth_by_reuse(grid, scores, *, weights, draws, seed):
    """Estimate the same-offer Full100 reuse effect minus the fixed32 effect."""
    cells = {(spec["block"], spec["arm"]["retrieval"], spec["arm_name"]): spec for spec in grid}
    endpoints = [(*NINE_ARMS[arm], sign) for arm, sign in INTERACTION]
    rows = []
    for (block, depth, name), base in cells.items():
        if (depth, name) != ("fixed32", "restart"):
            continue
        trials = [(cells[block, retrieval, policy], sign) for retrieval, policy, sign in endpoints]
        require(all(spec["demands"] == base["demands"] and spec["events"] == base["events"]
                    and spec["group"] == base["group"] for spec, _ in trials), "unmatched crossed interaction schedule")
        for offer in base["demands"]:
            terms = [(scores.get((spec["key"], offer["id"]), {}).get("strict"), sign) for spec, sign in trials]
            known = sum(value * sign for value, sign in terms if value is not None)
            missing = [sign for value, sign in terms if value is None]
            rows.append(dict(block=base["group"], stratum=offer["stratum"], delta=known, weight=1,
                             lower=known - missing.count(-1), upper=known + missing.count(1), observed=not missing))
    sizes = Counter(row["stratum"] for row in rows)
    block_sizes = Counter(row["block"] for row in rows)
    observed = sum(row["observed"] for row in rows)
    rates = [weights[row["stratum"]] / sizes[row["stratum"]] if weights else 1 / len(rows) for row in rows]
    equal_blocks = [1 / (len(block_sizes) * block_sizes[row["block"]]) for row in rows]
    bounds = [sum(rate * row[key] for rate, row in zip(rates, rows, strict=True)) for key in ("lower", "upper")]
    equal_block_bounds = [sum(rate * row[key] for rate, row in zip(equal_blocks, rows, strict=True)) for key in ("lower", "upper")]
    return dict(offered=len(rows), observed=observed, independent_groups=len(block_sizes), bounds=bounds,
                equal_block_bounds=equal_block_bounds, estimand="fixed stratum mixture" if weights else "equal offered interactions",
                bootstrap=estimated_interval(rows, weights, draws, seed) if observed == len(rows) else None)


@contextmanager
def study_lock(out):
    with (out / "study.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def require_unscored(out):
    require(not any((out / name).exists() for name in (SCORING_SEAL, "report.json", "partial-report.json")),
            "study measurement closed for offline scoring")


def execution_identity(grid, registration, approval, split=None):
    identity = dict(grid_sha256=digest(encode(grid)), approval_sha256=approval,
                    maximum_ns=(registration["execution"]["wall_seconds"] if split is None else split["wall_seconds"]) * NS)
    return identity if split is None else identity | {"two_host": split}


def initialize_execution(public, registration, out, approval, anchor, *, split=None):
    require(registration.get("design_schema") == 1, "execution commitments require a current crossed registration")
    out, anchor = path_pair(out, anchor)
    grid = study_grid(public, registration) if split is None else split[0]
    terms = None if split is None else split[1]
    out.mkdir(parents=True, exist_ok=True)
    anchor.mkdir(parents=True, exist_ok=True)
    with study_lock(out), study_lock(anchor):
        require_unscored(out)
        require(not output_inventory(out) and not list(anchor.glob("*.json")),
                "execution anchor requires a fresh output and fresh independent anchor")
        durable_json(out / "grid.json", grid)
        head = ExecutionInventory.initialize(anchor, execution_identity(grid, registration, approval, terms), output_inventory(out))
    return dict(status="execution-anchor-initialized", head_sha256=head)


def recover_execution(out, grid, inventory):
    """Under both leases, retain orphaned work and charge the full lost reservation."""
    active = inventory.active
    session = active["session"]
    files = output_inventory(out)
    require(all(files.get(path) == pin for path, pin in inventory.files.items()),
            "interrupted execution changed already committed evidence")
    blocks = {block_and_cell(out, spec)[0].relative_to(out).as_posix() for spec in grid}
    receipt = f"executions/{session}.json"
    for relative in files.keys() - inventory.files.keys():
        if relative in ("measurement.json", receipt, f"executions/{session}.log", f"executions/{session}.measurement.json",
                        f"executions/{session}.worker.log", f"executions/{session}.resources.jsonl",
                        f"executions/{session}.deferred"):
            continue
        parts = relative.split("/", 3)
        key = "/".join(parts[:2])
        require(len(parts) >= 3 and key in blocks and (parts[2] in {session, "complete.json"} or
                                                      parts[2].startswith(".complete.json.") and parts[2].endswith(".partial")),
                "abandoned execution has unaccounted artifacts")
    for block in blocks:
        relative = f"{block}/complete.json"
        if relative in files and relative not in inventory.files:
            marker = out / relative
            require(read_json(marker.read_bytes())["session"] == session, "uncommitted block refers to another execution")
            marker.replace(marker.parent / session / "abandoned-completion.json")
    if "measurement.json" in files and "measurement.json" not in inventory.files:
        (out / "measurement.json").replace(out / "executions" / f"{session}.measurement.json")
    terminal = active | dict(elapsed_ns=active["seconds"] * NS, exit_code=None,
                             reason="parent-lost-reservation-charged", usage_unknown=True)
    durable_json(out / receipt, terminal)
    return inventory.append("terminal", receipt=terminal, files=output_inventory(out))


def request_study_stop(out):
    require((out / "grid.json").is_file(), "an initialized paired run is required")
    active = []
    for path in (out / "executions").glob("*.json"):
        if SESSION.fullmatch(path.stem):
            receipt = read_json(path.read_bytes())
            if receipt["session"] == path.stem and "exit_code" not in receipt:
                active.append(path.stem)
    require(len(active) == 1, "paired study stop requires one active execution")
    session = active[0]
    (out / f"stop.{session}.request").touch(exist_ok=True)
    return dict(state="stop-requested", session=session)


def block_allowance_ns(specs):
    windows = sum(max(row["source_window_ns"], max(d["deadline"] for d in row["demands"])) for row in specs)
    return (5 * windows + 3) // 4 + 2 * NS


def paired_admission(specs, *, now_ns, authorized_stop_ns, stop_ns, reserve_ns, startup_ns, cold_upper_ns=0):
    """Price a complete first pending block; callers verify checkpoints and approval separately."""
    first = specs[0]["block"]
    block = [spec for spec in specs if spec["block"] == first]
    worker_stop = min(authorized_stop_ns, stop_ns) - reserve_ns
    cleanup = worker_stop - owned_work_stop(worker_stop, now_ns)
    return whole_unit_admission(first, now_ns=now_ns, authorized_stop_ns=authorized_stop_ns,
                                effective_stop_ns=stop_ns, components_ns=dict(
                                    startup=startup_ns,
                                    capture_audit_and_block_seal=max(block_allowance_ns(block), cold_upper_ns - startup_ns),
                                    job_cleanup=cleanup, finalization=reserve_ns)) | {
                                        "remaining_work_ids": list(dict.fromkeys(spec["block"] for spec in specs))}


def supervise_study(public, registration, out, seconds, approval_sha256, argv, *, anchor=None, trusted_head=None,
                    owned_command=None, campaign_clock=None, startup_ns=None, split=None, executing_host=None):
    require(os.name == "nt", "the paired-study process watchdog requires Windows")

    start = perf_counter_ns()
    if campaign_clock is not None:
        entered, tick = campaign_clock
        require(0 < entered <= start and -(2**31) <= tick < 2**32, "invalid paired campaign entry clock")
        start = entered
    else:
        boot_milliseconds = ctypes.WinDLL("kernel32").GetTickCount64
        boot_milliseconds.restype = ctypes.c_uint64
        tick = boot_milliseconds()
    clock = monotonic_clock(start, tick)
    execution = registration["execution"]
    maximum, free = execution["wall_seconds"], execution["minimum_output_free_bytes"]
    if split is not None:
        maximum = split[1]["wall_seconds"]
    require(type(maximum) is int and type(seconds) is int and 1 <= seconds <= maximum and type(free) is int and free > 0,
            "paired study needs an approved wall and disk budget")
    deadline = parent_deadline(start + seconds * NS)
    anchored = registration.get("design_schema") == 1
    reserve = (min(600 * NS, max(2 * NS, seconds * NS // 10)) if campaign_clock is not None
               else min(2 * NS, seconds * NS // 10) if anchored else 0)
    worker_deadline = deadline - reserve
    require(clock() < worker_deadline, "no paired work time remains after campaign preflight")
    grid = study_grid(public, registration) if split is None else split[0]
    out.mkdir(parents=True, exist_ok=True)
    require(disk_usage(out).free >= free, "study output volume lacks the approved headroom")
    with ExitStack() as locks:
        locks.enter_context(study_lock(out))
        require_unscored(out)
        sealed_grid = out / "grid.json"
        require(not sealed_grid.exists() or sealed_grid.read_bytes() == encode(grid), "study resume changes the sealed schedule")
        inventory = None
        if anchored:
            out, anchor = path_pair(out, anchor)
            locks.enter_context(study_lock(anchor))
            terms = None if split is None else split[1]
            inventory = ExecutionInventory(anchor, execution_identity(grid, registration, approval_sha256, terms), trusted_head)
            require(inventory.closure is None, "study measurement closed for offline scoring")
            if inventory.active:
                recovered = recover_execution(out, grid, inventory)
                print(json.dumps(dict(status="recovered-abandoned-reservation", head_sha256=recovered)), flush=True)
            inventory.verify(out)
            require(not (out / "measurement.json").exists(), "paired measurement has already completed")
        else:
            seal(out, "grid.json", grid)
        sessions = out / "executions"
        sessions.mkdir(exist_ok=True)
        grid_sha256 = digest(encode(grid))
        spent = inventory.spent_ns if inventory else 0
        for path in () if inventory else sessions.glob("*.json"):
            previous = read_json(path.read_bytes())
            elapsed = previous.get("elapsed_ns", previous["seconds"] * NS)
            require(previous["schema"] == 1 and previous["session"] == path.stem and previous["grid_sha256"] == grid_sha256
                    and previous["approval_sha256"] == approval_sha256 and type(elapsed) is int and elapsed >= 0,
                    "recovery changes the study execution identity")
            spent += elapsed
        require(spent + seconds * NS <= maximum * NS, "recovery would exceed the approved cumulative wall")
        session = uuid4().hex
        stop_requested = (out / f"stop.{session}.request").is_file
        record = dict(schema=1, session=session, seconds=seconds, grid_sha256=grid_sha256, approval_sha256=approval_sha256)
        if "PRIMA_PAIRED_TWO_HOST" in os.environ:
            record["reservation_sha256"] = read_json(os.environ["PRIMA_PAIRED_TWO_HOST"])["head_sha256"]
        guarded_dispatch = campaign_clock is not None or startup_ns is not None
        if inventory or guarded_dispatch:
            complete = {spec["block"] for spec, _ in completed_cells(out, grid, sessions=inventory.sessions if inventory else None)}
            pending = [spec for spec in grid if spec["block"] not in complete]
        if inventory:
            record.update(planned_blocks=sorted({spec["block"] for spec in pending}),
                          planned_offers=sorted({offer["id"] for spec in pending for offer in spec["demands"]}))
        resources = {}
        cold_upper_ns = 0
        locations = []
        if guarded_dispatch:
            startup = CALLBACK_SECONDS * NS if startup_ns is None else startup_ns
            if inventory and pending and "PRIMA_CAMPAIGN_PAIRED_RESOURCE_PROFILE" in os.environ:
                binding = json.loads(os.environ["PRIMA_CAMPAIGN_PAIRED_RESOURCE_PROFILE"])
                try:
                    profiles = load_profiles(Path(binding[0]), binding[1]) if binding else {}
                    identity = executing_host
                    if identity is None and split is None:
                        identity = registration.get("host")
                    blocks = dict.fromkeys(spec["block"] for spec in pending)
                    for block in blocks:
                        specs = [spec for spec in pending if spec["block"] == block]
                        estimated = observed_resources(
                            profiles, f"paired-study/{block}", identity=identity,
                            workload=specs, inputs=dict(registration_sha256=digest(encode(registration))),
                            paths=destinations(out, (), custody=anchor), cap_ns=maximum * NS - reserve,
                            safety_floor_ns=block_allowance_ns(specs))
                        require(estimated["reason_code"] == "priced", estimated.get(
                            "reason", f"{block} needs additional approved wall for the complete cold block"))
                        require("predicted_work_after_startup_ns" in estimated,
                                "paired resource profile must separately measure the worker startup component")
                        resources[block] = estimated
                    first = next(iter(resources.values()))
                    cold_upper_ns = max(first["predicted_ns"], startup + first["predicted_work_after_startup_ns"])
                    locations = [(role, Path(target), size) for estimate in resources.values()
                                 for role, target, size in estimate["required_incremental_bytes"]]
                    require_storage(storage_volumes(locations, output_floor=free, probe=True))
                except (OSError, ValueError) as error:
                    print(json.dumps(dict(status="whole-block-deferred", reason_code="resource_preflight",
                                          reason=str(error), worker_dispatched=False, reservation_created=False,
                                          head_sha256=inventory.head)), flush=True)
                    raise SystemExit(3) from error
            else:
                storage_probe(out, free)
                if inventory:
                    storage_probe(anchor)
            if pending:
                admission = paired_admission(pending, now_ns=clock(), authorized_stop_ns=start + seconds * NS,
                                             stop_ns=parent_deadline(deadline), reserve_ns=reserve, startup_ns=startup,
                                             cold_upper_ns=cold_upper_ns)
                if not admission["admitted"]:
                    print(json.dumps(admission | dict(status="whole-block-deferred", block=admission["work_id"],
                                                      worker_dispatched=False, reservation_created=False,
                                                      head_sha256=inventory.head if inventory else None)), flush=True)
                    raise SystemExit(3)
        require(clock() < worker_deadline, "no paired work time remains after verifying the execution checkpoint")
        started_head = inventory.append("start", receipt=record, prior_spent_ns=spent) if inventory else None
        durable_json(sessions / (session + ".json"), record)
        code = ("from prima_act.benchmarks.__main__ import main; "
                f"main(paired_session={session!r}, paired_anchor_head={started_head!r})")
        command = (owned_command(session, started_head) if owned_command else [sys.executable, "-B", "-c", code, *argv])
        usage = {}
        status = None
        reason = "launch-or-verification-failed"
        try:
            env = os.environ | {"PRIMA_STAGE_RESOURCES": str(sessions / f"{session}.resources.jsonl")}
            worker_deadline = parent_deadline(deadline) - reserve
            if resources:
                env[PARTITION_STORAGE] = json.dumps({block: entry["required_incremental_bytes"]
                                                    for block, entry in resources.items()})
                env["PRIMA_PAIRED_BLOCK_UPPER_NS"] = json.dumps({
                    block: entry["predicted_work_after_startup_ns"] for block, entry in resources.items()})
            if guarded_dispatch:
                env[PARENT_STOP] = str(owned_work_stop(worker_deadline, clock()))
            short_on_storage = any(row["additional_free_bytes"] for row in storage_volumes(locations, output_floor=free))
            fits = not (guarded_dispatch and pending) or paired_admission(
                pending, now_ns=clock(), authorized_stop_ns=start + seconds * NS, stop_ns=worker_deadline + reserve,
                reserve_ns=reserve, startup_ns=startup, cold_upper_ns=cold_upper_ns
            )["admitted"]
            if not fits or short_on_storage:
                status = 3
                usage.update(remaining_job_processes=0, worker_dispatched=False)
            else:
                status = run_owned(command, worker_deadline,
                                   sessions / (session + ".log"), env=env, clock=clock, usage=usage,
                                   cancelled=lambda: anchored and stop_requested())
            if status == 0:
                measurement = out / "measurement.json"
                require(measurement.is_file() and read_json(measurement.read_bytes()) ==
                        dict(session=session, grid_sha256=grid_sha256, cells=len(grid)),
                        "worker exited before sealing every paired cell")
            if inventory:
                require(usage.get("remaining_job_processes") == 0, "paired watchdog could not verify process cleanup")
            reason = "operator-stop" if anchored and stop_requested() else (
                "deadline" if status is None else "deferred-before-dispatch" if usage.get("worker_dispatched") is False else "exited")
            marker = sessions / f"{session}.deferred"
            if status == 3 and resources and marker.is_file():
                deferred = read_json(marker.read_bytes())
                sealed = {spec["block"] for spec, _ in completed_cells(out, grid)}
                next_block = next((spec["block"] for spec in pending if spec["block"] not in sealed), None)
                require(next_block and deferred["block"] == next_block and deferred["session"] == session
                        and (deferred["minimum_additional_seconds"] > 0 or deferred["additional_free_bytes"] > 0),
                        "worker deferral differs from next unsealed block")
                reason = "deferred-before-block"
        finally:
            files = output_inventory(out) if inventory else None
            if inventory and (reason == "launch-or-verification-failed" or clock() >= deadline):
                status = None if status is None else 1
                if reason != "launch-or-verification-failed":
                    reason = "cleanup-budget-exceeded"
            terminal = record | dict(elapsed_ns=clock() - start, exit_code=status, reason=reason, **usage)
            durable_json(sessions / (session + ".json"), terminal)
            if inventory:
                files[f"executions/{session}.json"] = digest(encode(terminal))
                head = inventory.append("terminal", receipt=terminal, files=files)
                if status != 0:
                    print(json.dumps(dict(status=reason, head_sha256=head)), flush=True)
    if status != 0:
        raise SystemExit(124 if status is None else status)
    result = dict(status="measurement-sealed", grid_sha256=record["grid_sha256"], execution=session,
                  next="run paired-study with --audit-only for the offline truth join")
    return result | {"head_sha256": head} if inventory else result


def verify_execution(public, registration, out, approval, anchor, trusted_head, *, active_session=None, close=False,
                     split=None):
    out, anchor = path_pair(out, anchor)
    require(split is None or not close, "side capture cannot authorize scoring closure")
    grid = study_grid(public, registration) if split is None else split[0]
    terms = None if split is None else split[1]
    identity = execution_identity(grid, registration, approval, terms)
    inventory = ExecutionInventory(anchor, identity, trusted_head)
    if active_session:
        path = out / "executions" / (active_session + ".json")
        require(inventory.active is not None and inventory.active["session"] == active_session
                and path.read_bytes() == encode(inventory.active), "worker does not own an anchored active session")
        return None
    inventory.verify(out)
    completed = list(completed_cells(out, grid, sessions=inventory.sessions))
    measurement = out / "measurement.json"
    complete = False
    if measurement.exists():
        row = read_json(measurement.read_bytes())
        terminal = inventory.sessions.get(row["session"], {})
        require(row == dict(session=row["session"], grid_sha256=identity["grid_sha256"], cells=len(grid))
                and len(completed) == len(grid) and terminal.get("exit_code") == 0
                and terminal.get("remaining_job_processes") == 0,
                "measurement completion disagrees with the execution inventory")
        complete = True
    if close and inventory.closure is None:
        inventory.append("close", truth_sha256=registration["data"]["truth_sha256"])
    if inventory.closure:
        require(inventory.closure["truth_sha256"] == registration["data"]["truth_sha256"], "scoring closure truth identity differs")
    return dict(status="complete" if complete else "interrupted", head_sha256=inventory.head,
                measurement_head_sha256=inventory.closure["prior"] if inventory.closure else inventory.head,
                scoring_closed=inventory.closure is not None, cumulative_wall_ns=inventory.spent_ns,
                sessions=len(inventory.sessions), audited_cells=len(completed), planned_cells=len(grid))


def block_and_cell(out, spec):
    if "storage" in spec:
        block, cell = spec["storage"]
        require(re.fullmatch(r"[0-9a-f]{6,}", block) and re.fullmatch(r"[0-8]", cell), "invalid compact cell path")
        return out / "b" / block, cell
    return out / "blocks" / spec["block"], spec["key"]


def completed_cells(out, grid, *, sessions=None):
    for spec in grid:
        block, directory = block_and_cell(out, spec)
        if (block / "complete.json").is_file():
            marker = read_json((block / "complete.json").read_bytes())
            require(marker.keys() == {"session", "cells"} and re.fullmatch(r"[0-9a-f]{32}", marker["session"])
                    and marker["cells"].keys() == {row["key"] for row in grid if row["block"] == spec["block"]},
                    "complete block has a different session or policy scope")
            require(sessions is None or marker["session"] in sessions, "complete block is orphaned from the execution inventory")
            cell = block / marker["session"] / directory
            require(file_hash(cell / "sealed.json") == marker["cells"][spec["key"]]
                    and (cell / "inputs.json").read_bytes() == encode(spec), "completed paired cell changed")
            yield spec, cell


def run_study(public, registration, out, serving, session, *, split=None):
    from .split_progress import CHANNEL, publish

    require_unscored(out)
    grid = study_grid(public, registration) if split is None else split[0]
    require_pins(registration["model"], serving.worker.provenance, "worker differs from the estimation registration")
    require(serving.output_cap == registration["reader_output_cap"], "reader cap differs from the estimation registration")
    require((out / "grid.json").read_bytes() == encode(grid), "execution differs from the durable study plan")
    receipt = read_json((out / "executions" / (session + ".json")).read_bytes())
    require(receipt["session"] == session and receipt["grid_sha256"] == digest(encode(grid)) and "exit_code" not in receipt,
            "missing active execution receipt")
    complete = {spec["key"] for spec, _ in completed_cells(out, grid)}
    imported = len(complete)
    measured = imported
    offers = sum(len(spec.get("demands", ())) for spec in grid if spec["key"] in complete)
    groups = defaultdict(list)
    for spec in grid:
        groups[spec["block"]].append(spec)
    weights = {block: block_allowance_ns(specs) for block, specs in groups.items()} if CHANNEL in os.environ else {}
    imported_weight = sum(weights.get(block, 0) for block, specs in groups.items() if specs[0]["key"] in complete)
    total_weight, done_weight = sum(weights.values()), imported_weight

    def progress(stage):
        publish(stage, completed=measured, total=len(grid), unit="cells", imported=imported, offers=offers,
                weights=[done_weight, total_weight, imported_weight] if weights else None)

    progress("capturing")
    for specs in groups.values():
        if specs[0]["key"] in complete:
            continue
        if PARENT_STOP in os.environ:
            block_id = specs[0]["block"]
            upper = extra_bytes = 0
            if "PRIMA_PAIRED_BLOCK_UPPER_NS" in os.environ:
                upper = json.loads(os.environ["PRIMA_PAIRED_BLOCK_UPPER_NS"])[block_id]
                require(type(upper) is int and upper > 0 and PARTITION_STORAGE in os.environ,
                        "missing paired block timing or volume requirements")
                extra_bytes = partition_storage(out, block_id)
            extra_bytes = max(extra_bytes, registration["execution"]["minimum_output_free_bytes"] - disk_usage(out).free)
            now = perf_counter_ns()
            required = now + max(block_allowance_ns(specs), upper)
            extra = shortfall_seconds(required, parent_deadline(required))
            if extra or extra_bytes:
                deferred = dict(status="whole-block-deferred", block=block_id, session=session,
                                minimum_additional_seconds=extra, additional_free_bytes=extra_bytes)
                if "PRIMA_PAIRED_BLOCK_UPPER_NS" in os.environ:
                    durable_json(out / "executions" / f"{session}.deferred", deferred)
                print(json.dumps(deferred), flush=True)
                raise SystemExit(3)
        block, _ = block_and_cell(out, specs[0])
        cells = {}
        for spec in specs:
            _, directory = block_and_cell(out, spec)
            path = block / session / directory
            materialize_cell(path, spec, public["initial"], serving)
            cells[spec["key"]] = file_hash(path / "sealed.json")
        seal(block, "complete.json", dict(session=session, cells=cells))
        measured += len(cells)
        offers += sum(len(spec.get("demands", ())) for spec in specs)
        done_weight += weights.get(specs[0]["block"], 0)
        progress("capturing")
    seal(out, "measurement.json", dict(session=session, grid_sha256=receipt["grid_sha256"], cells=len(grid)))
    progress("sealing")
    return dict(status="measurement-sealed", cells=len(grid))


def study_labels(truth, grid):
    offers = {}
    for spec in grid:
        for demand in spec["demands"]:
            identity = digest(encode([demand["group"], demand["question"]]))
            require(offers.setdefault(demand["id"], identity) == identity, "repeated offer changes its question or family")
    cases = truth["cases"]
    require(type(truth["schema"]) is int and truth["schema"] == 1 and truth.keys() == {"schema", "cases"}
            and cases.keys() == offers.keys(), "offline truth has a different offer roster")
    for key, case in cases.items():
        require(case.keys() == {"demand_sha256", "sources", "by_snapshot"} and case["demand_sha256"] == offers[key]
                and isinstance(case["sources"], list) and case["sources"] == sorted(set(case["sources"])) and case["sources"]
                and all(isinstance(source, str) and source for source in case["sources"])
                and isinstance(case["by_snapshot"], dict) and all(OPAQUE.fullmatch(k) for k in case["by_snapshot"]),
                "offline truth has a different demand or governing source roster")

    def label(demand, latest, _):
        case = cases[demand["id"]]
        visible = [[source, latest[source]["revision"], latest[source]["sha256"]] if source in latest else [source, None, None]
                   for source in case["sources"]]
        value = case["by_snapshot"].get(digest(encode(visible)))
        if value is not None:
            require(value.keys() == {"aliases", "support_sets", "provenance"} and isinstance(value["provenance"], str)
                    and value["provenance"].strip(), "offline truth is missing independent provenance")
        return value

    return label


def audit_study(public, registration, truth, out, *, approval=None, anchor=None, trusted_head=None):
    with ExitStack() as locks:
        locks.enter_context(study_lock(out))
        execution = {"status": "historical-content-only"}
        if registration.get("design_schema") == 1:
            out, anchor = path_pair(out, anchor)
            locks.enter_context(study_lock(anchor))
            execution = verify_execution(public, registration, out, approval, anchor, trusted_head, close=True)
        return score_study(public, registration, truth, out, execution=execution)


def score_study(public, registration, truth, out, *, execution):
    grid = study_grid(public, registration)
    require((out / "grid.json").read_bytes() == encode(grid), "audit differs from the durable study plan")
    completed = list(completed_cells(out, grid))
    closure = dict(grid_sha256=digest(encode(grid)), truth_sha256=registration["data"]["truth_sha256"],
                   cells={spec["key"]: file_hash(cell / "sealed.json") for spec, cell in completed})
    if "head_sha256" in execution:
        closure["execution_head_sha256"] = execution["head_sha256"]
    marker = out / SCORING_SEAL
    if marker.exists():
        require(marker.read_bytes() == encode(closure), "sealed study scoring inputs changed")
    else:
        seal(out, SCORING_SEAL, closure)
    return score_verified_cells(public, registration, truth, out, grid, completed, execution)


def score_verified_cells(public, registration, truth, out, grid, completed, execution):
    """Score previously verified captures against the original full denominator."""
    raw_truth = truth.read_bytes()
    require(digest(raw_truth) == registration["data"]["truth_sha256"], "scoring truth differs from registration")
    scored = {}
    observations = {}
    labels = study_labels(read_json(raw_truth), grid)
    for spec, cell in completed:
        score = score_cell(cell, public["initial"], labels, persist=False)
        trace = read_json((cell / "trace.json").read_bytes())
        terminals = {row["id"]: row for row in trace["rows"]}
        require(len(terminals) == len(trace["rows"]) and terminals.keys() == {row["id"] for row in score["rows"]},
                "scored demand set differs from its trace")
        for row in score["rows"]:
            terminal = terminals[row["id"]]
            times = [reply.get("cuda_stream_ns") for attempt in terminal["attempts"] for reply in attempt.get("reader", ())
                     if "reused_sha256" not in reply]
            cuda = sum(times) if (registration["model"].get("device") == "cuda" and len(times) == terminal["used"].get("reader_calls", 0)
                                  and all(type(value) is int and value >= 0 for value in times)) else None
            operational = bool(row["published"] and row["fresh"] and row["timely"])
            key = spec["key"], row["id"]
            scored[key] = dict(strict=strict_observation(row),
                                                  operational=operational,
                                                  semantic_harm=(None if row["published"] and row["ambiguous"] else
                                                                 row["published"] and (row["correct"] is False or row["complete"] is False)),
                                                  reader_cuda_ns=cuda)
            if registration.get("design_schema") == 1:
                unresolved = row["published"] and row["timely"] and row["ambiguous"]
                application = None if unresolved else bool(row["timely"] and row["correct"] and row["complete"])
                observations[key] = scored[key] | {name: row[name] for name in (
                    "published", "fresh", "timely", "correct", "complete", "queue_ns", "terminal_ns", "offer_lag_ns",
                    "attempt_count", "used", "outcome")} | dict(
                        application_success=application, unresolved_truth=row["ambiguous"],
                        validated_success=None if unresolved else bool(application and (row["fresh"] or row.get("certified"))),
                        cross_edit_certificate=bool(row.get("certified")),
                        cross_edit_validated=None if unresolved and row.get("certified") else bool(application and row.get("certified")),
                        stale_attempts=sum(attempt["outcome"] == "stale_frontier" for attempt in terminal["attempts"]),
                        reader_hits=sum("reused_sha256" in reply for attempt in terminal["attempts"]
                                        for reply in attempt.get("reader", ())),
                        retrieval_hits=sum((attempt.get("reuse") or {}).get("retrieval_decision") == "hit"
                                           for attempt in terminal["attempts"]))
    weights, draws, seed = (registration.get("mixture"), registration.get("analysis_draws", 1000),
                            registration.get("analysis_seed", 20261201))
    report = dict(kind="paired-strict-estimation", analysis="cluster-estimation-v2", cohort=public["schedule"],
                  offered_cells=len(grid), audited_cells=len(completed),
                  execution=execution,
                  estimates=paired_estimates(grid, scored, weights=weights, draws=draws, seed=seed))
    if public["schema"] == 2:
        report.update(analysis="cluster-estimation-v3", depth_by_reuse=depth_by_reuse(grid, scored, weights=weights, draws=draws, seed=seed))
    if registration.get("design_schema") == 1:
        rows = []
        for spec in grid:
            for offer in spec["demands"]:
                observed = observations.get((spec["key"], offer["id"]))
                rows.append(dict(cell=spec["key"], block=spec["block"], history=spec["group"], offer=offer["id"],
                                 arm=spec["key"].removeprefix(spec["block"] + "-"), stratum=offer["stratum"],
                                 observation_status="audited" if observed else "missing complete matched block",
                                 **(observed or {"strict": None, "reader_cuda_ns": None, "used": None})))
        independent = reference_estimates(rows, weights)
        for candidate, checked in zip(report["estimates"], independent["contrasts"], strict=True):
            require(candidate["offered_pairs"] == checked["offered"] and all(candidate[key] == checked[key]
                    for key in ("wins", "losses", "ties")) and all(isclose(left, right, rel_tol=0, abs_tol=1e-12)
                    for left, right in zip(candidate["bounds"], checked["bounds"]["mixture"], strict=True)),
                    "independent scheduled-offer contrast arithmetic differs")
        require(all(isclose(left, right, rel_tol=0, abs_tol=1e-12) for left, right in
                    zip(report["depth_by_reuse"]["bounds"], independent["interaction"]["bounds"]["mixture"], strict=True)),
                "independent depth interaction arithmetic differs")
        seal(out, "offers.json", rows)
        report.update(analysis="cluster-estimation-v4", offered_rows_sha256=digest(encode(rows)), independent_reference=independent)
    seal(out, "report.json" if execution["status"] == "complete" else "partial-report.json", report)
    return report
