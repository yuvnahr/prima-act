"""VersionQA and LongMemEval native-granularity and label-gated transfer runs."""
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta
from pathlib import Path
import re
from time import perf_counter_ns

from ..wire import digest, encode, read_json, require
from .cells import seal, sealed_trace_prefix
from .data import connected_groups, file_hash, normalize, source, valid_citation, write_json
from .datasets import parquet_records
from .replay import run_trace
from .research_reservations import campaign_exclusions
from .retrieval import words
from .scoring import score_trace
from .serve import ARMS
from .trace_audit import audit_trace

VERSIONRAG_REVISION = "d19f2cc37d96dd936a2c18fad63618a55c8f43b2"


def software_order(project, version):
    from packaging.version import Version
    if project == "golang" and (match := re.fullmatch(r"go1([0-9]{2})([0-9]*)", version)):
        return Version(f"1.{int(match[1])}.{int(match[2] or 0)}")
    if project == "nodejs" and (match := re.fullmatch(r"([0-9]+)x", version)):
        major = match[1]
        return Version(f"0.{int(major[1:])}.0" if len(major) > 1 and major.startswith("0") else f"{int(major)}.0.0")
    if project == "ros2" and version in ("humble", "iron", "jazzy", "kilted"):
        return Version(str(("humble", "iron", "jazzy", "kilted").index(version)))
    return Version(version)


def versionqa_audit(root, legal):
    with (root / "final_labels.csv").open(encoding="utf-8-sig", newline="") as stream:
        labels = {row["audit_id"]: row for row in csv.DictReader(stream)}
    with (root / "audit_sample.csv").open(encoding="utf-8-sig", newline="") as stream:
        sample = [row for row in csv.DictReader(stream) if row["domain"] == ("legal" if legal else "software")]
    require(len({int(row["evaluation_set_row"]) for row in sample}) == len(sample), "duplicate VersionQA audit row")
    return {int(row["evaluation_set_row"]): row | {"verdict": labels[row["audit_id"]]["final_verdict"]} for row in sample}


def versionqa_corpus(root, legal):
    root = Path(root)
    chunks = list(parquet_records(root / "chunks.parquet"))
    by_document = defaultdict(list)
    for row in chunks:
        by_document[(row["category"], row["document"])].append(row)
    corpus, metadata, excluded = [], {}, Counter()
    for (group, document), versions in sorted(by_document.items()):
        version_dates = {}
        if legal:
            for version in {row["version_raw"] for row in versions}:
                try:
                    version_dates[version] = date.fromisoformat(version[:10]).isoformat()
                except (TypeError, ValueError):
                    excluded["unorderable_legal_version"] += 1
        else:
            from packaging.version import InvalidVersion
            ordered = {}
            for version in {row["version_raw"] for row in versions}:
                try:
                    ordered[version] = software_order(group, version)
                except (TypeError, InvalidVersion):
                    excluded["unorderable_software_version"] += 1
            version_dates = {version: (date(2000, 1, 1) + timedelta(days=i)).isoformat()
                             for i, version in enumerate(sorted(ordered, key=lambda value: (ordered[value], value)))}
        seen = set()
        for row in sorted(versions, key=lambda item: (version_dates.get(item["version_raw"], ""),
                                                        item["chunk_index"], item["chunk_id"])):
            version = row["version_raw"]
            if version not in version_dates:
                continue
            source_id = f"{group}/{document}/{row['chunk_index']}"
            key = source_id, version_dates[version]
            if key in seen or not row["text"]:
                excluded["duplicate_or_empty_chunk"] += 1
                continue
            seen.add(key)
            record = source(source_id, version, row["text"], version_dates[version])
            corpus.append(record)
            metadata[row["chunk_id"]] = dict(source_id=source_id, revision=version, sha256=record["sha256"],
                                               document=document, group=group, file_path=row["file_path"],
                                               native_offsets="released_chunk_codepoints")
    return corpus, metadata, excluded


def versionqa_questions(root, legal, *, include_truth=True):
    root = Path(root)
    excluded = Counter()
    with (root / "evaluation.csv").open(encoding="utf-8-sig", newline="") as stream:
        queries, answers = [], {}
        exact_seen = set()
        published_audit = versionqa_audit(root, legal) if include_truth else {}
        for index, row in enumerate(csv.DictReader(stream)):
            row = {key.casefold(): value for key, value in row.items()}
            base = row["type"], row["question"]
            identity = digest(encode([index + 1, *base]))
            if base in exact_seen:
                excluded["repeated_question_text_retained"] += 1
            exact_seen.add(base)
            if not row["question"] or (include_truth and not row["answer"]):
                excluded["malformed_question"] += 1
                continue
            query = dict(id=identity, question=row["question"], category=row["type"], archive=True)
            if audit := published_audit.get(index):
                require(audit["question"] == row["question"] and audit["gold"] == row["answer"],
                        "published reference audit differs from raw evaluation row")
                excluded[f"released_reference_audit_{audit['verdict']}"] += 1
            queries.append(query)
            if include_truth:
                answers[identity] = row["answer"]
    return queries, answers, excluded


def versionqa_inputs(root, legal):
    corpus, metadata, excluded = versionqa_corpus(root, legal)
    queries, answers, query_exclusions = versionqa_questions(root, legal)
    excluded.update(query_exclusions)
    require(corpus and queries, "empty VersionQA release")
    return corpus, queries, answers, metadata, dict(excluded)


def history_inputs(item, *, include_truth=True):
    ids, dates, sessions = (item[key] for key in ("haystack_session_ids", "haystack_dates", "haystack_sessions"))
    require(len(ids) == len(set(ids)), "duplicate LongMemEval session ID")
    records, membership, native_turns = [], {}, []
    def parse(value):
        require(re.fullmatch(r"\d{4}/\d{2}/\d{2} \([A-Za-z]{3}\) \d{2}:\d{2}", value) is not None,
                "unsupported LongMemEval timestamp")
        return datetime.fromisoformat(value[:10].replace("/", "-") + "T" + value[-5:])

    question_at = parse(item["question_date"])
    for session, timestamp, turns in zip(ids, dates, sessions, strict=True):
        observed = parse(timestamp)
        require(observed <= question_at, "post-question session in LongMemEval history")
        as_date = observed.date().isoformat()
        for i, turn in enumerate(turns):
            key = f"{session}:{i}"
            record = source(key, "1", f"{turn['role']}: {turn['content']}", as_date)
            records.append(record)
            membership[key] = dict(session=session, timestamp=observed.isoformat(), turn=i)
            if include_truth and turn.get("has_answer") is True:
                native_turns.append(key)
    question = dict(id=item["question_id"], question=item["question"], category=item["question_type"],
                    question_timestamp=question_at.isoformat(), archive=True)
    offline = None
    if include_truth:
        support_sessions = set(item["answer_session_ids"])
        require(support_sessions <= set(ids), "unknown LongMemEval answer session")
        offline = dict(answer=item["answer"], sessions=sorted(support_sessions), turns=native_turns,
                       abstain=item["question_id"].endswith("_abs"))
    return records, question, offline, membership


def arm_panel(registration):
    return {"B": ARMS["B"] | {"retrieval": registration["primary"]["fixed"]},
            "C": ARMS["C"], "version_hint_hybrid": ARMS["B"] | {"retrieval": "hybrid"},
            "no_version_filter": ARMS["B"] | {"retrieval": "hybrid"}}


def version_hints(question, revisions):
    return {revision for revision in revisions if re.search(r"(?<![0-9A-Za-z.])v?" + re.escape(revision)
                                                            + r"(?![0-9A-Za-z]|\.[0-9A-Za-z])", question, re.IGNORECASE)}


class LocalVersionGraph:
    """Route by public titles and consecutive visible revisions only."""

    def __init__(self, metadata):
        self.documents = {(row["source_id"], row["revision"]): (row["group"], row["document"])
                          for row in metadata.values()}

    def route(self, question, visible):
        started = perf_counter_ns()
        query = " " + " ".join(words(question)) + " "
        documents = defaultdict(lambda: defaultdict(dict))
        for key, row in visible.items():
            documents[self.documents[key]][key[1]][key] = row
        named = {doc for doc in documents if self.matches(query, doc[1])}
        if not named:
            named = {doc for doc in documents if self.matches(query, doc[0])}
        scoped = {doc: versions for doc, versions in documents.items() if not named or doc in named}
        explicit = version_hints(question, {revision for versions in scoped.values() for revision in versions})
        if (re.search(r"\b(change[ds]?|added|removed|replaced|introduced|amended|inserted|updated|modified|repealed)\b", query)
                or (len(explicit) >= 2 and re.search(r"\b(differ(?:s|ence|ences)?|compare)\b", query))):
            intent = "change"
        elif re.search(r"\b(latest|oldest|first|last|list|available)\b.*\bversions?\b|\b(what|which)\b.*\bversions\b", query):
            intent = "versions"
        else:
            intent = "content"
        selected, edges = {}, 0
        for doc, versions in scoped.items():
            ordered = sorted(versions, key=lambda revision: (next(iter(versions[revision].values()))["effective_at"], revision))
            hinted = [revision for revision in ordered if revision in explicit]
            if explicit and not hinted:
                continue
            if intent == "versions":
                candidates = hinted or ordered
                if re.search(r"\b(latest|last)\b.*\bversion\b", query):
                    candidates = candidates[-1:]
                elif re.search(r"\b(oldest|first)\b.*\bversion\b", query):
                    candidates = candidates[:1]
                for revision in candidates:
                    key = min(versions[revision])
                    selected[key] = versions[revision][key]
            elif intent == "change":
                if len(hinted) >= 2:
                    path = ordered[ordered.index(hinted[0]):ordered.index(hinted[-1]) + 1]
                    pairs = list(zip(path, path[1:]))
                else:
                    pairs = [(before, after) for before, after in zip(ordered, ordered[1:]) if not hinted or after in hinted]
                for before, after in pairs:
                    old, new = versions[before], versions[after]
                    for side, other in ((old, new), (new, old)):
                        unchanged = {record["sha256"] for record in other.values()}
                        selected.update((key, row) for key, row in side.items() if row["sha256"] not in unchanged)
                    edges += 1
            else:
                for revision in hinted or ordered:
                    selected.update(versions[revision])
        if not selected:
            selected = {key: row for versions in scoped.values() for revision, content in versions.items()
                        if not explicit or revision in explicit for key, row in content.items()}
        return selected, dict(intent=intent, named_documents=len(named), visible_documents=len(documents),
                              explicit_versions=sorted(explicit), change_pairs=edges, routed_chunks=len(selected),
                              routing_ns=perf_counter_ns() - started)

    @staticmethod
    def matches(question, public_name):
        alias = re.sub(r"[^\w]+|_", " ", public_name).casefold().strip()
        equivalents = {"golang": "go", "nodejs": "node js", "docker_engine": "docker"}
        return bool(alias and (f" {alias} " in question or
                              (public_name in equivalents and f" {equivalents[public_name]} " in question)))


def transfer_label(label, corpus):
    if label is None:
        return
    aliases, support = label["aliases"], label["support_sets"]
    require(label.get("provenance") and isinstance(aliases, list)
            and all(isinstance(alias, str) and alias.strip() for alias in aliases)
            and isinstance(support, list) and (not aliases or bool(support))
            and all(isinstance(spans, list) and spans and all(valid_citation(span, corpus) for span in spans)
                    for spans in support),
            "invalid independent transfer label or support span")


def revision_prefix(corpus, through):
    ordered = sorted(corpus, key=lambda row: row["effective_at"])
    if through is not None:
        require(isinstance(through, list) and len(through) == 2
                and all(isinstance(value, str) and value for value in through),
                "stream_after must name a public [source_id, revision]")
        position = next((i for i, row in enumerate(ordered) if [row["source_id"], row["revision"]] == through), None)
        require(position is not None, "stream_after revision is absent from public history")
        return ordered[:position + 1]
    return ordered


def transfer_schedule(path):
    schedule = read_json(path.read_bytes())
    require(type(schedule.get("schema")) is int and schedule["schema"] == 1 and schedule.keys() == {"schema", "cases"},
            "unknown public transfer schedule")
    cases = schedule["cases"]
    require(isinstance(cases, dict) and cases, "public transfer schedule has no cases")
    for key, case in cases.items():
        require(key and isinstance(case, dict) and case.keys() <= {"group", "stream_after", "question"}
                and all(isinstance(case[k], str) and case[k].strip() for k in {"group", "question"} & case.keys())
                and ("question" not in case or case.get("stream_after") is not None), "invalid public transfer case")
    return cases


def transfer_case(corpus, demand, expected, serving, arm, caps, deadline, *, stream=False, annotation=None,
                  version_filter=False, version_graph=None, public_scope=None, captured=None):
    records, events = corpus, []
    request = {key: demand[key] for key in ("id", "question", "as_of", "archive") if key in demand}
    if public_scope is not None and "serving_id" in demand:
        request["id"] = demand["serving_id"]
    request.update(arrival=0, deadline=deadline)
    through = (public_scope.get("stream_after") if public_scope is not None else
               annotation.get("stream_after") if annotation is not None else None) if stream else None
    if stream:
        ordered = revision_prefix(corpus, through)
        if public_scope is None:
            transfer_label(annotation, {(row["source_id"], row["revision"]): row for row in ordered})
        records = []
        for i, record in enumerate(ordered):
            events.append(dict(id=f"revision-{i}", arrival=i * 10_000, record=record))
        arrival = len(events) * 10_000
        request.update(arrival=arrival, deadline=arrival + deadline)
    elif annotation is not None and public_scope is None:
        transfer_label(annotation, {(row["source_id"], row["revision"]): row for row in corpus})

    attempt = serving.attempt if captured is None else None
    revisions = set()
    if version_graph is not None:
        def attempt(demand, visible, snapshot, arm, caps, account, phase):
            selected, routing = version_graph.route(demand["question"], visible)
            if not selected:
                result = dict(frontier=snapshot, approved=None, reason="version_graph_empty", charges={})
            else:
                result = serving.attempt(demand, selected, snapshot, arm, caps, account, phase)
            return dict(result, version_graph=routing)
    elif version_filter:
        hint_corpus = ordered if stream and public_scope is not None else corpus
        revisions = version_hints(demand["question"], {record["revision"] for record in hint_corpus})
        if revisions:
            def attempt(demand, visible, snapshot, arm, caps, account, phase):
                selected = {key: row for key, row in visible.items() if key[1] in revisions}
                if not selected:
                    return dict(frontier=snapshot, approved=None, reason="version_filter_empty", charges={})
                return serving.attempt(demand, selected, snapshot, arm, caps, account, phase)

    trace = (run_trace(records, [request], events, attempt, arm, caps, drain=False, ready_delay_ns=1_000_000)
             if captured is None else captured)
    audit_trace(trace, [request], events, arm, caps)
    terminal, = trace["rows"]
    wire = read_json(terminal["artifact"]) if terminal["artifact"] else None
    assessed = None
    wrong_version = None
    if annotation is not None:
        if public_scope is not None:
            require(not stream or annotation.get("stream_after") == through, "offline transfer truth has a different public cutoff")
            visible = ordered if stream else corpus
            transfer_label(annotation, {(row["source_id"], row["revision"]): row for row in visible})
        assessed = score_trace(trace, [dict(request, group=demand.get("group", demand["id"]))], events, records,
                               lambda *_: annotation)["rows"][0]
        allowed = defaultdict(set)
        for support in annotation["support_sets"]:
            for span in support:
                allowed[span["source_id"]].add(span["revision"])
        if wire is not None and allowed:
            wrong_version = any(span["source_id"] in allowed and span["revision"] not in allowed[span["source_id"]]
                                for span in wire["citations"])
    candidate = wire["answer"] if wire else ""
    explicitly_abstained = False
    last = terminal["attempts"][-1] if terminal["attempts"] else {}
    replies = last.get("reader", [])
    if wire is None and terminal["checked_at"] < terminal["deadline"] and replies:
        try:
            explicitly_abstained = all(read_json(reply["text"].strip()) ==
                                       {"answer": "UNKNOWN", "claims": [], "citations": []} for reply in replies)
        except ValueError:
            pass
    return dict(id=demand["id"], group=demand.get("group"), category=demand["category"],
                published=wire is not None,
                native_normalized_exact=(bool(wire) and normalize(candidate) == normalize(expected)
                                         if expected is not None and through is None else None),
                strict=assessed, wrong_version=wrong_version, abstained=explicitly_abstained,
                version_filter=sorted(revisions), version_graph=last.get("version_graph"), stream_after=through, trace=trace)


def transfer_trace_name(key):
    return digest(encode(key)) + ".json"


def retain_transfer_trace(out, row):
    trace = row.pop("trace")
    filename = "traces/" + transfer_trace_name((row["id"], row["track"], row["arm"]))
    path = out / filename
    require(not path.exists() or path.read_bytes() == encode(trace), "scoring changed the retained transfer trace")
    if not path.exists():
        seal(path.parent, path.name, trace)
    row.update(trace_path=filename, trace_sha256=file_hash(path))
    return row


def seal_transfer_inference(out, captured):
    from .split_progress import publish

    if captured:
        publish("sealing", completed=len(captured), total=len(captured), unit="cells")
    grid = out / "public-grid.json"
    roster = [list(key) for key in captured]
    require(read_json(grid.read_bytes())["cells"] == roster, "transfer inference did not cover the public grid")
    seal(out, "transfer-inference.json", dict(schema=1, grid_sha256=file_hash(grid),
                                              traces=[captured[key]["trace_sha256"] for key in captured]))
    return file_hash(out / "transfer-inference.json")


def transfer_progress(groups):
    from .split_progress import publish

    pending = Counter(groups)
    complete = 0
    publish("transfer", completed=0, total=len(pending), unit="groups")

    def finished(group):
        nonlocal complete
        pending[group] -= 1
        if pending[group] == 0:
            complete += 1
            publish("transfer", completed=complete, total=len(pending), unit="groups")

    return finished


def verify_transfer_inference(out, receipt, plan):
    path = out / "transfer-inference.json"
    raw = path.read_bytes()
    pin = digest(raw)
    inference = read_json(raw)
    grid_raw = (out / "public-grid.json").read_bytes()
    grid = read_json(grid_raw)
    roster = [[row[key] for key in ("id", "track", "arm")] for row in receipt["rows"]]
    require(pin == receipt["inference_sha256"] == plan["inference_sha256"]
            and type(inference["schema"]) is int and inference["schema"] == 1
            and inference["grid_sha256"] == digest(grid_raw) and grid["cells"] == roster
            and inference["traces"] == [row["trace_sha256"] for row in receipt["rows"]],
            "transfer inference differs from the sealed public grid or report")
    require(set(grid["scope"]) == set(plan["selected"])
            and all(row["group"] == grid["scope"][row["id"]].get("group", row["id"]) for row in receipt["rows"]),
            "transfer report splits a public family")


def load_transfer_trace(out, captured, key):
    if key not in captured:
        return None
    row = captured[key]
    raw = (out / row["trace_path"]).read_bytes()
    require(digest(raw) == row["trace_sha256"], "sealed transfer trace changed before scoring")
    trace = read_json(raw)
    require(type(trace) is dict, "sealed transfer trace is not an object")
    return trace


def transfer_capture(out, schedule, cells, replay):
    grid = dict(scope=schedule, cells=[list(key) for key in cells])
    seal(out, "public-grid.json", grid)
    if replay is None:
        return {}
    receipt = read_json((replay / "receipt.json").read_bytes())
    plan = read_json((replay / "transfer-plan.json").read_bytes())
    verify_transfer_inference(replay, receipt, plan)
    require(read_json((replay / "public-grid.json").read_bytes()) == grid,
            "retained transfer grid differs from the original approved schedule")
    captured = {}
    for key, row in zip(cells, receipt["rows"], strict=True):
        name = "traces/" + transfer_trace_name(key)
        require(row["trace_path"] == name, "noncanonical transfer capture path")
        captured[key] = row
    return captured


def transfer_prefix(replay, schedule, cells, audit_cell):
    grid = replay / "public-grid.json"
    has_grid = grid.is_file()
    if has_grid:
        require(read_json(grid.read_bytes()) == dict(scope=schedule, cells=[list(key) for key in cells]),
                "interrupted transfer grid differs from the original approved schedule")
    traces = replay / "traces"
    prefix = sealed_trace_prefix(traces, [transfer_trace_name(key) for key in cells] if has_grid else [])
    planned = Counter((track, arm) for _, track, arm in cells)
    families = {entry.get("group", key) for key, entry in schedule.items()}
    outcomes, pins = defaultdict(Counter), []
    for key, name in zip(cells, prefix):
        filename = traces / name
        raw = filename.read_bytes()
        trace = read_json(raw)
        audit_cell(key, trace)
        terminal, = trace["rows"]
        outcomes[key[1:]][terminal["outcome"]] += 1
        pins.append(digest(raw))
    grid_pin = file_hash(grid) if has_grid else None
    inference = replay / "transfer-inference.json"
    if inference.is_file():
        require(len(prefix) == len(cells) and read_json(inference.read_bytes()) ==
                dict(schema=1, grid_sha256=grid_pin, traces=pins), "interrupted transfer inference seal differs from its capture")
    return dict(planned_cases=len(schedule), planned_families=len(families), planned_cells=len(cells), retained_cells=len(prefix),
                public_grid_sha256=grid_pin, inference_sha256=file_hash(inference) if inference.is_file() else None,
                arms=[dict(track=track, arm=arm, planned_offers=count, retained_offers=sum(outcomes[track, arm].values()),
                           outcomes=dict(outcomes[track, arm])) for (track, arm), count in planned.items()])


def transfer_labels(path):
    if path is None:
        return {}, None
    raw = Path(path).read_bytes()
    return read_json(raw), digest(raw)


def transfer_coverage(rows, annotation_sha256):
    counts = {track: len({row["id"] for row in rows if row["track"] == track and row["strict"] is not None})
              for track in ("static", "stream")}
    missing = [track for track, count in counts.items() if count == 0]
    return dict(strict_offers=counts, annotation_sha256=annotation_sha256,
                coverage_reason=f"strict labels unavailable for {', '.join(missing)}" if missing else "")


def scoped_transfer_pairs(rows):
    pairs = defaultdict(dict)
    for row in rows:
        if row["arm"] in {"B", "C"}:
            pairs[row["track"], row["id"]][row["arm"]] = row
    for track in ("static", "stream"):
        cohort = [arms for (kind, _), arms in pairs.items() if kind == track]
        require(cohort and all(arms.keys() == {"B", "C"} and arms["B"]["group"] == arms["C"]["group"]
                               and arms["B"]["group"] for arms in cohort), "transfer offers lack matched families")
        offered = len(cohort)
        changes, lower, upper = Counter(), 0, 0
        known_groups = set()
        for arms in cohort:
            before, after = (arms[key]["strict"]["success"] if arms[key]["strict"] is not None else None for key in ("B", "C"))
            lower += (0 if after is None else int(after)) - (1 if before is None else int(before))
            upper += (1 if after is None else int(after)) - (0 if before is None else int(before))
            if before is not None and after is not None:
                changes[int(after) - int(before)] += 1
                known_groups.add(arms["B"]["group"])
        matched = changes.total()
        yield dict(track=track, offered_pairs=offered, matched=matched, missing_pairs=offered - matched,
            independent_groups=len({arms["B"]["group"] for arms in cohort}), matched_independent_groups=len(known_groups),
            wins=changes[1], losses=changes[-1], ties=changes[0],
            strict_delta=lower / offered if matched == offered else None,
            observed_strict_delta=(changes[1] - changes[-1]) / matched if matched else None,
            strict_delta_bounds=[lower / offered, upper / offered], lower95=None, upper95=None)


def published_versionrag(raw, data, answers, queries, audited):
    document = read_json(raw)
    models = document["models"]
    require(document["revision"] == VERSIONRAG_REVISION
            and document["data"] == {name: data[name] for name in ("evaluation.csv", "chunks.parquet")}
            and all(isinstance(models.get(key), str) and models[key].strip() for key in ("generation", "embeddings"))
            and type(document["index_ns"]) is int and document["index_ns"] >= 0,
            "published VersionRAG artifact lacks matching data, revision or resource provenance")
    by_id = {row["id"]: row for row in document["rows"]}
    require(len(by_id) == len(document["rows"]) and by_id.keys() <= answers.keys(),
            "published VersionRAG rows repeat or refer to another cohort")
    for row in by_id.values():
        require((row["answer"] is None or isinstance(row["answer"], str)) and
                all(type(row[key]) is int and row[key] >= 0 for key in ("wall_ns", "input_tokens", "output_tokens")),
                "published VersionRAG row lacks measured resource counts")
    results = []
    for query in queries:
        key = query["id"]
        if key in by_id:
            row = by_id[key]
            correct = bool(row["answer"] and normalize(row["answer"]) == normalize(answers[key]))
            results.append(dict(id=key, category=query["category"], native_normalized_exact=correct,
                                released_reference_audit=audited.get(key), **{field: row[field] for field in
                                ("wall_ns", "input_tokens", "output_tokens")}))
    output = dict(source_sha256=digest(raw), revision=VERSIONRAG_REVISION, models=models, index_ns=document["index_ns"],
                  rows=results)
    if "transport" in document:
        transport = document["transport"]
        require(type(transport["schema"]) is int and transport["schema"] == 2 and all(
            type(transport.get(name)) is str and re.fullmatch(r"[0-9a-f]{64}", transport[name])
            for name in ("receipt_sha256", "plan_sha256", "usage_log_sha256"))
            and type(transport["indexed_originals"]) is int and transport["indexed_originals"] > 0,
            "VersionRAG comparison needs authenticated matched transport")
        if "runtime" in transport:
            require(all(type(transport.get(name)) is int and transport[name] >= 0 for name in (
                "index_logged_calls", "index_logged_input_tokens", "index_logged_output_tokens"))
                and transport["index_logged_calls"] > 0, "VersionRAG comparison lacks measured index usage")
        output["transport"] = transport
    return output


def versionqa_panel(root, out, serving, registration, *, legal, annotations=None, count=None, versionrag_results=None,
                    panel_ids=None, public_schedule=None, replay=None, partial=False):
    require(replay is None or (serving is None and public_schedule and panel_ids is None),
            "offline VersionQA scoring requires a sealed public schedule")
    require(not partial or replay is not None, "partial VersionQA audit requires retained evidence")
    if not partial:
        out.mkdir(parents=True)
        (out / "traces").mkdir()
        raw_files = {name: file_hash(Path(root) / name)
                     for name in ("evaluation.csv", "chunks.parquet", "audit_sample.csv", "final_labels.csv")}
        annotation_pin = file_hash(annotations) if annotations is not None else None
        comparison_pin = file_hash(versionrag_results) if versionrag_results is not None else None
    if public_schedule is None and panel_ids is not None:
        public_schedule = {key: {} for key in panel_ids}
    if public_schedule is None:
        corpus, queries, answers, metadata, excluded = versionqa_inputs(root, legal)
        provided, annotation_sha256 = transfer_labels(annotations)
    else:
        corpus, metadata, excluded = versionqa_corpus(root, legal)
        queries, answers, query_exclusions = versionqa_questions(root, legal, include_truth=False)
        excluded.update(query_exclusions)
        provided, annotation_sha256 = {}, None
    identities = {row["id"] for row in queries}
    require(isinstance(provided, dict) and provided.keys() <= identities,
            "strict VersionQA annotation references an unknown question")
    removed = set()
    if panel_ids is None:
        removed = campaign_exclusions(registration, "VersionQA Legal" if legal else "VersionQA Software",
                                      Path(root) / "evaluation.csv")
        if removed:
            require(removed <= identities, "frozen VersionQA reservation IDs differ from the release")
            queries = [query for query in queries if query["id"] not in removed]
            provided = {key: label for key, label in provided.items() if key not in removed}
            excluded["reserved_development"] = len(removed)
    if panel_ids is not None:
        require(set(panel_ids) <= identities, "development VersionQA panel contains an ineligible question")
        queries = [query for query in queries if query["id"] in panel_ids]
        provided = {key: label for key, label in provided.items() if key in panel_ids}
    if public_schedule is not None:
        require(public_schedule.keys() <= {row["id"] for row in queries} and public_schedule
                and all("question" not in row for row in public_schedule.values()),
                "public VersionQA schedule contains unreserved questions")
        queries = [row for row in queries if row["id"] in public_schedule]
    reference = {(row["source_id"], row["revision"]): row for row in corpus}
    for query in queries:
        if query["id"] in provided:
            label = provided[query["id"]]
            require(isinstance(label, dict) and label.get("group") and label.get("provenance") and label.get("time_semantics"),
                    "strict transfer label lacks project or Act, provenance, or time semantics")
            transfer_label(label, reference)
            if label.get("stream_after") is not None:
                require(label["time_semantics"] == "static_and_stream", "stream_after needs a strict stream label")
                prefix = revision_prefix(corpus, label["stream_after"])
                transfer_label(label, {(row["source_id"], row["revision"]): row for row in prefix})
            if public_schedule is None:
                query["group"] = label["group"]
        if public_schedule is not None:
            query["group"] = public_schedule[query["id"]].get("group", query["id"])
    if count is not None:
        if public_schedule is not None:
            require(count >= len(queries), "question budget would drop prescheduled VersionQA offers")
        else:
            require(count > 0 and len(provided) <= count, "question budget would drop preregistered strict questions")
        queries = sorted(queries, key=lambda row: (public_schedule is None and row["id"] not in provided,
                         digest(encode([17, row["category"], row["id"]]))))[:count]
    arms = arm_panel(registration)
    arms["local_version_graph"] = ARMS["B"] | {"retrieval": "hybrid"}
    graph = LocalVersionGraph(metadata)
    cells = [(query, track, name) for query in queries for track in ("static", "stream") for name in arms]
    captured = {}
    inference = {}

    def run_cell(query, track, name, expected=None, label=None, trace=None):
        scope = public_schedule[query["id"]] if public_schedule is not None else None
        row = transfer_case(corpus, query, expected, serving, arms[name], registration["caps"],
                            registration["primary"]["deadline_ns"], stream=track == "stream", annotation=label,
                            version_filter=name == "version_hint_hybrid", captured=trace,
                            version_graph=graph if name == "local_version_graph" else None, public_scope=scope)
        return row if partial else retain_transfer_trace(out, dict(row, track=track, arm=name))

    if partial:
        slots = {(query["id"], track, name): query for query, track, name in cells}
        return transfer_prefix(replay, public_schedule, list(slots), lambda key, trace: run_cell(slots[key], *key[1:], trace=trace))

    write_json(out / "sources.json", metadata)
    write_json(out / "public-questions.json", [{key: value for key, value in row.items() if key != "group"} for row in queries])
    if public_schedule is not None:
        captured = transfer_capture(out, public_schedule, [(query["id"], track, name) for query, track, name in cells], replay)
        if replay is None:
            def group(query):
                return public_schedule[query["id"]].get("group", query["id"])

            finished = transfer_progress(group(query) for query, _, _ in cells)
            for i, (query, track, name) in enumerate(cells, 1):
                print(f"Progress {i}/{len(cells)} VersionQA {track} {name}", flush=True)
                captured[query["id"], track, name] = run_cell(query, track, name)
                finished(group(query))
        inference = {"inference_sha256": seal_transfer_inference(out, captured)}
        require(all(file_hash(Path(root) / name) == pin for name, pin in raw_files.items()),
                "VersionQA release bytes changed after the public grid was captured")
        _, answers, _ = versionqa_questions(root, legal)
        provided, annotation_sha256 = transfer_labels(annotations)
        require(isinstance(provided, dict) and provided.keys() <= identities, "strict VersionQA annotation references an unknown question")
        provided = {key: label for key, label in provided.items() if key in public_schedule}
        for label in provided.values():
            require(isinstance(label, dict) and label.get("group") and label.get("provenance") and label.get("time_semantics"),
                    "strict transfer label lacks project or Act, provenance, or time semantics")

    require(annotation_sha256 == annotation_pin, "VersionQA independent annotation changed")
    audits = versionqa_audit(Path(root), legal)
    audited = {digest(encode([index + 1, row["category"], row["question"]])): row["verdict"] for index, row in audits.items()}
    write_json(out / "census.json", dict(source_revisions=len(corpus), offered=len(queries), excluded=excluded,
                                        independent_groups=sorted({row["group"] for row in queries if "group" in row}),
                                        source_granularity="released_chunk", strict_answers_available=len(provided)))
    published = None
    published_gold_pin = None
    if versionrag_results:
        external = Path(versionrag_results).read_bytes()
        require(digest(external) == comparison_pin, "VersionRAG comparison changed")
        published = published_versionrag(external, raw_files, answers, queries, audited)
        (out / "published-versionrag.json").write_bytes(external)
        gold = out / "published-versionrag-gold.json"
        selected = {row["id"] for row in queries} & answers.keys() if public_schedule is not None or removed else answers.keys()
        write_json(gold, dict(answers={id: answers[id] for id in sorted(selected)},
                              audited={id: value for id, value in audited.items() if id in selected or public_schedule is None}))
        published_gold_pin = file_hash(gold)
    design_key = "development_design_sha256" if registration.get("purpose") == "development_only" else "registration_sha256"
    write_json(out / "transfer-plan.json", dict({design_key: digest(encode(registration))},
               raw_files=raw_files, published_versionrag_sha256=published["source_sha256"] if published else None,
               published_gold_sha256=published_gold_pin,
               annotation_sha256=annotation_sha256, selected=[row["id"] for row in queries],
               arms=arms, **inference))
    rows = []
    for i, (query, track, name) in enumerate(cells, 1):
        key = query["id"]
        if public_schedule is None:
            print(f"Progress {i}/{len(cells)} VersionQA {track} {name}", flush=True)
        label = provided.get(key)
        if track == "stream" and label and (label["time_semantics"] != "static_and_stream" or public_schedule is not None
                                            and label.get("stream_after") != public_schedule[key].get("stream_after")):
            label = None
        row = run_cell(query, track, name, answers.get(key), label,
                       load_transfer_trace(replay or out, captured, (key, track, name)))
        rows.append(dict(row, released_reference_audit=audited.get(key)))
    receipt = dict(domain="legal" if legal else "software", queries=len(queries), strict_labeled=len(provided), rows=rows,
                   published_versionrag=published, **transfer_coverage(rows, annotation_sha256), **inference)
    if published is None or len(published["rows"]) != len(queries):
        gap = "published VersionRAG comparison unavailable for all matched questions"
        receipt["coverage_reason"] = "; ".join(filter(None, (receipt["coverage_reason"], gap)))
    if public_schedule is not None and (Path(root) / "original-coordinates.json").is_file():
        from .versionqa_sources import project_run

        folder = "versionqa-legal" if legal else "versionqa-software"
        receipt["original_citation_schema"] = 2
        projection = project_run(folder, Path(root), out, receipt=receipt)
        seal(out, "original-citations.json", projection)
        receipt["original_citations_sha256"] = file_hash(out / "original-citations.json")
    write_json(out / "receipt.json", receipt)
    return receipt


def history_oracle(raw, cases):
    if raw is None:
        return []
    released = read_json(Path(raw).read_bytes())
    by_id = {row["question_id"]: row for row in released}
    require(len(by_id) == len(released), "duplicate LongMemEval oracle question")
    rows = []
    for _, demand, offline, membership in cases:
        key = demand["id"]
        row = by_id.get(key)
        require(row is not None and row["question"] == demand["question"] and row["answer"] == offline["answer"]
                and row["question_type"] == demand["category"], "LongMemEval oracle question differs from cleaned release")
        visible = set(row["haystack_session_ids"])
        support = set(row["answer_session_ids"])
        cleaned = set(offline["sessions"])
        require(support <= visible, "LongMemEval oracle is missing an answer session")
        rows.append(dict(id=key, category=demand["category"], oracle_sessions=len(visible), oracle_support=len(support),
                         oracle_context_session_recall=1.0 if support else None,
                         cleaned_sessions=len({item["session"] for item in membership.values()}),
                         cleaned_support=len(cleaned), support_ids_match=cleaned == support))
    return rows


def history_panel(raw, out, serving, registration, *, count=200, upstream=(), annotations=None, oracle=None,
                  panel_ids=None, public_schedule=None, replay=None, partial=False):
    require(replay is None or (serving is None and public_schedule and panel_ids is None),
            "offline LongMemEval scoring requires a sealed public schedule")
    require(not partial or replay is not None, "partial LongMemEval audit requires retained evidence")
    if not partial:
        out.mkdir(parents=True)
        (out / "traces").mkdir()
    raw_bytes = Path(raw).read_bytes()
    input_rows = read_json(raw_bytes)
    annotation_pin = file_hash(annotations) if not partial and annotations is not None else None
    oracle_pin = file_hash(oracle) if not partial and oracle is not None else None
    ids = [item["question_id"] for item in input_rows]
    if public_schedule is None and panel_ids is not None:
        public_schedule = {key: {} for key in panel_ids}
    labels, annotation_sha256 = transfer_labels(annotations) if public_schedule is None else ({}, None)
    require(isinstance(labels, dict) and labels.keys() <= set(ids), "strict history annotation references an unknown question")
    removed = set()
    if panel_ids is None:
        removed = campaign_exclusions(registration, "LongMemEval", Path(raw))
        if removed:
            require(removed <= set(ids), "frozen history reservation IDs differ from the release")
            input_rows = [item for item in input_rows if item["question_id"] not in removed]
            labels = {key: label for key, label in labels.items() if key not in removed}
    if panel_ids is not None:
        require(set(panel_ids) <= set(ids), "development history panel contains an ineligible question")
        input_rows = [item for item in input_rows if item["question_id"] in panel_ids]
        labels = {key: label for key, label in labels.items() if key in panel_ids}
    if public_schedule is not None:
        require(public_schedule and public_schedule.keys() <= {row["question_id"] for row in input_rows}
                and len(public_schedule) <= count, "invalid or unreserved public history schedule")
        input_rows = [row for row in input_rows if row["question_id"] in public_schedule]
        labels = {key: label for key, label in labels.items() if key in public_schedule}
    else:
        require(len(labels) <= count and len({key for key in ids if key in labels}) == len(labels), "invalid history label budget")
    require(isinstance(upstream, (list, tuple)) and all(isinstance(key, str) for key in upstream)
            and len(set(upstream)) == len(upstream) and set(upstream) <= set(ids), "invalid LongMemEval replication IDs")
    if public_schedule is None:
        grouped = connected_groups(ids, ((item["question_id"], ["q:" + normalize(item["question"]),
                                     *("s:" + s for s in item["answer_session_ids"])]) for item in input_rows))
        require(len({grouped[key] for key in labels}) == len(labels), "annotated histories must use independent groups")
    else:
        grouped = {key: scope.get("group", key) for key, scope in public_schedule.items()}
    selected, excluded = {}, Counter()
    if removed:
        excluded["reserved_development"] = len(removed)
    for item in sorted(input_rows, key=lambda row: (public_schedule is None and row["question_id"] not in labels,
                                                    public_schedule is None and row["question_id"] not in upstream,
                                                    digest(encode([17, row["question_id"]])))):
        key = item["question_id"]
        try:
            records, question, offline, membership = history_inputs(item, include_truth=public_schedule is None)
        except (KeyError, ValueError, TypeError) as exc:
            reason = {"duplicate LongMemEval session ID": "duplicate_session_id",
                      "post-question session in LongMemEval history": "post_question_session"}.get(str(exc), "malformed_history")
            excluded[reason] += 1
            continue
        selected.setdefault(grouped[key] if public_schedule is None else key,
                            (records, question | {"group": grouped[key]}, offline, membership))
    cases = list(selected.values())[:count]
    require(cases, "no eligible history for transfer")
    if public_schedule is not None:
        require(len(cases) == len(public_schedule), "a prescheduled public history was ineligible")
    arms = {key: arm_panel(registration)[key] for key in ("B", "C")}
    captured = {}
    inference = {}

    def timed_question(demand, track, scope):
        retimed = track == "stream" and scope.get("stream_after") is not None
        question = demand | {"question": scope["question"]} if retimed and "question" in scope else demand
        if public_schedule is not None:
            question = question | {"serving_id": digest(encode(["longmemeval-public-v1", demand["id"]]))}
        return question, retimed

    if public_schedule is not None:
        def public_cell(records, demand, track, name, trace=None):
            scope = public_schedule[demand["id"]]
            question, _ = timed_question(demand, track, scope)
            return transfer_case(records, question, None, serving, arms[name], registration["caps"],
                                 registration["primary"]["deadline_ns"], stream=track == "stream", public_scope=scope, captured=trace)

        cells = [(demand["id"], track, name) for _, demand, _, _ in cases for track in ("static", "stream") for name in arms]
        if partial:
            by_id = {demand["id"]: (records, demand) for records, demand, _, _ in cases}
            return transfer_prefix(replay, public_schedule, cells,
                                   lambda key, trace: public_cell(*by_id[key[0]], *key[1:], trace=trace))
        captured = transfer_capture(out, public_schedule, cells, replay)
        if replay is None:
            finished = transfer_progress(grouped[demand["id"]] for _, demand, _, _ in cases)
            for i, (records, demand, _, _) in enumerate(cases, 1):
                print(f"Progress {i}/{len(cases)} LongMemEval-S", flush=True)
                for track in ("static", "stream"):
                    for name in arms:
                        row = public_cell(records, demand, track, name)
                        captured[demand["id"], track, name] = retain_transfer_trace(out, dict(row, track=track, arm=name))
                finished(grouped[demand["id"]])
        inference = {"inference_sha256": seal_transfer_inference(out, captured)}
        labels, annotation_sha256 = transfer_labels(annotations)
        require(isinstance(labels, dict) and labels.keys() <= set(ids), "strict history annotation references an unknown question")
        labels = {key: label for key, label in labels.items() if key in public_schedule}
        truth = {item["question_id"]: history_inputs(item)[2] for item in input_rows}
        cases = [(records, demand, truth[demand["id"]], membership) for records, demand, _, membership in cases]
    require(labels.keys() <= {demand["id"] for _, demand, _, _ in cases}, "annotated history is ineligible")
    require(annotation_sha256 == annotation_pin and (oracle is None or file_hash(oracle) == oracle_pin),
            "LongMemEval offline scoring input changed")
    oracle_rows = history_oracle(oracle, cases)
    for records, demand, _, _ in cases:
        provided = labels.get(demand["id"], {})
        require(isinstance(provided, dict) and provided.keys() <= {"static", "stream"}, "invalid history label tracks")
        for track, label in provided.items():
            require(isinstance(label, dict) and (track == "stream" or "stream_after" not in label), "invalid history label")
            if "question" in label:
                require(label.get("stream_after") is not None and isinstance(label["question"], str)
                        and bool(label["question"].strip()), "invalid retimed public question")
            visible = revision_prefix(records, label["stream_after"]) if label.get("stream_after") is not None else records
            transfer_label(label, {(row["source_id"], row["revision"]): row for row in visible})
    group_count = len(set(grouped.values())) if public_schedule is not None else len(selected)
    write_json(out / "census.json", dict(offered=len(cases), groups=group_count,
                                        excluded=dict(excluded),
                                        cohort="native LongMemEval-S", strict_labeled=len(labels),
                                        omitted_replication=sorted(set(upstream) - {demand["id"] for _, demand, _, _ in cases})))
    design_key = "development_design_sha256" if registration.get("purpose") == "development_only" else "registration_sha256"
    retimed = (public_schedule if public_schedule is not None else
               {key: label["stream"] for key, label in labels.items() if "stream" in label})
    write_json(out / "transfer-plan.json", dict({design_key: digest(encode(registration))},
               raw_sha256=digest(raw_bytes), annotation_sha256=annotation_sha256, oracle_sha256=oracle_pin,
               selected=[question["id"] for _, question, _, _ in cases],
               retimed={key: {field: scope[field] for field in ("stream_after", "question") if field in scope}
                        for key, scope in retimed.items() if scope.get("stream_after") is not None},
               arms=arms, **inference))
    rows = []
    for i, (records, demand, offline, membership) in enumerate(cases, 1):
        if public_schedule is None:
            print(f"Progress {i}/{len(cases)} LongMemEval-S", flush=True)
        for track in ("static", "stream"):
            label = labels.get(demand["id"], {}).get(track)
            scope = public_schedule[demand["id"]] if public_schedule is not None else None
            stream_scope = scope if scope is not None else label or {}
            question, retimed = timed_question(demand, track, stream_scope)
            if track == "stream" and scope is not None and label is not None and (
                    label.get("stream_after") != scope.get("stream_after") or label.get("question") != scope.get("question")):
                label = None
            for name, arm in arms.items():
                row = transfer_case(records, question, offline["answer"], serving, arm, registration["caps"],
                                    registration["primary"]["deadline_ns"], stream=track == "stream", annotation=label,
                                    public_scope=scope,
                                    captured=load_transfer_trace(replay or out, captured, (demand["id"], track, name)))
                terminal, = row["trace"]["rows"]
                last = terminal["attempts"][-1] if terminal["attempts"] else {}
                ranked = {key for key, _ in last.get("ranking", [])}
                selected_sessions = {membership[key]["session"] for key in ranked}
                supports = set() if retimed else set(offline["sessions"])
                turns = set() if retimed else set(offline["turns"])
                independent = [{span["source_id"] for span in group} for group in label["support_sets"]] if label else []
                retrieval_at = last.get("phase_times", {}).get("post_retrieval")
                session_recall = len(selected_sessions & supports) / len(supports) if supports else None
                row.update(track=track, arm=name, replication=demand["id"] in upstream,
                           answerable=(bool(label["aliases"]) if label is not None else None) if retimed else not offline["abstain"],
                           session_recall=session_recall,
                           session_recall_before_deadline=(session_recall if retrieval_at is not None
                                                          and retrieval_at < terminal["deadline"]
                                                          else 0 if supports else None),
                           native_turn_recall=len(ranked & turns) / len(turns) if turns else None,
                           turn_recall=max((len(ranked & group) / len(group) for group in independent), default=None))
                rows.append(retain_transfer_trace(out, row))
    receipt = dict(histories=len(cases), rows=rows, oracle=oracle_rows, **transfer_coverage(rows, annotation_sha256), **inference)
    write_json(out / "receipt.json", receipt)
    return receipt
