"""Pinned operator evidence for complete, cold qualification work and incremental storage."""
from pathlib import Path
from tempfile import gettempdir

from ..wire import digest, encode, read_json, require
from .local_preflight import output_volume
from .quick_plan import digest_string
from .quick_process import shortfall_seconds


def load_profiles(path, pin):
    require(digest_string(pin) and not path.is_symlink() and not path.is_junction(),
            "resource profile needs a trusted digest and a regular local file")
    raw = path.read_bytes()
    require(digest(raw) == pin, "resource profile digest differs")
    value = read_json(raw)
    require(type(value) is dict and value.get("schema") == 1 and type(value["schema"]) is int
            and type(value.get("work")) is dict, "resource profile schema differs")
    return value["work"]


def complete_profile(profiles, work_id, subject):
    """The separately retained digest authenticates the operator's compact measurement receipt."""
    row = profiles.get(work_id)
    require(type(row) is dict and row.get("subject_sha256") == subject,
            "missing or stale resource profile. Capture a bounded comparable time and storage profile on this host")
    require(row.get("status") == "complete/audited" and row.get("start_basis") == "cold-uncached"
            and row.get("coverage") == "complete_unit" and type(row.get("imported_units")) is int
            and row["imported_units"] == 0
            and type(row.get("duration_ns")) is int and 0 < row["duration_ns"] <= 18_000_000_000_000
            and digest_string(row.get("evidence_sha256")), "malformed, partial, resumed or warm resource profile. Reprofile")
    if "startup_ns" in row:
        require(type(row["startup_ns"]) is int and 0 <= row["startup_ns"] < row["duration_ns"],
                "invalid startup component in resource profile. Reprofile")
    return row


def locations(components, paths):
    """Add simultaneous peaks conservatively and apply the trace margin exactly once."""
    require(type(components) is dict and components.keys() == paths.keys(),
            "storage profile must cover each actual output, temporary, cache or custody location")
    result = []
    for role, path in paths.items():
        sizes = components[role]
        require(type(sizes) is dict and sizes and all(type(size) is int and size >= 0 for size in sizes.values())
                and set(sizes) <= {"trace", "checkpoint", "logs", "temporary", "cache", "output", "archive",
                                   "backup", "recovery", "reserve"},
                "storage profile has invalid measured byte components")
        planned = sum(sizes.values()) + (sizes.get("trace", 0) + 1) // 2
        if role == "output":
            require(sizes.get("checkpoint", 0) > 0 and sizes.get("logs", 0) > 0 and planned > 0,
                    "storage profile must include logs and the next durable checkpoint")
        result.append((role, str(path), planned))
    return result


def destinations(out, command, *, custody=None):
    paths = dict(output=Path(out), temporary=Path(gettempdir()))
    if "--embedding-cache" in command:
        paths["cache"] = Path(command[command.index("--embedding-cache") + 1])
    if custody is not None:
        paths["custody"] = Path(custody)
    return paths


def profile_subject(identity, workload, inputs, paths):
    volumes = {role: output_volume(path).stat().st_dev for role, path in paths.items()}
    return digest(encode(dict(host=identity, workload=workload, inputs=inputs, volumes=volumes)))


def observed_resources(profiles, work_id, *, identity, workload, inputs, paths, cap_ns, safety_floor_ns=None):
    subject = profile_subject(identity, workload, inputs, paths)
    result = dict(work_id=work_id, subject_sha256=subject, hard_cap_ns=cap_ns)
    try:
        require(identity, "clean source and target host identity required. Reprofile after freezing the checkout")
        row = complete_profile(profiles, work_id, subject)
        resources = locations(row.get("storage"), paths)
    except ValueError as error:
        return result | dict(reason_code="reprofile_required", reason=str(error), required_incremental_bytes=None)
    predicted = (row["duration_ns"] * 6 + 4) // 5
    need = max(predicted, cap_ns if safety_floor_ns is None else safety_floor_ns)
    if "startup_ns" in row:
        result["predicted_work_after_startup_ns"] = ((row["duration_ns"] - row["startup_ns"]) * 6 + 4) // 5
    return result | dict(predicted_ns=predicted, required_ns=need, start_basis=row["start_basis"],
                         reason_code="approval_required" if need > cap_ns else "priced",
                         required_additional_approved_seconds=shortfall_seconds(need, cap_ns),
                         evidence_sha256=row["evidence_sha256"], required_incremental_bytes=resources)
