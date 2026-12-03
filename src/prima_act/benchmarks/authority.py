"""Conservative release guard for explicitly supplied public lineage metadata."""
from ..wire import require


DENIED = {"metadata_unavailable", "unknown_edit_scope", "required_authority_missing", "metadata_change"}


class Authority:
    def __init__(self, spec, records, edits):
        require(type(spec["version"]) is int and spec["version"] == 1 and spec["mode"] in {"guard", "metadata"}
                and type(spec["complete"]) is bool and isinstance(spec["records"], list) and len(spec["records"]) <= 64
                and isinstance(spec["scopes"], dict) and len(spec["scopes"]) <= 64
                and all(type(value) is str and 0 < len(value) <= 256 for value in spec["scopes"].values()),
                "unknown authority policy")
        self.spec = spec
        self.rows = {}
        known = {(row["source_id"], row["revision"]): row for row in records + [edit["record"] for edit in edits]}
        for item in spec["records"]:
            key = item["source_id"], item["revision"]
            require(key in known and key not in self.rows and item["scope"] and item["kind"] in {
                "authority", "supersession", "correction", "unrelated"
            } and item["effective_at"] == known[key]["effective_at"] and item["sha256"] == known[key]["sha256"],
                "authority record lacks its public content binding")
            if item["kind"] in {"supersession", "correction"}:
                previous = known.get(tuple(item["supersedes"]))
                require(previous and previous["effective_at"] < item["effective_at"]
                        and (item["kind"] == "supersession") == (previous["source_id"] == item["source_id"]),
                        "authority correction or supersession is incomplete")
            self.rows[key] = item
        self.initial = [self.rows[key] for key in self.rows if any(
            (row["source_id"], row["revision"]) == key for row in records)]

    def verdict(self, demand, snapshot, accepted_edits, artifact):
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
