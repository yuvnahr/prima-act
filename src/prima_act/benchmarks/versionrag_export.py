"""Convert retained VersionRAG query and usage receipts into the offline scorer format."""
import argparse
import csv
from io import StringIO
from math import isfinite
from pathlib import Path

from ..wire import digest, encode, read_json, require
from .data import file_hash
from .quick_panels import panel_ids, pinned
from .quick_process import atomic_json
from .research_review import versionqa
from .transfer import VERSIONRAG_REVISION, published_versionrag
from .versionqa_sources import verify_saved


USAGE_FIELDS = ("timestamp_iso", "model", "purpose", "prompt_tokens", "completion_tokens", "total_tokens",
                "duration_seconds", "estimated_cost_usd")


def convert(receipt, pins, questions):
    require(receipt["revision"] == VERSIONRAG_REVISION and receipt["data"] == pins,
            "VersionRAG service revision or indexed release differs")
    rows = []
    for run in receipt["queries"]:
        key, response, usage = (run[field] for field in ("id", "response", "usage"))
        require(key in questions and response["question"] == questions[key] and isinstance(usage, list) and usage,
                "query response or measured usage is missing for the matching question")
        for call in usage:
            require(all(type(call[field]) is int and call[field] >= 0
                        for field in ("prompt_tokens", "completion_tokens")), "invalid VersionRAG token measurements")
        rows.append(dict(id=key, answer=response["answer"], wall_ns=run["wall_ns"],
                         input_tokens=sum(call["prompt_tokens"] for call in usage),
                         output_tokens=sum(call["completion_tokens"] for call in usage)))
    require(len(rows) == len(questions) and {row["id"] for row in rows} == questions.keys(),
            "VersionRAG receipts must cover every reserved query once")
    document = {name: receipt[name] for name in ("revision", "data", "models", "index_ns")} | {"rows": rows}
    published_versionrag(encode(document), pins, dict.fromkeys(questions), [], {})
    return document


def request_plan(folder, root, pins, questions):
    verified = verify_saved(folder, root)
    raw = (root / "original-coordinates.json").read_bytes()
    require(digest(raw) == verified["sha256"], "verified original source map changed before VersionRAG planning")
    originals = {key.removeprefix("corpus/"): blob for key, blob in read_json(raw)["tree"].items()
                 if key.startswith("corpus/") and key.endswith((".md", ".pdf"))}
    require(originals and questions, "VersionRAG needs an approved query roster and pinned original corpus")
    return dict(schema=2, purpose="exposed VersionRAG development", revision=VERSIONRAG_REVISION,
                dataset_release=verified["release"], data=pins, original_documents=originals,
                index_request={"data_dir": "<pinned-originals>/corpus", "recursive": True, "reset": False},
                queries=[{"id": key, "body": {"question": questions[key], "top_k": 5}} for key in sorted(questions)])


def provider_usage(raw, models):
    usage = []
    for row in csv.DictReader(StringIO(raw.decode("utf-8")), fieldnames=USAGE_FIELDS):
        require(row.keys() == set(USAGE_FIELDS) and all(row[key] for key in USAGE_FIELDS) and row["model"] in models,
                "unattributed VersionRAG provider log row")
        prompt, completion, total = (int(row[key]) for key in ("prompt_tokens", "completion_tokens", "total_tokens"))
        duration, estimate = (float(row[key]) for key in ("duration_seconds", "estimated_cost_usd"))
        require(min(prompt, completion) >= 0 and prompt + completion == total
                and all(isfinite(value) and value >= 0 for value in (duration, estimate)), "invalid VersionRAG provider tokens or timing")
        usage.append(dict(prompt_tokens=prompt, completion_tokens=completion))
    return usage


def verified_transport(receipt, plan, usage_log):
    require(type(receipt.get("schema")) is int and receipt["schema"] == 2
            and receipt["plan_sha256"] == digest(encode(plan)) and digest(usage_log) == receipt["usage_log_sha256"],
            "VersionRAG request plan or raw usage log differs")
    index = receipt["indexing"]
    request = index["request"]
    require(request.keys() == {"data_dir", "recursive", "reset"} and request["recursive"] is True
            and request["reset"] is False, "VersionRAG index request differs from the approved profile")
    directory = request["data_dir"].replace("\\", "/").rstrip("/")
    require(directory.endswith("/corpus"), "VersionRAG index request needs the recorded original corpus directory")
    ingested = index["response"]["ingested"]
    files = []
    for item in ingested:
        path = item["file"].replace("\\", "/")
        require(path.startswith(directory + "/") and type(item["chunks"]) is int and item["chunks"] > 0
                and type(item["version"]) is str and item["version"].strip(), "invalid VersionRAG ingested file")
        files.append(path[len(directory) + 1:])
    require(type(index["response"]["documents_ingested"]) is int
            and index["response"]["documents_ingested"] == len(files) == len(plan["original_documents"])
            and set(files) == plan["original_documents"].keys(), "VersionRAG indexed a different original document set")
    require(type(receipt["index_ns"]) is int and receipt["index_ns"] > 0, "VersionRAG index time is missing")
    header, _, _ = usage_log.partition(b"\n")
    require(next(csv.reader([header.rstrip(b"\r").decode("utf-8")])) == list(USAGE_FIELDS),
            "VersionRAG usage log header differs from the pinned tracker")
    start = receipt["index_usage_end"]
    require(type(start) is int and len(header) < start <= len(usage_log) and usage_log[start - 1:start] == b"\n",
            "invalid VersionRAG index usage boundary")
    models = set(receipt["models"].values())
    require(models and all(type(name) is str and name for name in models), "VersionRAG configured model IDs are missing")
    requests = {row["id"]: row["body"] for row in plan["queries"]}
    queries = []
    for raw in receipt["queries"]:
        duration = raw["response"]["duration_seconds"]
        require(raw["id"] in requests and raw["request"] == requests[raw["id"]]
                and type(raw["wall_ns"]) is int and raw["wall_ns"] > 0
                and type(duration) in (int, float) and 0 <= duration <= raw["wall_ns"] / 10**9 + .001,
                "VersionRAG query request or measured wall differs")
        end = raw["usage_end"]
        require(type(end) is int and start < end <= len(usage_log) and usage_log[end - 1:end] == b"\n",
                "VersionRAG query usage ranges overlap or are incomplete")
        usage = provider_usage(usage_log[start:end], models)
        queries.append(raw | {"usage": usage})
        start = end
    require(start == len(usage_log) and [row["id"] for row in queries] == [row["id"] for row in plan["queries"]],
            "VersionRAG query order or attributed usage coverage differs from the approved plan")
    questions = {key: body["question"] for key, body in requests.items()}
    output = convert(receipt | {"queries": queries}, plan["data"], questions)
    transport = dict(schema=2, plan_sha256=receipt["plan_sha256"], usage_log_sha256=receipt["usage_log_sha256"],
                     indexed_originals=len(files))
    if "runtime" in receipt:
        index_usage = provider_usage(usage_log[len(header) + 1:receipt["index_usage_end"]], models)
        require(index_usage and type(receipt["runtime"]) is dict, "VersionRAG capture needs measured index usage and runtime")
        transport.update(runtime=receipt["runtime"], index_logged_calls=len(index_usage),
                         index_logged_input_tokens=sum(call["prompt_tokens"] for call in index_usage),
                         index_logged_output_tokens=sum(call["completion_tokens"] for call in index_usage))
    return output | {"transport": transport}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", choices=("software", "legal"))
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--reservations", type=Path, required=True)
    parser.add_argument("--development-approval", type=Path, required=True)
    parser.add_argument("--development-approval-sha256", required=True)
    parser.add_argument("--development-use-journal", type=Path, required=True)
    parser.add_argument("--protected-registration", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--receipt", type=Path)
    action.add_argument("--prepare", action="store_true", help="write the private indexed-document and query plan offline")
    parser.add_argument("--receipt-sha256")
    parser.add_argument("--usage-log", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    require(not args.out.exists(), "VersionRAG export must have a new output path")
    if bool(args.receipt_sha256) != bool(args.usage_log) or args.prepare and args.usage_log:
        parser.error("the authenticated receipt digest and raw usage log apply together to import")
    folder = f"versionqa-{args.domain}"
    raw = pinned(args.data, f"{folder}/evaluation.csv")
    chunks = pinned(args.data, f"{folder}/chunks.parquet")
    panel = f"VersionQA {args.domain.title()}"
    manifest = read_json(args.reservations.read_bytes())
    ids = set(panel_ids(dict(data=args.data, panels=args.reservations,
                             development_approval=args.development_approval,
                             development_approval_sha256=args.development_approval_sha256,
                             development_use_journal=args.development_use_journal,
                             protected_registration=args.protected_registration, shared_use_journal=True,
                             locked_public_campaign=(args.data / "registration.json").is_file()),
                        panel, raw, len(manifest["panels"][panel]["groups"])))
    questions = {row["id"]: row["question"] for row in versionqa(raw, ids)}
    require(questions.keys() == ids, "approved VersionQA query identities do not match the pinned rows")
    pins = {p.name: file_hash(p) for p in (raw, chunks)}
    if args.prepare:
        output = request_plan(folder, raw.parent, pins, questions)
    else:
        captured = args.receipt.read_bytes()
        value = read_json(captured)
        if args.receipt_sha256:
            require(digest(captured) == args.receipt_sha256, "VersionRAG transport differs from the trusted receipt digest")
            plan = request_plan(folder, raw.parent, pins, questions)
            output = verified_transport(value, plan, args.usage_log.read_bytes())
            output["transport"]["receipt_sha256"] = args.receipt_sha256
        else:
            require(value.get("schema", 1) == 1, "VersionRAG schema 2 needs the trusted receipt digest and raw usage log")
            output = convert(value, pins, questions)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(args.out, output)
    if args.prepare:
        print(f"Prepared {len(output['original_documents'])} original documents and {len(questions)} authorized questions")
        print(f"Plan SHA-256 {digest(encode(output))}")
    else:
        print(f"Verified {len(output['rows'])} matching upstream receipts")


if __name__ == "__main__":
    main()
