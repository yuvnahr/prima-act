"""Measure an explicitly scoped local asset and evidence layout for cloud storage planning."""
import argparse
from pathlib import Path

from prima_act.benchmarks.data import write_json
from prima_act.wire import digest, encode, read_json, require


MATERIAL = ("unique_asset_bytes", "expanded_asset_bytes", "build_environment_bytes", "index_bytes", "archive_and_export_bytes")
SCALARS = ("boot_gib", "data_gib", "temporary_peak_bytes", "planned_cells", "attempts_per_cell", "backup_copies", "headroom_bytes")


def inventory(path):
    require(not path.is_symlink() and not path.is_junction(), "storage roots must name their materialized locations")
    files, unique = [], {}
    pending = [path]
    while pending:
        item = pending.pop()
        require(not item.is_symlink() and not item.is_junction(), "storage inventory encountered a link instead of materialized bytes")
        if item.is_dir():
            pending.extend(item.iterdir())
            continue
        require(item.is_file(), "storage inventory includes a missing or non-file asset")
        metadata = item.stat()
        files.append((item.relative_to(path).as_posix(), metadata.st_size))
        identity = (metadata.st_dev, metadata.st_ino) if metadata.st_ino else item
        unique[identity] = metadata.st_size
    require(files, "a measured storage root is empty")
    return dict(files=len(files), materialized_bytes=sum(size for _, size in files), deduplicated_file_bytes=sum(unique.values()),
                layout_sha256=digest(encode(sorted(files))))


def measure(config, base):
    require(config.keys() == {"schema", "roots", "trace_samples", *SCALARS} and type(config["schema"]) is int and config["schema"] == 1
            and all(type(config[key]) is int and config[key] >= 0 for key in SCALARS)
            and min(config[key] for key in ("boot_gib", "data_gib", "attempts_per_cell")) >= 1,
            "invalid cloud storage measurement config")
    roots, traces = config["roots"], config["trace_samples"]
    require(type(roots) is dict and roots.keys() == set(MATERIAL) and all(type(group) is dict for group in roots.values())
            and type(traces) is dict and (traces or not config["planned_cells"]), "storage fields or trace sample roster differs")
    measurements, seen = {}, []
    for category, group in (list(roots.items()) + [("trace_samples", traces)]):
        items = {}
        for name, value in sorted(group.items()):
            require(type(name) is str and name.strip() and type(value) is str and value.strip(), "invalid measured storage input")
            declared = base / value
            require(not declared.is_symlink() and not declared.is_junction(), "storage roots must identify materialized assets")
            path = declared.resolve()
            require(not any(path.is_relative_to(previous) or previous.is_relative_to(path) for previous in seen),
                    "storage measurement roots overlap")
            items[name] = inventory(path)
            seen.append(path)
        measurements[category] = items
    storage = {key: config[key] for key in SCALARS if key != "backup_copies"}
    storage.update({category: sum(row["materialized_bytes"] for row in measurements[category].values()) for category in MATERIAL})
    sample_peak = max((row["materialized_bytes"] for row in measurements["trace_samples"].values()), default=0)
    storage.update(trace_bytes_per_cell=(3 * sample_peak + 1) // 2,
                   backup_bytes=storage["archive_and_export_bytes"] * config["backup_copies"])
    return dict(schema=1, kind="measured-storage-inventory", inventory=measurements,
                trace_sample_peak_bytes=sample_peak, trace_forecast_margin_percent=50, storage=storage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    write_json(args.out, measure(read_json(args.config.read_bytes()), args.config.resolve().parent))


if __name__ == "__main__":
    main()
