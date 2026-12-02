"""Paid reranking on real ranked pools, with fixed and adaptive controls."""
from math import isfinite
from random import Random

from .._vendor.probe_policy import BM25Index, words
from ..prefix_replay import should_stop, stage_probability
from ..wire import require

FIXED = {"fixed32": 32, "fixed64": 64, "fixed68": 68, "full100": 100}
POLICIES = (*FIXED, "prefix", "probe68", "random68")


def rerank(dense, ids, policy, cap, score, *, tail=(), seed=17, charged=lambda batch: None):
    """The scorer receives only purchased positions. Keep every physical batch."""
    require(len(ids) == len(dense) == len(set(ids)) == 100, "100 unique real dense candidates required")
    require(all(isfinite(v) for v in dense) and all(a >= b for a, b in zip(dense, dense[1:])),
            "dense scores must be finite and ranked")
    require(policy in POLICIES and type(cap) is int and cap >= 0, "invalid reranking policy or pair cap")
    if policy == "random68":
        tail = Random(seed).sample(range(64, 100), 4)
    if policy in {"probe68", "random68"}:
        require(len(tail) == len(set(tail)) == 4 and all(type(i) is int and 64 <= i < 100 for i in tail),
                "tail policy needs four distinct tail positions")
    target = FIXED.get(policy, 100 if policy == "prefix" else 68)
    positions = list(range(target))
    if policy in {"probe68", "random68"}:
        positions[64:] = tail
    logits, paid, batches, decisions = [], [], [], []
    for begin in range(0, target, 32):
        batch = positions[begin:begin + 32]
        if len(paid) + len(batch) > cap:
            break
        charged(batch)
        scores = list(score(batch))
        require(len(scores) == len(batch) and all(isfinite(value) for value in scores), "invalid paid reranker scores")
        batches.append(batch)
        paid.extend(batch)
        logits.extend(scores)
        if policy == "prefix" and len(paid) in (32, 64):
            probability = stage_probability(dense, logits)
            decisions.append(dict(depth=len(paid), probability=probability))
            if should_stop(probability, 0.30):
                target = len(paid)
                break
    ranking = sorted(zip(paid, logits, strict=True), key=lambda item: (-item[1], ids[item[0]]))[:10]
    return dict(pairs=len(paid), target=target, incomplete=len(paid) != target, positions=paid, logits=logits,
                batches=batches, decisions=decisions, ranking=[ids[i] for i, _ in ranking])


class Lexical:
    def __init__(self, records):
        self.index = BM25Index(records)
        self.keys = [(record["source_id"], record["revision"]) for record in records]
        self.positions = {key: i for i, key in enumerate(self.keys)}
        require(len(self.positions) == len(records), "duplicate lexical index revision")
        self.postings = {}
        for i, counts in enumerate(self.index.counts):
            for term, count in counts.items():
                norm = 1.2 * (0.25 + 0.75 * self.index.lengths[i] / 150)
                self.postings.setdefault(term, []).append((i, self.index.idf[term] * count * 2.2 / (count + norm)))

    def rank(self, question, k=100):
        scores = {}
        for term in sorted(set(words(question))):
            for i, score in self.postings.get(term, ()):
                scores[i] = scores.get(i, 0.0) + score
        return sorted(self.keys, key=lambda key: (-scores.get(self.positions[key], 0), key))[:k]

    def tail(self, question, pool):
        return self.index.select(question, [self.positions[key] for key in pool], 4)


def reciprocal_rank(dense, lexical, k=10):
    scores = {}
    for ranking in (dense, lexical):
        for position, key in enumerate(ranking, 1):
            scores[key] = scores.get(key, 0) + 1 / (60 + position)
    return sorted(scores, key=lambda key: (-scores[key], key))[:k]
