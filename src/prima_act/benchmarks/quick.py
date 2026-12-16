"""Schedule a deadline-bounded Windows development run and retain its decisions."""
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import sys
from time import perf_counter_ns

from ..wire import digest
from .certificate import PANEL, PROFILE
from .local_preflight import native_probe, require_storage, storage_probe, storage_volumes
from .quick_plan import (CERT_STAGES, FIXTURE_IDS, SEED, STAGES, SHORT_LIMIT, V2, V2_MANDATORY, V2_POLICY, V2_STAGES,
                         V2_STRESS_LEVELS, allocation, choose, compatible_timings, digest_string, fixture_fingerprint,
                         forecast, measured_fingerprint, timing_rejection, trace_window_seconds)
from .quick_process import NS, arguments, atomic_json, duration_ns, monotonic_clock, parent_deadline, run_owned, shortfall_seconds
from .quick_inputs import sha
from .resource_profile import destinations, load_profiles, observed_resources

def read(path):
    return json.loads(path.read_bytes())


def timing_artifact(folder, row, fingerprint):
    stage = row["id"]
    expected = ("B00/receipt.json" if stage == "B01" else
                f"{stage}/receipt.json" if stage in FIXTURE_IDS else f"{stage}/quick-receipt.json")
    if row.get("artifact") != expected or not digest_string(row.get("sha256")):
        return False
    receipt = folder / expected
    if any(path.is_symlink() or path.is_junction() for path in (receipt.parent, receipt)):
        return False
    raw = receipt.read_bytes()
    if digest(raw) != row["sha256"]:
        return False
    data = json.loads(raw)
    if stage in ("B00", "B01"):
        return [(data["fixtures"][key]["numerator"], data["fixtures"][key]["denominator"])
                for key in ("smoke", "probe68")] == [(3, 8), (1, 5)]
    if stage == "B03":
        return data["matrix_conditions"] == 270 and data["controls"] == 9 and data["stress"]["offered"] == row["planned"]
    return (data.get("purpose") == "development_only" and data.get("complete_observation") ==
            dict(stage=stage, workload_size=row["planned"], protocol=fingerprint["protocol"], start_basis="cold")
            and data.get("model") == dict(manifest_sha256=fingerprint["caches"]["model"],
                                          worker_sha256=fingerprint["worker_script"], device=fingerprint["device"],
                                          runtime=fingerprint["runtime"]))


def prior_summaries(run, *, reject=lambda reason: None):
    try:
        folders = sorted(run.parent.iterdir(), reverse=True)
    except OSError:
        reject("history-directory-unavailable")
        return
    candidates = (folder for folder in folders if folder != run and folder.is_dir())
    for _, folder in zip(range(32), candidates):
        path = folder / "summary.json"
        try:
            if not path.is_file():
                continue
            if any(item.is_symlink() or item.is_junction() for item in (folder, path)):
                reject("linked-summary")
                continue
            summary = read(path)
            if (type(summary) is not dict or type(summary.get("timings")) is not list
                    or summary.get("purpose") not in ("development_only", "fixture_gate")
                    or summary.get("run_id") != folder.name):
                reject("invalid-summary-container")
                continue
        except (OSError, ValueError):
            reject("unreadable-summary")
            continue
        fingerprint = summary.get("fingerprint")
        verified = []
        for row in summary["timings"]:
            if reason := timing_rejection(row):
                reject(reason)
                continue
            valid = fixture_fingerprint if row["id"] in FIXTURE_IDS else measured_fingerprint
            if not valid(fingerprint):
                reject("invalid-fingerprint")
                continue
            try:
                if timing_artifact(folder, row, fingerprint):
                    verified.append(row)
                else:
                    reject("artifact-identity-mismatch")
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                reject("unreadable-artifact")
        if verified:
            yield dict(summary, timings=verified)


class Scheduler:
    def __init__(self, args, argv, *, clock=perf_counter_ns, invoke=run_owned):
        self.args, self.argv, self.clock, self.invoke = args, argv, clock, invoke
        self.run = args.run
        self.resource_profile = (os.environ.get("PRIMA_BENCHMARK_RESOURCE_PROFILE"),
                                 os.environ.get("PRIMA_BENCHMARK_RESOURCE_PROFILE_SHA256"))
        self.entered = args.entered * NS // args.frequency
        self.deadline = parent_deadline(self.entered + args.budget * NS)
        self.reserve = min(600, args.budget / 5) * NS
        self.work_end = self.deadline - int(self.reserve)
        self.rows = {}
        self.unreaped_model_job = False
        self.logs = args.run / "logs"
        self.logs.mkdir()
        self.stages = STAGES + CERT_STAGES if getattr(args, "include_certificates", False) else STAGES
        self.v2 = getattr(args, "profile", None) == V2
        fixtures_only = getattr(args, "fixtures_only", False)
        if self.v2:
            self.stages = V2_STAGES
        if fixtures_only:
            self.stages = tuple(stage for stage in STAGES if stage.id in FIXTURE_IDS)
        self.plan = dict(purpose="development_only", schema=1, id=self.run.name, seed=SEED,
                         budget_seconds=args.budget, finalization_reserve_seconds=self.reserve / NS,
                         short_conflict=False, stages=[forecast(stage, {}) for stage in self.stages])
        if fixtures_only:
            self.plan.update(purpose="fixture_gate", mandatory=list(FIXTURE_IDS))
        if getattr(args, "include_certificates", False):
            self.plan["certificate_panel"] = dict(id=PANEL, profile=PROFILE, version=1)
        if self.v2:
            self.plan.update(profile=V2, schema=2, mandatory=V2_MANDATORY, serving_policy=V2_POLICY,
                             variant_names=["B-legacy", "C-legacy", "B-optimized", "C-optimized", "B-strictReuse",
                                            "B-cert100", "B-certFixed", "B-refresh", "C-admission"],
                             core_blocks=3, core_offers_per_arm=3, pilot_minimum_lineages=3,
                             alternate_reader_timing="half the measured Model callback wall time",
                             pilot_fallback="Full100 and 1.5 times the measured callback with a two-second floor")
        self.checkpoint("planning")

    def seconds_left(self):
        return max(0, (self.work_end - self.clock()) / NS)

    def checkpoint(self, status="running", **extra):
        elapsed = (self.clock() - self.entered) / NS
        fields = {name: self.plan.get(name) for name in ("fingerprint", "hardware", "device", "effective_device",
                                                        "model", "comparison")}
        if "certificate_panel" in self.plan:
            fields["certificate_panel"] = self.plan["certificate_panel"]
            fields["source_tree"] = self.plan.get("source_tree")
        if self.v2:
            fields["profile"] = V2
            fields["source_dirty"] = self.plan.get("source_dirty")
        atomic_json(self.run / "plan.json", self.plan)
        atomic_json(self.run / "matrix.json", list(self.rows.values()))
        atomic_json(self.run / "summary.json", dict(
            fields, purpose=self.plan["purpose"], status=status, seed=SEED, run_id=self.run.name, stage_count=len(self.rows),
            budget_seconds=self.args.budget, elapsed_seconds=elapsed,
            remaining_seconds=max(0, self.args.budget - elapsed),
            timings=list(self.rows.values()), **extra))

    def skip(self, id, reason, *, card=None, status="omitted", forecast_seconds=None, planned=None):
        self.rows[id] = dict(id=id, card=card or id, status=status, coverage="none", reason=reason,
                             elapsed_seconds=0, forecast_seconds=forecast_seconds, planned=planned)
        self.checkpoint()

    def run_stage(self, id, command, seconds, *, card=None, coverage="setup", artifact=None, planned=None, end=None, whole=False):
        start = self.clock()
        limit = parent_deadline(min(end, self.work_end) if end is not None else self.work_end)
        required = duration_ns(seconds)
        stop = min(limit, start + required)
        if start >= stop:
            self.skip(id, "elapsed-time budget", card=card, forecast_seconds=seconds, planned=planned)
            return False
        out = self.logs / (id + ".log")
        resources = self.logs / (id + ".resources.jsonl")
        row = dict(id=id, card=card or id, status="running", coverage="none", requested_coverage=coverage,
                   planned=planned, forecast_seconds=seconds, elapsed_seconds=0,
                   log=out.relative_to(self.run).as_posix(), argv=[str(arg) for arg in command])
        if artifact:
            row["artifact"] = artifact.relative_to(self.run).as_posix()
        self.rows[id] = row
        self.checkpoint()
        if whole:
            try:
                if "prima_act.benchmarks.quick_work" in command:
                    profile, pin = self.resource_profile
                    profiles = load_profiles(Path(profile), pin) if profile else {}
                    estimate = observed_resources(
                        profiles, id, identity=self.plan.get("fingerprint"),
                        workload=dict(stage=card or id, size=planned, coverage=coverage),
                        inputs={"arguments": [str(arg) for arg in command if not str(arg).startswith(str(self.run))]},
                        paths=destinations(self.run, command), cap_ns=required)
                    row["resource_estimate"] = estimate
                    if estimate["reason_code"] != "priced":
                        row.update(status="blocked", reason=estimate.get("reason", "complete upper estimate exceeds the hard cap"))
                        self.checkpoint()
                        return False
                    locations = [(role, Path(path), size) for role, path, size in estimate["required_incremental_bytes"]]
                    row["storage_preflight"] = require_storage(storage_volumes(locations, probe=True))
                else:
                    storage_probe(self.run, 1)
            except (OSError, ValueError) as error:
                self.skip(id, str(error), status="blocked", card=card, forecast_seconds=seconds, planned=planned)
                return False
            start = self.clock()
            limit = parent_deadline(limit)
            extra = shortfall_seconds(required, limit - start)
            if extra:
                self.skip(id, f"whole stage needs {extra} additional seconds at dispatch", card=card,
                          forecast_seconds=seconds, planned=planned)
                return False
            stop = start + required
        env = os.environ | {"PRIMA_STAGE_RESOURCES": str(resources), "HF_HUB_OFFLINE": "1",
                            "TRANSFORMERS_OFFLINE": "1"}
        if self.plan.get("device") == "cuda":
            env["CUDA_VISIBLE_DEVICES"] = "0"
        usage = {}
        try:
            result = self.invoke(command, stop, out, env=env, usage=usage, clock=self.clock)
        except OSError as exc:
            row.update(status="failed", reason=f"launch failure: {exc}")
        else:
            row["exit_code"] = result
            if result in (None, 124):
                row.update(status="partial", reason="stage deadline reached")
            elif result != 0:
                row.update(status="failed", reason=f"exit {result}; see stage and worker logs")
                if self.plan.get("device") == "cuda" and out.is_file():
                    with out.open("rb") as stream:
                        stream.seek(max(0, out.stat().st_size - 16_384))
                        if b"out of memory" in stream.read().lower():
                            row["reason"] = "CUDA out of memory; see stage and worker logs"
            elif artifact and not artifact.is_file():
                row.update(status="failed", reason="stage exited without its required receipt")
            else:
                row.update(status="complete/audited", coverage=coverage)
                if artifact and artifact.name != "report.md":
                    row["sha256"] = sha(artifact)
        row["elapsed_seconds"] = (self.clock() - start) / NS
        row["remaining_seconds"] = self.seconds_left()
        row.update(usage)
        if usage.get("remaining_job_processes") and ("quick_work" in " ".join(row["argv"])):
            self.unreaped_model_job = True
        if resources.is_file():
            row["resources"] = resources.relative_to(self.run).as_posix()
        self.checkpoint()
        return row["status"] == "complete/audited"

    def py(self, module, *params):
        return [self.args.controller, "-B", "-m", "prima_act.benchmarks" + module, *params]

    def input_state(self):
        preflight = self.run / "preflight.json"
        if self.run_stage("Preflight", self.py(".quick_inputs", *self.argv), 30, artifact=preflight):
            return read(preflight)
        return {}

    def forecast(self, previous, measured=None, retrieval=None, verification=None):
        rows = [forecast(stage, previous, measured, retrieval, verification) for stage in self.stages]
        for row in rows:
            if row["id"].startswith(PANEL + "-"):
                row.update(card=PANEL, certificate_unit=row["id"].removeprefix(PANEL + "-"), short=False)
                if measured is not None:
                    estimate = row["setup_seconds"] + row["paid_calls"] * max(2, measured * 1.35)
                    if row["full_size"] == row["unit_size"]:
                        estimate = max(estimate, row["full_seconds"])
                    row.update(projected_seconds=estimate,
                               sample_timing="paid callback and whole-unit allowance for canonical setup and latency variation")
        self.plan["stages"] = rows
        return {row["id"]: row for row in rows}

    def short_cpu(self, rows, state, controller):
        blocked = {}
        if not controller:
            blocked["B00"] = blocked["B03"] = "pinned controller CLI unavailable"
        elif not (state["git"] and state["compiler"]):
            blocked["B00"] = "Git or the Windows C++ compiler is unavailable"
        for id in sorted(("B00", "B03"), key=lambda id: not rows[id]["short"]):
            row = rows[id]
            seconds = allocation(row)
            if id == "B00" and self.plan["purpose"] == "fixture_gate":
                # Cold Windows exports can spend over two minutes installing and building.
                # Use otherwise idle fixture time, retaining B03 and the finalization reserve.
                spare = self.seconds_left() - allocation(rows["B03"]) - 2
                seconds = max(seconds, min(660, int(spare)))
            if id in blocked:
                self.skip(id, blocked[id], status="blocked", planned=row["selected_size"])
            elif seconds > self.seconds_left():
                self.skip(id, "whole short run exceeds remaining budget", planned=row["selected_size"],
                          forecast_seconds=seconds)
            elif id == "B00":
                folder = self.run / "B00"
                command = [self.args.controller, self.args.root / "tools/verify_fixture.py", "--out", folder]
                wheels = self.args.wheelhouse or self.args.root / "runs/followup-wheelhouse"
                if wheels.is_dir():
                    command.extend(("--wheelhouse", wheels))
                self.run_stage(id, command, seconds, coverage="full", artifact=folder / "receipt.json", planned=1, whole=True)
            else:
                folder = self.run / "B03"
                self.run_stage(id, self.py("", "race", "--out", folder, "--stress-offers", str(row["selected_size"])),
                               seconds, coverage=row["coverage"], artifact=folder / "receipt.json",
                               planned=row["selected_size"], whole=True)
        if self.rows["B00"]["status"] == "complete/audited":
            self.rows["B01"] = dict(id="B01", card="B01", status="complete/audited", coverage="full",
                                    reason="shared independent fixture scoring", elapsed_seconds=0,
                                    forecast_seconds=0, artifact=self.rows["B00"]["artifact"],
                                    sha256=self.rows["B00"]["sha256"], planned=1)
        else:
            self.skip("B01", "shared B00 export did not finish", status="blocked", planned=1)

    def model(self, state):
        dev = self.run / "development"
        if not state.get("model_available"):
            self.skip("Model", "selected local model, worker or memory unavailable", status="blocked")
            return None
        if self.seconds_left() < 360:
            self.skip("Model", "callback verification does not fit remaining work window")
            return None
        fixture_native = self.run / "B00/build-candidate/libprima_act_native.disabled"
        if not self.args.library and self.rows["B00"]["status"] == "complete/audited" and fixture_native.is_file():
            native = self.run / "native.dll"
            copy_file = "from shutil import copyfile; from sys import argv; copyfile(argv[1], argv[2])"
            if self.run_stage("Native", [self.args.controller, "-I", "-c", copy_file, fixture_native, native], 15,
                              artifact=native):
                state["library"] = str(native)
                self.plan["native_sha256"] = self.rows["Native"]["sha256"]
        try:
            self.plan["native_preflight"] = native_probe(state["library"], self.args.root)
        except ValueError as error:
            self.skip("Model", str(error), status="blocked")
            return None
        prepare = self.py(".quick_panels", "prepare", state["prepared"], dev)
        if self.v2:
            prepare.append("--development-v2")
        dev_ready = self.run_stage("Development", prepare,
                                   25, artifact=dev / "manifest.json")
        inputs = dev if dev_ready else self.run / "probe-inputs"
        if not dev_ready and not self.run_stage(
                "ProbeInputs", self.py(".quick_panels", "probe-inputs", self.args.data, inputs), 30):
            self.skip("Model", "no verified public records for callback probe", status="blocked")
            return None
        probe = self.run / "Model"
        command = self.worker_command(state, "Model", probe, inputs)
        if not self.run_stage("Model", command, 360, artifact=probe / "receipt.json", planned=1, whole=True):
            self.plan["device_note"] = "effective callback profile unavailable; independent CPU work remains usable"
            return None
        try:
            result = read(probe / "receipt.json")
            fingerprint = self.plan["fingerprint"]
            model = result["model"]
            stages = result["attempts"][0]["stages_ns"]
            if (result["status"] != "model_callbacks_verified" or type(stages) is not dict or not stages
                    or any(type(value) is not int or value < 0 for value in stages.values()) or not sum(stages.values())
                    or model != dict(manifest_sha256=fingerprint["caches"]["model"], worker_sha256=fingerprint["worker_script"],
                                     device=state["device"], runtime=model["runtime"])
                    or not measured_fingerprint(fingerprint | {"runtime": model["runtime"]})):
                raise ValueError("callback receipt differs from the requested host and workload")
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            self.skip("Model", "Malformed or mismatched callback receipt. Reprofile on the intended host.", status="blocked")
            return None
        self.plan["model"] = model
        fingerprint["runtime"] = model["runtime"]
        self.plan["effective_device"] = model["device"]
        return (sum(stages.values()) / NS, (stages.get("dense", 0) + stages.get("rerank", 0) * 4) / NS,
                stages.get("verification", 0) / NS)

    def worker_command(self, state, card, out, dev):
        command = self.py(".quick_work", card, "--out", out, "--models", state["model"],
                          "--worker-python", state["worker_python"], "--device", state["device"],
                          "--library", state["library"], "--development", dev, "--preflight",
                          self.run / "preflight.json", "--model-check", self.run / "Model/receipt.json",
                          "--pilot", self.run / "B02/pilot.json")
        if state.get("alternate"):
            command.extend(("--alternate-models", state["alternate"]))
        if card in {"B05", "B08a-Software", "B08a-Legal", "B08b"} and (approval := getattr(self.args, "development_approval_sha256", None)):
            command.extend(("--development-approval-sha256", approval))
        if card == "B12" and (review := getattr(self.args, "natural_review_manifest_sha256", None)):
            command.extend(("--natural-review-manifest-sha256", review))
        if card == "B06" and (review := getattr(self.args, "correction_import_sha256", None)):
            command.extend(("--correction-import-sha256", review))
        if self.v2:
            command.extend(("--profile", V2, "--embedding-cache", self.run.parent / ".canonical-embeddings"))
        return command

    def model_card(self, row, state, *, index=0, seconds=None):
        card = row.get("card", row["id"])
        id = row["id"] if index == 0 else f"{row['id'] if card == PANEL else card}-{index:03d}"
        if self.unreaped_model_job:
            self.skip(id, "previous model-process termination exceeded its cleanup allowance", card=card, status="blocked")
            return False
        folder = self.run / id
        dev = self.run / "development"
        command = self.worker_command(state, card, folder, dev)
        seconds = allocation(row) if seconds is None else seconds
        if self.v2 and card == "B02":
            seconds = max(5400, seconds)
        command.extend(("--count", str(row["selected_size"]), "--index", str(index),
                        "--stage-seconds", str(seconds)))
        if card == "B12":
            command.extend(("--natural-mode", row.get("mode", "accelerated")))
            if source_block := row.get("source_block"):
                command.extend(("--source-block", source_block))
        if card == PANEL:
            command.extend(("--certificate-unit", row["certificate_unit"]))
        if row["coverage"] == "full":
            command.append("--full")
        ready = self.run_stage(id, command, seconds, card=card,
                               coverage=row["coverage"], artifact=folder / "quick-receipt.json",
                               planned=row["selected_size"], whole=True)
        if ready:
            self.rows[id]["start_basis"] = ("cold" if not self.v2 or card.startswith("B04-") or card == "Calibration"
                                           else "cache-state-unverified")
        return ready

    def price_trace(self, row, measured, *, stress_index=0):
        pilot_path = self.run / "B02/pilot.json"
        draft = read(pilot_path) if pilot_path.is_file() else {}
        deadline = max(2, (draft.get("primary_deadline_ns") or round(1.5 * measured * NS)) / NS)
        reference_rate = draft.get("service_rate") or 1 / max(0.2, measured)
        estimate = row["projected_seconds"]
        if self.v2 and row["id"] == f"{PANEL}-stress":
            estimate = row.setdefault("unpriced_seconds", estimate)
        if horizon := trace_window_seconds(row, deadline, reference_rate,
                                           v2_stress_index=stress_index if self.v2 else None):
            row.update(trace_window_seconds=horizon, deadline_seconds=deadline, reference_rate=reference_rate,
                       projected_seconds=max(estimate, row["setup_seconds"] + horizon))

    def compare(self, measured, rows, state):
        model_rows = [rows[stage.id] for stage in self.stages if "Model" in stage.dependencies]
        dev = self.run / "development/manifest.json"
        pending = []
        if self.plan.get("short_conflict"):
            for row in model_rows:
                self.skip(row["id"], "protected short workloads exceed this cap", planned=row["selected_size"])
            return
        if measured is not None and not state["available"]["Natural"]:
            base = rows["B12"]
            natural = []
            for block in state["natural_windows"]:
                id = block["id"]
                compute = block["offers"] * measured * 2
                for mode, window in (("natural", block["seconds"]), ("accelerated", block["seconds"] / block["acceleration"])):
                    seconds = base["setup_seconds"] + 2 * (window + compute + 2 * measured + 3)
                    short = seconds < SHORT_LIMIT
                    natural.append(dict(base, card="B12", id=f"B12-{mode}-{id}", mode=mode, source_block=id,
                                        full_size=2, selected_size=1, full_seconds=seconds, projected_seconds=seconds,
                                        short=short, coverage="full", timing_source="source window plus measured callback",
                                        reason="whole matched source window"))
            if natural:
                model_rows.remove(base)
                model_rows.extend(sorted(natural, key=lambda row: (row["mode"] != "accelerated", row["id"])))
                self.plan["stages"].extend(natural)
        for row in model_rows:
            reason = None
            for dependency in row["dependencies"]:
                if dependency == "Model" and measured is None:
                    reason = "paid model callback profile unavailable"
                elif dependency == "Development" and not dev.is_file():
                    reason = "verified WikiFactDiff development lineages unavailable"
                elif state.get("available", {}).get(dependency):
                    reason = state["available"][dependency]
            if reason:
                self.skip(row["id"], reason, status="blocked", planned=row["selected_size"], card=row.get("card"))
            else:
                self.price_trace(row, measured)
                pending.append(row)
        decision = choose(pending, self.seconds_left())
        self.plan["short_conflict"] |= decision["short_conflict"]
        priority = {name: i for i, name in enumerate(("B02", "B07", *(stage.id for stage in CERT_STAGES)))}
        for row in sorted(pending, key=lambda row: (not row["short"], priority.get(row["id"], 100)
                                                   if "certificate_panel" in self.plan else 0)):
            self.price_trace(row, measured)
            if allocation(row) > self.seconds_left() or decision["short_conflict"] and not row["short"]:
                self.skip(row["id"], "matched unit did not fit after protecting short work",
                          planned=row["selected_size"], forecast_seconds=allocation(row), card=row.get("card"))
            else:
                self.model_card(row, state)
            if row["id"] == f"{PANEL}-stress" and self.rows[row["id"]]["status"] == "complete/audited":
                for index in range(1, len(V2_STRESS_LEVELS) if self.v2 else 5):
                    unit = dict(row) if self.v2 else row
                    if self.v2:
                        self.price_trace(unit, measured, stress_index=index)
                    if allocation(unit) > self.seconds_left():
                        self.skip(f"{row['id']}-{index:03d}", "whole stress unit exceeds remaining budget", card=PANEL,
                                  planned=unit["selected_size"], forecast_seconds=allocation(unit))
                    else:
                        self.model_card(unit, state, index=index)
        primary = rows["B07"]
        if self.rows.get("B07", {}).get("status") != "complete/audited" or primary["coverage"] == "full":
            return
        groups = len(read(dev)["groups"]["comparison"])
        for index in range(1, groups // primary["selected_size"]):
            seconds = allocation(primary) * (2.5 if index >= 2 and index % 2 == 0 else 1.0)
            if seconds > self.seconds_left():
                self.plan["expansion_stopped_at"] = index
                break
            if not self.model_card(primary, state, index=index, seconds=seconds):
                break
        load = rows["B09"]
        for index in (1, 2):
            if self.rows.get("B09", {}).get("status") != "complete/audited" or allocation(load) > self.seconds_left():
                break
            if not self.model_card(load, state, index=index):
                break

    def finish(self, status):
        stop = self.deadline - min(2 * NS, self.args.budget * NS // 8)
        remaining = (stop - self.clock()) / NS
        if remaining > 0:
            if not self.run_stage("Report", self.py(".quick_report", "--run", self.run), remaining,
                                  end=stop, artifact=self.run / "report.md"):
                status = "partial_report"
        else:
            status = "partial_report"
        self.checkpoint(status)

    def execute(self):
        if getattr(self.args, "fixtures_only", False):
            rows = self.forecast({})
            if self.args.plan_only:
                self.finish("plan_only")
                return
            controller = self.run_stage("Controller", self.py("", "--help"), 15)
            self.short_cpu(rows, {"git": bool(shutil.which("git")), "compiler": bool(shutil.which("g++"))}, controller)
            complete = all(self.rows[id]["status"] == "complete/audited" and self.rows[id]["coverage"] == "full"
                           for id in FIXTURE_IDS)
            self.finish("fixture_report" if complete else "partial_fixtures")
            return
        state = self.input_state()
        if state:
            self.plan.update({key: state[key] for key in ("fingerprint", "hardware", "device", "available")})
            if "certificate_panel" in self.plan:
                self.plan["source_tree"] = state.get("source_tree")
            if self.v2:
                self.plan.update(source_revision=state["fingerprint"]["code"], source_dirty=state.get("source_dirty"))
        rejected = Counter()
        def reject(reason):
            rejected[reason] += 1

        history = list(prior_summaries(self.run, reject=reject))
        prior = compatible_timings(history, state["fingerprint"], reject=reject) if state else {}
        self.plan["ignored_timing_history"] = rejected
        rows = self.forecast(prior)
        cpu = state or {"git": bool(shutil.which("git")), "compiler": bool(shutil.which("g++"))}
        unavailable = {} if cpu["git"] and cpu["compiler"] else {"B00": "needs Git and C++", "B01": "needs B00"}
        for stage in self.stages:
            for dependency in stage.dependencies:
                if reason := state.get("available", {}).get(dependency):
                    unavailable[stage.id] = reason
                elif dependency == "Model" and not state.get("model_available"):
                    unavailable.setdefault(stage.id, "selected model profile or worker unavailable")
        initial = choose(list(rows.values()), self.seconds_left(), blocked=unavailable)
        self.plan.update(admission=initial, short_conflict=initial["short_conflict"], unavailable=unavailable)
        self.checkpoint("planned")
        if self.args.plan_only:
            self.finish("plan_only")
            return
        controller = self.run_stage("Controller", self.py("", "--help"), 15)
        self.short_cpu(rows, cpu, controller)
        durations = self.model(state) if controller and not self.plan["short_conflict"] else None
        if durations is not None:
            prior |= compatible_timings(history, self.plan["fingerprint"], reject=reject)
            rows = self.forecast(prior, *durations)
            (self.plan["callback_seconds"], self.plan["retrieval_callback_seconds"],
             self.plan["verification_callback_seconds"]) = durations
        previous = next((item for item in history if item.get("fingerprint")), None)
        if previous and state:
            left, right = previous["fingerprint"], self.plan["fingerprint"]
            self.plan["comparison"] = dict(prior_run=previous.get("run_id"),
                                            changed=sorted(key for key in left.keys() | right.keys()
                                                           if left.get(key) != right.get(key)))
        self.compare(durations[0] if durations else None, rows, state)
        missing = [id for id in V2_MANDATORY if self.rows.get(id, {}).get("status") != "complete/audited"] if self.v2 else []
        if missing:
            self.plan["mandatory_incomplete"] = missing
        self.finish("partial_development" if missing else "development_report")


if __name__ == "__main__":
    args = arguments().parse_args()
    Scheduler(args, sys.argv[1:], clock=monotonic_clock(args.entered * NS // args.frequency, args.boot_tick)).execute()
