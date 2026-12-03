"""Reconcile interrupted offer records without assigning them strict credit."""
from ..wire import digest, encode, read_json, require


def partial_terminals(directory, spec):
    offers = {row["id"]: row for row in spec["demands"]}
    require(len(offers) == len(spec["demands"]), f"duplicate planned offers: {spec['key']}")
    completed, failures, experimental = 0, 0, 0
    for path in (directory / "partial-terminals").glob("*.json"):
        terminal = read_json(path.read_bytes())
        key = terminal["id"]
        require(key in offers and path.name == digest(encode(key)) + ".json"
                and all(terminal.get(field) == offers[key][field] for field in ("arrival", "deadline") if field in offers[key]),
                f"interrupted terminal differs from its planned offer: {spec['key']}")
        completed += 1
        failures += terminal["artifact"] is None
        experimental += bool(terminal["artifact"] and terminal.get("release_receipt"))
    result = dict(terminal_rows=completed, success_lower=0, success_upper=len(offers) - failures)
    if "certificate" in spec:
        result["unverified_cross_edit_publications"] = experimental
    return result
