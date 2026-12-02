"""Canonical UTF-8 and immutable source records shared by run and audit."""
from dataclasses import dataclass
import hashlib
import json
from math import isfinite

COST_UNITS = dict(pairs="physical fixture scorer pairs",
                  confirmation="simulated verifier work and wire bytes",
                  prompt="pinned tokenizer model tokens")

def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def finite_number(value, field):
    try:
        if type(value) in (int, float) and isfinite(value):
            return float(value)
    except OverflowError:
        pass
    raise ValueError(f"{field} must be a finite number")


def unique_keys(items):
    value = {}
    for key, field in items:
        require(key not in value, f"duplicate JSON key: {key}")
        value[key] = field
    return value


def read_json(data):
    return json.loads(data, object_pairs_hook=unique_keys)


@dataclass(frozen=True)
class Record:
    id: int
    revision: int
    text: str
    sha256: str

    def __post_init__(self):
        require(type(self.id) is int and 1 <= self.id <= 100, "invalid source ID")
        require(type(self.revision) is int and self.revision > 0, "invalid source revision")
        require(isinstance(self.text, str) and self.text, "invalid source text")
        require(self.sha256 == digest(self.text.encode("utf-8")), "invalid source hash")


def answer(request, frontier, value, citations):
    return encode(dict(schema=1, request=request, frontier=frontier, answer=value,
                       citations=citations, offsets="unicode_code_point", encoding="utf-8"))
