"""Plan and execute the primary paired strict-reuse estimation study."""

from collections import defaultdict
import ctypes
from math import isfinite
import os
import re
from shutil import disk_usage
import sys
from time import perf_counter_ns
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .cells import materialize_cell, score_cell, seal
from .certificate import PROFILE, configuration
from .data import connected_groups, file_hash, validate_source
from .quick_plan import V2_POLICY
from .quick_process import NS, monotonic_clock, run_owned
from .serve import ARMS, LIMITS
from .statistics import bootstrap_cluster, fixed_mixture_bootstrap


POLICIES = {"restart": None, "coupled": "legacy", "independent": "independent-v2",
            "reader": "reader-only-v2", "retrieval": "retrieval-only-v2"}
OPAQUE = re.compile(r"[0-9a-f]{64}")


def study_grid(public, registration):
    """Construct the paid grid from only the frozen public stream inputs."""
    require(type(public["schema"]) is int and public["schema"] == 1 and public["purpose"] == "paired-strict-estimation"
            and public.keys() == {"schema", "purpose", "schedule", "initial", "blocks"}
            and public["schedule"] in {"open-loop", "natural", "scaled-natural"}, "unknown or nonpublic study input")
    require(registration["mode"] == "estimation" and registration["status"] == "frozen" and
            registration["data"]["public_sha256"] == digest(encode(public)), "study inputs differ from the frozen estimation design")
    records = public["initial"]
    require(len(records) >= 100, "the comparison requires at least 100 visible sources")
    for row in records:
        validate_source(row)
    caps = registration["caps"]
    require(caps.keys() == (LIMITS | {"certificate_pairs": 0}).keys() and all(type(cap) is int and cap >= 0 for cap in caps.values()),
            "invalid frozen study caps")
    blocks = public["blocks"]
    require(blocks and len({row["id"] for row in blocks}) == len(blocks), "duplicate or empty stream blocks")
    groups = connected_groups([row["id"] for row in blocks],
        [(block["id"], {offer["group"] for offer in block["demands"]} | set(block["source_families"])) for block in blocks])
    expected_groups = registration["independent_groups"]
    require(type(expected_groups) is int and len(set(groups.values())) == expected_groups, "independent study groups differ from the plan")
    result = []
    for block in blocks:
        name, offers, events, depth = block["id"], block["demands"], block["events"], block["retrieval"]
        require(block.keys() == {"id", "demands", "events", "retrieval", "order", "source_families", "window_ns", "seed"}
                and OPAQUE.fullmatch(name) and depth in {"fixed32", "full100"} and type(block["seed"]) is int
                and type(block["window_ns"]) is int and block["window_ns"] > 0 and len(offers) == len({row["id"] for row in offers}) > 0
                and type(block["source_families"]) is list and block["source_families"]
                and all(OPAQUE.fullmatch(value) for value in block["source_families"])
                and len(block["order"]) == len(POLICIES) and set(block["order"]) == POLICIES.keys(), "invalid stream or policy roster")
        for row in offers:
            require(row.keys() == {"id", "group", "question", "arrival", "deadline", "stratum"}
                    and OPAQUE.fullmatch(row["id"]) and OPAQUE.fullmatch(row["group"]) and type(row["question"]) is str
                    and row["question"].strip() and type(row["arrival"]) is type(row["deadline"]) is int
                    and 0 <= row["arrival"] < row["deadline"] <= block["window_ns"]
                    and type(row["stratum"]) is str and row["stratum"], "invalid public demand or time")
        for row in events:
            require(row.keys() == {"id", "arrival", "record"} and type(row["arrival"]) is int
                    and 0 <= row["arrival"] < block["window_ns"] and OPAQUE.fullmatch(row["id"]), "invalid public edit")
            validate_source(row["record"])
        for policy in block["order"]:
            selected = POLICIES[policy]
            settings = dict(V2_POLICY, min_reader_ns=registration["min_alternate_reader_ns"], strict_reuse=selected is not None)
            if selected not in {None, "legacy"}:
                settings["reuse_policy"] = selected
            arm = dict(ARMS["B"], retrieval=depth, scoring_profile=PROFILE, serving_v2=settings)
            result.append(dict(key=f"{name}-{policy}", arm_name=policy, block=name, group=groups[name], seed=block["seed"],
                               arm=arm, events=events, demands=offers, caps=caps, model=registration["model"],
                               reader_output_cap=registration["reader_output_cap"], certificate=configuration(arm, caps),
                               registration_sha256=digest(encode(registration)), corpus_sha256=digest(encode(records)),
                               settings={}, worker="registered", source_window_ns=block["window_ns"], drain=False))
    return result


def paired_estimates(grid, scores, *, weights=None, draws=1000, seed=20261201):
    by_arm = {(row["block"], row["arm_name"]): row for row in grid}
    output = []
    for reference, candidate in (("restart", "independent"), ("restart", "reader"), ("restart", "coupled"),
                                 ("restart", "retrieval"), ("reader", "independent"), ("coupled", "independent")):
        for retrieval in sorted({spec["arm"]["retrieval"] for spec in grid}):
            rows = []
            for baseline in (spec for spec in grid if spec["arm_name"] == reference and spec["arm"]["retrieval"] == retrieval):
                tested = by_arm[baseline["block"], candidate]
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
            complete, wins, losses, low, high = [], 0, 0, 0.0, 0.0
            for stratum, pairs in assigned.items():
                weight = mixture[stratum] / len(pairs)
                for pair in pairs:
                    a, b = (pair[key]["strict"] if pair[key] is not None else None for key in ("base", "candidate"))
                    low += weight * ((b or 0) - (a if a is not None else 1))
                    high += weight * ((b if b is not None else 1) - (a or 0))
                    if a is not None and b is not None:
                        wins += b > a
                        losses += b < a
                        complete.append(dict(block=pair["block"], stratum=stratum, delta=b - a, weight=1))
            interval = None
            if len(complete) == len(rows) and len({r["block"] for r in complete}) >= 3 and wins + losses:
                interval = (fixed_mixture_bootstrap(complete, weights, seed=seed, draws=draws) if weights else
                            bootstrap_cluster(complete, seed=seed, draws=draws))
                if interval["ci95"] and interval["ci95"][0] == interval["ci95"][1]:
                    interval.update(ci95=None, lower95=None, upper95=None)
            costs = [(pair["base"].get("reader_cuda_ns"), pair["candidate"].get("reader_cuda_ns"))
                     for pair in rows if pair["base"] is not None and pair["candidate"] is not None]
            measured = len(costs) == len(rows) and all(a is not None and b is not None for a, b in costs)
            outcomes = {}
            for role in ("base", "candidate"):
                observed = [pair[role] for pair in rows if pair[role] is not None]
                outcomes[role] = dict(observed=len(observed), strict=sum(row["strict"] == 1 for row in observed),
                                      operational=sum(row.get("operational") is True for row in observed),
                                      semantic_harm=sum(row.get("semantic_harm") is True for row in observed),
                                      unresolved_semantic=sum(row.get("semantic_harm") is None for row in observed))
            output.append(dict(retrieval=retrieval, reference=reference, candidate=candidate, offered_pairs=len(rows),
                               observed_pairs=len(complete), independent_groups=len({row["block"] for row in rows}),
                               wins=wins, losses=losses, ties=len(complete) - wins - losses, bounds=[low, high], outcomes=outcomes,
                               bootstrap=interval, reader_cuda_estimand="equal offered pairs",
                               reader_cuda_totals_ns=dict(reference=sum(a for a, _ in costs), candidate=sum(b for _, b in costs)) if measured else None,
                               reader_cuda_ns_per_offer_delta=(sum(b - a for a, b in costs) / len(rows) if measured else None),
                               reader_cuda_ratio=(sum(b for a, b in costs) / sum(a for a, b in costs)
                                                  if measured and any(a for a, _ in costs) else None)))
    return output


def supervise_study(public, registration, out, seconds, approval_sha256, argv):
    require(os.name == "nt", "the paired-study process watchdog requires Windows")
    import msvcrt

    start = perf_counter_ns()
    tick = ctypes.WinDLL("kernel32").GetTickCount64
    tick.restype = ctypes.c_uint64
    clock = monotonic_clock(start, tick())
    execution = registration["execution"]
    maximum, free = execution["wall_seconds"], execution["minimum_output_free_bytes"]
    require(type(maximum) is int and type(seconds) is int and 1 <= seconds <= maximum and type(free) is int and free > 0,
            "paired study needs an approved wall and disk budget")
    grid = study_grid(public, registration)
    out.mkdir(parents=True, exist_ok=True)
    require(disk_usage(out).free >= free, "study output volume lacks the approved headroom")
    with (out / "study.lock").open("a+b") as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        sealed_grid = out / "grid.json"
        require(not sealed_grid.exists() or sealed_grid.read_bytes() == encode(grid), "study resume changes the sealed schedule")
        require(not (out / "report.json").exists(), "completed study can be verified offline")
        seal(out, "grid.json", grid)
        sessions = out / "executions"
        sessions.mkdir(exist_ok=True)
        grid_sha256 = digest(encode(grid))
        spent = 0
        for path in sessions.glob("*.json"):
            previous = read_json(path.read_bytes())
            elapsed = previous.get("elapsed_ns", previous["seconds"] * NS)
            require(previous["schema"] == 1 and previous["session"] == path.stem and previous["grid_sha256"] == grid_sha256
                    and previous["approval_sha256"] == approval_sha256 and type(elapsed) is int and elapsed >= 0,
                    "recovery changes the study execution identity")
            spent += elapsed
        require(spent + seconds * NS <= maximum * NS, "recovery would exceed the approved cumulative wall")
        session = uuid4().hex
        record = dict(schema=1, session=session, seconds=seconds, grid_sha256=grid_sha256, approval_sha256=approval_sha256)
        seal(sessions, session + ".json", record)
        code = f"from prima_act.benchmarks.__main__ import main; main(paired_session={session!r})"
        usage = {}
        status = None
        try:
            status = run_owned([sys.executable, "-B", "-c", code, *argv], start + seconds * NS,
                               sessions / (session + ".log"), clock=clock, usage=usage)
        finally:
            seal(sessions, session + ".json", record | dict(elapsed_ns=clock() - start, exit_code=status, **usage))
    if status != 0:
        raise SystemExit(124 if status is None else status)
    return dict(status="measurement-sealed", grid_sha256=record["grid_sha256"], execution=session,
                next="run paired-study with --audit-only for the offline truth join")


def completed_cells(out, grid):
    for spec in grid:
        block = out / "blocks" / spec["block"]
        if (block / "complete.json").is_file():
            marker = read_json((block / "complete.json").read_bytes())
            require(marker.keys() == {"session", "cells"} and re.fullmatch(r"[0-9a-f]{32}", marker["session"])
                    and marker["cells"].keys() == {row["key"] for row in grid if row["block"] == spec["block"]},
                    "complete block has a different session or policy scope")
            cell = block / marker["session"] / spec["key"]
            require(file_hash(cell / "sealed.json") == marker["cells"][spec["key"]]
                    and (cell / "inputs.json").read_bytes() == encode(spec), "completed paired cell changed")
            yield spec, cell


def run_study(public, registration, out, serving, session):
    grid = study_grid(public, registration)
    require(serving.worker.provenance == registration["model"] and serving.output_cap == registration["reader_output_cap"],
            "worker and reader caps differ from the estimation registration")
    require((out / "grid.json").read_bytes() == encode(grid), "execution differs from the durable study plan")
    receipt = read_json((out / "executions" / (session + ".json")).read_bytes())
    require(receipt["session"] == session and receipt["grid_sha256"] == digest(encode(grid)) and "exit_code" not in receipt,
            "missing active execution receipt")
    complete = {spec["key"] for spec, _ in completed_cells(out, grid)}
    groups = defaultdict(list)
    for spec in grid:
        if spec["key"] not in complete:
            groups[spec["block"]].append(spec)
    for block_id, specs in groups.items():
        block = out / "blocks" / block_id
        cells = {}
        for spec in specs:
            path = block / session / spec["key"]
            materialize_cell(path, spec, public["initial"], serving)
            cells[spec["key"]] = file_hash(path / "sealed.json")
        seal(block, "complete.json", dict(session=session, cells=cells))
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


def audit_study(public, registration, truth, out):
    grid = study_grid(public, registration)
    require((out / "grid.json").read_bytes() == encode(grid), "audit differs from the durable study plan")
    raw_truth = truth.read_bytes()
    require(digest(raw_truth) == registration["data"]["truth_sha256"], "scoring truth differs from registration")
    scored = {}
    labels = study_labels(read_json(raw_truth), grid)
    completed = list(completed_cells(out, grid))
    for spec, cell in completed:
        score = score_cell(cell, public["initial"], labels)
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
            scored[spec["key"], row["id"]] = dict(strict=None if row["ambiguous"] and operational else int(row["success"]),
                                                  operational=operational,
                                                  semantic_harm=(None if row["published"] and row["ambiguous"] else
                                                                 row["published"] and (row["correct"] is False or row["complete"] is False)),
                                                  reader_cuda_ns=cuda)
    report = dict(kind="paired-strict-estimation", cohort=public["schedule"], offered_cells=len(grid), audited_cells=len(completed),
                  estimates=paired_estimates(grid, scored, weights=registration.get("mixture")))
    seal(out, "report.json" if len(completed) == len(grid) else "partial-report.json", report)
    return report
