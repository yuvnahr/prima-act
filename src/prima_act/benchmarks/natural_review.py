"""Build and validate local, blinded B12 pilot annotation packets."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re

from ..wire import digest, encode, read_json, require
from .data import citation, file_hash, normalize, valid_citation, validate_source
from .quick_process import atomic_json


FIELD = re.compile(r"^[ \t]*\|[ \t]*(?P<key>[a-zA-Z][a-zA-Z0-9 _-]{1,34})[ \t]*=[ \t]*"
                   r"(?P<value>[^{}\[\]<>|=\r\n]{2,80}?)[ \t]*$", re.MULTILINE)
FACT = re.compile(r"(?:distance|mass|velocity|period|temperature|surface|density|inclination|rotation|"
                  r"radius|diameter|latitude|longitude|attendance|teams|events|nations|capacity|year|date|duration)")
PROSE = re.compile(r"^[A-Z][^{}<>=\r\n]{29,499}$", re.MULTILINE)
NUMBER = re.compile(r"(?<!\w)\d+(?:[,.]\d+)*(?!\w)")
PIN = re.compile(r"[0-9a-f]{64}")
REPLAY_FILES = {"development-public.json", "development-truth.json", "development-attribution.json"}
REVIEW_MANIFEST = "development-review.json"
REVIEW_PURPOSES = {"natural-development-v1", "natural-estimation-v1", "natural-confirmation-v1"}


def checked_capture(capture):
    receipt = read_json((capture / "receipt.json").read_bytes())
    files = ("public-template.json", "source-manifest.json")
    payloads = [(capture / name).read_bytes() for name in files]
    require(all(digest(raw) == receipt[name] for name, raw in zip(files, payloads, strict=True)), "capture receipt differs")
    public, attribution = map(read_json, payloads)
    require(public["provenance"]["source_manifest_sha256"] == receipt["source-manifest.json"]
            and attribution["frame_sha256"] == receipt["frame_sha256"], "capture attribution or frame binding differs")
    return public, attribution, receipt


def fields(record):
    values = defaultdict(list)
    for match in FIELD.finditer(record["text"]):
        key = normalize(match["key"].replace("_", " "))
        value = match["value"]
        if FACT.search(key) and any(char.isdigit() for char in value) and "http" not in value:
            values[key].append(citation(record, *match.span("value")))
    return {key: found[0] for key, found in values.items() if len(found) == 1}


def prose_slots(record):
    found = defaultdict(list)
    for line in PROSE.finditer(record["text"]):
        original = line[0]
        for number in NUMBER.finditer(original):
            before, after = original[:number.start()], original[number.end():]
            if len(before) < 12 or "[" in before[-12:] or "|" in original:
                continue
            context = before + "___" + after
            start, end = line.start() + number.start(), line.start() + number.end()
            found[context].append(citation(record, start, end))
    return {context: found[context][0] for context in found if len(found[context]) == 1}


def candidate_pool(public, attribution):
    for block in public["trace_blocks"]:
        current = {record["source_id"]: record for record in block["records"]}
        for record in current.values():
            validate_source(record)
        values = {key: fields(record) for key, record in current.items()}
        prose = {key: prose_slots(record) for key, record in current.items()}
        for event in block["events"]:
            after = event["record"]
            validate_source(after)
            page, revision = after["source_id"], after["revision"]
            before = current[page]
            require(before["effective_at"] < after["effective_at"] == event["source_timestamp"], "candidate revision chronology differs")
            prior, following = values[page], fields(after)
            current[page], values[page] = after, following
            old_prose, new_prose = prose[page], prose_slots(after)
            prose[page] = new_prose
            details = next(row for row in attribution["pages"][page]["revisions"] if row["id"] == revision)
            require(details["source_sha256"] == after["sha256"], "candidate attribution bytes differ")
            for key in prior.keys() & following.keys():
                left, right = prior[key], following[key]
                kind = "unchanged" if normalize(left["text"]) == normalize(right["text"]) else "changed"
                identity = digest(encode([17, block["id"], page, revision, key]))
                yield dict(id=identity, block=block["id"], page=page, field=key, kind=kind,
                           question=f"What is the value of the {key} field in the article {details['page_title']}?",
                           values=[left, right], timestamps=[before["effective_at"], after["effective_at"]])
            unchanged = 0
            for context in sorted(old_prose.keys() & new_prose.keys()):
                left, right = old_prose[context], new_prose[context]
                kind = "unchanged" if left["text"] == right["text"] else "changed"
                if kind == "unchanged" and unchanged >= 1:
                    continue
                unchanged += kind == "unchanged"
                key = digest(encode(context))
                identity = digest(encode([17, block["id"], page, revision, key]))
                yield dict(id=identity, block=block["id"], page=page, field=key, kind=kind,
                           question=f"What number completes this passage from {details['page_title']}? {context}",
                           values=[left, right], timestamps=[before["effective_at"], after["effective_at"]])


def curated_pool(public, rows):
    records = snapshots(public)
    for row in rows:
        page = row["page"]
        before, after = (records[page, revision] for revision in row["revisions"])
        require(before["effective_at"] < after["effective_at"] and row["question"].strip(), "invalid curated chronology or question")
        block, = [item for item in public["trace_blocks"] if any(record["source_id"] == page for record in item["records"])]
        spans = []
        for record, quote in zip((before, after), row["quotes"], strict=True):
            at = record["text"].find(quote)
            require(quote and at >= 0 and record["text"].find(quote, at + 1) < 0, "curated candidate quote must occur exactly once")
            spans.append(citation(record, at, at + len(quote)))
        identity = digest(encode([17, page, row["revisions"], row["question"]]))
        kind = "changed" if normalize(spans[0]["text"]) != normalize(spans[1]["text"]) else "unchanged"
        yield dict(id=identity, block=block["id"], page=page, field=identity, kind=kind, question=row["question"],
                   values=spans, timestamps=[before["effective_at"], after["effective_at"]])


def build(capture, out, limit, curated=(), *, complete_lineages=False):
    require(type(limit) is int and limit > 0, "packet limit must be positive")
    public, attribution, receipt = checked_capture(capture)
    counts = Counter()
    seen, questions, drafts = set(), {}, {}
    candidates = list(curated_pool(public, curated)) + sorted(candidate_pool(public, attribution), key=lambda item: item["id"])
    for row in candidates:
        slot = row["block"], row["kind"]
        group = row["page"], row["field"], row["kind"]
        if group in seen or counts[slot] >= limit:
            continue
        counts[slot] += 1
        seen.add(group)
        id = row["id"]
        questions[id] = dict(question=row["question"],
                             page=row["page"], block=row["block"], revisions={
                                 span["revision"]: dict(timestamp=at, source_sha256=span["sha256"],
                                                        context_start=max(0, span["start"] - 120), context_end=span["end"] + 120)
                                 for span, at in zip(row["values"], row["timestamps"], strict=True)})
        drafts[id] = dict(stratum=row["kind"], answers=row["values"])
    require(questions, "no reviewable candidate questions found")
    if complete_lineages:
        by_page = defaultdict(list)
        for (page, _), record in snapshots(public).items():
            by_page[page].append(record)
        for question in questions.values():
            for record in by_page[question["page"]]:
                question["revisions"].setdefault(record["revision"], dict(timestamp=record["effective_at"],
                    source_sha256=record["sha256"], context_start=0, context_end=min(len(record["text"]), 1200)))
    out.mkdir(parents=True, exist_ok=True)
    packet = dict(schema=1, capture_sha256=receipt["public-template.json"], questions=questions)
    packet_path = out / "packet.json"
    atomic_json(packet_path, packet)
    atomic_json(out / "proposals.local.json", drafts)
    form = dict(schema=1, packet_sha256=file_hash(packet_path), reviewer=None, reviewed_utc=None, decisions={
        id: {revision: {"status": None, "aliases": [], "support_sets": []} for revision in item["revisions"]}
        for id, item in questions.items()})
    atomic_json(out / "review-form.json", form)
    census = dict(packet_sha256=form["packet_sha256"], proposed=len(questions),
                  revision_rows=sum(len(item["revisions"]) for item in questions.values()), bot_labeled=0, independent_reviews=0,
                  observed_edits=receipt["observed_edits"], retained_edits=receipt["retained_edits"],
                  blocks={block["id"]: {"pages": len(block["records"]), "retained_edits": len(block["events"]),
                                        "changed": counts[block["id"], "changed"], "unchanged": counts[block["id"], "unchanged"]}
                          for block in public["trace_blocks"]})
    atomic_json(out / "census.json", census)
    return census


def snapshots(public):
    return {(record["source_id"], record["revision"]): record for block in public["trace_blocks"]
            for record in [*block["records"], *(event["record"] for event in block["events"])]}


def checked_packet(capture, packet):
    public, _, receipt = checked_capture(capture)
    require(packet["schema"] == 1 and packet["capture_sha256"] == receipt["public-template.json"], "packet capture differs")
    return snapshots(public)


def validate_reviews(packet_path, records, reviews, *, retain_consensus=False):
    packet = read_json(packet_path.read_bytes())
    packet_sha = file_hash(packet_path)
    reviewers = set()
    received = defaultdict(list)
    for review in reviews:
        reviewer = review["reviewer"]
        require(review["schema"] == 1 and review["packet_sha256"] == packet_sha and isinstance(reviewer, str)
                and reviewer.strip() and normalize(reviewer) not in reviewers and review["reviewed_utc"], "review identity or packet differs")
        reviewers.add(normalize(reviewer))
        for id, decisions in review["decisions"].items():
            question = packet["questions"][id]
            require(decisions.keys() <= question["revisions"].keys(), "unknown revision in review")
            for revision, row in decisions.items():
                evidence = records[question["page"], revision]
                require(evidence["sha256"] == question["revisions"][revision]["source_sha256"], "review snapshot bytes differ")
                if row["status"] is None:
                    require(not row["aliases"] and not row["support_sets"], "unsigned review row carries answers")
                    continue
                require(row["status"] in {"accept", "reject"}, "unknown review judgment")
                aliases, supports = row["aliases"], row["support_sets"]
                if row["status"] == "accept":
                    require(isinstance(aliases, list) and aliases and all(isinstance(x, str) and x.strip() for x in aliases)
                            and isinstance(supports, list) and supports and all(isinstance(s, list) and s and all(
                                valid_citation(span, {(question["page"], revision): evidence}) for span in s) for s in supports),
                            "invalid or wrong-revision review support")
                else:
                    require(not aliases and not supports, "rejected review row carries answers")
                received[id, revision].append((reviewer, row))
    counts = Counter()
    pending = []
    accepted = defaultdict(dict)
    for id, item in packet["questions"].items():
        for revision in item["revisions"]:
            decisions = received[id, revision]
            rows = [row for _, row in decisions]
            if len(rows) < 2:
                status = "needs_second_review" if rows else "needs_reviews"
            elif all(row == rows[0] for row in rows):
                status = "consensus_" + rows[0]["status"]
            else:
                status = "disagreement"
            counts[status] += 1
            if status == "consensus_accept" and retain_consensus:
                accepted[id][revision] = (rows[0], sorted(reviewer for reviewer, _ in decisions))
            if status in {"needs_reviews", "needs_second_review", "disagreement"}:
                pending.append(dict(candidate=id, revision=revision, status=status))
    result = dict(packet_sha256=packet_sha, reviewers=len(reviewers), revision_rows=dict(counts), pending=pending)
    if retain_consensus:
        result["accepted"] = dict(accepted)
    return result


def approved_inputs(capture, packet_path, reviews, schedule, registration):
    """Validate signed-off inputs locally, with two common reviewers on every snapshot."""
    from .natural import natural_grid

    public, _, receipt = checked_capture(capture)
    packet = read_json(packet_path.read_bytes())
    records = checked_packet(capture, packet)
    adjudication = validate_reviews(packet_path, records, reviews, retain_consensus=True)
    require(schedule["schema"] == 1 and schedule["packet_sha256"] == adjudication["packet_sha256"]
            and isinstance(schedule["approved_by"], str) and schedule["approved_by"].strip()
            and schedule["approved_utc"] and isinstance(schedule["demands"], list) and schedule["demands"],
            "an operator-approved schedule bound to this packet is required")
    by_block = {block["id"]: block for block in public["trace_blocks"]}
    truth = {}
    for item in schedule["demands"]:
        case = item["candidate"]
        question = packet["questions"][case]
        page = question["page"]
        approvals = adjudication["accepted"].get(case, {})
        versions = {revision for source, revision in records if source == page}
        require(versions and approvals.keys() == versions, "independent consensus must cover the whole reference history")
        common = set.intersection(*(set(reviewers) for _, reviewers in approvals.values()))
        require(len(common) >= 2 and case not in truth, "complete common independent reviewers or unique demands are missing")
        by_block[question["block"]]["demands"].append(dict(id=case, group=page, question=question["question"], arrival=item["arrival_ns"]))
        truth[case] = dict(reference_source=page, by_revision={revision: {"aliases": row["aliases"], "support_sets": row["support_sets"]}
                    for revision, (row, _) in approvals.items()}, provenance={"annotators": sorted(common),
                    "packet_sha256": adjudication["packet_sha256"], "schedule_sha256": digest(encode(schedule))})
    public_raw, truth_raw = encode(public), encode(truth)
    grid, _ = natural_grid(public, truth, registration, digest(public_raw))
    attribution = (capture / "source-manifest.json").read_bytes()
    require(digest(attribution) == receipt["source-manifest.json"], "B12 source attribution changed")
    return {"development-public.json": public_raw, "development-truth.json": truth_raw,
            "development-attribution.json": attribution}, len(grid)


def replay_settings_sha256(registration):
    from .pilot import SEEDS

    return digest(encode(dict(caps=registration["caps"], seeds=registration.get("seeds", SEEDS),
                              deadline_ns=registration["primary"]["deadline_ns"], fixed=registration["primary"]["fixed"])))


def authorized_inputs(capture, packet_path, review_paths, schedule_path, registration_path, approval_path, expected_sha256):
    from .natural import timestamp

    raw = approval_path.read_bytes()
    require(type(expected_sha256) is str and PIN.fullmatch(expected_sha256) and digest(raw) == expected_sha256,
            "independent natural review approval differs from the trusted digest")
    approval = read_json(raw)
    require(type(approval["schema"]) is int and approval["schema"] == 1 and approval["task"] in REVIEW_PURPOSES
            and isinstance(approval["custodian"], str) and approval["custodian"].strip(), "invalid natural review approval")
    timestamp(approval["approved_utc"])
    paths = {"capture": capture / "receipt.json", "packet": packet_path, "schedule": schedule_path, "registration": registration_path}
    payloads = {key: path.read_bytes() for key, path in paths.items()}
    require(approval["inputs"] == {key: digest(data) for key, data in payloads.items()},
            "natural review approval names different capture, packet, schedule or registration bytes")
    people = [row["person_sha256"] for row in approval["reviewers"].values()]
    require(PIN.fullmatch(approval["task_owner_sha256"]) and len(people) == len(set(people)) >= 2
            and approval["task_owner_sha256"] not in people and all(PIN.fullmatch(pin) for pin in people),
            "natural reviews must identify independent people")
    reviews = {}
    for path in review_paths:
        raw_response = path.read_bytes()
        response = read_json(raw_response)
        reviewer = response["reviewer"]
        timestamp(response["reviewed_utc"])
        require(reviewer not in reviews and digest(raw_response) == approval["reviewers"].get(reviewer, {}).get("response_sha256"),
                "duplicate or unauthenticated natural review")
        reviews[reviewer] = response
    require(reviews.keys() == approval["reviewers"].keys(), "authorized natural review submission is missing")
    registration = read_json(payloads["registration"])
    result, cells = approved_inputs(capture, packet_path, list(reviews.values()), read_json(payloads["schedule"]), registration)
    require(all(file_hash(path) == approval["inputs"][key] for key, path in paths.items()),
            "natural review input bytes changed during import")
    result[REVIEW_MANIFEST] = encode(dict(schema=1, purpose=approval["task"], approvals_sha256=expected_sha256,
        files={name: digest(data) for name, data in result.items()}, planned_cells=cells,
        replay_settings_sha256=replay_settings_sha256(registration)))
    return result, cells


def verify_natural_inputs(data, expected_sha256, *, purpose="natural-development-v1"):
    require(type(expected_sha256) is str and PIN.fullmatch(expected_sha256), "B12 needs an independently verified import manifest digest")
    raw = (data / REVIEW_MANIFEST).read_bytes()
    require(digest(raw) == expected_sha256, "B12 review import manifest differs from the trusted digest")
    manifest = read_json(raw)
    require(type(manifest["schema"]) is int and manifest["schema"] == 1 and manifest["purpose"] == purpose
            and PIN.fullmatch(manifest["approvals_sha256"]) and manifest["files"].keys() == REPLAY_FILES
            and PIN.fullmatch(manifest["replay_settings_sha256"])
            and type(manifest["planned_cells"]) is int and manifest["planned_cells"] > 0,
            "invalid B12 review import manifest")
    require(all(file_hash(data / name) == pin for name, pin in manifest["files"].items()), "B12 imported bytes changed")
    return manifest


def verify_study_natural(public, truth, review_sha256, mode):
    require(mode in {"estimation", "confirmation"}, "invalid B12 protected review purpose")
    require(public.name == "development-public.json" and truth.name == "development-truth.json"
            and public.parent.resolve() == truth.parent.resolve(), "B12 study needs the original reviewed import files")
    return verify_natural_inputs(public.parent, review_sha256, purpose=f"natural-{mode}-v1")


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument("--candidates", type=Path, help="optional local curator proposals with exact before/after quotes")
    parser.add_argument("--complete-lineages", action="store_true", help="include every captured revision on the reference page")
    parser.add_argument("--review", type=Path, action="append")
    parser.add_argument("--schedule", type=Path, help="operator-approved schedule for a separate local import")
    parser.add_argument("--registration", type=Path, help="prospective replay settings used by the real grid validator")
    parser.add_argument("--import-out", type=Path, help="new restricted directory for approved inputs")
    parser.add_argument("--review-approval", type=Path, help="independently approved capture, schedule and review receipts")
    parser.add_argument("--review-approval-sha256", help="trusted SHA-256 of the review approval")
    parser.add_argument("--view", nargs=2, metavar=("CANDIDATE", "REVISION"))
    args = parser.parse_args()
    path = args.out / "packet.json"
    if args.import_out or args.schedule or args.registration or args.review_approval or args.review_approval_sha256:
        if not all((args.import_out, args.schedule, args.registration, args.review, args.review_approval, args.review_approval_sha256)):
            parser.error("approved import needs capture, schedule, registration, independent review forms and trusted approval")
        from tempfile import TemporaryDirectory

        inputs, cells = authorized_inputs(args.capture, path, args.review, args.schedule, args.registration,
                                         args.review_approval, args.review_approval_sha256)
        target = args.import_out.resolve()
        require(not target.exists(), "approved input import needs a new directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".approved-", dir=target.parent) as scratch:
            stage = Path(scratch) / "inputs"
            stage.mkdir()
            for name, raw in inputs.items():
                (stage / name).write_bytes(raw)
            stage.rename(target)
        print(json.dumps(dict(planned_cells=cells, manifest_sha256=digest(inputs[REVIEW_MANIFEST]))))
        return
    if args.review or args.view:
        packet = read_json(path.read_bytes())
        records = checked_packet(args.capture, packet)
        if args.view:
            id, revision = args.view
            question = packet["questions"][id]
            context = question["revisions"][revision]
            record = records[question["page"], revision]
            require(record["sha256"] == context["source_sha256"], "candidate snapshot differs")
            print(question["question"], context["timestamp"], f"codepoint offset {context['context_start']}")
            print(record["text"][context["context_start"]:context["context_end"]])
            return
        receipt = validate_reviews(path, records, [read_json(review.read_bytes()) for review in args.review])
        atomic_json(args.out / "review-census.json", receipt)
    else:
        curated = read_json(args.candidates.read_bytes()) if args.candidates else []
        receipt = build(args.capture, args.out, args.limit, curated, complete_lineages=args.complete_lineages)
    print(json.dumps({k: v for k, v in receipt.items() if k != "pending"}, indent=2))


if __name__ == "__main__":
    main()
