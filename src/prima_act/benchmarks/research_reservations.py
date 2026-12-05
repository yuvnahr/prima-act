"""Prepare outcome-blind reservation candidates for independent approval."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .data import connected_groups, file_hash, normalize
from .datasets import checksum, parquet_records, sources
from .quick_plan import SEED
from .quick_process import atomic_json


PANELS = {
    "HotpotQA": ("hotpotqa/dev-distractor.json", 3),
    "VersionQA Software": ("versionqa-software/evaluation.csv", 1),
    "VersionQA Legal": ("versionqa-legal/evaluation.csv", 1),
    "LongMemEval": ("longmemeval/s.json", 3),
}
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


def identities(data, panel, raw):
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
    return digest(encode(dict(adapter="transfer-identity-v1", panel=panel, source_sha256=source_pin, rows=frame)))


def verify_panel(data, panel, item, *, allow_oversized=False):
    require(panel in PANELS, "no pinned native identity adapter for the reserved panel")
    raw = pinned(data, PANELS[panel][0])
    require(item["source_sha256"] == file_hash(raw) and type(item["groups"]) is dict and item["groups"],
            "reservation release pin or group coverage differs")
    rows = list(identities(data, panel, raw))
    by_root = connected_groups([row[0] for row in rows], [(row[0], row[1]) for row in rows])
    groups = defaultdict(list)
    for row in rows:
        groups[by_root[row[0]]].append(row)
    universe = {digest(encode([panel, sorted(row[0] for row in family)])): family for family in groups.values()}
    for key, selection in item["groups"].items():
        family = universe.get(key)
        require(family and all(row[2] for row in family) and type(selection) is list
                and all(type(id) is str for id in selection) and sorted(selection) == sorted(row[0] for row in family),
                "partial or unresolved reservation family")
        require(allow_oversized or len(family) <= max(10, len(rows) // 5), "oversized reservation family")
    return universe, frame_commitment(panel, item["source_sha256"], rows)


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
    require(directory, "reserved development requires a private use journal directory")
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    receipt = dict(schema=1, status=approval["status"], purpose="development_only", study=approval["study"],
                   approval_sha256=approval_sha256, panel=panel, frame_sha256=frame_sha256, selected_ids=ids,
                   exposed_utc=datetime.now(timezone.utc).isoformat())
    with (path / f"{uuid4().hex}.json").open("xb") as stream:
        stream.write(encode(receipt))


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
    require(type(scope["schema"]) is int and scope["schema"] in (1, 2), "unsupported transfer reservation scope")
    binding = scope["panels"][panel]
    excluded, locked = set(binding["excluded_ids"]), set(binding["locked_ids"])
    require(binding["source_sha256"] == file_hash(raw) and excluded and not (excluded & locked),
            "invalid or overlapping campaign transfer exclusions")
    return excluded


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--locked-identities", type=Path)
    args = parser.parse_args()
    locked = read_json(args.locked_identities.read_bytes()) if args.locked_identities else None
    result = build(args.data, args.out, locked)
    print(json.dumps({name: {k: v for k, v in row.items() if k != "exact_locked_intersections"}
                      for name, row in result["panels"].items()}, indent=2))


if __name__ == "__main__":
    main()
