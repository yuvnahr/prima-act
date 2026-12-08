"""Seal or verify the allowlisted final engineering and manuscript evidence."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from prima_act.benchmarks.data import file_hash
from prima_act.benchmarks.final_power import SCENARIO_RATES, monte_carlo, prospective_protocol
from prima_act.benchmarks.paired_inventory import durable_json
from prima_act.benchmarks.planning_family import verify_family_result
from prima_act.benchmarks.research_archive import import_archive
from prima_act.benchmarks.research_history import portable
from prima_act.benchmarks.versionqa_sources import audit_authority
from prima_act.wire import digest, encode, read_json, require

from beir_evidence import spots as beir_spots, verify_evidence as verify_beir
from final_asset_bill import verify as verify_asset_bill
from final_evidence import FILES as DEVELOPMENT_FILES, csv_bytes, project as project_development, verify as verify_development
from final_packing_evidence import export as project_packing
from operating_exhibits import MEMBERS as OPERATING_EXHIBITS, OBSERVATIONS as OPERATING_DATA, verify as verify_operating_exhibits


MEMBERS = {"execution-plan.json", "packing-execution-plan.json", "packing-observations.json", "power-simulation.json",
           "task-ledger.json", "inventory.json", "manuscript.csv", "manuscript.md"} | {
               f"development/{name}" for name in DEVELOPMENT_FILES | {"manifest.json"}}
SIMULATION = "full-decision-simulation-v2.json"
BEIR_EVIDENCE = "beir-development-observations.json"
SHARED_SIMULATION = "shared-family-simulation-v3.json"
SHARED_EXECUTION = "shared-family-simulation-v3-execution.json"
ASSET_BILL = "asset-bill-v1.json"
PRIMARY_SMOKE = "full-decision-guarded-v3-smoke.json"
VERSIONQA_AUTHORITY = "versionqa-source-authority-v1.json"
GUARDED_FAMILY = "shared-family-simulation-guarded-v3.json"
GUARDED_EXECUTION = "shared-family-simulation-guarded-v3-execution.json"


def release_members(schema):
    members = MEMBERS | ({SIMULATION} if schema >= 2 else set())
    return members | ({BEIR_EVIDENCE} if schema >= 3 else set()) | (
        {SHARED_SIMULATION, SHARED_EXECUTION} if schema >= 4 else set()) | (
        {ASSET_BILL} if schema >= 5 else set()) | (OPERATING_EXHIBITS if schema >= 6 else set()) | (
        {PRIMARY_SMOKE} if schema >= 7 else set()) | ({VERSIONQA_AUTHORITY} if schema >= 8 else set()) | (
        {GUARDED_FAMILY, GUARDED_EXECUTION} if schema >= 9 else set())


def read(path):
    return read_json(path.read_bytes())


def manuscript(root, project):
    historical = portable(project / "benchmark-results/20261204-031138-d31a4b79")["census"]
    release = read(root / "development/tables.json")
    pack = read(root / "packing-observations.json")
    acquisitions = read(project / "benchmark-readiness/20261204-acquisition/checks.json")
    rows = [
        dict(study="Original B07", endpoint="C - B decision targets", value="+0.03 point and two-sided lower above 0",
             source="../../docs/benchmarks.md", interpretation="Historical protocol"),
        dict(study="Run 1", endpoint="B07 paired sample", value="8; offer costs NR", source="../../docs/mechanism-evidence.md",
             interpretation="Aggregate-only; fixed64 reference"),
        dict(study="Run 2", endpoint="Primary strict B / C", value="1/8 / 0/8", source="../../docs/development-v2-overnight-results.md",
             interpretation="Full100 reference; historical development"),
        dict(study="Run 2", endpoint="All compact global strict", value=f"{historical['strict']}/{historical['offers']}",
             source="../../benchmark-results/20261204-031138-d31a4b79/tables.json", interpretation="Mixed experiments; descriptive census"),
        dict(study="Run 2", endpoint="Incomplete retained pairs", value=f"{historical['incomplete_pairs']}/{historical['pairs']}",
             source="../../benchmark-results/20261204-031138-d31a4b79/pairs.json", interpretation="No retrospective imputation"),
        dict(study="Acquisition development", endpoint="Timed train BEIR queries",
             value=sum(corpus["queries"] for corpus in acquisitions["beir"]["corpora"].values()),
             source="../20261204-acquisition/checks.json", interpretation="Three distinct collections; native quality"),
        dict(study="Run 1 authority amendment", endpoint="Harm under retrieval invariance", value="1 observed counterexample",
             source="../../docs/development-v2-baseline.md", interpretation="Current authority differed while proof held"),
    ]
    for row in release["arms"]:
        rows.append(dict(study="New strict retry development", endpoint=row["arm"],
            value=f"{row['global_strict_success']['total']}/{row['offered']} strict; {row['pairs']['total']} pairs; "
                  f"{row['reader_cuda_ns']['total'] / 10**9:.3f} reader CUDA s",
            source="development/observations.json", interpretation="Controlled, exposed, descriptive"))
    for arm in pack["arms"]:
        rows.append(dict(study="New fixed-cap MuSiQue", endpoint=arm["arm"],
                         value=f"{sum(row['terminal'] == 'published' for row in arm['offers'])}/{len(arm['offers'])} publications",
                         source="packing-observations.json", interpretation="Same exposed answerable and insufficient group"))
    if (root / SIMULATION).is_file():
        simulation = read(root / SIMULATION)
        null, = [row for row in simulation["outcomes"] if row["scenario"]["id"] == "joint-null"]
        rate = null["rates"]["any_claim"]
        rows.append(dict(study="Prospective planning fixture", endpoint="Any family decision under the joint null",
                         value=f"{rate['events']}/{rate['draws']} simulated campaigns",
                         source=SIMULATION, interpretation="Synthetic fixed-block planning scenario"))
    if (root / BEIR_EVIDENCE).is_file():
        beir = read(root / BEIR_EVIDENCE)
        timing = beir["timing"]
        projected = sum(row["queries"] for row in timing["corpora"].values())
        timed = sum(row["metrics"]["full100"]["live_queries"] for row in timing["corpora"].values())
        planned, planned_timed = (sum(row[key] for row in timing["planned"].values()) for key in ("projected", "timed"))
        rows.append(dict(study="Counterbalanced BEIR training", endpoint="Audited projection and timed coverage",
                         value=f"{projected}/{planned} projected and {timed}/{planned_timed} timed",
                         source=BEIR_EVIDENCE, interpretation="Disjoint from the retained diagnostic, descriptive training evidence"))
        for spot in beir_spots(beir):
            (corpus, planned), = spot["planned"].items()
            stage = spot["stages"].get(corpus)
            durable = stage["durable"] if stage else {"projected": 0, "timed": 0}
            label = {"nfcorpus": "NFCorpus", "scifact": "SciFact", "fiqa": "FiQA"}[corpus]
            rows.append(dict(study=f"{label} disjoint spot check", endpoint="Durable projection and timed coverage",
                value=f"{durable['projected']}/{planned['projected']} projected and {durable['timed']}/{planned['timed']} timed",
                source=BEIR_EVIDENCE, interpretation="Descriptive coverage from the separately committed training sample"))
    if (root / SHARED_SIMULATION).is_file():
        shared = read(root / SHARED_SIMULATION)
        for row in shared["outcomes"]:
            rate = row["rates"]["any_claim"]
            coverage = row["rates"]["full_interval_coverage"]
            rows.append(dict(study="Shared-restart planning simulation", endpoint=row["scenario"]["id"],
                value=f"{rate['events']}/{rate['draws']} decisions; {coverage['events']}/{coverage['draws']} joint coverage",
                source=SHARED_SIMULATION, interpretation="Synthetic campaigns with shared restart outcomes"))
    if (root / PRIMARY_SMOKE).is_file():
        for row in read(root / PRIMARY_SMOKE)["outcomes"]:
            decisions = row["rates"]["any_claim"]
            rows.append(dict(study="Guarded-v3 implementation check", endpoint=row["scenario"]["id"],
                value=f"{row['unresolved_strict_pairs']}/{row['prescheduled_pairs']} unresolved pairs; "
                      f"{decisions['events']}/{decisions['draws']} decisions",
                source=PRIMARY_SMOKE, interpretation="Synthetic smoke protocol"))
    if (root / GUARDED_FAMILY).is_file():
        for row in read(root / GUARDED_FAMILY)["outcomes"]:
            decisions = row["rates"]["any_claim"]
            first, last = row["observed_connected_block_range"]
            rows.append(dict(study="Guarded-v3 shared-restart planning", endpoint=row["scenario"]["id"],
                value=f"{decisions['events']}/{decisions['draws']} decisions with {first} to {last} connected blocks per campaign",
                source=GUARDED_FAMILY, interpretation="Synthetic campaigns with controlled history repetition and missingness"))
    rows += [dict(study=study, endpoint="Strict causal contrast", value="NR", source="task-ledger.json", interpretation="Later authorized measurements")
             for study in ("Independent estimation", "Original confirmation")]
    report = ["# Manuscript evidence", "", "NR indicates unavailable evidence. Keep each endpoint and cohort separate.",
              "", "| Study | Endpoint | Observation | Interpretation |", "| --- | --- | --- | --- |"]
    for row in rows:
        report.append(f"| {row['study']} | {row['endpoint']} | {row['value']} | {row['interpretation']} [Source]({row['source']}) |")
    report += ["", "[Paired transitions and missingness bounds](development/pairs.csv) · [Reader work](development/reader-work.svg)", ""]
    if (root / OPERATING_DATA).is_file():
        report.append("[Operating figures](operating-exhibits.svg) · [Source data](operating-observations.csv)\n")
    return csv_bytes(rows), "\n".join(report).encode()


def verify_versionqa(record, historical, preflight, data):
    require(record["schema"] == 1 and record["domains"].keys() == {"software", "legal"}, "invalid VersionQA authority exhibit")
    for domain, row in record["domains"].items():
        source = historical[domain]
        require(row["release"] == source["release"] and row["archived_coordinate_map_sha256"] == source["sha256"]
                and row["coordinates"] == source["coverage"]
                and all(counts.keys() <= {"bound", "UNKNOWN"} and all(type(n) is int and n >= 0 for n in counts.values())
                        for counts in (row["sources"], row["chunks"]))
                and sum(row["sources"].values()) == source["source_documents"]
                and type(row["lineages"]) is int and 0 < row["lineages"] <= row["sources"]["bound"]
                and all(len(row[key]) == 64 and set(row[key]) <= set("0123456789abcdef")
                        for key in ("catalog_sha256", "mapping_sha256"))
                and preflight[f"VersionQA {domain.title()}"] == dict(exact_original_coordinates=row["coordinates"]["exact"],
                      chunks=sum(row["coordinates"].values()), status="PASS")
                and sum(row["chunks"].values()) == sum(row["coordinates"].values())
                and type(row["effective_dates_verified"]) is int and row["effective_dates_verified"] == 0,
                "VersionQA original coordinates or lineage coverage contradict the pinned acquisition")
        if data is not None:
            folder = f"versionqa-{domain}"
            require(row == audit_authority(folder, data / folder)[1] | {"archived_coordinate_map_sha256": source["sha256"]},
                    "VersionQA authority exhibit differs from the verified originals")


def verify_shared_execution(root, project, simulation, receipt, ledger, file_sha256):
    protocol_raw = (project / "configs" / simulation).read_bytes().replace(b"\r\n", b"\n")
    protocol = read_json(protocol_raw)
    result = read(root / simulation)
    verify_family_result(protocol, result)
    execution = read(root / receipt)
    source = execution["source_revision"]
    require(type(source) is str and len(source) == 40 and set(source) <= set("0123456789abcdef")
            and execution["status"] == "terminal"
            and all(type(execution[name]) is int and execution[name] == 0 for name in (
                "model_calls", "exit_code", "remaining_job_processes"))
            and 0 < execution["elapsed_ns"] <= execution["hard_wall_seconds"] * 10**9 < 3600 * 10**9
            and execution["protocol_sha256"] in {digest(protocol_raw), digest(protocol_raw.replace(b"\n", b"\r\n"))}
            and execution["result_sha256"] == file_sha256 and ledger["source_revision"] == source
            and ledger["evidence"] == simulation and ledger["execution_receipt"] == receipt,
            "shared-family execution receipt differs from the protocol or result")
    if simulation == GUARDED_FAMILY:
        design = protocol["design"]
        outcomes = {row["scenario"]["id"]: row for row in result["outcomes"]}
        null, repeated, short = (outcomes[key] for key in ("clustered-joint-null", "repeated-histories", "only-1024-offers-per-arm"))
        expected = dict(synthetic_only=True, model_calls=0, elapsed_ns=execution["elapsed_ns"],
                        bootstrap_draws=design["bootstrap_draws"], campaigns_per_scenario=design["trials"],
                        planned_blocks=design["planned_blocks"], offers_per_arm=design["planned_blocks"] * design["block_size"],
                        joint_null_decisions=null["rates"]["any_claim"]["events"],
                        joint_null_full_coverage=null["rates"]["full_interval_coverage"]["events"],
                        repeated_history_independent_blocks=repeated["observed_connected_block_range"][1],
                        repeated_history_decisions=repeated["rates"]["any_claim"]["events"], short_history_missing_pairs=short["missing_pairs"])
        require(all(ledger.get(key) == value for key, value in expected.items()), "guarded-v3 shared-family ledger differs from the result")


def verify(root, project, expected=None, versionqa_data=None):
    path = root / "manifest.json"
    manifest = read(path)
    require(type(manifest["schema"]) is int and 1 <= manifest["schema"] <= 9 and
            (not expected or expected == file_hash(path)), "final release outer manifest differs")
    files = manifest["files"]
    members = release_members(manifest["schema"])
    require(files.keys() == members and {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
            == members | {"manifest.json"}, "unexpected public release members")
    for name, pin in files.items():
        member = root / name
        require(not member.is_symlink() and member.resolve().is_relative_to(root.resolve()) and
                pin == {"sha256": file_hash(member), "bytes": member.stat().st_size}, f"changed release file: {name}")
    observations = read(root / "development/observations.json")
    require(observations["execution_sha256"] == file_hash(root / "execution-plan.json"), "reuse execution differs from its source manifest")
    verify_development(root / "development", files["development/manifest.json"]["sha256"])
    packing = read(root / "packing-observations.json")
    require(packing["purpose"] == "development_only" and packing["execution_sha256"] == file_hash(root / "packing-execution-plan.json")
            and [arm["arm"] for arm in packing["arms"]] == ["rank-only-v1", "legacy", "source-balanced-v1"]
            and packing["offline_gold_diagnostic"]["published"] is False, "packing execution or private diagnostic scope differs")
    for arm in packing["arms"]:
        rows = arm["offers"]
        require(len(rows) == arm["metrics"]["offered"] == 2 and Counter(row["answerable"] for row in rows) == {True: 1, False: 1}
                and sum(row["terminal"] != "published" and row["answerable"] for row in rows) == arm["metrics"]["false_abstention"]
                and sum(row["terminal"] == "published" and not row["answerable"] for row in rows) == arm["metrics"]["false_confident"],
                "packing outcomes contradict the paired offers")
    inventory = read(root / "inventory.json")
    beir_wall = verify_beir(read(root / BEIR_EVIDENCE)) if manifest["schema"] >= 3 else 0
    require(inventory["model_wall_ns"] == observations["model_wall_ns"] + packing["model_wall_ns"] + beir_wall
            and inventory["model_wall_ns"] <= 5400 * 10**9, "model job wall ledger differs")
    ledger = read(root / "task-ledger.json")
    require([task["number"] for task in ledger["prior_tasks"]] == list(range(1, 27)), "historical task crosswalk is incomplete")
    if manifest["schema"] >= 2:
        protocol = read(project / "configs" / SIMULATION)
        summary = read(root / SIMULATION)
        design = protocol["design"]
        require(summary["schema"] == 2 and summary["protocol_sha256"] == digest(encode(protocol))
                and summary["scope"] == "synthetic planning only" and summary["design"] == design
                and [row["scenario"] for row in summary["outcomes"]] == protocol["scenarios"], "simulation protocol or scope differs")
        trials = design["trials"]
        offers = trials * design["family_size"] * design["planned_blocks"] * design["block_size"]
        for row in summary["outcomes"]:
            require(row["prescheduled_pairs"] == offers and type(row["missing_pairs"]) is int and 0 <= row["missing_pairs"] <= offers
                    and row["rates"].keys() == set(SCENARIO_RATES)
                    and all(type(rate["events"]) is int and 0 <= rate["events"] <= trials and rate == monte_carlo(rate["events"], trials)
                            for rate in row["rates"].values())
                    and max(row["rates"]["any_gain"]["events"], row["rates"]["any_efficiency"]["events"])
                    <= row["rates"]["any_claim"]["events"] <= row["rates"]["any_gain"]["events"] + row["rates"]["any_efficiency"]["events"],
                    "simulation counts or Monte Carlo uncertainty contradict the frozen plan")
    if manifest["schema"] >= 4:
        verify_shared_execution(root, project, SHARED_SIMULATION, SHARED_EXECUTION,
                                ledger["followup_verification"]["shared_restart_planning"], files[SHARED_SIMULATION]["sha256"])
    if manifest["schema"] >= 5:
        verify_asset_bill(read(root / ASSET_BILL), root)
    if manifest["schema"] >= 6:
        verify_operating_exhibits(root, project)
    if manifest["schema"] >= 7:
        protocol = read(project / "configs" / PRIMARY_SMOKE)
        result = prospective_protocol(protocol)
        require((root / PRIMARY_SMOKE).read_bytes() == encode(result),
                "guarded-v3 implementation check differs from the frozen simulation")
        execution = ledger["followup_verification"]["guarded_primary_smoke"]
        revision = execution["source_revision"]
        require(type(revision) is str and len(revision) == 40 and set(revision) <= set("0123456789abcdef")
                and type(execution["elapsed_ns"]) is int and 0 < execution["elapsed_ns"] < 3600 * 10**9
                and type(execution["model_calls"]) is int and execution["model_calls"] == 0
                and execution["evidence"] == PRIMARY_SMOKE and execution["sha256"] == files[PRIMARY_SMOKE]["sha256"]
                and execution["synthetic_campaigns_per_scenario"] == protocol["design"]["trials"]
                and all(row["prescheduled_pairs"] == execution["planned_pairs_per_scenario"] for row in result["outcomes"]),
                "guarded-v3 implementation check receipt differs from the verified simulation")
    if manifest["schema"] >= 8:
        acquisition = read(project / "benchmark-readiness/20261204-acquisition/inventory.json")
        verify_versionqa(read(root / VERSIONQA_AUTHORITY), acquisition["original_documents"],
                         inventory["external_preflight"], versionqa_data)
    else:
        require(versionqa_data is None, "the historical release has no VersionQA authority exhibit")
    if manifest["schema"] >= 9:
        verify_shared_execution(root, project, GUARDED_FAMILY, GUARDED_EXECUTION,
                                ledger["followup_verification"]["guarded_v3_shared_restart"], files[GUARDED_FAMILY]["sha256"])
    require(manuscript(root, project) == ((root / "manuscript.csv").read_bytes(), (root / "manuscript.md").read_bytes()),
            "manuscript exhibits do not regenerate")
    return dict(status="PASS", byte_integrity="PASS", requirements="verified compact only", files=len(files),
                outer_digest="PASS" if expected else "UNVERIFIABLE", private_raw_replay="UNVERIFIABLE",
                independent_human_truth="UNVERIFIABLE", confirmatory_inference="NOT RUN")


def verify_private_replay(release, archive, development, expected_archive=None):
    inventory = read(release / "inventory.json")["private_archive"]
    with TemporaryDirectory(prefix="prima-private-replay-") as scratch:
        raw, count = import_archive(archive, expected_archive or inventory["sha256"], Path(scratch), 512 * 1024**2)
        require(count == inventory["members"], "private archive member count differs from the release")
        reuse = project_development(raw / "reuse", development, release / "execution-plan.json")
        packing = project_packing(raw / "packing", release / "packing-execution-plan.json")
        require(reuse == read(release / "development/observations.json")
                and packing == read(release / "packing-observations.json"), "private replay differs from the published observations")
    return dict(requirements="verified compact and scoped private replay", private_raw_replay="PASS", verified_private_members=count,
                private_replay_scope=["strict retry development", "MuSiQue packing development"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--seal", action="store_true")
    parser.add_argument("--restricted-archive", type=Path)
    parser.add_argument("--restricted-archive-sha256")
    parser.add_argument("--development", type=Path)
    parser.add_argument("--versionqa-data", type=Path, help="rebuild the VersionQA authority exhibit from both pinned local releases")
    parser.add_argument("--receipt", type=Path, help="retain the verified result at a new path")
    args = parser.parse_args()
    if args.restricted_archive:
        if args.seal or not args.expected_sha256 or not args.development:
            parser.error("private replay requires the trusted release digest, archive and authorized development kit")
    elif args.restricted_archive_sha256 or args.development:
        parser.error("private replay inputs require --restricted-archive")
    if args.receipt and args.receipt.exists():
        parser.error("release verification receipt already exists")
    root = args.release
    project = Path(__file__).resolve().parents[1]
    if args.seal:
        csv, report = manuscript(root, project)
        (root / "manuscript.csv").write_bytes(csv)
        (root / "manuscript.md").write_bytes(report)
        version = 1
        for schema, filename in enumerate((SIMULATION, BEIR_EVIDENCE, SHARED_SIMULATION, ASSET_BILL, OPERATING_DATA,
                                           PRIMARY_SMOKE, VERSIONQA_AUTHORITY, GUARDED_FAMILY), 2):
            if (root / filename).is_file():
                version = schema
        members = release_members(version)
        files = {name: {"sha256": file_hash(root / name), "bytes": (root / name).stat().st_size} for name in members}
        (root / "manifest.json").write_bytes(encode(dict(schema=version, files=files)))
    result = verify(root, project, args.expected_sha256, args.versionqa_data)
    if args.restricted_archive:
        result.update(verify_private_replay(root, args.restricted_archive, args.development, args.restricted_archive_sha256))
    if args.versionqa_data:
        result["versionqa_originals"] = {
            domain: row["coordinates"] for domain, row in read(root / VERSIONQA_AUTHORITY)["domains"].items()
        }
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        durable_json(args.receipt, result | {"release_sha256": file_hash(root / "manifest.json")})
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
