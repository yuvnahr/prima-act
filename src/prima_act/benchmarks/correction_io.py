"""Bind and separate the public B06 proposal roster and private judgments."""

from pathlib import Path
import re

from ..wire import digest, encode, read_json, require
from .data import file_hash, write_json


CORRECTION_RECEIPT = "correction-import.json"
PUBLIC = "correction-public.json"
TRUTH = "correction-truth.json"
CENSUS = "correction-review-census.json"
CASE_FIELDS = {"id", "group", "question", "deadline_ns", "candidates", "records"}


def write_correction_import(directory, rows, packet_sha256, approval_sha256):
    public = directory / PUBLIC
    write_json(public, dict(schema=1, cases=[{key: row[key] for key in CASE_FIELDS} for row in rows]))
    write_json(directory / TRUTH, dict(schema=1, public_sha256=file_hash(public), cases={
        row["id"]: {"correct": row["correct"], "provenance": row["provenance"]} for row in rows}))
    write_json(directory / CORRECTION_RECEIPT, dict(
        schema=1, kind="prima-act-b06-reviewed-import", purpose="development_only", approved_cases=len(rows),
        packet_sha256=packet_sha256, approval_sha256=approval_sha256,
        files={name: file_hash(directory / name) for name in (PUBLIC, TRUTH, CENSUS)}))


def open_correction_import(directory, expected_sha256):
    require(directory and type(expected_sha256) is str and re.fullmatch(r"[0-9a-f]{64}", expected_sha256),
            "natural correction needs a review import and separately trusted digest")
    directory = Path(directory)
    raw = (directory / CORRECTION_RECEIPT).read_bytes()
    require(digest(raw) == expected_sha256, "B06 review import differs from the trusted digest")
    receipt = read_json(raw)
    pins = receipt["files"]
    require(raw == encode(receipt) and type(receipt["schema"]) is int and receipt["schema"] == 1
            and receipt["kind"] == "prima-act-b06-reviewed-import"
            and receipt["purpose"] == "development_only" and type(receipt["approved_cases"]) is int
            and pins.keys() == {PUBLIC, TRUTH, CENSUS}
            and all(type(pin) is str and re.fullmatch(r"[0-9a-f]{64}", pin)
                    for pin in (*pins.values(), receipt["packet_sha256"], receipt["approval_sha256"])),
            "invalid B06 review import receipt")
    for name in pins:
        member = directory / name
        require(member.is_file() and not member.is_symlink(), "missing or linked B06 review member")
    raw_public = (directory / PUBLIC).read_bytes()
    require(digest(raw_public) == pins[PUBLIC] and file_hash(directory / CENSUS) == pins[CENSUS],
            "B06 public schedule or review census changed")
    document = read_json(raw_public)
    cases = document["cases"]
    require(raw_public == encode(document) and type(document["schema"]) is int and document["schema"] == 1 and type(cases) is list
            and all(row.keys() == CASE_FIELDS and all(type(row[key]) is str and row[key].strip()
                    for key in ("id", "group", "question")) and type(row["deadline_ns"]) is int and row["deadline_ns"] > 0
                    and type(row["candidates"]) is list and 1 <= len(row["candidates"]) <= 2
                    and type(row["records"]) is list and row["records"] for row in cases)
            and len(cases) == receipt["approved_cases"]
            and len({row["id"] for row in cases}) == len(cases), "invalid B06 public proposal roster")
    scope = dict(import_sha256=expected_sha256, public_sha256=pins[PUBLIC], truth_sha256=pins[TRUTH],
                 packet_sha256=receipt["packet_sha256"], approval_sha256=receipt["approval_sha256"])

    def judgments():
        payload = (directory / TRUTH).read_bytes()
        require(digest(payload) == pins[TRUTH], "B06 offline judgments changed")
        truth = read_json(payload)
        rows = truth["cases"]
        require(payload == encode(truth) and type(truth["schema"]) is int and truth["schema"] == 1
                and truth["public_sha256"] == pins[PUBLIC]
                and rows.keys() == {row["id"] for row in cases}, "B06 offline judgments do not match the roster")
        for case in cases:
            row = rows[case["id"]]
            provenance = row["provenance"]
            require(row.keys() == {"correct", "provenance"} and type(row["correct"]) is list
                    and len(row["correct"]) == len(case["candidates"]) and all(type(value) is bool for value in row["correct"])
                    and provenance["packet_sha256"] == scope["packet_sha256"]
                    and provenance["approval_sha256"] == scope["approval_sha256"],
                    "B06 proposal judgments or approval do not match the import")
        return rows

    return cases, judgments, scope
