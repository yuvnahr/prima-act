"""Local inference subprocess. Install the pinned worker environment separately."""
import json
from pathlib import Path
import sys
from time import perf_counter

import torch
from transformers import AutoModel, AutoModelForCausalLM, AutoModelForSequenceClassification, AutoTokenizer, StoppingCriteria
import transformers


class Models:
    def __init__(self, manifest, device):
        self.root = manifest.parent
        self.spec = json.loads(manifest.read_bytes())
        if device not in {"cpu", "cuda"} or device == "cuda" and not torch.cuda.is_available():
            raise ValueError(f"worker device unavailable: {device}")
        self.device = device
        self.loaded, self.vectors = {}, {}
        self.reader_tokenizer = None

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
            model = auto_class.from_pretrained(self.root / spec["directory"], local_files_only=True,
                                              dtype=dtype, use_safetensors=True).eval().to(self.device)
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
                              padding=True, truncation=True, max_length=spec["max_length"]).to(self.device)
            values = model(**batch).last_hidden_state[:, 0].float()
            vectors.extend(torch.nn.functional.normalize(values, dim=-1).cpu())
        return vectors

    def index(self, texts):
        self.vectors.update(zip(texts, self.encode(list(texts.values())), strict=True))
        return len(texts)

    def rank(self, question, indices, k):
        prefix = self.spec["models"]["encoder"]["query_prefix"]
        vector, = self.encode([prefix + question])
        scores = (torch.stack([self.vectors[key] for key in indices]) @ vector).tolist()
        ranked = sorted(range(len(scores)), key=lambda index: (-scores[index], index))[:k]
        return [[i, scores[i]] for i in ranked]

    def classification(self, role, first, second):
        tokenizer, model, spec = self.load(role, AutoModelForSequenceClassification)
        batch = tokenizer(first, second, return_tensors="pt", padding=True, truncation=True,
                          max_length=spec["max_length"]).to(self.device)
        return model(**batch).logits.float().cpu()

    def rerank(self, question, texts):
        return self.classification("reranker", [question] * len(texts), texts).flatten().tolist()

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

    def generate(self, prompt, max_new_tokens):
        tokenizer, model, spec = self.load("reader", AutoModelForCausalLM)
        ids = self.reader_ids(prompt, "pt").to(self.device)
        before = perf_counter()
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
        self.sync()
        elapsed = perf_counter() - before
        generated = output[0, ids.shape[-1]:]
        prefill = (marker.first - before) if marker.first is not None else elapsed
        return dict(text=tokenizer.decode(generated, skip_special_tokens=True), input_tokens=ids.shape[-1],
                    output_tokens=len(generated), generation_seconds=elapsed, time_to_first_token_seconds=prefill,
                    decode_seconds=elapsed - prefill,
                    peak_gpu_bytes=torch.cuda.max_memory_allocated() if self.device == "cuda" else None)


def main():
    models = Models(Path(sys.argv[1]), sys.argv[2])
    operations = {name: getattr(models, name) for name in
                  ("profile", "reset", "index", "rank", "rerank", "entailment", "count", "generate")}
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            operation = operations[request.pop("op")]
            with torch.inference_mode():
                result = operation(**request)
                models.sync()
            response = dict(result=result)
        except Exception as exc:
            response = dict(error=f"{type(exc).__name__}: {exc}")
        print(json.dumps(response, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
