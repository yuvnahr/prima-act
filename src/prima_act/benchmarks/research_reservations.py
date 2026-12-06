"""Prepare outcome-blind reservation candidates for independent approval."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from os import fsync
from pathlib import Path
import re
from uuid import uuid4
from zipfile import ZipFile

from ..wire import digest, encode, read_json, require
from .data import COHORTS, connected_groups, file_hash, normalize
from .datasets import BEIR, checksum, parquet_records, sources
from .quick_plan import SEED
from .quick_process import atomic_json


PANELS = {
    "HotpotQA": ("hotpotqa/dev-distractor.json", 3),
    "VersionQA Software": ("versionqa-software/evaluation.csv", 1),
    "VersionQA Legal": ("versionqa-legal/evaluation.csv", 1),
    "LongMemEval": ("longmemeval/s.json", 3),
}
BEIR_PANELS = {f"BEIR {name}": f"beir/{name}.zip" for name in BEIR}
MUSIQUE_PANEL = "MuSiQue-Full"
WIKI_PANEL = "WikiFactDiff"
WIKI_SOURCE = "wikifactdiff/legacy.parquet"
PANEL_SOURCES = {panel: name for panel, (name, _) in PANELS.items()} | BEIR_PANELS | {MUSIQUE_PANEL: "musique/release.zip"}
PANEL_SOURCES[WIKI_PANEL] = WIKI_SOURCE
LEGAL_NAMES = {
    "data_protection_act_2018": "data protection act 2018",
    "equality_act_2010": "equality act 2010",
    "finance_act_2003": "finance act 2003",
    "income_tax_earnings_pensions_act_2003": "income tax earnings and pensions act 2003",
    "localism_act_2011": "localism act 2011",
}


def words(value):
    return " " + " ".join(re.findall(r"\w+", normalize(value).replace("_", " "))) + " "


def pinned(data, name):
    path = data / name
    _, method, expected, _ = sources()[name]
    require(checksum(path, method) == expected, f"reservation release checksum differs: {name}")
    return path


def version_rows(data, raw, *, legal):
    folder = raw.parent.name
    projects = defaultdict(set)
    for row in parquet_records(pinned(data, f"{folder}/chunks.parquet"), columns=["category", "document"]):
        projects[row["category"]].add(row["document"])
    aliases = defaultdict(set)
    for project, documents in projects.items():
        if legal:
            aliases[words(LEGAL_NAMES[project])].add(project)
        else:
            aliases[words(project)].add(project)
            for name in documents:
                phrase = words(name)
                if len(phrase.split()) >= 2:
                    aliases[phrase].add(project)
    with raw.open(encoding="utf-8-sig", newline="") as stream:
        for index, row in enumerate(csv.DictReader(stream), 1):
            public = {name.casefold(): value for name, value in row.items() if name.casefold() in {"type", "question"}}
            question = public["question"]
            require(isinstance(question, str) and question.strip(), "empty VersionQA question")
            identity = digest(encode([index, public["type"], question]))
            phrase = words(question)
            groups = {"project:" + project for alias, matches in aliases.items() if alias in phrase for project in matches}
            yield identity, groups | {"query:" + normalize(question)}, bool(groups)


def wiki_identities(raw):
    columns = ["subject", "relation", "relation_is_temp_func", "is_replace", "update_prompt", "generalization_prompts"]
    families, occurrences, unresolved = defaultdict(set), Counter(), set()
    for row in parquet_records(raw, columns=columns):
        if row["is_replace"] is not True or row["relation_is_temp_func"] is not True:
            continue
        subject, relation = row["subject"], row["relation"]
        keys = [value.get("id") if isinstance(value, dict) else None for value in (subject, relation)]
        if not all(isinstance(key, str) and re.fullmatch(pattern, key)
                   for key, pattern in zip(keys, (r"Q[1-9][0-9]*", r"P[1-9][0-9]*"))):
            continue
        id = "/".join(keys)
        occurrences[id] += 1
        family = families[id]
        family.add("subject:" + keys[0])
        prompts = row["generalization_prompts"]
        labels = [value.get("label") for value in (subject, relation)]
        if (not isinstance(prompts, list) or not all(isinstance(value, str) for value in prompts)
                or not all(isinstance(value, str) and value.strip() for value in labels)):
            unresolved.add(id)
            continue
        title, relation_label = labels
        prompts = [f"What is the {relation_label} of {title}?", *prompts]
        if isinstance(row["update_prompt"], str):
            prompts.append(row["update_prompt"])
        family.update("paraphrase:" + normalize(prompt) for prompt in prompts if prompt.strip())
    for id, family in families.items():
        yield id, family, occurrences[id] == 1 and id not in unresolved


def identities(data, panel, raw):
    if panel == WIKI_PANEL:
        yield from wiki_identities(raw)
        return
    if panel in BEIR_PANELS:
        name = panel.removeprefix("BEIR ")
        with ZipFile(raw) as archive, archive.open(f"{name}/queries.jsonl") as stream:
            for line in stream:
                row = read_json(line)
                identity, question = row["_id"], normalize(row["text"])
                require(isinstance(identity, str) and identity and question, "incomplete BEIR public identity")
                yield identity, {"query:" + question}, True
        return
    if panel == MUSIQUE_PANEL:
        groups = defaultdict(set)
        splits = defaultdict(Counter)
        with ZipFile(raw) as archive:
            for split in ("train", "dev", "test"):
                with archive.open(f"data/musique_full_v1.0_{split}.jsonl") as stream:
                    for line in stream:
                        row = read_json(line)
                        identity, question = row["id"], normalize(row["question"])
                        require(isinstance(identity, str) and identity and question, "incomplete MuSiQue public identity")
                        groups[identity].add("query:" + question)
                        splits[identity][split] += 1
        for identity, terms in groups.items():
            yield identity, terms, splits[identity] == {"dev": 2}
        return
    if panel.startswith("VersionQA"):
        yield from version_rows(data, raw, legal=panel.endswith("Legal"))
        return
    for row in read_json(raw.read_bytes()):
        question = normalize(row["question"])
        if panel == "HotpotQA":
            identity = row["_id"]
            family = {"page:" + normalize(title) for title, _ in row["context"]}
        else:
            identity = row["question_id"]
            family = {"session:" + id for id in row["haystack_session_ids"]} | {"lineage:" + identity.removesuffix("_abs")}
            sessions = row.get("haystack_sessions", [])
            require(len(sessions) == len(row["haystack_session_ids"]) and sessions,
                    "LongMemEval session ID and content coverage differs")
            for session in sessions:
                require(type(session) is list and session and all(type(turn) is dict and type(turn.get("role")) is str
                        and type(turn.get("content")) is str for turn in session), "invalid LongMemEval session content")
                family.add("content:" + digest(encode([[turn["role"], normalize(turn["content"])] for turn in session])))
        require(isinstance(identity, str) and identity and question and family, f"incomplete {panel} public identities")
        yield identity, family | {"query:" + question}, True


def propose(panel, rows, sample, locked=None):
    ids = [row[0] for row in rows]
    links = [(id, keys) for id, keys, _ in rows]
    roots = connected_groups(ids, links)
    groups = defaultdict(list)
    uncertain = {roots[id] for id, _, confidence in rows if not confidence}
    family_keys = defaultdict(set)
    frequencies = Counter()
    for id, keys in links:
        groups[roots[id]].append(id)
        family_keys[roots[id]].update(keys)
        frequencies.update(key for key in keys if key.startswith("query:"))
    largest = max(map(len, groups.values()), default=0)
    # Limit how much of the identity frame any one candidate can consume.
    oversized = {root for root, members in groups.items() if len(members) > max(10, len(ids) // 5)}
    overlapping = set()
    exact_intersections = {}
    if locked is not None:
        require(set(locked) == {"native_ids", "family_keys"} and all(isinstance(x, str) and x for key in locked for x in locked[key]),
                "locked identity registry must contain native IDs and family keys")
        locked_ids, locked_keys = set(locked["native_ids"]), set(locked["family_keys"])
        for root, members in groups.items():
            shared_ids, shared_keys = locked_ids.intersection(members), locked_keys.intersection(family_keys[root])
            if shared_ids or shared_keys:
                overlapping.add(root)
                exact_intersections[digest(encode([panel, sorted(members)]))] = {
                    "native_ids": sorted(shared_ids), "family_keys": sorted(shared_keys)}
    eligible = {digest(encode([panel, sorted(members)])): sorted(members) for root, members in groups.items()
                if root not in uncertain | oversized | overlapping}
    priority = sorted(eligible, key=lambda key: (digest(encode([SEED, panel, key])), key))
    # Retain a majority of the group frame and the required prospective denominator.
    selected = priority[:min(sample, len(groups) // 3)]
    return {id: eligible[id] for id in selected}, dict(native_ids=len(ids), groups=len(groups), largest_group=largest,
        duplicate_normalized_questions=sum(count - 1 for count in frequencies.values() if count > 1),
        unresolved_native_ids=sum(not confidence for _, _, confidence in rows), unresolved_groups=len(uncertain),
        oversized_groups=len(oversized), requested_groups=sample, candidate_groups=len(selected),
        remaining_groups=len(groups) - len(selected), candidate_native_ids=sum(len(eligible[id]) for id in selected),
        groups_overlapping_locked=len(overlapping) if locked is not None else None,
        exact_locked_intersections=exact_intersections if locked is not None else None)


def build(data, out, locked=None):
    manifest = dict(kind="prima-act-development-reservations", seed=SEED, panels={})
    census = dict(schema=1, purpose="unapproved prospective candidates", panels={})
    for panel, (name, count) in PANELS.items():
        raw = pinned(data, name)
        rows = list(identities(data, panel, raw))
        groups, evidence = propose(panel, rows, count, (locked or {}).get(panel))
        source_pin = file_hash(raw)
        manifest["panels"][panel] = dict(source_sha256=source_pin, groups=groups, excluded_from_future_fresh_claims=False)
        evidence["frame_sha256"] = frame_commitment(panel, source_pin, rows)
        census["panels"][panel] = evidence
    census["proposal_sha256"] = digest(encode(manifest))
    out.mkdir(parents=True, exist_ok=True)
    atomic_json(out / "candidate-reservations.json", manifest)
    atomic_json(out / "reservation-census.json", census)
    return census


def frame_commitment(panel, source_pin, rows):
    frame = [[id, sorted(terms), resolved] for id, terms, resolved in sorted(rows, key=lambda row: row[0])]
    adapter = "wikifactdiff-public-family-v1" if panel == WIKI_PANEL else "transfer-identity-v1"
    return digest(encode(dict(adapter=adapter, panel=panel, source_sha256=source_pin, rows=frame)))


def panel_frame(data, panel):
    require(panel in PANEL_SOURCES, "no pinned native identity adapter for the panel")
    raw = pinned(data, PANEL_SOURCES[panel])
    source_sha = file_hash(raw)
    rows = list(identities(data, panel, raw))
    by_root = connected_groups([row[0] for row in rows], [(row[0], row[1]) for row in rows])
    groups = defaultdict(list)
    for row in rows:
        groups[by_root[row[0]]].append(row)
    universe = {digest(encode([panel, sorted(row[0] for row in family)])): family for family in groups.values()}
    return source_sha, frame_commitment(panel, source_sha, rows), universe


def verify_panel(data, panel, item, *, allow_oversized=False):
    source_sha, frame, universe = panel_frame(data, panel)
    require(item["source_sha256"] == source_sha and type(item["groups"]) is dict and item["groups"],
            "reservation release pin or group coverage differs")
    native_count = sum(len(group) for group in universe.values())
    for key, selection in item["groups"].items():
        family = universe.get(key)
        require(family and all(row[2] for row in family) and type(selection) is list
                and all(type(id) is str for id in selection) and sorted(selection) == sorted(row[0] for row in family),
                "partial or unresolved reservation family")
        require(allow_oversized or len(family) <= max(10, native_count // 5), "oversized reservation family")
    return universe, frame


def require_development_approval(path, expected_sha256, manifest):
    require(path and type(expected_sha256) is str and re.fullmatch(r"[0-9a-f]{64}", expected_sha256),
            "reserved development needs an independently supplied approval digest")
    raw = Path(path).read_bytes()
    require(digest(raw) == expected_sha256, "development approval differs from the independently supplied digest")
    approval = read_json(raw)
    require(type(approval["schema"]) is int and approval["schema"] == 1 and approval["purpose"] == "development_only"
            and approval["status"] in {"authorized_development_reservation", "authorized_exposed_replication"}
            and approval["reservations_sha256"] == digest(encode(manifest))
            and type(approval["frames"]) is dict and approval["frames"].keys() <= manifest["panels"].keys()
            and approval["frames"] and all(type(pin) is str and re.fullmatch(r"[0-9a-f]{64}", pin)
                                            for pin in approval["frames"].values())
            and all(type(approval[key]) is str and approval[key].strip() for key in ("study", "custodian", "approved_utc"))
            and type(approval["allow_oversized"]) is bool
            and (not approval["allow_oversized"] or approval["status"] == "authorized_exposed_replication"),
            "approval does not authorize this development reservation")
    when = datetime.fromisoformat(approval["approved_utc"])
    require(when.utcoffset() == timezone.utc.utcoffset(when), "approval date must have an explicit UTC offset")
    return approval


def record_development_use(directory, approval, approval_sha256, panel, frame_sha256, ids):
    receipt = dict(schema=1, status=approval["status"], purpose="development_only", study=approval["study"],
                   approval_sha256=approval_sha256, panel=panel, frame_sha256=frame_sha256, selected_ids=ids,
                   exposed_utc=datetime.now(timezone.utc).isoformat())
    append_use(directory, receipt)


def record_observed_use(directory, panel, source_sha256, frame_sha256, ids, reason):
    """Record exposure for exclusions without granting approval or freshness."""
    receipt = dict(schema=2, status="observed_development_use", purpose="development_only", panel=panel,
                   source_sha256=source_sha256, frame_sha256=frame_sha256, selected_ids=sorted(ids),
                   reason=reason, exposed_utc=datetime.now(timezone.utc).isoformat())
    check_use_receipt(receipt)
    append_use(directory, receipt)


def record_training_use(directory, data, panel, source_sha256, ids):
    source, frame, families = panel_frame(data, panel)
    require(source == source_sha256 and ids <= {row[0] for family in families.values() for row in family},
            "training offers differ from their pinned identity frame")
    record_observed_use(directory, panel, source, frame, ids, "training_run")


def append_use(directory, receipt):
    require(directory, "development use requires a private journal directory")
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink() and not path.is_junction(), "private development journal cannot be a link")
    entry = path / f"{uuid4().hex}.json"
    pending = entry.with_suffix(".pending")
    stream = pending.open("xb")
    try:
        with stream:
            stream.write(encode(receipt))
            stream.flush()
            fsync(stream.fileno())
        pending.rename(entry)
    finally:
        pending.unlink(missing_ok=True)


def identity_list(values):
    return (type(values) is list and all(type(value) is str and value.strip() for value in values)
            and len(set(values)) == len(values))


def check_use_receipt(record):
    common = {"schema", "status", "purpose", "panel", "frame_sha256", "selected_ids", "exposed_utc"}
    require(type(record["schema"]) is int and record["schema"] in (1, 2)
            and record["purpose"] == "development_only" and record["panel"] in PANEL_SOURCES
            and identity_list(record["selected_ids"]) and record["selected_ids"]
            and datetime.fromisoformat(record["exposed_utc"]).utcoffset() == timezone.utc.utcoffset(None),
            "invalid private use journal receipt")
    if record["schema"] == 1:
        require(record.keys() == common | {"study", "approval_sha256"}
                and record["status"] in {"authorized_development_reservation", "authorized_exposed_replication"}
                and type(record["study"]) is str and record["study"].strip(), "invalid approved use receipt")
        extra_pin = "approval_sha256"
    else:
        require(record.keys() == common | {"reason", "source_sha256"} and record["status"] == "observed_development_use"
                and record["reason"] in {"review_packet", "interactive_inspection", "training_run"},
                "invalid observed use receipt")
        extra_pin = "source_sha256"
    require(all(type(record[field]) is str and re.fullmatch(r"[0-9a-f]{64}", record[field])
                for field in ("frame_sha256", extra_pin)), "invalid use receipt digest")


def verified_journal(journal, panels=None):
    require(journal.is_dir() and not journal.is_symlink() and not journal.is_junction(),
            "protected transfer use journal is unavailable")
    entries, observed = {}, defaultdict(set)
    for entry in sorted(journal.glob("*.json")):
        require(entry.is_file() and not entry.is_symlink(), "invalid private use journal member")
        data_bytes = entry.read_bytes()
        record = read_json(data_bytes)
        check_use_receipt(record)
        if panels is not None and (binding := panels.get(record["panel"])) is not None:
            require(record["frame_sha256"] == binding["frame_sha256"]
                    and (record["schema"] == 1 or record["source_sha256"] == binding["source_sha256"]),
                    "development journal uses a different release or family frame")
        entries[entry.name] = digest(data_bytes)
        observed[record["panel"]].update(record["selected_ids"])
    return entries, observed


def verify_exposure_registry(data, path, expected_sha, journal, *, study, purpose, panel_sources):
    require(path is not None and journal is not None and panel_sources, "protected transfer needs an exposure registry and private use journal")
    raw = path.read_bytes()
    require(digest(raw) == expected_sha, "exposure registry differs from the attested identity frame")
    registry = read_json(raw)
    require(registry.keys() == {"schema", "kind", "study", "purpose", "custodian", "verified_utc", "panels", "journal_sha256"}
            and type(registry["schema"]) is int and registry["schema"] == 1 and registry["kind"] == "prima-act-protected-exposure"
            and registry["study"] == study and registry["purpose"] == purpose and purpose in {"confirmation", "estimation"}
            and isinstance(registry["custodian"], str) and registry["custodian"].strip()
            and datetime.fromisoformat(registry["verified_utc"]).utcoffset() == timezone.utc.utcoffset(None)
            and registry["panels"].keys() == panel_sources.keys(), "exposure registry differs from the authorized study or panel scope")
    entries, observed = verified_journal(journal, registry["panels"])
    journal_sha = digest(encode(entries))
    require(registry["journal_sha256"] == journal_sha, "private use journal changed since independent approval")
    bindings = {}
    for panel, item in registry["panels"].items():
        source_sha, frame, universe = panel_frame(data, panel)
        require(item.keys() == {"source_sha256", "frame_sha256", "locked_ids", "history"}
                and item["source_sha256"] == source_sha and item["frame_sha256"] == frame
                and identity_list(item["locked_ids"]) and item["locked_ids"], "protected release, frame or locked identities differ")
        history = item["history"]
        sources = panel_sources[panel]
        require(identity_list(sources) and sources and history.keys() == set(sources), "protected exposure history is missing a required source")
        require(panel != WIKI_PANEL or set(sources) == COHORTS, "protected WikiFactDiff history must cover all five sister-project sources")
        exposed_ids, exposed_terms = observed[panel].copy(), set()
        for row in history.values():
            require(row.keys() == {"native_ids", "family_keys", "evidence_sha256"}
                    and identity_list(row["native_ids"]) and identity_list(row["family_keys"])
                    and re.fullmatch(r"[0-9a-f]{64}", row["evidence_sha256"]), "protected exposure history is unresolved")
            exposed_ids.update(row["native_ids"])
            exposed_terms.update(row["family_keys"])
        locked, eligible, excluded = set(item["locked_ids"]), {}, set()
        for key, family in universe.items():
            ids = {id for id, _, _ in family}
            if ids & exposed_ids or any(terms & exposed_terms for _, terms, _ in family):
                excluded.update(ids)
            elif all(resolved for _, _, resolved in family):
                eligible.update(dict.fromkeys(ids, key))
        require(locked <= eligible.keys(), "protected roster includes unknown, unresolved or previously exposed families")
        locked_families = {eligible[key] for key in locked}
        require(all(id in locked for family in locked_families for id, _, _ in universe[family]),
                "protected roster selects a partial family")
        bindings[panel] = dict(source_sha256=source_sha, frame_sha256=frame, excluded_ids=sorted(excluded), locked_ids=sorted(locked),
                               locked_groups={key: eligible[key] for key in sorted(locked)})
    return dict(schema=3, registry_sha256=expected_sha, journal_sha256=journal_sha, panels=bindings)


def freeze_exclusions(data, manifest, locks):
    """Bind complete candidate families against the operator's frozen transfer identities."""
    require(manifest["kind"] == "prima-act-development-reservations" and manifest["seed"] == SEED
            and manifest["panels"] and manifest["panels"].keys() <= PANELS.keys()
            and manifest["panels"].keys() <= locks.keys(), "reservation manifests or frozen identity scope differ")
    result = {}
    for panel, item in manifest["panels"].items():
        universe, frame = verify_panel(data, panel, item)
        foreign = locks[panel]
        require(foreign.keys() == {"native_ids", "family_keys"} and all(isinstance(foreign[key], list) and
                all(isinstance(value, str) and value for value in foreign[key]) for key in foreign), "invalid locked transfer identities")
        locked_ids, locked_terms = set(foreign["native_ids"]), set(foreign["family_keys"])
        allowed = []
        for key, selection in item["groups"].items():
            require(not locked_ids.intersection(selection) and not locked_terms.intersection(
                        term for _, terms, _ in universe[key] for term in terms), "reservation intersects the frozen transfer campaign")
            allowed.extend(selection)
        result[panel] = dict(source_sha256=item["source_sha256"], frame_sha256=frame,
                             excluded_ids=sorted(allowed), locked_ids=sorted(locked_ids))
    return dict(schema=2, reservations_sha256=digest(encode(manifest)), locks_sha256=digest(encode(locks)), panels=result)


def campaign_exclusions(registration, panel, raw):
    scope = registration.get("transfer_development")
    if scope is None or panel not in scope["panels"]:
        return set()
    require(type(scope["schema"]) is int and scope["schema"] in (1, 2, 3), "unsupported transfer reservation scope")
    binding = scope["panels"][panel]
    excluded, locked = set(binding["excluded_ids"]), set(binding["locked_ids"])
    require(binding["source_sha256"] == file_hash(raw) and (excluded or scope["schema"] == 3) and not (excluded & locked),
            "invalid or overlapping campaign transfer exclusions")
    return excluded


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--use-journal", type=Path, help="verify a private use journal and print its commitment")
    parser.add_argument("--frame", choices=sorted(PANEL_SOURCES), help="print a pinned public identity frame commitment")
    parser.add_argument("--locked-identities", type=Path)
    parser.add_argument("--record-inspection", choices=sorted(PANELS))
    parser.add_argument("--reservations", type=Path)
    parser.add_argument("--group", action="append")
    args = parser.parse_args()
    if args.record_inspection:
        if args.out or args.frame or args.locked_identities or not (args.use_journal and args.reservations and args.group):
            parser.error("recording inspection requires --use-journal, --reservations and the inspected --group IDs")
        panel = args.record_inspection
        manifest = read_json(args.reservations.read_bytes())
        require(manifest["kind"] == "prima-act-development-reservations" and manifest["seed"] == SEED,
                "invalid reservation envelope for inspection")
        item = manifest["panels"][panel]
        _, frame = verify_panel(args.data, panel, item)
        require(identity_list(args.group) and set(args.group) <= item["groups"].keys(), "unknown or repeated inspection group")
        ids = [id for group in args.group for id in item["groups"][group]]
        record_observed_use(args.use_journal, panel, item["source_sha256"], frame, ids, "interactive_inspection")
        print(json.dumps(dict(panel=panel, recorded_groups=len(args.group), recorded_native_ids=len(ids))))
        return
    if args.reservations or args.group:
        parser.error("--reservations and --group require --record-inspection")
    if args.frame:
        if args.out or args.locked_identities or args.use_journal:
            parser.error("--frame takes only --data")
        source_sha, frame, families = panel_frame(args.data, args.frame)
        unresolved = sum(any(not resolved for _, _, resolved in members) for members in families.values())
        print(json.dumps(dict(panel=args.frame, source_sha256=source_sha, frame_sha256=frame, families=len(families),
                              native_ids=sum(map(len, families.values())), unresolved_families=unresolved)))
        return
    if args.use_journal:
        if args.out or args.locked_identities:
            parser.error("use-journal verification takes no reservation output or lock file")
        entries, _ = verified_journal(args.use_journal)
        print(json.dumps(dict(journal_sha256=digest(encode(entries)), entries=len(entries))))
        return
    if args.out is None:
        parser.error("reservation preparation needs --out")
    locked = read_json(args.locked_identities.read_bytes()) if args.locked_identities else None
    result = build(args.data, args.out, locked)
    print(json.dumps({name: {k: v for k, v in row.items() if k != "exact_locked_intersections"}
                      for name, row in result["panels"].items()}, indent=2))


if __name__ == "__main__":
    main()
