"""Bounded VM checks. Never load protected schedules or truth here."""
from argparse import Namespace
from math import isfinite
import os
from pathlib import Path
import shutil
import sys
from time import monotonic_ns

from ..project import project_root
from ..wire import read_json, require
from .data import file_hash, write_json
from .local_preflight import native_probe, storage_probe
from .models import Worker
from .paired_registration import host_identity
from .quick_plan import callback_runtime
from .split_inventory import hash_json


def validate_device(info):
    devices = info["gpu"]
    require(len(devices) == 1 and devices[0]["name"] == "NVIDIA L4" and devices[0]["total_mib"] >= 22000
            and devices[0]["driver"], "require one NVIDIA L4 and a working driver, CPU and TPU are unsupported")
    require(info["logical_processors"] >= 8 and info["ram_total_bytes"] >= 30 * 1024**3,
            "target requires at least eight logical processors and 30 GiB usable RAM")


def runtime(config):
    return Namespace(device="cuda", **{key: Path(config[key]).resolve() for key in ("worker_python", "models", "library")})


def environment(config):
    require(sys.version_info[:2] == (3, 14) and os.name == "nt", "use the Windows Python 3.14 controller")
    args = runtime(config)
    host = host_identity(args)
    validate_device(host["hardware"])
    identity = host.pop("installation_sha256")
    loaded = native_probe(args.library, project_root())
    require(Path(loaded["path"]).resolve() == args.library and loaded["sha256"] == host["assets"]["library"],
            "loaded DLL differs from the selected library")
    models = read_json(args.models.read_bytes())["models"]
    require(models["encoder"]["device"] == "cpu" and models["encoder"]["dtype"] == "float32"
            and all(models[role].get("device", "cuda") == "cuda" for role in ("reranker", "reader", "verifier")),
            "sample needs CPU float32 encoding and CUDA generation, reranking and verification")
    return dict(installation=identity, source=host["source_revision"], tree=host["source_tree"],
                runtime_sha256=hash_json(host), hardware=host["hardware"], abi_sha256=loaded["sha256"],
                controller=host["controller"], worker=host["worker"], model_sha256=host["assets"]["models"])


def sample(config):
    path = Path(config["sample"])
    require(path.stat().st_size <= 16384, "use a small authorized development sample")
    raw = path.read_bytes()
    from ..wire import digest

    require(digest(raw) == config["sample_sha256"], "sample bytes changed")
    data = read_json(raw)
    require(data.keys() == {"purpose", "question", "texts"} and data["purpose"] == "exposed-development"
            and type(data["texts"]) is list and len(data["texts"]) == 2 and data["texts"][0] != data["texts"][1]
            and all(isinstance(s, str) and 0 < len(s) <= 512 for s in [data["question"], *data["texts"]]),
            "use two short, distinct authorized exposed passages and one question")
    return data


def staged_storage(config):
    manifest = Path(config["models"])
    unique, files = {}, set()
    allocated = 0
    for model in read_json(manifest.read_bytes())["models"].values():
        for name, pin in model["files"].items():
            stat = (manifest.parent / model["directory"] / name).stat()
            key = stat.st_dev, stat.st_ino
            if key not in files:
                allocated += stat.st_size
                files.add(key)
            unique[pin] = stat.st_size
    mounts = {}
    for role in ("models", "worker_python", "sample", "library", "run_root", "custody"):
        path = Path(config[role])
        directory = path if path.is_dir() else path.parent
        mounts[role] = dict(volume=hash_json(directory.stat().st_dev), available_bytes=shutil.disk_usage(directory).free)
    return dict(mounts=mounts, model_bytes=allocated, unique_model_bytes=sum(unique.values()),
                duplicate_model_bytes=allocated - sum(unique.values()), sample_bytes=Path(config["sample"]).stat().st_size)


def storage(config, folder, demo):
    from tempfile import TemporaryDirectory

    if not demo:
        sample(config)
    floor = config["minimum_free_bytes"]
    require(type(floor) is int and floor >= 4 * 1024**2, "provide a positive measured working storage floor")
    check = storage_probe(folder, floor, cache=True)
    require(check["hard_links"], "cache volume lacks hard-link support")
    with TemporaryDirectory(dir=folder) as scratch:
        source = Path(scratch) / "transfer.bin"
        start = monotonic_ns()
        with source.open("xb") as stream:
            stream.write(bytes(range(256)) * 4096)
            stream.flush()
            os.fsync(stream.fileno())
        copied = shutil.copyfile(source, source.with_suffix(".copy"))
        require(file_hash(source) == file_hash(copied), "private copy changed")
        elapsed = monotonic_ns() - start
    return dict(**check, staged=None if demo else staged_storage(config), required_bytes=floor, volume=hash_json(folder.stat().st_dev),
                copied_bytes=1048576, copy_and_verify_ns=elapsed, sample_sha256=config.get("sample_sha256"))


def exercise(worker, data, folder):
    require(callback_runtime(worker.provenance["runtime"], "cuda")
            and worker.provenance["runtime"]["python"].startswith("3.10.")
            and worker.provenance["runtime"]["gpu"] == "NVIDIA L4", "worker must use Python 3.10 and CUDA on L4")
    question, texts = data["question"], data["texts"]
    ids = [hash_json(text) for text in texts]
    dimension = worker.call("dense_index_profile")["dimension"]
    require(worker.call("index", texts=dict(zip(ids, texts, strict=True))) == 2, "index coverage differs")
    before = worker.call("rank", question=question, indices=ids, k=2)
    cache = folder / "tiny-index.json"
    write_json(cache, worker.call("dump_index_vectors", ids=ids, dimension=dimension))
    require(worker.call("retain", identities=[]) == 0 and
            worker.call("restore_index_vectors", ids=ids, dimension=dimension, vectors=read_json(cache.read_bytes())) == 2
            and worker.call("rank", question=question, indices=ids, k=2) == before, "index reopen differs")
    timings = []
    for mode in ("cold", "warm"):
        start = monotonic_ns()
        scores = worker.rerank(question, texts)
        prompt = question + "\n" + "\n".join(texts)
        generated = worker.generate(prompt, 16)
        verdict = worker.entailment(texts[0], [texts[0]])
        require(len(scores) == 2 and all(isfinite(x) for x in scores) and len(verdict) == 1 and 0 <= verdict[0] <= 1
                and generated["cuda_stream_ns"] > 0 and generated["peak_gpu_bytes"] > 0
                and 0 < generated["output_tokens"] <= 16, "incomplete GPU callback evidence")
        timings.append(dict(mode=mode, elapsed_ns=monotonic_ns() - start, pairs=2, reader_calls=1, verifications=1,
                            cuda_ns=generated["cuda_stream_ns"], peak_gpu_bytes=generated["peak_gpu_bytes"],
                            output_tokens=generated["output_tokens"], result_sha256=hash_json([scores, generated["text"], verdict])))
    return dict(runtime=worker.provenance["runtime"], startup_seconds=worker.start_seconds, samples=timings,
                index_sha256=file_hash(cache), index_bytes=cache.stat().st_size, compute=dict(worker.compute))


def sample_gpu(stop, samples):
    import subprocess

    while not stop.is_set():
        try:
            fields = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
                timeout=3, text=True, stderr=subprocess.DEVNULL)
            utilization, used = map(int, fields.strip().split(","))
            if 0 <= utilization <= 100 and used >= 0:
                samples.append((utilization, used))
        except (OSError, ValueError, subprocess.SubprocessError):
            return
        stop.wait(2)


def probe(config, folder):
    from threading import Event, Thread

    args = runtime(config)
    data = sample(config)
    stop, samples = Event(), []
    thread = Thread(target=sample_gpu, args=(stop, samples), daemon=True)
    thread.start()
    try:
        with Worker(args.worker_python, project_root() / "tools/model_worker.py", args.models, folder / "model.log", "cuda") as worker:
            result = exercise(worker, data, folder)
            result["model_sha256"] = worker.provenance["manifest_sha256"]
    finally:
        stop.set()
        thread.join(timeout=4)
    return result | dict(gpu_samples=len(samples), peak_device_mib=max((m for _, m in samples), default=None),
                         mean_gpu_percent=sum(u for u, _ in samples) / len(samples) if samples else None)


def recovery(folder):
    from .quick_process import NS, parent_deadline, run_owned
    from .split_receipts import Reservations

    # Exercise only synthetic custody. No production allocation, authority or input is accepted.
    identity = dict(host=hash_json("synthetic-host"), purpose="vm-qualification-v1")
    genesis = Reservations.genesis(identity)
    custody = folder / "synthetic-custody"
    custody.mkdir()
    write_json(custody / "000000000.json", genesis)
    ledger = Reservations(custody, identity, hash_json(genesis))
    work = hash_json("non-scientific-stall")
    checkpoint = folder / "checkpoint.json"
    log = folder / "stall.log"
    usage = {}
    deadline = parent_deadline(monotonic_ns() + 15 * NS)
    command = [sys.executable, "-I", "-c",
               "from pathlib import Path; import time,sys; Path(sys.argv[1]).write_bytes(b'{}'); time.sleep(60)",
               str(checkpoint)]
    first = ledger.start(work, 15, False)
    code = run_owned(command, deadline, log, usage=usage,
                     cancelled=lambda: checkpoint.is_file() and checkpoint.stat().st_size == 2)
    require(code is None and checkpoint.read_bytes() == b"{}" and usage["remaining_job_processes"] == 0,
            "controlled stall or cleanup failed")
    marker = file_hash(checkpoint)
    ledger.append("terminal", work=work, attempt=first["attempt"], state="interrupted", returncode=124,
                  evidence_sha256=marker, budget_ms=15000)
    retained = ledger.head
    ledger = Reservations(custody, identity, retained)
    second = ledger.start(work, 15, True, checkpoint=marker)
    restart = {}
    code = run_owned([sys.executable, "-I", "-c",
                      "from pathlib import Path; import sys; sys.exit(Path(sys.argv[1]).read_bytes()!=b'{}')",
                      str(checkpoint)], parent_deadline(monotonic_ns() + 15 * NS), log, usage=restart)
    require(code == 0 and file_hash(checkpoint) == marker and restart["remaining_job_processes"] == 0,
            "synthetic restart did not preserve the checkpoint")
    ledger.append("terminal", work=work, attempt=second["attempt"], state="complete", returncode=0,
                  evidence_sha256=marker, budget_ms=15000)
    # A deliberately impossible reservation has no dispatch. Only this synthetic grant permits retry.
    from .quick_process import whole_unit_admission

    key = hash_json("synthetic-zero-exposure")
    trial = ledger.start(key, 1, False)
    evidence = whole_unit_admission(key, now_ns=0, authorized_stop_ns=NS, effective_stop_ns=NS,
                                    components_ns={"work": 2 * NS})
    require(not evidence["admitted"], "expected a zero-exposure deferral")
    ledger.append("terminal", work=key, attempt=trial["attempt"], state="deferred", returncode=3,
                  evidence_sha256=hash_json(evidence), budget_ms=1000)
    ledger.append("retry", approval=dict(schema=1, kind="split-retry", identity=identity, head_sha256=ledger.head,
                  work=key, attempt=trial["attempt"], evidence_sha256=hash_json(evidence), remaining_ms=3000,
                  grant={"synthetic": True}, approver=hash_json("simulated-independent-actor")))
    retried = ledger.start(key, 3, False)
    retry = whole_unit_admission(key, now_ns=0, authorized_stop_ns=3 * NS, effective_stop_ns=3 * NS,
                                 components_ns={"work": 2 * NS})
    require(retry["admitted"] and retried["retry_from"] == trial["attempt"], "unexpected retry scope")
    ledger.append("terminal", work=key, attempt=retried["attempt"], state="complete", returncode=0,
                  evidence_sha256=hash_json(retry), budget_ms=3000)
    replay = Reservations(custody, identity, ledger.head)
    return dict(checkpoint_sha256=marker, retained_head=retained, head_sha256=replay.head,
                stall=usage, restart=restart, retries=1, mode="synthetic-process-restart")


def pack(source, archive, limit):
    from .research_archive import write_archive

    paths = {}
    for path in source.rglob("*"):
        require(not path.is_symlink() and not path.is_junction(), "linked rehearsal payload")
        if path.is_file():
            paths[path.relative_to(source).as_posix()] = path
    return write_archive(archive, "00000000-000000-" + hash_json(sorted(paths))[:8], paths, limit)


def check(stage, config, folder):
    demo = config["offline_demo"]
    if stage == "environment":
        if demo:
            abi = native_probe(None, project_root())
            return dict(installation=hash_json(["simulated", config["side"]]), runtime_sha256=hash_json("demo"),
                        abi_sha256=abi["sha256"], simulated=True)
        return environment(config)
    if stage == "storage":
        return storage(config, folder, demo)
    if stage == "worker":
        if demo:
            return dict(simulated=True, samples=[], reason="no hardware or inference in offline demonstration")
        return probe(config, folder)
    if stage == "science":
        from .vm_science import capture

        target = folder / "paired"
        target.mkdir()
        return capture(target, config["side"], None if demo else config["library"])
    if stage == "recovery":
        return recovery(folder)
    if stage == "exchange":
        from .research_archive import import_archive
        from .vm_science import verify

        source = folder.parent / config["_science"] / "paired"
        archive = folder / "rehearsal.zip"
        pack(source, archive, config['minimum_free_bytes'])
        restored, _ = import_archive(archive, file_hash(archive), folder / "restore", config["minimum_free_bytes"])
        require(verify(restored, config["side"]) == verify(source, config["side"]), "restored scores differ")
        return dict(archive_sha256=file_hash(archive), size=archive.stat().st_size, restored=True)
    require(stage == "cleanup", "unknown rehearsal stage")
    return dict(available_bytes=storage_probe(folder)["available_bytes"], inspected=True)


def main():
    from .paired_inventory import durable_json
    from .quick_process import PARENT_STOP
    from .split_progress import publish

    stage, config_path, pin, out, side, science, expected_runtime = sys.argv[1:]
    config = read_json(Path(config_path).read_bytes())
    config["session"].setdefault("limit_seconds", 3600)
    require(hash_json(config) == pin and config["side"] == side and PARENT_STOP in os.environ
            and type(config["offline_demo"]) is bool, "unbound VM check")
    folder = Path(out)
    publish("setup", completed=0, total=1, unit="groups")
    if not config["offline_demo"] and stage in {"worker", "science", "cleanup"}:
        require(environment(config)["runtime_sha256"] == expected_runtime, "VM runtime changed after environment check")
    result = check(stage, config | {"_science": science}, folder)
    if stage != "environment":
        result["runtime_sha256"] = expected_runtime
    result["volume"] = hash_json(folder.stat().st_dev)
    result["payload_bytes"] = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    durable_json(folder / "status.json", dict(stage=stage, side=side, config_sha256=pin,
                                              evidence_class="qualification-only", result=result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
