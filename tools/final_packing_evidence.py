"""Project independently replayed packing cells without shipping private proposals or labels."""

import argparse
from pathlib import Path
from shutil import copyfile

from prima_act.benchmarks.data import file_hash, normalize
from prima_act.benchmarks.musique import musique_report
from prima_act.benchmarks.serving_v2 import parse_reason
from prima_act.wire import encode, read_json, require


def read(path):
    return read_json(path.read_bytes())


def first_observable_loss(loss, terminal):
    if not loss["answerable"]:
        return "not-applicable"
    if first := loss["first_measurable_loss"]:
        return first
    for attempt in terminal["attempts"]:
        if "packed_records" not in attempt:
            continue
        packed = {f"E{key + 1}" for key in attempt["packing"]["selected"]}
        for reply in attempt["reader"]:
            decision, incomplete = parse_reason(reply, packed)
            if incomplete and reply.get("stop") == "token_limit":
                return "truncated-response"
            if decision in {"invalid_json", "invalid_schema", "duplicate_labels", "nonexistent_labels"}:
                return "parse-failure"
            if decision == "unknown":
                return "reader-abstention"
        confirmation = attempt.get("confirmation", {})
        if any(not check["passed"] for check in confirmation.get("observations", ())):
            return "verification-rejection"
    return "unknown"


def export(root, plan, *, diagnostics=False):
    live = read(root / "execution.json")
    recorded = read(root / "report.json")
    frozen = read(plan)
    arms_by_order = ["rank-only-v1", "legacy", "source-balanced-v1"]
    require(frozen["planned_offers"] == len(arms_by_order) * 2
            and read(root / "planned.json") == dict(offers=frozen["planned_offers"], arms=arms_by_order,
                                                     execution_sha256=live["execution_sha256"])
            and [row["arm"] for row in recorded["arms"]] == arms_by_order,
            "packing diagnostic lacks its exact matched offer and arm roster")
    require(live["exit_code"] == 0 and live["remaining_job_processes"] == 0 and live["execution_sha256"] == file_hash(plan),
            "packing execution did not cleanly complete the frozen plan")
    require(0 < live["elapsed_ns"] <= live["cap_seconds"] * 10**9 and live["cap_seconds"] == frozen["cap_seconds"]
            and all(live[key] == value for key, value in frozen.items() if key not in {"source_revision", "source_tree"})
            and recorded["plan_sha256"] == frozen["plan_sha256"], "packing inputs or wall ceiling differ from the frozen plan")
    arms = []
    chosen = None
    shared_caps = None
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
            inputs = saved["inputs"]
            require(shared_caps in (None, inputs["caps"])
                    and inputs["arm"].get("candidate_order") == (None if key == "legacy" else key),
                    "packing capture used a different cap or candidate order")
            shared_caps = inputs["caps"]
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
            if diagnostics:
                offers[-1]["first_observable_loss"] = first_observable_loss(loss, terminal)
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
    return dict(schema=2 if diagnostics else 1, scope="one already-exposed controlled train group", purpose="development_only",
                status="complete", model_wall_ns=live["elapsed_ns"], source_revision=live["source_revision"],
                execution_sha256=live["execution_sha256"], arms=arms, offline_gold_diagnostic=value)


def qualification(run, plan, expected, out=None):
    capture = run if out else run / "capture"
    value = export(capture, plan)
    require(encode(value) == expected.read_bytes(), "packing replay differs from the published projection")
    if out is None:
        require(encode(value) == (run / "qualification-replay.json").read_bytes(), "packing qualification receipt changed")
        return
    out.mkdir()
    members = ["execution.json", "planned.json", "report.json"]
    for row in value["arms"]:
        arm = row["arm"]
        receipt = read(capture / arm / "receipt.json")
        files = ["receipt.json", "gold-subset.jsonl", "predictions.jsonl", "official-metrics.json"]
        if "inference_sha256" in receipt:
            files.extend(("inference.json", "public-inputs.jsonl"))
        members.extend(f"{arm}/{name}" for name in files)
        members.extend(f"{arm}/traces/{row['trace']}" for row in receipt["ledger"])
    for name in members:
        target = out / "capture" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(run / name, target)
    with (out / "qualification-replay.json").open("xb") as stream:
        stream.write(encode(value))
    qualification(out, plan, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "execution-plan"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--published-observations", type=Path)
    parser.add_argument("--verify-audit", action="store_true")
    parser.add_argument("--diagnostics", action="store_true", help="write optional first-observable-loss fields")
    args = parser.parse_args()
    if args.verify_audit:
        require(encode(export(args.run, args.execution_plan)) == (args.run / "qualification-audit.json").read_bytes(),
                "live packing qualification audit does not reproduce")
        return
    if args.published_observations:
        qualification(args.run, args.execution_plan, args.published_observations, args.out)
        return
    require(args.out is not None, "packing projection needs an output path")
    payload = encode(export(args.run, args.execution_plan, diagnostics=args.diagnostics))
    with args.out.open("xb") as stream:
        stream.write(payload)


if __name__ == "__main__":
    main()
