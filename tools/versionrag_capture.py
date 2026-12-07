"""Capture an authorized run through the pinned VersionRAG application."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from importlib import metadata
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns


RECEIPT = "capture-progress.json"
USAGE = "provider-usage.csv"
MODEL_SETTINGS = dict(generation="llm_model_standard", embeddings="embedding_model", parser="llm_model_fast",
                      extract="llm_model_extract", chat="llm_model_chat", changes="llm_model_change")


def authorize(plan, approval, now):
    from prima_act.wire import digest, encode, require

    require(type(approval.get("schema")) is int and approval["schema"] == 1 and approval.get("status") == "approved"
            and approval.get("purpose") == plan.get("purpose") == "exposed VersionRAG development"
            and approval.get("plan_sha256") == digest(encode(plan))
            and type(approval.get("authority")) is str and approval["authority"].strip(), "VersionRAG spend approval scope differs")
    until = datetime.fromisoformat(approval["expires_utc"])
    seconds = approval["wall_seconds"]
    require(until.utcoffset() == timezone.utc.utcoffset(None) and type(seconds) is int
            and 0 < seconds < (until - now).total_seconds(), "VersionRAG spend approval window is invalid")
    cap = approval["approved_spend_usd_cents"]
    require(type(cap) is int and cap > 0 and type(approval.get("provider_authorization_reference")) is str
            and approval["provider_authorization_reference"].strip(), "VersionRAG needs explicit provider spending authorization")
    models = approval["models"]
    require(models.keys() == MODEL_SETTINGS.keys() and all(type(name) is str and name.strip() and "/" not in name
                                                       for name in models.values()),
            "VersionRAG approval must pin direct OpenAI model IDs for all roles")


def checkpoint(out, value):
    pending = out / (RECEIPT + ".part")
    pending.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    pending.replace(out / RECEIPT)


def capture(client, plan, corpus, out, provenance):
    usage = out / USAGE
    value = {key: plan[key] for key in ("revision", "data")}
    value.update(schema=2, queries=[], **provenance)
    checkpoint(out, value)

    def post(endpoint, request):
        started = perf_counter_ns()
        response = client.post(endpoint, json=request)
        elapsed = perf_counter_ns() - started
        response.raise_for_status()
        return response.json(), elapsed

    request = plan["index_request"] | {"data_dir": corpus.as_posix()}
    response, value["index_ns"] = post("/indexing/run", request)
    value.update(indexing={"request": request, "response": response}, index_usage_end=usage.stat().st_size)
    checkpoint(out, value)
    indexed = [path.relative_to(corpus).as_posix() for path in (Path(item["file"]) for item in response["ingested"])]
    if sorted(indexed) != sorted(plan["original_documents"]) or response["documents_ingested"] != len(indexed):
        raise ValueError("VersionRAG did not index the exact authorized documents")
    cursor = value["index_usage_end"]
    for query in plan["queries"]:
        response, elapsed = post("/query", query["body"])
        end = usage.stat().st_size
        value["queries"].append(dict(id=query["id"], request=query["body"], response=response,
                                     wall_ns=elapsed, usage_end=end))
        checkpoint(out, value)
        if response["question"] != query["body"]["question"] or end <= cursor:
            raise ValueError("VersionRAG response or usage does not match the current request")
        cursor = end
    value["usage_log_sha256"] = sha256(usage.read_bytes()).hexdigest()
    checkpoint(out, value)


def run_upstream():
    upstream, corpus, out = map(Path, sys.argv[2:5])
    sys.path.insert(0, str(upstream / "src"))
    from fastapi.testclient import TestClient
    from versionrag.main import app, settings

    spec = json.loads((out / "launch.json").read_bytes())
    models = {key: getattr(settings, field) for key, field in MODEL_SETTINGS.items()}
    if models != spec["models"] or settings.embedding_provider != "openai" or settings.multi_part_documents != spec["legal"]:
        raise ValueError("VersionRAG runtime model or domain configuration differs from approval")
    runtime = dict(transport="isolated upstream ASGI", python=sys.version.split()[0],
                   dependencies={name: metadata.version(name) for name in ("fastapi", "httpx", "openai", "neo4j", "qdrant-client")},
                   multi_part_documents=settings.multi_part_documents, spend_approval_sha256=spec["approval_sha256"])

    async def check_empty():
        graph = await app.state.neo4j.execute_query("MATCH (n) RETURN count(n) AS nodes")
        vectors = await app.state.qdrant.client.count(settings.qdrant_collection, exact=True)
        if graph != [{"nodes": 0}] or vectors.count != 0:
            raise ValueError("VersionRAG requires empty dedicated Neo4j and Qdrant stores")

    with TestClient(app) as client:
        client.get("/health").raise_for_status()
        client.portal.call(check_empty)
        plan = json.loads((out / "plan.json").read_bytes())
        capture(client, plan, corpus, out, dict(models=models, runtime=runtime, plan_sha256=spec["plan_sha256"]))


def main():
    from prima_act.benchmarks.data import file_hash
    from prima_act.benchmarks.datasets import VERSIONQA
    from prima_act.benchmarks.quick_panels import pinned
    from prima_act.benchmarks.versionrag_export import request_plan, verified_transport
    from prima_act.benchmarks.versionqa_sources import TREE_SHA256, validate_originals
    from prima_act.wire import digest, encode, read_json, require
    from versionrag_preflight import preflight

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", choices=("software", "legal"))
    for name in ("plan", "spend-approval", "data", "upstream", "python", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--spend-approval-sha256", required=True)
    args = parser.parse_args()
    approval_raw = args.spend_approval.read_bytes()
    require(digest(approval_raw) == args.spend_approval_sha256, "VersionRAG approval differs from its trusted digest")
    plan, approval = read_json(args.plan.read_bytes()), read_json(approval_raw)
    authorize(plan, approval, datetime.now(timezone.utc))
    folder = f"versionqa-{args.domain}"
    require(plan.get("dataset_release") == VERSIONQA[folder][1], "VersionRAG plan uses a different domain release")
    data = args.data.resolve()
    pins = {name: file_hash(pinned(data, f"{folder}/{name}")) for name in ("evaluation.csv", "chunks.parquet")}
    questions = {row["id"]: row["body"]["question"] for row in plan["queries"]}
    require(plan == request_plan(folder, data / folder, pins, questions), "VersionRAG plan differs from the checked source")
    tree = read_json((data / folder / "original-coordinates.json").read_bytes())["tree"]
    require(digest(encode(tree)) == TREE_SHA256[folder], "VersionRAG original inventory changed after plan verification")
    upstream, out = args.upstream.resolve(), args.out.resolve()
    require(preflight(upstream, args.python)["prerequisites_ready"], "VersionRAG prerequisites failed. Run versionrag_preflight.py")
    originals = data / folder / "originals"
    authorize(plan, approval, datetime.now(timezone.utc))
    out.mkdir(parents=True)
    (out / "plan.json").write_bytes(encode(plan))
    (out / "launch.json").write_bytes(encode(dict(models=approval["models"], legal=args.domain == "legal",
                                                 approval_sha256=args.spend_approval_sha256, plan_sha256=digest(encode(plan)))))
    environment = os.environ | dict(VERSIONRAG_USAGE_LOG=str(out / USAGE), MULTI_PART_DOCUMENTS=str(args.domain == "legal"),
                                    NEO4J_URI="bolt://127.0.0.1:7687", QDRANT_HOST="127.0.0.1",
                                    QDRANT_PORT="6333", QDRANT_GRPC_PORT="6334", OPENAI_BASE_URL="https://api.openai.com/v1")
    launch = "import runpy,sys; runpy.run_path(sys.argv[1])['run_upstream']()"
    command = [str(args.python.resolve()), "-IB", "-c", launch, str(Path(__file__).resolve()),
               str(upstream), str(originals / "corpus"), str(out)]
    with (out / "service.log").open("xb") as log, subprocess.Popen(command, cwd=out, env=environment,
                                                                  stdout=log, stderr=subprocess.STDOUT) as worker:
        try:
            require(worker.wait(timeout=approval["wall_seconds"]) == 0,
                    "VersionRAG failed. Inspect private service.log and capture progress")
        except subprocess.TimeoutExpired:
            print("VersionRAG capture expired. Keep the private progress and raw usage files.", file=sys.stderr)
            return 124
        finally:
            if worker.poll() is None:
                worker.kill()
    validate_originals(originals, tree)
    captured = (out / RECEIPT).read_bytes()
    verified_transport(read_json(captured), plan, (out / USAGE).read_bytes())
    with (out / "receipt.json").open("xb") as receipt:
        receipt.write(captured)
    print(f"Verified {len(questions)} matched VersionRAG requests. Private receipt SHA-256 {digest(captured)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
