"""Download only files from the pinned real-inference model releases."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
from urllib.request import urlopen
from uuid import uuid4

from ..wire import read_json, require
from .data import file_hash, write_json
from .datasets import fetch, hf

MODELS = {
    "encoder": ("BAAI/bge-small-en-v1.5", "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"),
    "reranker": ("cross-encoder/ms-marco-MiniLM-L6-v2", "233902d25c440f23af6f7d6e94d2946bac0bee0a"),
    "reader": ("Qwen/Qwen3-4B-Instruct-2507", "cdbee75f17c01a7cc42f958dc650907174af0554"),
    "verifier": ("cross-encoder/nli-deberta-v3-small", "fa2804872c3b4bd748f38c0185cc85775361e735"),
}
ALTERNATE_READER = ("Qwen/Qwen2.5-0.5B-Instruct", "7ae557604adf67be50417f59c2c2f167def9a775")
MODEL_FILE = re.compile(r"(?:config|generation_config|tokenizer_config|special_tokens_map|tokenizer|vocab)\.json"
                        r"|(?:vocab|merges)\.txt|spm\.model|README\.md|"
                        r"model(?:-[0-9]+-of-[0-9]+)?\.safetensors(?:\.index\.json)?")


def model_files(root, directory, repo, revision):
    with urlopen(f"https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true", timeout=60) as remote:
        release = read_json(remote.read())
    require(release["sha"] == revision, f"model source did not return pinned revision: {repo}")
    files = {row["rfilename"]: row for row in release["siblings"] if MODEL_FILE.fullmatch(row["rfilename"])}
    require({"config.json", "tokenizer_config.json"} <= files.keys()
            and any(name.endswith(".safetensors") for name in files), f"missing model files for {repo}")

    def fetch_file(entry):
        name, item = entry
        local = root / directory / name
        lfs = item.get("lfs")
        method, pin = ("sha256", lfs["sha256"]) if lfs else ("git_blob", item["blobId"])
        fetch(local, hf(repo, revision, name, kind=""), method, pin)
        return name, pin if lfs else file_hash(local)

    with ThreadPoolExecutor(max_workers=3) as workers:
        return dict(workers.map(fetch_file, files.items()))


def model_settings(role, repo, revision, device):
    spec = dict(repository=repo, revision=revision, directory=role, dtype="float32", device="cpu",
                truncation_side="right", max_length=512)
    if role == "encoder":
        spec.update(batch_size=32, query_prefix="Represent this sentence for searching relevant passages: ")
    if role == "verifier":
        spec["entailment_index"] = 1
    if role == "reader":
        spec.update(dtype="float16" if device == "cuda" else "float32", device=device,
                    quantization="bnb-nf4", max_length=4096, decoding="greedy")
    return spec


def acquire_models(root, device):
    root = Path(root)
    require(device in {"cpu", "cuda"}, "unknown model profile")
    path = root / f"models-{device}.json"
    if path.exists():
        return path
    root.mkdir(parents=True, exist_ok=True)
    roles = {}
    for role, (repo, revision) in MODELS.items():
        pins = model_files(root, role, repo, revision)
        roles[role] = model_settings(role, repo, revision, device) | {"files": pins}
    partial = path.with_name(f".{path.name}.{uuid4().hex}.partial")
    try:
        write_json(partial, dict(schema=1, placement="split", models=roles, cpu_threads=4))
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    return path


def acquire_alternate(root, device, *, offline=False):
    root = Path(root)
    baseline = root / f"models-{device}.json" if offline else acquire_models(root, device)
    path = root / f"models-{device}-alternate.json"
    manifest = read_json(baseline.read_bytes())
    repo, revision = ALTERNATE_READER
    directory = "reader-alternate"
    reader = manifest["models"]["reader"]
    reader.update(repository=repo, revision=revision, directory=directory)
    if path.exists():
        cached = read_json(path.read_bytes())
        reader["files"] = cached["models"]["reader"]["files"]
        require(cached == manifest and reader["files"] and
                all(MODEL_FILE.fullmatch(name) for name in reader["files"]) and
                all(file_hash(root / directory / name) == sha for name, sha in reader["files"].items()),
                "alternate model cache differs from its manifest")
    else:
        require(not offline, "the alternate reader manifest is missing from the offline cache")
        reader["files"] = model_files(root, directory, repo, revision)
        write_json(path, manifest)
    return path
