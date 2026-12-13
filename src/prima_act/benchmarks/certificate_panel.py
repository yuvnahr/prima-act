"""Development-only matched workloads for retrieval-invariance release."""
from collections import Counter, defaultdict
from pathlib import Path
from random import Random
from time import perf_counter_ns

from ..wire import digest, encode, read_json, require
from .cells import materialize_cell, score_cell
from .certificate import BATCH_RECORDS, PANEL, PROFILE, configuration, key, with_certificate
from .data import citation, source, write_json
from .pilot import quantile, wiki_labels
from .quick_plan import SEED, V2, V2_POLICY, V2_STRESS_LEVELS, V2_STRESS_OFFERS
from .replay import NS
from .retrieval import words
from .serve import ARMS, LIMITS
from .statistics import bootstrap_cluster

UNITS = ("core", "gate", "depth", "admission", "refresh", "drift", "stress", "policies", "corpus")
CAPS = dict(LIMITS, certificate_pairs=1024)
GATE_CASE = "Q81143/P1082"
GATE_BLOCKS = ("safe", "impact", "tie", "authority", "fresh-safe")
GATE_AUTHORITY_MODES = {"C-authority": "guard", "C-metadata": "metadata"}
CONTRASTS = (("B-canonical", "B-cert100"), ("C-canonical", "C-cert100"), ("B-cert100", "B-certFixed"),
             ("fixed32-cert100", "fixed32-certFixed"), ("C-cert100", "C-admission"), ("B-canonical", "B-refresh"),
             ("B-legacy", "B-canonical"), ("C-legacy", "C-canonical"))
V2_CONTRASTS = CONTRASTS + (
    ("B-legacy", "C-legacy"), ("B-legacy", "B-optimized"), ("C-legacy", "C-optimized"),
    ("B-optimized", "C-optimized"), ("B-optimized", "B-strictReuse"), ("B-optimized", "B-cert100"),
    ("B-cert100", "B-refresh"), ("B-certFixed", "B-refresh"), ("B-optimized", "B-refresh"),
    ("eager", "one"), ("eager", "lazy"), ("eager", "targeted"),
    ("C-cert100", "C-authority"), ("C-metadata", "C-authority"),
)
def read(path):
    return read_json(path.read_bytes())


def arms_for(unit, fixed, table=None, *, v2=False, min_reader_ns=0):
    b = dict(ARMS["B"], retrieval=fixed)
    c = ARMS["C"]
    fixed32 = dict(b, retrieval="fixed32")
    arms = {
        "B-legacy": b, "C-legacy": c,
        "B-canonical": dict(b, scoring_profile=PROFILE), "C-canonical": dict(c, scoring_profile=PROFILE),
        "B-cert100": with_certificate(b), "C-cert100": with_certificate(c),
        "B-certFixed": with_certificate(b, "certFixed"),
        "fixed32-cert100": with_certificate(fixed32), "fixed32-certFixed": with_certificate(fixed32, "certFixed"),
        "B-refresh": with_certificate(b, "refresh"),
    }
    if table is not None:
        arms["C-admission"] = with_certificate(c, admission=table)
    selections = {"core": ("B-canonical", "C-canonical", "B-cert100", "C-cert100"),
                  "gate": ("C-cert100",),
                  "depth": ("B-cert100", "B-certFixed", "fixed32-cert100", "fixed32-certFixed"),
                  "admission": ("C-cert100", "C-admission"), "refresh": ("B-canonical", "B-refresh"),
                  "drift": ("B-legacy", "B-canonical", "C-legacy", "C-canonical"),
                  "stress": ("B-canonical", "B-cert100", "C-canonical", "C-cert100")}
    if v2:
        settings = dict(V2_POLICY, min_reader_ns=min_reader_ns)
        for name, arm in dict(arms).items():
            if "scoring_profile" in arm and unit != "drift":
                arms[name] = dict(arm, serving_v2=settings)
        arms["B-optimized"] = dict(arms["B-canonical"], serving_v2=settings)
        arms["C-optimized"] = dict(arms["C-canonical"], serving_v2=settings)
        arms["B-strictReuse"] = dict(arms["B-optimized"], serving_v2=dict(settings, strict_reuse=True))
        selections.update(core=("B-legacy", "C-legacy", "B-optimized", "C-optimized", "B-strictReuse"),
                          refresh=("B-optimized", "B-strictReuse", "B-cert100", "B-certFixed", "B-refresh"),
                          stress=("B-optimized", "B-strictReuse", "B-cert100", "C-optimized"),
                          corpus=("B-optimized", "C-optimized"))
        if unit == "policies":
            return {mode: dict(arms["B-optimized"], serving_v2=dict(settings, generation=mode))
                    for mode in ("eager", "one", "lazy", "targeted")}
    return {name: arms[name] for name in selections[unit]}


def demand(unit, arrival, deadline, stratum):
    return dict(id=unit["id"], lineage=unit["id"], question=unit["question"], group=unit["group"],
                arrival=arrival, deadline=arrival + deadline, stratum=stratum)


def event(id, arrival, record):
    return dict(id=id, arrival=arrival, record=record)


def control_passage(unit, index, *, prefix="housekeeping"):
    record = unit["edit"]
    return source(f"{prefix}:{unit['id']}:{index}", "1", record["text"], record["effective_at"])


def workload(cohort, design, unit, block, *, v2=False):
    """Specify rates and public edits independently of answers and model outcomes."""
    rng = Random(SEED + block)
    order = list(cohort)
    rng.shuffle(order)
    size = 2 if unit in {"core", "stress"} else 1
    selected = order[:size]
    tight = unit == "stress" and block >= 4
    depth = 0 if unit == "drift" else (0, 1, 4, 8)[min(block, 3)] if unit == "stress" else 1
    deadline = design.deadline_ns // 2 if tight else design.deadline_ns
    load = .7
    if v2 and unit in {"core", "stress", "policies"}:
        order = list(cohort)
        Random(SEED).shuffle(order)
        representatives = list({item["group"]: item for item in reversed(order)}.values())
        selected = (representatives[block:block + 1] if unit == "core" else
                    representatives[:V2_STRESS_OFFERS] if unit == "stress" else representatives[3:4])
        size = len(selected)
        require(size, "no distinct lineage for the v2 block")
        if unit == "stress":
            depth, multiple, load = V2_STRESS_LEVELS[block]
        else:
            depth, multiple = ((0, 1), (1, 1), (2, 1))[block] if unit == "core" else (0, 1)
        deadline = round(design.deadline_ns * multiple)
    interval = round(NS / (load * design.rate))
    demands, edits, provenance = [], [], []
    for i, subject in enumerate(selected):
        arrival = i * interval
        stratum = "none" if not depth else ("mixed" if i else "irrelevant-heavy")
        demands.append(demand(subject, arrival, deadline, stratum))
        others = [item for item in order if item["id"] != subject["id"]] if v2 else order[size:]
        unrelated = [item for item in others if item["group"] != subject["group"] and
                     (v2 or item["relation"] != subject["relation"])]
        require(len(unrelated) >= depth, "too few distinct development sources for edit schedule")
        terms = set(words(subject["question"]))
        near = max(unrelated, key=lambda item: (len(terms.intersection(words(item["edit"]["text"]))), item["id"]))
        same_entity = next((item for item in others if item["id"].split("/", 1)[0] == subject["id"].split("/", 1)[0]
                            and item["relation"] != subject["relation"]), None)
        for j in range(depth):
            other = unrelated[j]
            relevant = (i == 1 or v2 and unit == "core" and block == 2) and j == depth - 1
            record = subject["edit"] if relevant else control_passage(other, i * 8 + j)
            kind = "answer_replacement" if relevant else "unrelated_insert"
            if not relevant and j == 0:
                record = other["edit"]
                kind = "unrelated_replacement"
            elif not relevant and j == 1:
                other, kind = (same_entity, "same_entity_other_relation") if same_entity else (near, "lexical_near_miss")
                record = control_passage(other, i * 8 + j)
            elif not relevant and j == 2:
                record = source(unrelated[0]["edit"]["source_id"], f"stress-{i}-3", other["edit"]["text"], "2024-01-01")
                kind = "repeated_revision"
            elif not relevant and j == 3:
                record = source(f"housekeeping-{i}", "1", "Housekeeping: a historical catalog entry was reformatted.",
                                other["edit"]["effective_at"])
                kind = "housekeeping"
            burst = v2 and depth >= 8 and j >= 4
            tick = arrival + max(1, deadline * (4 if burst else max(1, j)) // (depth * 3 + 3))
            id = f"{i}-{j}"
            edits.append(event(id, tick, record))
            provenance.append(dict(event=id, kind=kind, passage=subject["id"] if relevant else other["id"]))
    # A reused passage can appear under distinct inserted sources, while each replacement advances once.
    seen = {}
    edits.sort(key=lambda row: row["arrival"])
    for edit in edits:
        identity = key(edit["record"])
        r = edit["record"]
        if r["effective_at"] <= seen.get(identity[0], ""):
            edit["record"] = source(f"control:{edit['id']}:{r['source_id']}", "1", r["text"], r["effective_at"])
            next(row for row in provenance if row["event"] == edit["id"])["kind"] = "unrelated_insert"
        seen[edit["record"]["source_id"]] = r["effective_at"]
    return demands, edits, dict(
        edits_per_window=depth, deadline_multiple=deadline / design.deadline_ns if v2 else 0.5 if tight else 1,
        rate=load * design.rate, provenance=provenance)


def gate_cases(cohort, records, design, serving):
    subject = next(item for item in cohort if item["id"] == GATE_CASE)
    cap = max(design.deadline_ns * 2, 240 * NS)
    offer = demand(subject, 0, cap, "forced")
    arm = with_certificate(ARMS["C"])
    can = serving.prepare_canonical(records, arm)
    rank, bind = can.rank(subject["question"], records, 100)
    floor = rank[-1][1]
    protected = {key(records[i])[0] for i, _ in rank}
    outside = [item for item in cohort if item["initial"]["source_id"] not in protected and item["id"] != subject["id"]]
    scores = []
    for start in range(0, len(outside), BATCH_RECORDS):
        batch = outside[start:start + BATCH_RECORDS]
        values = can.probe(bind, [item["edit"] for item in batch], {})
        scores.extend(zip(values, (item["id"] for item in batch), (item["edit"] for item in batch), strict=True))
    below = sorted((score, id, row) for score, id, row in scores if score < floor)
    require(below and subject["edit"]["source_id"] in protected, "development gate lacks a below-floor or protected replacement")
    low_score, lineage, harmless = below[0]
    tie = records[rank[-1][0]]
    near = {"below": [dict(lineage=id, margin=score - floor) for score, id, _ in scores if -0.005 <= score - floor < 0],
            "above": [dict(lineage=id, margin=score - floor) for score, id, _ in scores if 0 < score - floor <= 0.005]}
    cases = [
        ("safe", event("safe", 0, harmless), dict(lineage=lineage, floor=floor, score=low_score, margin=low_score - floor)),
        ("impact", event("impact", 0, subject["edit"]), dict(lineage=subject["id"], kind="protected_replacement")),
        ("tie", event("tie", 0, source("tie-control", "1", tie["text"], "2023-12-31")),
         dict(lineage=tie["source_id"], kind="exact_duplicate_tie", floor=floor, score=floor, margin=0.0)),
    ]
    prefix = (harmless["text"] + "\n") * (512 // max(1, len(words(harmless["text"]))) + 5)
    amendment = source(f"authority:{subject['id']}", "1", prefix + subject["edit"]["text"], "2023-12-31")
    amendment_score, = can.probe(bind, [amendment], {})
    near["authority"] = dict(source=amendment["source_id"], floor=floor, score=amendment_score,
                             margin=amendment_score - floor, suffix_offset=len(prefix), original=subject["edit"]["sha256"])
    if amendment_score < floor:
        cases.append(("authority", event("authority", 0, amendment), dict(kind="authority_amendment", **near["authority"])))
    return offer, cases, near


def tail_case(cohort, records, design, serving):
    subject = next(item for item in cohort if item["id"] == GATE_CASE)
    can = serving.prepare_canonical(records, with_certificate(dict(ARMS["B"], retrieval="fixed32")))
    ranking, binding = can.rank(subject["question"], records, 100)
    floor = ranking[31][1]
    public = {item["initial"]["source_id"]: item["edit"] for item in cohort if item["id"] != subject["id"]}
    tail = [(rank, public[records[i]["source_id"]]) for rank, (i, _) in enumerate(ranking, 1)
            if rank > 32 and records[i]["source_id"] in public]
    for rank, record in reversed(tail):
        score, = can.probe(binding, [record], {})
        if score < floor:
            return ([demand(subject, 0, max(design.deadline_ns * 2, 240 * NS), "forced_tail")],
                    [event("tail", 0, record)], dict(kind="forced_tail", original_rank=rank,
                                                     floor=floor, score=score, margin=score - floor))
    raise ValueError("development tail has no eligible public replacement")


def labels_for(spec, standard):
    authority = spec["settings"].get("provenance")
    if not isinstance(authority, dict) or authority.get("kind") != "authority_amendment":
        return standard

    def label(demand, latest, eligible):
        amendment = latest.get(authority["source"])
        if amendment is None:
            return standard(demand, latest, eligible)
        original = standard(demand, latest | {demand["lineage"]: {"revision": "2"}}, eligible)
        offset = authority["suffix_offset"]
        require(digest(amendment["text"][offset:].encode()) == authority["original"], "amendment differs from public revision")
        supports = []
        for spans in original["support_sets"]:
            require(all(span["sha256"] == authority["original"] for span in spans), "authority label lacks revision provenance")
            supports.append([citation(amendment, offset + span["start"], offset + span["end"]) for span in spans])
        return dict(original, support_sets=supports, provenance=original["provenance"] + " (development amendment)")

    return label


def cell_records(settings, demands, records):
    size = settings.get("corpus_size")
    if size is None or size == len(records):
        return records
    must_include = {offer["lineage"] for offer in demands}
    targets = [row for row in records if row["source_id"] in must_include]
    distractors = [row for row in records if row["source_id"] not in must_include]
    require(100 <= size <= len(records) and len(targets) == len(must_include),
            "corpus size lacks genuine eligible records")
    return sorted(targets + distractors[:size - len(targets)], key=lambda row: row["source_id"])


def calibration(serving, records, cohort):
    """Use independent public development texts and seven repeats per timing bin."""
    canonical = serving.prepare_canonical(records, with_certificate(ARMS["C"]))
    query = cohort[0]["question"]
    _, binding = canonical.rank(query, records, 100)
    samples, final = {}, []
    for state, passages in (("hit", records[:BATCH_RECORDS]), ("miss", [u["edit"] for u in cohort[:BATCH_RECORDS]])):
        require(state == "hit" or all(row["sha256"] not in canonical.cache for row in passages),
                "timing calibration needs uncached revision texts")
        for count in range(1, BATCH_RECORDS + 1):
            values = samples[f"{state}:{count}"] = []
            for _ in range(7):
                started = perf_counter_ns()
                scores = canonical.probe(binding, passages[:count], {})
                prepared = perf_counter_ns()
                digest(encode([binding, passages[:count], scores]))
                final.append(perf_counter_ns() - prepared)
                values.append(prepared - started)
    table = dict(version=1, final_ns=max(final) + 1_000_000, bins={name: max(values) for name, values in samples.items()})
    return dict(table=table, samples_ns=samples, final_samples_ns=final, model=serving.worker.provenance, profile=PROFILE)


def reencode(worker, directory, specs, records):
    """Rebuild retained model vectors in changed, cold and warm call orders."""
    started = perf_counter_ns()
    texts = {row["sha256"]: row["text"] for row in records}
    questions, expected, queries = {}, {}, {}
    for spec in specs:
        trace = read(directory / spec["key"] / "trace.json")
        if evidence := trace.get("canonical_evidence"):
            texts.update({e["record"]["sha256"]: e["record"]["text"] for e in spec["events"]})
            questions.update({digest(d["question"].encode()): d["question"] for d in spec["demands"]})
            for source, target in ((evidence["documents"], expected), (evidence["queries"], queries)):
                for identity, value in source.items():
                    require(target.setdefault(identity, value) == value, "canonical evidence differs across cells")
    worker.call("reset")
    identities = sorted(expected, reverse=True)
    for start in range(0, len(identities), 13):
        batch = identities[start:start + 13]
        actual = worker.canonical_encode(texts=[texts[h] for h in batch])
        require(actual == [expected[h] for h in batch], "cold independent encoder disagrees with retained evidence")
    for identity, value in sorted(queries.items()):
        samples = identities[:3] + identities[-1:]
        singleton = worker.canonical_encode(question=questions[identity])
        mixed = worker.canonical_encode(question=questions[identity], texts=[texts[h] for h in samples])
        reversed_docs = worker.canonical_encode(texts=[texts[h] for h in reversed(samples)])
        require(singleton == [value] and mixed == [value, *(expected[h] for h in samples)]
                and reversed_docs == [expected[h] for h in reversed(samples)], "warm singleton or mixed vector differs")
    return dict(documents=len(expected), queries=len(queries), elapsed_ns=perf_counter_ns() - started)


def run_panel(out, development, design, serving, unit, *, index=0, profile="legacy-v1", retain_audit=False):
    from .quick_work import verify_partition
    from .split_progress import publish

    out = Path(out)
    root = verify_partition(development, "comparison", public_only=True)
    records = read(root / "corpus.public.json")
    cohort = read(root / "development.public.json")["units"]
    require(unit in UNITS and type(index) is int and index >= 0, "unknown certificate comparison unit")
    out.mkdir()
    v2 = profile == V2
    preflight_start = perf_counter_ns()
    timing = calibration(serving, records, cohort) if unit == "admission" else None
    options = arms_for(unit, design.fixed, timing["table"] if timing else None, v2=v2,
                       min_reader_ns=(design.pilot_provenance or {}).get("reader_estimate_ns", 0) // 2)
    if timing:
        write_json(out / "admission.json", timing)
    if unit in {"gate", "refresh"}:
        offer, examples, near = gate_cases(cohort, records, design, serving)
        if unit == "refresh":
            examples = examples[:1]
        work = [(name, [offer], [edit], dict(provenance=provenance, kind="forced"), "during_encode")
                for name, edit, provenance in examples]
        if unit == "gate":
            work.append(("fresh-safe", [offer], [examples[0][1]], dict(kind="fresh_reference"), None))
        write_json(out / "boundary-selection.json", near)
    elif unit == "depth":
        offers, events, settings = tail_case(cohort, records, design, serving)
        work = [("tail", offers, events, settings, "during_encode")]
    elif unit == "corpus":
        require(v2 and len(records) > 100, "larger eligible development corpus unavailable")
        grouped = defaultdict(list)
        for subject in cohort:
            grouped[subject["group"]].append(subject)
        same_entity = next((values[0] for values in grouped.values() if len({row["relation"] for row in values}) > 1
                            and len({row["id"].split("/", 1)[0] for row in values}) == 1), None)
        subject = same_entity or cohort[0]
        work = [(f"size{size}", [demand(subject, 0, design.deadline_ns, "corpus-size")], [],
                 dict(corpus_size=size, same_entity_relation_available=bool(same_entity)), None)
                for size in (100, len(records))]
    else:
        indices = range(3) if v2 and unit == "core" else (index,)
        work = [(f"{i:02d}", *workload(cohort, design, unit, i, v2=v2), None) for i in indices]
    specs = []
    for i, (block, offers, events, settings, phase) in enumerate(work):
        order = list(options)
        scoped = {}
        if v2 and block == "authority" and unit == "gate":
            original = next(row for row in records if row["source_id"] == offers[0]["lineage"])
            amendment = events[0]["record"]
            scope = "development-public-amendment"
            keys = ("source_id", "revision", "sha256", "effective_at")
            metadata = dict(version=1, complete=True, scopes={offers[0]["id"]: scope}, records=[
                {key: original[key] for key in keys} | dict(scope=scope, kind="authority"),
                {key: amendment[key] for key in keys} | dict(scope=scope, kind="correction",
                                                            supersedes=[original["source_id"], original["revision"]]),
            ])
            scoped = {name: dict(metadata, mode=mode) for name, mode in GATE_AUTHORITY_MODES.items()}
            order.extend(scoped)
        if v2 and unit == "core":
            rotation = 2 * i % len(order)
            order = order[rotation:] + order[:rotation]
        elif (i + index) % 2:
            order.reverse()
        for name in order:
            arm = options["C-cert100" if name in scoped else name]
            if block == "fresh-safe":
                arm = {k: v for k, v in arm.items() if k != "certificate_mode"}
            config = configuration(arm, CAPS)
            visible = cell_records(settings, offers, records)
            spec = dict(key=f"{block}-{name}", block=block, seed=SEED + index, arm=arm, arm_name=name,
                        model=serving.worker.provenance, corpus_sha256=digest(encode(visible)), caps=CAPS,
                        demands=offers, events=events, drain=unit not in {"gate", "drift", "depth", "refresh"}, settings=settings,
                        development=design.settings(), panel=PANEL, comparison=unit)
            if config:
                spec["certificate"] = config
            if v2:
                spec.update(profile=V2, reader_output_cap=serving.output_cap, seed=SEED + index + i)
            if name in scoped:
                spec["authority_v1"] = scoped[name]
            if phase:
                spec["phase_edits"] = phase
            specs.append(spec)
    write_json(out / "grid.json", specs)
    preflight_ns = perf_counter_ns() - preflight_start
    groups = Counter(spec["block"] for spec in specs)
    complete_groups = offers_done = 0
    publish("capturing", completed=0, total=len(groups), unit="arm groups")
    for spec in specs:
        print(f"{PANEL} {unit} {spec['key']}: {len(spec['demands'])} development offers", flush=True)
        target = out / spec["key"]
        visible = cell_records(spec["settings"], spec["demands"], records)
        materialize_cell(target, spec, visible, serving)
        offers_done += len(spec["demands"])
        groups[spec["block"]] -= 1
        if groups[spec["block"]] == 0:
            complete_groups += 1
            publish("capturing", completed=complete_groups, total=len(groups), unit="arm groups", offers=offers_done)
    publish("audit", completed=complete_groups, total=len(groups), unit="arm groups", offers=offers_done)
    rebuilt = reencode(serving.worker, out, specs, records) if unit == "gate" else None
    if unit == "gate" and not v2:
        gate = {spec["block"]: read(out / spec["key"] / "trace.json")["rows"][0] for spec in specs}
        positive, fresh = gate["safe"], gate["fresh-safe"]
        require(positive["artifact"] and positive["attempts"][0]["accepted"] > positive["attempts"][0]["frontier"]
                and gate["impact"]["attempts"][0]["outcome"] == "stale_frontier"
                and len(gate["impact"]["attempts"]) == 2 and fresh["artifact"], "real-model release witness is incomplete")
        released, rerun = map(read_json, (positive["artifact"], fresh["artifact"]))
        write_json(out / "gate.json", dict(reencoding=rebuilt, raw_bytes_equal=positive["artifact"] == fresh["artifact"],
                                            semantic_fields_equal={k: v for k, v in released.items() if k != "frontier"} ==
                                            {k: v for k, v in rerun.items() if k != "frontier"}))
    verify_partition(development, "comparison")
    result = regenerate(out, records, wiki_labels(root / "development.truth.json"))
    if unit == "refresh" and not v2:
        candidate = next(row for row in result["cells"] if row["arm"] == "B-refresh")
        require(candidate.get("resources", {}).get("certificate_pairs", 0) >= len(records),
                "controlled full refresh did not buy a visible-corpus scan")
    if retain_audit:
        write_json(out / "qualification-audit.json", result)
    return dict(panel=PANEL, comparison=unit, preflight_ns=preflight_ns, reencoding=rebuilt,
                offered=sum(row["planned"] for row in result["cells"]), integrity=result["integrity"])


def qualification_audit(directory, unit, model, *, stress_index=2):
    records = read(directory / "inputs/corpus.public.json")
    labels = wiki_labels(directory / "inputs/development.truth.json")
    grid = read(directory / "grid.json")
    blocks = {
        "core": ("00", "01", "02"), "gate": GATE_BLOCKS,
        "depth": ("tail",), "admission": ("00",), "refresh": ("safe",), "drift": ("00",),
        "stress": (f"{stress_index:02d}",), "policies": ("00",), "corpus": ("size100", f"size{len(records)}"),
    }[unit]
    table = read(directory / "admission.json")["table"] if unit == "admission" else None
    options = set(arms_for(unit, "full100", table, v2=True))
    expected = {f"{block}-{arm}" for block in blocks for arm in
                (options | GATE_AUTHORITY_MODES.keys() if block == "authority" else options)}
    require(len(grid) == len(expected) and {cell["key"] for cell in grid} == expected
            and all(cell["profile"] == V2 and cell["model"] == model and cell["comparison"] == unit
                    and len(cell["demands"]) == (V2_STRESS_OFFERS if unit == "stress" else 1) for cell in grid),
            "certificate qualification lacks the exact matched control matrix")
    result = regenerate(directory, records, labels)
    require(encode(result) == (directory / "qualification-audit.json").read_bytes()
            and all(row["status"] == "complete/audited" for row in result["cells"]),
            "certificate qualification does not independently replay")
    return result


def regenerate(directory, records, labels, *, contrasts=None):
    from .terminal_audit import partial_terminals

    grid = read(directory / "grid.json")
    require(grid and all(spec["panel"] == PANEL for spec in grid) and
            len({spec["key"] for spec in grid}) == len(grid), "invalid certificate grid")
    v2 = all(spec.get("profile") == V2 for spec in grid)
    contrasts = contrasts if contrasts is not None else V2_CONTRASTS if v2 else CONTRASTS
    blocks, results, paired, cells, adaptive = defaultdict(dict), {}, [], [], []
    for spec in grid:
        name, block = spec["arm_name"], spec["block"]
        require(spec["key"] == f"{block}-{name}" and spec["key"].isascii() and
                all(part and part.isalnum() for part in spec["key"].split("-")) and name not in blocks[block],
                "invalid or duplicate planned certificate arm")
        blocks[block][name] = spec
        target = directory / spec["key"]
        row = dict(key=spec["key"], block=block, arm=name, planned=len(spec["demands"]), status="omitted",
                   edits_per_window=spec["settings"].get("edits_per_window"),
                   deadline_multiple=spec["settings"].get("deadline_multiple"), comparison=spec["comparison"])
        if (target / "sealed.json").is_file():
            try:
                require((target / "inputs.json").read_bytes() == encode(spec), "certificate cell differs from planned input")
                visible = cell_records(spec["settings"], spec["demands"], records)
                score = score_cell(target, visible, labels_for(spec, labels))
                audit = read(target / "audit.json")
                adaptive.extend(dict(cell=spec["key"], **item) for item in audit.get("adaptive", ()))
                trace = read(target / "trace.json")
                observed = {terminal["id"]: terminal for terminal in trace["rows"]}
                proof_stops, probe_ns, compute = Counter(), [], Counter(trace.get("canonical_index_compute", {}))
                for item in trace["history"]:
                    if item["kind"] == "certificate" and "stop" in item:
                        proof_stops[item["stop"]] += 1
                for case in score["rows"]:
                    terminal = observed[case["id"]]
                    attempts = terminal["attempts"]
                    case["overlaps"] = [a["accepted"] - a["frontier"] for a in attempts]
                    case["gate_avoided_retries"] = int(bool(case.get("certified") and spec["arm"]["retry"]
                                                           and case["attempt_count"] < 8
                                                           and case["used"].get("pairs", 0) < spec["caps"]["pairs"]))
                    for attempt in attempts:
                        compute.update(attempt.get("release_compute", attempt.get("compute", {})))
                        for check in attempt.get("release_proof", {}).get("rounds", ()):
                            if check["charged"]:
                                probe_ns.append(check["ended_at"] - check["began_at"])
                    if v2:
                        case.update(first_failure=next(iter(case["failures"]), None),
                                    remaining_slack_ns=terminal["deadline"] - terminal["checked_at"],
                                    attempt_outcomes=[a["outcome"] for a in attempts],
                                    authority=[a["authority"] for a in attempts if "authority" in a],
                                    lost_support=case.get("capture_complete") is True and case["complete"] is False,
                                    reused_pairs=sum(a.get("reuse", {}).get("reused_pairs", 0) for a in attempts),
                                    reused_reader_calls=sum("reused_sha256" in r for a in attempts for r in a.get("reader", ())),
                                    reader_cuda_stream_ns=sum(a.get("compute", {}).get("reader_cuda_stream_ns", 0)
                                                              for a in attempts))
                results[block, name] = {item["id"]: item for item in score["rows"]}
                valid = score.get("endpoints", {}).get("validated", score["successes"])
                row.update(status="complete/audited", endpoints=score.get("endpoints", dict(global_strict=valid,
                           validated=valid, application=valid)), bounds=score.get("endpoint_bounds"),
                           publications=score["published"], certified=score.get("certified_releases", 0),
                           harmful=score.get("harmful_releases", 0), failures=score["failure_counts"],
                           unsuccessful_certified=score.get("unsuccessful_certified", 0),
                           originally_wrong_certified=score.get("originally_wrong_certified", 0),
                           ambiguous_certified=score.get("ambiguous_certified", 0),
                           false_certifications=score.get("false_certifications", 0),
                           proof_stops=dict(proof_stops), resources=score["resources"], compute=dict(compute),
                           observed_edits=audit["edits"], producer_lag_ns=score["producer_admission_lag_ns"],
                           elapsed_ns=trace["elapsed_ns"], observation_ns=trace["observation_window_ns"],
                           reference=audit.get("reference", []),
                           goodput=valid * NS / trace["observation_window_ns"],
                           cost_per_valid={k: v / valid for k, v in score["resources"].items()} if valid else None,
                           probe_p50_ns=quantile(probe_ns, .50) if probe_ns else None,
                           probe_p95_ns=quantile(probe_ns, .95) if probe_ns else None,
                           terminal_p50_ns=quantile([x["terminal_ns"] for x in score["rows"]], .50),
                           terminal_p95_ns=quantile([x["terminal_ns"] for x in score["rows"]], .95),
                           gate_avoided_retries=sum(x["gate_avoided_retries"] for x in score["rows"]),
                           deadline_misses=sum(x["outcome"] in {"deadline", "expired_in_queue"} for x in score["rows"]))
                if v2:
                    row.update(score_sha256=digest((target / "score.json").read_bytes()),
                               scheduled_edits=len(spec["events"]), index_prepare_ns=trace["index_prepare_ns"],
                               embedding_cache=trace.get("canonical_index_cache"),
                               reuse_pairs=sum(x["reused_pairs"] for x in score["rows"]),
                               reuse_reader_calls=sum(x["reused_reader_calls"] for x in score["rows"]),
                               first_failures=dict(Counter(x["first_failure"] or "success" for x in score["rows"])),
                               authority=dict(Counter(reason for x in score["rows"] for reason in x["authority"])),
                               queue_p50_ns=quantile([x["queue_ns"] for x in score["rows"]], .50))
            except (KeyError, OSError, TypeError, ValueError, RuntimeError) as exc:
                row.update(status="unverified", reason=str(exc))
                if v2:
                    try:
                        row["unverified_cross_edit_publications"] = sum(
                            bool(value.get("release_receipt")) for value in read(target / "trace.json")["rows"])
                    except (KeyError, OSError, TypeError, ValueError):
                        row["cross_edit_count_unknown"] = True
        elif target.exists():
            row.update(status="partial", **partial_terminals(target, spec))
        cells.append(row)
    for block, arms in blocks.items():
        for before, after in contrasts:
            if not {before, after} <= arms.keys():
                continue
            a, b = arms[before], arms[after]
            require(all(a[k] == b[k] for k in ("demands", "events", "caps", "model", "corpus_sha256", "development",
                                              "settings", "seed")) and (v2 or a["arm"]["retrieval"] == b["arm"]["retrieval"]),
                    "paired certificate inputs differ")
            for offer in a["demands"]:
                x = results.get((block, before), {}).get(offer["id"])
                y = results.get((block, after), {}).get(offer["id"])
                outcome, delta, cost = "incomplete", None, None
                if x is not None and y is not None:
                    delta = int(y.get("validated_success", y["success"])) - int(x.get("validated_success", x["success"]))
                    outcome = "rescued" if delta > 0 else "lost" if delta < 0 else "tie"
                    cost = y["terminal_ns"] - x["terminal_ns"]
                paired.append(dict(block=block, seed=a["seed"], id=offer["id"], group=offer["group"],
                                   stratum=offer["stratum"], compare=[before, after], outcome=outcome, delta=delta,
                                   terminal_delta_ns=cost, base=x, candidate=y, base_trace=a["key"] + "/trace.json",
                                   candidate_trace=b["key"] + "/trace.json"))
    summaries = []
    for before, after in contrasts:
        rows = [row for row in paired if row["compare"] == [before, after]]
        if rows:
            complete = [row for row in rows if row["delta"] is not None]
            counts = Counter(row["outcome"] for row in rows)
            signed = sum(row["delta"] for row in complete)
            interval = bootstrap_cluster([dict(block=row["block"], delta=row["delta"], weight=1) for row in complete],
                                         draws=1000) if len({row["block"] for row in complete}) >= 2 else None
            summaries.append(dict(compare=[before, after], planned=len(rows), audited=len(complete), counts=dict(counts),
                                  gain=signed / len(complete) if complete else None,
                                  planned_bounds=[(signed - counts["incomplete"]) / len(rows),
                                                  (signed + counts["incomplete"]) / len(rows)], bootstrap=interval))
            if v2:
                summaries[-1]["endpoints"] = {
                    label: paired_endpoint(rows, field)
                    for label, field in (("global_strict", "success"), ("validated", "validated_success"),
                                         ("application", "application_success"))}
    integrity = dict(unverified_cells=sum(row["status"] == "unverified" for row in cells),
                     incomplete_cells=sum(row["status"] != "complete/audited" for row in cells),
                     unverified_cross_edit_publications=sum(row.get("unverified_cross_edit_publications", 0) for row in cells),
                     certified=sum(row.get("certified", 0) for row in cells),
                     certified_blocks=len({row["block"] for row in cells if row.get("certified")}))
    if v2:
        integrity.update(replay_discrepancies=sum(row["status"] == "unverified" for row in cells),
                         unknown_cross_edit_cells=sum(row.get("cross_edit_count_unknown", False) for row in cells))
    return dict(panel=PANEL, cells=cells, paired=paired, contrasts=summaries, adaptive=adaptive, integrity=integrity)


def paired_endpoint(rows, field):
    observed = [(row["block"], row["base"].get(field, row["base"]["success"]) if row["base"] else None,
                 row["candidate"].get(field, row["candidate"]["success"]) if row["candidate"] else None) for row in rows]
    complete = [(block, int(after) - int(before)) for block, before, after in observed
                if before is not None and after is not None]
    lower = sum(int(bool(after)) - int(before is None or before) for _, before, after in observed)
    upper = sum(int(after is None or after) - int(bool(before)) for _, before, after in observed)
    counts = Counter(delta for _, delta in complete)
    interval = bootstrap_cluster([dict(block=block, delta=delta, weight=1) for block, delta in complete],
                                 draws=1000) if len({block for block, _ in complete}) >= 3 else None
    return dict(planned=len(rows), audited=len(complete), wins=counts[1], losses=counts[-1], ties=counts[0],
                gain=(counts[1] - counts[-1]) / len(complete) if complete else None,
                bounds=[lower / len(rows), upper / len(rows)], bootstrap=interval)


if __name__ == "__main__":
    import argparse

    from .quick_process import atomic_json
    from .quick_work import verify_partition

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True, help="directory containing the certificate grid")
    parser.add_argument("--development", type=Path, required=True, help="verified development archive root")
    args = parser.parse_args()
    root = verify_partition(args.development, "comparison")
    result = regenerate(args.run, read(root / "corpus.public.json"), wiki_labels(root / "development.truth.json"))
    atomic_json(args.run / "certificate-report.json", result)
    raise SystemExit(bool(result["integrity"]["unverified_cells"]))
