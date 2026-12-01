"""Drive the upstream C++ implementation with independent offline values."""
import subprocess
import sys

from prima_act.prefix_replay import boost_models, prefix_exit, stage_features, stage_probability
from prima_act.request import DENSE, IDS

STOCK = tuple({1: 11., 2: 12., 3: 10.}.get(i, 1. + i % 5 / 10) for i in IDS)
CONTINUE_DENSE = (0.,) * 100
CONTINUE_LOGITS = (0.,) * 11 + (-8.,) * 89

CASES = [
    (DENSE, STOCK, .30, 31, (32, 0, True)),
    (DENSE, STOCK, .30, 100, (32, 32, False)),
    (CONTINUE_DENSE, CONTINUE_LOGITS, .30, 32, (64, 32, True)),
    (CONTINUE_DENSE, CONTINUE_LOGITS, .30, 100, (64, 64, False)),
    (CONTINUE_DENSE, CONTINUE_LOGITS, .02, 95, (100, 64, True)),
    (CONTINUE_DENSE, CONTINUE_LOGITS, .02, 99, (100, 96, True)),
    (CONTINUE_DENSE, CONTINUE_LOGITS, .02, 100, (100, 100, False)),
    (DENSE, STOCK, -1, 68, (100, 64, True)),
    (DENSE, STOCK, -1, 100, (100, 100, False)),
]


def main(executable):
    rows = []

    def emit(*values):
        rows.append(" ".join(str(int(value)) if type(value) is bool else str(value) for value in values))

    for model in boost_models():
        assert model["kind"] == "Boost"
        emit(model["dimensions"], model["bias"], len(model["trees"]))
        for tree in model["trees"]:
            emit(len(tree))
            for node in tree:
                emit(*(node[key] for key in ("feature", "split", "value", "left", "right", "leaf")))
    emit(len(CASES))
    for dense, logits, threshold, cap, expected in CASES:
        assert prefix_exit(dense, logits[:expected[1]], threshold, cap) == expected
        emit(*dense)
        emit(*logits)
        for depth in (32, 64):
            emit(*stage_features(dense, logits[:depth]), stage_probability(dense, logits[:depth]))
        emit(threshold, cap, *expected)
    subprocess.run([executable], input="\n".join(rows) + "\n", text=True, check=True)


if __name__ == "__main__":
    main(sys.argv[1])
