"""Regenerate the development handoff and its paired rows from local evidence."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from ..wire import digest, encode, require
from .cells import score_cell
from .certificate import PANEL, PROFILE
from .natural import natural_label
from .pilot import wiki_labels
from .pilot_audit import audit_pilot
from .quick import FIXTURE_IDS, read
from .quick_process import NS, atomic_json, atomic_text
from .quick_work import verify_partition
from .secondary import cell_corpus, cell_labels
from .terminal_audit import partial_terminals


def retained_jsonl(path):
    lines = path.read_bytes().splitlines(keepends=True)
    return [json.loads(line) for line in lines if line.endswith(b"\n") and line.strip()]


def relative(path, run):
    return path.relative_to(run).as_posix()


def cell_rows(run, matrix):
    paired, cells = [], []
    for stage in matrix:
        card = stage["card"]
        if card not in {"B07", "B09", "B10", "B11", "B12"}:
            continue
        directory = run / stage["id"]
        if not (directory / "grid.json").is_file():
            continue
        grid = read(directory / "grid.json")
        identities = [row["key"] for row in grid]
        require(len({key.casefold() for key in identities}) == len(grid)
                and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", key) and not key.endswith(".") for key in identities),
                "invalid or duplicate quick cell key")
        if card == "B12":
            labeled = natural_label(read(directory / "source-truth.json"))
            by_block = {block["id"]: block["records"] for block in read(directory / "source-public.json")["trace_blocks"]}
        else:
            wiki = verify_partition(run / "development", "comparison")
            labeled = wiki_labels(wiki / "development.truth.json")
            records = read(wiki / "corpus.public.json")
        groups = defaultdict(dict)
        for spec in grid:
            path = directory / spec["key"]
            arm = spec["arm_name"]
            mode = spec.get("mode", "")
            row = dict(stage=stage["id"], cell=spec["key"], arm=arm, planned=len(spec["demands"]), status="omitted")
            seen = {}
            trace_id = relative(path, run)
            if (path / "sealed.json").is_file() and (path / "score.json").is_file():
                try:
                    require((path / "inputs.json").read_bytes() == encode(spec), "quick cell differs from its planned grid")
                    public = by_block[spec["block"]] if card == "B12" else cell_corpus(spec, records)
                    labels = labeled if card == "B12" else cell_labels(spec, labeled)
                    score = score_cell(path, public, labels)
                    seen = paid_rows(score, read(path / "trace.json"), spec, trace_id)
                    row.update(status="complete/audited", terminal_rows=score["offered"], successes=score["successes"])
                    if spec.get("profile") == "development-v2":
                        row["score_sha256"] = digest((path / "score.json").read_bytes())
                except (KeyError, OSError, TypeError, ValueError, RuntimeError) as exc:
                    row.update(status="unverified", reason=str(exc))
            elif path.exists():
                row.update(status="partial", **partial_terminals(path, spec))
                if (path / "partial-events.jsonl").is_file():
                    row["complete_events"] = len(retained_jsonl(path / "partial-events.jsonl"))
            cells.append(row)
            if arm not in {"B", "C"}:
                continue
            for demand in spec["demands"]:
                key = (spec["block"], spec["seed"], mode, spec["settings"].get("load_multiple"),
                       spec["settings"].get("deadline_multiple"), demand["id"]) if card != "B12" else (
                           spec["block"], spec["seed"], mode, None, None, demand["id"])
                entry = groups[key]
                entry.setdefault("stratum", demand.get("stratum", mode or "unspecified"))
                entry.setdefault("group", demand["group"])
                require(arm not in entry, "duplicate arm for a development pair")
                entry[arm] = seen.get(demand["id"])
                entry[arm + "_path"] = trace_id
        for (block, seed, mode, load, deadline, id), entry in groups.items():
            paired.append(dict(card=card, stage=stage["id"], block=block, seed=seed, mode=mode,
                               load=load, deadline_multiple=deadline, id=id, **entry))
    return paired, cells


def paid_rows(score, trace, spec, trace_id):
    trace_rows = {it["id"]: it for it in trace["rows"]}
    result = {}
    for value in score["rows"]:
        terminal = trace_rows[value["id"]]
        duration, stages = 0, Counter()
        peak = 0
        for attempt in terminal["attempts"]:
            duration += attempt["checked_at"] - attempt["started_at"]
            stages.update(attempt.get("stages_ns", {}))
            peak = max(peak, *(item.get("peak_gpu_bytes") or 0 for item in attempt.get("reader", ())), 0)
        result[value["id"]] = dict(value, trace=trace_id + "/trace.json", cell=spec["key"],
                                   service_ns=duration, stages_ns=dict(stages), peak_gpu_bytes=peak,
                                   missed_deadline=terminal["checked_at"] >= terminal["deadline"])
    return result


def outcomes(rows):
    counts, work, latencies, blockers, strata = Counter(), defaultdict(Counter), defaultdict(Counter), Counter(), {}
    audited = Counter()
    lower = upper = 0
    for row in rows:
        b, c = row.get("B"), row.get("C")
        audited["B"] += b is not None
        audited["C"] += c is not None
        stratum = strata.setdefault(row["stratum"], Counter())
        stratum["planned_pairs"] += 1
        lower += int(c["success"] if c else False) - int(b["success"] if b else True)
        upper += int(c["success"] if c else True) - int(b["success"] if b else False)
        if b is None or c is None:
            label = "incomplete"
        elif c["success"] and b["success"]:
            label = "both_success"
        elif not c["success"] and not b["success"]:
            label = "both_failure"
        else:
            label = "rescued" if c["success"] else "lost"
        row["outcome"] = label
        counts[label] += 1
        stratum[label] += 1
        if b is not None and c is not None:
            for arm, score in (("B", b), ("C", c)):
                tally = work[arm]
                tally.update(score["used"])
                tally["offered"] += 1
                tally["strict_success"] += score["success"]
                tally["published"] += score["published"]
                tally["zero_attempt"] += score["attempt_count"] == 0
                tally["deadline_miss"] += score["missed_deadline"]
                tally["attempts"] += score["attempt_count"]
                tally["queue_ns"] += score["queue_ns"]
                tally["terminal_ns"] += score["terminal_ns"]
                tally["service_ns"] += score["service_ns"]
                tally["peak_gpu_bytes"] = max(tally["peak_gpu_bytes"], score["peak_gpu_bytes"])
                latencies[arm].update(score["stages_ns"])
                blockers.update(score["failures"])
                stratum[f"{arm}_success"] += score["success"]
                stratum[f"{arm}_published"] += score["published"]
    complete = len(rows) - counts["incomplete"]
    return dict(counts=dict(counts), complete_pairs=complete, planned_pairs=len(rows), work=work,
                stage_latencies_ns=latencies, constraints=blockers, strata=strata, audited_offers=audited,
                strict_gain=(counts["rescued"] - counts["lost"]) / complete if complete else None,
                strict_gain_bounds=[lower / len(rows), upper / len(rows)] if rows else None)


def render(run):
    plan = read(run / "plan.json")
    matrix = read(run / "matrix.json")
    if plan["purpose"] == "fixture_gate":
        require(plan["mandatory"] == list(FIXTURE_IDS), "unknown fixture-only roster")
        stages = {row["id"]: row for row in matrix}
        lines = ["# Windows fixture qualification", "", "| Gate | Status | Receipt SHA-256 |", "| --- | --- | --- |"]
        for key, relative in (("B00", "B00/receipt.json"), ("B01", "B00/receipt.json"), ("B03", "B03/receipt.json")):
            row = stages.get(key, {"status": "not run"})
            status, sha256 = row["status"], "unavailable"
            if status == "complete/audited":
                raw = (run / relative).read_bytes()
                sha256, receipt = digest(raw), json.loads(raw)
                require(row.get("artifact") == relative and row.get("sha256") == sha256,
                        f"fixture gate {key} receipt changed")
                if key == "B03":
                    require(receipt["matrix_conditions"] == 270 and receipt["stress"]["offered"] == 2048,
                            "fixture gate needs the complete B03 race workload")
                else:
                    require([(receipt["fixtures"][name]["numerator"], receipt["fixtures"][name]["denominator"])
                             for name in ("smoke", "probe68")] == [(3, 8), (1, 5)], "fixture gate score differs")
            lines.append(f"| {key} | {status} | {sha256} |")
        atomic_text(run / "report.md", "\n".join(lines) + "\n")
        return
    require(plan["purpose"] == "development_only", "report requires a quick development plan")
    experimental = plan.get("certificate_panel")
    if experimental:
        require(experimental == dict(id=PANEL, profile=PROFILE, version=1), "unknown quick certificate panel")
    v2 = plan.get("profile") == "development-v2"
    paired, cells = cell_rows(run, matrix)
    primary = [row for row in paired if row["card"] == "B07"]
    results = outcomes(primary)
    secondary = {card: outcomes([row for row in paired if row["card"] == card]) for card in ("B09", "B12")}
    receipts, resource_totals, stage_counts = {}, {}, {}
    for stage in matrix:
        id = stage["id"]
        counts = dict(planned=stage.get("planned"), invoked=bool(stage.get("argv")),
                      stage_completed=stage["status"] == "complete/audited")
        if path := stage.get("resources"):
            records = retained_jsonl(run / path)
            resource_totals[id] = records
        if path := stage.get("artifact"):
            relative_path = run / path
            if relative_path.is_file() and relative_path.suffix == ".json":
                actual = digest(relative_path.read_bytes())
                receipts[id] = dict(path=path, sha256=actual, verified=actual == stage.get("sha256"))
                if receipts[id]["verified"]:
                    receipt = read(relative_path)
                    for key in ("cases", "cold_offers", "distinct_units", "groups", "histories", "natural_cases",
                                "natural_cells", "offered", "queries"):
                        if type(receipt.get(key)) is int:
                            counts[key] = receipt[key]
                    if id == "B03":
                        counts.update(stress_offered=receipt["stress"]["offered"],
                                      race_conditions=receipt["matrix_conditions"], race_controls=receipt["controls"])
        logits = run / id / "logits.jsonl"
        if logits.is_file():
            counts["retained_full_logit_queries"] = len(retained_jsonl(logits))
        rows = [row for row in cells if row["stage"] == id]
        if rows:
            counts.update(planned_cells=len(rows),
                          audited_cells=sum(row["status"] == "complete/audited" for row in rows),
                          retained_terminals=sum(row.get("terminal_rows", 0) for row in rows))
        stage_counts[id] = counts
    pilot = run / "B02"
    pilot_progress = None
    if (pilot / "pilot-plan.json").is_file() and (pilot / "inputs").is_dir():
        try:
            pilot_progress = audit_pilot(pilot / "inputs", pilot)
        except (KeyError, OSError, TypeError, ValueError, RuntimeError) as exc:
            pilot_progress = dict(status="unverified", reason=str(exc))
    atomic_json(run / "paired-cases.json", paired)
    atomic_json(run / "report-data.json", dict(purpose=plan["purpose"], primary=results, secondary=secondary, cells=cells,
                                              stage_receipts=receipts, worker_resources=resource_totals,
                                              stage_counts=stage_counts, pilot_progress=pilot_progress))
    counts, totals = results["counts"], results["work"]
    gain = results["strict_gain"]
    gain_text = f"{gain:+.2%} per offered demand in audited pairs." if gain is not None else "No complete audited B/C pair."
    bounds = results["strict_gain_bounds"]
    limit_text = f" Bounds across all planned pairs are [{bounds[0]:+.2%}, {bounds[1]:+.2%}]." if bounds else ""
    same = f"{counts.get('both_success', 0)} both-success and {counts.get('both_failure', 0)} both-failure ties."
    lines = [
        "# PRIMA-ACT development benchmarks", "",
        "Development evidence. Publication exhibits and confirmatory decisions are outside this report.", "",
        "## How many more correct, fresh, fully cited, on-time answers did C deliver?", "",
        gain_text + limit_text,
        f"{results['complete_pairs']} audited pairs of {results['planned_pairs']} planned. "
        f"{counts.get('incomplete', 0)} incomplete. {same}",
        f"Audited offers by arm · B {results['audited_offers']['B']} · C {results['audited_offers']['C']}.", "",
        "## Which cases did C rescue or lose?", "",
        f"{counts.get('rescued', 0)} rescues and {counts.get('lost', 0)} losses.", "",
    ]
    for outcome in ("rescued", "lost", "incomplete"):
        for row in [it for it in primary if it["outcome"] == outcome][:4]:
            lines.append(f"- {outcome} `{row['id']}` ({row['stratum']}) · "
                         f"`{row.get('B_path')}` · `{row.get('C_path')}`")
    lines.extend(["", "## Did spending fewer paid pairs save time after verification and retries?", ""])
    if totals:
        for arm in ("B", "C"):
            work = totals[arm]
            lines.append(f"- {arm} · {work['pairs']} paid pairs · {work['verifications']} verifications · "
                         f"{work['service_ns'] / NS:.3f} s total attempt time · "
                         f"{work['terminal_ns'] / NS:.3f} s total time to terminal · "
                         f"{work['queue_ns'] / NS:.3f} s queued · {work['attempts']} attempts · "
                         f"{work['deadline_miss']} deadline misses · {work['zero_attempt']} zero-attempt offers · "
                         f"{work['peak_gpu_bytes'] // (1024**2)} MiB peak CUDA allocation.")
            lines.append(f"  Strict successes {work['strict_success']} of {work['offered']} offered and "
                         f"{work['published']} published.")
    else:
        lines.append("Paired paid-work comparison unavailable.")
    lines.extend(["", "## Which constraint most often determined the outcome?", ""])
    if results["constraints"]:
        changes = {"expired_in_queue": "Inspect queue admission and expiry before changing reader cost.",
                   "deadline": "Break down end-to-end time across reader, verification and retries.",
                   "stale_frontier": "Inspect the retry budget at the recorded edit and capture boundaries.",
                   "stale_publication": "Inspect the certificate frontier and publication path.",
                   "wrong_answer": "Compare the retained ranking, packed evidence and generated answer.",
                   "incomplete_citations": "Compare selected and published evidence with the scored support."}
        for name, count in results["constraints"].most_common():
            witnesses = [(arm, row[arm]) for row in primary for arm in ("B", "C")
                         if row.get(arm) and name in row[arm]["failures"]]
            arm, witness = witnesses[0]
            lines.append(f"- {name} · {count} failures · {arm} `{witness['id']}` in `{witness['trace']}`. "
                         + changes.get(name, ""))
    else:
        lines.append("No limiting constraint can be ranked from completed pairs.")
    if results["strata"]:
        lines.extend(["", "| Update type | Planned pairs | B success | C success | Rescues | Losses | Incomplete |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
        for stratum, tally in sorted(results["strata"].items()):
            lines.append(f"| {stratum} | {tally['planned_pairs']} | {tally['B_success']} | {tally['C_success']} | "
                         f"{tally['rescued']} | {tally['lost']} | {tally['incomplete']} |")
    lines.extend(["", "## Coverage and artifacts", "",
                  f"Cap {plan['budget_seconds']} s · seed {plan['seed']} · "
                  f"effective device {plan.get('effective_device', 'unverified')}.",
                  "Exact elapsed and remaining time are recorded in `summary.json`.", "",
                  "| Stage | Status | Coverage | Budget (s) | Elapsed (s) | Reason |",
                  "| --- | --- | --- | ---: | ---: | --- |"])
    for row in matrix:
        if row["id"] != "Report":
            reason = row.get("reason", "").replace("|", "/")
            lines.append(f"| {row['id']} | {row['status']} | {row['coverage']} | {row.get('forecast_seconds') or 0:.2f} | "
                         f"{row['elapsed_seconds']:.2f} | {reason} |")
    if plan.get("short_conflict"):
        lines.extend(["", "The protected short-work estimates exceeded the available cap. The matrix records omissions."])
    if v2 and plan.get("mandatory_incomplete"):
        lines.extend(["", "Partial development profile. Incomplete mandatory stages",
                      ", ".join(plan["mandatory_incomplete"]) + "."])
    if comparison := plan.get("comparison"):
        changed = ", ".join(comparison["changed"]) or "none in the recorded fingerprint"
        lines.extend(["", f"Compared with run `{comparison['prior_run']}`. Fingerprint differences · {changed}."])
    lines.extend(["", "The paired rows retain both offered and publication denominators, wall-clock stages and trace IDs.",
                  "Small panels describe observed cases. They cannot establish population gains or stable tail quantiles.",
                  "Compare fixed panels only when the plan's model, data, device, caps and schedules agree.", ""])
    certificate_ok = True
    if experimental:
        certificate_ok = render_certificate(run, matrix, lines, v2=v2)
    atomic_text(run / "report.md", "\n".join(lines))
    require(certificate_ok, "certificate panel contains an unverified sealed cell")


def render_certificate(run, matrix, lines, *, v2=False):
    from .certificate_panel import regenerate
    from .plots import render_tables

    stages = [row for row in matrix if row["card"] == PANEL and (run / row["id"] / "grid.json").is_file()]
    lines.extend(["", "## Retrieval-invariance development comparison", ""])
    if not stages:
        lines.append("No experimental grid reached replay. The plan and matrix retain the admission decisions.")
        return True
    root = verify_partition(run / "development", "comparison")
    records = read(root / "corpus.public.json")
    labels = wiki_labels(root / "development.truth.json")
    results = {stage["id"]: regenerate(run / stage["id"], records, labels) for stage in stages}
    atomic_json(run / "certificate-report.json", dict(panel=PANEL, stages=results))
    atomic_json(run / "certificate-pairs.json", [dict(stage=id, **row) for id, result in results.items() for row in result["paired"]])
    for id, result in results.items():
        integrity = result["integrity"]
        lines.append(f"- **{id}**. {integrity['certified']} checked cross-edit publications across "
                     f"{integrity['certified_blocks']} blocks. {integrity['incomplete_cells']} incomplete cells and "
                     f"{integrity['unverified_cells']} unverified seals.")
        for contrast in result["contrasts"]:
            before, after = contrast["compare"]
            effect = contrast["gain"]
            gain = f"{effect * 100:+.2f} percentage points" if effect is not None else "effect unavailable"
            lines.append(f"  {before} → {after} · {gain} · {contrast['audited']} of {contrast['planned']} matched offers.")
    certificate_cells = [row for result in results.values() for row in result["cells"]]
    lines.extend(["", "| Arm | Global strict | Validated | Application at accepted history | Offered | Cross-edit | Harmful |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
    totals = defaultdict(Counter)
    for row in certificate_cells:
        name = f"{row['comparison']} / {row['arm']}" if v2 else row["arm"]
        if v2:
            totals[name]["planned"] += row["planned"]
        if row["status"] == "complete/audited":
            values = totals[name]
            values.update(row["endpoints"])
            values.update(offered=row["planned"], certified=row["certified"], harmful=row["harmful"])
    for name, row in sorted(totals.items()):
        covered = f"{row['offered']} of {row['planned']}" if v2 else str(row["offered"])
        lines.append(f"| {name} | {row['global_strict']} | {row['validated']} | {row['application']} | "
                     f"{covered} | {row['certified']} | {row['harmful']} |")
    figures = render_tables(dict(certificate_cells=certificate_cells,
                                 certificate_pairs=[row for result in results.values() for row in result["paired"]]), run)
    if figures:
        lines.extend(["", "Figures " + ", ".join(f"`{filename}`" for filename in figures) + "."])
    return not any(result["integrity"]["unverified_cells"] or result["integrity"]["unverified_cross_edit_publications"]
                   for result in results.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    render(parser.parse_args().run)
