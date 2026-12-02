"""Versioned public records and reproducible WikiFactDiff split preparation."""
from collections import Counter, defaultdict
from datetime import date, datetime
import hashlib
from pathlib import Path
import re
import unicodedata
from uuid import uuid4

from ..wire import digest, encode, read_json, require

WIKI_CONFIG = "20210104-20230227_legacy"
EFFECTIVE_DATES = ("2021-01-04", "2023-02-27")
COUNTS = {"development": 128, "calibration": 512, "final": 1024}
SALT = "prima-act-wikifactdiff-v1"
COHORTS = {"release_fresh", "prefix_risk", "exact_diagnostics", "temporal_confirm", "prima_act"}


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    with Path(path).open("xb") as stream:
        stream.write(encode(value))


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def source(source_id, revision, text, effective_at):
    record = dict(source_id=source_id, revision=revision, text=text, effective_at=effective_at,
                  sha256=digest(text.encode("utf-8")))
    validate_source(record)
    return record


def validate_source(record):
    require(isinstance(record, dict) and set(record) == {"source_id", "revision", "effective_at", "text", "sha256"}
            and all(isinstance(value, str) and (value or key == "text") for key, value in record.items()),
            "invalid public source record")
    at = record["effective_at"]
    if at.endswith("Z"):
        canonical = datetime.fromisoformat(at).isoformat(timespec="seconds").replace("+00:00", "Z")
    else:
        canonical = date.fromisoformat(at).isoformat()
    require(canonical == at, "invalid effective date")
    require(digest(record["text"].encode("utf-8")) == record["sha256"], "source bytes differ from recorded SHA-256")


def citation(record, start=0, end=None):
    text = record["text"]
    if end is None:
        end = len(text)
    require(type(start) is int and type(end) is int and 0 <= start < end <= len(text), "invalid source offsets")
    return dict(source_id=record["source_id"], revision=record["revision"], sha256=record["sha256"],
                start=start, end=end, text=text[start:end])


def valid_citation(span, records):
    if not isinstance(span, dict) or set(span) != {"source_id", "revision", "sha256", "start", "end", "text"}:
        return False
    try:
        record = records[span["source_id"], span["revision"]]
        return citation(record, span["start"], span["end"]) == span
    except (KeyError, TypeError, ValueError):
        return False


def wiki_record(row):
    objects = row.get("objects") if isinstance(row, dict) else None
    if not isinstance(objects, list) or any(not isinstance(obj, dict) or not isinstance(obj.get("decision"), str)
                                             for obj in objects):
        return "malformed_objects", None
    decisions = {obj["decision"] for obj in objects}
    if row.get("is_replace") is not True:
        if decisions == {"new"}:
            return "addition", None
        if decisions == {"obsolete"}:
            return "deletion", None
        return "unchanged_or_mixed", None
    if row.get("relation_is_temp_func") is not True:
        return "nonfunctional_replacement", None
    subject, relation = row.get("subject"), row.get("relation")
    for entry, pattern in ((subject, r"Q[1-9][0-9]*"), (relation, r"P[1-9][0-9]*")):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not re.fullmatch(pattern, entry["id"]):
            return "malformed_entity_or_relation", None
    if len(objects) != 2 or decisions != {"obsolete", "new"}:
        return "ambiguous_replacement", None
    if any(not isinstance(entry.get("label"), str) or not entry["label"].strip()
           for entry in (subject, relation, *objects)):
        return "missing_label", None
    before, after = sorted(objects, key=lambda obj: obj["decision"] != "obsolete")
    if normalize(before["label"]) == normalize(after["label"]) or (before.get("id") and before["id"] == after.get("id")):
        return "colliding_replacement", None
    key = f"{subject['id']}/{relation['id']}"
    title = subject["label"]
    question = f"What is the {relation['label']} of {title}?"
    prompts = row.get("generalization_prompts", [])
    if not isinstance(prompts, list) or any(not isinstance(prompt, str) for prompt in prompts):
        return "malformed_paraphrases", None
    if isinstance(row.get("update_prompt"), str):
        prompts = [*prompts, row["update_prompt"]]
    texts = [normalize(text) for text in [question, *prompts] if text.strip()]
    records = [source(key, str(i), f"{title} | {relation['label']} | {obj['label']}", at)
               for i, (at, obj) in enumerate(zip(EFFECTIVE_DATES, (before, after), strict=True), 1)]
    return "eligible", dict(id=key, subject=subject["id"], title=title, relation=relation["id"], question=question,
                            paraphrases=sorted(set(texts)), records=records, answers=[before["label"], after["label"]])


def connected_groups(identities, links):
    parent = {key: key for key in identities}
    require(len(parent) == len(identities), "duplicate linkage identity")

    def root(key):
        while key != parent[key]:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    previous = {}
    for key, terms in links:
        for term in terms:
            a, b = root(key), root(previous.setdefault(term, key))
            parent[max(a, b)] = min(a, b)
    return {key: root(key) for key in identities}


def stratified_groups(group_strata, counts=COUNTS, salt=SALT):
    queues = defaultdict(list)
    for group, stratum in group_strata.items():
        queues[stratum].append(group)
    sizes = {stratum: len(groups) for stratum, groups in queues.items()}
    for groups in queues.values():
        groups.sort(key=lambda group: digest(encode([salt, group])), reverse=True)
    assigned, used = {}, Counter()
    for split, size in counts.items():
        for _ in range(min(size, len(group_strata) - len(assigned))):
            step = len(assigned) + 1
            stratum = max((key for key in queues if queues[key]),
                          key=lambda key: (step * sizes[key] - used[key] * len(group_strata), key))
            assigned[queues[stratum].pop()] = split
            used[stratum] += 1
    return assigned


def wiki_rows(raw):
    if Path(raw).suffix == ".parquet":
        from .datasets import parquet_records
        columns = ["subject", "relation", "update_prompt", "generalization_prompts",
                   "relation_is_temp_func", "is_replace", "objects"]
        for row in parquet_records(raw, columns=columns):
            yield encode(row)
    else:
        with Path(raw).open("rb") as stream:
            for line in stream:
                yield line.rstrip(b"\r\n")


def verify_wiki_cache(out, preparation, files):
    census = read_json((out / "census.json").read_bytes())
    require(all(census.get(key) == value for key, value in preparation.items()) and census["hashes"].keys() == files,
            "prepared WikiFactDiff manifest differs from its inputs or file list")
    for name in sorted(files):
        require(file_hash(out / name) == census["hashes"][name], f"prepared WikiFactDiff bytes changed: {name}")
    return census


def prepare_wiki(raw, out, release, cohorts, *, counts=COUNTS, salt=SALT, cache=False):
    require(re.fullmatch(r"[a-f0-9]{40}", release) is not None, "WikiFactDiff release must be a pinned revision")
    require(cohorts.keys() == COHORTS and all(values is None or isinstance(values, list)
                                            and all(isinstance(v, str) for v in values) for values in cohorts.values()),
            "invalid upstream exposure registry")
    cohorts = {name: ({*values, *(normalize(value) for value in values)} if values is not None else None)
               for name, values in cohorts.items()}
    preparation = dict(dataset="Orange/WikiFactDiff", configuration=WIKI_CONFIG, release=release,
                       raw_sha256=file_hash(raw), target=counts, split_order=list(counts), salt=salt,
                       exposure_registry_sha256=digest(encode({name: sorted(values) if values is not None else None
                                                               for name, values in cohorts.items()})),
                       adapter_sha256={name: digest(Path(__file__).with_name(name).read_text(encoding="utf-8").encode())
                                       for name in ("data.py", "datasets.py")})
    splits = (*counts, "replication")
    files = {f"{split}.{kind}.json" for split in splits for kind in ("public", "truth")}
    files.update(("corpus.public.json", "exposure.json"))
    out = Path(out)
    if cache:
        out /= digest(encode(preparation))

    def receipt(census, reused):
        return dict(prepared=str(out.resolve()), counts=census["counts"], census_sha256=file_hash(out / "census.json"),
                    reused=reused)

    if out.exists():
        require(cache, f"prepared output already exists: {out}")
        return receipt(verify_wiki_cache(out, preparation, files), True)

    entries, rows, duplicates = {}, [], set()
    for number, line in enumerate(wiki_rows(raw), 1):
        raw_hash = digest(line)
        try:
            reason, entry = wiki_record(read_json(line))
        except (ValueError, UnicodeError):
            reason, entry = "malformed_json", None
        row = dict(line=number, raw_sha256=raw_hash, status=reason)
        if entry:
            key = entry["id"]
            entry["raw_sha256"] = raw_hash
            row.update(id=key, converted_sha256=digest(encode(entry)))
            if key in entries:
                duplicates.add(key)
            else:
                entries[key] = entry
        rows.append(row)
    for row in rows:
        if row.get("id") in duplicates:
            row["status"] = "duplicate_lineage"
    for key in duplicates:
        del entries[key]
    require(entries, "WikiFactDiff has no eligible replacements")
    groups = connected_groups(list(entries), ((key, ["subject:" + item["subject"],
                               *("paraphrase:" + text for text in item["paraphrases"])]) for key, item in entries.items()))
    members = defaultdict(list)
    exposure = {}
    for key, group in groups.items():
        members[group].append(key)
        item = entries[key]
        lookup = {key, item["subject"], item["raw_sha256"], normalize(item["title"]), *item["paraphrases"],
                  *(record["sha256"] for record in item["records"])}
        exposure[key] = dict(group=group, replication=sorted(name for name, registry in cohorts.items()
                                                           if registry is not None and lookup & registry),
                             unknown=sorted(name for name, registry in cohorts.items() if registry is None))
    replication = {group for group, keys in members.items() if any(exposure[key]["replication"] for key in keys)}
    assigned = stratified_groups({group: min(entries[key]["relation"] for key in keys)
                                  for group, keys in members.items() if group not in replication}, counts, salt)
    assigned.update(dict.fromkeys(replication, "replication"))
    payloads = {}
    for split in splits:
        public, gold = [], []
        for key in sorted(entries):
            partition = assigned.get(groups[key])
            exposure[key]["split"] = partition
            if partition != split:
                continue
            item = entries[key]
            before, after = item["records"]
            public.append(dict(id=key, group=groups[key], relation=item["relation"], question=item["question"],
                               initial=before, edit=after))
            gold.append(dict(id=key, time_semantics="latest", provenance=f"Orange/WikiFactDiff@{release}:{key}",
                             labels=[dict(aliases=[answer], support_sets=[[citation(record)]])
                                     for answer, record in zip(item["answers"], item["records"], strict=True)]))
        payloads[f"{split}.public.json"] = dict(units=public)
        payloads[f"{split}.truth.json"] = dict(units=gold)
    payloads["corpus.public.json"] = [entries[key]["records"][0] for key in sorted(entries)]
    payloads["exposure.json"] = exposure
    require(file_hash(raw) == preparation["raw_sha256"], "raw WikiFactDiff data changed during preparation")
    stage = out.with_name(f".{out.name}.{uuid4().hex}.partial")
    stage.mkdir(parents=True)
    try:
        for name, payload in payloads.items():
            write_json(stage / name, payload)
        census = dict(preparation, records=rows, attrition=dict(Counter(row["status"] for row in rows)),
                      raw_record_hashes="canonical projected Parquet fields" if Path(raw).suffix == ".parquet" else "JSONL line bytes",
                      group_sizes=dict(Counter(len(keys) for keys in members.values())), counts=dict(Counter(assigned.values())),
                      hashes={name: file_hash(stage / name) for name in sorted(files)})
        write_json(stage / "census.json", census)
        try:
            stage.rename(out)
        except OSError:
            if not cache or not out.is_dir():
                raise
            return receipt(verify_wiki_cache(out, preparation, files), True)
    finally:
        if stage.is_dir():
            for name in (*files, "census.json"):
                (stage / name).unlink(missing_ok=True)
            stage.rmdir()
    return receipt(census, False)
