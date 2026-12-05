"""Project independently replayed packing cells without shipping private proposals or labels."""

import argparse
from pathlib import Path

from prima_act.benchmarks.data import file_hash, normalize
from prima_act.benchmarks.musique import musique_report
from prima_act.wire import encode, read_json, require


def read(path):
    return read_json(path.read_bytes())


def export(root, plan):
    live = read(root / "execution.json")
    recorded = read(root / "report.json")
    require(live["exit_code"] == 0 and live["remaining_job_processes"] == 0 and live["execution_sha256"] == file_hash(plan),
            "packing execution did not cleanly complete the frozen plan")
    arms = []
    chosen = None
    for row in recorded["arms"]:
        key = row["arm"]
        require(key in {"rank-only-v1", "legacy", "source-balanced-v1"}, "unexpected packing diagnostic arm")
        raw = root / key
        losses = []
        metrics = musique_report(raw, losses=losses)
        receipt = raw / "receipt.json"
        require(losses == row["support"] and metrics == row["metrics"] and file_hash(receipt) == row["receipt_sha256"],
                "packing diagnostic did not independently reproduce")
        gold = [read_json(line) for line in (raw / "gold-subset.jsonl").read_bytes().splitlines()]
        selected = [(item["id"], item["answerable"]) for item in gold]
        require(chosen in (None, selected), "packing controls received different offers")
        chosen = selected
        offers = []
        for loss, link in zip(losses, read(receipt)["ledger"], strict=True):
            saved = read(raw / "traces" / link["trace"])
            terminal, = saved["trace"]["rows"]
            costs = [reply for attempt in terminal["attempts"] for reply in attempt["reader"]]
            offers.append(dict(answerable=loss["answerable"], terminal=loss["terminal"],
                first_measurable_loss=loss["first_measurable_loss"], trace_sha256=loss["trace_sha256"],
                support_paragraphs=len(loss["support_paragraphs"]) if loss["support_paragraphs"] is not None else None,
                missing_support_by_stage=[{name: len(ids) if ids is not None else None
                                           for name, ids in a["missing_paragraphs"].items()} for a in loss["attempts"]],
                substantive_proposals=sum(a["substantive_proposals"] for a in loss["attempts"]),
                reader_calls=terminal["used"].get("reader_calls", 0), reader_cuda_ns=sum(row["cuda_stream_ns"] for row in costs),
                prompt_tokens=max((a["prompt_tokens"] or 0 for a in loss["attempts"]), default=0)))
        arms.append(dict(arm=key, metrics=metrics, offers=offers, receipt_sha256=row["receipt_sha256"]))
    require(chosen is not None, "empty packing comparison")
    oracle = recorded["oracle_context"]
    value = dict(input_tokens=oracle["input_tokens"], reader_call=oracle["reader_call"], published=False)
    if oracle["reader_call"]:
        answerable, = [item for item in gold if item["answerable"]]
        reply = oracle["reply"]
        try:
            result = read_json(reply["text"]).get("answer")
        except (AttributeError, ValueError):
            result = None
        value.update(reader_cuda_ns=reply["cuda_stream_ns"],
                     correct=isinstance(result, str) and normalize(result) in {normalize(answerable["answer"]),
                                                                             *map(normalize, answerable.get("answer_aliases", []))},
                     substantive=isinstance(result, str) and result.strip() not in ("", "UNKNOWN"))
    return dict(schema=1, scope="one already-exposed controlled train group", purpose="development_only",
                status="complete", model_wall_ns=live["elapsed_ns"], source_revision=live["source_revision"],
                execution_sha256=live["execution_sha256"], arms=arms, offline_gold_diagnostic=value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "execution-plan", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    payload = encode(export(args.run, args.execution_plan))
    with args.out.open("xb") as stream:
        stream.write(payload)


if __name__ == "__main__":
    main()
