"""Independently pinned allocation, side custody, and offline reconciliation."""

from collections import Counter
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from time import time_ns
from uuid import uuid4

from ..wire import digest, encode, read_json, require
from .paired_inventory import durable_json, path_pair
from .paired_study import study_lock
from .split_balance import SIDES, prerequisites, uint
from .split_inventory import SCHEMA, hash_json, pin


TERMINAL = {"complete", "failed", "interrupted", "omitted", "unresolved", "deferred"}


def pinned(path, expected):
    raw = Path(path).read_bytes()
    require(pin(expected) and digest(raw) == expected, "receipt differs from the independently retained digest")
    return read_json(raw)


def assigned(plan, side):
    return {key for key, owners in plan["feasibility"]["assignments"].items() if side in owners}


def binding(plan, side):
    return dict(plan=plan["digest"], side=side, host=plan["profiles"][side].get("identity_sha256"))


def canonical_work(plan):
    units = plan["units"]
    labels = {row["label"]: key for key, row in units.items()}
    require(len(labels) == len(units), "duplicate work labels")
    canonical = {}
    for key in units:
        current, visited = key, set()
        while units[current]["alias"]:
            require(current not in visited and units[current]["alias"] in labels, "unknown or cyclic receipt alias")
            visited.add(current)
            current = labels[units[current]["alias"]]
        canonical[key] = current
    return canonical


def check_operations(plan, side, operations):
    require(type(operations) is dict and operations.keys() <= assigned(plan, side),
            "allocation contains unowned work")
    for unit, approval in operations.items():
        require(approval.keys() == {"config_sha256", "operation_sha256", "max_seconds"}
                and pin(approval["config_sha256"]) and pin(approval["operation_sha256"])
                and uint(approval["max_seconds"]) and approval["max_seconds"] > 0,
                f"invalid execution allocation for {unit}")


def allocation(plan, path, trusted, side):
    record = pinned(path, trusted)
    staged = plan.get("execution_contract", 1) >= 4
    fields = {"schema", "kind", "plan", "owners", "hosts", "approver", "per_side", "tolerance_ppm"}
    if not staged:
        fields.add("eligibility_sha256")
    require(record.keys() == fields and record["schema"] == (2 if staged else SCHEMA)
            and record["kind"] == "custodian-split-allocation"
            and record["plan"] == plan["digest"] and record["owners"] == plan["feasibility"]["assignments"]
            and record["hosts"] == {name: plan["profiles"][name]["identity_sha256"] for name in SIDES}
            and pin(record["approver"]) and record["approver"] not in record["hosts"].values()
            and (staged or pin(record["eligibility_sha256"]))
            and record["tolerance_ppm"] == plan["optimizer"]["tolerance_ppm"]
            and record["per_side"].keys() == set(SIDES), "allocation differs from the approved split or identities")
    for owner in SIDES if staged else (side,):
        terms = record["per_side"][owner]
        require(terms.keys() == {"custody_path_sha256", "output_path_sha256", "operations"} and
                pin(terms["custody_path_sha256"]) and pin(terms["output_path_sha256"]), "invalid allocation path pins")
        check_operations(plan, owner, terms["operations"])
        if staged:
            require(all(plan["units"][key]["route"] and not plan["units"][key]["alias"]
                        for key in terms["operations"]), "initial allocation permits only qualification work")
    return record["per_side"][side], record.get("eligibility_sha256")


def decision_scope(plan, ledger, initial, candidate=None, *, retained_head=None):
    """Replay authorizations at their original positions, never against a future head."""
    side = ledger.identity["side"]
    operations = initial.copy()
    profile = plan["profiles"][side].copy()
    decisions = []
    eligibility = calibration = reports = None
    completed = {}
    directories = {}
    runs = {}
    spent = 0
    pending = {}
    history = ledger.history
    if candidate is not None:
        event = (dict(kind="retry", approval=candidate) if candidate["kind"] == "split-retry"
                 else dict(kind="decision", decision=candidate))
        history = [*history, event | dict(prior=ledger.head)]
    for event in history:
        if retained_head is not None and event["prior"] == retained_head:
            break
        if event["kind"] == "start":
            terms = operations.get(event["work"])
            retry = pending.pop(event["work"], None)
            require(terms and event["budget_ms"] <= terms["max_seconds"] * 1000
                    and event.get("retry_from") == retry
                    and event.get("scope_sha256") == hash_json(terms),
                    "reservation outside the approved operation scope")
            runs[event["attempt"]] = (directories.get(event["work"], event["work"]), terms)
        elif event["kind"] == "terminal":
            spent += event["charged_ms"]
            if event["state"] == "complete":
                completed[event["work"]] = event["evidence_sha256"]
        elif event["kind"] == "retry":
            approval = event["approval"]
            key = approval["work"]
            grant = approval["grant"]
            check_operations(plan, side, {key: grant})
            require(plan.get("execution_contract", 1) >= 5
                    and approval["approver"] not in {binding(plan, name)["host"] for name in SIDES}
                    and plan["units"][key]["route"] and key in operations and key not in pending
                    and approval["remaining_ms"] == profile["reservation_ms"] - spent >= grant["max_seconds"] * 1000,
                    "retry changes ownership or exceeds remaining cumulative reservation")
            operations[key] = grant
            pending[key] = approval["attempt"]
            directories[key] = retry_directory(key, approval["attempt"])
        elif event["kind"] == "decision":
            row = event["decision"]
            stage = row["kind"]
            fields = {"schema", "kind", "plan", "allocation_sha256", "hosts", "approver", "prior", "heads",
                      "registration_sha256", "reports", "operations"}
            if stage == "calibration":
                fields.add("calibration_sha256")
            if stage == "renewal":
                fields.add("limits")
            hosts = {name: binding(plan, name)["host"] for name in SIDES}
            require(row.keys() == fields and row["schema"] == 1 and row["plan"] == plan["digest"]
                    and row["allocation_sha256"] == ledger.identity["allocation_sha256"]
                    and row["hosts"] == hosts and pin(row["approver"]) and row["approver"] not in hosts.values()
                    and row["prior"] == (decisions[-1] if decisions else None)
                    and row["heads"].keys() == set(SIDES) and all(map(pin, row["heads"].values()))
                    and row["heads"][side] == event["prior"] and row["operations"].keys() == set(SIDES)
                    and row["registration_sha256"] == plan["paired"]["registration_sha256"],
                    "decision differs from the approved plan, allocation, hosts or retained heads")
            if stage == "eligibility":
                require(eligibility is None and row["reports"].keys() == set(SIDES)
                        and all(ref.keys() == {"A", "B"} and all(map(pin, ref.values())) for ref in row["reports"].values())
                        and len({value for ref in row["reports"].values() for value in ref.values()}) == 4
                        and all(key in completed for key in assigned(plan, side)
                                if plan["units"][key]["route"] and not plan["units"][key]["alias"]),
                        "eligibility needs both verified reports and completed local qualification")
                eligibility, reports = hash_json(row), row["reports"]
            elif stage == "calibration-scope":
                require(eligibility and not calibration, "calibration scope requires prior eligibility")
            elif stage == "calibration":
                require(eligibility and not calibration and pin(row["calibration_sha256"])
                        and any(unit["operation"] == "protected-calibration" for unit in plan["units"].values()),
                        "calibration requires prior eligibility and a fresh result")
                calibration = row["calibration_sha256"]
                for key in assigned(plan, side):
                    if plan["units"][key]["operation"] == "protected-calibration":
                        require(completed.get(key) == calibration, "decision changes the verified calibration result")
            elif stage == "renewal":
                require(row["limits"].keys() == set(SIDES), "renewal needs both cumulative windows")
                limits = row["limits"][side]
                require(limits.keys() == {"stop_utc", "wall_ms", "budget_micros", "reservation_ms"}
                        and all(uint(limits[k]) and limits[k] >= profile[k] for k in limits if k != "stop_utc"),
                        "renewal cannot erase prior time or spend")
                stop = datetime.fromisoformat(limits["stop_utc"])
                require(stop.utcoffset() == timedelta(0) and stop >= datetime.fromisoformat(profile["stop_utc"])
                        and stop - datetime.fromisoformat(profile["start_utc"]) >= timedelta(milliseconds=limits["wall_ms"]),
                        "invalid renewed UTC window")
                profile.update(limits)
            else:
                require(stage in {"downstream", "confirmation"} and calibration, "unapproved downstream scope")
            require(row["reports"] == reports, "decision changes verified phase reports")
            for owner, additions in row["operations"].items():
                check_operations(plan, owner, additions)
                for key in additions:
                    unit = plan["units"][key]
                    require(not unit["alias"] and (
                        stage == "renewal" and (owner != side or key in operations and key not in completed)
                        or stage in {"eligibility", "calibration-scope"} and unit["operation"] == "protected-calibration"
                        or stage in {"calibration", "downstream"} and unit["phase"] in {"D", "E", "F"}
                        and (unit["operation"] or "component" in unit["coordinates"])
                        or stage == "confirmation" and unit["phase"] == "G" and unit["operation"]
                        and plan["approval_references"].get("confirmation")),
                        "operation outside the approved decision phase")
                    if owner == side:
                        require(key not in operations or stage == "renewal" and key not in pending
                                and operations[key]["operation_sha256"] == additions[key]["operation_sha256"],
                                "decision replays or changes an approved operation")
                        operations[key] = additions[key]
            decisions.append(hash_json(row))
    return dict(operations=operations, profile=profile, eligibility=eligibility, calibration=calibration,
                reports=reports, decisions=decisions, directories=directories, pending=pending, runs=runs)


def retry_directory(key, attempt):
    require(pin(key) and len(attempt) == 32 and all(char in "0123456789abcdef" for char in attempt),
            "invalid retry directory binding")
    return f"{key}.retry-{attempt}"


class Reservations:
    """An independently retained immutable file chain per allocated side."""

    def __init__(self, folder, identity, head, *, observe=False):
        self.folder = folder
        self.identity = identity
        self.head = None
        self.length = 0
        self.attempts = {}
        self.latest = {}
        self.history = []
        self.observe = observe
        require(pin(head), "custodian must supply the current external reservation head")
        require(folder.is_dir() and not folder.is_symlink() and not folder.is_junction(),
                "custody must identify an existing materialized external directory")
        retained = False
        for path in sorted(folder.glob("*.json")):
            require(path.name == f"{self.length:09d}.json" and not path.is_symlink() and not path.is_junction(),
                    "external reservation chain contains a gap or linked event")
            raw = path.read_bytes()
            event = read_json(raw)
            require(raw == encode(event), "reservation event is not canonical")
            self.apply(event)
            retained |= self.head == head
        require(self.head == head or observe and retained, "external reservation head differs from the custodian pin")

    def refresh(self):
        require(self.observe, "only an observer can follow unpinned events")
        while (path := self.folder / f"{self.length:09d}.json").is_file():
            require(not path.is_symlink() and not path.is_junction(), "linked reservation event")
            raw = path.read_bytes()
            event = read_json(raw)
            require(raw == encode(event), "reservation event is not canonical")
            self.apply(event)

    @staticmethod
    def genesis(identity):
        return dict(schema=SCHEMA, identity=identity, sequence=0, prior=None, kind="genesis")

    def apply(self, event):
        require(event["schema"] == SCHEMA and event["sequence"] == self.length and event["prior"] == self.head
                and event["identity"] == self.identity, "reservation chain has a fork or a different plan or host")
        if not self.length:
            require(event == self.genesis(self.identity), "invalid reservation genesis")
        elif event["kind"] in {"decision", "retry"}:
            field = "decision" if event["kind"] == "decision" else "approval"
            require(event.keys() == {"schema", "sequence", "prior", "identity", "kind", field}
                    and not any(row["kind"] == "start" for row in self.latest.values()),
                    "cannot change scope during an active reservation")
            if field == "approval":
                approval = event[field]
                prior = self.latest.get(approval["work"])
                require(approval.keys() == {"schema", "kind", "identity", "head_sha256", "work", "attempt",
                                            "evidence_sha256", "remaining_ms", "grant", "approver"}
                        and approval["schema"] == 1 and approval["kind"] == "split-retry"
                        and approval["identity"] == self.identity and approval["head_sha256"] == self.head
                        and pin(approval["approver"]) and approval["approver"] != self.identity["host"]
                        and prior and prior["state"] == "deferred" and prior["returncode"] == 3
                        and pin(prior["evidence_sha256"]) and prior["evidence_sha256"] == approval["evidence_sha256"]
                        and prior["attempt"] == approval["attempt"] and uint(approval["remaining_ms"])
                        and not self.retry_pending(approval["work"]), "stale or invalid deferred retry approval")
        else:
            kind, key, attempt = (event[field] for field in ("kind", "work", "attempt"))
            require(kind in {"start", "terminal"} and pin(key) and isinstance(attempt, str)
                    and len(attempt) == 32, "invalid reservation entry")
            if kind == "start":
                prior = self.latest.get(key)
                require(attempt not in self.attempts and not any(row["kind"] == "start" for row in self.latest.values())
                        and uint(event["budget_ms"]) and event["budget_ms"] > 0
                        and all(pin(dep) and pin(proof) for dep, proof in event.get("prerequisites", {}).items())
                        and (prior is None and event["resume_from"] is None or prior is not None and (
                             prior["state"] == "interrupted" and event["resume_from"] == prior["attempt"]
                             or prior["state"] == "deferred" and event["resume_from"] is None
                             and event.get("retry_from") == prior["attempt"] and self.retry_pending(key))),
                        "duplicate reservation, overlapping work, or unauthorized restart")
            else:
                start = self.latest.get(key)
                require(start and start["kind"] == "start" and start["attempt"] == attempt
                        and event["state"] in TERMINAL and uint(event["budget_ms"])
                        and event["budget_ms"] <= start["budget_ms"]
                        and (event.get("elapsed_ms") is None or uint(event["elapsed_ms"]))
                        and uint(event.get("charged_ms", event["budget_ms"]))
                        and event.get("charged_ms", event["budget_ms"]) <= start["budget_ms"]
                        and (event["state"] != "complete" or pin(event["evidence_sha256"])),
                        "terminal reservation has no matching start, evidence or budget")
            self.latest[key] = event
            self.attempts[attempt] = event
        self.head = hash_json(event)
        self.length += 1
        self.history.append(event)

    def append(self, kind, **fields):
        require(not self.observe, "read-only reservation observer cannot append")
        event = dict(schema=SCHEMA, sequence=self.length, prior=self.head, identity=self.identity, kind=kind, **fields)
        path = self.folder / f"{self.length:09d}.json"
        require(not path.exists(), "external reservation sequence already exists")
        prior = self.latest.get(event.get("work"))
        self.apply(event)
        try:
            durable_json(path, event)
        except OSError:
            self.history.pop()
            self.head, self.length = event["prior"], event["sequence"]
            if kind in {"decision", "retry"}:
                raise
            if prior is None:
                del self.latest[event["work"]]
                del self.attempts[event["attempt"]]
            else:
                self.latest[event["work"]] = prior
                if kind == "start":
                    del self.attempts[event["attempt"]]
                else:
                    self.attempts[event["attempt"]] = prior
            raise
        return event

    def retry_pending(self, key):
        return next((row["kind"] == "retry" for row in reversed(self.history)
                     if row.get("work") == key or row.get("approval", {}).get("work") == key), False)

    def start(self, key, seconds, resume, *, prerequisites=None, checkpoint=None, scope=None):
        prior = self.latest.get(key)
        require(not resume or prior and prior["kind"] == "terminal" and prior["state"] == "interrupted",
                "resume needs a verified interrupted reservation")
        extra = {}
        if self.retry_pending(key):
            extra["retry_from"] = prior["attempt"]
        if scope is not None:
            extra["scope_sha256"] = hash_json(scope)
        if checkpoint is not None:
            extra["checkpoint"] = checkpoint
        return self.append("start", work=key, attempt=uuid4().hex, budget_ms=1000 * seconds,
                           resume_from=prior["attempt"] if resume else None, started_ms=time_ns() // 1_000_000,
                           prerequisites=prerequisites or {}, **extra)


def initialize_reservations(folder, out, identity, trusted_genesis):
    out, folder = path_pair(out, folder)
    require(folder.is_dir() and not folder.is_symlink() and not folder.is_junction(), "missing external custody directory")
    event = Reservations.genesis(identity)
    require(hash_json(event) == trusted_genesis, "custodian must independently pin the exact genesis record")
    with study_lock(folder):
        require(not list(folder.glob("*.json")), "side custody has already been initialized")
        durable_json(folder / "000000000.json", event)
    return event


def side_receipt(plan, side, path, trusted):
    manifest = pinned(path, trusted)
    modern = manifest.get("schema") == 2
    fields = {"schema", "kind", "binding", "evidence", "head_sha256"}
    if modern:
        fields |= {"archive_sha256", "allocation_sha256", "attempts", "history_sha256"}
        if plan.get("execution_contract", 1) >= 4:
            fields.add("decisions")
            require(type(manifest["decisions"]) is list and all(map(pin, manifest["decisions"]))
                    and len(set(manifest["decisions"])) == len(manifest["decisions"]), "invalid decision history")
        if plan.get("execution_contract", 1) >= 3:
            fields.add("attempt_timings")
            timings = manifest["attempt_timings"]
            require(timings.keys() == set(manifest["attempts"]), "missing reservation timing")
            end = 0
            for attempt in manifest["attempts"]:
                timing = timings[attempt]
                elapsed = timing["elapsed_ms"]
                require(uint(timing["started_ms"]) and timing["started_ms"] >= end and uint(timing["charged_ms"])
                        and (elapsed is None or uint(elapsed) and elapsed <= timing["charged_ms"]),
                        "overlapping attempts or invalid timing and charges")
                end = timing["started_ms"] + (elapsed or 0)
    require(manifest.keys() == fields and manifest["schema"] in {SCHEMA, 2}
            and manifest["kind"] == "prima-act-side-verification"
            and manifest["binding"] == binding(plan, side) and pin(manifest["head_sha256"])
            and manifest["evidence"].keys() == assigned(plan, side),
            "side manifest differs from the frozen ownership or host")
    if modern:
        require(all(pin(manifest[key]) for key in ("archive_sha256", "allocation_sha256", "history_sha256"))
                and len(set(manifest["attempts"])) == len(manifest["attempts"]), "invalid retained side archive binding")
    attempts = {}
    canonical = canonical_work(plan)
    for key, row in manifest["evidence"].items():
        unit = plan["units"][key]
        fields = {"state", "attempt", "terminal_sha256", "verification_sha256", "cells", "started_ms", "ended_ms", "active_ms", "bytes"}
        if modern:
            fields.add("prerequisites")
        require(row.keys() == fields
                and row["state"] in TERMINAL
                and (pin(row["terminal_sha256"]) or modern and row["state"] != "complete" and row["terminal_sha256"] is None)
                and (pin(row["verification_sha256"]) or modern and row["state"] != "complete" and row["verification_sha256"] is None)
                and (row["attempt"] is None and (row["state"] in {"omitted", "unresolved"}
                     or modern and unit["scope"] in {"offline-verification", "independent-checkpoint"} and not unit["cells"])
                     or isinstance(row["attempt"], str) and len(row["attempt"]) == 32)
                and all(uint(row[field]) for field in ("started_ms", "ended_ms", "active_ms", "bytes"))
                and 0 <= row["active_ms"] <= row["ended_ms"] - row["started_ms"],
                f"invalid terminal work evidence for {key}")
        if row["attempt"] is not None:
            require(not modern or row["attempt"] in manifest["attempts"], "attempt not retained in the side archive")
            prior = attempts.get(row["attempt"])
            if prior:
                earlier = plan["units"][prior[0]]
                linked = (canonical[key] == canonical[prior[0]]
                          or "component" in unit["coordinates"] and "component" in earlier["coordinates"])
                require(linked
                        and row["terminal_sha256"] == prior[1]["terminal_sha256"]
                        and all(row[field] == prior[1][field] for field in ("started_ms", "ended_ms", "active_ms", "bytes")),
                        "duplicate attempt with incompatible work, seals or measurements")
            attempts[row["attempt"]] = (key, row)
        expected = {cell["id"]: {offer["id"] for offer in cell["offers"]} for cell in unit["cells"] or ()}
        require(row["cells"].keys() == expected.keys(), "side manifest loses or substitutes scheduled cells")
        for cell, states in row["cells"].items():
            require(states.keys() == expected[cell] and all(state in TERMINAL for state in states.values()),
                    "side manifest loses or substitutes scheduled offer occurrences")
        if row["state"] == "complete":
            require(all(state == "complete" for states in row["cells"].values() for state in states.values()),
                    "complete evidence contains unresolved offers")
        if row["attempt"] is None:
            require(not any(state == "complete" for states in row["cells"].values() for state in states.values()),
                    "unattempted work claims completed offers")
        if row["state"] in {"omitted", "deferred"}:
            require(not any(state == "complete" for states in row["cells"].values() for state in states.values()),
                    "omitted or unexposed work claims completed offers")
        if key != canonical[key]:
            target = manifest["evidence"].get(canonical[key])
            require(target is not None and all(row[field] == target[field] for field in row.keys() - {"cells"})
                    and (row["attempt"] is None or row["ended_ms"] > row["started_ms"] and row["active_ms"] > 0),
                    "receipt alias must share the canonical attempt, verification and positive duration")
    if modern:
        end = 0
        for _, row in sorted(attempts.values(), key=lambda item: item[1]["started_ms"]):
            require(row["started_ms"] >= end, "overlapping attempts on one allocated GPU")
            end = row["ended_ms"]
    return manifest


def reconcile(plan, manifests, trusted, *, closure=None, closure_sha256=None, verified=None):
    require(manifests.keys() == trusted.keys() == set(SIDES), "two independently pinned side verifications are required")
    sides = {side: side_receipt(plan, side, manifests[side], trusted[side]) for side in SIDES}
    require(plan["synthetic"] or verified == sides, "live reconciliation needs both independently reconstructed side archives")
    if plan.get("execution_contract", 1) >= 4 and not plan["synthetic"]:
        require(all(row["schema"] == 2 for row in sides.values())
                and sides["A"]["allocation_sha256"] == sides["B"]["allocation_sha256"]
                and sides["A"]["decisions"] == sides["B"]["decisions"],
                "side archives have incompatible allocation or decision histories")
    assigned_work = set.union(*(assigned(plan, side) for side in SIDES))
    require(assigned_work == {key for key, row in plan["units"].items() if row["state"] == "scheduled"},
            "the plan lacks complete scientific ownership")
    closed = pinned(closure, closure_sha256) if closure else None
    canonical = canonical_work(plan)
    states, paired_states, measurements, verification = Counter(), {}, {}, {}
    schedule = {(side, key) for side in SIDES for key in assigned(plan, side)}
    starts, ends = [], []
    seen_attempts = {}
    for side, manifest in sides.items():
        measurements[side] = dict(active_ms=0, bytes=0, start_ms=None, end_ms=None, elapsed_ms=None)
        for key, row in manifest["evidence"].items():
            unit = plan["units"][key]
            verification.setdefault(key, {})[side] = dict(state=row["state"], terminal_sha256=row["terminal_sha256"],
                                                         verification_sha256=row["verification_sha256"])
            if row["attempt"] is not None:
                prior = seen_attempts.get(row["attempt"])
                require(prior is None or prior == side, "the same attempt was returned by both hosts")
                seen_attempts[row["attempt"]] = side
                if prior is None:
                    starts.append(row["started_ms"])
                    ends.append(row["ended_ms"])
                    result = measurements[side]
                    result["active_ms"] += row["active_ms"]
                    result["bytes"] += row["bytes"]
                    result["start_ms"] = min(row["started_ms"], result["start_ms"] if result["start_ms"] is not None else row["started_ms"])
                    result["end_ms"] = max(row["ended_ms"], result["end_ms"] or 0)
                    result["elapsed_ms"] = result["end_ms"] - result["start_ms"]
            if not unit["replicated"] and not unit["alias"]:
                require(plan["feasibility"]["assignments"][key] == [side], "scientific work has overlapping ownership")
                states.update(state for cell in row["cells"].values() for state in cell.values())
                if unit["phase"] == "D" and "component" in unit["coordinates"]:
                    paired_states.update({key: state for cell in row["cells"].values() for key, state in cell.items()})
            dependencies = prerequisites(plan["units"], schedule, side, key,
                                         legacy=plan.get("execution_contract", 1) < 3)
            for owner, dependency in dependencies:
                dep = canonical[dependency]
                if dep == canonical[key]:
                    continue
                prior = sides[owner]["evidence"][dep]
                if row["attempt"] and row["state"] not in {"omitted", "unresolved"}:
                    chronological = prior["ended_ms"] <= row["started_ms"]
                    proven_order = chronological if manifest["schema"] == SCHEMA else (
                        row["prerequisites"].get(dep) == prior["verification_sha256"] and (owner != side or chronological))
                    require(prior["state"] == "complete" and proven_order,
                            "terminal work was sealed before an authorized dependency")
        if "attempt_timings" in manifest:
            timings = list(manifest["attempt_timings"].values())
            result = measurements[side]
            result["charged_ms"] = sum(row["charged_ms"] for row in timings)
            result["active_ms"] = sum(row["elapsed_ms"] or 0 for row in timings)
            result["unknown_timings"] = sum(row["elapsed_ms"] is None for row in timings)
            if timings:
                result["start_ms"] = min(row["started_ms"] for row in timings)
                result["end_ms"] = max(row["started_ms"] + (row["elapsed_ms"] or 0) for row in timings)
                result["elapsed_ms"] = None if result["unknown_timings"] else result["end_ms"] - result["start_ms"]
    if closed is not None:
        require(closed.keys() - {"captures"} == {"schema", "kind", "plan", "side_receipts", "grid_sha256", "approver", "state"}
                and closed["schema"] == SCHEMA and closed["kind"] == "prima-act-global-capture-closure"
                and closed["plan"] == plan["digest"] and closed["side_receipts"] == trusted
                and closed["grid_sha256"] == (plan["paired"] or {}).get("grid_sha256")
                and pin(closed["approver"]) and closed["approver"] not in {s["binding"]["host"] for s in sides.values()}
                and closed["state"] in {"complete", "authorized-terminal-partial"},
                "invalid independent global capture closure")
        if "captures" in closed:
            participants = {side for side in SIDES if any(
                "component" in plan["units"][key]["coordinates"] for key in assigned(plan, side))}
            require(closed["captures"].keys() == participants and all(
                values.keys() == {"archive_sha256", "approval_sha256", "head_sha256"} and all(map(pin, values.values()))
                for values in closed["captures"].values()), "capture closure omits an independently pinned archive or anchor")
        require(plan["paired"] and len(paired_states) == plan["paired"]["offers"]
                and (closed["state"] != "complete" or set(paired_states.values()) == {"complete"}),
                "global capture closure disagrees with scheduled Phase D offer occurrences")
    imbalances = {}
    for key in ("active_ms", "bytes", "elapsed_ms"):
        left, right = (measurements[side][key] for side in SIDES)
        imbalances[key] = str(Fraction(abs(left - right), left + right or 1)) if None not in (left, right) else None
    return dict(schema=SCHEMA, kind="prima-act-combined-index", plan=plan["digest"], side_receipts=trusted,
                verification=verification, scheduled_offers=sum(states.values()), offer_states=dict(states),
                paired_offer_states=dict(Counter(paired_states.values())),
                synthetic_observed_offers=sorted(key for key, state in paired_states.items() if state == "complete")
                if plan["synthetic"] and closed else None,
                actual_hosts=measurements, actual_imbalance=imbalances,
                makespan_ms=max(ends) - min(starts) if starts and plan["synthetic"] else None,
                capture_closure=closure_sha256 if closed else None,
                analysis="awaiting verified underlying observations" if closed else "awaiting independent capture closure",
                release="pending distinct-host reproduction and independent approval")
