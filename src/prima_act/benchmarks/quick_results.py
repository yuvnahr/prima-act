"""Export compact development evidence and publish only on explicit request."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZIP_DEFLATED, ZipFile

from ..wire import digest, encode, require
from .git_attribution import audit_commit, coauthors, commit_message

RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
PIN = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,99}")
STAGE_STATES = {"running", "complete/audited", "blocked", "omitted", "failed", "partial", "unverified"}
FILES = {"run.json", "offers.json", "pairs.json", "tables.json", "report.md", "raw-inventory.json"}
LIMIT = 24 * 1024**2
COUNTERS = {"pairs", "certificate_pairs", "reader_calls", "output_tokens", "work", "applications", "primitives",
            "verifications", "bytes", "reader_cuda_stream_ns", "dense", "lexical_index", "lexical_tail", "rerank",
            "packing", "reader", "verification", "reuse_reader_binding", "reuse_reader_lookup",
            "reuse_retrieval_inputs", "reuse_rerank", "reuse_reader_tokenize"}
RESULTS = ("success", "validated_success", "application_success", "published", "certified", "ambiguous",
           "harmful", "originally_wrong", "timely", "fresh", "correct", "complete", "legacy_success",
           "attempt_count", "queue_ns", "terminal_ns", "service_ns", "deadline")


def load(path, default=None):
    if not path.is_file():
        return default
    require(path.stat().st_size <= LIMIT, f"oversize evidence member {path.name}")
    return json.loads(path.read_bytes())


def hashed(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def name(value, default="unavailable"):
    return value if isinstance(value, str) and NAME.fullmatch(value) else default


def pin(value):
    return value if isinstance(value, str) and PIN.fullmatch(value) else None


def number(value):
    return value if type(value) in (int, float) and 0 <= value < 2**64 else None


def counters(value):
    return {key: val for key, val in value.items() if key in COUNTERS and type(val) is int and val >= 0}


def git(root, *args, check=True, env=None):
    return subprocess.run(["git", *args], cwd=root, check=check, capture_output=True, text=True,
                          encoding="utf-8", env=env)


def stages(matrix):
    for row in matrix:
        status = row.get("status")
        require(status in STAGE_STATES, "unknown quick stage status")
        reason = str(row.get("reason", ""))
        portable = re.fullmatch(r"[a-zA-Z0-9 ().,/_-]{1,160}", reason) and not re.search(r"(?:^|[\s(])/", reason)
        yield dict(id=name(row["id"]), card=name(row["card"]), status=status, coverage=name(row.get("coverage")),
                   planned=number(row.get("planned")), forecast_seconds=number(row.get("forecast_seconds")),
                   elapsed_seconds=number(row.get("elapsed_seconds")), exit_code=number(row.get("exit_code")),
                   receipt_sha256=pin(row.get("sha256")), reason_sha256=digest(reason.encode()) if reason else None,
                   reason=reason if portable else status)


def compact_score(row):
    return ({key: row[key] for key in RESULTS if key in row and
             (type(row[key]) is bool or number(row[key]) is not None or row[key] is None)}
            | dict(outcome=name(row.get("outcome")), used=counters(row.get("used", {})),
                   failures=[name(reason) for reason in row.get("failures", [])]))


def compact_attempt(attempt):
    replies = attempt.get("reader", ())
    paid = [row for row in replies if "reused_sha256" not in row]
    cuda = [row.get("cuda_stream_ns") for row in paid]
    gen = attempt.get("generation_v2", {})
    return dict(snapshot=number(attempt["frontier"]), applied=number(attempt["applied"]),
                accepted=number(attempt["accepted"]), checked_at=number(attempt["checked_at"]),
                outcome=name(attempt["outcome"]), charges=counters(attempt["charges"]),
                stages_ns=counters(attempt.get("stages_ns", {})),
                cuda_ns=sum(cuda) if all(number(value) is not None for value in cuda) else None,
                reused_calls=len(replies) - len(paid), reused_pairs=number(attempt.get("reuse", {}).get("reused_pairs", 0)),
                proof_sha256=pin(attempt.get("release_receipt", {}).get("proof_sha256")),
                reader_decision=name(gen.get("decision")), reader_winner=number(gen.get("winner")),
                diagnostics=[dict(parse=name(row["parse"]), output_limit_reached=bool(row["output_limit_reached"]),
                                  truncation_evidence=bool(row["truncation_evidence"]))
                             for row in gen.get("diagnostics", ())])


def compact_offers(run, cells):
    for stage, cell in cells:
        if cell["status"] != "complete/audited":
            continue
        key, arm = cell.get("key", cell.get("cell")), cell["arm"]
        require(NAME.fullmatch(stage) and NAME.fullmatch(key) and NAME.fullmatch(arm), "unsafe cell name")
        folder = (run / stage / key).resolve()
        require(folder.is_relative_to(run), "cell escapes run directory")
        seal = load(folder / "sealed.json")
        require(seal and seal["status"] == "complete/audited" and
                all(hashed(folder / key) == seal["files"][key] for key in ("inputs.json", "trace.json", "audit.json")),
                "compact export requires intact audited evidence")
        if "score_sha256" in cell:
            require(hashed(folder / "score.json") == cell["score_sha256"], "offline score differs from reported bytes")
        spec, score, trace = (load(folder / item) for item in ("inputs.json", "score.json", "trace.json"))
        terminals = {row["id"]: row for row in trace["rows"]}
        for row in score["rows"]:
            terminal = terminals[row["id"]]
            yield dict(stage=stage, cell=key, arm=arm, block=digest(encode([stage, spec["block"]])),
                       offer=digest(encode([stage, spec["block"], row["id"]])), seed=number(spec.get("seed")),
                       audited_trace=pin(seal["files"]["trace.json"]), score=compact_score(row),
                       index_prepare_ns=number(trace.get("index_prepare_ns")),
                       attempts=[compact_attempt(attempt) for attempt in terminal["attempts"]])


def compact_pairs(run):
    for file in ("paired-cases.json", "certificate-pairs.json"):
        for row in load(run / file, []):
            certificate = "compare" in row
            a, b = (row.get("base"), row.get("candidate")) if certificate else (row.get("B"), row.get("C"))
            yield dict(stage=name(row["stage"]), block=digest(encode([row["stage"], row["block"]])),
                       offer=digest(encode([row["stage"], row["block"], row["id"]])),
                       stratum=name(row.get("stratum")), seed=number(row.get("seed")),
                       comparison=[name(key) for key in row.get("compare", ["B", "C"])],
                       base=compact_score(a) if a is not None else None,
                       candidate=compact_score(b) if b is not None else None)


def summarize(offers, pairs):
    arms, matching = defaultdict(Counter), defaultdict(Counter)
    for offer in offers:
        tally = arms[offer["stage"], offer["arm"]]
        score = offer["score"]
        tally.update(offered=1, **{key: int(bool(score.get(key))) for key in RESULTS[:7]})
        tally.update(score["used"])
        for attempt in offer["attempts"]:
            if attempt["cuda_ns"] is None:
                tally["unknown_cuda_attempts"] += 1
            else:
                tally["reader_cuda_stream_ns"] += attempt["cuda_ns"]
            tally.update(reused_pairs=attempt["reused_pairs"], reused_calls=attempt["reused_calls"])
    for pair in pairs:
        for field in RESULTS[:3]:
            counts = matching[pair["stage"], *pair["comparison"], field]
            a, b = (pair[key].get(field) if pair[key] is not None else None for key in ("base", "candidate"))
            counts["planned"] += 1
            if a is None or b is None:
                counts["incomplete"] += 1
            else:
                counts[{1: "wins", 0: "ties", -1: "losses"}[int(b) - int(a)]] += 1
            counts["lower"] += int(bool(b)) - int(a is None or a)
            counts["upper"] += int(b is None or b) - int(bool(a))
    paired = []
    for (stage, a, b, endpoint), tally in sorted(matching.items()):
        n = tally["planned"]
        completed = n - tally["incomplete"]
        paired.append(dict(stage=stage, comparison=[a, b], endpoint=endpoint, planned=n, complete=completed,
                           wins=tally["wins"], losses=tally["losses"], ties=tally["ties"],
                           effect=(tally["wins"] - tally["losses"]) / completed if completed else None,
                           bounds=[tally["lower"] / n, tally["upper"] / n]))
    return dict(arms=[dict(stage=stage, arm=arm, **rows) for (stage, arm), rows in sorted(arms.items())], paired=paired)


def report(meta, tables):
    lines = [f"# PRIMA-ACT development run {meta['run_id']}", "",
             f"Status **{meta['status']}**. Source {meta['source_revision']} and tree {meta['source_tree']}. "
             f"Dirty state {meta['source_dirty']}.", "",
             "The tables use compact offer projections. Independent replay needs the local raw run.", "",
             "| Stage | Status | Planned | Seconds | Reason |", "| --- | --- | ---: | ---: | --- |"]
    for row in meta["stages"]:
        lines.append(f"| {row['id']} | {row['status']} | {row['planned']} | {row['elapsed_seconds']} | {row['reason']} |")
    lines.extend(["", "| Stage | Arm | Offers | Strict | Paid pairs | Reader calls | CUDA stream ns |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: |"])
    for row in tables["arms"]:
        keys = ("stage", "arm", "offered", "success", "pairs", "reader_calls", "reader_cuda_stream_ns")
        lines.append("| " + " | ".join(str(row.get(key, 0)) for key in keys) + " |")
    return "\n".join(lines) + "\n"


def verify(bundle):
    require(bundle.is_dir() and not bundle.is_symlink(), "missing results bundle")
    manifest = load(bundle / "manifest.json")
    require(manifest and manifest["schema"] == 1 and set(manifest["files"]) == FILES
            and {p.name for p in bundle.iterdir()} == FILES | {"manifest.json"}, "unexpected bundle member")
    total = 0
    for key, expected in manifest["files"].items():
        path = bundle / key
        require(path.is_file() and not path.is_symlink() and path.stat().st_size == expected["bytes"] <= LIMIT
                and hashed(path) == expected["sha256"], f"bundle member differs: {key}")
        total += expected["bytes"]
    require(total <= 32 * 1024**2, "compact bundle exceeds storage cap")
    meta = load(bundle / "run.json")
    require(meta["run_id"] == manifest["run_id"] == bundle.name and RUN_ID.fullmatch(bundle.name),
            "run identity differs from bundle name")
    tables = summarize(load(bundle / "offers.json"), load(bundle / "pairs.json"))
    require(tables == load(bundle / "tables.json") and report(meta, tables).encode() == (bundle / "report.md").read_bytes(),
            "compact tables did not regenerate")
    return meta


def export(run, output, *, setup_seconds=None):
    run, output = run.resolve(), output.resolve()
    require(RUN_ID.fullmatch(run.name) and run.is_dir(), "run directory needs an actual quick run ID")
    before = perf_counter()
    plan, summary = load(run / "plan.json", {}), load(run / "summary.json")
    require(summary and summary["status"] in {"starting", "planning", "planned", "running", "interrupted",
                "development_report", "partial_development", "partial_report", "plan_only"}
            and summary.get("run_id", run.name) == run.name
            and plan.get("purpose", summary.get("purpose")) == "development_only", "not a local development run")
    cert = load(run / "certificate-report.json", {}).get("stages", {})
    legacy = load(run / "report-data.json", {}).get("cells", [])
    cells = [(row["stage"], row) for row in legacy] + [(stage, row) for stage, item in cert.items() for row in item["cells"]]
    offers, pairs = list(compact_offers(run, cells)), list(compact_pairs(run))
    tables = summarize(offers, pairs)
    fingerprint, model = plan.get("fingerprint") or {}, plan.get("model") or {}
    host = plan.get("hardware") or {}
    development = run / "development/manifest.json"
    status = name(summary["status"])
    if status == "development_report" and (not offers or any(row.get("status") == "unverified" for _, row in cells)):
        status = "partial_development"
    meta = dict(run_id=run.name, status=status, profile=name(plan.get("profile"), "legacy-v1"),
                protocol_schema=number(plan.get("schema")), source_revision=pin(plan.get("source_revision") or fingerprint.get("code")),
                source_tree=pin(plan.get("source_tree")), working_source_sha256=pin(fingerprint.get("working_source_sha256")),
                source_dirty=plan.get("source_dirty") if type(plan.get("source_dirty")) is bool else None,
                device=name(plan.get("effective_device") or plan.get("device")),
                logical_processors=number(host.get("logical_processors")), ram_bytes=number(host.get("ram_total_bytes")),
                gpu_memory_mib=[number(gpu.get("total_mib")) for gpu in host.get("gpu", ())],
                model_sha256=pin(model.get("manifest_sha256")), worker_sha256=pin(model.get("worker_sha256")),
                runtime={key: version for key, value in model.get("runtime", {}).items()
                         if key in {"python", "torch", "transformers", "cuda"} and value
                         and (version := str(value).split()[0]) and VERSION.fullmatch(version)},
                inputs={name(key): pin(value) for key, value in fingerprint.get("caches", {}).items()},
                development_sha256=hashed(development) if development.is_file() else None,
                plan_sha256=hashed(run / "plan.json") if plan else None, seed=number(summary.get("seed")),
                elapsed_seconds=number(summary.get("elapsed_seconds")), budget_seconds=number(summary.get("budget_seconds")),
                setup_seconds=number(setup_seconds), stages=list(stages(load(run / "matrix.json", []))),
                m1="Recovered under reviewed revision 93a91be. See docs/development-v2-baseline.md.")
    target = output / run.name
    if target.exists() and setup_seconds is None:
        meta["setup_seconds"] = verify(target)["setup_seconds"]
    inventory = dict(excluded=["transcripts", "public and private inputs", "vectors", "native builds", "worker logs"],
                     replay_requires="local raw directory and sealed cells",
                     summary_sha256=hashed(run / "summary.json"),
                     cell_traces=sorted({row["audited_trace"] for row in offers}))
    files = {"run.json": encode(meta), "offers.json": encode(offers), "pairs.json": encode(pairs),
             "tables.json": encode(tables), "report.md": report(meta, tables).encode(), "raw-inventory.json": encode(inventory)}
    require(sum(map(len, files.values())) <= 32 * 1024**2 and all(len(data) <= LIMIT for data in files.values()),
            "compact evidence exceeds size cap")
    output.mkdir(parents=True, exist_ok=True)
    if target.exists():
        verify(target)
        require(all((target / name).read_bytes() == data for name, data in files.items()), "different evidence uses this run ID")
    else:
        with TemporaryDirectory(prefix=".export-", dir=output) as scratch:
            pending = Path(scratch) / run.name
            pending.mkdir()
            for key, data in files.items():
                (pending / key).write_bytes(data)
            (pending / "manifest.json").write_bytes(encode(dict(schema=1, run_id=run.name, files={
                key: {"bytes": len(data), "sha256": digest(data)} for key, data in files.items()})))
            verify(pending)
            pending.rename(target)
    print(f"Prepared {target} in {perf_counter() - before:.3f} seconds")
    return target


def archive(bundle, destination):
    verify(bundle)
    require(not destination.is_symlink(), "portable ZIP cannot link outside its destination")
    if destination.exists():
        with ZipFile(destination) as zipped:
            members = load(bundle / "manifest.json")["files"] | {
                "manifest.json": {"sha256": hashed(bundle / "manifest.json"),
                                  "bytes": (bundle / "manifest.json").stat().st_size}}
            names = {f"{bundle.name}/{key}" for key in members}
            require(set(zipped.namelist()) == names and len(zipped.infolist()) == len(names)
                    and all(zipped.getinfo(f"{bundle.name}/{key}").file_size == member["bytes"]
                            and digest(zipped.read(f"{bundle.name}/{key}")) == member["sha256"]
                            for key, member in members.items()), "portable ZIP already contains different evidence")
        return
    with TemporaryDirectory(dir=destination.parent) as folder:
        temporary = Path(folder) / "results.zip"
        with ZipFile(temporary, "x", compression=ZIP_DEFLATED, compresslevel=6) as zipped:
            for path in sorted(bundle.iterdir()):
                zipped.write(path, f"{bundle.name}/{path.name}")
        try:
            if os.name == "nt":
                temporary.rename(destination)
            else:
                os.link(temporary, destination)
        except FileExistsError:
            archive(bundle, destination)


def import_archive(source, output):
    output.mkdir(parents=True, exist_ok=True)
    with ZipFile(source) as zipped, TemporaryDirectory(prefix=".import-", dir=output) as scratch:
        entries = zipped.infolist()
        names = [item.filename.split("/") for item in entries]
        require(len(entries) == len(FILES) + 1 and all(len(parts) == 2 for parts in names)
                and len({parts[0] for parts in names}) == 1 and RUN_ID.fullmatch(names[0][0])
                and {parts[1] for parts in names} == FILES | {"manifest.json"}
                and sum(item.file_size for item in entries) <= 32 * 1024**2
                and all(item.file_size <= LIMIT for item in entries), "unexpected portable evidence archive")
        pending = Path(scratch) / names[0][0]
        pending.mkdir()
        for item, (_, key) in zip(entries, names, strict=True):
            (pending / key).write_bytes(zipped.read(item))
        verify(pending)
        target = output / pending.name
        if target.exists():
            verify(target)
            require((target / "manifest.json").read_bytes() == (pending / "manifest.json").read_bytes(),
                    "different evidence uses this run ID")
        else:
            pending.rename(target)
        return target


def archive_inventory(run, destination):
    """Generate a separate local manifest for authorized transfer."""
    run = run.resolve()
    require(RUN_ID.fullmatch(run.name) and run.is_dir() and not destination.resolve().is_relative_to(run),
            "choose an external manifest path for an existing quick run")
    rows = {}
    for path in sorted(run.rglob("*")):
        require(not path.is_symlink() and not path.is_junction(), "raw run contains an external link")
        if path.is_file():
            rows[path.relative_to(run).as_posix()] = {"bytes": path.stat().st_size, "sha256": hashed(path)}
    with destination.open("xb") as stream:
        stream.write(encode(dict(schema=1, kind="local-raw-inventory", run=run.name, files=rows)))


def push(root, bundle, remote, *, attribution=None):
    meta = verify(bundle)
    expected = coauthors(attribution) if attribution else ()
    revision, tree = meta["source_revision"], meta["source_tree"]
    require(revision and tree and meta["source_dirty"] is False, "publication requires evidence from a clean source revision")
    branch = f"results/{bundle.name}"
    ref = f"refs/heads/{branch}"
    read_url = git(root, "remote", "get-url", remote).stdout.strip()
    write_url = git(root, "remote", "get-url", "--push", remote).stdout.strip()
    identities = {}
    for role in ("AUTHOR", "COMMITTER"):
        identity = git(root, "var", "GIT_" + role + "_IDENT").stdout.strip()
        match = re.fullmatch(r"(.+) <([^<>]+)> \d+ [+-]\d+", identity)
        require(match, "Git needs a configured author and committer")
        identities |= {f"GIT_{role}_NAME": match[1], f"GIT_{role}_EMAIL": match[2]}
    with TemporaryDirectory(prefix="prima-results-", dir=root / "runs") as scratch:
        checkout = Path(scratch) / "checkout"
        git(root, "clone", "--quiet", "--no-checkout", "--", read_url, str(checkout))
        require(git(checkout, "branch", "-r", "--contains", revision, check=False).stdout.strip()
                and git(checkout, "rev-parse", revision + "^{tree}").stdout.strip() == tree,
                "publish the tested source revision to the configured remote first")
        relative = f"benchmark-results/{bundle.name}"
        published = git(checkout, "ls-remote", "--heads", write_url, ref).stdout.split()
        if published:
            commit = published[0]
            git(checkout, "fetch", "--quiet", "--no-tags", write_url, ref)
            git(checkout, "checkout", "--quiet", "--detach", commit)
            audit_commit(checkout, commit, expected)
            changed = git(checkout, "diff-tree", "--no-commit-id", "--name-only", "-r", commit).stdout.splitlines()
            require(git(checkout, "rev-list", "--parents", "-n", "1", commit).stdout.split()[1:] == [revision]
                    and set(changed) == {f"{relative}/{key}" for key in FILES | {"manifest.json"}} and
                    verify(checkout / relative) == meta and all(
                        hashed(path) == hashed(checkout / relative / path.name) for path in bundle.iterdir()),
                    "results branch already contains different evidence")
            print(f"Already published {branch} at {commit}")
            return
        git(checkout, "checkout", "--quiet", "--detach", revision)
        shutil.copytree(bundle, checkout / relative)
        git(checkout, "add", "--", relative)
        staged = git(checkout, "diff", "--cached", "--name-only", "-z").stdout.rstrip("\0").split("\0")
        require(set(staged) == {f"{relative}/{key}" for key in FILES | {"manifest.json"}}, "unexpected staged files")
        print("\n".join(staged), flush=True)
        message = commit_message(checkout, f"Record development benchmark {bundle.name}", expected)
        git(checkout, "commit", "--quiet", "--cleanup=verbatim", "-m", message, env=os.environ | identities)
        commit = git(checkout, "rev-parse", "HEAD").stdout.strip()
        audit_commit(checkout, commit, expected)
        git(checkout, "push", "--", write_url, f"{commit}:{ref}")
        require(git(checkout, "ls-remote", "--heads", write_url, ref).stdout.split() == [commit, ref],
                "published results revision differs on the remote")
        print(f"Published {branch} at {commit}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--verify", type=Path)
    mode.add_argument("--import-zip", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--attribution", type=Path, help="co-author trailer manifest for explicit publication")
    parser.add_argument("--setup-seconds", type=float)
    parser.add_argument("--archive-inventory", type=Path)
    args = parser.parse_args()
    if args.attribution and not args.push:
        parser.error("--attribution needs --push")
    if args.verify or args.import_zip:
        if args.push:
            parser.error("--push needs --run")
        if args.verify:
            verify(args.verify)
        else:
            print(f"Imported {import_archive(args.import_zip, args.root / 'benchmark-results')}")
        print("\n".join(sorted(FILES | {"manifest.json"})))
        return
    if args.archive_inventory:
        if args.push:
            parser.error("archive inventory is a local operation")
        archive_inventory(args.run, args.archive_inventory)
        return
    bundle = export(args.run, args.root / "benchmark-results", setup_seconds=args.setup_seconds)
    print("\n".join(sorted(FILES | {"manifest.json"})))
    archive(bundle, args.run / "portable-results.zip")
    if args.push:
        try:
            push(args.root, bundle, args.remote, attribution=args.attribution)
        except subprocess.CalledProcessError as exc:
            raise SystemExit(f"Git publication failed (exit {exc.returncode}). Review Git access or transfer portable-results.zip.")


if __name__ == "__main__":
    main()
