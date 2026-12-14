"""Conservative release guard for explicitly supplied public lineage metadata."""
from ..wire import require
from .data import valid_citation


DENIED = {"metadata_unavailable", "unknown_edit_scope", "required_authority_missing", "metadata_change"}


class Authority:
    def __init__(self, spec, records, edits):
        strict = spec["version"] == 2
        require(type(spec["version"]) is int and (spec["version"], spec["mode"]) in {
                    (1, "guard"), (1, "metadata"), (2, "guard")}
                and type(spec["complete"]) is bool and isinstance(spec["records"], list) and len(spec["records"]) <= 64
                and isinstance(spec["scopes"], dict) and len(spec["scopes"]) <= 64
                and all(type(value) is str and 0 < len(value) <= 256 for value in spec["scopes"].values()),
                "unknown authority policy")
        self.spec = spec
        self.rows = {}
        known = {(row["source_id"], row["revision"]): row for row in records + [edit["record"] for edit in edits]}
        self.base = list(records)
        if strict:
            require(len(known) == len(records) + len(edits), "duplicate authority identity")
        for item in spec["records"]:
            key = item["source_id"], item["revision"]
            kinds = {"authority", "supersession", "correction", "unrelated"}
            if strict:
                kinds.add("withdrawal")
                expiry = item.get("expires_tick", 0)
                require(type(expiry) is int and expiry >= 0 and type(item["scope"]) is str,
                        "invalid authority scope or expiry")
            require(key in known and key not in self.rows and item["scope"] and item["kind"] in kinds
                    and item["effective_at"] == known[key]["effective_at"] and item["sha256"] == known[key]["sha256"],
                "authority record lacks its public content binding")
            if item["kind"] in {"supersession", "correction", "withdrawal"}:
                previous = known.get(tuple(item["supersedes"]))
                require(previous and previous["effective_at"] < item["effective_at"]
                        and (item["kind"] == "withdrawal" or
                             (item["kind"] == "supersession") == (previous["source_id"] == item["source_id"])),
                        "authority correction or supersession is incomplete")
            self.rows[key] = item
        self.initial = [self.rows[key] for key in self.rows if any(
            (row["source_id"], row["revision"]) == key for row in records)]

    def verdict(self, demand, snapshot, accepted_edits, artifact, tick=None):
        scope = self.spec["scopes"].get(demand)
        if not scope or not self.spec["complete"]:
            return "metadata_unavailable"
        updates = []
        for edit in accepted_edits:
            record = edit["record"]
            item = self.rows.get((record["source_id"], record["revision"]))
            if item is None:
                return "unknown_edit_scope"
            updates.append(item)
        if self.spec["version"] == 2:
            return self.current(scope, accepted_edits, updates, artifact, tick)
        authorities = {(item["source_id"], item["revision"]): item for item in self.initial
                       if item["scope"] == scope and item["kind"] == "authority"}
        changed = False
        for i, item in enumerate(updates, 1):
            if item["scope"] != scope or item["kind"] == "unrelated":
                continue
            if item["kind"] in {"supersession", "correction"}:
                retired = tuple(item["supersedes"])
                if retired not in authorities:
                    return "metadata_unavailable"
                former = authorities.pop(retired)
                harmless = former["sha256"] == item["sha256"]
                if harmless and i > snapshot and self.spec["mode"] == "guard":
                    authorities[retired] = former
                    continue
            changed |= i > snapshot
            authorities[item["source_id"], item["revision"]] = item
        if changed and self.spec["mode"] == "metadata":
            return "metadata_change"
        citations = {(row["source_id"], row["revision"], row["sha256"]) for row in artifact["citations"]}
        if not authorities:
            return "metadata_unavailable"
        if not all((*key, item["sha256"]) in citations for key, item in authorities.items()):
            return "required_authority_missing"
        return "covered"

    def current(self, scope, edits, updates, artifact, tick):
        # Only the accepted prefix may revoke evidence. Never consult a future edit.
        visible, dates = {}, set()
        for row in self.base + [edit["record"] for edit in edits]:
            previous = visible.get(row["source_id"])
            stamp = row["source_id"], row["effective_at"]
            if stamp in dates:
                return "metadata_unavailable"
            dates.add(stamp)
            if not previous or previous["effective_at"] < row["effective_at"]:
                visible[row["source_id"]] = row
        active = set()
        retired = set()
        for item in sorted(self.initial + updates, key=lambda row: row["effective_at"]):
            if item["scope"] != scope or item["kind"] == "unrelated":
                continue
            if item["kind"] != "authority":
                old = tuple(item["supersedes"])
                if old not in active or item["kind"] == "withdrawal":
                    return "metadata_unavailable"
                active.remove(old)
                retired.add(old)
            active.add((item["source_id"], item["revision"]))
        latest = {(row["source_id"], row["revision"]): row for row in visible.values()}
        cited = set()
        for span in artifact["citations"]:
            if not valid_citation(span, latest):
                return "required_authority_missing"
            cited.add((span["source_id"], span["revision"]))
        if not active or retired & cited or not active <= cited:
            return "required_authority_missing"
        for key in active:
            expiry = self.rows[key].get("expires_tick")
            if expiry is not None and (tick is None or tick >= expiry):
                return "metadata_unavailable"
        return "covered"
