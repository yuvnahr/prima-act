"""Paired MuSiQue-Full paragraph and sufficiency evaluation."""
from collections import Counter, defaultdict
from itertools import zip_longest
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from zipfile import ZipFile

from .._vendor.runtime import Source, atomize
from ..wire import digest, encode, read_json, require
from .cells import audit_inference, audit_panel_trace, seal, sealed_trace_prefix
from .data import file_hash, source
from .datasets import MUSIQUE_SCORER, checksum, sources
from .replay import NS, run_trace
from .research_reservations import MUSIQUE_PANEL, record_training_use
from .serve import ARMS, LIMITS
from .trace_audit import audit_trace

QUALIFICATION_TRAIN_PIN = "a744c66ea280cc3c10dcce6527947ce9b5ad7555f100b5416b7ad50864e67022"
QUALIFICATION_TRACE_PIN = "f8076bbf7c7fe15910debcecf964fe3bec82c98572771633f898519a6c375866"


def paired_musique(rows, count, *, public=False):
    groups, strata = defaultdict(list), defaultdict(list)
    for row in rows:
        groups[row["id"]].append(row)
    for identity, pair in groups.items():
        require(len(pair) == 2 and (public or all(type(row["answerable"]) is bool for row in pair)
                and {row["answerable"] for row in pair} == {False, True}), "MuSiQue group lacks matched counterparts")
        hops = {row["hops"] if public else len(row["question_decomposition"]) for row in pair}
        require(len(hops) == 1 and hops <= {2, 3, 4}, "MuSiQue counterparts disagree on hop count")
        strata[hops.pop()].append(identity)
    require(type(count) is int and 0 < count <= len(groups), "invalid MuSiQue group count")
    ranked = [sorted(strata[hops], key=lambda identity: digest(encode([17, identity]))) for hops in sorted(strata)]
    selected = [identity for layer in zip_longest(*ranked) for identity in layer if identity is not None][:count]
    return [row for identity in selected for row in groups[identity]]


def public_musique(item):
    return dict(id=item["id"], question=item["question"], hops=len(item["question_decomposition"]),
                paragraphs=[{key: paragraph[key] for key in ("idx", "title", "paragraph_text")}
                            for paragraph in item["paragraphs"]])


def musique_paragraphs(item):
    records, indices = [], {}
    for paragraph in item["paragraphs"]:
        idx = paragraph["idx"]
        require(type(idx) is int and idx >= 0 and str(idx) not in indices, "invalid MuSiQue paragraph index")
        title, text = paragraph["title"], paragraph["paragraph_text"]
        require(isinstance(title, str) and isinstance(text, str) and text, "invalid MuSiQue paragraph")
        public = f"{title}\n{text}" if title else text
        records.append(source(str(idx), digest(public.encode("utf-8")), public, "2022-01-01"))
        indices[str(idx)] = idx
    require(records, "MuSiQue example has no public paragraphs")
    return records, indices


def musique_prediction(identity, terminal, indices):
    payload = read_json(terminal["artifact"]) if terminal["artifact"] is not None else None
    return dict(id=identity, predicted_answer=payload["answer"] if payload else "",
                predicted_support_idxs=sorted({indices[span["source_id"]] for span in payload["citations"]}) if payload else [],
                predicted_answerable=payload is not None)


def musique_cell(item, ordinal, arm, deadline_ns):
    records, indices = musique_paragraphs(item)
    key = digest(encode([item["id"], ordinal]))
    demand = dict(id=key, question=item["question"], arrival=0, deadline=deadline_ns)
    return records, indices, dict(demands=[demand], events=[], caps=LIMITS, arm=arm, corpus_sha256=digest(encode(records)))


def musique_counts(gold, predictions):
    require(len(gold) == len(predictions), "MuSiQue prediction and gold counts differ")
    totals = Counter(offered=len(gold), false_confident=0, false_abstention=0, answerable=0, unanswerable=0)
    for item, prediction in zip(gold, predictions, strict=True):
        require(item["id"] == prediction["id"] and type(prediction["predicted_answerable"]) is bool,
                "MuSiQue predictions differ from their offered group order")
        truth, observed = item["answerable"], prediction["predicted_answerable"]
        totals.update(answerable=int(truth), unanswerable=int(not truth),
                      false_confident=int(observed and not truth), false_abstention=int(truth and not observed))
    return dict(totals)


def musique_panel(root, out, serving, *, count=100, split="dev", development_rows=None, candidate_order=None,
                  deadline_ns=24 * 3600 * NS, exclude_ids=(), locked_ids=None, protected_scope=None, use_journal=None):
    from .split_progress import publish

    root, out = Path(root), Path(out)
    require(type(deadline_ns) is int and 0 < deadline_ns <= 24 * 3600 * NS, "invalid MuSiQue deadline")
    archive_path = root / "musique/release.zip"
    archive_pin = sources()["musique/release.zip"][2]
    require(file_hash(archive_path) == archive_pin, "MuSiQue archive differs from its release pin")
    scorer = root / "musique/scorer"
    require(all(checksum(scorer / name, "git_blob") == sha for name, sha in MUSIQUE_SCORER.items()),
            "MuSiQue evaluator differs from the pinned upstream code")
    require(split in {"dev", "train"} and (not exclude_ids or split == "train" and development_rows is None),
            "unsupported MuSiQue split or exclusions")
    retained = list(development_rows) if development_rows is not None else None
    excluded = set(exclude_ids)
    locked = set(locked_ids) if locked_ids is not None else None
    require(locked is None or (split == "dev" and retained is None and not excluded and len(locked_ids) == len(locked) == count),
            "invalid MuSiQue locked group roster")

    def select(*, public):
        def selected(rows):
            eligible = (row for row in rows if row["id"] not in excluded and (locked is None or row["id"] in locked))
            pairs = paired_musique(map(public_musique, eligible) if public else eligible, count, public=public)
            require(locked is None or {row["id"] for row in pairs} == locked, "MuSiQue selected roster differs from the lock")
            return pairs

        if retained is not None:
            return selected(retained)
        require(file_hash(archive_path) == archive_pin, "MuSiQue source changed before joining judgments")
        with ZipFile(archive_path) as archive, archive.open(f"data/musique_full_v1.0_{split}.jsonl") as stream:
            return selected(read_json(line) for line in stream if line.strip())

    public = select(public=True)
    if use_journal is not None:
        require(split == "train" or retained is not None, "development journal requires MuSiQue training offers")
        record_training_use(use_journal, root, MUSIQUE_PANEL, archive_pin, {row["id"] for row in public})
    trace_root = out / "traces"
    trace_root.mkdir(parents=True)
    gold_path, prediction_path = out / "gold-subset.jsonl", out / "predictions.jsonl"
    public_path = out / "public-inputs.jsonl"
    public_path.write_bytes(b"".join(encode(row) + b"\n" for row in public))
    public_sha = file_hash(public_path)
    predictions, ledger = [], []
    arm = ARMS["C"] | {"retrieval": "native_dense"}
    if candidate_order is not None:
        require(development_rows is not None, "experimental MuSiQue packing requires retained development groups")
        arm["candidate_order"] = candidate_order
    publish("transfer", completed=0, total=count, unit="groups")
    for i, item in enumerate(public, 1):
        print(f"Progress {i}/{len(public)} MuSiQue group {(i + 1) // 2}", flush=True)
        records, indices, spec = musique_cell(item, i, arm, deadline_ns)
        trace = run_trace(records, spec["demands"], [], serving.attempt, arm, LIMITS, drain=False, ready_delay_ns=0)
        audit = audit_trace(trace, spec["demands"], [], arm, LIMITS)
        audit_inference(trace, spec, records)
        terminal, = trace["rows"]
        predictions.append(musique_prediction(item["id"], terminal, indices))
        filename = spec["demands"][0]["id"] + ".json"
        seal(trace_root, filename, dict(inputs=spec, trace=trace, audit=audit))
        ledger.append(dict(id=item["id"], trace=filename, trace_sha256=file_hash(trace_root / filename),
                           outcome=terminal["outcome"]))
        if i % 2 == 0:
            publish("transfer", completed=i // 2, total=count, unit="groups", offers=i)
    prediction_path.write_bytes(b"".join(encode(row) + b"\n" for row in predictions))
    prediction_sha = file_hash(prediction_path)
    inference = out / "inference.json"
    scope = {} if protected_scope is None else {"protected_scope": protected_scope}
    seal(out, inference.name, dict(schema=1, profile="public-first-v2", groups=count, source_sha256=archive_pin,
                                   public_sha256=public_sha, predictions_sha256=prediction_sha, ledger=ledger, **scope))
    inference_sha = file_hash(inference)
    publish("audit", completed=count, total=count, unit="groups", offers=len(public))
    gold = select(public=False)
    require([public_musique(item) for item in gold] == public and file_hash(public_path) == public_sha
            and file_hash(prediction_path) == prediction_sha and file_hash(inference) == inference_sha,
            "MuSiQue offline truth does not match the sealed inference")
    gold_path.write_bytes(b"".join(encode(row) + b"\n" for row in gold))
    metrics = official_metrics(scorer, prediction_path, gold_path)
    seal(out, "official-metrics.json", metrics)
    receipt = dict(groups=count, counts=musique_counts(gold, predictions), metrics=metrics, ledger=ledger,
                   gold_sha256=file_hash(gold_path), predictions_sha256=prediction_sha, inference_sha256=inference_sha,
                   metrics_sha256=file_hash(out / "official-metrics.json"), source_sha256=archive_pin,
                   coverage_reason=None if count == 100 else f"MuSiQue used {count} of the protocol's 100 paired groups",
                   **scope)
    seal(out, "receipt.json", receipt)
    return {"groups": count, "counts": receipt["counts"], "metrics": metrics}


def musique_prefix(directory, public, scope):
    public_path = directory / "public-inputs.jsonl"
    expected = b"".join(encode(item) + b"\n" for item in public)
    raw = public_path.read_bytes() if public_path.is_file() else b""
    require(expected.startswith(raw), "interrupted MuSiQue public inputs differ from the approved cohort")
    roster = [digest(encode([item["id"], ordinal])) + ".json" for ordinal, item in enumerate(public, 1)]
    traces = directory / "traces"
    prefix = sealed_trace_prefix(traces, roster if raw == expected else [])
    outcomes, ledger, predictions = Counter(), [], []
    arm = ARMS["C"] | {"retrieval": "native_dense"}
    for ordinal, (item, name) in enumerate(zip(public, prefix), 1):
        records, indices, spec = musique_cell(item, ordinal, arm, 24 * 3600 * NS)
        path = traces / name
        terminal = audit_panel_trace(path, spec, records)
        outcomes[terminal["outcome"]] += 1
        ledger.append(dict(id=item["id"], trace=name, trace_sha256=file_hash(path), outcome=terminal["outcome"]))
        predictions.append(musique_prediction(item["id"], terminal, indices))
    inference = directory / "inference.json"
    groups = len(public) // 2
    if inference.is_file():
        predicted = b"".join(encode(row) + b"\n" for row in predictions)
        require(len(prefix) == len(public) and (directory / "predictions.jsonl").read_bytes() == predicted
                and read_json(inference.read_bytes()) == dict(schema=1, profile="public-first-v2", groups=groups,
                    source_sha256=scope["source_sha256"], public_sha256=digest(expected), predictions_sha256=digest(predicted),
                    ledger=ledger, protected_scope=scope), "interrupted MuSiQue inference seal differs from its capture")
    return dict(planned_groups=groups, retained_complete_groups=len(prefix) // 2, planned_offers=len(public),
                retained_offers=len(prefix), outcomes=dict(outcomes), public_inputs_sha256=digest(raw) if raw == expected else None,
                inference_sha256=file_hash(inference) if inference.is_file() else None)


def support_loss(item, terminal, records):
    required = {str(row["idx"]) for row in item["paragraphs"] if row["is_supporting"]} if item["answerable"] else None
    by_id = {row["source_id"]: row for row in records}
    loss = None
    rows = []
    for attempt in terminal["attempts"]:
        ranking = attempt.get("ranking")
        sources = [Source(f"S{i}", id, revision, by_id[id]["text"]) for i, (id, revision) in enumerate(ranking or ())]
        packing = attempt.get("packing")
        stages = dict(corpus=set(by_id), dense=set(row[0] for row in attempt["dense_pool"]) if "dense_pool" in attempt else None,
                      top_ten=set(row[0] for row in ranking) if ranking is not None else None,
                      atomized={sources[atom.source].source_id for atom in atomize(sources)} if ranking is not None else None,
                      candidates={sources[atom["source"]].source_id for atom in packing["atoms"]} if packing is not None else None,
                      packed={span["source_id"] for span in attempt["packed_records"]} if "packed_records" in attempt else None)
        missing = {stage: sorted(required - ids) if required is not None and ids is not None else None
                   for stage, ids in stages.items()}
        first = next((stage for stage, ids in missing.items() if ids), None)
        loss = first if loss is None else loss
        spans = attempt.get("packed_records", ())
        paragraphs = {id: dict(covered=len({offset for span in spans if span["source_id"] == id
                                            for offset in range(span["start"], span["end"])}),
                               full=len(by_id[id]["text"])) for id in sorted(required or ()) if id in by_id}
        rows.append(dict(missing_paragraphs=missing, first_measurable_loss=first, outcome=attempt["outcome"],
                         packed_whole_paragraph_coordinates=paragraphs, prompt_tokens=packing["tokens"] if packing else None,
                         substantive_proposals=sum(row["answer"] != "UNKNOWN" for row in attempt["candidates"]),
                         exact_support_feasibility=None, gold_minimal_spans=None))
    return dict(offer=terminal["id"], answerable=item["answerable"], support_paragraphs=sorted(required) if required is not None else None,
                terminal=terminal["outcome"], first_measurable_loss=loss, attempts=rows)


def musique_report(directory, *, losses=None):
    receipt = read_json((directory / "receipt.json").read_bytes())
    paths = [directory / name for name in ("gold-subset.jsonl", "predictions.jsonl", "official-metrics.json")]
    require(receipt["source_sha256"] == sources()["musique/release.zip"][2]
            and [file_hash(path) for path in paths] == [receipt[key] for key in
                  ("gold_sha256", "predictions_sha256", "metrics_sha256")], "MuSiQue report artifact changed")
    gold, predictions = ([read_json(line) for line in path.read_bytes().splitlines()] for path in paths[:2])
    if "inference_sha256" in receipt:
        raw = (directory / "inference.json").read_bytes()
        inference = read_json(raw)
        public_path = directory / "public-inputs.jsonl"
        expected = b"".join(encode(public_musique(row)) + b"\n" for row in gold)
        scope = {key: receipt[key] for key in ("protected_scope",) if key in receipt}
        require(digest(raw) == receipt["inference_sha256"] and public_path.read_bytes() == expected
                and inference == dict(schema=1, profile="public-first-v2", groups=receipt["groups"],
                                      source_sha256=receipt["source_sha256"], public_sha256=digest(expected),
                                      predictions_sha256=receipt["predictions_sha256"], ledger=receipt["ledger"], **scope),
                "MuSiQue public inference capture changed")
    require(paired_musique(gold, receipt["groups"]) == gold
            and len(gold) == len(predictions) == len(receipt["ledger"]) == 2 * receipt["groups"], "MuSiQue paired ledger differs")
    for i, (item, predicted, link) in enumerate(zip(gold, predictions, receipt["ledger"], strict=True), 1):
        key = digest(encode([item["id"], i]))
        filename = f"{key}.json"
        path = directory / "traces" / filename
        require(link["id"] == item["id"] and link["trace"] == filename and link["trace_sha256"] == file_hash(path),
                "MuSiQue retained trace differs")
        saved = read_json(path.read_bytes())
        spec, trace = saved["inputs"], saved["trace"]
        records, indices = musique_paragraphs(item)
        require(spec["corpus_sha256"] == digest(encode(records)) and len(spec["demands"]) == 1
                and spec["demands"][0]["id"] == key and spec["demands"][0]["question"] == item["question"]
                and spec["arm"]["strict"] and spec["arm"]["retrieval"] == "native_dense"
                and audit_trace(trace, spec["demands"], spec["events"], spec["arm"], spec["caps"]) == saved["audit"],
                "MuSiQue static trace audit differs")
        audit_inference(trace, spec, records)
        terminal, = trace["rows"]
        require(link["outcome"] == terminal["outcome"] and predicted == musique_prediction(item["id"], terminal, indices),
                "MuSiQue paragraph predictions differ from released evidence")
        if losses is not None:
            losses.append(support_loss(item, terminal, records) | {"trace_sha256": link["trace_sha256"]})
    counts = musique_counts(gold, predictions)
    metrics = read_json(paths[2].read_bytes())
    require(receipt["counts"] == counts and receipt["metrics"] == metrics, "MuSiQue results differ from their report")
    return dict(groups=receipt["groups"], **counts, **metrics)


def retained_train(directory):
    quick = read_json((directory / "quick-receipt.json").read_bytes())
    require(quick["split"] == "train", "packing comparison requires an already exposed MuSiQue training panel")
    musique_report(directory)
    return [read_json(line) for line in (directory / "gold-subset.jsonl").read_bytes().splitlines()]


def official_metrics(scorer, predictions, gold):
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", str((scorer / "evaluate_v1.0.py").resolve()),
                             str(predictions), str(gold)], capture_output=True, timeout=180)
    if result.returncode:
        raise RuntimeError("MuSiQue official evaluator failed: " + result.stderr.decode("utf-8", errors="replace"))
    return read_json(result.stdout)


def qualification_replay(directory, scorer):
    require(file_hash(directory / "quick-receipt.json") == QUALIFICATION_TRAIN_PIN
            and file_hash(directory / "receipt.json") == QUALIFICATION_TRACE_PIN,
            "MuSiQue qualification requires the exact frozen, exposed training replay")
    require(all(checksum(scorer / name, "git_blob") == sha for name, sha in MUSIQUE_SCORER.items()),
            "MuSiQue evaluator differs from the pinned upstream code")
    result = musique_report(directory)
    gold = directory / "gold-subset.jsonl"
    hops = Counter(len(read_json(line)["question_decomposition"]) for line in gold.read_bytes().splitlines())
    metrics = official_metrics(scorer, directory / "predictions.jsonl", gold)
    require(hops == {2: 2, 3: 2, 4: 2} and result["groups"] == 3
            and metrics == read_json((directory / "official-metrics.json").read_bytes()),
            "MuSiQue official scoring or qualification hop strata differ")
    return dict(split="train", evidence="replayed exposed historical evidence", hop_counts={str(k): hops[k] for k in sorted(hops)},
                audit=result, quick_receipt_sha256=QUALIFICATION_TRAIN_PIN, raw_receipt_sha256=QUALIFICATION_TRACE_PIN)


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Independently replay the frozen exposed MuSiQue training sample")
    for name in ("source", "scorer", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    result = qualification_replay(args.source, args.scorer)
    args.out.mkdir()
    receipt = read_json((args.source / "receipt.json").read_bytes())
    members = ["quick-receipt.json", "receipt.json", "gold-subset.jsonl", "predictions.jsonl", "official-metrics.json"]
    members += ["traces/" + row["trace"] for row in receipt["ledger"]]
    for name in members + list(MUSIQUE_SCORER):
        upstream = name in MUSIQUE_SCORER
        target = args.out / ("scorer" if upstream else "panel") / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile((args.scorer if upstream else args.source) / name, target)
    require(qualification_replay(args.out / "panel", args.out / "scorer") == result, "MuSiQue export changed during replay")
    seal(args.out, "qualification-replay.json", result)


if __name__ == "__main__":
    main()
