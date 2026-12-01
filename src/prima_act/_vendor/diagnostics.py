"""Exhaustive and scalable evidence diagnostics; annotations are evaluation-only."""
from collections import OrderedDict
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json

from .runtime import (COALESCED_PACKINGS, PACKING_MODES, Source, Atom, prepare, pack,
                     prepare_packer, verify, closure, prompt, validate_atoms)


class PromptCounter:
    """Cache full prompts only under an explicitly deterministic counter.

    Isolated JSON objects require stable tokenization across braces and a
    one-token comma between adjacent objects.
    """

    def __init__(self, count, identity, *, deterministic=False, max_cached_prompts=None,
                 isolated_json_objects=False):
        self.count = count
        self.identity = identity
        self.deterministic = deterministic
        self.isolated_json_objects = isolated_json_objects
        if max_cached_prompts is not None:
            _check_limit(max_cached_prompts, 'max_cached_prompts')
        self.max_cached_prompts = max_cached_prompts
        self.cache = {} if max_cached_prompts is None else OrderedDict()
        self.calls = self.hits = 0

    def __call__(self, text):
        if self.deterministic and text in self.cache:
            self.hits += 1
            return self.cache[text]
        result = self.count(text)
        if type(result) is not int or result < 0:
            raise ValueError('counter must return a nonnegative integer')
        self.calls += 1
        if self.deterministic:
            self.cache[text] = result
            if self.max_cached_prompts is not None and len(self.cache) > self.max_cached_prompts:
                self.cache.popitem(last=False)
        return result


def _check_packing(packing):
    if packing not in PACKING_MODES:
        raise ValueError('unknown packing')


def materialize(sources, atoms, keys, packing):
    _check_packing(packing)
    records = pack(sources, atoms, keys, packing=packing)
    return _pack_wire(records, packing)


def _pack_wire(records, packing):
    if packing not in ('shared_metadata', 'hybrid'):
        return records, records
    # Canonical records keep full provenance; the wire transmits it once per source.
    metadata = []
    compact = []
    refs = {}
    for rec in records:
        identity = (rec['source_id'], rec['version'], rec['sha256'])
        if identity not in refs:
            refs[identity] = len(metadata)
            metadata.append(dict(source_id=identity[0], version=identity[1], sha256=identity[2]))
        compact.append(dict(label=rec['label'], source=refs[identity], start=rec['start'],
                            end=rec['end'], text=rec['text']))
    return dict(sources=metadata, records=compact), records


def _wire_renderer(sources, atoms, packing):
    _check_packing(packing)
    render_records = prepare_packer(sources, atoms)
    return lambda keys: _pack_wire(render_records(keys, packing=packing), packing)


def coordinate_support(records, sources, atoms, required):
    """Independent coverage of verified rendered coordinates, including whitespace."""
    verify(records, sources)
    covered = set()
    for rec in records:
        for s, source in enumerate(sources):
            if (rec['source_id'], rec['version']) == (source.source_id, source.version):
                covered.update((s, i) for i in range(rec['start'], rec['end']))
    gold = {(atoms[k].source, i) for k in required
            for i in range(atoms[k].start, atoms[k].end)}
    return len(gold & covered), len(gold)


@dataclass(frozen=True)
class Subset:
    mask: int
    tokens: int
    utility: int
    atom_support: int
    coordinate_support: int


def selection_inputs(case, *, max_atoms=None):
    """Read and validate the case fields available to a runtime selector."""
    if 'atoms' in case:
        sources = [Source(**s) for s in case['sources']]
        atoms = [Atom(**a) for a in case['atoms']]
        graph = {int(k): set(v) for k, v in case['graph'].items()}
        scores = case['scores']
    else:
        sources, atoms, graph, scores = prepare(case)
    # Valid coordinates are universal; source order/nonoverlap belongs only to
    # the built-in packer. Custom serializers can support reordered/overlapping atoms.
    validate_atoms(sources, atoms, ordered=False)
    n = len(atoms)
    if max_atoms is not None and n > max_atoms:
        raise ValueError(f'pilot exhaustive cap is {max_atoms} atoms; no silent truncation')
    if len(scores) != n or any(type(s) is not int or s < 0 for s in scores):
        raise ValueError('need one nonnegative integer score per atom')
    atom_keys = set(range(n))
    if set(graph) != atom_keys or any(not v <= atom_keys for v in graph.values()):
        raise ValueError('invalid graph')
    return sources, atoms, graph, scores


def inputs(case, annotation, *, max_atoms=16):
    sources, atoms, graph, scores = selection_inputs(case, max_atoms=max_atoms)
    required = set(annotation['required'])
    if any(type(k) is not int or not 0 <= k < len(atoms) for k in required):
        raise ValueError('invalid required atom')
    if 'source_sha256' in annotation:
        if len(sources) != 1 or hashlib.sha256(sources[0].text.encode()).hexdigest() != annotation['source_sha256']:
            raise ValueError('stale annotation')
    return sources, atoms, graph, scores, required


def enumerate_subsets(case, annotation, counter, packing, *, packer=None):
    """Custom packer returns (wire object, canonical verified records).

    The built-in order contract is deliberately not imposed on custom packers.
    A table is scoped to these fixed inputs and serialization, and is reused for
    every graph/budget. No pruning assumes monotone prompt costs.
    """
    sources, atoms, graph, scores, required = inputs(case, annotation)
    render = packer or (lambda keys: materialize(sources, atoms, keys, packing))
    rows = []
    total_coordinates = 0
    for mask in range(1 << len(atoms)):
        keys = {k for k in range(len(atoms)) if mask >> k & 1}
        wire, records = render(keys)
        retained, total_coordinates = coordinate_support(records, sources, atoms, required)
        rows.append(Subset(mask, counter(prompt(case['query'], wire)),
                           sum(scores[k] for k in keys), len(keys & required), retained))
    return rows, graph, required, total_coordinates


def is_complete(row, required_count, coordinates):
    return row.atom_support == required_count and row.coordinate_support == coordinates


def greedy_row(rows, graph, budget):
    """Archived greedy policy: ratio, gain, then lowest index. Exact fractions."""
    current = rows[0]
    # Preserve the actual archived early-overflow behavior, even for custom costs.
    if current.tokens > budget:
        return None
    bundles = [sum(1 << k for k in closure({i}, graph)) for i in range(len(graph))]
    while True:
        options = []
        for i, bundle in enumerate(bundles):
            if current.mask >> i & 1:
                continue
            candidate = rows[current.mask | bundle]
            gain = candidate.utility - current.utility
            if candidate.tokens <= budget and gain > 0:
                options.append((Fraction(gain, max(1, candidate.tokens - current.tokens)),
                                gain, -i, candidate))
        if not options:
            return current
        current = max(options, key=lambda o: o[:3])[3]


def diagnose(rows, graph, budget, required_count, coordinates):
    if type(budget) is not int or budget < 0:
        raise ValueError('budget must be a nonnegative integer')
    n = len(graph)
    if set(graph) != set(range(n)) or any(not set(v) <= set(range(n)) for v in graph.values()):
        raise ValueError('invalid graph')
    if len(rows) != 1 << n or any(r.mask != i for i, r in enumerate(rows)):
        raise ValueError('table must enumerate every mask in order')
    feasible = [r for r in rows if r.tokens <= budget]
    closed = [r for r in feasible if all(not (r.mask >> k & 1) or
              all(r.mask >> j & 1 for j in graph[k]) for k in graph)]
    best = max((r.utility for r in closed), default=None)
    ties = [r for r in closed if r.utility == best]
    complete = lambda r: is_complete(r, required_count, coordinates)
    witness = next((r for r in closed if complete(r)), None)
    optimal_witness = next((r for r in ties if complete(r)), None)
    representative = min(ties, key=lambda r: (r.tokens, r.mask)) if ties else None
    chosen = greedy_row(rows, graph, budget)
    def describe(r):
        if r is None:
            return None
        return dict(mask=r.mask, selected=[i for i in graph if r.mask >> i & 1],
                    tokens=r.tokens, utility=r.utility, atom_support=r.atom_support,
                    coordinate_support=r.coordinate_support, complete=complete(r))
    atom_min = min((r.atom_support for r in ties), default=None)
    atom_max = max((r.atom_support for r in ties), default=None)
    coord_min = min((r.coordinate_support for r in ties), default=None)
    coord_max = max((r.coordinate_support for r in ties), default=None)
    unrestricted = any(complete(r) for r in feasible)
    closed_complete = witness is not None
    all_optimal = bool(ties) and all(complete(r) for r in ties)
    any_optimal = optimal_witness is not None
    failures = []
    if not unrestricted:
        failures.append('representation')
    if unrestricted and not closed_complete:
        failures.append('graph_restriction')
    if closed_complete and not any_optimal:
        failures.append('objective_mismatch')
    if any_optimal and not all_optimal:
        failures.append('mixed_optimal_ties')
    if chosen is None or not complete(chosen):
        if all_optimal:
            failures.append('greedy_search')
        if chosen is not None and best is not None and chosen.utility < best:
            failures.append('greedy_utility_gap')
    return dict(budget=budget, feasible_count=len(feasible), closed_feasible_count=len(closed),
                required_atoms=required_count, required_coordinates=coordinates,
                unrestricted_complete=unrestricted, closed_complete=closed_complete,
                best_utility=best, optimal_ties=len(ties), optimal_atom_min=atom_min,
                optimal_atom_max=atom_max, optimal_coordinate_min=coord_min,
                optimal_coordinate_max=coord_max, optimal_complete_min=all_optimal,
                optimal_complete_max=any_optimal, greedy=describe(chosen),
                complete_witness=describe(witness), optimal_complete_witness=describe(optimal_witness),
                optimal_representative=describe(representative),
                failures=failures)
