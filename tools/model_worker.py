"""Local inference subprocess. Install the pinned worker environment separately."""
import json
from base64 import b64decode, b64encode
from pathlib import Path
from struct import pack
import sys
from time import perf_counter, process_time_ns

import torch
from transformers import (AutoModel, AutoModelForCausalLM, AutoModelForSequenceClassification, AutoTokenizer,
                          BitsAndBytesConfig, StoppingCriteria)
import transformers


def verify_loaded(role, model, device, dtype):
    """Reject silent offload or a loader ignoring the requested precision."""
    parameters = list(model.parameters())
    if not parameters or any(t.device.type != device for t in (*parameters, *model.buffers())):
        raise ValueError(f"{role} tensors must all reside on {device}")
    if role == "reader" and device == "cuda":
        states = [p.quant_state for p in parameters if getattr(p, "quant_state", None) is not None]
        if not getattr(model, "is_loaded_in_4bit", False) or not states or any(s.quant_type != "nf4" for s in states):
            raise ValueError("CUDA reader requires loaded NF4 weights")
    elif role != "reader" and any(p.dtype != dtype for p in parameters):
        raise ValueError(f"{role} weights must use {dtype}")


class Models:
    def __init__(self, manifest, device):
        self.root = manifest.parent
        self.spec = json.loads(manifest.read_bytes())
        if device not in {"cpu", "cuda"} or device == "cuda" and not torch.cuda.is_available():
            raise ValueError(f"worker device unavailable: {device}")
        self.device = device
        for role in ("encoder", "reranker", "reader", "verifier"):
            spec = self.spec["models"][role]
            target = "cpu" if role == "encoder" else device
            precision = "float16" if role == "reader" and device == "cuda" else "float32"
            if (spec.get("device") != target or spec.get("dtype") != precision
                    or spec.get("quantization") != ("bnb-nf4" if role == "reader" else None)):
                raise ValueError(f"invalid {role} placement for {device}. Rerun setup with the matching device")
        torch.set_num_threads(self.spec.get("cpu_threads", 4))
        self.loaded, self.vectors = {}, {}
        self.reader_tokenizer = None
        self.canonical_encoder = None

    def profile(self):
        return dict(python=sys.version, torch=torch.__version__, transformers=transformers.__version__,
                    cuda=torch.version.cuda, gpu=torch.cuda.get_device_name() if self.device == "cuda" else None,
                    memory_bytes=torch.cuda.get_device_properties(0).total_memory if self.device == "cuda" else None)

    def sync(self):
        if self.device == "cuda":
            torch.cuda.synchronize()

    def reset(self):
        self.loaded.clear()
        self.vectors.clear()
        self.reader_tokenizer = None
        self.canonical_encoder = None
        if self.device == "cuda":
            torch.cuda.empty_cache()
            torch.cuda.reset_peak_memory_stats()
        return True

    def tokenizing(self, role):
        model = self.spec["models"][role]
        tokenizer = AutoTokenizer.from_pretrained(self.root / model["directory"], local_files_only=True)
        tokenizer.truncation_side = model["truncation_side"]
        return tokenizer

    def load(self, role, auto_class):
        if role not in self.loaded:
            spec = self.spec["models"][role]
            if self.spec["placement"] == "one_model":
                self.loaded.clear()
                if self.device == "cuda":
                    torch.cuda.empty_cache()
            tokenizer = self.reader_tokens() if role == "reader" else self.tokenizing(role)
            dtype = {"float32": torch.float32, "float16": torch.float16, "bfloat16": torch.bfloat16}[spec["dtype"]]
            device = spec["device"]
            quantization = spec.get("quantization")
            options = {}
            if quantization == "bnb-nf4":
                options = dict(quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                               bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=dtype),
                               device_map={"": device})
            model = auto_class.from_pretrained(self.root / spec["directory"], local_files_only=True,
                                              dtype=dtype, use_safetensors=True, **options).eval()
            if not options:
                model = model.to(device)
            verify_loaded(role, model, device, dtype)
            self.loaded[role] = tokenizer, model, spec
        return self.loaded[role]

    def reader_tokens(self):
        if self.reader_tokenizer is None:
            self.reader_tokenizer = self.tokenizing("reader")
        return self.reader_tokenizer

    def encode(self, texts):
        tokenizer, model, spec = self.load("encoder", AutoModel)
        vectors = []
        for offset in range(0, len(texts), spec["batch_size"]):
            batch = tokenizer(texts[offset:offset + spec["batch_size"]], return_tensors="pt",
                              padding=True, truncation=True, max_length=spec["max_length"]).to(model.device)
            values = model(**batch).last_hidden_state[:, 0].float()
            vectors.extend(torch.nn.functional.normalize(values, dim=-1).cpu())
        return vectors

    def index(self, texts):
        self.vectors.update(zip(texts, self.encode(list(texts.values())), strict=True))
        return len(texts)

    def dense_index_profile(self):
        spec = self.spec["models"]["encoder"]
        config = json.loads((self.root / spec["directory"] / "config.json").read_bytes())
        if sys.byteorder != "little" or spec["device"] != "cpu" or spec["dtype"] != "float32":
            raise ValueError("BEIR index requires the pinned little-endian CPU float32 encoder")
        return dict(dimension=config["hidden_size"], batch_size=spec["batch_size"],
                    cpu=torch.backends.cpu.get_cpu_capability(), threads=torch.get_num_threads(),
                    torch_configuration=torch.__config__.show())

    def dump_index_vectors(self, ids, dimension):
        matrix = torch.stack([self.vectors[key] for key in ids])
        if tuple(matrix.shape) != (len(ids), dimension) or not torch.isfinite(matrix).all().item():
            raise ValueError("invalid dense index vector shape or values")
        return b64encode(pack(f"<{matrix.numel()}f", *matrix.flatten().tolist())).decode("ascii")

    def restore_index_vectors(self, ids, dimension, vectors):
        raw = b64decode(vectors, validate=True)
        if dimension <= 0 or len(raw) != 4 * len(ids) * dimension or len(set(ids)) != len(ids):
            raise ValueError("invalid dense index vector receipt")
        matrix = torch.frombuffer(bytearray(raw), dtype=torch.float32).reshape(len(ids), dimension)
        if not torch.isfinite(matrix).all().item():
            raise ValueError("nonfinite dense index vectors")
        self.vectors.update(zip(ids, matrix, strict=True))
        return len(ids)

    def canonical_encode(self, question=None, texts=()):
        spec = self.spec["models"]["encoder"]
        if spec.get("device", self.device) != "cpu" or spec["dtype"] != "float32" or spec.get("quantization"):
            raise ValueError("canonical encoder requires unquantized CPU float32")
        threads = torch.get_num_threads()
        deterministic = torch.are_deterministic_algorithms_enabled()
        warn_only = torch.is_deterministic_algorithms_warn_only_enabled()
        torch.set_num_threads(1)
        torch.use_deterministic_algorithms(True)
        try:
            if self.canonical_encoder is None:
                model = AutoModel.from_pretrained(self.root / spec["directory"], local_files_only=True,
                                                  dtype=torch.float32, use_safetensors=True,
                                                  attn_implementation="eager").to("cpu").eval()
                verify_loaded("encoder", model, "cpu", torch.float32)
                self.canonical_encoder = self.tokenizing("encoder"), model
            tokenizer, model = self.canonical_encoder
            encoded = []
            # Each text determines the shape of its own encoder call.
            inputs = [spec["query_prefix"] + question, *texts] if question is not None else texts
            with torch.backends.mkldnn.flags(enabled=False):
                for text in inputs:
                    batch = tokenizer([text], return_tensors="pt", padding=False, truncation=True,
                                      max_length=spec["max_length"])
                    values = model(**batch).last_hidden_state[0, 0].float()
                    vector = torch.nn.functional.normalize(values, dim=0).tolist()
                    encoded.append(b64encode(pack(f"<{len(vector)}f", *vector)).decode("ascii"))
            return encoded
        finally:
            torch.use_deterministic_algorithms(deterministic, warn_only=warn_only)
            torch.set_num_threads(threads)

    def retain(self, identities):
        self.vectors = {key: self.vectors[key] for key in identities if key in self.vectors}
        return len(self.vectors)

    def rank(self, question, indices, k):
        prefix = self.spec["models"]["encoder"]["query_prefix"]
        vector, = self.encode([prefix + question])
        scores = (torch.stack([self.vectors[key] for key in indices]) @ vector).tolist()
        ranked = sorted(range(len(scores)), key=lambda index: (-scores[index], index))[:k]
        return [[i, scores[i]] for i in ranked]

    def classification(self, role, first, second):
        tokenizer, model, spec = self.load(role, AutoModelForSequenceClassification)
        batch = tokenizer(first, second, return_tensors="pt", padding=True, truncation=True,
                          max_length=spec["max_length"]).to(model.device)
        return model(**batch).logits.float().cpu()

    def rerank(self, question, texts, details=False):
        questions = [question] * len(texts)
        scores = self.classification("reranker", questions, texts).flatten().tolist()
        if not details:
            return scores
        tokenizer, _, spec = self.loaded["reranker"]
        lengths = tokenizer(questions, texts, truncation=False, return_length=True)["length"]
        return dict(logits=scores, max_length=spec["max_length"], lengths=lengths)

    def entailment(self, premise, claims):
        logits = self.classification("verifier", [premise] * len(claims), claims)
        spec = self.spec["models"]["verifier"]
        return logits.softmax(dim=-1)[:, spec["entailment_index"]].tolist()

    def reader_ids(self, prompt, return_tensors=None):
        return self.reader_tokens().apply_chat_template([{"role": "user", "content": prompt}], tokenize=True,
                                                       add_generation_prompt=True, return_tensors=return_tensors,
                                                       return_dict=False)

    def count(self, prompt):
        return len(self.reader_ids(prompt))

    def generate(self, prompt, max_new_tokens, expected_ids=None):
        tokenizer, model, spec = self.load("reader", AutoModelForCausalLM)
        ids = self.reader_ids(prompt, "pt")
        if expected_ids is not None and ids[0].tolist() != expected_ids:
            raise ValueError("generated reader input differs from the bound token IDs")
        ids = ids.to(model.device)
        before = perf_counter()
        cuda_start = cuda_end = None
        if model.device.type == "cuda":
            cuda_start = torch.cuda.Event(enable_timing=True)
            cuda_end = torch.cuda.Event(enable_timing=True)
            cuda_start.record()
        if ids.shape[-1] + max_new_tokens > spec["max_length"]:
            raise ValueError("reader context exceeds frozen maximum")
        mask = torch.ones_like(ids)

        class FirstToken(StoppingCriteria):
            first = None

            def __call__(self, input_ids, scores, **kwargs):
                if self.first is None:
                    self_sync()
                    self.first = perf_counter()
                return torch.zeros(input_ids.shape[0], dtype=torch.bool, device=input_ids.device)

        self_sync = self.sync
        marker = FirstToken()
        output = model.generate(ids, attention_mask=mask, do_sample=False, max_new_tokens=max_new_tokens,
                                pad_token_id=tokenizer.eos_token_id, stopping_criteria=[marker])
        if cuda_end is not None:
            cuda_end.record()
        self.sync()
        elapsed = perf_counter() - before
        generated = output[0, ids.shape[-1]:]
        prefill = (marker.first - before) if marker.first is not None else elapsed
        eos = model.generation_config.eos_token_id
        eos = eos if isinstance(eos, list) else [eos]
        stop = ("eos" if len(generated) and generated[-1].item() in eos else
                "token_limit" if len(generated) == max_new_tokens else "other")
        return dict(text=tokenizer.decode(generated, skip_special_tokens=True), input_tokens=ids.shape[-1],
                    output_tokens=len(generated), stop=stop, generation_seconds=elapsed, time_to_first_token_seconds=prefill,
                    decode_seconds=elapsed - prefill,
                    cuda_stream_ns=round(cuda_start.elapsed_time(cuda_end) * 1_000_000) if cuda_start else 0,
                    peak_gpu_bytes=torch.cuda.max_memory_allocated() if self.device == "cuda" else None)


def main():
    models = Models(Path(sys.argv[1]), sys.argv[2])
    operations = {name: getattr(models, name) for name in
                  ("profile", "reset", "index", "retain", "rank", "rerank", "entailment", "count", "generate",
                   "reader_ids", "canonical_encode", "dense_index_profile", "dump_index_vectors", "restore_index_vectors")}
    for line in sys.stdin.buffer:
        name, cpu = None, process_time_ns()
        try:
            request = json.loads(line)
            name = request.pop("op")
            operation = operations[name]
            cpu = process_time_ns()
            with torch.inference_mode():
                result = operation(**request)
                models.sync()
            compute = {f"{name}_cpu_ns": process_time_ns() - cpu}
            if name == "generate":
                compute["reader_cuda_stream_ns"] = result["cuda_stream_ns"]
            response = dict(result=result, compute=compute)
        except Exception as exc:
            response = dict(error=f"{type(exc).__name__}: {exc}")
            if name == "canonical_encode":
                response["compute"] = {"canonical_encode_cpu_ns": process_time_ns() - cpu}
        print(json.dumps(response, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
