"""Convert retained VersionRAG query and usage receipts into the offline scorer format."""
import argparse
from pathlib import Path

from ..wire import encode, read_json, require
from .data import file_hash
from .quick_panels import panel_ids, pinned
from .quick_process import atomic_json
from .research_review import versionqa
from .transfer import VERSIONRAG_REVISION, published_versionrag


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", choices=("software", "legal"))
    parser.add_argument("--data", type=Path, default=Path("datasets"))
    parser.add_argument("--reservations", type=Path, required=True)
    parser.add_argument("--development-approval", type=Path, required=True)
    parser.add_argument("--development-approval-sha256", required=True)
    parser.add_argument("--development-use-journal", type=Path, required=True)
    parser.add_argument("--protected-registration", type=Path)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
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
    output = convert(read_json(args.receipt.read_bytes()), {p.name: file_hash(p) for p in (raw, chunks)}, questions)
    require(not args.out.exists(), "VersionRAG export must have a new output path")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(args.out, output)
    print(f"Verified {len(output['rows'])} matching upstream receipts")


if __name__ == "__main__":
    main()
