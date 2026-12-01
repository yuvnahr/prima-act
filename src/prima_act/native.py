"""Synchronous ctypes bridge. Python retains callback objects through each call."""
import ctypes as c
import os
from pathlib import Path

WIRE_CAP = 4096
SCORE = c.CFUNCTYPE(c.c_int, c.c_int, c.c_int, c.POINTER(c.c_double))
APPLY = c.CFUNCTYPE(c.c_int, c.c_int, c.c_size_t, c.c_int64)
QUERY = c.CFUNCTYPE(c.c_int, c.c_int, c.c_size_t, c.c_int64, c.c_void_p, c.c_size_t)
ENCODE = c.CFUNCTYPE(c.c_int, c.c_int, c.c_int64)
CHECK = c.CFUNCTYPE(c.c_int, c.c_int, c.c_size_t, c.c_size_t, c.c_int64, c.c_int, c.c_int)


class Bytes(c.Structure):
    _fields_ = [("data", c.c_void_p), ("size", c.c_size_t)]

    @classmethod
    def view(cls, data):
        buffer = c.create_string_buffer(data)
        return cls(c.cast(buffer, c.c_void_p), len(data))


VERIFY = c.CFUNCTYPE(c.c_int, Bytes, c.c_size_t, c.c_int)
APPLICATION = c.CFUNCTYPE(c.c_int, c.c_size_t, c.c_size_t)


class Prefix(c.Structure):
    _fields_ = [(name, c.c_int) for name in ("paid", "target", "incomplete", "pool_complete", "ranked")]
    _fields_.append(("ids", c.c_int * 10))


class Usage(c.Structure):
    keys = ("work", "applications", "verifications", "primitives", "bytes")
    _fields_ = [(name, c.c_uint64) for name in keys]

    def as_dict(self):
        return {name: getattr(self, name) for name in self.keys}


class Proposal(c.Structure):
    _fields_ = [("name", Bytes), ("candidate", Bytes), ("target", c.c_size_t)]


class Confirmation(c.Structure):
    _fields_ = [("approved", c.c_int), ("exhausted", c.c_int), ("selected", c.c_size_t),
                ("used", Usage), ("reason", c.c_char * 32)]


class Demand(c.Structure):
    _fields_ = [("arrival", c.c_int64), ("deadline", c.c_int64)]


class Publication(c.Structure):
    _fields_ = [("served", c.c_int), ("checked_at", c.c_int64), ("frontier", c.c_size_t),
                ("attempts", c.c_size_t), ("size", c.c_size_t), ("data", c.c_ubyte * WIRE_CAP)]


class Callbacks:
    def __init__(self):
        self.error = None

    def wrap(self, signature, fn):
        @signature
        def invoke(*args):
            try:
                return fn(*args)
            except BaseException as exc:
                self.error = exc
                return -1
        return invoke


class Native:
    def __init__(self, path=None):
        if path is None:
            path = os.environ.get("PRIMA_NATIVE_LIBRARY")
        if path is None:
            build = Path(__file__).resolve().parents[2] / "build"
            names = ("prima_act_native.dll", "libprima_act_native.dll",
                     "libprima_act_native.so", "libprima_act_native.dylib")
            path = next((folder / name for folder in (build / "Release", build)
                         for name in names if (folder / name).is_file()), None)
        if path is None:
            raise FileNotFoundError("Build the native library in build/ or set PRIMA_NATIVE_LIBRARY")
        self.lib = c.CDLL(str(Path(path).resolve()))
        signatures = {
            "error": (c.c_char_p,),
            "prefix": (c.c_int, c.POINTER(c.c_double), c.POINTER(c.c_int), c.c_double,
                       c.c_int, SCORE, c.POINTER(Prefix)),
            "confirm_trace": (c.c_int, Bytes, Bytes, c.POINTER(Proposal), c.c_size_t,
                              c.POINTER(Bytes), c.c_size_t, c.POINTER(Bytes), c.c_size_t,
                              Usage, c.c_int, VERIFY, APPLICATION, c.POINTER(Confirmation)),
            "create": (c.c_void_p,),
            "destroy": (None, c.c_void_p),
            "offer": (c.c_int64, c.c_void_p, c.c_int, c.c_int, c.POINTER(c.c_int64)),
            "deliver": (c.c_int, c.c_void_p, c.c_size_t),
            "schedule": (c.c_int, c.c_void_p, c.POINTER(Demand), c.c_size_t, APPLY,
                         QUERY, ENCODE, CHECK, c.POINTER(Publication)),
        }
        for name, (restype, *args) in signatures.items():
            fn = getattr(self.lib, "prima_" + name)
            fn.restype, fn.argtypes = restype, args

    def check(self, status, callbacks=None):
        if callbacks and callbacks.error is not None:
            raise callbacks.error
        if status < 0:
            raise RuntimeError(self.lib.prima_error().decode("utf-8", errors="replace"))
        return status

    def retrieve(self, dense, ids, threshold, cap, scorer):
        if len(dense) != 100 or len(ids) != 100:
            raise ValueError("PrefixRisk needs exactly 100 inputs")
        callbacks = Callbacks()

        def fill(begin, count, logits):
            batch = scorer(begin, count)
            if len(batch) != count:
                raise ValueError("incorrect scorer batch length")
            for i, logit in enumerate(batch):
                logits[i] = logit
            return 0

        result = Prefix()
        self.check(self.lib.prima_prefix(
            (c.c_double * 100)(*dense), (c.c_int * 100)(*ids), threshold, cap,
            callbacks.wrap(SCORE, fill), c.byref(result)), callbacks)
        return dict(paid=result.paid, target=result.target, incomplete=bool(result.incomplete),
                    pool_complete=bool(result.pool_complete), ranking=list(result.ids[:result.ranked]))

    def confirm(self, initial, setup, proposals, diagnostics, finals, caps, recheck, verifier):
        callbacks = Callbacks()
        actions = (Proposal * len(proposals))(
            *(Proposal(Bytes.view(name), Bytes.view(data), target) for name, data, target in proposals))
        checks = (Bytes * len(diagnostics))(*(Bytes.view(test) for test in diagnostics))
        gates = (Bytes * len(finals))(*(Bytes.view(test) for test in finals))
        observations = 0
        applied_proposals = []

        def observe(candidate, index, final):
            nonlocal observations
            status = verifier(c.string_at(candidate.data, candidate.size), index, bool(final))
            observations += 1
            return status

        def applied(parent, candidate):
            applied_proposals.append(dict(parent=parent, candidate=candidate, observation_index=observations))
            return 0

        result = Confirmation()
        self.check(self.lib.prima_confirm_trace(
            Bytes.view(initial), Bytes.view(setup), actions, len(actions), checks, len(checks),
            gates, len(gates), Usage(**caps), recheck, callbacks.wrap(VERIFY, observe),
            callbacks.wrap(APPLICATION, applied), c.byref(result)), callbacks)
        return dict(approved=bool(result.approved), exhausted=bool(result.exhausted),
                    selected=result.selected, reason=result.reason.decode(), used=result.used.as_dict(),
                    applied_proposals=applied_proposals)

    def schedule(self, demands, handler):
        callbacks = Callbacks()
        entries = (Demand * len(demands))(*(Demand(d["arrival"], d["deadline"]) for d in demands))
        output = (Publication * len(demands))()
        handle = self.lib.prima_create()
        if not handle:
            self.check(-1)

        def offer(event, delivered):
            if not handle:
                raise RuntimeError("native session is closed")
            accepted = c.c_int64()
            sequence = self.check(self.lib.prima_offer(handle, event, delivered, c.byref(accepted)))
            return sequence, accepted.value

        def deliver(sequence):
            if not handle:
                raise RuntimeError("native session is closed")
            self.check(self.lib.prima_deliver(handle, sequence))

        def query(reader, frontier, time, destination, cap):
            wire = handler.query(reader, frontier, time)
            if not wire:
                return 0
            if len(wire) > cap:
                raise ValueError("answer exceeds native wire bound")
            c.memmove(destination, wire, len(wire))
            return len(wire)

        try:
            handler.connect(offer, deliver)
            self.check(self.lib.prima_schedule(
                handle, entries, len(entries), callbacks.wrap(APPLY, handler.apply),
                callbacks.wrap(QUERY, query), callbacks.wrap(ENCODE, handler.encoding),
                callbacks.wrap(CHECK, handler.checked), output), callbacks)
            return [dict(served=bool(row.served), checked_at=row.checked_at, frontier=row.frontier,
                         attempts=row.attempts, wire=bytes(row.data[:row.size])) for row in output]
        finally:
            self.lib.prima_destroy(handle)
            handle = None
