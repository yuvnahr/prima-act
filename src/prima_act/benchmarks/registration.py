"""Disjoint paid-model calibration, development power and study freeze."""
from collections import defaultdict
from pathlib import Path
import stat

from ..wire import digest, encode, read_json, require
from .components import judged_metrics
from .data import file_hash, write_json
from .pilot import SEEDS, select_units
from .retrieval import rerank
from .statistics import binomial_upper, power


def calibration(prepared, out, worker, *, count=512):
    prepared, out = Path(prepared), Path(out)
    out.mkdir(parents=True)
    population = prepared / "calibration.public.json"
    corpus = prepared / "corpus.public.json"
    census = read_json((prepared / "census.json").read_bytes())
    require(all(file_hash(file) == census["hashes"][file.name] for file in (population, corpus)),
            "calibration data differs from census")
    units = select_units(read_json(population.read_bytes()), count, seed=29)
    require(len(units) == count, "insufficient disjoint calibration groups")
    records = sorted(read_json(corpus.read_bytes()), key=lambda row: row["source_id"])
    observations = []
    for unit in units:
        question = unit["question"]
        dense = worker.rank(question, records, 100)
        pool = [records[i] for i, _ in dense]
        scores = [v for _, v in dense]
        docs = [doc["source_id"] for doc in pool]
        logits = worker.rerank(question, [doc["text"] for doc in pool])
        policies = {policy: rerank(scores, docs, policy, 100, lambda batch: [logits[i] for i in batch])
                    for policy in ("prefix", "full100")}
        truth = {unit["id"]: 1}
        prefix, full = (judged_metrics(policies[key]["ranking"], truth) for key in ("prefix", "full100"))
        harmed = any(prefix[metric] < full[metric] for metric in ("recall", "ndcg"))
        observations.append(dict(id=unit["id"], group=unit["group"], harmed=harmed, prefix=prefix, full=full,
                                 raw_logits=logits, dense=dense, pool=docs, paid_prefix=policies["prefix"]["pairs"]))
    harms = sum(row["harmed"] for row in observations)
    upper = binomial_upper(harms, count)
    receipt = dict(status="calibrated", groups=count, harms=harms, upper95=upper, target=0.01, gate_passed=upper <= 0.01,
                   fallback="full100", model=worker.provenance, calibration_sha256=file_hash(population),
                   corpus_sha256=file_hash(corpus), policy="BOOST family 0, threshold 0.30", rows=observations)
    write_json(out / "receipt.json", receipt)
    return receipt


def development_discordance(pilot_root, fixed):
    differences = defaultdict(list)
    for seed in SEEDS:
        arms = [read_json((pilot_root / f"{policy}-warm-{seed}.json").read_bytes())["score"]["rows"]
                for policy in (fixed, "prefix")]
        paired = [{row["id"]: row["success"] for row in rows} for rows in arms]
        require(paired[0].keys() == paired[1].keys(), "development pilot arms do not reconcile")
        for key in paired[0]:
            differences[key].append(paired[0][key] != paired[1][key])
    require(differences, "pilot lacks matched development observations")
    return sum(sum(values) / len(values) for values in differences.values()) / len(differences)


def freeze(prepared, pilot_root, calibration_path, output, *, study, approved_by, code_revision, count=1024,
           design_effect=1.0, estimation_only=False, race_gate=None):
    prepared, pilot_root, output = Path(prepared), Path(pilot_root), Path(output)
    require(study.strip() and approved_by.strip() and len(code_revision) == 40, "study, signoff and code revision are required")
    require(race_gate is not None, "a verified B03 result is required before freeze")
    races = read_json(Path(race_gate).read_bytes())
    require(races["matrix_conditions"] == 270 and races["stress"]["offered"] >= 2000 and races["witnesses"]["strict_recovered"],
            "B03 assurance gate failed or incomplete")
    draft = read_json((pilot_root / "pilot.json").read_bytes())
    calibration_receipt = read_json(Path(calibration_path).read_bytes())
    require(draft["status"] == "development_draft" and draft["distinct_units"] == 128
            and calibration_receipt["status"] == "calibrated" and calibration_receipt["groups"] == 512
            and calibration_receipt["model"] == draft["model"]
            and calibration_receipt["calibration_sha256"] == file_hash(prepared / "calibration.public.json")
            and calibration_receipt["corpus_sha256"] == file_hash(prepared / "corpus.public.json"), "pilot/calibration gate failed")
    census = read_json((prepared / "census.json").read_bytes())
    files = ("corpus.public.json", "final.public.json", "final.truth.json", "development.public.json",
             "development.truth.json", "calibration.public.json", "exposure.json")
    data = {name: file_hash(prepared / name) for name in files}
    require(all(data[name] == census["hashes"][name] for name in files)
            and all(data[name] == sha for name, sha in draft["data"].items()), "frozen inputs differ from pilot or census")
    require(count <= census["counts"]["final"] and count >= 128, "requested final size is out of range")
    q = development_discordance(pilot_root, draft["selected_fixed"])
    calculation = power(q, count, design_effect=design_effect)
    exposure = read_json((prepared / "exposure.json").read_bytes())
    unknown = sorted({cohort for row in exposure.values() for cohort in row["unknown"]})
    require(estimation_only or (calculation["powered"] and not unknown),
            "insufficient projected power or unknown exposure; register an estimation-only study or resolve the receipt")
    registration = dict(schema=1, status="frozen", study=study, approved_by=approved_by, code_revision=code_revision,
                        data=data, environment=dict(census_sha256=file_hash(prepared / "census.json"),
                        pilot_sha256=file_hash(pilot_root / "pilot.json"), calibration_sha256=file_hash(calibration_path),
                        race_sha256=file_hash(race_gate)), power=calculation, unknown_overlap=unknown,
                        inference="estimation_only" if estimation_only else "superiority_then_efficiency_then_transfer",
                        model=draft["model"], caps=draft["caps"], seeds=SEEDS, reference_rate=draft["service_rate"],
                        primary=dict(contrast=["C", "B"], count=count, block_size=8, fixed=draft["selected_fixed"],
                                     deadline_ns=draft["primary_deadline_ns"], rate=draft["primary_rate"],
                                     mixture={"stable": 0.25, "irrelevant": 0.25, "prearrival": 0.25, "in_flight": 0.25},
                                     point_gain=0.03, bootstrap_draws=10_000, bootstrap_seed=20261201),
                        secondary=dict(count=min(128, count)),
                        calibration=dict(gate_passed=calibration_receipt["gate_passed"],
                                         upper95=calibration_receipt["upper95"], deployment_fallback="full100"),
                        policies=dict(normalization="NFKC, casefold, collapse spaces", score="exact full support alternatives",
                                      release="post-encoding strict with original deadline and cumulative caps", receiver="local bytes"),
                        expected=dict(primary_demands=count * len(SEEDS) * (4 if draft["selected_fixed"] == "full100" else 5),
                                      primary_repeats=list(SEEDS)))
    output.parent.mkdir(parents=True, exist_ok=True)
    write_json(output, registration)
    output.chmod(stat.S_IREAD)
    return dict(path=str(output), study=study, sha256=digest(encode(registration)), power=calculation)
