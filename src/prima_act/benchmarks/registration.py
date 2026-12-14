"""Disjoint paid-model calibration, development power and study freeze."""
from math import isfinite
from pathlib import Path
import stat

from ..wire import digest, encode, read_json, require
from .components import judged_metrics
from .data import file_hash, write_json
from .pilot import SEEDS, select_units
from .pilot_audit import audit_pilot
from .research_reservations import WIKI_PANEL, freeze_exclusions
from .retrieval import rerank
from .statistics import PRIMARY_DECISION_RULES, binomial_upper, power


CALIBRATION_GROUPS = 512
CALIBRATION_TARGET = 0.01
CALIBRATION_POLICY = "BOOST family 0, threshold 0.30"
WIKI_OPERATIONS = {"freeze", "calibrate", "primary", "secondary"}


def wiki_exposure_commitment(binding):
    row = binding["panels"][WIKI_PANEL]
    return dict(registry_sha256=binding["registry_sha256"], journal_sha256=binding["journal_sha256"],
                source_sha256=row["source_sha256"], frame_sha256=row["frame_sha256"])


def verify_wiki_schedule(prepared, binding, rosters):
    """Match the planned public offers against the authenticated native family frame."""
    panel = binding["panels"][WIKI_PANEL]
    census = read_json((prepared / "census.json").read_bytes())
    require(census["raw_sha256"] == panel["source_sha256"], "prepared WikiFactDiff release differs from the registry")
    locked = panel["locked_groups"]
    split_groups = {}
    for split, count, seed in rosters:
        require(split in {"calibration", "final"} and type(count) is int and count > 0 and type(seed) is int,
                "invalid protected WikiFactDiff schedule dimensions")
        name = f"{split}.public.json"
        raw = (prepared / name).read_bytes()
        require(digest(raw) == census["hashes"][name], f"prepared WikiFactDiff public split changed: {split}")
        public = read_json(raw)
        require(len({unit["id"] for unit in public["units"]}) == len(public["units"]),
                "duplicate WikiFactDiff public lineage")
        units = select_units(public, count, seed=seed)
        require(len(units) == count and all(unit["id"] in locked for unit in units),
                f"WikiFactDiff {split} schedule includes unapproved or exposed identities")
        families = {locked[unit["id"]] for unit in units}
        require(len(families) == count, f"WikiFactDiff {split} schedule repeats a connected family")
        split_groups.setdefault(split, set()).update(families)
    require(not split_groups.get("calibration", set()) & split_groups.get("final", set()),
            "WikiFactDiff calibration and final schedules share a connected family")


def calibration_inputs(root, count, *, diagnostic=False, public_name="calibration.public.json"):
    require(type(count) is int and 0 < count <= CALIBRATION_GROUPS, "invalid calibration group count")
    public, corpus = ((Path(root) / name).read_bytes() for name in (public_name, "corpus.public.json"))
    units = select_units(read_json(public), count, seed=17 if diagnostic else 29)
    require(len(units) == count, "insufficient disjoint calibration groups")
    records = sorted(read_json(corpus), key=lambda row: row["source_id"])
    identities = {record["source_id"] for record in records}
    require(len(records) >= 100 and len(identities) == len(records) and len({unit["id"] for unit in units}) == count
            and all(unit["id"] in identities for unit in units), "invalid calibration corpus or cohort identities")
    return public, corpus, units, records


def calibration_pool(records, dense):
    require(len(dense) == 100
            and all(len(row) == 2 and type(row[0]) is int and 0 <= row[0] < len(records)
                    and type(row[1]) in (int, float) and isfinite(row[1]) for row in dense),
            "calibration requires 100 real ranked candidates")
    keys = [(-score, index) for index, score in dense]
    require(len({index for index, _ in dense}) == 100 and keys == sorted(keys),
            "calibration dense candidates or tie order changed")
    return [records[index] for index, _ in dense]


def calibration_observation(unit, pool, dense, logits):
    require(len(logits) == 100 and all(type(value) in (int, float) and isfinite(value) for value in logits),
            "calibration requires 100 finite logits")
    docs = [record["source_id"] for record in pool]
    scores = [score for _, score in dense]
    policies = {policy: rerank(scores, docs, policy, 100, lambda batch: [logits[i] for i in batch])
                for policy in ("prefix", "full100")}
    truth = {unit["id"]: 1}
    prefix, full = (judged_metrics(policies[key]["ranking"], truth) for key in ("prefix", "full100"))
    harmed = any(prefix[metric] < full[metric] for metric in ("recall", "ndcg"))
    return dict(id=unit["id"], group=unit["group"], harmed=harmed, prefix=prefix, full=full,
                raw_logits=logits, dense=dense, pool=docs, paid_prefix=policies["prefix"]["pairs"])


def calibration_decision(observations, *, diagnostic=False):
    groups = len(observations)
    require(len({row["group"] for row in observations}) == len({row["id"] for row in observations}) == groups,
            "duplicate calibration group or identity")
    harms = sum(row["harmed"] for row in observations)
    upper = binomial_upper(harms, groups)
    return dict(status="calibrated", groups=groups, harms=harms, upper95=upper, target=CALIBRATION_TARGET,
                gate_passed=not diagnostic and groups == CALIBRATION_GROUPS and upper <= CALIBRATION_TARGET,
                fallback="full100", policy=CALIBRATION_POLICY)


def audit_calibration(receipt, inputs, *, count=None, diagnostic=False):
    count = receipt["groups"] if count is None else count
    require(receipt.get("purpose") == ("development_only" if diagnostic else None),
            "calibration receipt has a different eligibility scope")
    public, corpus, units, records = calibration_inputs(inputs, count, diagnostic=diagnostic)
    require(receipt["calibration_sha256"] == digest(public) and receipt["corpus_sha256"] == digest(corpus)
            and len(receipt["rows"]) == count, "calibration receipt differs from its frozen inputs or cohort size")
    observations = []
    for unit, row in zip(units, receipt["rows"], strict=True):
        pool = calibration_pool(records, row["dense"])
        replayed = calibration_observation(unit, pool, row["dense"], row["raw_logits"])
        require(encode(replayed) == encode(row), f"calibration observation differs from replay: {unit['id']}")
        observations.append(replayed)
    decision = calibration_decision(observations, diagnostic=diagnostic)
    # Old receipts recorded the bound alone. Reproduce it but never grant eligibility from it.
    version = receipt.get("gate_schema", 1)
    expected = decision if version == 2 else dict(decision, gate_passed=decision["upper95"] <= CALIBRATION_TARGET)
    require(type(version) is int and version in (1, 2) and
            encode(expected) == encode({key: receipt[key] for key in decision}), "calibration gate differs from replay")
    return dict(decision, full_cohort=not diagnostic and count == CALIBRATION_GROUPS,
                evidence="replayed retained dense scores and reranker logits")


def calibration_report(root, *, diagnostic=False):
    plan = read_json((root / "plan.json").read_bytes())
    receipt_path = root / "receipt.json"
    receipt = read_json(receipt_path.read_bytes()) if receipt_path.is_file() else None
    count = len(plan["offers"])
    public, corpus, units, records = calibration_inputs(root / "inputs", count, diagnostic=diagnostic)
    require(plan.get("purpose") == ("development_only" if diagnostic else None)
            and plan["policy"] == CALIBRATION_POLICY
            and plan["data"] == {"calibration.public.json": digest(public), "corpus.public.json": digest(corpus)}
            and plan["offers"] == [dict(id=unit["id"], group=unit["group"]) for unit in units],
            "calibration plan differs from its frozen inputs")
    rows = []
    for i, path in enumerate(sorted((root / "observations").glob("*.json")), 1):
        require(i <= count and path.name == f"{i:04d}.json", "calibration observation ledger differs from plan")
        row = read_json(path.read_bytes())
        pool = calibration_pool(records, row["dense"])
        require(encode(row) == encode(calibration_observation(units[i - 1], pool, row["dense"], row["raw_logits"])),
                f"calibration terminal differs from replay: {path.name}")
        rows.append(row)
    harms = sum(row["harmed"] for row in rows)
    result = dict(planned=count, observed=len(rows), status="incomplete", observed_harms=harms,
                  harm_count_lower=harms, harm_count_upper=harms + count - len(rows))
    if receipt is not None:
        require(len(rows) == count and receipt["rows"] == rows and receipt["model"] == plan["model"]
                and receipt.get("wiki_exposure") == plan.get("wiki_exposure"),
                "calibration receipt differs from its observation ledger, model or exposure commitment")
        result.update(audit_calibration(receipt, root / "inputs", count=count, diagnostic=diagnostic), status="complete/audited")
    return result


def calibration(prepared, out, worker, *, count=CALIBRATION_GROUPS, wiki_exposure=None, diagnostic=False):
    from .cells import seal

    prepared, out = Path(prepared), Path(out)
    require(not diagnostic or wiki_exposure is None, "development calibration cannot use protected exposure approval")
    public_name = "development.public.json" if diagnostic else "calibration.public.json"
    public, corpus, units, records = calibration_inputs(prepared, count, diagnostic=diagnostic, public_name=public_name)
    pins = {"calibration.public.json": digest(public), "corpus.public.json": digest(corpus)}
    census = read_json((prepared / "census.json").read_bytes())
    require(census["hashes"][public_name] == pins["calibration.public.json"]
            and census["hashes"]["corpus.public.json"] == pins["corpus.public.json"], "calibration data differs from census")
    archived = out / "inputs"
    archived.mkdir(parents=True)
    (archived / "calibration.public.json").write_bytes(public)
    (archived / "corpus.public.json").write_bytes(corpus)
    terminals = out / "observations"
    terminals.mkdir()
    scope = {} if wiki_exposure is None else {"wiki_exposure": wiki_exposure}
    if diagnostic:
        scope["purpose"] = "development_only"
    write_json(out / "plan.json", dict(data=pins, model=worker.provenance, policy=CALIBRATION_POLICY,
                                      offers=[dict(id=unit["id"], group=unit["group"]) for unit in units], **scope))
    if diagnostic:
        worker.prepare(records)
    observations = []
    for i, unit in enumerate(units, 1):
        print(f"Progress {i}/{count} {unit['id']}", flush=True)
        question = unit["question"]
        dense = worker.rank(question, records, 100)
        pool = calibration_pool(records, dense)
        logits = worker.rerank(question, [record["text"] for record in pool])
        row = calibration_observation(unit, pool, dense, logits)
        seal(terminals, f"{i:04d}.json", row)
        observations.append(row)
    receipt = dict(calibration_decision(observations, diagnostic=diagnostic), gate_schema=2,
                   model=worker.provenance, calibration_sha256=pins["calibration.public.json"],
                   corpus_sha256=pins["corpus.public.json"], rows=observations, **scope)
    audit_calibration(receipt, archived, count=count, diagnostic=diagnostic)
    seal(out, "receipt.json", receipt)
    return receipt


def freeze(prepared, pilot_root, calibration_path, output, *, study, approved_by, code_revision, count=1024,
           design_effect=1.0, estimation_only=False, race_gate=None, alternate_models=None,
           natural_public=None, natural_truth=None, natural_review_sha256=None, reservation_data=None, development_reservations=None,
           reservation_lock_identities=None, transfer_development=None, decision_support=None):
    prepared, pilot_root, output = Path(prepared), Path(pilot_root), Path(output)
    require(study.strip() and approved_by.strip() and len(code_revision) == 40, "study, signoff and code revision are required")
    natural_inputs = (natural_public, natural_truth, natural_review_sha256)
    require(not any(natural_inputs) or all(natural_inputs), "B12 freeze needs the public inputs, independent truth and trusted review import")
    if natural_public:
        from .natural_review import replay_settings_sha256, verify_study_natural

        natural_review = verify_study_natural(Path(natural_public), Path(natural_truth), natural_review_sha256,
                                             "estimation" if estimation_only else "confirmation")
    block_size = 8
    if decision_support is not None:
        planned_blocks = (count + block_size - 1) // block_size
        require(not estimation_only and decision_support["decision_rule"] in PRIMARY_DECISION_RULES
                and 3 <= decision_support["minimum_independent_blocks"] <= planned_blocks <= decision_support["available_independent_blocks"],
                "frozen block count is outside the independently justified range")
    reservation_inputs = (reservation_data, development_reservations, reservation_lock_identities)
    require(not any(reservation_inputs) or all(reservation_inputs), "transfer reservations need data, manifest and locked identities")
    if development_reservations:
        require(transfer_development is None, "use the authenticated exposure registry for new protected transfers")
        manifest, locks = (read_json(Path(path).read_bytes()) for path in (development_reservations, reservation_lock_identities))
        transfer_development = freeze_exclusions(Path(reservation_data), manifest, locks)
    require(race_gate is not None, "a verified B03 result is required before freeze")
    races = read_json(Path(race_gate).read_bytes())
    require(races["matrix_conditions"] == 270 and races["stress"]["offered"] >= 2000 and races["witnesses"]["strict_recovered"],
            "B03 assurance gate failed or incomplete")
    draft = read_json((pilot_root / "pilot.json").read_bytes())
    calibration_receipt = read_json(Path(calibration_path).read_bytes())
    require(calibration_receipt["model"] == draft["model"], "pilot and calibration models differ")
    if transfer_development and WIKI_PANEL in transfer_development["panels"]:
        require(calibration_receipt.get("wiki_exposure") == wiki_exposure_commitment(transfer_development),
                "calibration exposure commitment differs from the frozen WikiFactDiff study")
    pilot_audit = audit_pilot(prepared, pilot_root, require_full=True)
    calibration_audit = audit_calibration(calibration_receipt, prepared, count=CALIBRATION_GROUPS)
    census = read_json((prepared / "census.json").read_bytes())
    files = ("corpus.public.json", "final.public.json", "final.truth.json", "development.public.json",
             "development.truth.json", "calibration.public.json", "exposure.json")
    data = {name: file_hash(prepared / name) for name in files}
    require(all(data[name] == census["hashes"][name] for name in files)
            and all(data[name] == sha for name, sha in draft["data"].items()), "frozen inputs differ from pilot or census")
    require(count <= census["counts"]["final"] and count >= 128, "requested final size is out of range")
    calculation = power(pilot_audit["discordance"], count, design_effect=design_effect)
    exposure = read_json((prepared / "exposure.json").read_bytes())
    unknown = sorted({cohort for row in exposure.values() for cohort in row["unknown"]})
    reason = calculation.get("reason", "insufficient projected power or unknown exposure")
    require(estimation_only or (calculation["powered"] and not unknown),
            f"{reason}; register an estimation-only study or resolve the receipt")
    registration = dict(schema=1, status="frozen", study=study, approved_by=approved_by, code_revision=code_revision,
                        data=data, environment=dict(census_sha256=file_hash(prepared / "census.json"),
                        pilot_sha256=file_hash(pilot_root / "pilot.json"), calibration_sha256=file_hash(calibration_path),
                        race_sha256=file_hash(race_gate)), power=calculation, unknown_overlap=unknown,
                        inference="estimation_only" if estimation_only else "superiority_then_efficiency_then_transfer",
                        model=draft["model"], caps=draft["caps"], seeds=SEEDS, reference_rate=draft["service_rate"],
                        primary=dict(contrast=["C", "B"], count=count, block_size=block_size, fixed=draft["selected_fixed"],
                                     deadline_ns=draft["primary_deadline_ns"], rate=draft["primary_rate"],
                                     mixture={"stable": 0.25, "irrelevant": 0.25, "prearrival": 0.25, "in_flight": 0.25},
                                     point_gain=0.03, bootstrap_draws=10_000, bootstrap_seed=20261201,
                                     efficiency=dict(measure="reader_cuda_stream_ns", yield_margin=-0.01, ratio_ceiling=0.85)),
                        secondary=dict(count=min(128, count),
                                       alternate_manifest_sha256=file_hash(alternate_models) if alternate_models else None),
                        calibration=dict(gate_passed=calibration_audit["gate_passed"],
                                         upper95=calibration_audit["upper95"], deployment_fallback=calibration_audit["fallback"]),
                        policies=dict(normalization="NFKC, casefold, collapse spaces", score="exact full support alternatives",
                                      release="post-encoding strict with original deadline and cumulative caps", receiver="local bytes"),
                        expected=dict(primary_demands=count * len(SEEDS) * (4 if draft["selected_fixed"] == "full100" else 5),
                                      primary_repeats=list(SEEDS)))
    if decision_support is not None:
        registration["primary"]["decision_support"] = decision_support
    if transfer_development is not None:
        registration["transfer_development"] = transfer_development
    if natural_public:
        from .natural import natural_grid
        public, truth = Path(natural_public).read_bytes(), Path(natural_truth).read_bytes()
        registration["natural"] = dict(public_sha256=digest(public), truth_sha256=digest(truth))
        registration["natural_review_sha256"] = natural_review_sha256
        grid, _ = natural_grid(read_json(public), read_json(truth), registration, registration["natural"]["public_sha256"])
        require(registration["natural"] == {"public_sha256": natural_review["files"]["development-public.json"],
                                            "truth_sha256": natural_review["files"]["development-truth.json"]}
                and natural_review["planned_cells"] == len(grid)
                and replay_settings_sha256(registration) == natural_review["replay_settings_sha256"],
                "B12 frozen settings or inputs differ from the authorized reviews")
    output.parent.mkdir(parents=True, exist_ok=True)
    write_json(output, registration)
    output.chmod(stat.S_IREAD)
    return dict(path=str(output), study=study, sha256=digest(encode(registration)), power=calculation)
