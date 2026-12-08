"""Verify external execution commitments and their retained output files."""
import os
from pathlib import Path
import re
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .data import file_hash
from .quick_process import replace_pending


PIN = re.compile(r"[0-9a-f]{64}")
SESSION = re.compile(r"[0-9a-f]{32}")


def durable_json(path, value):
    temporary = path.with_name(f".{uuid4().hex}.tmp")
    with temporary.open("xb") as stream:
        stream.write(encode(value))
        stream.flush()
        os.fsync(stream.fileno())
    replace_pending(temporary, path)


def path_pair(out, anchor):
    require(anchor is not None, "paired execution requires its independently retained anchor directory")
    output, ledger = out.resolve(), anchor.resolve()
    require(not any(a.is_relative_to(b) for a, b in ((output, ledger), (ledger, output))),
            "execution anchor and mutable run directory must be separate")
    return output, ledger


def output_inventory(out):
    files = {}
    for name in ("grid.json", "measurement.json", "executions", "b"):
        root = out / name
        for path in (root, *root.rglob("*")) if root.is_dir() else (root,):
            require(not path.is_symlink() and not path.is_junction(), "linked path in paired execution inventory")
            if path.is_file():
                files[path.relative_to(out).as_posix()] = file_hash(path)
    require(len({name.casefold() for name in files}) == len(files), "case-colliding paired execution path")
    return files


class ExecutionInventory:
    def __init__(self, root, identity, trusted_head):
        self.root = Path(root)
        self.identity = identity
        self.head = None
        self.length = 0
        self.active = None
        self.sessions = {}
        self.spent_ns = 0
        self.files = None
        self.closure = None
        require(type(trusted_head) is str and PIN.fullmatch(trusted_head),
                "paired execution needs the head digest independently retained by the custodian")
        for index, path in enumerate(sorted(self.root.glob("*.json"))):
            require(path.name == self.filename(index) and not path.is_symlink(), "execution anchor sequence has a gap or fork")
            raw = path.read_bytes()
            row = read_json(raw)
            require(raw == encode(row), "noncanonical execution anchor event")
            self.apply(row)
        require(self.head == trusted_head, "execution anchor differs from the trusted checkpoint (rollback, truncation, or fork)")

    @staticmethod
    def filename(index):
        return f"{index:09d}.json"

    @classmethod
    def initialize(cls, root, identity, files):
        initial = dict(schema=1, sequence=0, prior=None, kind="genesis", identity=identity, files=files)
        path = root / cls.filename(0)
        require(not path.exists() and not list(root.glob("*.json")), "execution anchor already initialized")
        durable_json(path, initial)
        return digest(encode(initial))

    def apply(self, row):
        require(row["schema"] == 1 and row["sequence"] == self.length and row["prior"] == self.head,
                "execution anchor chain is inconsistent")
        require(self.closure is None, "execution anchor contains work after scoring closure")
        kind = row["kind"]
        if self.length == 0:
            require(kind == "genesis" and row["identity"] == self.identity, "execution anchor study identity changed")
            self.files = row["files"]
        elif kind == "start":
            session = row["receipt"]["session"]
            seconds = row["receipt"]["seconds"]
            require(self.active is None and SESSION.fullmatch(session) and session not in self.sessions
                    and row["receipt"]["grid_sha256"] == self.identity["grid_sha256"]
                    and row["receipt"]["approval_sha256"] == self.identity["approval_sha256"]
                    and type(seconds) is int and seconds > 0 and row["prior_spent_ns"] == self.spent_ns
                    and self.spent_ns + seconds * 1_000_000_000 <= self.identity["maximum_ns"],
                    "execution start conflicts with its approved cumulative wall or identity")
            self.active = row["receipt"]
        elif kind == "terminal":
            receipt = row["receipt"]
            elapsed = receipt["elapsed_ns"]
            session = receipt["session"]
            require(self.active is not None and all(receipt.get(key) == value for key, value in self.active.items())
                    and type(elapsed) is int and elapsed >= 0 and "exit_code" in receipt
                    and (receipt["exit_code"] is None or type(receipt["exit_code"]) is int),
                    "execution terminal does not match its reserved session")
            local = f"executions/{session}.json"
            require(row["files"].get(local) == digest(encode(receipt))
                    and all(row["files"].get(path) == pin for path, pin in self.files.items()),
                    "execution terminal omitted or replaced retained evidence")
            self.sessions[session] = receipt
            self.spent_ns += elapsed
            self.files = row["files"]
            self.active = None
        elif kind == "close":
            require(self.active is None and PIN.fullmatch(row["truth_sha256"]), "cannot close an active or unbound execution inventory")
            self.closure = row
        else:
            raise ValueError("unexpected execution anchor event")
        self.length += 1
        self.head = digest(encode(row))

    def append(self, kind, **fields):
        row = dict(schema=1, sequence=self.length, prior=self.head, kind=kind, **fields)
        path = self.root / self.filename(self.length)
        require(not path.exists(), "concurrent execution anchor writer or fork")
        self.apply(row)
        durable_json(path, row)
        return self.head

    def verify(self, out):
        require(self.active is None, "execution remains active or was interrupted before inventory commitment; reserved wall cannot be reused")
        require(output_inventory(out) == self.files, "execution inventory changed: missing, altered, or orphaned evidence")
        require(self.spent_ns <= self.identity["maximum_ns"], "execution exceeded the approved cumulative wall")
