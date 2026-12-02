"""BEIR ranking, HotpotQA evidence survival and paired verifier experiments."""
from collections import Counter, defaultdict
from itertools import combinations
from math import log2
from pathlib import Path
from time import perf_counter_ns
from zipfile import ZipFile

from .._vendor.runtime import Source, atomize, graph_for, prepare_packer, utility_scores
from .._vendor.selector import closure, prompt
from ..wire import digest, encode, read_json, require
from .data import citation, connected_groups, normalize, source, write_json
from .pilot import quantile
from .retrieval import FIXED, Lexical, reciprocal_rank, rerank
from .scoring import coordinates
from .serve import ARMS, INSTRUCTION, LIMITS


def beir_inputs(path, name):
    with ZipFile(path) as archive:
        def records(filename):
            with archive.open(f"{name}/{filename}") as stream:
                return [read_json(line) for line in stream]
        documents = records("corpus.jsonl")
        queries = records("queries.jsonl")
        qrels = defaultdict(dict)
        with archive.open(f"{name}/qrels/test.tsv") as stream:
            header, *judgments = (line.decode("utf-8").strip().split("\t") for line in stream)
        require(header == ["query-id", "corpus-id", "score"], "unexpected BEIR qrels format")
        for query, doc, score in judgments:
            require(doc not in qrels[query], "duplicate BEIR judgment")
            qrels[query][doc] = int(score)
    corpus = [source(row["_id"], "1", " ".join(part for part in (row.get("title"), row["text"]) if part),
                     "2000-01-01") for row in documents]
    questions = {row["_id"]: row["text"] for row in queries if row["_id"] in qrels}
    require(qrels.keys() == questions.keys(), "qrels refer to missing queries")
    ids = {row["source_id"] for row in corpus}
    require(len(ids) == len(corpus) and all(ids >= rows.keys() for rows in qrels.values()), "invalid corpus references")
    return sorted(corpus, key=lambda item: item["source_id"]), questions, qrels


def judged_metrics(ranking, judgments, k=10):
    grades = [judgments.get(key, 0) for key in ranking[:k]]
    positive = sum(value > 0 for value in judgments.values())
    def dcg(values):
        return sum(grade / log2(rank + 2) for rank, grade in enumerate(values))
    ideal = dcg(sorted(judgments.values(), reverse=True)[:k])
    return dict(recall=sum(grade > 0 for grade in grades) / positive if positive else 0,
                ndcg=dcg(grades) / ideal if ideal else 0,
                mrr=next((1 / i for i, grade in enumerate(grades, 1) if grade > 0), 0))


def retrieval_panel(records, queries, qrels, worker, out, *, matched="fixed64", live_stride=10):
    require(matched in FIXED and len(records) >= 100, "invalid matched depth or corpus")
    out.mkdir(parents=True)
    index = Lexical(records)
    by_key = {(r["source_id"], r["revision"]): r for r in records}
    policies = (*FIXED, "prefix", "probe68", "random68")
    runs = {name: [] for name in (*policies, "dense", "bm25", "rrf", "depth_matched", "dense_tail")}
    rows, live = [], []
    with (out / "logits.jsonl").open("xb") as cache:
        for ordinal, (query_id, question) in enumerate(sorted(queries.items())):
            started = perf_counter_ns()
            dense_rows = worker.rank(question, records, 100)
            dense_ns = perf_counter_ns() - started
            pool = [index.keys[i] for i, _ in dense_rows]
            dense = [value for _, value in dense_rows]
            raw = worker.rerank(question, [by_key[key]["text"] for key in pool])
            require(len(raw) == 100, "incomplete cached reranker logits")
            tail = index.tail(question, pool)
            cache.write(encode(dict(query=query_id, pool=pool, dense=dense, logits=raw, tail=tail)) + b"\n")
            rankings = {}
            paid = {}
            for policy in policies:
                replay = rerank(dense, pool, policy, 100, lambda batch: [raw[i] for i in batch], tail=tail)
                rankings[policy], paid[policy] = replay["ranking"], replay["pairs"]
                if policy == "prefix" and replay["pairs"] < 100:
                    tampered = raw[:replay["pairs"]] + [1_000_000.0] * (100 - replay["pairs"])
                    require(rerank(dense, pool, policy, 100, lambda batch: [tampered[i] for i in batch]) == replay,
                            "unpaid scores changed PrefixRisk")
                if live_stride > 0 and ordinal % live_stride == 0:
                    start = perf_counter_ns()
                    live_tail = index.tail(question, pool) if policy == "probe68" else tail
                    observed = rerank(dense, pool, policy, 100,
                                      lambda batch: worker.rerank(question, [by_key[pool[i]]["text"] for i in batch]),
                                      tail=live_tail)
                    live.append(dict(query=query_id, arm=policy, pairs=observed["pairs"], dense_ns=dense_ns,
                                     rerank_and_tail_ns=perf_counter_ns() - start, replay_equal=observed == replay))
            lexical = index.rank(question)
            rankings.update(dense=pool[:10], bm25=lexical[:10], rrf=reciprocal_rank(pool, lexical),
                            depth_matched=rankings[matched], dense_tail=rankings["fixed68"])
            paid.update(depth_matched=paid[matched], dense_tail=paid["fixed68"])
            truth = qrels[query_id]
            metrics = {}
            for policy, ranking in rankings.items():
                docs = [key[0] for key in ranking]
                metrics[policy] = judged_metrics(docs, truth) | {"pairs": paid.get(policy, 0)}
                runs[policy].extend(f"{query_id} Q0 {doc} {rank} {len(docs) - rank + 1} {policy}\n"
                                    for rank, doc in enumerate(docs, 1))
            rows.append(dict(query=query_id, positives=sum(v > 0 for v in truth.values()),
                             pool_recall=judged_metrics([key[0] for key in pool], truth, 100)["recall"],
                             first_relevant=next((i for i, key in enumerate(pool, 1) if truth.get(key[0], 0) > 0), None),
                             length=len(question.split()), metrics=metrics))
    for name, lines in runs.items():
        (out / f"{name}.trec").write_text("".join(lines), encoding="utf-8")
    metrics_summary = {}
    for policy in runs:
        observations = [row["metrics"][policy] for row in rows]
        times = [row["dense_ns"] + row["rerank_and_tail_ns"] for row in live if row["arm"] == policy]
        metrics_summary[policy] = {key: sum(row[key] for row in observations) / len(rows)
                                   for key in ("recall", "ndcg", "mrr", "pairs")}
        metrics_summary[policy].update(regressions=sum(
            any(row["metrics"][policy][metric] < row["metrics"]["full100"][metric] for metric in ("recall", "ndcg"))
            for row in rows), p50_live_ns=quantile(times, 0.50) if times else None,
            p95_live_ns=quantile(times, 0.95) if times else None)
    receipt = dict(queries=len(rows), corpus=len(records), unjudged="zero_gain", fixtures=metrics_summary,
                   cached_sha256=digest((out / "logits.jsonl").read_bytes()), live=live, rows=rows)
    write_json(out / "receipt.json", receipt)
    return receipt


def hotpot_inputs(item):
    records, sentence_map = [], {}
    for title, sentences in item["context"]:
        require(title not in sentence_map and all(isinstance(sentence, str) for sentence in sentences),
                "invalid Hotpot context title or sentence")
        record = source(title, "1", "".join(sentences), "2018-01-01")
        offset = 0
        sentence_map[title] = []
        for sentence in sentences:
            end = offset + len(sentence)
            sentence_map[title].append(citation(record, offset, end) if end > offset else None)
            offset = end
        records.append(record)
    support = [sentence_map[title][index] for title, index in item["supporting_facts"]]
    require(support and all(support), "unsupported Hotpot gold offsets")
    return records, sentence_map, support


def hotpot_metrics(answer, supports, item):
    import re
    import string
    def tokens(text):
        text = text.lower().translate(str.maketrans("", "", string.punctuation))
        return re.sub(r"\b(a|an|the)\b", " ", text).split()
    def f1(precision, recall):
        return 2 * precision * recall / (precision + recall) if precision + recall else 0
    a, b = tokens(answer), tokens(item["answer"])
    overlap = sum((Counter(a) & Counter(b)).values())
    p, r = (overlap / len(a) if a else 0), (overlap / len(b) if b else 0)
    if a != b and (a in (["yes"], ["no"], ["noanswer"]) or b in (["yes"], ["no"], ["noanswer"])):
        p = r = 0
    expected = {tuple(value) for value in item["supporting_facts"]}
    shared = len(supports & expected)
    sp, sr = (shared / len(supports) if supports else 0), (shared / len(expected) if expected else 0)
    return dict(em=int(a == b), f1=f1(p, r), sp_em=int(supports == expected), sp_f1=f1(sp, sr),
                joint_em=int(a == b and supports == expected), joint_f1=f1(p * sp, r * sr))


def exact_packing(question, sources, atoms, graph, utilities, count, cap, required, *, packing="per_atom"):
    require(len(atoms) <= 16, "exact packing requires a bounded atom pool")
    pack = prepare_packer(sources, atoms)
    best, unrestricted, feasible = None, False, False
    for size in range(len(atoms) + 1):
        for selected in combinations(range(len(atoms)), size):
            material = pack(selected, packing=packing)
            tokens = count(prompt(question, material))
            if tokens > cap:
                continue
            cited = [dict(span, revision=span["version"]) for span in material]
            includes = required <= coordinates(cited)
            unrestricted |= includes
            if closure(selected, graph) != set(selected):
                continue
            feasible |= includes
            candidate = (sum(utilities[i] for i in selected), -tokens, tuple(-i for i in selected))
            if best is None or candidate > best:
                best = candidate
    return dict(unrestricted=unrestricted, closed=feasible, optimum=best)


def verifier_case(case, serving, caps, out, *, question, records, labels):
    """Replay fixed proposals. Offline labels only join the recorded decisions."""
    candidates = case["candidates"]
    require(len(candidates) == len(labels) == 2 and all(type(value) is bool for value in labels),
            "verifier mechanism needs a pair of independently labeled proposals")
    runs = {}
    for name, chosen, recheck in (("ordinary", candidates, False), ("incumbent", candidates[:1], False),
                                  ("recheck", candidates, True), ("sham", candidates, True)):
        final, receipt = serving.confirm(question, chosen, records, {"recheck": recheck}, caps, case.get("diagnostic_tape", []))
        if name == "sham":
            final = runs["ordinary"]["artifact"]
        final_correct = labels[candidates.index(final)] if final in candidates else None
        runs[name] = dict(artifact=final, confirmation=receipt, incumbent_correct=labels[0], final_correct=final_correct,
                          transition=f"{'correct' if labels[0] else 'faulty'}_to_"
                                     f"{'unpublished' if final_correct is None else 'correct' if final_correct else 'wrong'}")
    if out:
        write_json(out, runs)
    return runs


def hotpot_panel(raw, out, serving, *, count=200, external=(), exact_limit=10):
    """Keep the native distractor corpus and blind expansion as distinct tracks."""
    out.mkdir(parents=True)
    raw_rows = read_json(Path(raw).read_bytes())
    require(len({row["_id"] for row in raw_rows}) == len(raw_rows), "duplicate Hotpot question ID")
    by_id, expansion, census = {}, {}, Counter()
    for item in raw_rows:
        try:
            records, sentences, support = hotpot_inputs(item)
        except (KeyError, TypeError, ValueError, IndexError):
            census["malformed_offsets"] += 1
            continue
        key = item["_id"]
        if {key, *(record["source_id"] for record in records)}.intersection(external):
            census["prior_exposure"] += 1
            continue
        by_id[key] = item, records, sentences, support
        for record in records:
            expansion.setdefault(record["source_id"], record)
    groups = connected_groups(list(by_id), ((key, ["p:" + normalize(item["question"]),
                              *("t:" + record["source_id"] for record in records)])
                             for key, (item, records, _, _) in by_id.items()))
    ordered = sorted(by_id, key=lambda key: (digest(encode([17, groups[key], key])), key))
    selected = ordered[:count]
    require(len(selected) == count, "Hotpot eligible cohort smaller than registered count")
    census["eligible"] = len(ordered)
    census["independent_groups_selected"] = len({groups[key] for key in selected})
    write_json(out / "census.json", dict(counts=dict(census), grouped=groups, offered=selected,
                                        external_registry_supplied=bool(external)))
    predictions = {track: {"answer": {}, "sp": {}} for track in ("native", "expanded")}
    results = []
    for key in selected:
        item, records, sentences, support = by_id[key]
        contextual = {(r["source_id"], r["revision"]): r for r in records}
        extras = sorted(expansion, key=lambda title: digest(encode([17, key, title])))
        expanded = contextual | {(title, "1"): expansion[title] for title in extras[:300] if (title, "1") not in contextual}
        question = item["question"]
        demand = dict(id=key, question=question)
        required = coordinates(support)
        for track, corpus, policy in (("native", contextual, "native_dense"), ("expanded", expanded, "prefix")):
            attempts = {}
            for packing in ("closure", "sentence", "coalesced"):
                attempts[packing] = serving.attempt(demand, corpus, 0, ARMS["C"] | {"retrieval": policy, "packing": packing},
                                                   LIMITS, Counter())
            attempt = attempts["closure"]
            approved = attempt["approved"]
            covered = coordinates(approved["citations"]) if approved else set()
            supports = {(title, index) for title, offsets in sentences.items() for index, span in enumerate(offsets)
                        if span is not None and coordinates([span]) <= covered}
            answer = approved["answer"] if approved else ""
            metrics = hotpot_metrics(answer, supports, item)
            predictions[track]["answer"][key] = answer
            predictions[track]["sp"][key] = sorted(supports)
            diagnostic = {}
            ranking = attempt.get("ranking", [])
            sources = [Source(f"S{i}", ref[0], ref[1], corpus[ref]["text"]) for i, ref in enumerate(ranking)]
            atoms = atomize(sources)[:exact_limit]
            graph = graph_for(sources, atoms)
            utilities = utility_scores(question, sources, atoms)
            if sources:
                for packing in ("per_atom", "coalesced", "shared_metadata"):
                    diagnostic[packing] = exact_packing(question, sources, atoms, graph, utilities, serving.count,
                                                        LIMITS["prompt_tokens"], required, packing=packing)
            retrieval_coordinates = coordinates([citation(corpus[ref]) for ref in ranking])
            results.append(dict(id=key, group=groups[key], track=track, attempts=attempts, metrics=metrics,
                                required_coordinates=len(required), retrieved_coordinates=len(required & retrieval_coordinates),
                                packed_coordinates=len(required & coordinates(attempt.get("packed_records", []))),
                                cited_coordinates=len(required & covered), diagnostics=diagnostic,
                                strict_success=bool(approved) and bool(metrics["em"]) and required <= covered))
    for name, value in predictions.items():
        write_json(out / f"{name}.predictions.json", value)
    write_json(out / "gold-subset.json", [by_id[key][0] for key in selected])
    results_summary = {track: {metric: sum(row["metrics"][metric] for row in results if row["track"] == track) / count
                               for metric in ("em", "f1", "sp_em", "sp_f1", "joint_em", "joint_f1")}
                       for track in predictions}
    for track in predictions:
        results_summary[track]["strict_successes"] = sum(row["strict_success"] for row in results if row["track"] == track)
    receipt = dict(offered=count, metrics=results_summary, rows=results)
    write_json(out / "receipt.json", receipt)
    return receipt


def correction_panel(prepared, out, serving, *, count=200, natural_path=None):
    out.mkdir(parents=True)
    cases = read_json((prepared / "development.public.json").read_bytes())["units"]
    deduplicated = {case["group"]: case for case in sorted(cases, key=lambda item: digest(encode(item["id"])), reverse=True)}
    rows = []
    confirm_caps = {key: LIMITS[key] for key in ("work", "applications", "verifications", "primitives", "bytes")}
    for unit in list(deduplicated.values())[:count]:
        initial, edit = unit["initial"], unit["edit"]
        claim = initial["text"]
        supporting = citation(initial)
        records = {(initial["source_id"], initial["revision"]): initial}
        correct = dict(request=unit["id"], frontier=0, answer=claim.split(" | ")[-1], claims=[claim], citations=[supporting])
        variants = dict(wrong_answer=correct | {"answer": edit["text"].split(" | ")[-1]},
                        wrong_version=correct | {"citations": [citation(edit)]},
                        missing_support=correct | {"citations": []},
                        contradicted=correct | {"claims": [edit["text"]]},
                        correct_alternative=correct | {"claims": [claim + "."]})
        for name, modified in variants.items():
            candidates = [modified, correct]
            runs = verifier_case(dict(candidates=candidates, diagnostic_tape=[False]), serving, confirm_caps, None,
                                 question=unit["question"], records=records, labels=[name == "correct_alternative", True])
            rows.append(dict(id=unit["id"], group=unit["group"], perturbation=name, runs=runs))
    if natural_path:
        natural = read_json(Path(natural_path).read_bytes())
        require(len({row["id"] for row in natural}) == len(natural), "duplicate adjudicated natural candidate set")
        for case in natural:
            require(case.get("provenance"), "natural candidates need frozen blinded label provenance")
            records = {(row["source_id"], row["revision"]): row for row in case["records"]}
            result = verifier_case(case, serving, confirm_caps, None, question=case["question"], records=records,
                                   labels=case["correct"])
            rows.append(dict(id=case["id"], group=case["group"], perturbation="natural", runs=result))
    require(rows, "no controlled correction cases")
    totals = {}
    for arm in ("ordinary", "incumbent", "recheck", "sham"):
        result = [row["runs"][arm] for row in rows]
        transitions = Counter(row["transition"] for row in result)
        correct = sum(row["incumbent_correct"] for row in result)
        resources = Counter()
        for row in result:
            resources.update(row["confirmation"]["used"])
        totals[arm] = dict(transitions=dict(transitions), correct_starts=correct, faulty_starts=len(result) - correct,
                           harm=transitions["correct_to_wrong"] / correct if correct else None,
                           repair=transitions["faulty_to_correct"] / (len(result) - correct) if correct < len(result) else None,
                           used=dict(resources))
    receipt = dict(cases=len(rows), natural_cases=sum(row["perturbation"] == "natural" for row in rows),
                   totals=totals, rows=rows)
    write_json(out / "receipt.json", receipt)
    return receipt
