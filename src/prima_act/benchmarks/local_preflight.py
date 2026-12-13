"""Model-free checks at benchmark launch boundaries."""
import json
import os
from pathlib import Path
from shutil import disk_usage
import subprocess
import sys
from tempfile import TemporaryDirectory

from prima_act.wire import require
from prima_act.benchmarks.data import file_hash


OUTPUT_MINIMUM = "PRIMA_CAMPAIGN_MINIMUM_OUTPUT_BYTES"
PARTITION_STORAGE = "PRIMA_CAMPAIGN_PARTITION_STORAGE"


def native_probe(library, root, *, env=None, timeout=10):
    # Loading a stale or incompatible binary can terminate the interpreter.
    # Run this script with the selected checkout's imports, including frozen pre-probe checkouts.
    command = [sys.executable, "-B", str(Path(__file__).resolve())]
    if library is not None:
        command.append(str(library))
    child_env = dict(os.environ if env is None else env)
    if pythonpath := child_env.get("PYTHONPATH"):
        child_env["PYTHONPATH"] = os.pathsep.join(os.path.abspath(path) for path in pythonpath.split(os.pathsep))
    try:
        result = subprocess.run(command, cwd=root, env=child_env, capture_output=True, timeout=timeout)
        lines = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        require(result.returncode == 0, lines[-1] if lines else f"native probe exited {result.returncode}")
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError(f"Native library {library or 'selected by the controller'} failed compatibility preflight. "
                         f"Rebuild Release or correct the explicit library path. {error}") from error


def output_volume(out):
    out = out.resolve()
    return next(path for path in (out, *out.parents) if path.is_dir())


def storage_probe(out, minimum=None, *, cache=False):
    folder = output_volume(out)
    free = disk_usage(folder).free
    require(minimum is None or free >= minimum,
            f"output volume needs {max(0, (minimum or 0) - free)} additional free bytes")
    try:
        with TemporaryDirectory(prefix=".prima-preflight-", dir=folder) as stage:
            pending = Path(stage) / "pending"
            sealed = pending.with_name("sealed")
            with pending.open("xb") as stream:
                stream.write(b"PRIMA-ACT")
                stream.flush()
                os.fsync(stream.fileno())
            pending.replace(sealed)
            if cache:
                try:
                    os.link(sealed, pending)
                except OSError:
                    return dict(available_bytes=free, hard_links=False)
    except OSError as error:
        raise ValueError(f"Output or recovery location {folder} cannot write and atomically rename: {error}") from error
    return dict(available_bytes=free, hard_links=True if cache else None)


def storage_volumes(locations, *, output_floor=0, probe=False):
    """locations contains (role, actual destination, additional peak bytes) triples."""
    volumes = {}
    for role, target, required in locations:
        folder = output_volume(target)
        # st_dev reflects the mounted volume even for mount points under a shared root.
        group = volumes.setdefault(folder.stat().st_dev, dict(folder=folder, required_incremental_bytes=0, roles=[]))
        group["required_incremental_bytes"] += required
        group["roles"].append(role)
        if probe:
            group.setdefault("probes", {})[role] = storage_probe(target, cache=role == "cache")
    for group in volumes.values():
        minimum = group["required_incremental_bytes"]
        if "output" in group["roles"]:
            minimum = max(output_floor, minimum)
        free = disk_usage(group.pop("folder")).free
        group.update(available_bytes=free, required_incremental_bytes=minimum, additional_free_bytes=max(0, minimum - free))
    return list(volumes.values())


def require_storage(volumes):
    for volume in volumes:
        extra = volume["additional_free_bytes"]
        require(not extra, f"{', '.join(volume['roles'])} volume needs {extra} additional free bytes")
    return volumes


def partition_storage(out, unit):
    """Recheck a qualification child's independently priced partition immediately before launch."""
    if PARTITION_STORAGE not in os.environ:
        return max(0, int(os.environ.get(OUTPUT_MINIMUM, "0")) - disk_usage(output_volume(out)).free)
    volumes = json.loads(os.environ[PARTITION_STORAGE])[str(unit)]
    checked = storage_volumes([(role, Path(target), size) for role, target, size in volumes],
                              output_floor=int(os.environ.get(OUTPUT_MINIMUM, "0")))
    return sum(volume["additional_free_bytes"] for volume in checked)


def main():
    from prima_act.native import Native, Usage

    native = Native(sys.argv[1] if len(sys.argv) > 1 else None)
    selected = Path(native.lib._name).resolve()
    pin = file_hash(selected)
    for kwargs in ({}, {"supply": lambda _: None}):
        result = native.confirm(b"fixture", b"{}", [], [b'"diagnostic"'], [b'"final"'],
                                dict.fromkeys(Usage.keys, 1000), False, lambda *_: 0, **kwargs)
        require(result["approved"] and result["used"]["work"] == 4,
                "native confirmation returned an incompatible result")
    require(file_hash(selected) == pin, "native library changed during the probe")
    print(json.dumps(dict(path=str(selected), sha256=pin)))


if __name__ == "__main__":
    main()
