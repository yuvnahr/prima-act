"""Bind offline gold to audited request snapshots."""
from ._vendor.selector import segments
from .audit import audit_bundle, read_bundle
from .request import load_plan
from .wire import read_json, require

SPAN_FIELDS = ("source_id", "version", "start", "end")


def span_key(span):
    return tuple(span[field] for field in SPAN_FIELDS)


def coordinates(spans):
    return {(source, version, offset) for source, version, start, end in map(span_key, spans)
            for offset in range(start, end)}


def gold_fields(label, identity):
    require(isinstance(label, dict) and set(label) == {"answer", "required"}
            and isinstance(label["answer"], str) and label["answer"] and isinstance(label["required"], list),
            f"invalid gold at {identity}: expected answer and required span array")
    return label


def validate_spans(spans, snapshot, identity):
    records = {(str(record.id), str(record.revision)): record for record in snapshot.values()}
    seen = set()
    for span in spans:
        require(isinstance(span, dict) and set(span) == set(SPAN_FIELDS)
                and isinstance(span["source_id"], str) and isinstance(span["version"], str)
                and type(span["start"]) is int and type(span["end"]) is int,
                f"invalid gold span at {identity}: {span!r}")
        source, version, start, end = key = span_key(span)
        record = records.get((source, version))
        require(record is not None, f"unknown captured source revision {source}@{version} at {identity}")
        require(0 <= start < end <= len(record.text),
                f"gold span out of bounds for {source}@{version} at {identity}: [{start}, {end})")
        require((start, end) in segments(record.text),
                f"gold span must match one whole fixture atom for {source}@{version} at {identity}: [{start}, {end})")
        require(key not in seen, f"duplicate gold span {key!r} at {identity}")
        seen.add(key)


def label_index(annotations):
    require(isinstance(annotations, dict) and type(annotations.get("schema")) is int
            and annotations["schema"] in (1, 2), "unknown evaluation annotation schema")
    if annotations["schema"] == 1:
        require(set(annotations) == {"schema", "frontiers"} and isinstance(annotations["frontiers"], dict),
                "schema 1 annotations need a frontiers object")
        labels = {}
        for frontier, label in annotations["frontiers"].items():
            require(isinstance(frontier, str) and frontier.isascii() and frontier.isdecimal()
                    and frontier == str(int(frontier)), f"invalid legacy annotation frontier {frontier!r}")
            labels[frontier] = gold_fields(label, f"legacy frontier {frontier}")
        return labels
    require(set(annotations) == {"schema", "labels"} and isinstance(annotations["labels"], list),
            "schema 2 annotations need a labels array")
    labels = {}
    for row in annotations["labels"]:
        require(isinstance(row, dict) and set(row) == {"scenario", "request", "frontier", "answer", "required"}
                and all(isinstance(row[key], str) and row[key] for key in ("scenario", "request"))
                and type(row["frontier"]) is int and row["frontier"] >= 0,
                f"invalid schema 2 label identity or fields: {row!r}")
        identity = row["scenario"], row["request"], row["frontier"]
        require(identity not in labels, f"duplicate annotation label for {identity!r}")
        labels[identity] = gold_fields(dict(answer=row["answer"], required=row["required"]), identity)
    return labels


def evaluation_inputs(path, annotations):
    run_schema, config, contents = read_bundle(path)
    audit_bundle(run_schema, config, contents)
    labels = label_index(annotations)
    annotation_schema = annotations["schema"]
    initial, plan = load_plan(config)
    legacy_contexts = {}
    used = set()
    rows = []
    for index, (scenario, demands, events, _) in enumerate(plan):
        data = read_json(contents[f"scenario-{index}.json"])
        edits = {identity: record for identity, record, _ in events}
        snapshots = [(initial, ())]
        for event in data["history"]:
            if event["kind"] == "applied":
                record = edits[event["event"]]
                records, history = snapshots[-1]
                snapshots.append((records | {record.id: record}, (*history, record)))
        for demand, terminal, attempts in zip(demands, data["terminals"], data["attempts"]):
            labeled = []
            for attempt in attempts:
                frontier = attempt["snapshot"]
                identity = scenario, demand["id"], frontier
                where = f"scenario {scenario!r}, request {demand['id']!r}, frontier {frontier}, attempt {attempt['number']}"
                snapshot, history = snapshots[frontier]
                key = identity
                if annotation_schema == 1:
                    key = str(frontier)
                    context = (demand["question"], history)
                    previous, prior_where = legacy_contexts.setdefault(key, (context, where))
                    require(previous == context, f"ambiguous legacy gold at {where}; it also labels "
                            f"{prior_where} with a different question or captured history. Use schema 2.")
                require(key in labels, f"missing annotation label for {where}")
                gold = labels[key]
                validate_spans(gold["required"], snapshot, where)
                used.add(key)
                labeled.append((attempt, gold))
            rows.append((scenario, demand, terminal, labeled))
    if annotation_schema == 2:
        unmatched = labels.keys() - used
        require(not unmatched, f"annotation labels do not match any captured scenario/request/frontier: {sorted(unmatched)!r}")
    return run_schema, annotation_schema, contents, rows
