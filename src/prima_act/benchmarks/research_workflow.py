"""Run independent acquisition and verification stages with explicit coverage."""
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, perf_counter_ns

from ..wire import digest, encode, read_json, require
from .beir_audit import completed_corpus, verify as beir_scores
from .beir_index import verify_index_files
from .bootstrap_data import development_pins, verify_kit
from .provision import acquire_models
from .data import file_hash, prepare_wiki
from .datasets import WIKI_RELEASE
from .natural_review import checked_capture
from .quick_panels import beir_development
from .research_archive import import_archive
from .research_assurance import (PREPARED_WIKI_CARDS, PRIVATE_DEVELOPMENT_CARDS, STAGE_REQUIREMENTS, attested_stage,
                                 open_attestation, study_state)
from .research_bundle import verify_bundle
from .research_history import RUN, raw_seals
from .registration import WIKI_OPERATIONS
from .research_reservations import MUSIQUE_PANEL, WIKI_PANEL, build as reserve, verify_exposure_registry
from .versionqa_sources import coordinates, verify_saved
from .quick_process import NS, atomic_json, atomic_text, run_owned


STAGES = tuple(f"B{i:02d}" for i in range(9)) + ("B08a", "B08b") + tuple(f"B{i:02d}" for i in range(9, 13)) + ("Calibration",)


def assess(options, rows, project, *, deadline=float("inf"), checkpoint=None):
    source = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
    attestation, authority_dir = open_attestation(getattr(options, "study_attestation", None),
        getattr(options, "study_attestation_sha256", None), source)
    scoped_cards = tuple(attestation["scope"]) if attestation else STAGES
    require(set(scoped_cards) <= set(STAGES), "study attestation names unregistered panels")
    selected_cards = set(options.card or scoped_cards)
    require(selected_cards <= set(scoped_cards), "readiness request includes panels outside the attested scope")
    checked_cards = tuple(card for card in scoped_cards if card in selected_cards)
    results = {}
    scheduled = {}
    online = options.mode in ("All", "Resume") and not options.offline
    data, runs = options.data.resolve(), options.run_root.resolve()
    budget = monotonic() + options.preparation_seconds

    def stage(name, cards, operation):
        if selected_cards.intersection(cards):
            scheduled[name] = operation
            results[name] = dict(status="NOT RUN", cards=cards)

    historical = project / "benchmark-results" / RUN
    portable = project / "benchmark-readiness/20261204-acquisition"

    def public_inputs():
        corrupt = [name for name, row in rows.items() if row["hash_verified"] == "FAIL"]
        require(not corrupt, "release pins differ for " + ", ".join(corrupt))
        missing = [name for name, row in rows.items() if row["hash_verified"] != "PASS"]
        if missing:
            raise FileNotFoundError("release files missing for " + ", ".join(missing))
        return {"observed": len(rows), "required": len(rows)}

    stage("public release pins", checked_cards, public_inputs)
    stage("portable bundle", STAGES, lambda: verify_bundle(portable, project / "configs/research-matched-v2.json", historical))

    def run2():
        raw = runs / "quick-benchmarks" / RUN
        if options.archive:
            raw, _ = import_archive(options.archive, options.archive_sha256,
                                    options.output.resolve() / "private-import", options.storage_bytes)
        return raw_seals(raw, historical)

    stage("private Run 2 seals", ("B02", "B07", "B09", "B10", "B11"), run2)

    def prepared():
        path = data / "prepared/wikifactdiff"
        if not (path / "census.json").is_file() and online:
            require(monotonic() < budget, "preparation wall budget exhausted")
            from .bootstrap_data import exposure

            raw = data / "wikifactdiff/legacy.parquet"
            registry = exposure(data / "exposure.json")
            require(rows["wikifactdiff/legacy.parquet"]["hash_verified"] == "PASS", "unverified WikiFactDiff input")
            prepare_wiki(raw, path, WIKI_RELEASE, registry)
        census, files = development_pins(path)
        return dict(release=census["release"], pinned_development_files=files, census_sha256=file_hash(path / "census.json"))

    stage("prepared WikiFactDiff", PREPARED_WIKI_CARDS, prepared)
    stage("private development kit", PRIVATE_DEVELOPMENT_CARDS, lambda: {"manifest_sha256": file_hash(
        verify_kit(runs / "research-development-kit")[0].parent / "manifest.json")})
    manifest = data / "models" / f"models-{options.device}.json"
    stage("model bytes", STAGES[2:], lambda: {"manifest_sha256": file_hash(
        acquire_models(data / "models", options.device, offline=True, migrate=False))})

    def beir(name, live=False):
        if live:
            require(options.device == "cuda", "the committed live BEIR diagnostic measured its CUDA worker profile")
            directory = completed_corpus(runs / "research-beir-live/measured", runs / "research-beir-live/recovery", name)
            return beir_scores(data, directory, name)
        archive, _, records, _, _ = beir_development(data, name, {"panels": None}, 1, defer_qrels=True)
        return verify_index_files(data / "beir/index" / name, records, file_hash(archive), device=options.device,
                                  model_sha256=file_hash(manifest))

    for name in ("scifact", "nfcorpus", "fiqa"):
        stage(f"{name} full index", ("B04",), lambda name=name: beir(name))
    live_root = runs / "research-beir-live/measured"
    if online and "B04" in selected_cards and not live_root.exists():
        def measure_beir():
            seconds = min(options.model_seconds, deadline - monotonic())
            if (os.name != "nt" or options.device != "cuda" or seconds < 1440
                    or any(results[f"{name} full index"]["status"] != "PASS" for name in ("scifact", "nfcorpus", "fiqa"))):
                raise FileNotFoundError("the committed BEIR work requires Windows, full CUDA indexes and 1440 seconds of wall budget")
            callback = runs / "research-beir-live/Model/receipt.json"
            if not callback.is_file():
                raise FileNotFoundError("verified CUDA callback receipt is missing")
            argv = [sys.executable, "-B", project / "tools/run_beir_research.py", "--data", data, "--out", live_root,
                    "--model-check", callback, "--models", manifest, "--worker-python", options.worker_python.resolve(),
                    "--pilot", runs / "quick-benchmarks" / RUN / "B02/pilot.json"]
            out = options.watchdog_dir or options.output.resolve()
            started = perf_counter_ns()
            usage, code = {}, None
            try:
                code = run_owned(argv, started + int(seconds * NS), out / "beir-workflow.log", usage=usage, cwd=project)
            finally:
                atomic_json(out / "beir-worker-execution.json", dict(exit_code=code, elapsed_ns=perf_counter_ns() - started, **usage))
            require(usage.get("remaining_job_processes") == 0, "BEIR process-tree cleanup could not be verified")
            if code is None:
                raise TimeoutError("BEIR allocation expired")
            require(code == 0, f"BEIR workflow exit {code}")
            return {"execution_sha256": file_hash(live_root / "execution.json"), "worker_usage": usage}

        stage("bounded BEIR worker", ("B04",), measure_beir)
    for name in ("scifact", "nfcorpus", "fiqa"):
        stage(f"{name} live replay", ("B04",), lambda name=name: beir(name, live=True))

    def versionqa(domain):
        folder = f"versionqa-{domain}"
        root = data / folder
        if not (root / "original-coordinates.json").is_file() and online:
            require(monotonic() < budget, "preparation wall budget exhausted")
            value = coordinates(folder, root, runs / "research-upstream" / f"VersionQA-{domain.title()}", offline=False)
            atomic_text(root / "original-coordinates.json", encode(value).decode("utf-8"))
        return verify_saved(folder, root)

    for domain in ("software", "legal"):
        stage(f"VersionQA {domain} original coordinates", ("B08a",), lambda domain=domain: versionqa(domain))
    if online:
        stage("unapproved reservation candidates", ("B05", "B08a", "B08b"),
              lambda: reserve(data, options.output.resolve() / "reservation-candidates"))

    def natural():
        public, _, receipt = checked_capture(runs / "research-natural/prospective-capture")
        return {"frame_sha256": receipt["frame_sha256"], "pages": [len(row["records"]) for row in public["trace_blocks"]],
                "edits": [len(row["events"]) for row in public["trace_blocks"]]}

    stage("B12 prospective capture", ("B12",), natural)

    if attestation:
        def panel_coverage():
            if selected_cards != set(scoped_cards):
                raise FileNotFoundError("selected checks omit attested panels " + ", ".join(sorted(set(scoped_cards) - selected_cards)))
            return {"observed": len(selected_cards), "required": len(scoped_cards)}

        stage("attested panel coverage", scoped_cards, panel_coverage)

    def verify_stage(name):
        evidence = attested_stage(attestation, authority_dir, name, portable_sha256=file_hash(portable / "manifest.json"))
        if name == "protected replay and exclusions":
            plan = attestation["plan"]
            sources = plan.get("transfer_exposure_sources", {})
            operations = plan.get("operations", {})
            if beir := operations.get("beir"):
                panel = "BEIR " + beir["parameters"]["name"]
                require(panel in sources, "protected BEIR study lacks exposure history for its registered corpus")
            if "musique" in operations:
                require(MUSIQUE_PANEL in sources, "protected MuSiQue study lacks exposure history")
            if WIKI_OPERATIONS.intersection(operations):
                require(WIKI_PANEL in sources, "protected WikiFactDiff study lacks authenticated exposure history")
            if not sources:
                return evidence
            registry, journal = options.exposure_registry, options.development_use_journal
            if not (registry and journal):
                raise FileNotFoundError("protected transfer requires the attested exposure registry and private use journal")
            verified = verify_exposure_registry(data, registry, evidence["identity_frame_sha256"], journal,
                study=attestation["plan"]["id"], purpose=attestation["mode"], panel_sources=sources)
            evidence["transfer"] = dict(registry_sha256=verified["registry_sha256"], journal_sha256=verified["journal_sha256"],
                panels={panel: dict(locked=len(row["locked_ids"]), excluded=len(row["excluded_ids"]))
                        for panel, row in verified["panels"].items()})
        return evidence

    for evidence in STAGE_REQUIREMENTS:
        stage(evidence, scoped_cards, lambda evidence=evidence: verify_stage(evidence))

    def strict_gate():
        if selected_cards != set(STAGES):
            raise FileNotFoundError("the broad readiness verdict requires evidence for the full campaign scope")
        required = {"independent semantic reviews", "protected replay and exclusions", "independent host replay",
                    "prospective power and design", "approval to execute", "audited run", "powered campaign evidence"}
        missing = required - {name for name, row in results.items() if row["status"] == "PASS"}
        if missing:
            raise FileNotFoundError("independent evidence required for " + ", ".join(sorted(missing)))
        return {"required_stages": sorted(required)}

    stage("strict research readiness", STAGES, strict_gate)
    if checkpoint:
        checkpoint(results)
    for name, operation in scheduled.items():
        started = monotonic()
        if started >= deadline:
            break
        row = results[name]
        row.update(status="RUNNING", started_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        if checkpoint:
            checkpoint(results)
        try:
            evidence = operation()
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
            status = "PARTIAL" if isinstance(exc, TimeoutError) else "BLOCKED" if isinstance(exc, FileNotFoundError) else "FAIL"
            row.update(status=status, detail=f"{type(exc).__name__}: {exc}")
        else:
            row.update(status="PASS", evidence=evidence)
        row.update(elapsed_seconds=round(monotonic() - started, 3),
                   checked_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        if checkpoint:
            checkpoint(results)
    return dict(schema=1, source_revision=source, device=options.device, stages=results, checked_cards=checked_cards,
                attested_cards=scoped_cards if attestation else None,
                scoped_study=study_state(results, attestation["mode"] if attestation else "confirmation",
                                         cards=scoped_cards if attestation else checked_cards if options.card else None),
                verified_from="fresh verification", attestation_sha256=getattr(options, "study_attestation_sha256", None),
                public_input_sha256=digest(encode(rows)))
