"""Exercise the Windows supervisor and nine arms on one previously exposed history."""
import argparse
from math import isfinite
from pathlib import Path
import sys
from time import perf_counter_ns

from prima_act.benchmarks import paired_study
from prima_act.benchmarks.data import file_hash, write_json
from prima_act.benchmarks.models import Worker
from prima_act.benchmarks.local_preflight import native_probe
from prima_act.benchmarks.paired_design import orders
from prima_act.benchmarks.paired_registration import build, host_identity, require_pins
from prima_act.benchmarks.pilot import select_units, wiki_labels
from prima_act.benchmarks.quick_work import verify_partition
from prima_act.benchmarks.quick_process import NS, duration_ns, shortfall_seconds
from prima_act.benchmarks.serve import LIMITS, Serving
from prima_act.native import Native
from prima_act.project import project_root
from prima_act.wire import digest, encode, read_json, require


def read(path):
    return read_json(path.read_bytes())


def exposed_inputs(args, *, public_only):
    policy = project_root() / "configs/final-development-v1.json"
    final = read(policy)
    require(file_hash(args.development / "manifest.json") == final["development_sha256"], "requires the historical exposed partition")
    require(file_hash(args.models) == final["models_sha256"], "requires the proven local CUDA manifest")
    exposed = verify_partition(args.development, "comparison", public_only=public_only)
    unit = select_units(read(exposed / "development.public.json"), 3, seed=final["selection_seed"])[2]
    require(digest(encode(unit["group"])) == final["blocks"][2]["group_sha256"], "requires the historical changing lineage")
    records = read(exposed / "corpus.public.json")
    name, group, offer, edit = (digest(encode(["exposed-nine-arm-diagnostic-v1", role, unit["id"]]))
                               for role in ("block", "group", "offer", "edit"))
    public = dict(schema=2, purpose="paired-strict-estimation", schedule="open-loop", initial=records,
                  blocks=[dict(id=name, demands=[dict(id=offer, group=group, question=unit["question"], arrival=0,
                                                      deadline=75_000_000_000, stratum="previously exposed changing history")],
                               events=[dict(id=edit, arrival=25_000_000_000, record=unit["edit"])],
                               source_families=[group], window_ns=75_000_000_000)])
    exposure = dict(kind="previously-exposed-diagnostic", historical_plan_sha256=file_hash(policy),
                    development_sha256=final["development_sha256"], original_member=unit["id"], planned_arm_attempts=9)
    return public, unit, exposed, exposure


def prepare(args):
    public, unit, exposed, exposure = exposed_inputs(args, public_only=args.plan_only)
    block, = public["blocks"]
    demand, = block["demands"]
    name, group, offer = block["id"], demand["group"], demand["id"]
    source_id = unit["id"]
    private = None
    if not args.plan_only:
        label = wiki_labels(exposed / "development.truth.json")
        cases = {digest(encode([[source_id, record["revision"], record["sha256"]]])):
                 {key: value for key, value in label(dict(lineage=source_id), {source_id: record}, {}).items()
                  if key in {"aliases", "support_sets", "provenance"}} for record in (unit["initial"], unit["edit"])}
        private = dict(schema=1, cases={offer: dict(demand_sha256=digest(encode([group, unit["question"]])),
                                                   sources=[source_id], by_snapshot=cases)})
    profile = read(args.profile)
    require(type(profile) is dict and type(profile.get("host")) is dict and type(profile.get("model")) is dict,
            "malformed cold startup profile. Recapture it on the intended host.")
    elapsed = profile.get("profile_seconds")
    require(type(elapsed) in (int, float) and isfinite(elapsed) and elapsed > 0,
            "profile needs a finite positive cold startup observation. Recapture it on the intended host.")
    require_pins(profile["host"], host_identity(args, include_installation="installation_sha256" in profile["host"]),
                 "local rehearsal host changed")
    draft = dict(id="exposed-nine-arm-diagnostic-v1", study_scope="previously exposed engineering rehearsal",
                 caps=LIMITS | {"certificate_pairs": 0}, independent_groups=1, reader_output_cap=48,
                 min_alternate_reader_ns=0, seed=17, analysis_seed=29, analysis_draws=39,
                 mixture={"previously exposed changing history": 1}, reference_offers_per_second=1,
                 block_factors={name: dict(deadline_multiple=1, load_multiple=1, repeat=0)}, repeat_count=1,
                 deadline_ns=75_000_000_000, deadline_multiples=[1], load_multiples=[1],
                 execution=dict(wall_seconds=args.seconds, minimum_output_free_bytes=512 * 1024**2))
    public, registration, request = build(draft, public, profile, digest(encode(private)) if private else "0" * 64)
    startup_ns = (duration_ns(elapsed) * 5 + 3) // 4
    grid = paired_study.study_grid(public, registration)
    admission = paired_study.paired_admission(grid, now_ns=0, authorized_stop_ns=1200 * NS, stop_ns=1200 * NS,
                                             reserve_ns=2 * NS, startup_ns=startup_ns)
    minimum = shortfall_seconds(admission["required_ns"], 0)
    if args.plan_only:
        print(encode(dict(status="previously exposed sample plan only", counts=request["counts"],
                          source_revision=profile["host"]["source_revision"], wall_seconds=args.seconds,
                          minimum_wall_seconds=minimum, cold_profile_seconds=elapsed,
                          minimum_output_free_bytes=registration["execution"]["minimum_output_free_bytes"])).decode())
        return None
    require(args.seconds >= minimum, f"whole rehearsal needs at least {minimum} seconds before exposure")
    native_probe(args.library, project_root())
    args.out.mkdir(parents=True)
    for filename, value in (("public.json", public), ("registration.json", registration), ("truth.json", private)):
        write_json(args.out / filename, value)
    write_json(args.out / "exposure-intent.json", exposure)
    return public, registration, digest(encode(exposure)), startup_ns


def checked_inputs(args):
    public, registration = (read(args.out / name) for name in ("public.json", "registration.json"))
    require(registration["study_scope"] == "previously exposed engineering rehearsal", "requires the isolated exposed rehearsal")
    planned, _, _, exposure = exposed_inputs(args, public_only=True)
    block, order = next(orders(planned["blocks"], 17))
    planned["blocks"] = [block | dict(order=order, seed=17)]
    require(public == planned and read(args.out / "exposure-intent.json") == exposure,
            "local rehearsal differs from the pinned changing history or exposure intent")
    return public, registration, digest(encode(exposure))


def worker(args):
    require(args.session is not None and args.head is not None, "owned child context missing")
    public, registration, evidence_sha = checked_inputs(args)
    require(args.custody == evidence_sha, "local rehearsal custody differs from the verified exposure")
    out, anchor = args.out / "run", args.out / "anchor"
    paired_study.verify_execution(public, registration, out, args.custody, anchor, args.head, active_session=args.session)
    with Worker(args.worker_python, project_root() / "tools/model_worker.py", args.models,
                out / "executions" / (args.session + ".worker.log"), args.device) as model:
        runner = Serving(model, Native(args.library), output_cap=registration["reader_output_cap"])
        paired_study.run_study(public, registration, out, runner, args.session)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("models", "library", "worker-python", "out", "development", "profile"):
        parser.add_argument("--" + field, type=Path, required=field != "profile")
    parser.add_argument("--seconds", type=int, default=900)
    parser.add_argument("--device", choices=("cuda",), default="cuda")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--resume", action="store_true")
    modes.add_argument("--audit-only", action="store_true")
    parser.add_argument("--session", help=argparse.SUPPRESS)
    parser.add_argument("--head")
    parser.add_argument("--custody", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.session:
        worker(args)
        return
    out, anchor = args.out / "run", args.out / "anchor"
    startup_ns = None
    require(0 < args.seconds <= 1200, "bounded engineering rehearsal wall is outside its allowed range")
    if args.resume or args.audit_only:
        public, registration, evidence_sha = checked_inputs(args)
        require(args.head, "continued rehearsal needs its exact checkpoint")
        first = args.head
        if args.resume:
            host = registration["host"]
            require_pins(host, host_identity(args, include_installation="installation_sha256" in host),
                         "rehearsal resume host changed")
            native_probe(args.library, project_root())
            startup_ns = 300 * NS
    else:
        require(args.profile and args.seconds > 675, "requires the exact host profile and a full sample allowance")
        prepared = prepare(args)
        if args.plan_only:
            return
        public, registration, evidence_sha, startup_ns = prepared
        first = paired_study.initialize_execution(public, registration, out, evidence_sha, anchor)["head_sha256"]

    def command(session, head):
        return [sys.executable, str(Path(__file__).resolve()), "--worker-python", args.worker_python, "--models", args.models,
                "--library", args.library, "--development", args.development, "--out", args.out, "--session", session,
                "--head", head, "--custody", evidence_sha]

    head = first
    if not args.audit_only:
        started = perf_counter_ns()
        try:
            result = paired_study.supervise_study(public, registration, out, args.seconds, evidence_sha, [], anchor=anchor,
                                                  trusted_head=first, owned_command=command, startup_ns=startup_ns)
        finally:
            print(f"exposed nine-arm elapsed {(perf_counter_ns() - started) / 1e9:.3f} seconds", flush=True)
        head = result["head_sha256"]
    report = paired_study.audit_study(public, registration, args.out / "truth.json", out, approval=evidence_sha,
                                     anchor=anchor, trusted_head=head)
    print(encode(dict(purpose=registration["study_scope"], audited_cells=report["audited_cells"],
                      scheduled_cells=report["offered_cells"], contrasts=len(report["estimates"]),
                      execution=report["execution"])).decode(), flush=True)


if __name__ == "__main__":
    main()
