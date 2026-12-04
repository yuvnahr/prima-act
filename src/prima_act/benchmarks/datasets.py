"""One-time cache for published benchmark inputs with original release receipts."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
from shutil import copyfileobj
from time import monotonic
from urllib.request import Request, urlopen
from uuid import uuid4

from ..wire import read_json, require
from .data import file_hash, write_json

BEIR_ROOT = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets"
BEIR = {"scifact": "5f7d1de60b170fc8027bb7898e2efca1",
        "nfcorpus": "a89dba18a62ef92f7d323ec890a0d38d",
        "fiqa": "17918ed23cd04fb15047f73e6c3bd9d9"}
WIKI_RELEASE = "bb17ffbff7b2d28e4cd12e251af3db50d7fa18ea"
SOFTWARE = "6b76a11a2337597adf555c2d953a0432b0d17634"
LEGAL = "6490cd770a69ddb451fed57a7cddf8ada9824f16"
LONGMEM = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
HOTPOT = "7e54db4656209750ff487f6fdf8e39a66dba136b"
MUSIQUE_REVISION = "922ac98f19a201998dbdae6d7f2887a5258dbdeb"
MUSIQUE_ARCHIVE = "https://drive.usercontent.google.com/download?id=1tGdADlNjWFaHLeZZGShh2IRcpO6Lv24h&export=download&confirm=t"
MUSIQUE_SCORER = {
    "evaluate_v1.0.py": "f1f3eda5365216d033df00c274b21a140c9f6691",
    "metrics/__init__.py": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    "metrics/answer.py": "7f8249369b79954733bd53cd93a0edb737c9b1c0",
    "metrics/group.py": "9750df95beb56cd50e68bd8b125bc2b3c28209e4",
    "metrics/group_answer_sufficiency.py": "990d708e9b2fd969c9f355accb0cf94972900864",
    "metrics/group_support_sufficiency.py": "579bf78e01775fd0149670a92b81eddcfd969c45",
    "metrics/metric.py": "615883d427aff113ae8bf578ca4b79d46556f483",
    "metrics/support.py": "8ca57f63cd2f7fdcb589a098be356b252da6f054",
}
VERSIONQA = {
    "versionqa-software": (
        "VersionRAG/VersionQA-Software", SOFTWARE, "mixed-open-source",
        "55bbd0bf6b7718188535b1b95c3cd59f50db9d5c38141e779442b9dc4daba0b8",
        "759567246991d02b12017fb5eb30a1e03add2927", "354cc45e9aaea186cfc8b5eeae18434cd255d734"),
    "versionqa-legal": (
        "VersionRAG/VersionQA-Legal", LEGAL, "ogl-v3.0",
        "b058fa60dfac991c7c7ee9056f841f6f85ee6d1e4e8717856cef7e4544fc2a92",
        "099dd875b9a3b7d439f6070be87440b9a5e75ea9", "a1347301d6b0424822c29e764f5f548c44bc6c37"),
}


def hf(owner, revision, filename, *, kind="datasets"):
    return f"https://huggingface.co/{kind + '/' if kind else ''}{owner}/resolve/{revision}/{filename}"


def sources():
    specs = {f"beir/{name}.zip": (f"{BEIR_ROOT}/{name}.zip", "md5", md5,
                                  {"source": f"BEIR/{name}", "license": "source-corpus terms"})
             for name, md5 in BEIR.items()}

    def add(directory, repo, revision, license_name, files):
        for name, (origin, algorithm, checksum) in files.items():
            specs[f"{directory}/{name}"] = (hf(repo, revision, origin), algorithm, checksum,
                                             dict(source=repo, revision=revision, license=license_name))

    add("wikifactdiff", "Orange/WikiFactDiff", WIKI_RELEASE, "cc-by-sa-4.0", {
        "legacy.parquet": ("20210104-20230227_legacy/train.parquet", "sha256",
                           "f570626179f1955b4e3fcbbd2bdf2eb3ecb9ef13c855d92fdeb02fbc9e0dec58"),
        "README.md": ("README.md", "git_blob", "b824108701b18b791a0288f77d787fa881743d3e"),
    })
    add("hotpotqa", "namlh2004/hotpotqa", HOTPOT, "cc-by-sa-4.0", {
        "dev-distractor.json": ("hotpot_dev_distractor_v1.json", "sha256",
                                "e3da074df24e8369009918aa5cdbdd254dadcde4c63f7569d36afd6f2268caa8"),
    })
    specs["musique/release.zip"] = (MUSIQUE_ARCHIVE, "sha256",
        "98f839bf2fd5319f5c688aed77901a6d5c30b3b9f9f691ab9a8ecafb045ee0cd",
        dict(source="StonyBrookNLP/musique", revision="v1.0", license="cc-by-4.0", checksum_origin="retained upstream archive"))
    for name, sha in MUSIQUE_SCORER.items():
        url = f"https://raw.githubusercontent.com/StonyBrookNLP/musique/{MUSIQUE_REVISION}/{name}"
        specs[f"musique/scorer/{name}"] = (url, "git_blob", sha,
            dict(source="StonyBrookNLP/musique", revision=MUSIQUE_REVISION, license="cc-by-4.0"))
    add("longmemeval", "xiaowu0162/longmemeval-cleaned", LONGMEM, "mit", {
        "s.json": ("longmemeval_s_cleaned.json", "sha256",
                   "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"),
        "oracle.json": ("longmemeval_oracle.json", "sha256",
                        "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c"),
        "README.md": ("README.md", "git_blob", "4f9ea7d14335631a4100ff2ef9c1783697031c68"),
    })
    for folder, (repo, revision, license_name, chunks, questions, readme) in VERSIONQA.items():
        add(folder, repo, revision, license_name, {
            "chunks.parquet": ("chunks/chunks.parquet", "sha256", chunks),
            "evaluation.csv": ("evaluation/evaluation_set.csv", "git_blob", questions),
            "README.md": ("README.md", "git_blob", readme),
            **{name: (f"gold_audit/{name}", "git_blob", sha) for name, sha in {
                "CODEBOOK.md": "76613ac1d40611a673cda83a725e59568a6d13c1",
                "audit_sample.csv": "073f686af7c3e8a19facbe7cb9d191f316392ed4",
                "final_labels.csv": "3b188d00c9fbc5a3dd6a507c7815b460168ef6ab",
                "labels_annotator_A.csv": "cbabdeef4661392eeb47cf042d9b8f094799837b",
                "labels_annotator_B.csv": "fa3467020c2d7ff1feb757a6f57bf12a356c0b65",
            }.items()},
        })
    return specs


def checksum(path, method):
    with path.open("rb") as stream:
        if method != "git_blob":
            return hashlib.file_digest(stream, method).hexdigest()
        hasher = hashlib.sha1(f"blob {path.stat().st_size}\0".encode(), usedforsecurity=False)
        return hashlib.file_digest(stream, lambda: hasher).hexdigest()


def fetch(path, url, method, expected, *, max_bytes=None, deadline=None):
    if path.exists():
        require(checksum(path, method) == expected, f"cached data hash mismatch: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.{uuid4().hex}.partial")
    print(f"Downloading {path.name}", flush=True)
    try:
        timeout = 90 if deadline is None else min(30, deadline - monotonic())
        if timeout <= 0:
            raise TimeoutError("acquisition deadline reached")
        with urlopen(Request(url, headers={"User-Agent": "prima-act-benchmarks/1"}), timeout=timeout) as remote:
            with partial.open("xb") as local:
                if max_bytes is None and deadline is None:
                    copyfileobj(remote, local, length=1024 * 1024)
                else:
                    size = 0
                    while True:
                        if deadline is not None and monotonic() >= deadline:
                            raise TimeoutError("acquisition deadline reached")
                        chunk = remote.read1(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        require(max_bytes is None or size <= max_bytes, "acquisition storage budget exceeded")
                        local.write(chunk)
        require(checksum(partial, method) == expected, f"download differs from {method} pin for {path}")
        try:
            if os.name == "nt":
                partial.rename(path)
            else:
                os.link(partial, path)
        except FileExistsError:
            require(checksum(path, method) == expected, f"concurrent dataset differs from the pin: {path}")
    finally:
        partial.unlink(missing_ok=True)


def acquire(root):
    root = Path(root)
    specs = sources()
    manifest = root / "datasets.json"
    existing = verify_cache(root, allow_additions=True) if manifest.exists() else None
    files = dict(existing["files"]) if existing else {}
    if files.keys() == specs.keys():
        return existing

    def acquire_file(entry):
        name, (url, method, expected, provenance) = entry
        path = root / name
        fetch(path, url, method, expected)
        return name, dict(provenance, url=url, sha256=expected if method == "sha256" else file_hash(path), size=path.stat().st_size,
                          published_checksum=dict(method=method, value=expected))

    with ThreadPoolExecutor(max_workers=4) as workers:
        files.update(workers.map(acquire_file, ((name, spec) for name, spec in specs.items() if name not in files)))
    receipt = dict(schema=1, files=files, eligibility="cache includes native labels; independent strict labels remain offline")
    partial = root / f".datasets.{uuid4().hex}.partial"
    write_json(partial, receipt)
    os.replace(partial, manifest)
    return receipt


def verify_cache(root, *, allow_additions=False):
    manifest = read_json((root / "datasets.json").read_bytes())
    specs = sources()
    cached = manifest["files"]
    require(manifest["schema"] == 1 and (cached.keys() <= specs.keys() if allow_additions else cached.keys() == specs.keys()),
            "dataset cache manifest differs from release")
    for name, item in cached.items():
        url, method, expected, provenance = specs[name]
        path = root / name
        require(item["url"] == url and item["published_checksum"] == dict(method=method, value=expected)
                and all(item[key] == value for key, value in provenance.items())
                and path.stat().st_size == item["size"] and file_hash(path) == item["sha256"]
                and (method == "sha256" and item["sha256"] == expected or
                     method != "sha256" and checksum(path, method) == expected), f"invalid cached dataset: {name}")
    return manifest


def parquet_records(path, *, columns=None):
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("install the data extra for Parquet input: pip install -e .[data]") from exc
    with pq.ParquetFile(path) as parquet:
        for batch in parquet.iter_batches(columns=columns, batch_size=2048):
            yield from batch.to_pylist()
