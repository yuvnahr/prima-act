"""VersionQA and LongMemEval native-granularity and label-gated transfer runs."""
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta
from pathlib import Path
import re

from ..wire import digest, encode, read_json, require
from .data import connected_groups, normalize, source, write_json
from .datasets import parquet_records
from .replay import run_trace
from .scoring import score_trace
from .serve import ARMS, LIMITS
from .trace_audit import audit_trace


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


def versionqa_inputs(root, legal):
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
        for row in sorted(versions, key=lambda item: item["chunk_id"]):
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
    with (root / "evaluation.csv").open(encoding="utf-8-sig", newline="") as stream:
        queries, answers = [], {}
        exact_seen = set()
        for number, row in enumerate(csv.DictReader(stream), 1):
            row = {key.casefold(): value for key, value in row.items()}
            base = row["type"], row["question"]
            identity = digest(encode([number, *base]))
            if base in exact_seen:
                excluded["repeated_question_text_retained"] += 1
            exact_seen.add(base)
            if not row["question"] or not row["answer"]:
                excluded["malformed_question"] += 1
                continue
            queries.append(dict(id=identity, question=row["question"], category=row["type"], archive=True))
            answers[identity] = row["answer"]
    require(corpus and queries, "empty VersionQA release")
    return corpus, queries, answers, metadata, dict(excluded)


def history_inputs(item):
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
            if turn.get("has_answer") is True:
                native_turns.append(key)
    support_sessions = set(item["answer_session_ids"])
    require(support_sessions <= set(ids), "unknown LongMemEval answer session")
    question = dict(id=item["question_id"], question=item["question"], category=item["question_type"],
                    question_timestamp=question_at.isoformat(), archive=True)
    offline = dict(answer=item["answer"], sessions=sorted(support_sessions), turns=native_turns,
                   abstain=item["question_id"].endswith("_abs"))
    return records, question, offline, membership


def arm_panel(registration):
    return {"B": ARMS["B"] | {"retrieval": registration["primary"]["fixed"]},
            "C": ARMS["C"], "version_hint_hybrid": ARMS["B"] | {"retrieval": "hybrid"},
            "no_version_filter": ARMS["B"] | {"retrieval": "hybrid"}}


def transfer_case(corpus, demand, expected, serving, arm, caps, deadline, *, stream=False, annotation=None, version_filter=False):
    records = corpus
    request = dict(demand, arrival=0, deadline=deadline)
    events = []
    if version_filter:
        revisions = {record["revision"] for record in corpus
                     if re.search(r"(?<![0-9A-Za-z.])v?" + re.escape(record["revision"]) + r"(?![0-9A-Za-z.])",
                                  demand["question"])}
        if revisions:
            records = [row for row in corpus if row["revision"] in revisions]
    if stream:
        by_date = sorted(enumerate(records), key=lambda item: (item[1]["effective_at"], item[0]))
        records = []
        for i, (_, record) in enumerate(by_date):
            events.append(dict(id=f"revision-{i}", arrival=i * 10_000, record=record))
        arrival = len(events) * 10_000
        request.update(arrival=arrival, deadline=arrival + deadline)
    trace = run_trace(records, [request], events, serving.attempt, arm, caps, drain=False, ready_delay_ns=1_000_000)
    audit_trace(trace, [request], events, arm, caps)
    terminal, = trace["rows"]
    wire = read_json(terminal["artifact"]) if terminal["artifact"] else None
    assessed = None
    if annotation:
        assessed = score_trace(trace, [request], events, records, lambda *_: annotation)["rows"][0]
    candidate = wire["answer"] if wire else ""
    return dict(id=demand["id"], group=demand.get("group"), category=demand["category"],
                published=wire is not None, native_normalized_exact=normalize(candidate) == normalize(expected),
                strict=assessed, trace=trace)


def versionqa_panel(root, out, serving, registration, *, legal, annotations=None, count=None):
    out.mkdir(parents=True)
    corpus, queries, answers, metadata, excluded = versionqa_inputs(root, legal)
    provided = {} if annotations is None else read_json(Path(annotations).read_bytes())
    require(provided.keys() <= answers.keys(), "strict VersionQA annotation references an unknown question")
    for query in queries:
        label = provided.get(query["id"])
        if label:
            require(label.get("group") and label.get("provenance") and label.get("time_semantics"),
                    "strict transfer label lacks project or Act, provenance, or time semantics")
            query["group"] = label["group"]
    if count is not None:
        queries = sorted(queries, key=lambda row: digest(encode([17, row["category"], row["id"]])))[:count]
    write_json(out / "census.json", dict(source_revisions=len(corpus), offered=len(queries), excluded=excluded,
                                        independent_groups=sorted({row["group"] for row in queries if "group" in row}),
                                        source_granularity="released_chunk", strict_answers_available=len(provided)))
    write_json(out / "sources.json", metadata)
    write_json(out / "public-questions.json", queries)
    rows = []
    for query in queries:
        for track in ("static", "stream"):
            for name, arm in arm_panel(registration).items():
                label = provided.get(query["id"])
                if track == "stream" and label and label.get("time_semantics") != "static_and_stream":
                    label = None
                row = transfer_case(corpus, query, answers[query["id"]], serving, arm, registration["caps"],
                                    registration["primary"]["deadline_ns"], stream=track == "stream", annotation=label,
                                    version_filter=name == "version_hint_hybrid")
                rows.append(dict(row, track=track, arm=name))
    receipt = dict(domain="legal" if legal else "software", queries=len(queries), strict_labeled=len(provided), rows=rows)
    write_json(out / "receipt.json", receipt)
    return receipt


def history_panel(raw, out, serving, registration, *, count=200, upstream=(), annotations=None):
    out.mkdir(parents=True)
    input_rows = read_json(Path(raw).read_bytes())
    ids = [item["question_id"] for item in input_rows]
    grouped = connected_groups(ids, ((item["question_id"], ["q:" + normalize(item["question"]),
                                 *("s:" + s for s in item["answer_session_ids"])]) for item in input_rows))
    selected, excluded = {}, Counter()
    for item in sorted(input_rows, key=lambda row: digest(encode([17, row["question_id"]]))):
        key = item["question_id"]
        try:
            records, question, offline, membership = history_inputs(item)
        except (KeyError, ValueError, TypeError):
            excluded["malformed_history"] += 1
            continue
        selected.setdefault(grouped[key], (records, question | {"group": grouped[key]}, offline, membership))
    labels = {} if annotations is None else read_json(Path(annotations).read_bytes())
    cases = list(selected.values())[:count]
    require(cases, "no eligible history for transfer")
    write_json(out / "census.json", dict(offered=len(cases), groups=len(selected), excluded=dict(excluded),
                                        cohort="native LongMemEval-S", strict_labeled=len(labels)))
    rows = []
    for records, demand, offline, membership in cases:
        for track in ("static", "stream"):
            for name in ("B", "C"):
                arm = arm_panel(registration)[name]
                label = labels.get(demand["id"], {}).get(track)
                row = transfer_case(records, demand, offline["answer"], serving, arm, registration["caps"],
                                    registration["primary"]["deadline_ns"], stream=track == "stream", annotation=label)
                terminal, = row["trace"]["rows"]
                last = terminal["attempts"][-1] if terminal["attempts"] else {}
                selected_sessions = {membership[key]["session"] for key, _ in last.get("ranking", [])}
                supports = set(offline["sessions"])
                row.update(track=track, arm=name, replication=demand["id"] in upstream,
                           answerable=not offline["abstain"], session_recall=len(selected_sessions & supports) / len(supports)
                           if supports else None, abstained=not row["published"])
                rows.append(row)
    write_json(out / "receipt.json", dict(histories=len(cases), rows=rows))
    return dict(histories=len(cases), rows=rows)
