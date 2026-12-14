"""Redacted, read-only display state for the fixed-side benchmark launchers."""

from collections import Counter, deque
from datetime import datetime, timedelta, timezone
import os
import shutil
import sys
from threading import Event, Thread
from time import monotonic_ns

from ..wire import read_json, require
from .split_balance import ceil_div, prerequisites
from .split_inventory import pin
from .split_progress import replace
from .split_receipts import assigned, binding, canonical_work


SCHEMA = 1
NANO = 1_000_000_000
STAGES = {"setup", "capturing", "indexing", "timed subsets", "transfer", "audit", "sealing", "cleanup", "export"}
UNITS = {"blocks", "offers", "levels", "arm groups", "subsets", "corpora", "groups", "cells"}
PROFILE_BUCKET = {
    "setup": "startup_ms", "capturing": "work_ms", "indexing": "work_ms", "timed subsets": "work_ms",
    "transfer": "work_ms", "audit": "audit_ms", "sealing": "audit_ms", "cleanup": "cleanup_ms", "export": "export_ms",
}


def display_folder(out, custody, side):
    target = out.with_name(f"{out.name}.display-{side}")
    require(not target.is_symlink() and not target.is_junction(), "linked display directory")
    folder = target.resolve()
    require(all(not left.is_relative_to(right) for parent in (out, custody)
                for left, right in ((folder, parent), (parent, folder))), "display must be outside run and custody roots")
    return folder


def read_event(path, attempt, started, now):
    try:
        with path.open("rb") as stream:
            row = read_json(stream.read(2048))
        require(row["schema"] == SCHEMA and row["attempt"] == attempt and row["stage"] in STAGES
                and started <= row["updated_ns"] <= now, "unrelated progress event")
        if row["total"] is not None:
            require(row["unit"] in UNITS and all(type(row[key]) is int for key in ("total", "completed", "imported"))
                    and row["total"] > 0 and 0 <= row["imported"] <= row["completed"] <= row["total"],
                    "invalid unit counts")
        require(row["offers"] is None or type(row["offers"]) is int and row["offers"] >= 0, "invalid offer count")
        if row.get("weights") is not None:
            done, total, imported = row["weights"]
            require(all(type(value) is int for value in row["weights"]) and 0 <= imported <= done <= total
                    and total > 0, "invalid planned stage weights")
        return row
    except (OSError, ValueError, TypeError, KeyError):
        return None


def finish_at(now, remaining_ms):
    return (now.astimezone(timezone.utc) + timedelta(milliseconds=remaining_ms)).astimezone().isoformat(timespec="seconds")


def timetable(plan, side, latest=None, active=None, *, now=None):
    latest = latest or {}
    canonical = canonical_work(plan)
    units = plan["units"]
    owners = plan["feasibility"]["assignments"]
    schedule = {(owner, key) for key, sides in owners.items() for owner in sides}
    forecast = plan["feasibility"].get("forecast", {}).get("hosts", {}).get(side, {})
    if plan["gates"] and not plan["synthetic"]:
        forecast = {}
    queue = {entry["id"]: entry for entry in forecast.get("queue", ())}
    components = sorted(key for key in assigned(plan, side) if "component" in units[key]["coordinates"])
    capture = components[0] if components else None
    roots = {key: (capture if key in components else canonical[key]) for key in units}
    runnable = [key for key in queue if roots[key] == key and (
        units[key]["route"] or units[key]["operation"] or key == capture)]
    numbers = {key: index for index, key in enumerate(runnable, 1)}
    global_numbers = {key: index for index, key in enumerate(sorted(units, key=lambda k: units[k]["label"]), 1)}
    current_key = active["work"] if active else None
    now = now or datetime.now().astimezone()
    rows = []
    for key, global_number in global_numbers.items():
        unit, root = units[key], roots[key]
        local = side in owners.get(key, ())
        number = numbers.get(root) if local else None
        item = latest.get(root, {}) if local else {}
        if key == current_key and active["state"] != "blocked":
            state = active["state"]
        elif item:
            state = "reserved" if item["kind"] == "start" else item["state"]
        elif unit["state"] != "scheduled":
            state = unit["state"]
        elif not owners.get(key):
            state = "unassigned"
        elif not local:
            state = "peer-owned"
        else:
            state = "pending" if not number or plan["gates"] else "queued"
        duration = queue[key]["end_ms"] - queue[key]["start_ms"] if key in queue else None
        if key in components and key != capture:
            duration = unit["costs"].get(side, {}).get("work_ms")
        remaining = 0 if state == "complete" else duration
        if key == current_key:
            remaining = active["remaining_ms"]
        blockers = []
        dependencies = sorted(prerequisites(units, schedule, side, key,
                                            legacy=plan.get("execution_contract", 1) < 3),
                              key=lambda pair: pair[1]) if local else [(None, dep) for dep in unit["depends"]]
        for owner, dep in dependencies:
            target = roots[dep]
            if target == root or (owner == side and latest.get(target, {}).get("state") == "complete"):
                continue
            location = "local" if owner == side else "peer or independent"
            blockers.append(f"{location}: {units[dep]['label']}")
        rows.append(dict(global_number=global_number, number=number, total=len(runnable) if number else None,
                         child_number=components.index(key) + 1 if key in components else None,
                         timed=key in numbers, work=key, root=root, owners=owners.get(key, []),
                         replicated=unit["replicated"], phase=unit["phase"], name=unit["label"],
                         variant=unit["coordinates"], state=state, planned_ms=duration,
                         elapsed_ms=active["elapsed_ms"] if key == current_key else item.get("elapsed_ms"),
                         remaining_ms=remaining, finish=None, dependencies=[dep for _, dep in dependencies], blockers=blockers))
    jobs = sorted((row for row in rows if row["timed"]), key=lambda row: row["number"])
    counts = Counter(row["state"] for row in jobs)
    conditional = 0
    unknown = bool(plan["gates"])
    for row in jobs:
        if row["state"] == "complete":
            continue
        if row["remaining_ms"] is None:
            unknown = True
        else:
            conditional += row["remaining_ms"]
        unknown |= any(reason.startswith("peer or independent") or reason.startswith("local: verify:")
                       or reason.startswith("local: eligibility:") for reason in row["blockers"])
        if not unknown:
            row["finish"] = finish_at(now, conditional)
    # Setup, acquisition and shutdown are priced separately in the original side forecast.
    conditional += max(0, forecast.get("active_ms", 0) + forecast.get("download_ms", 0)
                       - sum(row["planned_ms"] or 0 for row in jobs))
    next_job = next((row for row in jobs if row["work"] != current_key and row["state"] == "queued"
                     and not row["blockers"]), None)
    return dict(binding=binding(plan, side), rows=rows, counts=dict(counts), verified=counts["complete"],
                outstanding=len(jobs) - counts["complete"], total=len(jobs) if forecast else None,
                next=next_job["work"] if next_job else None, conditional_ms=conditional if forecast else None,
                finish=finish_at(now, conditional)
                if forecast and not unknown else None, active=active)


def duration(ms):
    if ms is None:
        return "pending"
    seconds = ceil_div(max(0, ms), 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"


def label(side, row):
    if row["number"] is None:
        return f"G {row['global_number']:03}"
    number = f"{side} {row['number']:03}/{row['total']:03}"
    return f"{number}.{row['child_number']:02}" if row["child_number"] else number


def table_lines(view, *, compact):
    side = view["binding"]["side"]
    rows = sorted((row for row in view["rows"] if side in row["owners"] or not row["owners"]),
                  key=lambda row: (row["number"] is None, row["number"] or 0, row["global_number"]))
    yield f"VM {side} timetable | {view['verified']} verified | {view['outstanding']} outstanding | totals {view['counts']}"
    for row in rows[:10] if compact else rows:
        variant = ",".join(map(str, row["variant"].values())) if "component" not in row["variant"] else "component"
        name = "B00/B01 fixtures" if row["name"] == "qualification:B00" else row["name"]
        detail = "; ".join(row["blockers"]) or ("replicated host check" if row["replicated"] else "")
        yield (f"{label(side, row)} {row['phase']} {name} {variant} {row['state']} | "
               f"{duration(row['planned_ms'])} planned / {duration(row['elapsed_ms'])} elapsed / "
               f"{duration(row['remaining_ms'])} left | {row['finish'] or 'finish pending'} | {detail} | {row['work'][:12]}")
    if compact and len(rows) > 10:
        yield f"{len(rows) - 10} more rows. Use -FullTimetable. JSON includes every row and full work ID."


def live_lines(view, width=100):
    side, active = view["binding"]["side"], view["active"]
    width = max(8, min(28, width - 28))

    def bar(done, total):
        fill = round(width * done / total) if total else 0
        return "[" + "#" * fill + ("-" if total else ".") * (width - fill) + "]"

    next_job = next((label(side, row) for row in view["rows"] if row["work"] == view["next"]), "pending")
    lines = []
    if active:
        row = next(row for row in view["rows"] if row["work"] == active["work"])
        total, done = active["total"], active["completed"]
        percent = (100 if active["state"] == "complete" else min(99, done * 100 / total)) if total else None
        grade = "verified" if active["state"] == "complete" else "sealed"
        count = (f"{done}/{total} {active['unit']} {grade} ({percent:.1f}%)" if total else "units unknown")
        if active["imported"]:
            count += f", {active['imported']} imported"
        if active["offers"] is not None:
            count += f", {active['offers']} offers"
        name = "B00/B01 fixtures" if row["name"] == "qualification:B00" else row["name"]
        variant = " ".join(str(row["variant"][key]) for key in ("corpus", "timing_protocol", "stress_level")
                           if key in row["variant"])
        lines.extend((f"VM {label(side, row)} {name} {variant} | {row['work'][:12]} | phase {row['phase']} | "
                      f"{active['stage']} | {active['state']}",
                      f"{bar(percent or 0, 100 if total else None)} {count} | elapsed {duration(active['elapsed_ms'])}",
                      f"Benchmark ETA {active['eta']} | expected {active['finish'] or 'pending'} | "
                      f"estimated duration {duration(row['planned_ms'])} | update {duration(active['age_ms'])} ago | "
                      f"hard stop in {duration(active['hard_left_ms'])}"))
    total = view["total"]
    lines.append(f"{bar(view['verified'], total)} VM {side} queue {view['verified']}/{total if total is not None else '?'} verified"
                 f" | {view['outstanding']} outstanding | remaining ~{duration(view['conditional_ms'])}"
                 f"{' conditional' if not view['finish'] else ''} | expected {view['finish'] or 'pending'} | next {next_job}")
    return lines


class Display:
    def __init__(self, mode):
        self.mode = mode
        self.drawn = 0
        self.last = None
        self.last_ns = 0
        self.live = mode == "Auto" and sys.stdout.isatty() and sys.stderr.isatty()
        if self.live and os.name == "nt":
            import ctypes
            from ctypes import wintypes

            self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self.kernel.GetStdHandle.restype = wintypes.HANDLE
            self.kernel.GetConsoleMode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
            self.kernel.SetConsoleMode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            self.handle = self.kernel.GetStdHandle(-12)
            self.console_mode = wintypes.DWORD()
            self.live = bool(self.kernel.GetConsoleMode(self.handle, ctypes.byref(self.console_mode))
                             and self.kernel.SetConsoleMode(self.handle, self.console_mode.value | 4))

    def write(self, lines):
        if self.mode != "Off":
            try:
                print("\n".join(lines), file=sys.stderr, flush=True)
            except (OSError, ValueError, UnicodeError):
                self.mode = "Off"

    def clear(self):
        if self.drawn:
            try:
                sys.stderr.write(f"\x1b[{self.drawn}A\x1b[J")
                sys.stderr.flush()
            except (OSError, ValueError):
                self.mode = "Off"
            self.drawn = 0

    def render(self, view, *, force=False):
        active = view["active"] or {}
        signature = tuple(active.get(key) for key in ("work", "state", "stage", "completed", "eta_state"))
        now = monotonic_ns()
        if self.mode == "Off" or not (force or self.live or signature != self.last or now - self.last_ns >= 30 * NANO):
            return
        width = max(20, shutil.get_terminal_size().columns) if self.live else 100
        lines = live_lines(view, width)
        self.clear()
        if self.live and not force:
            lines = [line[offset:offset + width - 1] for line in lines for offset in range(0, len(line), width - 1)]
            self.drawn = len(lines)
        self.write(lines)
        self.last, self.last_ns = signature, now

    def close(self):
        self.clear()
        if self.live and os.name == "nt":
            self.kernel.SetConsoleMode(self.handle, self.console_mode.value)


class AttemptDisplay:
    def __init__(self, plan, side, key, start, latest, folder, display, seconds, *, clock=monotonic_ns):
        self.plan, self.side, self.key, self.start = plan, side, key, start
        self.latest, self.folder, self.display, self.seconds = latest.copy(), folder, display, seconds
        self.clock, self.started_ns = clock, clock()
        self.path = folder / f"{start['attempt']}.json"
        self.snapshot = folder / "status.json"
        self.sequence = 0
        self.event = None
        self.samples = deque(maxlen=8)
        self.stop = Event()
        self.thread = Thread(target=self.refresh, daemon=True)

    def refresh(self):
        while not self.stop.is_set():
            self.tick()
            self.stop.wait(1)

    def tick(self, state="running"):
        try:
            self.update(state)
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            pass  # An observer cannot affect custody or the measured child.

    def update(self, state):
        now = self.clock()
        event = read_event(self.path, self.start["attempt"], self.started_ns, now)
        if event and (self.event is None or event["updated_ns"] >= self.event["updated_ns"]):
            if event.get("weights"):
                done, _, imported = event["weights"]
                sample = (done - imported, event["updated_ns"])
                if not self.samples or sample[0] > self.samples[-1][0]:
                    self.samples.append(sample)
            self.event = event
        row = self.event or dict(stage="setup", completed=None, total=None, unit=None, imported=0, offers=None,
                                 updated_ns=self.started_ns)
        elapsed = max(0, (now - self.started_ns) // 1_000_000)
        age = max(0, (now - row["updated_ns"]) // 1_000_000)
        cost = self.plan["units"][self.key]["costs"].get(self.side, {})
        bucket = PROFILE_BUCKET[row["stage"]]
        stages = ("startup_ms", "work_ms", "audit_ms", "cleanup_ms", "export_ms")
        forecast = sum(cost.get(field, 0) for field in stages[stages.index(bucket):])
        stage_age = elapsed if bucket == "startup_ms" else (now - self.stage_start(row, bucket)) // 1_000_000
        remaining = forecast - stage_age if forecast else None
        basis = "profile"
        if bucket == "work_ms" and row.get("weights") and cost.get(bucket):
            done, weight, _ = row["weights"]
            residual = ceil_div(cost[bucket] * (weight - done), weight)
            basis = "weighted profile"
            if len(self.samples) >= 3 and done < weight:
                old_weight, old_ns = self.samples[0]
                new_weight, new_ns = self.samples[-1]
                residual = ceil_div((weight - done) * (new_ns - old_ns), (new_weight - old_weight) * 1_000_000)
                basis = "recent weighted blocks"
            remaining = forecast - cost[bucket] + residual - age
        eta_state = "stale" if age >= 60_000 else "overdue" if remaining is not None and remaining < 0 else "profile"
        eta = ("pending" if remaining is None else "overdue" if remaining < 0 else f"~{duration(remaining)} ({basis})")
        if eta_state == "stale":
            eta += ", no recent stage update"
        elif row["completed"] == 0:
            eta += ", waiting for first unit"
        remaining = remaining if eta_state == "profile" else None
        wall = datetime.now().astimezone()
        terminal = state != "running"
        finish = finish_at(wall, remaining) if remaining is not None else None
        active = dict(work=self.key, state=state, stage=row["stage"], elapsed_ms=elapsed, age_ms=age,
                      completed=row["completed"], total=row["total"], unit=row["unit"], imported=row["imported"],
                      offers=row["offers"], eta=state if terminal else eta, eta_state=eta_state, finish=None if terminal else finish,
                      hard_left_ms=max(0, self.seconds * 1000 - elapsed),
                      remaining_ms=0 if state == "complete" else None if terminal else remaining)
        if state == "complete" and active["total"]:
            active["completed"] = active["total"]
        view = timetable(self.plan, self.side, self.latest, active, now=wall)
        self.sequence += 1
        try:
            replace(self.snapshot, dict(schema=SCHEMA, binding=binding(self.plan, self.side), work=self.key,
                                        attempt=self.start["attempt"], start_sequence=self.start["sequence"],
                                        sequence=self.sequence, updated_ns=now, active=active))
        except OSError:
            pass
        self.display.render(view, force=terminal)

    def stage_start(self, row, bucket):
        if getattr(self, "_bucket", None) != bucket:
            self._bucket, self._stage_ns = bucket, row["updated_ns"]
        return self._stage_ns

    def finish(self, state, latest):
        self.stop.set()
        self.thread.join(timeout=1)
        self.latest = latest.copy()
        self.tick(state)
        self.display.close()
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass


def active_snapshot(folder, plan, side, latest):
    try:
        with (folder / "status.json").open("rb") as stream:
            row = read_json(stream.read(8192))
        current = latest.get(row["work"], {})
        require(row["schema"] == SCHEMA and row["binding"] == binding(plan, side) and row["work"] in assigned(plan, side)
                and row["active"]["work"] == row["work"] and pin(plan["digest"])
                and current.get("attempt") == row["attempt"] and type(row["sequence"]) is int and row["sequence"] > 0
                and row["start_sequence"] + (current["kind"] == "terminal") == current["sequence"]
                and 0 <= monotonic_ns() - row["updated_ns"], "unrelated side snapshot")
        active = row["active"]
        if current["kind"] == "terminal":
            return None
        if monotonic_ns() - row["updated_ns"] >= 5 * NANO:
            active.update(state="stale", remaining_ms=None, finish=None, eta="pending, stale heartbeat")
        return active
    except (OSError, ValueError, KeyError, TypeError):
        return None
