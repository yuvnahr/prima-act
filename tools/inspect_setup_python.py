"""Check an actual Windows interpreter and dependency lock without imports from src."""
from importlib import metadata
import json
from pathlib import Path
import struct
import sys


def packages(lock):
    for line in lock.read_text(encoding="utf-8").splitlines():
        if line.startswith("-r "):
            yield from packages(lock.parent / line[3:])
        elif line and not line.startswith("#"):
            yield tuple(line.split("==", 1))


minor, *locks = sys.argv[1:]
assert sys.implementation.name == "cpython" and sys.version_info[:2] == (3, int(minor))
assert sys.platform == "win32" and struct.calcsize("P") == 8
versions = {}
if locks:
    lock, *torch_version = locks
    for name, expected in [*packages(Path(lock)), *[("torch", v) for v in torch_version]]:
        versions[name] = metadata.version(name)
        assert versions[name] == expected, f"{name} is {versions[name]}, expected {expected}"
    if torch_version:
        import accelerate
        import bitsandbytes
        import sentencepiece
        import torch
        import transformers

        if torch_version[0].endswith("+cu126"):
            assert torch.cuda.is_available(), "installed NVIDIA driver does not expose CUDA for the pinned worker"
    else:
        import matplotlib
        import pyarrow
        import pytest
        import tokenizers

print(json.dumps(dict(version=sys.version.split()[0], executable=sys.executable, packages=versions)))
