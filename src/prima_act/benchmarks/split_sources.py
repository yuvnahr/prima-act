"""Derive redacted split schedules from public inputs without reading labels."""

from random import Random

from ..wire import digest, read_json, require
from .pilot import PILOT_ARMS, SEEDS, select_units
from .split_balance import uint
from .split_inventory import hash_json, pin


def pilot_source(path):
    raw = path.read_bytes()
    units = select_units(read_json(raw), 3)
    by_length = sorted(units, key=lambda item: (len(item["initial"]["text"]), item["id"]))
    return dict(public_sha256=digest(raw), histories=[
        dict(item=hash_json(unit["id"]), group=hash_json(unit["group"]), rank=by_length.index(unit))
        for unit in units])


def pilot_cells(source):
    histories = source["histories"]
    require(source.keys() == {"public_sha256", "histories"} and pin(source["public_sha256"])
            and len(histories) == 3 and all(row.keys() == {"item", "group", "rank"}
                and pin(row["item"]) and pin(row["group"]) and uint(row["rank"]) for row in histories)
            and all(len({row[field] for row in histories}) == 3 for field in ("group", "item"))
            and sorted(row["rank"] for row in histories) == [0, 1, 2], "invalid pilot development cohort")
    blocks = [("cold", "full100", 0)]
    for seed in SEEDS:
        arms = list(PILOT_ARMS)
        Random(seed).shuffle(arms)
        blocks.extend(("warm", arm, seed) for arm in arms)
    # audit_pilot independently recomputes this choice from the matched low-load measurements.
    blocks.extend([("saturated", "selected-fixed", 0), ("without-journal", "selected-fixed", SEEDS[0])])
    cells = []
    for index, (regime, arm, seed) in enumerate(blocks):
        items = list(histories)
        if regime in {"cold", "saturated"}:
            items.sort(key=lambda row: row["rank"])
        Random(seed).shuffle(items)
        identity = hash_json(["B02", source["public_sha256"], index, regime, arm, seed])
        cells.append(dict(id=identity, index=index, order=index, seed=seed, arm=arm, offers=[
            dict(id=hash_json([identity, item["item"], item["group"], position]), occurrence=index,
                 stratum="edited" if item["rank"] == 1 else "stable") for position, item in enumerate(items)]))
    return cells
