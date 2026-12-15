"""Plan the qualification and final campaign and run authorized fixture routes."""
import argparse
from collections import Counter
from io import BytesIO
import json
from math import ceil
import os
from pathlib import Path
from platform import node
from shutil import disk_usage
import subprocess
import sys
from time import perf_counter_ns
from zipfile import ZipFile
from xml.etree.ElementTree import ParseError

from ..project import project_root
from ..wire import digest, encode, read_json, require
from . import approved_campaign, reviewed_qualification
from .beir_audit import HISTORICAL_TRAIN, qualification_spot, qualification_sweep, qualification_train
from .beir_index import QUALIFICATION_WIRE_CAPS, verify_qualification_wire
from .campaign_watchdog import qualification_history
from .certificate import PANEL
from .certificate_panel import (GATE_AUTHORITY_MODES, GATE_BLOCKS, UNITS as CERTIFICATE_UNITS,
                                arms_for as certificate_arms, qualification_audit as certificate_audit)
from .certificate_stress import checked_indices, levels as stress_levels, verify as verify_stress
from .components import audit_controlled_correction
from .data import file_hash, write_json
from .local_preflight import (OUTPUT_MINIMUM, PARTITION_STORAGE, native_probe, output_volume, require_storage,
                              storage_probe, storage_volumes)
from .musique import QUALIFICATION_TRAIN_PIN, qualification_replay as musique_replay
from .paired_design import NINE_ARMS
from .paired_inventory import durable_json
from .paired_study import study_lock, verify_execution
from .pilot_audit import audit_pilot
from .protected_admission import CALIBRATION as CALIBRATION_GATE, GATES, TRANSFER as TRANSFER_GATE, verify as verify_gate
from .quick_inputs import git_identity, hardware
from .quick import prior_summaries
from .quick_panels import BEIR_SPOT, BEIR_SPOTS, BEIR_SWEEP_CAPS, BEIR_SWEEP_OFFERS, historical_beir_model, sweep_corpora
from .quick_plan import V2, V2_STAGES, V2_STRESS_LEVELS, allocation, callback_runtime, compatible_timings, forecast
from .quick_process import (NS, PARENT_STOP, QUALIFICATION_DISPATCH_NS, available_ns, duration_ns, minimum_qualification_total,
                            monotonic_clock, owned_work_stop, parent_deadline, qualification_reserve_ns, qualification_work_ns,
                            provider_deadline, run_owned, shortfall_seconds, utc_stop_ns)
from .secondary_replay import PINS as MATCHED_REPLAYS, STRESS, VARIANTS as MATCHED_VARIANTS, audit as matched_replay
from .registration import calibration_report
from .resource_profile import destinations, load_profiles, observed_resources


QUALIFICATION = "qualification-v3"
FINAL = "final-campaign-v1"
LEDGER = "benchmark-readiness/20261208-benchmark-closure/closure-ledger.json"
CLOUD_TARGET = "Cloud platform qualification"
CUSTODY = "Exposure reconciliation"
REVIEW = "Natural and B06 reviewer pipeline"
PUBLICATION = "Publication archive and exhibits"
REVIEWED_FIXTURES = {
    "B05": {"test_benchmarks.py": ("test_hotpot_exports_every_offered_arm_and_recomputes_from_release_trace[True]",
                                 "test_beir_ranking_and_hotpot_unicode_offset_oracles")},
    "B08a-Software": {
        "test_benchmarks.py": ("test_public_versionqa_finishes_all_serving_before_opening_scoring_truth[software]",
                              "test_versionqa_report_replays_matched_upstream_artifact")},
    "B08a-Legal": {
        "test_benchmarks.py": ("test_public_versionqa_finishes_all_serving_before_opening_scoring_truth[legal]",),
        "test_final_power.py": ("test_final_release_rejects_a_resealed_versionqa_domain_swap",)},
    "B08b": {"test_benchmarks.py": ("test_history_panel_retains_independent_prefix_and_distinguishes_abstention",
                                  "test_history_preserves_two_offers_in_one_approved_family")},
    "B12": {
        "test_benchmarks.py": ("test_natural_replay_validates_original_time_and_regenerates_paired_tables",),
        "test_research_evidence.py": ("test_natural_review_handout_omits_unassigned_cases_and_provisional_answers",)},
}
OPERATIONAL_FIXTURES = REVIEWED_FIXTURES | {
    CLOUD_TARGET: {
        "test_campaign.py": ("test_detached_windows_controller_survives_launcher_exit",
                             "test_outer_campaign_watchdog_reaps_a_controller_and_its_stalled_child"),
        "test_model_transport.py": ("test_stalled_model_callback_is_bounded_and_reaped",),
        "test_cloud_preview.py": ("test_cloud_preview_cost_timebox_and_protected_disk",),
    },
    CUSTODY: {
        "test_paired_study.py": ("test_paired_exposure_rejects_renamed_sibling_partial_family_and_stale_journal",),
        "test_research_evidence.py": ("test_prelock_development_reservation_checks_authentic_family_before_use",
                                      "test_observed_packet_exposure_is_journaled_without_claiming_approval"),
        "test_research_assurance.py": ("test_transfer_freeze_cannot_omit_all_exposure_inputs",),
    },
    REVIEW: {
        "test_research_evidence.py": ("test_correction_v2_preserves_occurrences_and_authenticates_adjudication",
                                      "test_natural_review_handout_omits_unassigned_cases_and_provisional_answers",
                                      "test_two_reviewers_must_use_snapshot_matched_support"),
        "test_research_assurance.py": ("test_reviewed_correction_requires_a_separate_import_pin_before_worker",),
    },
    PUBLICATION: {
        "test_paired_archive.py": ("test_partial_paired_archive_repeats_restore_and_production_rejects_fixture_approval",),
        "test_approved_campaign.py": (
            "test_named_private_return_round_trip_preserves_terminal_state[complete]",
            "test_named_private_return_round_trip_preserves_terminal_state[interrupted]",
            "test_named_private_return_round_trip_preserves_terminal_state[failed]",
            "test_named_hard_deadline_return_preserves_raw_evidence_without_scoring",
            "test_merge_indexes_compatible_named_replays_without_promoting_interruptions",
        ),
        "test_research_evidence.py": ("test_raw_archive_import_rejects_traversal_and_checks_digest",
                                      "test_private_diagnostic_archive_validates_before_publishing"),
        "test_final_power.py": ("test_operating_exhibits_preserve_unmeasured_conditions_and_bind_their_data",),
    },
}
FIXTURES = {"B00", "B01", "B03", "Registration negative controls", "Recovery and audit tampering", "Guarded simulations", *OPERATIONAL_FIXTURES}
FIVE_HOURS = 18_000
EXIT_INCOMPLETE, EXIT_INVALID, EXIT_FAILED, EXIT_TIMEOUT = 3, 2, 1, 124
REAL_QUALIFICATION = {"REAL_AUDITED_SAMPLE", "REAL_AUDITED_FULL"}
QUALIFICATION_DECISIONS = dict(software_coverage="PARTIAL", real_route_coverage="PARTIAL", full_workload_coverage="PARTIAL",
                               scientific_eligibility="UNVERIFIED", launch_readiness="PARTIAL")
PAIRED_REHEARSAL = "Crossed paired-study"
DEVELOPMENT = "Dedicated final-development"
DEVELOPMENT_PLAN = "configs/final-development-v1.json"
CERTIFICATE_REFERENCE = "configs/research-extensions-live.json"
CERTIFICATE_TIMINGS = "benchmark-results/20261204-031138-d31a4b79/run.json"
CERTIFICATE_TIMINGS_PIN = "7ca20d4265d5cd1e905afb301468d6e0e5a506f5d88750e59158d91dd72c2b0c"
CERTIFICATE_ROUTES = {f"{PANEL}-{unit}": unit for unit in CERTIFICATE_UNITS}
MUSIQUE = "B05-MuSiQue"
PACKING = "Equal-cap packing"
VERSIONQA = "VersionQA mapping"
PRIVATE_REPLAY = "Private evidence replay"
BEIR_WIRE = "BEIR wire parity"
BEIR_SWEEP = "BEIR timing sweep"
PARTITION_RECEIPTS = {STRESS: "stress-execution.json", BEIR_SWEEP: "qualification-audit.json", BEIR_WIRE: "execution.json"}
LIVE_VERSIONRAG = "Live VersionRAG"
RELEASE = "benchmark-readiness/20261205-final-engineering"
RELEASE_PIN = "c8db7fcf954efcf662b5fef696e15cb0b0244f4e679f55ec1d79be267b59984d"
DEVELOPMENT_SAMPLES = {"B02": 3, "Calibration": 4, "B06": 1}
BEIR_SPOT_ROUTES = {f"B04-{name}": name for name in BEIR_SPOTS}
ALL_STRESS_INDICES = list(range(len(V2_STRESS_LEVELS)))
REAL_SAMPLES = {PAIRED_REHEARSAL, PRIVATE_REPLAY, VERSIONQA, BEIR_WIRE, BEIR_SWEEP, *DEVELOPMENT_SAMPLES, *BEIR_SPOT_ROUTES,
                *CERTIFICATE_ROUTES, MUSIQUE, PACKING, *MATCHED_REPLAYS}
REHEARSAL_PATHS = {"development", "profile", "worker_python", "models", "library"}
DEVELOPMENT_PATHS = (REHEARSAL_PATHS - {"profile"}) | {"execution_manifest"}
PACKING_PATHS = {"data", "retained", "library", "models", "worker_python", "execution_manifest"}
DEVELOPMENT_SAMPLE_PATHS = (REHEARSAL_PATHS - {"profile"}) | {"model_check"}
BEIR_WIRE_PATHS = {"data", "historical_worker", "model_check", "models", "worker_python"}
PAIRED_PATHS = {"public", "truth", "registration", "worker_python", "models", "library", "study_attestation",
                "exposure_registry", "development_use_journal", "execution_anchor"}
PAIRED_DIGESTS = {"study_attestation_sha256", "execution_anchor_sha256"}
OPERATOR_PATHS = {"wheelhouse", "native_library", "versionqa_data", "matched_replay", "packing_replay", "stress_replay", "build_source"}
OPERATOR_GROUPS = {"paired_rehearsal": REHEARSAL_PATHS, "private_replay": {"archive", "development"},
                   "dedicated_development": DEVELOPMENT_PATHS, "dedicated_replay": {"source", "development"},
                   "packing_development": PACKING_PATHS,
                   "development_samples": DEVELOPMENT_SAMPLE_PATHS,
                   "beir_wire": BEIR_WIRE_PATHS, "beir_spots": BEIR_WIRE_PATHS | {"pilot"},
                   "beir_replay": {"data", "source"}, "musique_replay": {"source", "scorer"}}
PHASES = {
    "A": ("Reproduce the qualified build", ()),
    "B": ("Development and feasibility", ("A",)),
    "C": ("Eligibility and design", ("B",)),
    "D": ("Primary paired estimation", ("C",)),
    "E": ("Mechanisms and secondary experiments", ("C",)),
    "F": ("Natural and external transfer", ("C",)),
    "G": ("Separately justified historical confirmation", ("C",)),
    "H": ("Independent audit and release", ("D", "E", "F")),
}


def coverage(root):
    raw = (root / LEDGER).read_bytes()
    rows = read_json(raw)["coverage"]
    ids = [row["route"] for row in rows]
    legacy = [row["route"] for row in rows if row["legacy_v2"]]
    require(len(ids) == len(set(ids)) and set(legacy) == {stage.id for stage in V2_STAGES}
            and FIXTURES.union(GATES, REAL_SAMPLES, {DEVELOPMENT, LIVE_VERSIONRAG}) == set(ids),
            "qualification ledger and executable route rosters disagree")
    require({row["route"] for row in rows if row["status"] == "OUTSIDE_APPROVED_SCOPE"} == set(GATES) | {LIVE_VERSIONRAG},
            "qualification ledger differs from the admitted scope")
    require([row["appendix_id"] for row in rows] == list(range(1, 46))
            and all(type(row["variant_dimensions"]) is dict and row["variant_dimensions"]
                    and all(type(values) is list and values and all(type(value) is str and value for value in values)
                            and len(values) == len(set(values)) for values in row["variant_dimensions"].values()) for row in rows),
            "qualification ledger is missing a required route or its variants")
    operations = {"protected-calibration": CALIBRATION_GATE, "historical-freeze": CALIBRATION_GATE,
                  "historical-primary": CALIBRATION_GATE}
    require({operations.get(name, name) for name in approved_campaign.OPERATIONS} <= set(ids),
            "a final campaign operation has no qualification route")
    dimensions = {row["route"]: row["variant_dimensions"] for row in rows}
    expected = {
        PAIRED_REHEARSAL: {"arm": list(NINE_ARMS)},
        BEIR_SWEEP: {"corpus": list(BEIR_SWEEP_OFFERS), "timing": list(BEIR_SWEEP_CAPS)},
        BEIR_WIRE: {"corpus": list(QUALIFICATION_WIRE_CAPS)},
        TRANSFER_GATE: {"panel": list(GATES[TRANSFER_GATE])},
    }
    for route, unit in CERTIFICATE_ROUTES.items():
        table = dict(version=1, final_ns=0, bins={}) if unit == "admission" else None
        arms = list(certificate_arms(unit, "full100", table, v2=True))
        expected[route] = {"arm": arms}
        if unit == "gate":
            arms.extend(GATE_AUTHORITY_MODES)
            expected[route]["witness"] = list(GATE_BLOCKS)
        elif unit == "stress":
            expected[route]["unit"] = [f"edits-{edits}-deadline-{deadline}-load-{load}" for edits, deadline, load in V2_STRESS_LEVELS]
    for route, axes in expected.items():
        for axis, variants in axes.items():
            require(dimensions[route].get(axis) == variants, f"qualification variants differ from production: {route} {axis}")
    return rows, digest(raw)


def config(path):
    if path is None:
        return {}
    raw = read_json(path.read_bytes())
    require(type(raw) is dict and raw.get("schema") == 1 and type(raw.get("schema")) is int
            and raw.keys() <= OPERATOR_PATHS | OPERATOR_GROUPS.keys() |
            {"schema", "paired", "minimum_output_free_bytes", "provider_stop_utc", "beir_sweep", "certificate_stress_indices", "final_operations",
             "reviewed_samples", "resource_profile", "timing_history", "beir_wire_corpora"},
            "invalid campaign operator config")
    paths = {}
    for key, value in raw.items():
        if key == "final_operations":
            paths[key] = approved_campaign.bindings(value, path.resolve().parent)
        elif key == "reviewed_samples":
            require(type(value) is dict and value.keys() <= reviewed_qualification.ROUTES.keys()
                    and all(type(item) is str and item.strip() for item in value.values()), "invalid reviewed sample manifests")
            paths[key] = {name: (path.resolve().parent / item).resolve() for name, item in value.items()}
        elif key == "resource_profile":
            require(type(value) is dict and value.keys() == {"path", "sha256"} and
                    all(type(item) is str and item.strip() for item in value.values()), "invalid resource profile binding")
            paths[key] = (path.absolute().parent / value["path"], value["sha256"])
        elif key == "beir_sweep":
            fields = BEIR_WIRE_PATHS | {"pilot"}
            require(type(value) is dict and fields <= value.keys() <= fields | {"protocol", "corpora"}
                    and all(type(value[name]) is str and value[name].strip() for name in fields), "invalid beir_sweep inputs")
            protocol = value.get("protocol", "longer-wall-v3")
            require(type(protocol) is str and protocol in BEIR_SWEEP_CAPS, "unknown BEIR sweep wall profile")
            paths[key] = {name: (path.resolve().parent / value[name]).resolve() for name in fields} | dict(
                protocol=protocol, corpora=sweep_corpora(value.get("corpora", list(BEIR_SWEEP_OFFERS))))
        elif key == "paired":
            require(type(value) is dict and value.keys() <= PAIRED_PATHS | PAIRED_DIGESTS | {"device"}, "invalid paired operator fields")
            require(all(type(item) is str and item.strip() for item in value.values()), "invalid paired operator field value")
            paths[key] = {k: (path.resolve().parent / v).resolve() if k in PAIRED_PATHS else v for k, v in value.items()}
        elif key in OPERATOR_GROUPS:
            fields = OPERATOR_GROUPS[key]
            extra = {"source_checkout"} if key in {"dedicated_development", "packing_development"} else set()
            require(type(value) is dict and fields <= value.keys() <= fields | extra
                    and all(type(item) is str and item.strip() for item in value.values()), f"invalid {key} inputs")
            paths[key] = {k: (path.resolve().parent / v).resolve() for k, v in value.items()}
        elif key == "minimum_output_free_bytes":
            require(type(value) is int and value > 0, "qualification disk headroom must be positive integer bytes")
            paths[key] = value
        elif key == "provider_stop_utc":
            require(type(value) is str, "provider_stop_utc must be a UTC timestamp")
            utc_stop_ns(value)
            paths[key] = value
        elif key == "certificate_stress_indices":
            paths[key] = checked_indices(value)
        elif key == "beir_wire_corpora":
            paths[key] = sweep_corpora(value)
        elif key != "schema":
            require(type(value) is str and value.strip(), f"invalid configured {key} path")
            paths[key] = (path.resolve().parent / value).resolve()
    return paths


def fixture_command(root, out, route, paths):
    python = sys.executable
    if route == "B00":
        wheels = paths.get("wheelhouse")
        if not wheels or not wheels.is_dir():
            return None, "offline B00 requires a compatible verified controller wheelhouse"
        return [python, root / "tools/verify_fixture.py", "--out", out / "B00", "--wheelhouse", wheels], None
    if route == "B03":
        return [python, "-m", "prima_act.benchmarks", "race", "--out", out / "B03", "--stress-offers", 2048], None
    if route == "Guarded simulations":
        return [python, root / "tools/verify_frozen_simulations.py", "--qualification", "--out", out / "simulations"], None
    if route in OPERATIONAL_FIXTURES:
        if route in REVIEWED_FIXTURES and not (paths.get("native_library") and paths["native_library"].is_file()):
            return None, "reviewed-route fixtures need the configured compatible native library"
        cases = [f"{root / 'tests' / name}::{test}" for name, tests in OPERATIONAL_FIXTURES[route].items() for test in tests]
        return [python, "-m", "pytest", "-q", "-p", "no:cacheprovider", *cases,
                "--junitxml", out / f"fixture-{route.split()[0]}.xml"], None
    library = paths.get("native_library")
    if not library or not library.is_file():
        return None, "synthetic paired tests require an explicit compatible native library"
    selected = ("crossed_builder or paired_exposure" if route == "Registration negative controls"
                else "anchored_windows_watchdog or execution_inventory or recover_abandoned "
                     "or retry_edit_interleavings or open_loop_follower")
    return [python, "-m", "pytest", "-q", "-p", "no:cacheprovider", root / "tests/test_paired_study.py",
            root / "tests/test_certificate.py", "-k", selected, "--junitxml", out / f"fixture-{route.split()[0]}.xml"], None


def release_replay(root, out, route, paths):
    command = [sys.executable, str(root / "tools/verify_final_release.py"), "--release", str(root / RELEASE),
               "--expected-sha256", RELEASE_PIN, "--receipt", str(out / route / "receipt.json")]
    if route == VERSIONQA:
        data = paths.get("versionqa_data")
        if not data or not all((data / f"versionqa-{domain}").is_dir() for domain in ("software", "legal")):
            return None, "both pinned VersionQA original source directories are required", {}
        return command + ["--versionqa-data", str(data)], None, {"domain": ["software", "legal"], "review": ["exact"]}
    inputs = paths.get("private_replay", {})
    if not inputs or not inputs["archive"].is_file() or not inputs["development"].is_dir():
        return None, "the pinned restricted archive and exposed development directory are required", {}
    return command + ["--restricted-archive", str(inputs["archive"]), "--development", str(inputs["development"])], None, {
        "host": ["same-host"], "projection": ["strict-retry", "MuSiQue-packing"], "check": ["verified"]}


def release_diagnostic_command(root, route):
    release = root / RELEASE
    manifest = release / "manifest.json"
    require(file_hash(manifest) == RELEASE_PIN, "historical diagnostic release differs from its pinned manifest")
    files = read_json(manifest.read_bytes())["files"]
    packing = route == PACKING
    plan = release / ("packing-execution-plan.json" if packing else "execution-plan.json")
    observations = release / ("packing-observations.json" if packing else "development/observations.json")
    script = root / ("tools/final_packing_evidence.py" if packing else "tools/final_evidence.py")
    require(all(file_hash(path) == files[path.relative_to(release).as_posix()]["sha256"] for path in (plan, observations)),
            "historical diagnostic plan or observations changed")
    return list(map(str, [sys.executable, "-B", script, "--execution-plan" if packing else "--execution-manifest", plan,
                          "--published-observations", observations]))


def frozen_diagnostic(root, out, route, inputs, variants):
    packing = route == PACKING
    fields = PACKING_PATHS if packing else DEVELOPMENT_PATHS
    checkout = inputs.get("source_checkout", root)
    offers, seconds = (6, 900) if packing else (15, 3450)
    script = "tools/measure_final_packing.py" if packing else "tools/measure_development_v2.py"
    args = ["--qualification"] if packing else ["final-development", "--seconds", seconds]
    command = [sys.executable, checkout / script, *args, "--out", out / route, "--device", "cuda"]
    for key in sorted(fields & inputs.keys()):
        command.extend(("--" + key.replace("_", "-"), inputs[key]))
    command = list(map(str, command))
    missing = sorted(key for key in fields if key not in inputs or not inputs[key].exists())
    reason = ", ".join(missing) if missing else None
    identity = {}
    if reason is None:
        try:
            env = os.environ | {"PYTHONPATH": str(checkout / "src"), "PRIMA_PROJECT_ROOT": str(checkout)}
            preview = subprocess.run([*command, "--plan-only"], cwd=checkout, env=env, capture_output=True, timeout=45)
            require(preview.returncode == 0, "diagnostic assets or committed manifest failed the production preflight")
            receipt = read_json(preview.stdout)
            require(receipt["execution_sha256"] == file_hash(inputs["execution_manifest"]) and receipt["planned_offers"] == offers
                    and receipt["cap_seconds" if packing else "seconds"] == seconds,
                    "diagnostic preflight changed the manifest, offer count or wall cap")
            identity = dict(execution_manifest_sha256=receipt["execution_sha256"], run_checkout=str(checkout))
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as err:
            reason = str(err)
    return dict(command=None if reason else command, allocated_seconds=seconds + 15, status="BLOCKED" if reason else "NOT_RUN",
                reason=reason, planned_offers=offers, evidence_class="previously exposed frozen CUDA diagnostic",
                tested_variant=variants | {"execution_manifest_sha256": identity.get("execution_manifest_sha256")}, **identity)


def development_sample(root, out, route, inputs, seconds, *, stress_indices=()):
    required = {**inputs, "development": inputs["development"] / "manifest.json"}
    missing = sorted(key for key, path in required.items() if not path.is_file())
    if missing:
        return None, "missing development assets: " + ", ".join(missing)
    frozen = read_json((root / DEVELOPMENT_PLAN).read_bytes())
    try:
        raw_check = inputs["model_check"].read_bytes()
        model_check = read_json(raw_check)
        require(type(model_check) is dict and type(model_check.get("model")) is dict,
                "model callback receipt is malformed")
        require(callback_runtime(model_check["model"].get("runtime"), "cuda"),
                "model callback runtime is missing or malformed")
    except (OSError, ValueError) as error:
        return None, f"{error}. Capture a bounded callback receipt for the configured inputs."
    if (file_hash(required["development"]) != frozen["development_sha256"]
            or model_check.get("status") != "model_callbacks_verified"
            or model_check.get("model", {}).get("device") != "cuda"
            or model_check["model"].get("manifest_sha256") != file_hash(inputs["models"])
            or model_check["model"].get("worker_sha256") != file_hash(root / "tools/model_worker.py")):
        return None, ("development partition or model callback receipt differs from the pinned CUDA inputs. "
                      "Restore the pinned partition or capture a bounded callback receipt on the intended host.")
    unit = CERTIFICATE_ROUTES.get(route)
    common = ["--out", out / route, "--development-sha256", frozen["development_sha256"], "--model-check-sha256", digest(raw_check)]
    command = [sys.executable, "-B", "-m"]
    if stress_indices:
        command.extend(("prima_act.benchmarks.certificate_stress", *common,
                        "--historical-schedule", root / CERTIFICATE_REFERENCE, "--embedding-cache", out / ".certificate-embeddings"))
        for index in stress_indices:
            command.extend(("--index", index))
    else:
        command.extend(("prima_act.benchmarks.quick_work", PANEL if unit else route, *common,
                        "--device", "cuda", "--profile", V2, "--stage-seconds", seconds))
    if unit and not stress_indices:
        command.extend(("--certificate-unit", unit, "--historical-schedule", root / CERTIFICATE_REFERENCE,
                        "--embedding-cache", out / ".certificate-embeddings",
                        "--index", 0))
    elif not unit:
        command.extend(("--count", DEVELOPMENT_SAMPLES[route]))
    for key, path in sorted(inputs.items()):
        command.extend(("--" + key.replace("_", "-"), path))
    return list(map(str, command)), None


def certificate_allocation(root, route):
    unit = CERTIFICATE_ROUTES[route]
    if unit == "drift":
        return 750
    if unit == "depth":
        # Four arms at the largest observed cell wall, plus cold setup and headroom.
        return ceil((4 * 162.140 + 100) * 1.2 + 25)
    raw = (root / CERTIFICATE_TIMINGS).read_bytes()
    require(digest(raw) == CERTIFICATE_TIMINGS_PIN, "historical certificate timing evidence changed")
    timing, = (row for row in read_json(raw)["stages"] if row["id"] == route)
    require(timing["status"] == "complete/audited" and timing["coverage"] == "full", "certificate timing is incomplete")
    return ceil(timing["elapsed_seconds"] * 1.5 + 45)


def beir_corpus_ready(data, name):
    return (data / f"beir/{name}.zip").is_file() and (data / f"beir/index/{name}/manifests").is_dir()


def beir_sample(root, out, route, inputs, names, flags):
    missing = [key for key, path in inputs.items() if key != "data" and not path.is_file()]
    missing.extend(f"{name} release or index" for name in names if not beir_corpus_ready(inputs["data"], name))
    if missing:
        return None, ", ".join(missing)
    if "pilot" in inputs:
        design = BEIR_SPOT if route == BEIR_SWEEP else BEIR_SPOTS[next(iter(names))]
        if any(file_hash(inputs[key]) != design[f"{key}_sha256"] for key in ("pilot", "model_check")):
            return None, "BEIR pilot or model callback receipt differs from the prespecified digest"
    try:
        historical_beir_model(inputs["model_check"], inputs["historical_worker"], inputs["models"])
    except (OSError, ValueError) as error:
        return None, str(error)
    command = [sys.executable, root / "tools/run_beir_research.py", *flags, "--out", out / route]
    for key, path in sorted(inputs.items()):
        command.extend(("--" + key.replace("_", "-"), path))
    return list(map(str, command)), None


def select_qualification_units(row, units, costs, *, axis, flag, overhead=0):
    values = {str(unit) for unit in units}
    command = iter(row["command"])
    selected = []
    for argument in command:
        if argument == flag:
            value = next(command)
            if value not in values:
                continue
            selected.extend((argument, value))
        else:
            selected.append(argument)
    variant = row["tested_variant"] | {axis: units}
    if axis == "corpora":
        variant.update(projected=18 * len(units), timed=9 * len(units))
    return dict(command=selected, tested_variant=variant,
                allocated_seconds=overhead + sum(costs[unit] for unit in units))


def retry_plan(routes, allocated_seconds, *, overrides=None):
    budget = minimum_qualification_total(duration_ns(allocated_seconds))
    quoted = ",".join("'" + route.replace("'", "''") + "'" for route in routes)
    config_name = "$nextOperatorConfig" if overrides else "$operatorConfig"
    return dict(routes=routes, budget_seconds=budget, reason_code="new_session" if budget else "unplaceable",
                prerequisites=["fresh private run path", "same verified input bindings"]
                + (["merge operator_overrides into $nextOperatorConfig beside the original config"] if overrides else []),
                plan_command=(f".\\Run-PrimaAct.ps1 -Mode Plan -Config {config_name} -RunPath $nextRun "
                              f"-Route {quoted} -BudgetSeconds {budget}") if budget else None)


def row_followup(row):
    route = row["route"]
    partitions = row["admission"]["partition_units"]
    if not partitions:
        return retry_plan([route], row["allocated_seconds"])
    remaining = [unit for unit in partitions if unit["id"] not in row.get("verified_units", ())]
    if not remaining:
        return None
    ids = [unit["id"] for unit in remaining]
    overhead = 90 if route == BEIR_SWEEP else 30 if route == BEIR_WIRE else 0
    allowance = overhead + sum(unit["bundled_child_seconds"] + unit.get("audit_dispatch_seconds", 0)
                               for unit in remaining)
    overrides = ({"beir_sweep": {"corpora": ids}} if route == BEIR_SWEEP else
                 {"beir_wire_corpora": ids} if route == BEIR_WIRE else {"certificate_stress_indices": ids})
    return retry_plan([route], allowance, overrides=overrides) | {"operator_overrides": overrides}


def resource_evidence(settings):
    if binding := settings.get("resource_profile"):
        try:
            return load_profiles(*binding), None
        except (OSError, ValueError) as error:
            return {}, str(error)
    return {}, None


def qualification_resources(row, out, profiles, identity, hash_input):
    command, route = row["command"], row["route"]
    if "--worker-python" not in command and "--manifest" not in command and route != PAIRED_REHEARSAL:
        return None
    paths = destinations(out / route, command)
    if route == PAIRED_REHEARSAL:
        paths["custody"] = out / "paired-rehearsal" / "anchor"
    inputs = {}
    for flag in ("worker-python", "models", "library", "historical-worker", "historical-schedule",
                 "model-check", "manifest", "profile", "execution-manifest", "development", "pilot"):
        option = "--" + flag
        if option in command:
            path = Path(command[command.index(option) + 1])
            if flag == "development":
                path = path / "manifest.json"
            if path.is_file():
                inputs[flag] = hash_input(path)
    if "--data" in command:
        data = Path(command[command.index("--data") + 1])
        names = row["tested_variant"].get("corpora", row["tested_variant"].get("corpus", []))
        if route in BEIR_SPOT_ROUTES:
            names = [BEIR_SPOT_ROUTES[route]]
        inputs["corpus_bindings"] = {}
        for name in names:
            folder = data / "beir"
            archive = folder / f"{name}.zip"
            manifests = (folder / "index" / name / "manifests").glob("*.json")
            inputs["corpus_bindings"][name] = dict(
                archive=hash_input(archive) if archive.is_file() else None,
                index_manifests={manifest.name: hash_input(manifest) for manifest in sorted(manifests)})
    variant = row.get("tested_variant")
    units = row["admission"]["partition_units"]
    if not units:
        return [observed_resources(profiles, route, identity=identity, workload=variant,
                                   inputs=inputs, paths=paths, cap_ns=row["admission"]["required_ns"])]
    axis = "corpora" if route == BEIR_SWEEP else "corpus" if route == BEIR_WIRE else "stress_indices"
    return [observed_resources(profiles, f"{route}/{unit['id']}", identity=identity,
                               workload=(variant | {axis: [unit["id"]]}) if axis != "corpora" else
                               (variant | {"corpora": [unit["id"]], "projected": 18, "timed": 9}),
                               inputs=(inputs | {"corpus_bindings": {unit["id"]: inputs["corpus_bindings"][unit["id"]]}}
                                       if axis in {"corpora", "corpus"} else inputs),
                               paths=paths, cap_ns=duration_ns(unit["bundled_child_seconds"])) | {"partition": unit["id"]}
            for unit in units]


SPLIT_TIMING = "PRIMA_SPLIT_TASK_TIMING"


def qualification_plan(root, out, paths, budget, routes=(), *, provider_seconds=None, provider_stop_ns=None,
                       inspect_host=False, clock=perf_counter_ns, split_task=False):
    rows, roster_hash = coverage(root)
    selected = set(routes)
    require(len(selected) == len(routes) and selected <= {row["route"] for row in rows},
            "follow-up routes must be unique names from the qualification inventory")
    require(not selected or budget <= 18000, "a targeted follow-up exceeds five hours")
    if "B01" in selected:
        selected.add("B00")
    reserve = qualification_reserve_ns(budget) // NS
    dispatch_headroom = QUALIFICATION_DISPATCH_NS // NS
    prior = {stage.id: stage for stage in V2_STAGES}
    historical_timings = {}
    timing_rejections = Counter()

    def ignore_timing(reason):
        timing_rejections[reason] += 1

    if history := paths.get("timing_history"):
        try:
            target_host = hardware()
            target_host.pop("ram_available_bytes")
            for gpu in target_host["gpu"]:
                gpu.pop("free_mib")
            revision, source_pin = git_identity(root)
            target = dict(host=target_host, code=revision, working_source_sha256=source_pin)
            historical_timings = compatible_timings(prior_summaries(history / "current", reject=ignore_timing),
                                                    target, reject=ignore_timing)
        except (OSError, ValueError, subprocess.SubprocessError):
            ignore_timing("target-fingerprint-unavailable")
    work = []
    expandable = {}
    for source in rows:
        route = source["route"]
        row = dict(route=route, coverage=source["variant_dimensions"], source_entry=source["source_entry"],
                   acceptance=source["acceptance"], status="NOT_RUN")
        if selected and route not in selected:
            row.update(reason="outside this targeted follow-up", status="OUTSIDE_APPROVED_SCOPE"
                       if source["status"] == "OUTSIDE_APPROVED_SCOPE" else "NOT_RUN")
        elif manifest := paths.get("reviewed_samples", {}).get(route):
            try:
                variant, _, assets, *_ = reviewed_qualification.plan(manifest, route)
                row.update(command=[sys.executable, "-B", "-m", "prima_act.benchmarks.reviewed_qualification", route,
                                    "--manifest", str(manifest), "--manifest-sha256", variant["manifest_sha256"],
                                    "--out", str(out / route)],
                           allocated_seconds=variant["wall_seconds"] + 15, tested_variant=variant,
                           runtime_library=str(assets["library"]),
                           evidence_class="independently approved exposed development workload")
            except (OSError, ValueError, KeyError, TypeError) as error:
                row.update(status="BLOCKED", reason=str(error))
        elif route in FIXTURES - {"B01"}:
            cmd, reason = fixture_command(root, out, route, paths)
            row.update(command=list(map(str, cmd)) if cmd else None, reason=reason, evidence_class="synthetic or shipped fixtures",
                       allocated_seconds=(90 if route in {"Guarded simulations", "B12"} else
                                          45 if route in REVIEWED_FIXTURES or route not in prior else
                                          allocation(forecast(prior[route], historical_timings))))
            if route in historical_timings:
                row.update(timing_source="comparable complete local fixture timing plus 20% headroom",
                           measured_seconds=historical_timings[route])
            if route == "Guarded simulations":
                row["tested_variant"] = dict(scope="synthetic planning", shared_scenarios=6, shared_trials=3,
                                             shared_planned_blocks=12, shared_bootstrap_draws=160)
            elif route == CLOUD_TARGET:
                row["tested_variant"] = dict(target="local Windows fixture", workflows=["preview", "detached", "stop",
                                                                                       "stalled callback", "worker cleanup"])
            elif route in OPERATIONAL_FIXTURES:
                row["tested_variant"] = dict(scope="synthetic operational fixture",
                                             cases=[test for tests in OPERATIONAL_FIXTURES[route].values() for test in tests])
            if reason:
                row["status"] = "BLOCKED"
        elif route == "B01":
            row.update(depends_on="B00", reason="independent scoring shares the B00 install and fixture receipt",
                       evidence_class="shipped fixtures", allocated_seconds=0)
        elif route in DEVELOPMENT_SAMPLES and (inputs := paths.get("development_samples")):
            seconds = 5400 if route == "B02" else allocation(forecast(prior[route], historical_timings))
            command, reason = development_sample(root, out, route, inputs, seconds)
            variants = {
                "B02": {"policy": ["full100", "fixed32", "fixed64", "fixed68", "prefix", "probe68"],
                        "regime": ["cold", "warm-matched", "saturated", "without-journal"]},
                "Calibration": {"scope": "development-diagnostic", "policy": ["prefix", "full100"]},
                "B06": {"review": "controlled", "control": ["ordinary", "incumbent", "recheck", "sham"], "perturbations": 5},
            }[route]
            row.update(command=command, reason=reason, status="BLOCKED" if reason else "NOT_RUN",
                       allocated_seconds=seconds, evidence_class="previously exposed WikiFactDiff CUDA development",
                       tested_variant=variants | {"histories": DEVELOPMENT_SAMPLES[route]})
        elif route in CERTIFICATE_ROUTES and (inputs := paths.get("development_samples")):
            unit = CERTIFICATE_ROUTES[route]
            indices = checked_indices(paths.get("certificate_stress_indices", [2])) if unit == "stress" else []
            available = stress_levels(root / CERTIFICATE_REFERENCE) if indices else []
            seconds = sum(available[i]["stage_seconds"] + 15 for i in indices) if indices else certificate_allocation(root, route)
            command, reason = development_sample(root, out, route, inputs, seconds, stress_indices=indices)
            variants = {"certificate_unit": unit, "profile": V2}
            if indices:
                variants.update(stress_indices=indices)
                if command:
                    variants.update(model_check_sha256=file_hash(inputs["model_check"]),
                                    engine_assets_sha256={name: file_hash(inputs[name]) for name in ("library", "worker_python")})
                row["stress_level_plan"] = [level | dict(selection="requested" if level["index"] in indices else "unrequested",
                                                         separate_budget_seconds=minimum_qualification_total(
                                                             duration_ns(level["stage_seconds"] + 15))) for level in available]
            row.update(command=command, reason=reason, status="BLOCKED" if reason else "NOT_RUN",
                       allocated_seconds=seconds, evidence_class="previously exposed matched CUDA certificate development",
                       timing_source=("local GTX 1650 partial runs; four-cell conservative allowance, completion unmeasured"
                                      if unit == "depth" else "historical Windows GTX 1650 timing with margin; current runtime unmeasured"),
                       tested_variant=variants)
            if command and not selected and len(indices) > 1:
                expandable[route] = (indices, {i: available[i]["stage_seconds"] + 15 for i in indices},
                                     dict(axis="stress_indices", flag="--index"))
        elif route == PAIRED_REHEARSAL and (inputs := paths.get("paired_rehearsal")):
            missing = [key for key, path in inputs.items() if not path.exists()]
            seconds = 750 if budget <= 900 else 1200
            command = [sys.executable, root / "tools/rehearse_local_paired.py", "--out", out / "paired-rehearsal",
                       "--seconds", seconds]
            for key, path in sorted(inputs.items()):
                command.extend(("--" + key.replace("_", "-"), path))
            command = list(map(str, command))
            reason = ", ".join(missing) if missing else None
            if reason is None:
                try:
                    preview = subprocess.run([*command, "--plan-only"], cwd=root, capture_output=True, timeout=45)
                    if preview.returncode:
                        detail = (preview.stderr or b"").decode("utf-8", errors="replace").strip().splitlines()
                        reason = ("Paired rehearsal production preflight failed. Restore the exact assets or reprofile the clean target host. "
                                  + (detail[-1] if detail else f"Exit {preview.returncode}."))
                    else:
                        report = read_json(preview.stdout)
                        counts = report["counts"]
                        require(counts["cells"] == counts["scheduled_arm_offers"] == 9,
                                "paired rehearsal preflight did not recover all nine arms")
                        minimum = report.get("minimum_wall_seconds", 0)
                        require(type(minimum) is int and 0 <= minimum <= 1200,
                                "complete rehearsal needs a bounded profile that fits the 1200-second cap")
                        if minimum > seconds:
                            seconds = 1200
                            command[command.index("--seconds") + 1] = str(seconds)
                        row.update(paired_minimum_wall_seconds=minimum, cold_profile_seconds=report.get("cold_profile_seconds"),
                                   registered_output_floor_bytes=report.get("minimum_output_free_bytes"))
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as err:
                    reason = str(err)
            row.update(command=None if reason else command, allocated_seconds=seconds + 15,
                       status="BLOCKED" if reason else "NOT_RUN", reason=reason,
                       evidence_class="real previously exposed local CUDA sample", planned_arms=9,
                       tested_variant=dict(edit="changing", histories=1, load_levels=1, deadline_levels=1))
        elif route == DEVELOPMENT and paths.get("dedicated_replay") and not paths.get("dedicated_development"):
            replay = paths["dedicated_replay"]
            ready = (replay["development"] / "manifest.json").is_file() and (replay["source"] / "execution.json").is_file()
            command = release_diagnostic_command(root, route) + ["--run", str(replay["source"]), "--development",
                                                                  str(replay["development"]), "--out", str(out / route)] if ready else None
            row.update(command=command, allocated_seconds=90, status="NOT_RUN" if ready else "BLOCKED",
                       reason=None if ready else "frozen diagnostic capture or exposed development snapshot unavailable",
                       evidence_class="offline replay of authentic dedicated final-development controls",
                       tested_variant=dict(scope="historical replay", histories=3, matched_policies=5, offers=15))
        elif route == DEVELOPMENT or route == PACKING and paths.get("packing_development"):
            key = "dedicated_development" if route == DEVELOPMENT else "packing_development"
            row.update(frozen_diagnostic(root, out, route, paths.get(key, {}), source["variant_dimensions"]))
        elif route in GATES:
            command = [sys.executable, "-B", "-m", "prima_act.benchmarks.protected_admission",
                       "--route", route, "--out", str(out / route)]
            row.update(command=command, allocated_seconds=60, evidence_class="production CLI denial without data",
                       tested_variant={"gate": ["rehearsal-denial"], "cases": list(GATES[route])},
                       inference_status="OUTSIDE_APPROVED_SCOPE")
        elif route in {PRIVATE_REPLAY, VERSIONQA}:
            command, reason, variants = release_replay(root, out, route, paths)
            row.update(command=command, allocated_seconds=240, evidence_class="offline replay of authentic historical evidence",
                       tested_variant=variants, status="BLOCKED" if reason else "NOT_RUN", reason=reason)
        elif route == MUSIQUE and (inputs := paths.get("musique_replay")):
            quick = inputs["source"] / "quick-receipt.json"
            ready = quick.is_file() and file_hash(quick) == QUALIFICATION_TRAIN_PIN and inputs["scorer"].is_dir()
            command = [sys.executable, "-B", "-m", "prima_act.benchmarks.musique", "--source", inputs["source"],
                       "--scorer", inputs["scorer"], "--out", out / route]
            row.update(command=list(map(str, command)) if ready else None, allocated_seconds=75,
                       status="NOT_RUN" if ready else "BLOCKED",
                       reason=None if ready else "pinned exposed MuSiQue training evidence or official scorer unavailable",
                       evidence_class="offline replay of authentic MuSiQue training evidence and upstream scoring",
                       tested_variant=dict(hops=[2, 3, 4], groups=3, condition=["answerable", "insufficient"], split="train"))
        elif route == PACKING and (historical := paths.get("packing_replay")):
            ready = all((historical / name).is_file() for name in ("execution.json", "planned.json", "report.json"))
            command = release_diagnostic_command(root, route) + ["--run", str(historical), "--out", str(out / route)] if ready else None
            row.update(command=command, allocated_seconds=90, status="NOT_RUN" if ready else "BLOCKED",
                       reason=None if ready else "original frozen equal-cap packing capture unavailable",
                       evidence_class="offline replay of authentic equal-cap packing development evidence",
                       tested_variant=dict(packers=["rank-only-v1", "legacy", "source-balanced-v1"], groups=1, offers=6,
                                           diagnostic="paragraph-support attribution and offline sufficient-context reader"))
        elif route in MATCHED_REPLAYS and (historical := paths.get("matched_replay")):
            capture = paths.get("stress_replay") if route == STRESS else None
            receipt = (capture / "stress" if capture else historical / route) / "quick-receipt.json"
            ready = (route != STRESS or capture is not None) and receipt.is_file() and file_hash(receipt) == MATCHED_REPLAYS[route][0]
            command = [sys.executable, "-B", "-m", "prima_act.benchmarks.secondary_replay", route,
                       "--source", historical, "--out", out / route]
            if capture:
                command.extend(("--stress-capture", capture))
            row.update(command=list(map(str, command)) if ready else None, allocated_seconds=45,
                       status="NOT_RUN" if ready else "BLOCKED", reason=None if ready else "pinned development evidence unavailable",
                       evidence_class="offline replay of authentic matched CUDA development controls",
                       tested_variant=MATCHED_VARIANTS[route])
        elif route == BEIR_WIRE and (inputs := paths.get("beir_wire")):
            names = paths.get("beir_wire_corpora", list(QUALIFICATION_WIRE_CAPS))
            flags = ["--qualification-wire"]
            for name in names:
                flags.extend(("--wire-corpus", name))
            command, reason = beir_sample(root, out, route, inputs, names, flags)
            row.update(command=command, allocated_seconds=sum(QUALIFICATION_WIRE_CAPS[name] for name in names) + 30,
                       status="BLOCKED" if reason else "NOT_RUN", reason=reason,
                       evidence_class="local CUDA reopen and cold comparison over BEIR train queries",
                       tested_variant={"corpus": names, "input_sha256": {
                           key: file_hash(value) for key, value in inputs.items() if key != "data"} if command else None,
                                       "workflow": ["warm-batches", "cold-sample", "historical-reopen"]})
        elif route == BEIR_SWEEP and (inputs := paths.get("beir_sweep")):
            protocol, names = inputs["protocol"], inputs["corpora"]
            assets = {key: value for key, value in inputs.items() if key not in {"protocol", "corpora"}}
            missing = [name for name in names if not beir_corpus_ready(assets["data"], name)]
            if missing:
                row["blocked_variants"] = [dict(corpus=name, reason="release or index unavailable") for name in missing]
                if not selected and len(missing) < len(names):
                    names = [name for name in names if name not in missing]
            flags = ["--qualification-sweep", protocol, "--timing-profile", "counterbalanced-v2"]
            for name in names:
                flags.extend(("--sweep-corpus", name))
            command, reason = beir_sample(root, out, route, assets, names, flags)
            row.update(command=command, reason=reason, status="BLOCKED" if reason else "NOT_RUN",
                       allocated_seconds=sum(BEIR_SWEEP_CAPS[protocol][name] for name in names) + 90,
                       evidence_class="prespecified counterbalanced BEIR training timing sweep",
                       tested_variant=dict(corpora=names, protocol=protocol, projected=18 * len(names), timed=9 * len(names),
                                           input_sha256={key: file_hash(value) for key, value in assets.items() if key != "data"}
                                           if command else None))
            if command and not selected and len(names) > 1:
                expandable[route] = (names, BEIR_SWEEP_CAPS[protocol],
                                     dict(axis="corpora", flag="--sweep-corpus", overhead=90))
        elif route in BEIR_SPOT_ROUTES and (inputs := paths.get("beir_spots")):
            name = BEIR_SPOT_ROUTES[route]
            design = BEIR_SPOTS[name]
            command, reason = beir_sample(root, out, route, inputs, [name],
                                          ["--qualification-spot", "--spot-check", name, "--timing-profile", "counterbalanced-v2"])
            row.update(command=command, allocated_seconds=design.get("qualification_cap_seconds", design["cap_seconds"]) + 45,
                       status="BLOCKED" if reason else "NOT_RUN", reason=reason,
                       evidence_class="previously exposed disjoint BEIR train spot check",
                       tested_variant={"index": "restored", "query_order": "counterbalanced-v2",
                                       "projected": design["groups"], "timed": 1})
        elif route in BEIR_SPOT_ROUTES and (inputs := paths.get("beir_replay")):
            name = BEIR_SPOT_ROUTES[route]
            kind, pin, _ = HISTORICAL_TRAIN[name]
            receipt = inputs["source"] / kind / name / "quick-receipt.json"
            ready = inputs["data"].is_dir() and receipt.is_file() and file_hash(receipt) == pin
            command = [sys.executable, "-B", "-m", "prima_act.benchmarks.beir_audit", "--qualification-replay", name,
                       "--data", inputs["data"], "--run", inputs["source"], "--out", out / route]
            row.update(command=list(map(str, command)) if ready else None, allocated_seconds=90,
                       status="NOT_RUN" if ready else "BLOCKED", reason=None if ready else "pinned BEIR train capture unavailable",
                       evidence_class="offline replay of authentic prior BEIR training captures",
                       tested_variant=dict(corpus=name, timing_profile="legacy-v1", query_split="train", comparators=12))
        else:
            row["reason"] = ("real measurement requires separate phase authorization" if source["status"] == "OUTSIDE_APPROVED_SCOPE"
                             else "qualification adapter and host prerequisites remain to be verified")
            row["status"] = "OUTSIDE_APPROVED_SCOPE" if source["status"] == "OUTSIDE_APPROVED_SCOPE" else "NOT_RUN"
            if route in prior:
                estimate = forecast(prior[route], historical_timings)
                row.update(provisional_full_seconds=estimate["full_seconds"],
                           provisional_minimum_seconds=allocation(estimate), minimum_unit=estimate["unit"])
        work.append(row)
    if split_task:
        from .split_balance import task_allowance

        # B01 expands to the shared B00 run and both names are retained on Resume.
        require(len(selected) == 1 or selected == {"B00", "B01"}, "split timing needs one assigned route")
        for row in work:
            if row.get("command"):
                row["base_seconds"] = row["allocated_seconds"]
                row["allocated_seconds"] = task_allowance(duration_ns(row["base_seconds"])) / NS
    if inspect_host:
        for row in work:
            if row.get("command"):
                try:
                    if checked := route_native(root, paths, row):
                        row["native_preflight"] = checked
                except ValueError as error:
                    row.update(command=None, status="BLOCKED", reason=str(error))
    eligible = [row for row in work if row.get("command")]
    short = [row for row in eligible if row["allocated_seconds"] < 900 and
             (row["route"] in FIXTURES | GATES.keys() or
              CERTIFICATE_ROUTES.get(row["route"]) not in {None, "stress"})]
    ordinary = [row for row in eligible if row not in short]
    priority = {PAIRED_REHEARSAL: 0, DEVELOPMENT: 1}
    ordered = short + sorted(ordinary, key=lambda row: priority.get(row["route"], len(priority)))
    required = sum(row["allocated_seconds"] for row in eligible)
    provider_ns = (max(0, provider_stop_ns - clock()) if provider_stop_ns is not None else
                   available_ns(provider_seconds) if provider_seconds is not None else None)
    provider_elapsed = None if provider_ns is None else provider_ns // NS
    available = qualification_work_ns(budget, stop_ns=provider_ns)
    remaining = available
    short_required = sum(duration_ns(row["allocated_seconds"]) for row in short)
    short_conflict = short_required > remaining
    overflow = []
    admitted_minimums = []
    for row in ordered:
        charge = row["allocated_seconds"]
        if choice := expandable.get(row["route"]):
            units, costs, options = choice
            least = min(units, key=costs.__getitem__)
            charge = costs[least] + options.get("overhead", 0)
        charge_ns = duration_ns(charge)
        if charge_ns > remaining or (short_conflict and row not in short):
            reason = ("whole short workloads already exceed this session's available wall" if short_conflict and row not in short
                      else "complete workload exceeds this session's available wall")
            prefix_ns = available - remaining
            required_ns = max(prefix_ns, short_required if row not in short else 0) + charge_ns
            total = minimum_qualification_total(required_ns, current=budget)
            cutoff_shortfall = (shortfall_seconds(required_ns, qualification_work_ns(total, stop_ns=provider_ns))
                                if total is not None and provider_ns is not None else 0)
            row.update(status="OMITTED_BUDGET", reason=reason,
                       reason_code=("unplaceable" if total is None and minimum_qualification_total(charge_ns) is None else
                                    "new_session_required" if total is None else
                                    "provider_cutoff" if cutoff_shortfall else "session_budget"),
                       minimum_total_seconds_for_fixed_work=total,
                       minimum_additional_seconds=None if total is None or cutoff_shortfall else total - budget,
                       minimum_provider_extension_seconds=cutoff_shortfall)
            overflow.append(row)
        else:
            remaining -= charge_ns
            if choice:
                admitted_minimums.append((row, least, units, costs, options))
    variant_followups = []
    for row, least, units, costs, options in admitted_minimums:
        admitted = {least}
        for unit in sorted(units, key=costs.__getitem__):
            cost_ns = duration_ns(costs[unit])
            if unit not in admitted and cost_ns <= remaining:
                admitted.add(unit)
                remaining -= cost_ns
        if len(admitted) == len(units):
            continue
        pending = [unit for unit in units if unit not in admitted]
        row.update(select_qualification_units(row, [unit for unit in units if unit in admitted], costs, **options))
        overrides = ({"certificate_stress_indices": pending} if options["axis"] == "stress_indices"
                     else {"beir_sweep": {"corpora": pending}})
        variant_followups.append(dict(routes=[row["route"]], operator_overrides=overrides,
                                     allocated_seconds=sum(costs[unit] for unit in pending) + options.get("overhead", 0)))
    if dependent := next((row for row in work if row.get("depends_on") == "B00"), None):
        fixture = next(row for row in work if row["route"] == "B00")
        if fixture["status"] in {"BLOCKED", "OMITTED_BUDGET"}:
            dependent.update(status=fixture["status"], reason="B01 requires the B00 install and fixture receipt")
            if fixture in overflow:
                overflow.insert(overflow.index(fixture) + 1, dependent)
    followups = []
    unplaceable = []
    for row in overflow:
        charge = ceil(row["allocated_seconds"])
        if minimum_qualification_total(duration_ns(charge)) is None:
            unplaceable.append(row["route"])
            continue
        usable = (810 if charge + dispatch_headroom <= 810 else 17400) - dispatch_headroom
        if (not followups or followups[-1]["usable_seconds"] != usable
                or followups[-1]["allocated_seconds"] + charge > usable):
            followups.append(dict(usable_seconds=usable, allocated_seconds=0, routes=[]))
        followups[-1]["routes"].append(row["route"])
        followups[-1]["allocated_seconds"] += charge
    for group in followups + variant_followups:
        group.pop("usable_seconds", None)
        group.update(retry_plan(group["routes"], group["allocated_seconds"], overrides=group.get("operator_overrides")))
    execution_order = [row["route"] for row in ordered if row["status"] == "NOT_RUN"]
    if "B00" in execution_order and any(row.get("depends_on") == "B00" for row in work):
        execution_order.insert(execution_order.index("B00") + 1, "B01")
    disk = paths.get("minimum_output_free_bytes")
    free = disk_usage(output_volume(out)).free if disk else None
    storage = None
    storage_error = None
    if inspect_host:
        try:
            storage = storage_probe(out, disk, cache=any("--embedding-cache" in row["command"]
                                    and CERTIFICATE_ROUTES.get(row["route"]) != "drift" for row in eligible))
        except ValueError as error:
            storage_error = str(error)
    profiles, profile_error = resource_evidence(paths)
    resource_identity = merge_identity(root) if profiles or inspect_host else None
    hashed_inputs = {}

    def hash_input(path):
        if path not in hashed_inputs:
            hashed_inputs[path] = file_hash(path)
        return hashed_inputs[path]

    for row in work:
        if not row.get("command"):
            continue
        route = row["route"]
        per_unit = []
        if route == STRESS and "stress_indices" in row["tested_variant"]:
            per_unit = [dict(id=level["index"], bundled_child_seconds=level["stage_seconds"], audit_dispatch_seconds=15)
                        for level in row["stress_level_plan"] if level["index"] in row["tested_variant"]["stress_indices"]]
        elif route == BEIR_SWEEP:
            caps = BEIR_SWEEP_CAPS[row["tested_variant"]["protocol"]]
            per_unit = [dict(id=name, bundled_child_seconds=caps[name]) for name in row["tested_variant"]["corpora"]]
        elif route == BEIR_WIRE:
            per_unit = [dict(id=name, bundled_child_seconds=QUALIFICATION_WIRE_CAPS[name])
                        for name in row["tested_variant"]["corpus"]]
        audit = (90 if route == BEIR_SWEEP else 30 if route == BEIR_WIRE else
                 15 if route in {PAIRED_REHEARSAL, DEVELOPMENT, PACKING} and row.get("planned_offers", row.get("planned_arms"))
                 else None)
        row["admission"] = dict(required_ns=duration_ns(row["allocated_seconds"]), partition_units=per_unit,
                                basis=row.get("timing_source", "conservative configured whole-unit allowance"),
                                start_basis="cold or cache miss", startup_seconds=row.get("cold_profile_seconds"),
                                audit_and_dispatch_seconds=audit, cleanup_included=True,
                                bundled_stage_seconds=row["allocated_seconds"],
                                parent_finalization_reserve_seconds=reserve, parent_initial_dispatch_seconds=dispatch_headroom)
        if row["status"] == "NOT_RUN":
            row["minimum_additional_seconds"] = 0
        elif row["status"] == "OMITTED_BUDGET":
            row["followup"] = row_followup(row)
        if route == "B02":
            row["admission"].update(blocks=21, offers=63, prior_resume_blocks=6, prior_resume_is_cold_estimate=False)
        try:
            # A nominal wall plan remains available even before the target host is qualified.
            if not profiles and not inspect_host:
                hash_for_preview = lambda _: None
            else:
                hash_for_preview = hash_input
            resources = qualification_resources(row, out, profiles, resource_identity, hash_for_preview)
        except (OSError, ValueError) as error:
            resources = [dict(work_id=route, reason_code="reprofile_required", reason=str(error),
                              required_incremental_bytes=None)]
        if resources is not None:
            row["admission"]["resource_estimates"] = resources
            if profile_error:
                row["admission"]["resource_profile_error"] = profile_error
    return dict(schema=1, profile=QUALIFICATION, roster_sha256=roster_hash, budget_seconds=budget,
                requested_followup_routes=sorted(selected),
                finalization_reserve_seconds=reserve, dispatch_headroom_seconds=dispatch_headroom,
                presently_executable_seconds=required, short_conflict=short_conflict,
                short_priority_routes=[row["route"] for row in short], execution_order=execution_order,
                overflow_routes=[row["route"] for row in overflow], overflow_followups=followups,
                variant_followups=variant_followups,
                overflow_unplaceable=unplaceable,
                minimum_additional_executable_seconds=(sum(row["allocated_seconds"] for row in overflow)
                                                       + sum(group["allocated_seconds"] for group in variant_followups)),
                minimum_output_free_bytes=disk, available_output_bytes=free, all_route_minimum_seconds=None, rows=work,
                provider_stop_utc=paths.get("provider_stop_utc"), provider_remaining_seconds=provider_elapsed,
                ignored_timing_history=dict(timing_rejections),
                launch_ready_order=[name for name in execution_order if all(
                    entry["reason_code"] == "priced" for row in work if row["route"] == name
                    for entry in row.get("admission", {}).get("resource_estimates", ()))],
                storage_preflight=storage, storage_error=storage_error,
                launch_readiness="BLOCKED" if storage_error or disk and free < disk else "PARTIAL")


def route_native(root, paths, row):
    command = row["command"]
    library = paths.get("native_library")
    if "--library" in command:
        library = Path(command[command.index("--library") + 1])
    elif row.get("runtime_library"):
        library = Path(row["runtime_library"])
    elif row["route"] not in {"Registration negative controls", "Recovery and audit tampering",
                              *REVIEWED_FIXTURES}:
        return None
    checkout = Path(row.get("run_checkout", root))
    env = os.environ | {"PYTHONPATH": str(checkout / "src"), "PRIMA_PROJECT_ROOT": str(checkout)}
    return native_probe(library, checkout, env=env)


def admitted_stop(entered, budget, paths, clock):
    end = parent_deadline(entered + budget * NS)
    provider = provider_deadline(paths.get("provider_stop_utc"), clock)
    return min(end, provider) if provider is not None else end


def final_plan(root, paths=None):
    rows, roster_hash = coverage(root)
    return dict(schema=1, profile=FINAL, roster_sha256=roster_hash, launch_readiness="BLOCKED",
                phases=[dict(id=key, description=title, depends_on=list(dependencies), status="NOT_RUN",
                             permission="independent exact-phase scope and execution consent" if key in "CDEFG" else "engineering scope")
                        for key, (title, dependencies) in PHASES.items()],
                build_reproduction=dict(qualification_sessions=[["B01", "B03"], [PRIVATE_REPLAY]],
                                        required_operator_inputs=["wheelhouse", "native_library", "private_replay"],
                                        verification=dict(phase="A", mode="verify")),
                development_verification=dict(phase="B", mode="verify", inputs=["Phase A report", "qualification sessions"],
                                              required_operator_inputs=["native_library"]),
                protected_offline_replay=sorted(approved_campaign.OFFLINE_REPLAY),
                paired_release=dict(phase="H", replay_mode="reproduce", distinct_host_required=True,
                                    publication="independently approved compact exhibits"),
                paired_operation=dict(status="requires exact independent approval and execution checkpoint",
                                      missing_fields=sorted((PAIRED_PATHS | PAIRED_DIGESTS | {"device"})
                                                            - (paths or {}).get("paired", {}).keys())),
                protected_operations=[dict(operation=name, phase=spec.phase, command=spec.command,
                                           configured=name in (paths or {}).get("final_operations", {}), status="NOT_RUN")
                                      for name, spec in approved_campaign.OPERATIONS.items()],
                route_expectations=[dict(route=row["route"], source_entry=row["source_entry"],
                                         variants=row["variant_dimensions"]) for row in rows],
                unqualified_routes=[row["route"] for row in rows])


def paired_command(paths, args):
    binding = paths.get("paired", {})
    required = PAIRED_PATHS | PAIRED_DIGESTS | {"device"}
    if args.mode == "initializeanchor":
        required -= {"execution_anchor_sha256"}
    missing = required - binding.keys()
    require(not missing, "paired phase is missing operator fields: " + ", ".join(sorted(missing)))
    require(args.run_path is not None, "paired phase needs an explicit run directory")
    command = [sys.executable, "-m", "prima_act.benchmarks", "paired-study", "--out", str(args.run_path)]
    for key in sorted(binding):
        command.extend(("--" + key.replace("_", "-"), str(binding[key])))
    if args.mode == "initializeanchor":
        command.append("--init-execution-anchor")
    elif args.mode in {"run", "resume"}:
        command.extend(("--wall-seconds", str(args.budget_seconds)))
        if args.entered_ns is not None and args.boot_tick is not None:
            command.extend(("--campaign-clock", str(args.entered_ns), str(args.boot_tick)))
    elif args.mode in {"status", "verify"}:
        command.append("--verify-execution")
    elif args.mode == "closeandscore":
        command.append("--audit-only")
    elif args.mode == "export":
        require(args.destination is not None, "paired export needs an explicit new archive destination")
        command.extend(("--export-archive", str(args.destination), "--archive-storage-bytes", str(args.storage_bytes)))
    return command


def route_receipt(out, route, variant=None, *, partial=False, independent=True, gate_command=None):
    from xml.etree import ElementTree

    verified_units = None
    if route in reviewed_qualification.ROUTES and variant and variant.get("scope") == "reviewed development reservation":
        directory = out / route
        path = reviewed_qualification.verify(directory, route, variant) if independent else directory / "qualification-audit.json"
        receipt = read_json(path.read_bytes())
        require(receipt["variant"] == variant and receipt["cells"] == variant["cells"], "reviewed sample receipt differs from the plan")
    elif route == "B00":
        path = out / "B00/receipt.json"
        row = read_json(path.read_bytes())
        require([(row["fixtures"][name]["numerator"], row["fixtures"][name]["denominator"])
                 for name in ("smoke", "probe68")] == [(3, 8), (1, 5)], "fixture scores differ")
    elif route == "B03":
        path = out / "B03/receipt.json"
        row = read_json(path.read_bytes())
        require(row["matrix_conditions"] == 270 and row["controls"] == 9 and row["stress"]["offered"] == 2048,
                "incomplete B03 receipt")
    elif route == "Guarded simulations":
        folder = out / "simulations"
        path = folder / "receipt.json"
        row = read_json(path.read_bytes())
        files = row["historical"] | {"crossed-precision-smoke-v1.json": row["crossed"]}
        sampled = row.get("scope") == "sampled shared-family protocol"

        def protocol_pin(name):
            raw = (project_root() / "configs" / name).read_bytes()
            return digest(encode(read_json(raw))) if sampled else digest(raw)

        require(files.keys() == {"full-decision-guarded-v3-smoke.json", "shared-family-simulation-guarded-v3.json",
                                 "crossed-precision-smoke-v1.json"}
                and (not variant or sampled)
                and all(file_hash(folder / name) == pin["result_sha256"]
                        and protocol_pin(name) == pin["protocol_sha256"]
                        for name, pin in files.items()),
                "frozen simulation receipt limits or output pins differ")
        if sampled:
            require(files["shared-family-simulation-guarded-v3.json"]["executed_protocol_sha256"]
                    == "ef962618b24f9973b8d53f1e406a74faecd9095ced4df89415afde1c92f6a667"
                    and file_hash(folder / "shared-family-simulation-guarded-v3.json")
                    == "a73afe3ceec69e0a6400f2c44a70517c33f0b7c8bab0983c0ef568c6f6c46e9e"
                    and file_hash(folder / "crossed-precision-smoke-v1.json")
                    == "cc344bfe640b3885211f0c279c8bdd1ae189b516799d3abfd2c8810e7209cbb5"
                    and file_hash(folder / "full-decision-guarded-v3-smoke.json")
                    == "27b5c1fa13e34af8561968db351fcdcae417c966fff79c2299601a7df24a3ebc",
                    "sampled simulation receipt differs from its known answer")
        else:
            require(all(files[name]["result_sha256"] == file_hash(
                project_root() / "benchmark-readiness/20261205-final-engineering" / name) for name in row["historical"]),
                "full historical simulation differs from its frozen output")
    elif route == PAIRED_REHEARSAL:
        folder = out / "paired-rehearsal"
        anchor, run = folder / "anchor", folder / "run"
        public, registration = (read_json((folder / name).read_bytes()) for name in ("public.json", "registration.json"))
        head = file_hash(sorted(anchor.glob("*.json"))[-1])
        execution = verify_execution(public, registration, run, file_hash(folder / "exposure-intent.json"), anchor, head)
        path = run / "report.json"
        result = read_json(path.read_bytes())
        require(execution["status"] == "complete" and execution["scoring_closed"] and execution["audited_cells"] == 9
                and result["execution"] == execution and len(result["estimates"]) == 13,
                "local rehearsal lacks the independently replayed nine-policy block")
    elif route == DEVELOPMENT and variant and variant.get("scope") == "historical replay":
        directory = out / route
        path = directory / "qualification-replay.json"
        command = release_diagnostic_command(project_root(), route) + ["--verify-qualification", "--out", str(directory)]
        result = subprocess.run(command, capture_output=True, timeout=60)
        require(result.returncode == 0, "dedicated historical replay differs from the frozen published projection")
    elif route == DEVELOPMENT:
        folder = out / route
        path = folder / "report-offline.json"
        execution, plan, report = (read_json((folder / name).read_bytes())
                                   for name in ("execution.json", "planned.json", path.name))
        raw = (project_root() / DEVELOPMENT_PLAN).read_bytes()
        expected = {f"{block['id']}-{arm}": 1 for block in read_json(raw)["blocks"] for arm in block["order"]}
        planned = {f"{row['block']}-{row['arm']}": row["planned"] for row in plan["offers"]}
        require(execution["cap_seconds"] == 3450 and 0 < execution["elapsed_ns"] <= 3450 * NS
                and execution["exit_code"] == execution["offline_exit_code"] == execution["remaining_job_processes"] == 0
                and execution["execution_sha256"] == plan["execution_sha256"]
                and execution["plan_sha256"] == plan["plan_sha256"] == digest(raw)
                and planned == expected and len(plan["offers"]) == len(report["cells"]) == 15
                and {row["key"]: row["planned"] for row in report["cells"] if row["status"] == "complete/audited"}
                == planned,
                "dedicated diagnostic lacks the complete, independently audited 15-offer matrix")
        if variant and variant.get("execution_manifest_sha256"):
            require(execution["execution_sha256"] == variant["execution_manifest_sha256"],
                    "dedicated measurement execution manifest differs from its qualification plan")
    elif route in GATES:
        if gate_command:
            require(gate_command[1:-1] == ["-B", "-m", "prima_act.benchmarks.protected_admission", "--route", route, "--out"]
                    and Path(gate_command[-1]).name == route, "changed gate command")
        path = verify_gate(route, out / route, recorded_out=Path(gate_command[-1]) if gate_command else None)
    elif route == BEIR_WIRE:
        result = verify_qualification_wire(out / route, (variant or {}).get("corpus", list(QUALIFICATION_WIRE_CAPS)),
                                           partial=partial)
        if partial:
            path, verified_units = result
        else:
            path = result
        if variant and variant.get("input_sha256"):
            execution = read_json(path.read_bytes())
            require(execution["historical_worker_sha256"] == variant["input_sha256"]["historical_worker"]
                    and execution["model_check_sha256"] == variant["input_sha256"]["model_check"],
                    "BEIR wire runtime differs from the pinned qualification variant")
    elif route == BEIR_SWEEP:
        folder = out / route
        path = folder / "qualification-audit.json"
        audit = qualification_sweep(folder, variant["protocol"], variant["corpora"])
        execution = read_json((folder / "execution.json").read_bytes())
        pins = variant["input_sha256"]
        require(audit == read_json(path.read_bytes()) and audit["complete"] is not partial
                and audit["planned_projected"] == variant["projected"] and audit["planned_timed"] == variant["timed"]
                and execution["historical_worker_sha256"] == pins["historical_worker"]
                and execution["model_check_sha256"] == pins["model_check"] and execution["pilot_sha256"] == pins["pilot"],
                "BEIR timing scope or audit changed")
        verified_units = [name for name in variant["corpora"] if name in audit["corpora"]]
    elif route in BEIR_SPOT_ROUTES and (out / route / "qualification-replay.json").is_file():
        folder = out / route
        path = folder / "qualification-replay.json"
        require(qualification_train(folder, BEIR_SPOT_ROUTES[route]) == read_json(path.read_bytes()),
                "BEIR historical qualification replay differs from its retained receipt")
    elif route in BEIR_SPOT_ROUTES:
        folder = out / route
        path = folder / "qualification-audit.json"
        audited = qualification_spot(folder)
        require(audited["corpus"] == BEIR_SPOT_ROUTES[route] and audited == read_json(path.read_bytes()),
                "BEIR qualification spot does not reproduce the saved audit")
    elif route in MATCHED_REPLAYS and (out / route / "qualification-replay.json").is_file():
        path = out / route / "qualification-replay.json"
        require(matched_replay(out / route, route) == read_json(path.read_bytes()),
                "matched qualification replay differs from its retained receipt")
    elif route == STRESS and (out / route / "stress-execution.json").is_file():
        path, verified_units = verify_stress(out / route, project_root() / CERTIFICATE_REFERENCE, variant, partial=partial)
    elif route in CERTIFICATE_ROUTES:
        folder = out / route
        path = folder / "quick-receipt.json"
        receipt = read_json(path.read_bytes())
        unit = CERTIFICATE_ROUTES[route]
        require(receipt["purpose"] == "development_only" and receipt["model"]["device"] == "cuda"
                and receipt["comparison"] == unit and receipt["grid_sha256"] == file_hash(folder / "grid.json")
                and receipt["qualification_audit_sha256"] == file_hash(folder / "qualification-audit.json"),
                "certificate qualification provenance or evidence pins differ")
        result = certificate_audit(folder, unit, receipt["model"])
        require(receipt["offered"] == sum(row["planned"] for row in result["cells"])
                and receipt["integrity"] == result["integrity"], "certificate replay denominators differ")
    elif route in DEVELOPMENT_SAMPLES:
        folder = out / route
        path = folder / "quick-receipt.json"
        receipt = read_json(path.read_bytes())
        require(receipt["purpose"] == "development_only" and receipt["model"]["device"] == "cuda",
                "development sample lacks its CUDA provenance or eligibility label")
        count = DEVELOPMENT_SAMPLES[route]
        if route == "B02":
            audit = audit_pilot(folder / "inputs", folder)
            draft = read_json((folder / "pilot.json").read_bytes())
            require(audit["status"] == "complete/audited" and audit["distinct_units"] == count
                    and audit["planned_blocks"] == audit["audited_blocks"] == 21
                    and audit["planned_offers"] == audit["retained_offers"] == 21 * count
                    and all(receipt[key] == value for key, value in draft.items()),
                    "development B02 sample lacks the complete pilot block matrix")
        elif route == "Calibration":
            audit = calibration_report(folder, diagnostic=True)
            measured = read_json((folder / "receipt.json").read_bytes())
            require(audit["status"] == "complete/audited" and audit["observed"] == receipt["groups"] == count
                    and not audit["full_cohort"] and receipt["model"] == measured["model"]
                    and all(receipt[key] == measured[key] for key in ("calibration_sha256", "corpus_sha256"))
                    and receipt["observations"] == measured["rows"] and receipt["harms"] == measured["harms"],
                    "development calibration lacks the replayed diagnostic cohort")
        else:
            audit = audit_controlled_correction(folder / "inputs", folder, count)
            require(receipt["cases"] == audit["cases"] and receipt["natural_cases"] == 0
                    and receipt["correction_receipt_sha256"] == file_hash(folder / "receipt.json"),
                    "development B06 receipt differs from the replayed controlled matrix")
    elif route == MUSIQUE:
        directory = out / route
        path = directory / "qualification-replay.json"
        require(musique_replay(directory / "panel", directory / "scorer") == read_json(path.read_bytes()),
                "MuSiQue qualification replay differs from its retained receipt")
    elif route == PACKING:
        directory = out / route
        if variant and variant.get("execution_manifest_sha256"):
            path = directory / "qualification-audit.json"
            plan = directory / "qualification-execution-manifest.json"
            require(file_hash(plan) == variant["execution_manifest_sha256"], "live packing execution manifest changed")
            command = [sys.executable, "-B", project_root() / "tools/final_packing_evidence.py", "--run", directory,
                       "--execution-plan", plan, "--verify-audit"]
        else:
            path = directory / "qualification-replay.json"
            command = release_diagnostic_command(project_root(), route) + ["--run", str(directory)]
        result = subprocess.run(command, capture_output=True, timeout=60)
        require(result.returncode == 0, "equal-cap packing evidence does not reproduce")
    elif route in {PRIVATE_REPLAY, VERSIONQA}:
        path = out / route / "receipt.json"
        receipt = read_json(path.read_bytes())
        require(receipt["status"] == receipt["outer_digest"] == "PASS" and receipt["release_sha256"] == RELEASE_PIN,
                "historical release verification did not match its pin")
        if route == VERSIONQA:
            require(receipt["versionqa_originals"].keys() == {"software", "legal"},
                    "historical release verification did not rebuild both VersionQA mappings")
        else:
            require(receipt["private_raw_replay"] == "PASS" and receipt["verified_private_members"] > 0
                    and receipt["private_replay_scope"] == ["strict retry development", "MuSiQue packing development"],
                    "historical release verification did not reproduce both private observations")
    else:
        path = out / f"fixture-{route.split()[0]}.xml"
        cases = ElementTree.parse(path).findall(".//testcase")
        require(len(cases) >= 2 and all(case.find("*") is None for case in cases), "scenario tests failed or were skipped")
        if route in OPERATIONAL_FIXTURES:
            require(sorted(case.get("name") for case in cases)
                    == sorted(test for tests in OPERATIONAL_FIXTURES[route].values() for test in tests),
                    "operational fixture roster is incomplete")
    result = dict(receipt=path.relative_to(out).as_posix(), receipt_sha256=file_hash(path))
    if partial:
        require(verified_units is not None, "route has no verified partition receipt")
        result["verified_units"] = verified_units
    return result


def receipt_status(route, variant=None):
    if route in GATES:
        return "NEGATIVE_GATE_ONLY"
    if route == STRESS and variant and variant.get("model_check_sha256") and variant.get("stress_indices") == ALL_STRESS_INDICES:
        return "REAL_AUDITED_FULL"
    if route == BEIR_SWEEP and variant and variant.get("corpora") == list(BEIR_SWEEP_OFFERS):
        return "REAL_AUDITED_FULL"
    if route in REAL_SAMPLES or route in reviewed_qualification.ROUTES and variant and (
            variant.get("scope") == "reviewed development reservation"):
        return "REAL_AUDITED_SAMPLE"
    if route == DEVELOPMENT:
        return "REAL_AUDITED_SAMPLE" if variant and variant.get("scope") == "historical replay" else "REAL_AUDITED_FULL"
    if route in FIXTURES:
        return "FIXTURE_ONLY"
    return None


def scoped_coverage(rows, requested):
    scope = [row for row in rows if not requested or row["route"] in requested]
    accepted = REAL_QUALIFICATION | {"FIXTURE_ONLY", "NEGATIVE_GATE_ONLY"}
    return dict(requested_families=len(scope), verified_software_checks=sum(row["status"] in accepted for row in scope),
                real_sample_or_full_families=sum(row["status"] in REAL_QUALIFICATION for row in scope),
                full_workload_families=sum(row["status"] == "REAL_AUDITED_FULL" for row in scope))


def complete_variant_parity(route, evidence):
    # A completed BEIR sweep covers the full selected timing protocol only.
    return route != BEIR_SWEEP and (evidence.get("status") == "REAL_AUDITED_FULL"
                                   or evidence.get("cross_session_variant_parity") is True)


def verify_qualification(root, out, trusted_status_sha256=None):
    raw = (out / "status.json").read_bytes()
    require(trusted_status_sha256 is None or digest(raw) == trusted_status_sha256,
            "qualification status differs from its trusted digest")
    result = read_json(raw)
    plan_raw = (out / "plan.json").read_bytes()
    require(result.get("plan_sha256", digest(plan_raw)) == digest(plan_raw), "qualification plan changed after launch")
    plan = read_json(plan_raw)
    rows = result["rows"]
    required, _ = coverage(root)
    require(result["profile"] == plan["profile"] == QUALIFICATION and result["budget_seconds"] == plan["budget_seconds"]
            and [row["route"] for row in rows] == [row["route"] for row in plan["rows"]]
            == [row["route"] for row in required]
            and result["requested_followup_routes"] == plan["requested_followup_routes"]
            and result["counts"] == dict(Counter(row["status"] for row in rows)),
            "qualification terminal roster or counts differ from the plan")
    parity = result["parity"]
    schema = parity.get("schema", 1)
    require(type(schema) is int and schema in (1, 2), "unsupported qualification parity schema")
    if schema == 1:
        without_parity = [row["route"] for row in rows if row["status"] != "REAL_AUDITED_FULL"]
    else:
        without_parity = [row["route"] for row in rows if not complete_variant_parity(row["route"], row)]
    require(parity["required_route_families"] == len(rows)
            and parity["real_audited_route_families"] == sum(row["status"] in REAL_QUALIFICATION for row in rows)
            and parity["audited_samples"] == {row["route"]: row["tested_variant"] for row in rows if row["status"] == "REAL_AUDITED_SAMPLE"}
            and parity["without_verified_variant_parity"] == without_parity,
            "qualification coverage summary disagrees with the terminal roster")
    require(result["decisions"] == QUALIFICATION_DECISIONS, "qualification verdict exceeds the verified project scope")
    if "scope_coverage" in result:
        require(result["scope_coverage"] == scoped_coverage(rows, result["requested_followup_routes"]),
                "qualification scope counts disagree with the terminal roster")
    for row, planned in zip(rows, plan["rows"], strict=True):
        route = row["route"]
        keys = ("coverage", "source_entry", "command", "tested_variant", "allocated_seconds", "depends_on", "evidence_class", "admission",
                "stress_level_plan", "blocked_variants", "run_checkout", "execution_manifest_sha256", "runtime_library")
        require(all(row.get(key) == planned.get(key) for key in keys), f"qualification planned scope changed: {route}")
        partition_receipt = row["status"] in {"PARTIAL", "FAILED"} and route in PARTITION_RECEIPTS and "receipt" in row
        require("verified_units" not in row or partition_receipt, "verified units lack a partial partition receipt")
        if partition_receipt:
            require(row["resources"]["remaining_job_processes"] == 0, "partial partition cleanup is unverified")
            fixed = route_receipt(out, route, row["tested_variant"], partial=True)
            require(all(fixed[key] == row[key] for key in ("receipt", "receipt_sha256"))
                    and ("verified_units" not in row or row["verified_units"] == fixed["verified_units"]),
                    "partial partition qualification receipt changed")
        if row["status"] not in REAL_QUALIFICATION | {"FIXTURE_ONLY", "NEGATIVE_GATE_ONLY"}:
            continue
        require(row["status"] == receipt_status(route, row.get("tested_variant")), f"qualification evidence class is invalid: {route}")
        name, pin = row["receipt"], row["receipt_sha256"]
        receipt = (out / name).resolve()
        require(receipt.is_relative_to(out.resolve()) and file_hash(receipt) == pin, "qualification receipt changed")
        require(route_receipt(out, "B00" if route == "B01" else route, row.get("tested_variant"),
                              gate_command=row["command"] if route in GATES else None) == {"receipt": name, "receipt_sha256": pin},
                "qualification route verification disagrees with its receipt")
    return result


def merge_identity(root):
    if os.name != "nt":
        return None
    try:
        revision, tree = subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=root,
                                                 text=True, stderr=subprocess.DEVNULL, timeout=10).splitlines()
        if subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=root, timeout=10):
            return None
        host = hardware()
        host.pop("ram_available_bytes")
        for gpu in host["gpu"]:
            gpu.pop("free_mib")
        return dict(revision=revision, tree=tree, host_sha256=digest(encode([node(), host])),
                    controller_sha256=file_hash(sys.executable))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def merge_qualification(root, runs, pins, *, allow_single=False):
    require(len(runs) == len(pins) >= (1 if allow_single else 2) and len(set(pins)) == len(pins),
            "qualification merge requires distinct sessions and their independently retained status digests")
    identity = None
    sessions, accepted = [], {}
    for run, pin in zip(runs, pins, strict=True):
        out = run.resolve()
        status = verify_qualification(root, out, pin)
        plan_raw = (out / "plan.json").read_bytes()
        require(status["state"] in {"incomplete", "failed", "interrupted"}
                and type(status["elapsed_ns"]) is int and 0 <= status["elapsed_ns"] <= status["budget_seconds"] * NS
                and status.get("plan_sha256") == digest(plan_raw), "qualification merge needs a terminal, wall-bounded pinned plan")
        exit_code = {"incomplete": EXIT_INCOMPLETE, "failed": EXIT_FAILED, "interrupted": EXIT_TIMEOUT}[status["state"]]
        watchdog = []
        directory = out.with_name(out.name + ".watchdog")
        for path in directory.glob("*.json"):
            raw = path.read_bytes()
            terminal = read_json(raw)
            if terminal["state"] != "exited" or terminal["exit_code"] != exit_code:
                continue
            head = digest(raw)
            if "qualification" in terminal:
                if terminal.get("status_sha256") == pin:
                    original, spent, _ = qualification_history(directory, head)
                    if original == status["budget_seconds"] and status["elapsed_ns"] <= spent:
                        watchdog.append(head)
            elif (terminal["budget_seconds"] == status["budget_seconds"]
                  and status["elapsed_ns"] <= terminal["elapsed_ns"] <= status["budget_seconds"] * NS
                  and terminal["process_tree"]["remaining_job_processes"] == 0):
                watchdog.append(head)
        require(len(watchdog) == 1, "qualification merge requires one matching watchdog receipt with verified cleanup")
        plan = read_json(plan_raw)
        provenance = plan.get("merge_identity")
        require(provenance is not None, "qualification session lacks clean source and host provenance")
        session_identity = dict(provenance, roster_sha256=plan["roster_sha256"])
        if identity is None:
            identity = session_identity
        require(identity == session_identity, "qualification sessions differ in source, platform, controller or roster")
        sessions.append(dict(status_sha256=pin, state=status["state"], elapsed_ns=status["elapsed_ns"],
                             budget_seconds=status["budget_seconds"], counts=status["counts"], watchdog_sha256=watchdog[0]))
        for row in status["rows"]:
            route, outcome = row["route"], row["status"]
            variant = row.get("tested_variant")
            partial = outcome in {"PARTIAL", "FAILED"} and route in PARTITION_RECEIPTS and row.get("verified_units")
            if partial:
                units = row["verified_units"]
                variant = (variant | dict(stress_indices=units) if route == STRESS
                           else variant | dict(corpus=units) if route == BEIR_WIRE
                           else variant | dict(corpora=units, projected=18 * len(units), timed=9 * len(units)))
            elif outcome != receipt_status(route, variant):
                continue
            evidence = dict(status="REAL_AUDITED_SAMPLE" if partial else outcome, session_sha256=pin,
                            receipt_sha256=row["receipt_sha256"], tested_variant=variant)
            if partial:
                evidence["terminal_status"] = outcome
            if route not in accepted:
                accepted[route] = evidence
                continue
            prior = accepted[route]
            first, added = prior["tested_variant"] or {}, evidence["tested_variant"] or {}
            if route == STRESS:
                axis, universe = "stress_indices", ALL_STRESS_INDICES
                anchors = ("model_check_sha256", "engine_assets_sha256")
            elif route == BEIR_SWEEP:
                axis, universe = "corpora", list(BEIR_SWEEP_OFFERS)
                anchors = ("input_sha256", "protocol")
            elif route == BEIR_WIRE:
                axis, universe = "corpus", list(QUALIFICATION_WIRE_CAPS)
                anchors = ("input_sha256", "workflow")
            else:
                raise ValueError(f"qualification sessions overlap on completed route: {route}")
            require(all(first.get(key) and first[key] == added.get(key) for key in anchors)
                    and not set(first[axis]).intersection(added[axis]),
                    f"qualification sessions overlap on completed route or have different runtime: {route}")
            combined = [item for item in universe if item in set(first[axis]) | set(added[axis])]
            variants = first | {axis: combined}
            if route == BEIR_SWEEP:
                variants.update(projected=18 * len(combined), timed=9 * len(combined))
            accepted[route] = dict(status="REAL_AUDITED_SAMPLE", cross_session_workload_complete=combined == universe,
                                   cross_session_variant_parity=route == STRESS and combined == universe,
                                   tested_variant=variants, parts=[*prior.get("parts", [prior]), evidence])
    roster, _ = coverage(root)
    return dict(schema=1, profile=QUALIFICATION, source_and_platform=identity, sessions=sessions,
                merged_evidence=accepted, required_route_families=len(roster),
                without_verified_variant_parity=[row["route"] for row in roster
                                                 if not complete_variant_parity(row["route"], accepted.get(row["route"], {}))],
                qualification_launch_readiness="PARTIAL")


def reproduce_build(root, runs, pins, native):
    report = merge_qualification(root, runs, pins)
    identity = merge_identity(root)
    _, roster = coverage(root)
    require(identity is not None and report["source_and_platform"] == dict(identity, roster_sha256=roster),
            "Phase A requires the exact clean source, controller and host used by its engineering runs")
    evidence = report["merged_evidence"]
    require({"B00", "B01", "B03", PRIVATE_REPLAY} <= evidence.keys()
            and all(session["state"] == "incomplete" for session in report["sessions"]),
            "Phase A needs successful clean-build tests, independent fixture and race scoring, and compact/private replay")
    require(native and native.is_file(), "Phase A requires the configured target native library")
    asset = file_hash(native)
    outputs = dict(zip(pins, runs, strict=True))
    fixture = read_json((outputs[evidence["B00"]["session_sha256"]] / "B00/receipt.json").read_bytes())
    race_plan = read_json((outputs[evidence["B03"]["session_sha256"]] / "plan.json").read_bytes())
    archive = subprocess.check_output(["git", "archive", "--format=zip", "HEAD", "requirements-dev.txt"], cwd=root, timeout=10)
    with ZipFile(BytesIO(archive)) as exported:
        lock = digest(exported.read("requirements-dev.txt"))
    require(fixture["revision"] == identity["revision"] and fixture["lock_sha256"] == lock
            and race_plan.get("native_library_sha256") == asset,
            "Phase A build receipt or target deployment asset differs from the verified source")
    return dict(schema=1, phase="A", state="local-build-reproduced", source_and_platform=identity,
                requirements_dev_sha256=lock, native_library_sha256=asset, compact_release_sha256=RELEASE_PIN,
                sessions=report["sessions"], evidence=evidence, independent_second_host="UNVERIFIED")


def verify_feasibility(root, build_path, trusted_build, runs, pins, native):
    raw = build_path.read_bytes()
    require(trusted_build and digest(raw) == trusted_build, "Phase B requires the independently retained Phase A digest")
    build = read_json(raw)
    identity = merge_identity(root)
    require(build.get("schema") == 1 and build.get("phase") == "A" and build.get("state") == "local-build-reproduced"
            and identity is not None and build.get("source_and_platform") == identity
            and build.get("compact_release_sha256") == RELEASE_PIN
            and native and native.is_file() and build.get("native_library_sha256") == file_hash(native),
            "Phase A report differs from the current clean source, controller, host, native asset or release")
    report = merge_qualification(root, runs, pins)
    _, roster = coverage(root)
    require(report["source_and_platform"] == dict(identity, roster_sha256=roster),
            "Phase B sessions differ from the verified build or current qualification roster")
    for run in runs:
        plan = read_json((run / "plan.json").read_bytes())
        require(plan["native_library_sha256"] == build["native_library_sha256"],
                "Phase B session differs from the verified target native asset")
    return dict(schema=1, phase="B", state="development-evidence-audited",
                phase_a_sha256=trusted_build, qualification=report, protected_measurement_authorized=False)


def qualify(entered, root, out, paths, budget, *, routes=(), clock=perf_counter_ns, launch=run_owned, watchdog=None):
    from .split_progress import publish

    attempt = watchdog["qualification"] if watchdog else {}
    spent = attempt.get("prior_elapsed_ns", 0)
    original = attempt.get("original_budget_seconds", budget)
    previous = attempt.get("previous_status_sha256")
    require(0 < budget * NS <= original * NS - spent, "qualification attempt exceeds the original wall budget")
    deadline = admitted_stop(entered, budget, paths, clock)
    if previous:
        prior = verify_qualification(root, out, previous)
        require(prior["state"] in {"interrupted", "failed", "running"}, "qualification has no interrupted work to resume")
        earlier = read_json((out / "plan.json").read_bytes())
        routes = earlier["requested_followup_routes"]
    plan = qualification_plan(root, out, paths, original, routes, split_task=os.environ.pop(SPLIT_TIMING, None) == "1")
    require(plan["launch_readiness"] != "BLOCKED", "output volume lacks the configured qualification disk headroom")
    storage_probe(out, paths.get("minimum_output_free_bytes"))
    plan["merge_identity"] = merge_identity(root)
    if (library := paths.get("native_library")) and library.is_file():
        plan["native_library_sha256"] = file_hash(library)
    if not previous:
        out.mkdir(parents=True)
    with study_lock(out):
        plan_path = out / "plan.json"
        if previous:
            require(plan["merge_identity"] is not None
                    and all(value == earlier.get(key) for key, value in plan.items() if key != "available_output_bytes"),
                    "qualification resume changed the planned routes, assets, source or host")
            rows = prior["rows"]
            for row in rows:
                if row["status"] == "RUNNING":
                    row.update(status="PARTIAL", reason="prior controller stopped before a terminal receipt")
            stop_file = out / "stop.request"
            if stop_file.exists():
                stop_file.rename(out / (f"{watchdog['log']}.stop-request"))
        else:
            durable_json(plan_path, plan)
            rows = plan["rows"]
        plan_sha256 = file_hash(plan_path)
        stop = deadline - qualification_reserve_ns(original)
        status = out / "status.json"
        stages = {row["route"]: row for row in rows}
        code = EXIT_FAILED if any(row["status"] == "FAILED" for row in rows) else EXIT_INCOMPLETE

        def checkpoint(state):
            observed = sum(row["status"] in REAL_QUALIFICATION for row in rows)
            elapsed = clock() - entered
            durable_json(status, dict(state=state, profile=QUALIFICATION, budget_seconds=original,
                                     plan_sha256=plan_sha256,
                                     elapsed_ns=spent + elapsed, session_elapsed_ns=elapsed, rows=rows,
                                     counts=dict(Counter(row["status"] for row in rows)),
                                     requested_followup_routes=plan["requested_followup_routes"],
                                     scope_coverage=scoped_coverage(rows, plan["requested_followup_routes"]),
                                     parity=dict(schema=2, required_route_families=len(stages), real_audited_route_families=observed,
                                                 audited_samples={row["route"]: row["tested_variant"] for row in rows
                                                                  if row["status"] == "REAL_AUDITED_SAMPLE"},
                                                 without_verified_variant_parity=[route for route, row in stages.items()
                                                                                  if not complete_variant_parity(route, row)]),
                                     decisions=QUALIFICATION_DECISIONS))

        checkpoint("running")
        positions = {row["route"]: index for index, row in enumerate(rows)}
        for route in plan["execution_order"]:
            index, row = positions[route], stages[route]
            if (out / "stop.request").exists() or clock() >= stop:
                code = EXIT_TIMEOUT
                break
            route, command = row["route"], row.get("command")
            if row.get("depends_on") == "B00":
                if row["status"] == "FIXTURE_ONLY":
                    continue
                fixture = stages["B00"]
                if fixture["status"] == "FIXTURE_ONLY":
                    row.update(status="FIXTURE_ONLY", receipt=fixture["receipt"], receipt_sha256=fixture["receipt_sha256"])
                else:
                    row.update(status="BLOCKED", reason="B00 never produced an audited fixture receipt")
                checkpoint("running")
            elif command and row["status"] == "NOT_RUN":
                work_ns = duration_ns(row["allocated_seconds"])
                active_stop = out / "stop.request"
                cache = CERTIFICATE_ROUTES.get(route) != "drift" and "--embedding-cache" in command
                resources = row["admission"].get("resource_estimates", [])
                blockers = [entry for entry in resources if entry["reason_code"] != "priced"]
                if blockers:
                    row.update(status="BLOCKED", reason_code=blockers[0]["reason_code"],
                               reason=blockers[0].get("reason", "complete upper estimate exceeds its hard cap"))
                    continue
                locations = [(role, Path(target), size) for entry in resources
                             for role, target, size in entry["required_incremental_bytes"]]
                floor = max(paths.get("minimum_output_free_bytes", 1), row.get("registered_output_floor_bytes") or 0)

                def dispatch_time():
                    if active_stop.exists():
                        row.update(status="NOT_RUN", reason="operator stop before dispatch")
                        return None
                    now = clock()
                    remaining = parent_deadline(stop + qualification_reserve_ns(original)) - qualification_reserve_ns(original) - now
                    if work_ns <= remaining:
                        return now
                    tighter_stop = parent_deadline(deadline) < entered + budget * NS
                    row.update(status="OMITTED_BUDGET",
                               reason="the effective stop leaves too little time for the complete unit",
                               reason_code="parent_or_provider_cutoff" if tighter_stop else "elapsed_session_wall",
                               minimum_additional_seconds=None,
                               additional_work_seconds_at_dispatch=shortfall_seconds(work_ns, remaining),
                               followup=row_followup(row))
                    return None

                if dispatch_time() is None:
                    if active_stop.exists():
                        code = EXIT_TIMEOUT
                        break
                    continue
                try:
                    if checked := route_native(root, paths, row):
                        row["native_preflight"] = checked
                    row["storage_preflight"] = (require_storage(storage_volumes(locations, output_floor=floor, probe=True))
                                                if locations else storage_probe(out, floor, cache=cache))
                except (OSError, ValueError) as error:
                    row.update(status="BLOCKED", reason=str(error), followup=row_followup(row))
                    continue
                row.update(status="RUNNING", reason=None)
                checkpoint("running")
                try:
                    if checked := row.get("native_preflight"):
                        require(file_hash(Path(checked["path"])) == checked["sha256"],
                                "Selected native library changed before dispatch. Rebuild or restore the pinned asset.")
                    if locations:
                        require_storage(storage_volumes(locations, output_floor=floor))
                    else:
                        available = disk_usage(output_volume(out)).free
                        require(available >= floor, f"output volume needs {floor - available} additional free bytes")
                except (OSError, ValueError) as error:
                    row.update(status="BLOCKED", reason=str(error), followup=row_followup(row))
                    continue
                start = dispatch_time()
                if start is None:
                    if active_stop.exists():
                        code = EXIT_TIMEOUT
                        break
                    continue
                usage = {}
                env = os.environ.copy()
                checkout = Path(row["run_checkout"]) if "run_checkout" in row else root
                if checkout != root:
                    env.update(PYTHONPATH=str(checkout / "src"), PRIMA_PROJECT_ROOT=str(checkout))
                if paths.get("native_library"):
                    env["PRIMA_NATIVE_LIBRARY"] = str(paths["native_library"])
                env[PARENT_STOP] = str(owned_work_stop(start + work_ns, start))
                env[OUTPUT_MINIMUM] = str(floor)
                if partitions := {str(entry["partition"]): entry["required_incremental_bytes"] for entry in resources
                                  if "partition" in entry}:
                    env[PARTITION_STORAGE] = json.dumps(partitions)
                else:
                    env.pop(PARTITION_STORAGE, None)
                try:
                    publish("capturing")
                    result = launch(command, start + work_ns, out / f"stage-{index:02}.log", clock=clock, cwd=checkout,
                                    env=env, usage=usage, cancelled=active_stop.exists)
                    row.update(exit_code=result, resources=usage)
                    require(usage.get("remaining_job_processes") == 0, "could not verify stage process cleanup")
                    if result is None or result == EXIT_TIMEOUT:
                        row.update(status="PARTIAL", reason="stage deadline or operator stop")
                        code = EXIT_TIMEOUT
                    elif result == EXIT_INCOMPLETE and route in set(PARTITION_RECEIPTS) | {BEIR_WIRE, *BEIR_SPOT_ROUTES}:
                        row.update(status="PARTIAL", reason="next whole partition was deferred before dispatch")
                    elif result != 0:
                        row.update(status="FAILED", reason="nonzero stage exit")
                        if code != EXIT_TIMEOUT:
                            code = EXIT_FAILED
                    else:
                        variant = row.get("tested_variant")
                        row.update(**route_receipt(out, route, variant, independent=False), status=receipt_status(route, variant))
                    if result != 0 and route in PARTITION_RECEIPTS and (out / route / PARTITION_RECEIPTS[route]).is_file():
                        row.update(route_receipt(out, route, row["tested_variant"], partial=True))
                        row["followup"] = row_followup(row)
                except (OSError, ValueError, KeyError, ParseError, subprocess.SubprocessError) as err:
                    row.update(status="FAILED", reason=str(err))
                    if code != EXIT_TIMEOUT:
                        code = EXIT_FAILED
                row["elapsed_ns"] = clock() - start
                checkpoint("running")
                if usage.get("remaining_job_processes") != 0:
                    break
        checkpoint({EXIT_TIMEOUT: "interrupted", EXIT_FAILED: "failed"}.get(code, "incomplete"))
    return EXIT_TIMEOUT if clock() >= deadline else code


def main(argv=None):
    entered = perf_counter_ns()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("inventory", "plan", "run", "status", "stop", "verify", "resume",
                                          "initializeanchor", "closeandscore", "export", "reproduce", "merge", "request"))
    parser.add_argument("--profile", choices=(QUALIFICATION, FINAL), default=QUALIFICATION)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--run-path", type=Path)
    parser.add_argument("--phase", choices=tuple(PHASES))
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--trusted-digest")
    parser.add_argument("--storage-bytes", type=int, default=2 * 1024**3)
    parser.add_argument("--budget-seconds", type=int, default=FIVE_HOURS)
    parser.add_argument("--enable-five-hour", action="store_true")
    parser.add_argument("--route", action="append", default=[])
    parser.add_argument("--operation", choices=tuple(approved_campaign.OPERATIONS))
    parser.add_argument("--enable-final-measurement", action="store_true")
    parser.add_argument("--session-path", type=Path, action="append", default=[])
    parser.add_argument("--session-digest", action="append", default=[])
    parser.add_argument("--entered-ns", type=int)
    parser.add_argument("--boot-tick", type=int)
    parser.add_argument("--watchdog-receipt", type=Path)
    args = parser.parse_args(argv)
    try:
        require(args.budget_seconds > 0 and (args.profile == FINAL or args.budget_seconds <= FIVE_HOURS),
                "qualification wall budget must be from 1 to 18,000 seconds")
        require(not args.route or args.profile == QUALIFICATION and args.mode in {"plan", "run"},
                "targeted routes are only available for qualification plans and runs")
        require(not args.operation or args.profile == FINAL and args.phase in {"C", "E", "F", "G"},
                "protected operation selection requires a final campaign phase")
        evidence_phase = args.profile == FINAL and args.phase in {"A", "B"} and args.mode == "verify"
        require(not (args.session_path or args.session_digest) or args.mode == "merge" or evidence_phase,
                "session paths and digests require qualification merge or Phase A or B verification")
        if args.mode == "merge":
            require(args.destination and not args.phase and not args.operation, "campaign merge requires a new report destination")
            if args.profile == FINAL:
                result = approved_campaign.merge_replays(args.session_path, args.session_digest)
            else:
                result = merge_qualification(project_root(), args.session_path, args.session_digest)
            write_json(args.destination, result)
        elif evidence_phase:
            require(args.destination and not args.destination.exists(), "verification needs a new report destination")
            paths = config(args.config)
            native = paths.get("native_library")
            if args.phase == "A":
                result = reproduce_build(paths.get("build_source") or project_root(), args.session_path, args.session_digest,
                                         native)
            else:
                require(args.bundle and args.trusted_digest, "Phase B requires a trusted Phase A report")
                result = verify_feasibility(project_root(), args.bundle, args.trusted_digest,
                                            args.session_path, args.session_digest, native)
            durable_json(args.destination, result)
        elif args.profile == FINAL and args.mode == "reproduce" and args.phase in {"C", "E", "F", "G"}:
            paths = config(args.config).get("final_operations", {})
            require(args.operation in paths and args.destination and not args.destination.exists()
                    and bool(args.run_path) != bool(args.bundle),
                    "offline operation replay requires a configured operation, one run or private bundle, and a new destination")
            destination = args.destination.resolve()
            if args.bundle:
                from .operation_archive import restore_operation

                result = restore_operation(args.bundle.resolve(), args.trusted_digest, destination, args.phase, args.operation,
                                           paths[args.operation], args.storage_bytes)
            else:
                out = args.run_path.resolve()
                require(not any(destination.is_relative_to(path) for path in (out, out.with_name(out.name + ".watchdog"))),
                        "offline replay destination must be outside the captured run and watchdog")
                result = approved_campaign.reproduce(out, args.phase, args.operation, paths[args.operation],
                                                     args.trusted_digest, scratch=destination.parent)
                write_json(destination, result)
        elif args.profile == FINAL and args.mode == "reproduce":
            from .paired_archive import reproduce

            require(args.phase in {None, "H"}, "paired reproduction is available in Phase H or as a standalone private check")
            pins = config(args.config).get("paired", {})
            require(args.bundle and args.destination and args.trusted_digest and PAIRED_DIGESTS <= pins.keys(),
                    "reproduction needs an archive, destination and trusted archive, approval and checkpoint digests")
            receipt = args.destination / "independent-replay.json"
            require(args.phase is None or not receipt.exists(), "Phase H requires a new independent receipt destination")
            result = reproduce(args.bundle, args.trusted_digest, args.destination, pins["study_attestation_sha256"],
                               pins["execution_anchor_sha256"], args.storage_bytes)
            if args.phase == "H":
                from .paired_exhibits import verify_release_replay

                verify_release_replay(result, result.get("report_sha256"))
                durable_json(receipt, result)
        elif (args.profile == FINAL and args.phase in {"C", "E", "F", "G"}
              and (args.mode not in {"inventory", "plan"} or args.operation)):
            require(args.run_path is not None, "final campaign operation needs an explicit run directory")
            out = args.run_path.resolve()
            if args.mode in {"status", "verify", "stop"}:
                if args.mode == "verify":
                    result = approved_campaign.verify(out, args.phase, args.trusted_digest, require_watchdog=True)
                else:
                    result = read_json((out / "status.json").read_bytes())
                    require(result["phase"] == args.phase, "final campaign receipt is for a different phase")
                    if args.mode == "stop":
                        require(result["state"] == "running", "final campaign operation is no longer running")
                        (out / "stop.request").touch(exist_ok=True)
                        result = dict(state="stop-requested")
            elif args.mode == "export":
                from .operation_archive import export_operation

                paths = config(args.config).get("final_operations", {})
                require(args.operation in paths and args.destination, "named return requires a configured operation and private archive destination")
                result = export_operation(out, args.phase, args.operation, paths[args.operation], args.trusted_digest,
                                          args.destination.resolve(), args.storage_bytes)
            else:
                require(args.mode in {"plan", "run", "request"} and args.operation, "select one supported final operation")
                if args.mode == "run":
                    require(os.name == "nt" and args.enable_final_measurement,
                            "protected campaign execution requires explicit owner enablement on Windows")
                settings = config(args.config)
                operations = settings.get("final_operations", {})
                require(args.operation in operations, "operator config lacks the selected final operation")
                binding = operations[args.operation]
                anchor = approved_campaign.operation_anchor(binding, out)
                require(anchor is not None, "configure execution_anchor for the named operation before requesting or launching it")
                root = project_root()
                identity = merge_identity(root)
                if args.mode == "request":
                    result = approved_campaign.request(root, args.phase, args.operation, binding,
                                                       out, args.budget_seconds, identity)
                    if args.destination:
                        write_json(args.destination, result)
                else:
                    result = approved_campaign.preflight(args.phase, args.operation, binding, out, identity)
                    profiles, profile_error = resource_evidence(settings)
                    _, work_ns = approved_campaign.named_allowance(result["wall_seconds"])
                    resource_estimate = observed_resources(
                        profiles, args.operation, identity=identity, workload=dict(phase=args.phase, operation=args.operation),
                        inputs={"attestation_sha256": result["attestation_sha256"]},
                        paths=destinations(out, result["argv"], custody=anchor), cap_ns=work_ns)
                    if profile_error:
                        resource_estimate["reason"] = profile_error
                    if args.mode == "plan":
                        result["resource_estimate"] = resource_estimate
                        result["admission"] = approved_campaign.named_admission(
                            args.operation, result["wall_seconds"], result["wall_seconds"], entered_ns=0, now_ns=0,
                            stop_ns=result["wall_seconds"] * NS, before_preflight=True)
                if args.mode == "run":
                    start = args.entered_ns if args.entered_ns is not None else entered
                    clock = monotonic_clock(start, args.boot_tick) if args.boot_tick is not None else perf_counter_ns
                    return approved_campaign.run(start, root, out, result, args.budget_seconds, clock=clock, anchor=anchor,
                                                 deadline=admitted_stop(start, args.budget_seconds, settings, clock),
                                                 minimum_free=settings.get("minimum_output_free_bytes"),
                                                 resource_estimate=resource_estimate)
        elif args.profile == FINAL and args.mode not in {"inventory", "plan", "stop"}:
            require(args.phase == "D", "this campaign entry point integrates execution for phase D")
            if args.mode in {"run", "resume"}:
                require(os.name == "nt" and args.enable_final_measurement,
                        "protected campaign execution requires explicit owner enablement on Windows")
            settings = config(args.config)
            env = os.environ.copy()
            if args.mode in {"run", "resume"}:
                start = args.entered_ns if args.entered_ns is not None else entered
                clock = monotonic_clock(start, args.boot_tick) if args.boot_tick is not None else perf_counter_ns
                env[PARENT_STOP] = str(admitted_stop(start, args.budget_seconds, settings, clock))
                binding = settings.get("resource_profile")
                env["PRIMA_CAMPAIGN_PAIRED_RESOURCE_PROFILE"] = json.dumps(
                    [str(binding[0]), binding[1]] if binding else None)
            return subprocess.run(paired_command(settings, args), cwd=project_root(), env=env).returncode
        elif args.profile == FINAL and args.mode == "stop":
            from .paired_study import request_study_stop

            require(args.phase in {None, "D"} and args.run_path is not None, "an initialized paired run is required")
            result = request_study_stop(args.run_path.resolve())
        elif args.mode in {"status", "stop", "verify"}:
            require(args.run_path and (args.run_path / "status.json").is_file(), "an existing qualification run is required")
            if args.mode == "verify":
                result = verify_qualification(project_root(), args.run_path.resolve(), args.trusted_digest)
            else:
                result = read_json((args.run_path / "status.json").read_bytes())
                if args.mode == "stop":
                    require(result["state"] == "running", "qualification run is no longer running")
                    (args.run_path / "stop.request").touch(exist_ok=True)
                    result = dict(state="stop-requested")
        else:
            root, paths = project_root(), config(args.config)
            out = (args.run_path or root / "runs/qualification-preview").resolve()
            if args.mode == "inventory":
                rows, sha = coverage(root)
                result = dict(roster_sha256=sha, coverage=rows, configured={key: path.exists() if isinstance(path, Path) else True
                                                                           for key, path in paths.items()})
            elif args.mode == "plan":
                stop = provider_deadline(paths.get("provider_stop_utc"), perf_counter_ns)
                if stop is not None or PARENT_STOP in os.environ:
                    stop = parent_deadline(stop if stop is not None else perf_counter_ns() + args.budget_seconds * NS)
                result = (final_plan(root, paths) if args.profile == FINAL
                          else qualification_plan(root, out, paths, args.budget_seconds, args.route,
                                                  inspect_host=True, provider_stop_ns=stop))
            else:
                require(args.mode in {"run", "resume"}, "this operation requires a final paired campaign or qualification run")
                require(os.name == "nt" and args.run_path, "qualification execution needs Windows and an explicit run directory")
                watchdog = None
                if args.watchdog_receipt:
                    require(args.watchdog_receipt.resolve().parent == out.with_name(out.name + ".watchdog"),
                            "qualification watchdog receipt is outside the run's watchdog directory")
                    watchdog = read_json(args.watchdog_receipt.read_bytes())
                    require(watchdog["state"] == "starting", "qualification watchdog is not active")
                resume = watchdog and watchdog["qualification"]["previous_sha256"] is not None
                require((args.mode == "resume") == bool(resume), "qualification resume requires the original watchdog history")
                original = watchdog["qualification"]["original_budget_seconds"] if watchdog else args.budget_seconds
                require(original <= 900 or args.enable_five_hour,
                        "qualification above 900 seconds requires explicit five-hour authorization")
                start = args.entered_ns if args.entered_ns is not None else entered
                clock = monotonic_clock(start, args.boot_tick) if args.boot_tick is not None else perf_counter_ns
                budget = watchdog["budget_seconds"] if watchdog else args.budget_seconds
                return qualify(start, root, out, paths, budget, routes=args.route, clock=clock, watchdog=watchdog)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as err:
        print(str(err), file=sys.stderr)
        return EXIT_INVALID
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
