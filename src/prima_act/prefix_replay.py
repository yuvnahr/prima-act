"""Offline replay of the active frozen PrefixRisk BOOST policy."""
from functools import cache
from importlib.resources import files
from math import exp, isfinite, log, sqrt

from .wire import read_json, require

DEPTHS = (32, 64, 100)


@cache
def boost_models():
    return read_json(files("prima_act").joinpath("assets", "prefix_boost.json").read_bytes())


def feature_sum(values):
    # Match the upstream eight-lane NumPy reduction at numeric tree splits.
    lanes = list(values[:8])
    end = len(values) // 8 * 8
    for i in range(8, end):
        lanes[i % 8] += values[i]
    a, b, c, d, e, f, g, h = lanes
    total = ((a + b) + (c + d)) + ((e + f) + (g + h))
    for value in values[end:]:
        total += value
    return total


def stage_features(dense, paid):
    depth = len(paid)
    require(depth in DEPTHS[:2], "PrefixRisk requires a completed 32- or 64-pair prefix")
    half = depth // 2
    mean = feature_sum(paid) / depth
    deviation = sqrt(feature_sum([(v - mean) * (v - mean) for v in paid]) / depth)
    exponentials = [exp(v - dense[0]) for v in dense]
    total = feature_sum(exponentials)
    probabilities = [v / total for v in exponentials]
    entropy = -feature_sum([p * log(p) if p > 0 else 0.0 for p in probabilities])
    # Feature ties follow acquisition position, independently of output-ID ranking.
    order = sorted(range(depth), key=lambda i: -paid[i])
    earlier = sorted(range(half), key=lambda i: -paid[i])
    tenth = paid[order[9]]
    features = (
        depth / 100.0, dense[0] - dense[9], dense[9] - dense[depth - 1],
        dense[depth - 1] - dense[99], entropy, paid[order[0]], tenth,
        tenth - paid[order[10]], mean, deviation, max(paid[half:]) - tenth,
        sum(i >= half for i in order[:10]) / 10.0,
        len(set(earlier[:10]).intersection(order[:10])) / 10.0,
    )
    require(all(isfinite(v) for v in features), "PrefixRisk feature arithmetic overflow")
    return features


def stage_probability(dense, paid):
    features = stage_features(dense, paid)
    model = boost_models()[DEPTHS.index(len(paid))]
    value = model["bias"]
    for tree in model["trees"]:
        node = tree[0]
        while not node["leaf"]:
            branch = "left" if features[node["feature"]] <= node["split"] else "right"
            node = tree[node[branch]]
        value += node["value"]
    if value >= 0:
        return 1 / (1 + exp(-value))
    exponential = exp(value)
    return exponential / (1 + exponential)


def should_stop(probability, threshold):
    return probability <= threshold


def prefix_exit(dense, paid, threshold, cap):
    """Return the attempted target, legal paid count, and incomplete status."""
    used = 0
    for target in DEPTHS:
        while used < target:
            size = min(32, target - used)
            if cap - used < size:
                return target, used, True
            require(len(paid) >= used + size,
                    f"wrong PrefixRisk stage decision at depth {used}: "
                    f"expected a {size}-pair batch toward {target}")
            used += size
        if target == 100 or (threshold >= 0 and should_stop(stage_probability(dense, paid[:used]), threshold)):
            return target, used, False
    raise AssertionError("PrefixRisk has no final stage")
