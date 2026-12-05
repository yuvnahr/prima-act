from prima_act._vendor.runtime import Source, greedy, utility_scores
from prima_act.benchmarks.packing import candidates


def test_balanced_candidates_retain_a_dispersed_chain_at_the_same_cap():
    three = [
        Source("S0", "major", "1", " ".join(f"Other facts {i}." for i in range(13))),
        Source("S1", "chain", "1", "First anchor. Correction changes the anchor."),
        Source("S2", "tail", "1", "Second anchor.")
    ]
    old, _ = candidates(three)
    ranked, _ = candidates(three, "rank-only-v1")
    balanced, graph = candidates(three, "source-balanced-v1")
    assert len(old) == len(ranked) == len(balanced) == 10
    assert {row.source for row in old + ranked} == {0}
    assert {row.source for row in balanced} == {0, 1, 2}
    before, after = [atom for atom in balanced if atom.source == 1]
    assert graph[before.key] == {after.key} and graph[after.key] == {before.key}
    result = greedy("Which anchor changes?", three, balanced, graph,
                    utility_scores("Which anchor changes?", three, balanced), 256,
                    lambda prompt: len(prompt.split()), "closure")
    assert {row["source_id"] for row in result["records"]} == {"chain", "tail"}
