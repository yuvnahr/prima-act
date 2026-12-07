"""Reconcile interrupted offer records without assigning them strict credit."""
from ..wire import digest, encode, read_json, require


def partial_terminal_rows(directory, spec):
    offers = {row["id"]: row for row in spec["demands"]}
    require(len(offers) == len(spec["demands"]), f"duplicate planned offers: {spec['key']}")
    rows = {}
    for path in (directory / "partial-terminals").glob("*.json"):
        terminal = read_json(path.read_bytes())
        key = terminal["id"]
        require(key in offers and path.name == digest(encode(key)) + ".json"
                and all(terminal.get(field) == offers[key][field] for field in ("arrival", "deadline") if field in offers[key]),
                f"interrupted terminal differs from its planned offer: {spec['key']}")
        rows[key] = terminal
    return rows


def partial_terminals(directory, spec):
    rows = partial_terminal_rows(directory, spec).values()
    failures = sum(terminal["artifact"] is None for terminal in rows)
    result = dict(terminal_rows=len(rows), success_lower=0, success_upper=len(spec["demands"]) - failures)
    if "certificate" in spec:
        result["unverified_cross_edit_publications"] = sum(bool(terminal["artifact"] and terminal.get("release_receipt"))
                                                            for terminal in rows)
    return result
