"""Bounded selection of evidence candidates before the existing token packer."""

from itertools import groupby, zip_longest

from .._vendor.runtime import Atom, atomize, graph_for
from ..wire import require


CANDIDATE_LIMIT = 10
ORDERS = {"rank-only-v1", "source-balanced-v1"}


def candidates(sources, order=None):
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
