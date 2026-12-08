"""Price and render a private GCE Windows deployment without calling gcloud."""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re

from prima_act.wire import digest, encode, read_json, require


GIB = 1024**3
COMPUTE_DOCS = {
    "windows_compatibility": "https://docs.cloud.google.com/compute/docs/images/os-details",
    "drivers": "https://docs.cloud.google.com/compute/docs/gpus/install-drivers-gpu",
    "vm_time_limit": "https://docs.cloud.google.com/compute/docs/instances/limit-vm-runtime",
    "creation_flags": "https://docs.cloud.google.com/sdk/gcloud/reference/compute/instances/create",
}


def amount(value):
    require(type(value) is str, "supply monetary values as decimal strings")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("invalid cloud price") from error
    require(result.is_finite() and result >= 0, "cloud price must be finite and nonnegative")
    return result


def preview(config):
    require(config["schema"] == 1 and type(config["schema"]) is int and config["mode"] in {"example", "estimate"},
            "unsupported cloud preview configuration")
    project, zone, instance = (config[key] for key in ("project", "zone", "instance"))
    vpc, subnet = config["network"], config["subnet"]
    require(all(re.fullmatch(r"[a-z][a-z0-9-]{0,61}[a-z0-9]", value) for value in (project, zone, instance, vpc, subnet))
            and zone.startswith(config["region"] + "-") and re.fullmatch(r"[a-z0-9-]+", config["region"])
            and re.fullmatch(r"windows-server-(?:2022|2025)-[a-z0-9-]+", config["image"])
            and re.fullmatch(r"g2-standard-[0-9]+", config["machine"]), "invalid Windows G2 placement or image identifier")
    start = datetime.fromisoformat(config["start_utc"])
    require(start.utcoffset() == timezone.utc.utcoffset(None), "cloud timebox must use an explicit UTC start")
    durations = config["seconds"]
    require(durations.keys() == {"setup", "qualification", "measurement", "audit", "idle"}
            and all(type(value) is int and value >= 0 for value in durations.values()), "invalid cloud time forecast")
    maximum, predicted = config["authorized_vm_seconds"], sum(durations.values())
    require(type(maximum) is int and 0 < predicted <= maximum, "planned work exceeds the authorized VM timebox")
    termination = (start + timedelta(seconds=maximum)).isoformat(timespec="seconds").replace("+00:00", "Z")

    storage = config["storage"]
    require(storage.keys() == {"boot_gib", "data_gib", "unique_asset_bytes", "expanded_asset_bytes", "build_environment_bytes",
                               "index_bytes", "temporary_peak_bytes", "trace_bytes_per_cell", "planned_cells", "attempts_per_cell",
                               "archive_and_export_bytes", "backup_bytes", "headroom_bytes"}
            and all(type(value) is int and value >= 0 for value in storage.values()) and storage["attempts_per_cell"] >= 1
            and storage["boot_gib"] > 0 and storage["data_gib"] > 0, "invalid storage inventory")
    fixed = sum(storage[key] for key in ("unique_asset_bytes", "expanded_asset_bytes", "build_environment_bytes", "index_bytes",
                                          "temporary_peak_bytes", "archive_and_export_bytes", "backup_bytes", "headroom_bytes"))
    traces = storage["trace_bytes_per_cell"] * storage["planned_cells"] * storage["attempts_per_cell"]
    require(storage["data_gib"] * GIB >= fixed + traces, "persistent data disk is below the registered peak requirement")

    rates = config["rates"]
    require(rates.keys() == {"currency", "source", "vm_gpu_per_hour", "windows_per_hour", "disk_per_gib_month",
                             "transfer_per_gib", "transfer_gib", "services", "disk_retention_hours", "uncertainty_fraction", "budget"}
            and re.fullmatch(r"[A-Z]{3}", rates["currency"]) and type(rates["source"]) is str and rates["source"].strip(),
            "supply dated, regional price assumptions and currency")
    prices = {name: amount(value) for name, value in rates.items() if name not in {"currency", "source"}}
    hours = Decimal(maximum) / 3600
    require(prices["disk_retention_hours"] >= hours, "disk retention forecast must cover the entire VM timebox")
    charges = dict(compute=hours * prices["vm_gpu_per_hour"], windows=hours * prices["windows_per_hour"],
                   persistent_disk=(storage["boot_gib"] + storage["data_gib"]) * prices["disk_per_gib_month"] *
                   prices["disk_retention_hours"] / 720,
                   transfer=prices["transfer_gib"] * prices["transfer_per_gib"], services=prices["services"])
    subtotal = sum(charges.values())
    conserv = subtotal * (1 + prices["uncertainty_fraction"])
    require(conserv <= prices["budget"] and prices["budget"] > 0, "forecast plus uncertainty exceeds approved provider spending")

    base = ["--project=" + project, "--zone=" + zone]
    create = ["gcloud", "compute", "instances", "create", instance, *base, "--machine-type=" + config["machine"],
              "--provisioning-model=STANDARD", "--maintenance-policy=TERMINATE", "--no-restart-on-failure",
              "--image-project=windows-cloud", "--image=" + config["image"], "--network=" + vpc, "--subnet=" + subnet,
              "--no-address", "--no-service-account", "--no-scopes", "--no-boot-disk-auto-delete", "--boot-disk-type=pd-balanced",
              "--boot-disk-size=" + str(storage["boot_gib"]) + "GB", "--deletion-protection",
              f"--create-disk=name={instance}-data,device-name=prima-data,size={storage['data_gib']}GB,type=pd-balanced,auto-delete=no",
              "--labels=application=prima-act", "--termination-time=" + termination, "--instance-termination-action=STOP"]
    return dict(schema=1, kind="cloud-preview", mode=config["mode"], preflight="verify-current-project-quota-image-and-policy",
                required_persistent_bytes=fixed + traces, projected_trace_bytes=traces, wall_forecast_seconds=predicted,
                authorized_vm_seconds=maximum, provider_stop_utc=termination,
                rates=dict(currency=rates["currency"], source=rates["source"]),
                estimate={key: str(value) for key, value in charges.items()} | dict(conservative=str(conserv),
                                                                                    remaining=str(prices["budget"] - conserv)),
                docs=COMPUTE_DOCS,
                inspect_argv=[["gcloud", "compute", "machine-types", "describe", config["machine"], *base],
                              ["gcloud", "compute", "regions", "describe", config["region"], "--project=" + project],
                              ["gcloud", "compute", "images", "describe", config["image"], "--project=windows-cloud"],
                              ["gcloud", "compute", "project-info", "describe", "--project=" + project],
                              ["gcloud", "compute", "instances", "list", "--project=" + project,
                               f"--filter=name={instance}"]],
                create_argv=create, stop_argv=["gcloud", "compute", "instances", "stop", instance, *base],
                inspect_after_stop_argv=[["gcloud", "compute", "instances", "describe", instance, *base],
                                         ["gcloud", "compute", "disks", "list", "--project=" + project]],
                config_sha256=digest(encode(config)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--storage-inventory", type=Path)
    parser.add_argument("--storage-inventory-sha256")
    args = parser.parse_args()
    config = read_json(args.config.read_bytes())
    require(bool(args.storage_inventory) == bool(args.storage_inventory_sha256), "provide the measured inventory and its independently retained digest")
    pin = None
    if args.storage_inventory:
        raw = args.storage_inventory.read_bytes()
        pin = digest(raw)
        inventory = read_json(raw)
        require(pin == args.storage_inventory_sha256 and inventory["kind"] == "measured-storage-inventory"
                and type(inventory["schema"]) is int and inventory["schema"] == 1, "measured storage evidence changed")
        config["storage"] = inventory["storage"]
    result = preview(config)
    if pin:
        result["storage_inventory_sha256"] = pin
    with args.out.open("xb") as stream:
        stream.write(encode(result) + b"\n")


if __name__ == "__main__":
    main()
