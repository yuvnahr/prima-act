"""Paired MuSiQue-Full paragraph and sufficiency evaluation."""
from collections import Counter, defaultdict
from itertools import zip_longest
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from .._vendor.runtime import Source, atomize
from ..wire import digest, encode, read_json, require
from .cells import audit_inference, seal
from .data import file_hash, source
from .datasets import MUSIQUE_SCORER, checksum, sources
from .replay import NS, run_trace
from .serve import ARMS, LIMITS
from .trace_audit import audit_trace


def paired_musique(rows, count):
    groups, strata = defaultdict(list), defaultdict(list)
    for row in rows:
        groups[row["id"]].append(row)
    for identity, pair in groups.items():
        require(len(pair) == 2 and all(type(row["answerable"]) is bool for row in pair)
                and {row["answerable"] for row in pair} == {False, True}, "MuSiQue group lacks matched counterparts")
        hops = {len(row["question_decomposition"]) for row in pair}
        require(len(hops) == 1 and hops <= {2, 3, 4}, "MuSiQue counterparts disagree on hop count")
        strata[hops.pop()].append(identity)
    require(type(count) is int and 0 < count <= len(groups), "invalid MuSiQue group count")
    ranked = [sorted(strata[hops], key=lambda identity: digest(encode([17, identity]))) for hops in sorted(strata)]
    selected = [identity for layer in zip_longest(*ranked) for identity in layer if identity is not None][:count]
    return [row for identity in selected for row in groups[identity]]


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
                  deadline_ns=24 * 3600 * NS):
    root, out = Path(root), Path(out)
    require(type(deadline_ns) is int and 0 < deadline_ns <= 24 * 3600 * NS, "invalid MuSiQue deadline")
    archive_path = root / "musique/release.zip"
    archive_pin = sources()["musique/release.zip"][2]
    require(file_hash(archive_path) == archive_pin, "MuSiQue archive differs from its release pin")
    scorer = root / "musique/scorer"
    require(all(checksum(scorer / name, "git_blob") == sha for name, sha in MUSIQUE_SCORER.items()),
            "MuSiQue evaluator differs from the pinned upstream code")
    if development_rows is None:
        require(split in {"dev", "train"}, "unsupported MuSiQue split")
        with ZipFile(archive_path) as archive, archive.open(f"data/musique_full_v1.0_{split}.jsonl") as stream:
            gold = paired_musique((read_json(line) for line in stream if line.strip()), count)
    else:
        gold = paired_musique(development_rows, count)
    trace_root = out / "traces"
    trace_root.mkdir(parents=True)
    gold_path, prediction_path = out / "gold-subset.jsonl", out / "predictions.jsonl"
    gold_path.write_bytes(b"".join(encode(row) + b"\n" for row in gold))
    predictions, ledger = [], []
    arm = ARMS["C"] | {"retrieval": "native_dense"}
    if candidate_order is not None:
        require(development_rows is not None, "experimental MuSiQue packing requires retained development groups")
        arm["candidate_order"] = candidate_order
    for i, item in enumerate(gold, 1):
        print(f"Progress {i}/{len(gold)} MuSiQue group {(i + 1) // 2}", flush=True)
        records, indices = musique_paragraphs(item)
        key = digest(encode([item["id"], i]))
        demand = dict(id=key, question=item["question"], arrival=0, deadline=deadline_ns)
        spec = dict(demands=[demand], events=[], caps=LIMITS, arm=arm, corpus_sha256=digest(encode(records)))
        trace = run_trace(records, spec["demands"], [], serving.attempt, arm, LIMITS, drain=False, ready_delay_ns=0)
        audit = audit_trace(trace, spec["demands"], [], arm, LIMITS)
        audit_inference(trace, spec, records)
        terminal, = trace["rows"]
        predictions.append(musique_prediction(item["id"], terminal, indices))
        filename = f"{key}.json"
        seal(trace_root, filename, dict(inputs=spec, trace=trace, audit=audit))
        ledger.append(dict(id=item["id"], trace=filename, trace_sha256=file_hash(trace_root / filename),
                           outcome=terminal["outcome"]))
    prediction_path.write_bytes(b"".join(encode(row) + b"\n" for row in predictions))
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", str((scorer / "evaluate_v1.0.py").resolve()),
                             str(prediction_path), str(gold_path)], capture_output=True)
    if result.returncode:
        raise RuntimeError("MuSiQue official evaluator failed: " + result.stderr.decode("utf-8", errors="replace"))
    metrics = read_json(result.stdout)
    seal(out, "official-metrics.json", metrics)
    receipt = dict(groups=count, counts=musique_counts(gold, predictions), metrics=metrics, ledger=ledger,
                   gold_sha256=file_hash(gold_path), predictions_sha256=file_hash(prediction_path),
                   metrics_sha256=file_hash(out / "official-metrics.json"), source_sha256=archive_pin,
                   coverage_reason=None if count == 100 else f"MuSiQue used {count} of the protocol's 100 paired groups")
    seal(out, "receipt.json", receipt)
    return {"groups": count, "counts": receipt["counts"], "metrics": metrics}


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
