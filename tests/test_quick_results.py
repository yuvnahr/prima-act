import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from prima_act.benchmarks import quick_results as result
from prima_act.wire import encode


ROOT = Path(__file__).resolve().parents[1]
RUN = "20261203-120000-12345678"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode(value))


def evidence(root, revision, tree):
    run = root / "runs" / RUN
    write(run / "plan.json", dict(purpose="development_only", profile="development-v2", schema=2,
                                 source_revision=revision, source_tree=tree, source_dirty=False))
    write(run / "summary.json", dict(purpose="development_only", run_id=RUN, status="partial_development",
                                    elapsed_seconds=2, budget_seconds=60))
    witness = dict(id="a private offer", success=True, published=True, used={"pairs": 32}, terminal_ns=500)
    write(run / "matrix.json", [dict(id="B07", card="B07", status="partial", reason="C:\\Users\\private-path")])
    write(run / "paired-cases.json", [dict(stage="B07", block="private-group", id=witness["id"], B=witness, C=None)])
    cell = run / "B07" / "000-B"
    for file, value in (("inputs.json", {"block": "private-group"}), ("audit.json", {}),
                        ("trace.json", {"rows": [dict(id=witness["id"], attempts=[
                            dict(frontier=0, applied=0, accepted=0, checked_at=4, charges={},
                                 outcome="published", reader=[{"text": "private reply", "cuda_stream_ns": 17}])])]}),
                        ("score.json", {"rows": [witness]})):
        write(cell / file, value)
    write(cell / "sealed.json", dict(status="complete/audited", files={
        file: result.hashed(cell / file) for file in ("inputs.json", "trace.json", "audit.json")}))
    write(run / "report-data.json", {"cells": [
        dict(stage="B07", cell="000-B", arm="B", status="complete/audited", score_sha256=result.hashed(cell / "score.json"))]})
    return run


def test_repeat_export_and_portable_import_are_allowlisted(tmp_path):
    run = evidence(tmp_path, "a" * 40, "b" * 40)
    output = tmp_path / "benchmark-results"
    bundle = result.export(run, output, setup_seconds=3)
    assert result.export(run, output) == bundle
    assert result.verify(bundle)["status"] == "partial_development"
    assert set(path.name for path in bundle.iterdir()) == result.FILES | {"manifest.json"}
    for path in bundle.iterdir():
        content = path.read_bytes()
        assert all(value not in content for value in (b"private reply", b"a private offer", b"private-group"))
        assert b"C:\\Users" not in content
    tables = result.load(bundle / "tables.json")
    assert tables["arms"][0]["reader_cuda_stream_ns"] == 17
    strict = next(row for row in tables["paired"] if row["endpoint"] == "success")
    assert strict["complete"] == 0 and strict["bounds"] == [-1, 0]
    archive = run / "portable-results.zip"
    result.archive(bundle, archive)
    initial_archive = result.hashed(archive)
    result.archive(bundle, archive)
    assert result.hashed(archive) == initial_archive
    imported = result.import_archive(archive, tmp_path / "import")
    assert result.verify(imported) == result.verify(bundle)
    with pytest.raises(ValueError, match="different evidence"):
        result.export(run, output, setup_seconds=4)
    (run / "B07/000-B/score.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="offline score differs"):
        result.export(run, tmp_path / "other")


@pytest.mark.skipif(not shutil.which("git"), reason="needs Git")
def test_push_uses_only_results_commit_and_fresh_clone_can_verify(tmp_path):
    work = tmp_path / "Work with spaces"
    bare = tmp_path / "publish.git"
    work.mkdir()
    git = result.git
    git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    git(work, "init", "-b", "main")
    git(work, "config", "user.name", "Results Operator")
    git(work, "config", "user.email", "results@example.test")
    files = (".gitattributes", "src/prima_act/__init__.py", "src/prima_act/wire.py",
             "src/prima_act/benchmarks/__init__.py", "src/prima_act/benchmarks/quick_results.py",
             "src/prima_act/benchmarks/git_attribution.py", "configs/project-coauthors.txt")
    for filename in files:
        target = work / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / filename, target)
    git(work, "add", "--", *files)
    git(work, "commit", "-m", "fixture source")
    revision = git(work, "rev-parse", "HEAD").stdout.strip()
    tree = git(work, "rev-parse", "HEAD^{tree}").stdout.strip()
    git(work, "remote", "add", "origin", str(bare))
    git(work, "push", "origin", "main")
    (work / "unrelated.txt").write_text("preserve", encoding="utf-8")
    git(work, "add", "--", "unrelated.txt")
    run = evidence(work, revision, tree)
    bundle = result.export(run, work / "benchmark-results")
    old = git(work, "diff", "--cached", "--name-only").stdout
    attribution = work / "configs/project-coauthors.txt"
    result.push(work, bundle, "origin", attribution=attribution)
    result.push(work, bundle, "origin", attribution=attribution)
    result.push(work, bundle, "origin")
    assert git(work, "diff", "--cached", "--name-only").stdout == old == "unrelated.txt\n"
    assert git(work, "rev-parse", "HEAD").stdout.strip() == revision
    fresh = tmp_path / "Fresh results"
    git(tmp_path, "clone", "--branch", f"results/{RUN}", str(bare), str(fresh))
    changed = git(fresh, "diff", "--name-only", "HEAD^").stdout.splitlines()
    assert set(changed) == {f"benchmark-results/{RUN}/{name}" for name in result.FILES | {"manifest.json"}}
    assert git(fresh, "show", "-s", "--format=%an <%ae>").stdout.strip() == "Results Operator <results@example.test>"
    assert git(fresh, "show", "-s", "--format=%cn <%ce>").stdout.strip() == "Results Operator <results@example.test>"
    parsed = subprocess.run(["git", "interpret-trailers", "--parse"], cwd=fresh, text=True, check=True,
                            input=git(fresh, "show", "-s", "--format=%B").stdout, capture_output=True)
    assert parsed.stdout.splitlines() == attribution.read_text(encoding="utf-8").splitlines()
    modified = tmp_path / "modified-attribution.txt"
    modified.write_text(attribution.read_text(encoding="utf-8").replace("K Rajeev", "A different author"), encoding="utf-8")
    with pytest.raises(ValueError, match="exact configured co-author trailer block"):
        result.push(work, bundle, "origin", attribution=modified)
    process = subprocess.run([sys.executable, "-S", "-m", "prima_act.benchmarks.quick_results",
                              "--verify", f"benchmark-results/{RUN}"], cwd=fresh,
                             env=os.environ | {"PYTHONPATH": str(fresh / "src")}, capture_output=True, timeout=25)
    assert process.returncode == 0, process.stderr.decode()
    git(work, "remote", "set-url", "--push", "origin", str(tmp_path / "unavailable"))
    with pytest.raises(subprocess.CalledProcessError):
        result.push(work, bundle, "origin")
    assert git(work, "diff", "--cached", "--name-only").stdout == old
