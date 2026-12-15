"""Exercise provisioning, both VM entry points and the standalone worker without downloads."""
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from prima_act.benchmarks import bootstrap_data, provision, vm_checks
from prima_act.benchmarks.data import file_hash
from prima_act.wire import digest, encode, read_json


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cache(tmp_path, monkeypatch):
    def download(root, directory, repo, revision):
        folder = root / directory
        folder.mkdir(exist_ok=True)
        files = {}
        for name in ("config.json", "tokenizer_config.json", "model.safetensors"):
            path = folder / name
            path.write_bytes(encode([repo, revision, name]))
            files[name] = file_hash(path)
        return files

    monkeypatch.setattr(provision, "model_files", download)
    return tmp_path / "models Δ"


def live_check(monkeypatch, path):
    # Substitute the machine and DLL only. Run the real VM environment validator.
    hardware = dict(gpu=[dict(name="NVIDIA L4", total_mib=23000, driver="test")],
                    logical_processors=8, ram_total_bytes=32 * 1024**3)
    monkeypatch.setattr(vm_checks, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(vm_checks, "sys", SimpleNamespace(version_info=(3, 14)))
    monkeypatch.setattr(vm_checks, "host_identity", lambda args: dict(
        hardware=hardware, installation_sha256="host", source_revision="revision", source_tree="tree",
        assets=dict(library="dll", models=file_hash(args.models)), controller={}, worker={}))
    monkeypatch.setattr(vm_checks, "native_probe", lambda library, root: dict(path=str(library), sha256="dll"))
    return vm_checks.environment(dict(models=path, worker_python=sys.executable, library=path.parent / "native.dll"))


def legacy(path):
    manifest = read_json(path.read_bytes())
    for role in ("verifier", "reranker"):
        manifest["models"][role]["device"] = "cpu"
    raw = encode(manifest) + b"\n"
    path.write_bytes(raw)
    return raw


def test_setup_to_vm_and_offline_migration(cache, monkeypatch):
    with pytest.raises(ValueError, match="offline cache"):
        bootstrap_data.model_files(cache, "cuda", True)
    path = bootstrap_data.model_files(cache, "cuda", False)
    alternate = provision.acquire_alternate(cache, "cuda")
    cpu = bootstrap_data.model_files(cache, "cpu", False)
    assert all(spec["device"] == "cpu" for spec in read_json(cpu.read_bytes())["models"].values())
    assert live_check(monkeypatch, path)["model_sha256"] == file_hash(path)
    pristine = {p: p.read_bytes() for p in (path, alternate, cpu)}
    originals = {p: legacy(p) for p in (path, alternate)}
    monkeypatch.setattr(provision, "model_files", lambda *_: pytest.fail("cached setup downloaded weights"))
    with pytest.raises(ValueError, match="placement"):
        live_check(monkeypatch, path)
    with pytest.raises(ValueError, match="placement"):
        provision.acquire_models(cache, "cuda", offline=True, migrate=False)
    for offline in (True, False):
        assert bootstrap_data.model_files(cache, "cuda", offline) == path
        assert bootstrap_data.model_files(cache, "cpu", offline) == cpu
        assert all(p.read_bytes() == data for p, data in pristine.items())
    assert sorted(p.read_bytes() for p in cache.glob("*.bak")) == sorted(originals.values())
    assert live_check(monkeypatch, path)["model_sha256"] != digest(originals[path])


@pytest.mark.parametrize("role,key,value", [
    ("encoder", "device", "cuda"), ("encoder", "dtype", "float16"), ("reader", "device", "cpu"),
    ("reader", "quantization", "fp4"), ("reranker", "device", None), ("verifier", "device", "cpu"),
])
def test_incompatible_settings_are_never_silently_repaired(cache, monkeypatch, role, key, value):
    path = bootstrap_data.model_files(cache, "cuda", False)
    manifest = read_json(path.read_bytes())
    spec = manifest["models"][role]
    if value is None:
        del spec[key]
    else:
        spec[key] = value
    raw = encode(manifest)
    path.write_bytes(raw)
    with pytest.raises(ValueError, match=role):
        live_check(monkeypatch, path)
    with pytest.raises(ValueError, match=role):
        bootstrap_data.model_files(cache, "cuda", True)
    assert path.read_bytes() == raw and not list(cache.glob("*.bak"))


def test_corrupt_legacy_cache_is_untouched(cache):
    path = bootstrap_data.model_files(cache, "cuda", False)
    raw = legacy(path)
    (cache / "verifier/model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        bootstrap_data.model_files(cache, "cuda", False)
    assert path.read_bytes() == raw and not list(cache.glob("*.bak"))


def test_worker_rejects_effective_offload_and_precision_changes(cache, monkeypatch):
    path = bootstrap_data.model_files(cache, "cuda", False)
    cpu, gpu = SimpleNamespace(type="cpu"), SimpleNamespace(type="cuda")
    weight = SimpleNamespace(device=cpu, dtype="float32")
    state = SimpleNamespace(quant_type="nf4")
    buffer = SimpleNamespace(device=gpu)
    model = SimpleNamespace(parameters=lambda: [weight], buffers=lambda: [buffer], is_loaded_in_4bit=True)
    model.to = lambda device: model  # Simulate a loader that ignores its target.
    model.eval = lambda: model
    loader = SimpleNamespace(from_pretrained=lambda *a, **kw: model)
    fake = SimpleNamespace(AutoModel=loader, AutoModelForCausalLM=loader, AutoModelForSequenceClassification=loader,
                           AutoTokenizer=object, BitsAndBytesConfig=lambda **kw: kw, StoppingCriteria=object)
    monkeypatch.setitem(sys.modules, "transformers", fake)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True),
                        set_num_threads=lambda n: None, float32="float32", float16="float16", bfloat16="bfloat16"))
    worker = runpy.run_path(str(ROOT / "tools/model_worker.py"))["Models"](path, "cuda")
    worker.tokenizing = lambda role: None
    worker.reader_tokens = lambda: None
    for role in ("reranker", "verifier"):
        with pytest.raises(ValueError, match=role):
            worker.load(role, loader)
    with pytest.raises(ValueError, match="encoder"):
        worker.load("encoder", loader)
    buffer.device = cpu
    weight.dtype = "float16"
    with pytest.raises(ValueError, match="float32"):
        worker.load("encoder", loader)
    weight.device = buffer.device = gpu
    with pytest.raises(ValueError, match="NF4"):
        worker.load("reader", loader)
    weight.quant_state = state
    assert worker.load("reader", loader)[1] is model
    assert set(worker.loaded) == {"reader"}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell launchers")
def test_both_live_plans_check_staged_setup_before_launch(cache, tmp_path):
    path = bootstrap_data.model_files(cache, "cuda", False)
    config = read_json((ROOT / "configs/vm-qualification.example.json").read_bytes())
    config["models"] = str(path)
    for side in "AB":
        private = tmp_path / f"{side} config.json"
        private.write_bytes(encode(config | {"side": side}))
        command = [shutil.which("powershell"), "-NoProfile", "-File", str(ROOT / f"Run-PrimaAct-{side}.ps1"),
                   "-ControllerPython", sys.executable, "-Profile", "vm-qualification-v1", "-Mode", "Plan",
                   "-Config", str(private), "-ProgressMode", "Off"]
        result = subprocess.run(command, capture_output=True, timeout=25)
        assert result.returncode == 0 and read_json(result.stdout)["side"] == side, result.stderr
        old = legacy(path)
        refused = subprocess.run(command, capture_output=True, timeout=25)
        assert refused.returncode == 2 and b"reranker" in refused.stderr + refused.stdout
        assert path.read_bytes() == old
        bootstrap_data.model_files(cache, "cuda", True)
