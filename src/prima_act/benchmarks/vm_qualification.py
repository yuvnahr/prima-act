"""Time and evidence boundary for the short, non-production Windows rehearsal."""
from pathlib import Path
import re
from time import monotonic_ns, time_ns

from ..wire import read_json, require
from .quick_process import NS, parent_deadline, utc_stop_ns
from .split_inventory import hash_json


PROFILE = "vm-qualification-v1"
STAGES = (("environment", 300), ("storage", 300), ("worker", 900), ("science", 600),
          ("recovery", 600), ("exchange", 600), ("cleanup", 300))


def plan(session, side):
    require(session.keys() == {"schema", "study", "start_utc", "limit_seconds", "skew_ms"}
            and type(session["schema"]) is int and session["schema"] == 1
            and re.fullmatch(r"vm-qualification-[a-zA-Z0-9_-]{1,80}", session["study"])
            and side in ("A", "B"), "invalid VM qualification session")
    seconds, skew = session["limit_seconds"], session["skew_ms"]
    require(type(seconds) is int and 1 <= seconds <= 7200 and type(skew) is int and 0 <= skew <= 5000,
            "qualification needs 1 to 7200 seconds and a measured clock uncertainty up to 5000 ms")
    start = utc_stop_ns(session["start_utc"])
    stages = [dict(number=i, global_number=i * 2 - (side == "A"), name=name, ceiling_seconds=cap)
              for i, (name, cap) in enumerate(STAGES, 1)]
    return dict(profile=PROFILE, side=side, session_sha256=hash_json(session), limit_seconds=seconds,
                start_utc_ns=start, cutoff_utc_ns=start + seconds * NS, stages=stages, protected_authorized=False,
                prerequisites=["OS and driver", "controller and worker environments", "local authorized sample assets"])


class Window:
    def __init__(self, session, entered, *, prior=None, provider_ns=None, clock=monotonic_ns, wall=time_ns):
        self.session = session
        spec = plan(session, "A")
        self.pin = spec["session_sha256"]
        self.start = spec["start_utc_ns"]
        self.stop = spec["cutoff_utc_ns"]
        self.clock, self.wall = clock, wall
        self.skew = session["skew_ms"] * 1_000_000
        now = clock()
        utc = wall()
        require(0 <= entered <= now, "invalid monotonic wrapper clock")
        used = 0
        if prior is not None:
            require(prior["session_sha256"] == self.pin, "different qualification window")
            require(utc >= prior["observed_utc_ns"], "clock rollback since the retained checkpoint")
            self.stop = min(self.stop, prior["cutoff_utc_ns"])
            used = prior["consumed_ns"]
        require(utc - self.skew >= self.start, "shared session has not started or clock skew is too large")
        if provider_ns is not None:
            self.stop = min(self.stop, provider_ns)
        self.deadline = parent_deadline(min(entered + self.stop - self.start - used - self.skew,
                                            now + self.stop - utc - self.skew))
        self.observed = utc

    def remaining(self):
        now, utc = self.clock(), self.wall()
        require(utc >= self.observed, "qualification clock moved backwards")
        self.observed = utc
        self.deadline = min(self.deadline, now + self.stop - utc - self.skew)
        return max(0, self.deadline - now)

    def snapshot(self):
        left = self.remaining()
        return dict(session_sha256=self.pin, observed_utc_ns=self.observed, cutoff_utc_ns=self.stop,
                    consumed_ns=max(0, self.stop - self.start - self.skew - left))


def dispatch(root, side, args, entered):
    from .split_campaign import emit

    config = read_json(Path(args["Config"]).read_bytes())
    session = config["session"]
    spec = plan(session, side)
    require(args.get("BudgetSeconds", min(3600, spec["limit_seconds"])) == spec["limit_seconds"],
            "budget must match the shared window, specify extended time explicitly before launch")
    if args["Mode"] == "Plan":
        return emit(spec, args.get("Destination"))
    raise ValueError("unsupported VM qualification operation")
