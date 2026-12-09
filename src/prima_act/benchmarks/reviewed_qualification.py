"""Run independently reserved development units through the transfer scorers."""
import argparse
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..project import project_root
from ..wire import digest, encode, read_json, require
from .data import file_hash, write_json
from .natural_review import REVIEW_MANIFEST
from .quick_panels import natural_sample_plan, panel_selection, pinned, run_panel
from .quick_work import DevelopmentDesign, PURPOSE
from .research_reservations import PANEL_SOURCES
from .retrieval import FIXED


ROUTES = {"B05": ("HotpotQA", 6), "B08a-Software": ("VersionQA Software", 10),
          "B08a-Legal": ("VersionQA Legal", 10), "B08b": ("LongMemEval", 4), "B12": ("Natural", 4)}
RUNTIME = {"data", "worker_python", "models", "library", "model_check", "development_use_journal"}
ASSETS = RUNTIME | {"panels", "development_approval"}
DESIGN = {"fixed", "deadline_ns", "service_rate"}


def natural_options(variant, state):
    return dict(count=variant["groups"], stage_seconds=variant["wall_seconds"], natural_modes=("natural", "accelerated"),
                source_block=state["source_block"])


def natural_disjoint(data, registration, dataset):
    from .data import normalize

    settings = read_json(registration.read_bytes())
    if not settings.get("natural"):
        return
    public = data / "natural/public.json"
    require(file_hash(public) == settings["natural"]["public_sha256"], "locked natural cohort differs from the frozen registration")
    held = read_json(public.read_bytes())["trace_blocks"]
    groups = {demand["group"] for block in held for demand in block["demands"]}
    questions = {normalize(demand["question"]) for block in held for demand in block["demands"]}
    sources = {event["record"]["source_id"] for block in held for event in block["events"]}
    require(not any(any(d["group"] in groups or normalize(d["question"]) in questions for d in block["demands"])
                    or any(e["record"]["source_id"] in sources for e in block["events"])
                    for block in dataset["trace_blocks"]), "reviewed development windows overlap the locked natural cohort")


def plan(manifest, route):
    raw = manifest.read_bytes()
    spec = read_json(raw)
    natural = route == "B12"
    asset_fields = RUNTIME if natural else ASSETS
    approval = "natural_review_manifest_sha256" if natural else "approval_sha256"
    required = asset_fields | DESIGN | {"schema", "route", approval, "groups", "wall_seconds"}
    options = {"protected_registration"} | ({"source_block"} if natural else set())
    require(type(spec["schema"]) is int and spec["schema"] == 1 and spec["route"] == route and route in ROUTES
            and required <= spec.keys() <= required | options, "invalid reviewed qualification manifest")
    require(all(type(spec[key]) is int and 0 < spec[key] for key in ("groups", "wall_seconds", "deadline_ns"))
            and spec["wall_seconds"] <= 17_385 and spec["fixed"] in FIXED
            and type(spec["service_rate"]) in (int, float) and isfinite(spec["service_rate"])
            and spec["service_rate"] > 0, "invalid reviewed qualification design or wall cap")
    assets = {key: (manifest.parent / spec[key]).resolve() for key in asset_fields | ({"protected_registration"} & spec.keys())}
    data = assets["data"]
    registration = assets.get("protected_registration", data / "registration.json")
    locked = "protected_registration" in assets or registration.is_file()
    state = dict(data=str(data), development_use_journal=str(assets["development_use_journal"]), shared_use_journal=True,
                 locked_public_campaign=locked, protected_registration=str(registration) if locked else None)
    check = read_json(assets["model_check"].read_bytes())
    worker = project_root() / "tools/model_worker.py"
    require(check["status"] == "model_callbacks_verified" and check["model"]["device"] in {"cuda", "cpu"}
            and check["model"]["manifest_sha256"] == file_hash(assets["models"])
            and check["model"]["worker_sha256"] == file_hash(worker), "reviewed qualification runtime differs from the callback check")
    design = DevelopmentDesign(spec["fixed"], spec["deadline_ns"], spec["service_rate"], check["model"], None)
    panel, cells = ROUTES[route]
    extras = []
    if natural:
        state.update(natural_review_manifest_sha256=spec[approval], source_block=spec.get("source_block"))
        sample = natural_sample_plan(SimpleNamespace(**natural_options(spec, state)), state, design)
        if locked:
            natural_disjoint(data, registration, sample["dataset"])
        selection = sample["admitted"]
        require(not sample["omitted"] and len(selection) == cells * spec["groups"],
                "both natural timing tracks and their full pairs must fit the reviewed stage")
        offers = sum(len(row["demands"]) for row in selection)
        cell_count = len(selection)
        source = data / "natural/development-public.json"
        extras.extend((sample["truth_path"], data / "natural" / REVIEW_MANIFEST))
    else:
        state.update(panels=str(assets["panels"]), development_approval=str(assets["development_approval"]),
                     development_approval_sha256=spec[approval])
        source = pinned(data, PANEL_SOURCES[panel])
        selection = panel_selection(state, panel, source, spec["groups"], record=False)
        require(len({case["group"] for case in selection.values()}) == spec["groups"],
                "reviewed qualification cannot split or shrink its groups")
        offers, cell_count = len(selection), cells * len(selection)
    if route.startswith("B08a"):
        folder = source.parent.name
        extras.extend(pinned(data, f"{folder}/{name}") for name in ("chunks.parquet", "final_labels.csv", "audit_sample.csv"))
        domain = folder.removeprefix("versionqa-")
        extras.extend((data / "labels" / f"{folder}.json", data / "labels" / f"versionrag-{domain}.json"))
        if (source.parent / "original-coordinates.json").is_file():
            extras.append(source.parent / "original-coordinates.json")
    elif route == "B08b":
        oracle = data / "longmemeval/oracle.json"
        extras.extend((data / "labels/longmemeval.json", pinned(data, "longmemeval/oracle.json") if oracle.is_file() else oracle))
    pins = {key: file_hash(path) for key, path in assets.items() if key not in {"data", "models", "development_use_journal"}}
    variant = dict(scope="reviewed development reservation", manifest=str(manifest), manifest_sha256=digest(raw),
                   qualification_inputs_sha256=digest(encode(dict(assets=pins, source=file_hash(source),
                       registration=file_hash(registration) if locked else None,
                       extras={path.relative_to(data).as_posix(): file_hash(path) if path.is_file() else None for path in extras}))),
                   selection_sha256=digest(encode(selection)), groups=spec["groups"], offers=offers,
                   cells=cell_count, wall_seconds=spec["wall_seconds"])
    return variant, state, assets, design, selection, source


def audit(out, route, variant, state, design, selection, source):
    from .approved_campaign import inventory
    from .components import hotpot_cohort
    from .report import hotpot_report
    from .transfer import history_panel, versionqa_panel

    captured = out / "evidence"
    if route == "B12":
        from .cells import score_cell
        from .natural import natural_label

        check = natural_sample_plan(SimpleNamespace(**natural_options(variant, state)), state, design)
        intent = read_json((out / "development-use.json").read_bytes())
        require(intent["review_sha256"] == state["natural_review_manifest_sha256"]
                and intent["scope_sha256"] == variant["selection_sha256"]
                and intent["blocks"] == sorted({row["block"] for row in selection}),
                "natural qualification lacks its prior exposure commitment")
        require((captured / "source-public.json").read_bytes() == check["public"]
                and (captured / "grid.json").read_bytes() == encode(selection)
                and file_hash(captured / "source-truth.json") == check["truth_sha256"], "natural qualification input or grid changed")
        if check["attribution"]:
            require((captured / "source-attribution.json").read_bytes() == check["attribution"], "natural attribution changed")
        labels = natural_label(read_json((captured / "source-truth.json").read_bytes()))
        for spec in selection:
            path = captured / spec["key"]
            require((path / "inputs.json").read_bytes() == encode(spec), "natural qualification cell is outside the approved grid")
            score = score_cell(path, check["records"][spec["block"]], labels, persist=False)
            trace = read_json((path / "trace.json").read_bytes())
            require(score["offered"] == len(spec["demands"]) and trace["observation_window_ns"] >= spec["source_window_ns"],
                    "natural qualification offer or observation window is incomplete")
        cells = len(selection)
    elif route == "B05":
        groups = {key: row["group"] for key, row in selection.items()}
        cohort = hotpot_cohort(source.read_bytes(), count=len(selection), external=(), panel_ids=selection,
                               reserved_groups=groups)
        result = hotpot_report(captured, approved_cohort=cohort)
        cells = len(result["evidence"])
    else:
        data = Path(state["data"])
        expected = inventory(captured)
        expected.pop("original-coordinate-coverage.json", None)
        with TemporaryDirectory(prefix="prima-transfer-audit-", dir=out) as folder:
            target = Path(folder) / "evidence"
            options = dict(count=len(selection), public_schedule=selection, replay=captured)
            if route.startswith("B08a"):
                domain = route.split("-")[1].lower()
                labels, comparator = (data / "labels" / name for name in (f"versionqa-{domain}.json", f"versionrag-{domain}.json"))
                result = versionqa_panel(source.parent, target, None, design.settings(), legal=domain == "legal",
                                         annotations=labels if labels.is_file() else None,
                                         versionrag_results=comparator if comparator.is_file() else None, **options)
                if result.get("original_citations_sha256"):
                    projected = read_json((target / "original-citations.json").read_bytes())
                    require(read_json((captured / "original-coordinate-coverage.json").read_bytes())
                            == projected["mapping_coverage"], "reviewed citation coverage differs from offline replay")
            else:
                labels, oracle = data / "labels/longmemeval.json", data / "longmemeval/oracle.json"
                result = history_panel(source, target, None, design.settings(), annotations=labels if labels.is_file() else None,
                                       oracle=oracle if oracle.is_file() else None, **options)
            require(inventory(target) == expected, "reviewed qualification scores differ on offline replay")
        cells = len(result["rows"])
    require(cells == variant["cells"], "reviewed qualification lacks the full selected control grid")
    return dict(variant=variant, purpose=PURPOSE, source_sha256=file_hash(source),
                cells=cells, evidence=inventory(captured))


def execute(out, route, variant, state, assets, design, selection, source):
    from ..native import Native
    from .models import Worker
    from .serve import Serving

    out.mkdir(parents=True)
    preflight = out / "preflight.json"
    write_json(preflight, state)
    extra = {}
    if route == "B12":
        from .research_reservations import append_use

        journal = assets["development_use_journal"]
        require(all(read_json(path.read_bytes()).get("panel") == "Natural" for path in journal.glob("*.json")),
                "natural rehearsal requires a dedicated private use journal")
        use = dict(schema=1, panel="Natural", purpose=PURPOSE, review_sha256=state["natural_review_manifest_sha256"],
                   scope_sha256=variant["selection_sha256"], blocks=sorted({row["block"] for row in selection}),
                   exposed_utc=datetime.now(timezone.utc).isoformat())
        append_use(journal, use)
        write_json(out / "development-use.json", use)
        extra = natural_options(variant, state)
    with Worker(assets["worker_python"], project_root() / "tools/model_worker.py", assets["models"],
                out / "worker.log", design.model["device"]) as worker:
        require(worker.provenance == design.model, "reviewed qualification model runtime changed")
        args = SimpleNamespace(**({"count": variant["groups"]} | extra), card=route, preflight=preflight, out=out / "evidence")
        run_panel(args, worker, Serving(worker, Native(assets["library"])), design)
    write_json(out / "qualification-audit.json", audit(out, route, variant, state, design, selection, source))


def verify(out, route, variant):
    observed, state, _, design, selection, source = plan(Path(variant["manifest"]), route)
    require(observed == variant, "reviewed qualification plan or runtime changed before replay")
    receipt = out / "qualification-audit.json"
    require(read_json(receipt.read_bytes()) == audit(out, route, variant, state, design, selection, source),
            "reviewed qualification audit differs from its retained receipt")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=ROUTES)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    variant, *inputs = plan(args.manifest.resolve(), args.route)
    require(variant["manifest_sha256"] == args.manifest_sha256, "reviewed qualification manifest changed after planning")
    execute(args.out, args.route, variant, *inputs)


if __name__ == "__main__":
    main()
