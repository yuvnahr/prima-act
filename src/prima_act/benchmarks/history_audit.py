"""Steward-only discovery of positive WikiFactDiff matches. Never certify a negative."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
from io import BytesIO
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile

from ..wire import digest, encode, read_json, require
from .data import COHORTS
from .input_store import pin, private, save, sha
from .research_reservations import WIKI_PANEL, identity_list, panel_frame, verified_journal

SOURCES = {"release_fresh": "release_fresh", "prefix_risk": "PrefixRisk",
           "exact_diagnostics": "01_exact_diagnostics", "temporal_confirm": "TemporalConfirm"}
NATIVE = re.compile(rb"Q[1-9][0-9]{0,20}(?:/P[1-9][0-9]{0,20})?(?![0-9])")
LIMIT = 64 << 20


def scan(stream, stats, known):
    # Scan bounded chunks, retaining overlap for split identifiers.
    tail = b""
    hits = set()
    total = 0
    while chunk := stream.read(1 << 20):
        total += len(chunk)
        if total > 4 << 30:
            stats["truncated"] += 1
            break
        data = tail + chunk
        if b"Q" in data:
            hits.update(x.decode("ascii") for x in NATIVE.findall(data.replace(b"\\/", b"/"))
                        if x.decode("ascii") in known)
        tail = data[-128:]
    stats["scanned"] += 1
    return hits & known


def tree(repo, revision, subtree, known):
    require(re.fullmatch("[a-f0-9]{40}", revision), "pin the full Git revision")
    rows = subprocess.check_output(["git", "ls-tree", "-rz", revision, "--", subtree], cwd=repo)
    objects = sorted({row.split(b"\t", 1)[0].split()[2] for row in rows.split(b"\0") if b" blob " in row})
    require(objects, "missing history project")
    stats, matches = Counter(), {}
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=repo, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as git:
        for oid in objects:
            git.stdin.write(oid + b"\n")
            git.stdin.flush()
            actual, kind, length = git.stdout.readline().split()
            require(actual == oid and kind == b"blob", "missing history blob")
            size = int(length)
            if size > LIMIT:
                stats["skipped_large"] += 1
                while size:
                    chunk = git.stdout.read(min(size, 1 << 20))
                    require(chunk, "truncated Git history")
                    size -= len(chunk)
            else:
                data = git.stdout.read(size)
                require(len(data) == size, "truncated Git history")
                stream = BytesIO(data)
                if data.startswith(b"\x1f\x8b"):
                    stream = gzip.GzipFile(fileobj=stream)
                    stats["gzip"] += 1
                found = scan(stream, stats, known)
                if found:
                    matches[oid.decode()] = sorted(found)
            require(git.stdout.read(1) == b"\n", "invalid Git framing")
        git.stdin.close()
        require(git.wait() == 0, "Git scan failed")
    return dict(revision=revision, subtree=subtree, blobs=len(objects), counts=dict(stats), matches=matches)


def collect(data, evidence, projects, out):
    source, frame, universe = panel_frame(data, WIKI_PANEL)
    ids = {i for rows in universe.values() for i, _, _ in rows}
    known = ids | {i.split("/")[0] for i in ids}
    sources = {}
    for name, subtree in SOURCES.items():
        project = projects[name]
        sources[name] = tree(Path(project["repo"]), project["revision"], subtree, known)
        print(name, sources[name]["counts"], flush=True)
    journal = evidence / "runs/final-review-journal-actual-20261206/development-use"
    receipts, selected = verified_journal(journal)
    paths = [evidence / "runs/bc-real-nine/public.json", evidence / "bootstrap-inputs/prepared/development.public.json",
             evidence / "runs/research-private-archive/run2-raw.zip"]
    base, = (evidence / "runs/final replay kit eef231b offline").glob("*/raw.zip")
    paths.extend([base, base.parent / "development/comparison/development.public.json"])
    project = projects["prima_act"]
    tracked = tree(Path(project["repo"]), project["revision"], ".", known)
    matches, hashes, stats = {}, {}, Counter()
    for path in paths:
        name = path.relative_to(evidence).as_posix()
        hashes[name] = sha(path)
        found = set()
        if path.suffix == ".zip":
            with ZipFile(path) as archive:
                for item in archive.infolist():
                    if Path(item.filename).suffix in {".json", ".jsonl", ".csv", ".tsv", ".txt", ".log"}:
                        with archive.open(item) as stream:
                            found.update(scan(stream, stats, known))
        else:
            with path.open("rb") as stream:
                found.update(scan(stream, stats, known))
        matches[name] = sorted(found)
    sources["prima_act"] = dict(hashes=hashes, counts=dict(stats), tracked=tracked,
                                matches=matches | tracked["matches"])
    for name, item in sources.items():
        tokens = set().union(*item["matches"].values())
        positive = tokens & ids
        subjects = tokens - ids
        families = {key for key, rows in universe.items()
                    if any(i in positive or i.split("/")[0] in subjects for i, _, _ in rows)}
        flagged = {i for key in families for i, _, _ in universe[key]}
        item.update(positive_ids=sorted(positive), subject_candidates=sorted(subjects),
                    review_ids=sorted(flagged), coverage="UNKNOWN")
        print(name, "matching IDs", len(positive), "including linked families", len(flagged))
    report = dict(schema=1, status="REVIEW ONLY", source_sha256=source, frame_sha256=frame,
                  journal_sha256=digest(encode(receipts)), observed={k: len(v) for k, v in selected.items()},
                  histories=sources)
    return save(private(out), report)


def bind(report, decision, universe):
    """Expand reviewed exclusions conservatively. Never issue a study or scoring grant."""
    require(decision["audit_sha256"] == digest(encode(report)) and decision["histories"].keys() == COHORTS
            and report["histories"].keys() == COHORTS, "wrong evidence or incomplete history scope")
    registry, history = {}, {}
    known = {i for rows in universe.values() for i, _, _ in rows}
    for name, row in decision["histories"].items():
        require(row["custodian_verified_complete"] is True and identity_list(row["additional_native_ids"])
                and all(isinstance(row[k], str) and row[k].strip() for k in ("custodian", "coverage_reference")),
                "unresolved history, including any claimed empty history")
        instant = datetime.fromisoformat(row["verified_utc"])
        require(instant.utcoffset() == timezone.utc.utcoffset(None) and instant <= datetime.now(timezone.utc),
                "need actual UTC verification time")
        used = set(report["histories"][name]["review_ids"]) | set(row["additional_native_ids"])
        require(used <= known, "unmapped native history identity")
        registry[name] = sorted(i for rows in universe.values() if any(i in used for i, _, _ in rows)
                                for i, _, _ in rows)
        history[name] = dict(native_ids=registry[name], family_keys=[],
                             evidence_sha256=digest(encode(dict(audit=decision["audit_sha256"], source=name, record=row))))
    return registry, history


def review(config, approval, expected):
    report = read_json(private(config["out"]).read_bytes())
    root = private(Path(config["out"]).parent / "review")
    if not approval:
        histories = {name: dict(custodian=None, custodian_verified_complete=None, coverage_reference=None,
                                verified_utc=None, additional_native_ids=None) for name in sorted(COHORTS)}
        save(root / "coverage-request.json", dict(audit_sha256=digest(encode(report)), histories=histories))
        print("Coverage pending for all five sources. No exposure registry issued.")
        return
    raw = private(approval).read_bytes()
    require(digest(raw) == pin(expected), "coverage decision differs from independently retained digest")
    source, frame, universe = panel_frame(Path(config["data"]), WIKI_PANEL)
    require((source, frame) == (report["source_sha256"], report["frame_sha256"]), "public identity frame changed")
    journal = Path(config["evidence"]) / "runs/final-review-journal-actual-20261206/development-use"
    require(digest(encode(verified_journal(journal)[0])) == report["journal_sha256"], "use journal changed")
    decision = read_json(raw)
    registry, history = bind(report, decision, universe)
    for name, record in decision["histories"].items():
        save(root / (name + ".json"), dict(audit=decision["audit_sha256"], source=name, record=record))
    save(root / "wiki-history.json", history)
    print("Reviewed Wiki registry SHA-256", sha(save(root / "exposure.json", registry)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--request", action="store_true")
    modes.add_argument("--bind", nargs=2, metavar=("DECISION", "SHA256"))
    args = parser.parse_args()
    cfg = read_json(private(args.config).read_bytes())
    if args.request or args.bind:
        review(cfg, *(args.bind or (None, None)))
    else:
        collect(Path(cfg["data"]), Path(cfg["evidence"]), cfg["projects"], cfg["out"])
