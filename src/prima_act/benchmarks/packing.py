"""Bounded selection of evidence candidates before the existing token packer."""

from itertools import groupby, zip_longest

from .._vendor.runtime import Atom, atomize, graph_for, greedy, prepare_packer, prompt, utility_scores, verify
from ..wire import require


CANDIDATE_LIMIT = 10
ORDERS = {"rank-only-v1", "source-balanced-v1"}
RANKED_CONTEXT = "ranked-context-v1"


def candidates(sources, order=None, *, method="closure"):
    if method == RANKED_CONTEXT:
        require(order is None, "ranked context uses full retrieved passages")
        indices = [i for i, source in enumerate(sources) if source.text.strip()]
        return ([Atom(key, i, 0, len(sources[i].text)) for key, i in enumerate(indices)],
                {key: set() for key in range(len(indices))})
    atoms = atomize(sources)
    if order is None:
        kept = atoms[:CANDIDATE_LIMIT]
        return kept, graph_for(sources, kept)
    require(order in ORDERS, "unknown packing candidate order")
    graph = graph_for(sources, atoms)
    by_source = [list(group)[:CANDIDATE_LIMIT] for _, group in groupby(atoms, key=lambda atom: atom.source)]
    if order == "source-balanced-v1":
        ranked = (atom for level in zip_longest(*by_source) for atom in level if atom is not None)
    else:
        ranked = (atom for group in by_source for atom in group)
    kept = set()
    for atom in ranked:
        remaining = CANDIDATE_LIMIT - len(kept)
        if not remaining:
            break
        todo, add = [atom.key], set()
        while todo and len(add) <= remaining:
            key = todo.pop()
            if key not in kept and key not in add:
                add.add(key)
                todo.extend(graph[key])
        if len(add) <= remaining:
            kept.update(add)
    indices = {old: i for i, old in enumerate(sorted(kept))}
    return ([Atom(i, atoms[key].source, atoms[key].start, atoms[key].end) for key, i in indices.items()],
            {i: {indices[parent] for parent in graph[key]} for key, i in indices.items()})


def utilities(query, sources, atoms, method):
    return [0] * len(atoms) if method == RANKED_CONTEXT else utility_scores(query, sources, atoms)


def select(query, sources, atoms, graph, utility, budget, count, method):
    if method != RANKED_CONTEXT:
        return greedy(query, sources, atoms, graph, utility, budget, count, method)
    materialize = prepare_packer(sources, atoms)
    selected, records = [], []
    text = prompt(query, records)
    tokens = count(text)
    if tokens > budget:
        return dict(prompt=None, records=[], selected=[], tokens=0, status="base_prompt_overflow", count_calls=1)
    for atom in atoms:
        proposed = materialize([*selected, atom.key])
        proposed_text = prompt(query, proposed)
        proposed_tokens = count(proposed_text)
        if proposed_tokens <= budget:
            selected.append(atom.key)
            records, text, tokens = proposed, proposed_text, proposed_tokens
    verify(records, sources)
    return dict(prompt=text, records=records, selected=selected, tokens=tokens, count_calls=len(atoms) + 1,
                status="selected_unverified" if selected else "no_support_fits")
