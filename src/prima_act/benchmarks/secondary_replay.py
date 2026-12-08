"""Replay pinned development controls without opening protected data or starting a worker."""
import argparse
from pathlib import Path
from shutil import copyfile

from ..wire import encode, require
from .certificate import PANEL
from .certificate_panel import regenerate
from .cells import CELL_MEMBERS, score_cell, seal
from .data import file_hash
from .pilot import wiki_labels
from .pilot_audit import INPUTS as PILOT_INPUTS, audit_pilot
from .quick_work import PURPOSE, verify_partition
from .report import read
from .secondary import cell_corpus, cell_labels, factorial_contrasts, load_metrics

DEVELOPMENT_PIN = "63164a31f400354f805d5d17b18351cbd93ba5033eb2ec9277c8bd6e4d010973"
CERTIFICATES = {
    f"{PANEL}-{unit}": pins for unit, pins in {
        "core": ("8f70b801df02c3ad05111ab084e0420bd486b708314872cc53ebe1f1d4c34f82",
                 "0f3f494d815d9f9f3f9efeff2a145ffa75053f93815682da5259a577a9cb1a11"),
        "gate": ("56b002e8d686e8868d94b936272008b6ed640e692f2ad4d11a9fdeeb034851af",
                 "b8ee8b7f68d364a1abb7c1e98d4a0b64779b223ea90387c4f40be5a401906a04"),
        "depth": ("289bd734b48c2e489278d1c8887fb48a01f76b92d0248d42666b67e5a6df29b5",
                  "1b661a290d6ffba10408343a6746ec0ef64b614adb563915b15cd2dbe14a522f"),
        "admission": ("cf2f8fd6d808e4502820e4373bae8859b6212246f2163af272ce98e13f97222e",
                      "c76548299582e1afa889c7bdbe82b3fb4d8d860dd48a0e0739749147066bcc9d"),
        "refresh": ("2cc228ad3abe369910d2266e6a03f3523cf2678c3ee547af0f2ce9cf19fd2829",
                    "0111e8c6d78436575d16726d2c487af807783500efffe1c2016044e660721782"),
        "drift": ("19cb1c1d92483be81866696f654c6896edaf49b4c05f88b9894156a00d9e7bb3",
                  "37bad4595b354b7f9570145d03b09ef4db377ad62be5c7e9a43fb73d6c4340b6"),
        "stress": ("4652bc0d75024fd48958e55dff474dffcddd7b583bcf642aa3279f1d655f2242",
                   "1d2c7d443bb5525f31f8731c93312f5aa5c6a12843c3e68f08edeed3174cddc6"),
        "policies": ("89d4764dbe81e600268ad5a7d8226efee436800fad420ed1943a928b6d90669b",
                     "38d34523983ecbbdccf0acaa3fe2bb97edd9ec649be47964f31e9c122d3074aa"),
        "corpus": ("efb8f2386d8e7d51cea07930e720f941bedfdca1b613b1014b328ffa0ff4cac2",
                   "12f69974400a7887873236009b02ce26f840d426d986911e1280c1720d5fbb35"),
    }.items()
}
STRESS = f"{PANEL}-stress"
STRESS_EXECUTION_PIN = "7e81744ca0ca91669053f69179b7cf0ddf50ad8c1a82ab883e25bba97f41ad24"
PINS = {
    **CERTIFICATES,
    "B02": ("b383566d8e832f65f6a9ee61052c3bc2731d864fcbc33797e102167a8fcadb19",
            "18801b55df683daaf431196ee25eed48adde78a844ac6f9e36b114efdbc3687d"),
    "B07": ("0dea91bf5bd842fad191a34939c5c6c39325d457dd1fa0dc6c51284e61bad9ac",
            "13a1dfb853382ee304cce1a370742d012404e6101cdf7ee37c3af3a5d958dbd9"),
    "B09": ("eea96ac9092336ca174c0fa4c30ee50a514581fd9c18156096566acd6aa51b55",
            "a0081724c38c12dbeb63c41ea9c8f46f8c353c8cd4767c9c049de2a203d9c9bd"),
    "B10": ("b448318b03d25c4de73bf041d464d3028a86c86fef6d915865d6cf892a5159e8",
            "ada9e862346189911bdbe2d82793c230687e76ddce6e7b7787af36900bbd708c"),
    "B11": ("595dfca7b957af6fbfd109997ecd5281d419fba6c729c4edecded5b7ab523ed7",
            "90630c44c841de3a97392ea3b57788bc168a6e1abb46add10d004fa721eadcea"),
}
VARIANTS = {
    **{card: dict(certificate_unit=card.removeprefix(f"{PANEL}-"), profile="development-v2", scope="historical replay")
       for card in CERTIFICATES},
    STRESS: dict(stress_indices=[2], edits=4, deadline_multiple=1, load=0.7, scope="historical replay"),
    "B02": dict(histories=3, audited_blocks=21, recorded_offers=63,
                policies=["full100", "fixed32", "fixed64", "fixed68", "prefix", "probe68"], scope="historical replay"),
    "B07": dict(histories=4, arms=["B", "C"], scope="exposed-development"),
    "B09": dict(histories=2, arms=["B", "C"], loads=[0.3, 0.7, 1.2], deadline_multiples=[1]),
    "B10": dict(histories=1, factorial_controls=8, matched_controls=3),
    "B11": dict(histories=1, controls=11, model_roles=["registered", "alternate"]),
}

PILOT_AUDIT_PIN = "4f2e8c20c17b8f99b03e158b5725e0c3924f2bcee05567bbbc428c2d4c9f586f"


def audit_historical_pilot(directory):
    require(file_hash(directory / "quick-audit.json") == PILOT_AUDIT_PIN
            and file_hash(directory / "quick-receipt.json") == PINS["B02"][0], "historical B02 receipts changed")
    plan = read(directory / "pilot-plan.json")
    result = audit_pilot(directory / "inputs", directory, historical_plan_sha256=PINS["B02"][1])
    saved = read(directory / "quick-audit.json")
    require(result["status"] == "complete/audited" and result["retained_offers"] == 63 and result["audited_blocks"] == 21
            and all(result[key] == value for key, value in saved.items())
            and file_hash(directory / "native.dll") == plan["library_sha256"], "historical B02 pilot differs from offline replay")
    return result | {"purpose": PURPOSE, "tested_variant": VARIANTS["B02"]}


def audit(root, card):
    directory = root / card
    if card == "B02":
        return audit_historical_pilot(directory)
    require(file_hash(root / "development/manifest.json") == DEVELOPMENT_PIN
            and tuple(file_hash(directory / name) for name in ("quick-receipt.json", "grid.json")) == PINS[card],
            "matched qualification requires the exact historical development and grid")
    partition = verify_partition(root / "development", "comparison")
    corpus = read(partition / "corpus.public.json")
    labels = wiki_labels(partition / "development.truth.json")
    grid, receipt = (read(directory / name) for name in ("grid.json", "quick-receipt.json"))
    require(receipt["purpose"] == PURPOSE and receipt["model"]["device"] == "cuda", "expected an exposed CUDA run")
    if card in CERTIFICATES:
        result = regenerate(directory, corpus, labels)
        require(receipt["comparison"] == card.removeprefix(f"{PANEL}-")
                and all(row["status"] == "complete/audited" for row in result["cells"])
                and receipt["integrity"] == result["integrity"]
                and receipt["offered"] == sum(row["planned"] for row in result["cells"]),
                "historical certificate matrix or integrity differs from offline replay")
        resource = {}
        if card == STRESS:
            execution = directory / "extension-execution.json"
            require(file_hash(execution) == STRESS_EXECUTION_PIN, "historical stress requires its exact execution receipt")
            stage = read(execution)["stages"]["stress"]
            require(len(grid) == 4 and receipt["offered"] == 12 and stage["exit_code"] == stage["remaining_job_processes"] == 0
                    and 0 < stage["elapsed_ns"] <= stage["cap_seconds"] * 10**9,
                    "historical stress matrix or cleanup differs")
            resource = dict(historical_runtime_ns=stage["elapsed_ns"], historical_execution_sha256=STRESS_EXECUTION_PIN)
        return dict(card=card, purpose=PURPOSE, cells=len(grid), offers=receipt["offered"], integrity=result["integrity"],
                    tested_variant=VARIANTS[card], grid_sha256=PINS[card][1], historical_receipt_sha256=PINS[card][0], **resource)
    cells = []
    for spec in grid:
        path = directory / spec["key"]
        require((path / "inputs.json").read_bytes() == encode(spec), "retained cell differs from the pinned grid")
        score = score_cell(path, cell_corpus(spec, corpus), cell_labels(spec, labels))
        trace = read(path / "trace.json")
        cells.append(dict(key=spec["key"], arm=spec["arm_name"], block=spec["block"], seed=spec["seed"],
                          offered=score["offered"], successes=score["successes"], rows=score["rows"],
                          load=load_metrics(spec, score, trace)))
    require(encode(cells) == encode(receipt["cells"]), "matched results differ from offline replay")
    if card == "B10":
        effects, interaction = factorial_contrasts(cells, draws=500, analysis=receipt.get("factorial_analysis", "historical-v1"))
        require(encode([effects, interaction]) == encode([receipt["toggle_effects"], receipt["retrieval_retry_interaction"]]),
                "matched factorial contrasts differ from offline replay")
    if card == "B11":
        reference, = (cell for cell in cells if cell["arm"] == "reference")
        supported = {row["id"] for row in reference["rows"] if row["success"]}
        witnesses = [dict(cell=cell["key"], demand=row["id"], failures=row["failures"])
                     for cell in cells if cell is not reference for row in cell["rows"]
                     if row["id"] in supported and not row["success"]]
        require(witnesses == receipt["loss_witnesses"], "robustness loss witnesses differ from offline replay")
    return dict(card=card, purpose=PURPOSE, cells=len(cells), offers=sum(row["offered"] for row in cells),
                successes=sum(row["successes"] for row in cells), tested_variant=VARIANTS[card],
                grid_sha256=PINS[card][1], historical_receipt_sha256=PINS[card][0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("card", choices=tuple(PINS))
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--stress-capture", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    card, root = args.card, args.out
    require((args.stress_capture is not None) == (card == STRESS), "stress replay needs its separately pinned capture")
    source = args.stress_capture / "stress" if args.stress_capture else args.source / card
    plan = "pilot-plan.json" if card == "B02" else "grid.json"
    require(file_hash(source / plan) == PINS[card][1], "grid differs from its source pin")
    files = [f"{card}/{name}" for name in (plan, "quick-receipt.json")]
    if card == "B02":
        require(file_hash(source / "quick-audit.json") == PILOT_AUDIT_PIN, "historical B02 audit changed")
        files.extend(f"{card}/{name}" for name in ("quick-audit.json", "pilot.json", "native.dll", *(f"inputs/{n}" for n in PILOT_INPUTS)))
        for cell in read(source / "quick-audit.json")["cells"]:
            key = cell["key"]
            files.append(f"{card}/{key}.json")
            files.extend(f"{card}/cells/{key}/{name}" for name in (*CELL_MEMBERS, "sealed.json", "score.json"))
    else:
        files.append("development/manifest.json")
        files.extend(f"development/comparison/{name}" for name in ("census.json", *PILOT_INPUTS))
        for spec in read(source / plan):
            files.extend(f"{card}/{spec['key']}/{name}" for name in (*CELL_MEMBERS, "sealed.json", "score.json"))
    root.mkdir()
    for name in files:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        original = source / Path(name).relative_to(card) if name.startswith(f"{card}/") else args.source / name
        copyfile(original, target)
    if args.stress_capture:
        copyfile(args.stress_capture / "execution.json", root / card / "extension-execution.json")
    seal(root, "qualification-replay.json", audit(root, card))


if __name__ == "__main__":
    main()
