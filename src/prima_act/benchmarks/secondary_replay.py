"""Replay pinned development controls without opening protected data or starting a worker."""
import argparse
from pathlib import Path
from shutil import copyfile

from ..wire import encode, require
from .cells import CELL_MEMBERS, score_cell, seal
from .data import file_hash
from .pilot import wiki_labels
from .quick_work import PURPOSE, verify_partition
from .report import read
from .secondary import cell_corpus, cell_labels, factorial_contrasts, load_metrics

DEVELOPMENT_PIN = "63164a31f400354f805d5d17b18351cbd93ba5033eb2ec9277c8bd6e4d010973"
PINS = {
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
    "B07": dict(histories=4, arms=["B", "C"], scope="exposed-development"),
    "B09": dict(histories=2, arms=["B", "C"], loads=[0.3, 0.7, 1.2], deadline_multiples=[1]),
    "B10": dict(histories=1, factorial_controls=8, matched_controls=3),
    "B11": dict(histories=1, controls=11, model_roles=["registered", "alternate"]),
}


def audit(root, card):
    directory = root / card
    require(file_hash(root / "development/manifest.json") == DEVELOPMENT_PIN
            and tuple(file_hash(directory / name) for name in ("quick-receipt.json", "grid.json")) == PINS[card],
            "matched qualification requires the exact historical development and grid")
    partition = verify_partition(root / "development", "comparison")
    corpus = read(partition / "corpus.public.json")
    labels = wiki_labels(partition / "development.truth.json")
    grid, receipt = (read(directory / name) for name in ("grid.json", "quick-receipt.json"))
    require(receipt["purpose"] == PURPOSE and receipt["model"]["device"] == "cuda", "expected an exposed CUDA run")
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
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    card, root = args.card, args.out
    require(file_hash(args.source / card / "grid.json") == PINS[card][1], "grid differs from its source pin")
    grid = read(args.source / card / "grid.json")
    root.mkdir()
    files = ["development/manifest.json", *(f"development/comparison/{name}" for name in
             ("census.json", "corpus.public.json", "development.public.json", "development.truth.json"))]
    files.extend(f"{card}/{name}" for name in ("grid.json", "quick-receipt.json"))
    for spec in grid:
        files.extend(f"{card}/{spec['key']}/{name}" for name in (*CELL_MEMBERS, "sealed.json", "score.json"))
    for name in files:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(args.source / name, target)
    seal(root, "qualification-replay.json", audit(root, card))


if __name__ == "__main__":
    main()
