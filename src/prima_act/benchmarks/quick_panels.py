"""Open pinned development panels and use the shipped component scorers."""
import argparse
from collections import defaultdict
from pathlib import Path
from time import perf_counter_ns
from zipfile import ZipFile

from ..wire import digest, encode, read_json, require
from .beir_index import install_index
from .components import beir_corpus, beir_judgments, hotpot_panel, retrieval_panel
from .data import file_hash, normalize, source, write_json
from .datasets import checksum, sources
from .musique import musique_panel, retained_train
from .natural import attribution_pin, natural_grid, natural_label
from .natural_review import replay_settings_sha256, verify_natural_inputs
from .pilot import SEEDS
from .quick_plan import SEED
from .quick_work import PURPOSE, execute_grid, prepare_development, prepare_expanded
from .replay import NS
from .report import read
from .research_reservations import (MUSIQUE_PANEL, PANEL_SOURCES, campaign_exclusions, record_development_use,
                                    record_training_use, require_development_approval, verify_panel)
from .transfer import history_inputs, history_panel, versionqa_panel


BEIR_SPOT = dict(id="nfcorpus-disjoint-spot-v1", corpus="nfcorpus", groups=2, skip=26, live_stride=2,
                 cap_seconds=480, roster_sha256="71ab33cb687a5423fb0e11af2ec24caae1e8132da2e18eaccbcf4ddfe85ec7c1",
                 model_check_sha256="d1a58e323a8a7b13ef1dbd230562c81d4e60099966febb34aed309013e2eb91c",
                 pilot_sha256="7c923ea957a3db646df62699984e62e4c0759f5b851bbd58e833aa3432b21773")
BEIR_SPOTS = {
    "nfcorpus": BEIR_SPOT,
    "scifact": BEIR_SPOT | dict(id="scifact-disjoint-spot-v1", corpus="scifact", cap_seconds=240,
                               qualification_cap_seconds=480,
                               roster_sha256="cd1dd43b67103ae92c7b63aa31c2594d235a4fba11f2238383573d2de188dbcb"),
    "fiqa": BEIR_SPOT | dict(id="fiqa-disjoint-spot-v1", corpus="fiqa", cap_seconds=300,
                            roster_sha256="c61d4fba2151eabdff46a530a09fb1c88737479ce70702ad3ec923b87a861d34"),
}
BEIR_SWEEP_OFFERS = {
    name: dict(projected=18, timed=9, roster_sha256=pin) for name, pin in (
        ("scifact", "42927582804720856fa6305e8c477b251c4482288ca9e5713e711dc16f4fb50f"),
        ("nfcorpus", "7e806c5f91573804c1b8e73ccd5ba54cdb33b0c3e05cafaeaf9d9b0f14b12132"),
        ("fiqa", "5b07210deacfcff9b6e00932e25f0171431dff9751d76130d8a1964eb58688eb"),
    )
}
BEIR_SWEEP_CAPS = {
    "original-wall-v2": dict.fromkeys(BEIR_SWEEP_OFFERS, 800),
    "longer-wall-v3": {"scifact": 4000, "nfcorpus": 5500, "fiqa": 6500},
}


def sweep_corpora(corpora):
    require(type(corpora) is list and corpora and all(type(name) is str for name in corpora)
            and len(corpora) == len(set(corpora))
            and set(corpora) <= BEIR_SWEEP_OFFERS.keys(), "BEIR sweep requires distinct registered corpora")
    return [name for name in BEIR_SWEEP_OFFERS if name in corpora]


def historical_beir_model(model_check, worker, models):
    check = read(model_check)
    model = check.get("model") if isinstance(check, dict) else None
    require(isinstance(model, dict) and check.get("status") == "model_callbacks_verified"
            and file_hash(worker) == model.get("worker_sha256") and file_hash(models) == model.get("manifest_sha256"),
            "historical B04 model or worker differs")
    return check


def pinned(data, relative):
    path = data / relative
    _, method, expected, _ = sources()[relative]
    require(checksum(path, method) == expected, f"cached source differs from its pin: {relative}")
    return path


def ordered(ids, namespace):
    return sorted(ids, key=lambda id: (digest(encode([SEED, namespace, id])), id))


def panel_selection(state, name, raw, count, *, record=True):
    require(state["panels"], f"{name} needs a reserved development panel")
    manifest = read(Path(state["panels"]))
    require(manifest["kind"] == "prima-act-development-reservations" and manifest["seed"] == SEED,
            "wrong development reservation manifest or seed")
    panel = manifest["panels"][name]
    require(panel["source_sha256"] == file_hash(raw), f"{name} source differs from the reservation")
    approval_sha256 = state.get("development_approval_sha256")
    approval = require_development_approval(state.get("development_approval"), approval_sha256, manifest)
    _, frame = verify_panel(Path(state["data"]), name, panel, allow_oversized=approval["allow_oversized"])
    require(approval["frames"].get(name) == frame, f"{name} approved identity universe differs")
    groups = panel["groups"]
    require(type(count) is int and count > 0, "development sample requires positive group count")
    selected = {id: {"group": group} for group in ordered(groups, name)[:count] for id in groups[group]}
    lock_pin = approval.get("protected_registry_sha256") or approval.get("protected_locks_sha256")
    registration_path = state.get("protected_registration")
    if state["locked_public_campaign"] or lock_pin or registration_path:
        registration_raw = (Path(registration_path) if registration_path else Path(state["data"]) / "registration.json").read_bytes()
        registration = read_json(registration_raw)
        binding = registration.get("transfer_development", {})
        legacy = (binding.get("schema") == 2 and binding.get("reservations_sha256") == digest(encode(manifest))
                  and approval.get("protected_locks_sha256") == binding.get("locks_sha256"))
        current = (binding.get("schema") == 3 and state.get("shared_use_journal") is True
                   and approval.get("protected_registry_sha256") == binding.get("registry_sha256")
                   and approval.get("protected_registration_sha256") == digest(registration_raw))
        require((legacy or current) and binding.get("panels", {}).get(name, {}).get("frame_sha256") == frame
                and selected.keys() <= campaign_exclusions(registration, name, raw),
                f"{name} has no exact exclusion receipt outside the locked campaign")
    if record:
        record_development_use(state.get("development_use_journal"), approval, approval_sha256, name, frame, list(selected))
    return selected


def panel_ids(state, name, raw, count):
    return list(panel_selection(state, name, raw, count))


def version_shards(selection):
    """Keep connected families together within the per-process wall limit."""
    families = defaultdict(dict)
    for key, row in selection.items():
        families[row["group"]][key] = row
    shards = [{}]
    for family in families.values():
        if shards[-1] and len(shards[-1]) + len(family) > 200:
            shards.append({})
        shards[-1].update(family)
    return shards


def beir_development(data, name, state, count, *, defer_qrels=False, skip_groups=0):
    path = pinned(data, f"beir/{name}.zip")
    with ZipFile(path) as archive:
        def entries(filename):
            with archive.open(f"{name}/{filename}") as stream:
                yield from (read_json(line) for line in stream if line.strip())

        corpus = beir_corpus(archive, name)
        questions = {}
        for item in entries("queries.jsonl"):
            require(item["_id"] not in questions, "duplicate BEIR query identity")
            questions[item["_id"]] = item["text"]
        split = next((split for split in ("train", "dev") if f"{name}/qrels/{split}.tsv" in archive.namelist()), None)
        require(split is not None, "development BEIR requires a pinned train or dev split")
        frozen_groups = set()
        with archive.open(f"{name}/qrels/test.tsv") as stream:
            next(stream)
            for line in stream:
                id = line.split(b"\t", 1)[0].decode("utf-8")
                if id in questions:
                    frozen_groups.add(normalize(questions[id]))
        with archive.open(f"{name}/qrels/{split}.tsv") as stream:
            require(next(stream).decode("utf-8").strip().split("\t") == ["query-id", "corpus-id", "score"],
                    "unexpected BEIR qrels header")
            members = {line.split(b"\t", 1)[0].decode("utf-8") for line in stream}
    groups = defaultdict(list)
    for id in members & questions.keys():
        family = normalize(questions[id])
        if family not in frozen_groups:
            groups[family].append(id)
    require(type(count) is int and count > 0 and type(skip_groups) is int and skip_groups >= 0,
            "invalid BEIR group selection bounds")
    selected_groups = ordered(groups, name)[skip_groups:skip_groups + count]
    require(not skip_groups or len(selected_groups) == count, "incomplete disjoint BEIR group selection")
    selected = {id for group in selected_groups for id in groups[group]}
    require(selected, "ineligible BEIR development queries")
    journal = state.get("development_use_journal")
    if journal:
        record_training_use(journal, data, f"BEIR {name}", file_hash(path), selected)
    ids = {record["source_id"] for record in corpus}
    require(len(ids) == len(corpus), "duplicate BEIR corpus identities")

    def qrels():
        pinned(data, f"beir/{name}.zip")
        return beir_judgments(path, name, split, selected, ids)

    return path, split, corpus, {id: questions[id] for id in sorted(selected)}, qrels if defer_qrels else qrels()


def natural_sample_plan(args, state, design):
    directory = Path(state["data"]) / "natural"
    manifest_sha = state.get("natural_review_manifest_sha256")
    manifest = verify_natural_inputs(directory, manifest_sha)
    public, truth = (directory / f"development-{key}.json" for key in ("public", "truth"))
    public_raw = public.read_bytes()
    require(digest(public_raw) == manifest["files"][public.name], "development public source changed")
    dataset = read_json(public_raw)
    if pin := attribution_pin(dataset):
        attribution = (directory / "development-attribution.json").read_bytes()
        require(digest(attribution) == pin, "development source attribution changed")
    else:
        attribution = None
    settings = design.settings()
    settings["seeds"] = SEEDS  # Validate the full grid before selecting development pairs.
    require(replay_settings_sha256(settings) == manifest["replay_settings_sha256"], "B12 reviewed replay settings differ")
    specs, records = natural_grid(dataset, None, settings, digest(public_raw))
    for spec in specs:
        spec["worker"] = "registered"
        if "registration_sha256" in spec:
            spec["development_design_sha256"] = spec.pop("registration_sha256")
    admitted, omitted = [], []
    seconds = args.stage_seconds
    pair_costs = {}
    for mode in getattr(args, "natural_modes", None) or (args.natural_mode,):
        matching = [spec for spec in specs if spec["mode"] == mode and spec["seed"] == SEED]
        blocks = {spec["block"] for spec in matching}
        if args.source_block:
            require(args.source_block in blocks, "scheduled source block is unavailable")
            blocks = {args.source_block}
        for block in ordered(blocks, "natural")[:args.count]:
            pair = [spec for spec in matching if spec["block"] == block]
            cost = sum((max([spec["source_window_ns"], *(d["deadline"] for d in spec["demands"])]) / NS
                        + len(spec["demands"]) / design.rate * 2 + 2) * 1.20 for spec in pair)
            pair_costs[f"{mode}-{block}"] = cost
            if cost <= seconds:
                seconds -= cost
                admitted.extend(pair)
            else:
                omitted.extend(dict(key=spec["key"], mode=mode, reason="source window and model work do not fit",
                                    paired_forecast_seconds=cost) for spec in pair)
    return dict(admitted=admitted, omitted=omitted, pair_forecasts=pair_costs, manifest_sha=manifest_sha,
                public=public_raw, dataset=dataset, attribution=attribution, settings=settings, records=records,
                truth_path=truth, truth_sha256=manifest["files"][truth.name])


def run_natural(args, state, serving, design):
    plan = natural_sample_plan(args, state, design)
    args.out.mkdir()
    (args.out / "source-public.json").write_bytes(plan["public"])
    if plan["attribution"]:
        (args.out / "source-attribution.json").write_bytes(plan["attribution"])
    write_json(args.out / "coverage.json", dict(omitted=plan["omitted"], pair_forecasts=plan["pair_forecasts"],
                                                review_manifest_sha256=plan["manifest_sha"]))
    require(plan["admitted"], "neither accelerated nor natural pair fits this stage budget")
    label = None

    def labels_for(_):
        nonlocal label
        if label is None:
            raw_truth = plan["truth_path"].read_bytes()
            require(digest(raw_truth) == plan["truth_sha256"], "development review truth changed after inference")
            labels = read_json(raw_truth)
            natural_grid(plan["dataset"], labels, plan["settings"], digest(plan["public"]))
            (args.out / "source-truth.json").write_bytes(raw_truth)
            label = natural_label(labels)
        return label

    items = execute_grid(args.out, plan["admitted"], lambda spec: plan["records"][spec["block"]], labels_for, serving)
    return dict(cells=items, omitted=plan["omitted"], review_manifest_sha256=plan["manifest_sha"],
                natural_cells=sum(spec["mode"] == "natural" for spec in plan["admitted"]))


def run_panel(args, worker, serving, design):
    state = read(args.preflight)
    data = Path(state["data"])
    card = args.card
    count = args.count
    if card.startswith("B04-"):
        name = card.split("-", 1)[1]
        profile = getattr(args, "beir_timing_profile", "legacy-v1")
        spot = getattr(args, "beir_spot_check", False)
        skip_groups = BEIR_SPOTS[name]["skip"] if spot else 8 if profile == "counterbalanced-v2" else 0
        path, split, corpus, queries, qrels = beir_development(data, name, state, count, defer_qrels=True,
                                                              skip_groups=skip_groups)
        pilot = read(args.pilot) if args.pilot.is_file() else {}
        source_sha = file_hash(path)
        index = data / "beir/index" / name
        live_all = getattr(args, "beir_live_all", False)
        if live_all and state.get("expanded_public"):
            dense = install_index(index, corpus, worker, source_sha, build=True, storage_bytes=1024**3)
        else:
            dense = install_index(index, corpus, worker, source_sha) if (index / "manifests").is_dir() else None
        stride = getattr(args, "beir_live_stride", None)
        require(not (live_all or stride or profile == "counterbalanced-v2") or dense is not None,
                "BEIR research timing requires a verified prepared index")
        receipt = retrieval_panel(corpus, queries, qrels, worker, args.out,
                                  matched=pilot.get("selected_fixed", "full100"),
                                  live_stride=1 if live_all else stride or len(queries),
                                  profile=profile)
        result = dict(queries=receipt["queries"], corpus=receipt["corpus"], split=split, metrics=receipt["fixtures"],
                      source_sha256=source_sha, query_ids=list(queries), skipped_training_groups=skip_groups,
                      requested_training_groups=count)
        if live_all:
            result["timed_queries"] = len(queries)
        if dense:
            result["prepared_dense_index"] = dense
        return result
    if card == "B05":
        path = pinned(data, "hotpotqa/dev-distractor.json")
        selection = panel_selection(state, "HotpotQA", path, count)
        ids = list(selection)
        started = perf_counter_ns()
        result = hotpot_panel(path, args.out, serving, count=len(ids), panel_ids=ids, exact_panel_ns=8 * NS,
                              reserved_groups={key: case["group"] for key, case in selection.items()})
        return dict(offered=result["offered"], query_ids=ids, source_sha256=file_hash(path), metrics=result["metrics"],
                    combined_wall_ns=perf_counter_ns() - started)
    if card == "B05-MuSiQue":
        excluded = set()
        for history in getattr(args, "musique_exclude", None) or ():
            excluded.update(row["id"] for row in retained_train(history))
        result = musique_panel(data, args.out, serving, count=count, split="train", exclude_ids=excluded,
                               use_journal=state["development_use_journal"])
        if excluded:
            result["excluded_historical_groups"] = len(excluded)
        return dict(result, split="train", source_sha256=file_hash(data / PANEL_SOURCES[MUSIQUE_PANEL]))
    settings = design.settings()
    if card.startswith("B08a-"):
        domain = card.split("-", 1)[1].lower()
        folder = f"versionqa-{domain}"
        raw = pinned(data, folder + "/evaluation.csv")
        for name in ("chunks.parquet", "final_labels.csv", "audit_sample.csv"):
            pinned(data, folder + "/" + name)
        selection = panel_selection(state, f"VersionQA {domain.title()}", raw, count)
        if state.get("expanded_public"):
            selection = version_shards(selection)[args.index]
        ids = list(selection)
        annotations = data / "labels" / (folder + ".json")
        versionrag = data / "labels" / f"versionrag-{domain}.json"
        result = versionqa_panel(raw.parent, args.out, serving, settings, legal=domain == "legal",
                                 count=len(ids), public_schedule=selection, annotations=annotations if annotations.is_file() else None,
                                 versionrag_results=versionrag if versionrag.is_file() else None)
        mapping = "unavailable"
        if result.get("original_citations_sha256"):
            projection = read(args.out / "original-citations.json")
            write_json(args.out / "original-coordinate-coverage.json", projection["mapping_coverage"])
            mapping = "published subspans verified against pinned originals; see original-citations.json"
        return dict(queries=result["queries"], raw_sha256=file_hash(raw), ids=ids, strict_labeled=result["strict_labeled"],
                    source_coordinates="released chunk-relative offsets", original_document_mapping=mapping,
                    local_graph="separate arm", upstream_versionrag=result["published_versionrag"])
    if card == "B08b":
        raw = pinned(data, "longmemeval/s.json")
        selection = panel_selection(state, "LongMemEval", raw, count)
        excluded = {}
        if state.get("expanded_public"):
            # The entire connected family stays in the exposure journal. Use only
            # public timestamps and identities to screen histories before inference.
            for item in read(raw):
                key = item["question_id"]
                if key not in selection:
                    continue
                try:
                    history_inputs(item, include_truth=False)
                except ValueError as error:
                    if str(error) not in ("duplicate LongMemEval session ID", "post-question session in LongMemEval history"):
                        raise
                    excluded[key] = str(error)
                    del selection[key]
            require(len(selection) == 413 and len(excluded) == 87, "unexpected LongMemEval eligibility")
        ids = list(selection)
        oracle = data / "longmemeval/oracle.json"
        if oracle.is_file():
            oracle = pinned(data, "longmemeval/oracle.json")
        annotations = data / "labels/longmemeval.json"
        result = history_panel(raw, args.out, serving, settings, count=len(ids), public_schedule=selection,
                               annotations=annotations if annotations.is_file() else None,
                               oracle=oracle if oracle.is_file() else None)
        return dict(histories=result["histories"], ids=ids, raw_sha256=file_hash(raw),
                    **({"exclusions": excluded} if excluded else {}),
                    oracle="offline reference only" if oracle.is_file() else "unavailable")
    require(card == "B12", f"unknown development panel {card}")
    return run_natural(args, state, serving, design)


def probe_inputs(data, out):
    for name in ("scifact", "nfcorpus", "fiqa"):
        relative = f"beir/{name}.zip"
        if not (data / relative).is_file():
            continue
        path = pinned(data, relative)
        with ZipFile(path) as archive, archive.open(f"{name}/corpus.jsonl") as stream:
            from itertools import islice

            corpus = [source(row["_id"], "1", " ".join(filter(None, [row.get("title"), row["text"]])), "2000-01-01")
                      for row in (read_json(line) for line in islice(stream, 128))]
        require(len(corpus) >= 100, "callback probe needs at least 100 genuine documents")
        authority = corpus[0]
        baseline = out / "baseline"
        baseline.mkdir(parents=True)
        write_json(baseline / "corpus.public.json", corpus)
        write_json(baseline / "development.public.json",
                   {"units": [dict(id=authority["source_id"], group=authority["source_id"],
                                   question="Summarize the first source.", initial=authority)]})
        return
    raise ValueError("no pinned public corpus for callback probe")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "probe-inputs"))
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--development-v2", action="store_true")
    parser.add_argument("--expanded-public", action="store_true")
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare_development(args.source, args.out, v2=args.development_v2)
        if args.expanded_public:
            prepare_expanded(args.source, args.out / "expanded")
    else:
        probe_inputs(args.source, args.out)
