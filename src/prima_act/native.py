"""Synchronous ctypes bridge. Python retains callback objects through each call."""
import ctypes as c
import os
from pathlib import Path

from .wire import finite_number, require

WIRE_CAP = 4096
C_INT_MAX = 2 ** (8 * c.sizeof(c.c_int) - 1) - 1
SIZE_MAX = 2 ** (8 * c.sizeof(c.c_size_t)) - 1
UINT64_MAX = 2**64 - 1
MAX_TICK = 1_000_000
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


def integer(value, lower, upper, field):
    require(type(value) is int and lower <= value <= upper,
            f"{field} must be an integer in [{lower}, {upper}]")
    return value


def flag(value, field):
    if type(value) is bool:
        return int(value)
    return integer(value, 0, 1, field)


class Prefix(c.Structure):
    _fields_ = [(name, c.c_int) for name in ("paid", "target", "incomplete", "pool_complete", "ranked")]
    _fields_.append(("ids", c.c_int * 10))


class Usage(c.Structure):
    keys = ("work", "applications", "verifications", "primitives", "bytes")
    _fields_ = [(name, c.c_uint64) for name in keys]

    def as_dict(self):
        return {name: getattr(self, name) for name in self.keys}


SUPPLY = c.CFUNCTYPE(c.c_int, Usage, c.POINTER(Bytes))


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
                return integer(fn(*args), -C_INT_MAX - 1, C_INT_MAX, "callback result")
            except BaseException as exc:
                self.error = exc
                return -1
        return invoke


class Native:
    def __init__(self, path=None):
        if path is None:
            path = os.environ.get("PRIMA_NATIVE_LIBRARY")
        if path is None:
            from .project import project_root

            build = project_root() / "build"
            names = ("prima_act_native.dll", "libprima_act_native.dll",
                     "libprima_act_native.so", "libprima_act_native.dylib")
            path = next((folder / name for folder in (build / "Release", build)
                         for name in names if (folder / name).is_file()), None)
        if path is None:
            raise FileNotFoundError("Build the native library in build/ or set PRIMA_NATIVE_LIBRARY")
        self.path = Path(path).resolve()
        self.lib = c.CDLL(str(self.path))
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
        cap = integer(cap, 0, C_INT_MAX, "pair cap")
        ids = [integer(value, 0, C_INT_MAX, f"corpus ID at index {i}") for i, value in enumerate(ids)]
        dense = [finite_number(value, f"dense score at index {i}") for i, value in enumerate(dense)]
        threshold = finite_number(threshold, "retrieval threshold")
        callbacks = Callbacks()

        def fill(begin, count, logits):
            batch = list(scorer(begin, count))
            if len(batch) != count:
                raise ValueError("incorrect scorer batch length")
            for i, logit in enumerate(batch):
                logits[i] = finite_number(logit, f"scorer logit at index {begin + i}")
            return 0

        result = Prefix()
        self.check(self.lib.prima_prefix(
            (c.c_double * 100)(*dense), (c.c_int * 100)(*ids), threshold, cap,
            callbacks.wrap(SCORE, fill), c.byref(result)), callbacks)
        return dict(paid=result.paid, target=result.target, incomplete=bool(result.incomplete),
                    pool_complete=bool(result.pool_complete), ranking=list(result.ids[:result.ranked]))

    def confirm(self, initial, setup, proposals, diagnostics, finals, caps, recheck, verifier, *, supply=None):
        require(isinstance(caps, dict) and caps.keys() == set(Usage.keys), "expected all five confirmation caps")
        limits = {key: integer(caps[key], 0, UINT64_MAX, f"confirmation cap {key!r}") for key in Usage.keys}
        recheck = flag(recheck, "recheck")
        proposals = [(name, data, integer(target, 0, min(SIZE_MAX, len(diagnostics) - 1), "proposal target"))
                     for name, data, target in proposals]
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
            return integer(status, 0, 2, "verifier status (0=Pass, 1=Fail, 2=Blocked)")

        def applied(parent, candidate):
            applied_proposals.append(dict(parent=parent, candidate=candidate, observation_index=observations))
            return 0

        result = Confirmation()
        initial, setup = Bytes.view(initial), Bytes.view(setup)
        verify_cb = callbacks.wrap(VERIFY, observe)
        apply_cb = callbacks.wrap(APPLICATION, applied)
        if supply is None:
            status = self.lib.prima_confirm_trace(initial, setup, actions, len(actions), checks, len(checks),
                                                  gates, len(gates), Usage(**limits), recheck, verify_cb,
                                                  apply_cb, c.byref(result))
        else:
            require(not proposals, "lazy confirmation cannot preload proposals")
            retained = []

            def provide(spent, destination):
                candidate = supply(spent.as_dict())
                if candidate is None:
                    return 0
                retained.append(Bytes.view(candidate))
                destination[0] = retained[-1]
                return 1

            lazy = self.lib.prima_confirm_lazy_v2
            lazy.restype = c.c_int
            lazy.argtypes = (Bytes, Bytes, c.POINTER(Bytes), c.c_size_t, c.POINTER(Bytes), c.c_size_t, Usage,
                             c.c_int, VERIFY, APPLICATION, SUPPLY, c.POINTER(Confirmation))
            status = lazy(initial, setup, checks, len(checks), gates, len(gates), Usage(**limits), recheck,
                          verify_cb, apply_cb, callbacks.wrap(SUPPLY, provide), c.byref(result))
        self.check(status, callbacks)
        return dict(approved=bool(result.approved), exhausted=bool(result.exhausted),
                    selected=result.selected, reason=result.reason.decode(), used=result.used.as_dict(),
                    applied_proposals=applied_proposals)

    def schedule(self, demands, handler):
        times = []
        for i, demand in enumerate(demands):
            arrival = integer(demand["arrival"], 0, MAX_TICK, f"demand {i} arrival")
            deadline = integer(demand["deadline"], arrival, MAX_TICK, f"demand {i} deadline")
            times.append((arrival, deadline))
        callbacks = Callbacks()
        entries = (Demand * len(times))(*(Demand(*entry) for entry in times))
        output = (Publication * len(demands))()
        handle = self.lib.prima_create()
        if not handle:
            self.check(-1)

        def offer(event, delivered):
            if not handle:
                raise RuntimeError("native session is closed")
            event = integer(event, 1, C_INT_MAX, "event ID")
            delivered = flag(delivered, "delivered")
            accepted = c.c_int64()
            sequence = self.check(self.lib.prima_offer(handle, event, delivered, c.byref(accepted)))
            return sequence, accepted.value

        def deliver(sequence):
            if not handle:
                raise RuntimeError("native session is closed")
            sequence = integer(sequence, 1, SIZE_MAX, "delivery sequence")
            self.check(self.lib.prima_deliver(handle, sequence))

        def query(reader, frontier, time, destination, cap):
            wire = handler.query(reader, frontier, time)
            require(isinstance(wire, bytes), "query must return bytes")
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
