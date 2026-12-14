"""BEIR ranking, HotpotQA evidence survival and paired verifier experiments."""
from collections import Counter, defaultdict
from itertools import combinations
from math import log2
from os import fsync
from pathlib import Path
from random import Random
from time import perf_counter_ns
from zipfile import ZipFile

from .._vendor.diagnostics import _wire_renderer
from .._vendor.runtime import Source, atomize, graph_for, utility_scores
from .._vendor.selector import closure, prompt
from ..evidence import count as flan_count
from ..wire import digest, encode, read_json, require
from .cells import audit_inference, seal
from .data import citation, connected_groups, file_hash, normalize, source, validate_source, write_json
from .pilot import quantile, wiki_labels
from .replay import NS, run_trace
from .retrieval import FIXED, Lexical, reciprocal_rank, rerank, words
from .scoring import coordinates
from .serve import ARMS, INSTRUCTION, LIMITS
from .trace_audit import audit_trace


def beir_corpus(archive, name):
    with archive.open(f"{name}/corpus.jsonl") as stream:
        return [source(row["_id"], "1", " ".join(part for part in (row.get("title"), row["text"]) if part),
                       "2000-01-01") for row in map(read_json, stream)]


def beir_judgments(path, name, split, selected, ids):
    qrels = defaultdict(dict)
    with ZipFile(path) as archive, archive.open(f"{name}/qrels/{split}.tsv") as stream:
        require(next(stream).decode("utf-8").strip().split("\t") == ["query-id", "corpus-id", "score"],
                "unexpected BEIR qrels format")
        for line in stream:
            query, doc, score = line.decode("utf-8").strip().split("\t")
            if query in selected:
                require(doc in ids and doc not in qrels[query], "invalid or duplicate BEIR judgment")
                qrels[query][doc] = int(score)
    require(qrels.keys() == selected, "incomplete BEIR judgment coverage")
    return qrels


def beir_inputs(path, name, *, split="test", defer_qrels=False, selected_ids=None, expected_sha256=None):
    require(split in {"test", "train"}, "unsupported BEIR split")
    source_sha = file_hash(path) if defer_qrels or expected_sha256 else None
    require(expected_sha256 is None or source_sha == expected_sha256, "BEIR source changed after cohort approval")
    with ZipFile(path) as archive:
        corpus = beir_corpus(archive, name)
        with archive.open(f"{name}/queries.jsonl") as stream:
            queries = list(map(read_json, stream))
        with archive.open(f"{name}/qrels/{split}.tsv") as stream:
            next(stream)
            members = {line.split(b"\t", 1)[0].decode("utf-8") for line in stream}
        if split == "train":
            with archive.open(f"{name}/qrels/test.tsv") as stream:
                next(stream)
                members.difference_update(line.split(b"\t", 1)[0].decode("utf-8") for line in stream)
    if selected_ids is not None:
        requested = set(selected_ids)
        require(requested and len(requested) == len(selected_ids) and requested <= members,
                "BEIR locked roster differs from the pinned split membership")
        members = requested
    questions = {row["_id"]: row["text"] for row in queries if row["_id"] in members}
    require(len({row["_id"] for row in queries}) == len(queries) and questions.keys() == members, "invalid BEIR query identities")
    ids = {row["source_id"] for row in corpus}
    require(len(ids) == len(corpus), "duplicate BEIR corpus identities")
    def qrels():
        require(source_sha is None or file_hash(path) == source_sha, "BEIR source changed before offline scoring")
        return beir_judgments(path, name, split, members, ids)

    return sorted(corpus, key=lambda item: item["source_id"]), questions, qrels if defer_qrels else qrels()


def judged_metrics(ranking, judgments, k=10):
    grades = [judgments.get(key, 0) for key in ranking[:k]]
    positive = sum(value > 0 for value in judgments.values())
    def dcg(values):
        return sum(grade / log2(rank + 2) for rank, grade in enumerate(values))
    ideal = dcg(sorted(judgments.values(), reverse=True)[:k])
    return dict(recall=sum(grade > 0 for grade in grades) / positive if positive else 0,
                ndcg=dcg(grades) / ideal if ideal else 0,
                mrr=next((1 / i for i, grade in enumerate(grades, 1) if grade > 0), 0))


BEIR_PROFILES = ("legacy-v1", "counterbalanced-v2")


def beir_arms(profile):
    arms = {name: (name, 17) for name in (*FIXED, "prefix", "probe68", "random68")}
    if profile == "counterbalanced-v2":
        arms.update({f"random68-seed{seed}": ("random68", seed) for seed in (29, 43)})
    return arms


def beir_timing_order(arms, ordinal, profile):
    order = list(arms)
    if profile == "counterbalanced-v2":
        Random(17 + ordinal // len(order)).shuffle(order)
        offset = ordinal % len(order)
        order = order[offset:] + order[:offset]
    return order


def verify_beir_capture(directory, receipt):
    cache = directory / "logits.jsonl"
    require(file_hash(cache) == receipt["cached_sha256"], "BEIR cached logits changed")
    if "inference_sha256" not in receipt:
        return None
    raw = (directory / "inference.json").read_bytes()
    capture = read_json(raw)
    require(digest(raw) == receipt["inference_sha256"] and capture["schema"] == 1
            and capture["profile"] == receipt["timing_profile"] and capture["profile"] in BEIR_PROFILES
            and capture["matched"] in FIXED and type(capture["live_stride"]) is int and capture["live_stride"] >= 0
            and capture["cached_sha256"] == receipt["cached_sha256"]
            and file_hash(directory / "public-ranking.jsonl") == capture["ranking_sha256"],
            "BEIR public inference capture changed")
    return capture


def retrieval_panel(records, queries, qrels, worker, out, *, matched="fixed64", live_stride=10, profile="legacy-v1",
                    protected_scope=None):
    from .split_progress import publish

    require(matched in FIXED and len(records) >= 100 and queries and (callable(qrels) or queries.keys() == qrels.keys())
            and profile in BEIR_PROFILES and type(live_stride) is int and live_stride >= 0,
            "invalid matched depth, corpus or query judgments")
    out.mkdir(parents=True)
    publish("indexing")
    started = perf_counter_ns()
    index = Lexical(records)
    lexical_build_ns = perf_counter_ns() - started
    started = perf_counter_ns()
    if hasattr(worker, "prepare"):
        worker.prepare(records)
    dense_build_ns = perf_counter_ns() - started
    by_key = {(r["source_id"], r["revision"]): r for r in records}
    policies = beir_arms(profile)
    capture_path = out / "public-ranking.jsonl"
    cache_path = out / "logits.jsonl"
    planned_timed = (len(queries) + live_stride - 1) // live_stride if live_stride else 0
    captured_timed = 0
    if planned_timed:
        publish("timed subsets", completed=0, total=planned_timed, unit="subsets")
    else:
        publish("capturing")
    with cache_path.open("xb") as cache, capture_path.open("xb") as capture:
        for ordinal, (query_id, question) in enumerate(sorted(queries.items())):
            print(f"Progress {ordinal + 1}/{len(queries)} {query_id}", flush=True)
            started = perf_counter_ns()
            dense_rows = worker.rank(question, records, 100)
            dense_ns = perf_counter_ns() - started
            positions = [i for i, _ in dense_rows]
            require(len(positions) == len(set(positions)) == 100
                    and all(type(i) is int and 0 <= i < len(records) for i in positions), "invalid BEIR dense pool")
            pool = [index.keys[i] for i in positions]
            dense = [value for _, value in dense_rows]
            tail = index.tail(question, pool)
            def full_scores():
                return worker.rerank(question, [by_key[key]["text"] for key in pool], details=True)

            details = full_scores() if profile == "legacy-v1" else None
            timed = []
            if live_stride > 0 and ordinal % live_stride == 0:
                for name in beir_timing_order(policies, ordinal // live_stride, profile):
                    policy, seed = policies[name]
                    start = perf_counter_ns()
                    live_tail = index.tail(question, pool) if policy == "probe68" else tail
                    observed = rerank(dense, pool, policy, 100,
                                      lambda batch: worker.rerank(question, [by_key[pool[i]]["text"] for i in batch]),
                                      tail=live_tail, seed=seed)
                    timed.append(dict(arm=name, seed=seed, rerank_and_tail_ns=perf_counter_ns() - start, receipt=observed))
            if details is None:
                details = full_scores()
            raw, lengths, cap = details["logits"], details["lengths"], details["max_length"]
            require(len(raw) == len(lengths) == 100 and type(cap) is int and cap > 0
                    and all(type(length) is int and length > 0 for length in lengths), "incomplete cached reranker evidence")
            cache.write(encode(dict(query=query_id, pool=pool, dense=dense, logits=raw, tail=tail,
                                    reranker_lengths=lengths, reranker_max_length=cap)) + b"\n")
            capture.write(encode(dict(query=query_id, dense_ns=dense_ns, lexical=index.rank(question), live=timed)) + b"\n")
            if profile == "counterbalanced-v2":
                for stream in (cache, capture):
                    stream.flush()
                    fsync(stream.fileno())
                if timed:
                    captured_timed += 1
                    publish("timed subsets", completed=captured_timed, total=planned_timed, unit="subsets")
    captures = dict(schema=1, profile=profile, matched=matched, live_stride=live_stride, offered=sorted(queries),
                    cached_sha256=file_hash(cache_path), ranking_sha256=file_hash(capture_path))
    if protected_scope is not None:
        captures["protected_scope"] = protected_scope
    seal(out, "inference.json", captures)
    pins = dict(cached_sha256=captures["cached_sha256"], inference_sha256=file_hash(out / "inference.json"),
                timing_profile=profile, lexical_index_build_ns=lexical_build_ns, dense_index_build_ns=dense_build_ns)
    if planned_timed:
        publish("audit", completed=planned_timed, total=planned_timed, unit="subsets")
    else:
        publish("audit")
    return score_beir_capture(records, queries, qrels, out, out, pins)


def score_beir_capture(records, queries, qrels, source, out, pins, *, check_rankings=False):
    capture = verify_beir_capture(source, pins)
    require(capture is not None and capture["offered"] == sorted(queries),
            "BEIR inference capture differs from the approved offers")
    profile, matched, stride = (capture[key] for key in ("profile", "matched", "live_stride"))
    timing = {name: pins[name] for name in ("lexical_index_build_ns", "dense_index_build_ns")}
    require(all(type(value) is int and value >= 0 for value in timing.values()), "invalid BEIR index timing")
    capture_pins = {name: pins[name] for name in ("cached_sha256", "inference_sha256", "timing_profile")}
    qrels = qrels() if callable(qrels) else qrels
    require(queries.keys() == qrels.keys(), "offline BEIR judgments differ from the sealed offers")
    by_key = {(r["source_id"], r["revision"]): r for r in records}
    policies = beir_arms(profile)
    index = Lexical(records) if check_rankings else None
    runs = {name: [] for name in (*policies, "dense", "bm25", "rrf", "depth_matched", "dense_tail")}
    rows, live = [], []
    with (source / "logits.jsonl").open("rb") as cache, (source / "public-ranking.jsonl").open("rb") as stream:
        for ordinal, (public_line, cache_line, query_id) in enumerate(zip(stream, cache, sorted(queries), strict=True)):
            public, matched_scores = read_json(public_line), read_json(cache_line)
            require(public["query"] == matched_scores["query"] == query_id, "BEIR capture coverage changed")
            pool = [tuple(key) for key in matched_scores["pool"]]
            dense, raw, tail, lengths, cap = (matched_scores[key] for key in
                ("dense", "logits", "tail", "reranker_lengths", "reranker_max_length"))
            question, truth = queries[query_id], qrels[query_id]
            expected = beir_timing_order(policies, ordinal // stride, profile) if stride and ordinal % stride == 0 else []
            require([arm["arm"] for arm in public["live"]] == expected, "BEIR live arms differ from the registered order")
            if index is not None:
                require(len(set(pool)) == len(raw) == len(dense) == len(lengths) == 100 and set(pool) <= by_key.keys()
                        and [tuple(key) for key in public["lexical"]] == index.rank(question)
                        and encode(tail) == encode(index.tail(question, pool)),
                        "BEIR lexical or dense-pool capture differs from the pinned corpus")
            rankings = {}
            paid = {}
            replayed = {}
            for name, (policy, seed) in policies.items():
                replay = rerank(dense, pool, policy, 100, lambda batch: [raw[i] for i in batch], tail=tail, seed=seed)
                rankings[name], paid[name], replayed[name] = replay["ranking"], replay["pairs"], replay
                if policy == "prefix" and replay["pairs"] < 100:
                    tampered = raw[:replay["pairs"]] + [1_000_000.0] * (100 - replay["pairs"])
                    require(rerank(dense, pool, policy, 100, lambda batch: [tampered[i] for i in batch]) == replay,
                            "unpaid scores changed PrefixRisk")
            for measured in public["live"]:
                observed, replay = measured["receipt"], replayed[measured["arm"]]
                conditional = judged_metrics([key[0] for key in observed["ranking"]], truth)
                fields = ("pairs", "target", "incomplete", "positions", "batches")
                matched_path = all(observed[key] == replay[key] for key in fields) and [tuple(key) for key in observed["ranking"]] == replay["ranking"]
                live.append(dict(measured, query=query_id, pairs=observed["pairs"], dense_ns=public["dense_ns"],
                                 completed=not observed["incomplete"],
                                 delivered=conditional if not observed["incomplete"] else judged_metrics([], truth),
                                 conditional=conditional, truncated_pairs=sum(lengths[i] > cap for i in observed["positions"]),
                                 replay_equal=matched_path))
            lexical = [tuple(key) for key in public["lexical"]]
            rankings.update(dense=pool[:10], bm25=lexical[:10], rrf=reciprocal_rank(pool, lexical),
                            depth_matched=rankings[matched], dense_tail=rankings["fixed68"])
            paid.update(depth_matched=paid[matched], dense_tail=paid["fixed68"])
            metrics = {}
            for policy, ranking in rankings.items():
                docs = [key[0] for key in ranking]
                metrics[policy] = judged_metrics(docs, truth) | {"pairs": paid.get(policy, 0)}
                runs[policy].extend(f"{query_id} Q0 {doc} {rank} {len(docs) - rank + 1} {policy}\n"
                                    for rank, doc in enumerate(docs, 1))
            tokens = words(question)
            terms = set(tokens)
            positive_keys = [key for key, grade in truth.items() if grade > 0]
            overlap = max((len(terms & set(words(by_key[key, "1"]["text"]))) / len(terms) for key in positive_keys
                           if (key, "1") in by_key),
                          default=0) if terms else 0
            rows.append(dict(query=query_id, positives=len(positive_keys), lexical_overlap=overlap,
                             pool_recall=judged_metrics([key[0] for key in pool], truth, 100)["recall"],
                             first_relevant=next((i for i, key in enumerate(pool, 1) if truth.get(key[0], 0) > 0), None),
                             length=len(tokens), metrics=metrics, truncated_pairs=sum(length > cap for length in lengths),
                             tied_dense_positions=len(dense) - len(set(dense)), tied_logit_positions=len(raw) - len(set(raw))))
    for name, lines in runs.items():
        (out / f"{name}.trec").write_text("".join(lines), encoding="utf-8")
    metrics_summary = {}
    from .statistics import bootstrap_cluster
    groups = connected_groups(list(queries), ((key, ["q:" + normalize(queries[key]),
                         *("d:" + doc for doc, grade in truth.items() if grade > 0)]) for key, truth in qrels.items()))
    live_arms = defaultdict(dict)
    for row in live:
        live_arms[row["arm"]][row["query"]] = row
    for policy in runs:
        observations = [row["metrics"][policy] for row in rows]
        timed = list(live_arms[policy].values())
        times = [row["dense_ns"] + row["rerank_and_tail_ns"] for row in timed]
        metrics_summary[policy] = {key: sum(row[key] for row in observations) / len(rows)
                                   for key in ("recall", "ndcg", "mrr", "pairs")}
        metrics_summary[policy].update(regressions=sum(
            any(row["metrics"][policy][metric] < row["metrics"]["full100"][metric] for metric in ("recall", "ndcg"))
            for row in rows), p50_live_ns=quantile(times, 0.50) if times else None,
            p95_live_ns=quantile(times, 0.95) if times else None)
        if timed:
            complete = [row for row in timed if row["completed"]]
            metrics_summary[policy].update(live_offers=len(timed), live_completed=len(complete),
                live_replay_mismatches=sum(not row["replay_equal"] for row in timed),
                live_truncated_paid_pairs=sum(row["truncated_pairs"] for row in timed),
                **{f"live_delivered_{metric}": sum(row["delivered"][metric] for row in timed) / len(timed)
                   for metric in ("recall", "ndcg", "mrr")},
                **{f"live_conditional_{metric}": (sum(row["conditional"][metric] for row in complete) / len(complete)
                                                 if complete else None) for metric in ("recall", "ndcg", "mrr")})
        if policy in ("prefix", "probe68") or profile == "counterbalanced-v2" and policy.startswith("random68"):
            intervals = {metric: bootstrap_cluster([
                dict(block=groups[row["query"]], delta=row["metrics"][policy][metric] - row["metrics"]["full100"][metric],
                     weight=1) for row in rows]) for metric in ("recall", "ndcg")}
            metrics_summary[policy]["recall_lower95"] = intervals["recall"]["lower95"]
            metrics_summary[policy]["ndcg_lower95"] = intervals["ndcg"]["lower95"]
            quality = all(value["lower95"] > -0.01 and value["clusters"] > 1 for value in intervals.values())
            full_live = live_arms["full100"]
            require(live_arms[policy].keys() == full_live.keys(), "live BEIR work comparison lost its reference pairing")
            pair_savings = bootstrap_cluster([dict(block=groups[row["query"]], weight=1,
                delta=full_live[row["query"]]["pairs"] - row["pairs"]) for row in timed]) if timed else None
            resource_pass = (pair_savings is not None and pair_savings["clusters"] > 1 and pair_savings["lower95"] > 0
                             and all(row["replay_equal"] and row["completed"] for row in timed + list(full_live.values())))
            metrics_summary[policy].update(quality_margin_passed=quality, measured_pair_savings=bool(resource_pass),
                saved_pairs_per_live_offer=pair_savings["point"] if pair_savings else None,
                saved_pairs_lower95=pair_savings["lower95"] if pair_savings else None,
                efficient_quality_preservation=quality and bool(resource_pass))
            if profile == "counterbalanced-v2":
                # Training exposure and sparse discordance preclude an inferential pass.
                metrics_summary[policy].update(quality_margin_passed=None, measured_pair_savings=None,
                                               efficient_quality_preservation=None, saved_pairs_lower95=None)
                for metric, interval in intervals.items():
                    lo, hi = interval["ci95"]
                    metrics_summary[policy][f"{metric}_lower95"] = interval["lower95"] if hi > lo else None
                if timed:
                    def bounds(values):
                        return [min(values), max(values)]

                    paired = [(full_live[row["query"]], row) for row in timed]
                    metrics_summary[policy]["observed_paired_ranges"] = {
                        "saved_pairs": bounds([ref["pairs"] - row["pairs"] for ref, row in paired]),
                        "saved_rerank_and_tail_ns": bounds([ref["rerank_and_tail_ns"] - row["rerank_and_tail_ns"]
                                                           for ref, row in paired]),
                        **{f"delivered_{metric}_delta": bounds([row["delivered"][metric] - ref["delivered"][metric]
                                                              for ref, row in paired]) for metric in ("recall", "ndcg")}}
    receipt = dict(queries=len(rows), corpus=len(records), unjudged="zero_gain", fixtures=metrics_summary,
                   group_sizes=dict(Counter(Counter(groups.values()).values())),
                   **capture_pins, **timing, live=live, rows=rows, quality_margin=-0.01,
                   no_positive_queries=sum(not row["positives"] for row in rows),
                   pool_recall=sum(row["pool_recall"] for row in rows) / len(rows))
    write_json(out / "receipt.json", receipt)
    return receipt


def hotpot_context(item):
    records, sentence_map = [], {}
    for title, sentences in item["context"]:
        require(title not in sentence_map and all(isinstance(sentence, str) for sentence in sentences),
                "invalid Hotpot context title or sentence")
        text = "".join(sentences)
        record = source(title, digest(text.encode("utf-8")), text, "2018-01-01")
        offset = 0
        sentence_map[title] = []
        for sentence in sentences:
            end = offset + len(sentence)
            sentence_map[title].append(citation(record, offset, end) if end > offset else None)
            offset = end
        records.append(record)
    return records, sentence_map


def hotpot_support(item, sentence_map):
    support = []
    for title, index in item["supporting_facts"]:
        require(title in sentence_map and type(index) is int and 0 <= index < len(sentence_map[title]),
                "Hotpot support sentence is outside its source")
        support.append(sentence_map[title][index])
    require(support and all(support), "unsupported Hotpot gold offsets")
    return support


def hotpot_inputs(item):
    records, sentence_map = hotpot_context(item)
    support = hotpot_support(item, sentence_map)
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


def exact_packing(question, sources, atoms, graph, utilities, count, cap, required, *, packing="per_atom", timeout_ns=15 * NS):
    require(len(atoms) <= 16, "exact packing requires a bounded atom pool")
    render = _wire_renderer(sources, atoms, packing)
    budgets = {"reader": (count, (cap,)), "flan": (flan_count, (384, 640, 1024))}
    results = {name: {str(limit): dict(base_tokens=None, unrestricted_coordinates=0, closed_coordinates=0,
                                     unrestricted_optimum=None, closed_optimum=None) for limit in limits}
               for name, (_, limits) in budgets.items()}
    _, material = render(range(len(atoms)))
    atom_coordinates = len(required & coordinates([dict(span, revision=span["version"]) for span in material]))
    until = perf_counter_ns() + timeout_ns
    tried = 0
    for size in range(len(atoms) + 1):
        for selected in combinations(range(len(atoms)), size):
            if perf_counter_ns() >= until:
                break
            wire, material = render(selected)
            rendered = prompt(question, wire)
            cited = [dict(span, revision=span["version"]) for span in material]
            covered = len(required & coordinates(cited))
            closed = closure(selected, graph) == set(selected)
            utility = sum(utilities[i] for i in selected)
            for name, (token_count, limits) in budgets.items():
                tokens = token_count(rendered)
                candidate = utility, -tokens, tuple(-i for i in selected)
                for limit in limits:
                    row = results[name][str(limit)]
                    if not selected:
                        row["base_tokens"] = tokens
                    if tokens <= limit:
                        for prefix in (("unrestricted", "closed") if closed else ("unrestricted",)):
                            coverage, optimum = f"{prefix}_coordinates", f"{prefix}_optimum"
                            row[coverage] = max(row[coverage], covered)
                            if row[optimum] is None or candidate > row[optimum]:
                                row[optimum] = candidate
            tried += 1
        else:
            continue
        break
    return dict(exhaustive=tried == 1 << len(atoms), subsets=tried, planned_subsets=1 << len(atoms),
                atom_coordinates=atom_coordinates, reader=results["reader"][str(cap)], flan=results["flan"])


def capture_verifier(case, serving, caps, *, question, records):
    candidates = case["candidates"]
    require(1 <= len(candidates) <= 2, "verifier mechanism needs one or two fixed proposals")
    runs = {}
    for name, chosen, recheck in (("ordinary", candidates, False), ("incumbent", candidates[:1], False),
                                  ("recheck", candidates, True), ("sham", candidates, True)):
        start = perf_counter_ns()
        final, receipt = serving.confirm(question, chosen, records, {"recheck": recheck}, caps, case.get("diagnostic_tape", []))
        elapsed = perf_counter_ns() - start
        if name == "sham":
            final = runs["ordinary"]["artifact"]
        require(final is None or final in chosen, "confirmation released a proposal outside its offered candidates")
        runs[name] = dict(artifact=final, confirmation=receipt, elapsed_ns=elapsed)
    return runs


def score_verifier(candidates, capture, labels):
    require(capture.keys() == {"ordinary", "incumbent", "recheck", "sham"}
            and 1 <= len(candidates) == len(labels) <= 2 and all(type(value) is bool for value in labels),
            "verifier mechanism needs independently labeled proposals")
    require(len(candidates) == 1 or candidates[0] != candidates[1] or labels[0] == labels[1],
            "identical proposals have conflicting labels")
    runs = {}
    for name, row in capture.items():
        final = row["artifact"]
        final_correct = labels[candidates.index(final)] if final is not None else None
        runs[name] = dict(row, incumbent_correct=labels[0], final_correct=final_correct,
                          transition=f"{'correct' if labels[0] else 'faulty'}_to_"
                                     f"{'unpublished' if final_correct is None else 'correct' if final_correct else 'wrong'}")
    return runs


def verifier_case(case, serving, caps, out, *, question, records, labels):
    """Run the known controlled perturbations and score after capturing their work."""
    capture = capture_verifier(case, serving, caps, question=question, records=records)
    runs = score_verifier(case["candidates"], capture, labels)
    if out:
        write_json(out, runs)
    return runs


def evidence_outcome(terminal, item, sentences, support, diagnostic, *, packing):
    attempt, = terminal["attempts"]
    required = coordinates(support)
    packed = required & coordinates(attempt.get("packed_records", ()))
    retrieved_ids = {tuple(ref) for ref in attempt.get("ranking", ())}
    retrieved = required & coordinates(span for span in support if (span["source_id"], span["revision"]) in retrieved_ids)
    payload = read_json(terminal["artifact"]) if terminal["artifact"] is not None else None
    cited = coordinates(payload["citations"]) if payload else set()
    supports = {(title, i) for title, spans in sentences.items() for i, span in enumerate(spans)
                if span is not None and coordinates([span]) <= cited}
    answer = payload["answer"] if payload else ""
    metrics = hotpot_metrics(answer, supports, item)
    candidate_correct = [bool(hotpot_metrics(row["answer"], set(), item)["em"])
                         for row in attempt.get("candidates", ()) if row["answer"] != "UNKNOWN"]
    correct = bool(payload and metrics["em"])
    success = correct and required <= cited
    unrestricted = closed = None
    if diagnostic:
        for prefix in ("unrestricted", "closed"):
            value = diagnostic["reader"][f"{prefix}_coordinates"]
            if diagnostic["exhaustive"] or value == len(required):
                if prefix == "unrestricted":
                    unrestricted = value
                else:
                    closed = value
    feasible = unrestricted if packing == "sentence" else closed
    status = attempt.get("packing", {}).get("status")
    if success:
        category = "strict_success"
    elif status == "base_prompt_overflow":
        category = "base_overflow"
    elif retrieved != required:
        category = "retrieval_omission"
    elif packed != required:
        if not diagnostic or diagnostic["atom_coordinates"] < len(required):
            category = "atom_omission"
        elif feasible is None or unrestricted is None:
            category = "exact_unresolved"
        elif unrestricted < len(required):
            category = "cap_infeasible"
        elif feasible < len(required):
            category = "graph_restriction"
        else:
            category = "heuristic_miss"
    elif correct:
        category = "uncited_correct"
    elif not payload and any(candidate_correct):
        category = "unreleased_correct"
    else:
        category = "wrong_answer" if payload or candidate_correct else "no_reader_answer"
    selected = attempt.get("packing", {}).get("selected", ())
    utility = attempt.get("packing", {}).get("utility", ())
    optimum = diagnostic["reader"]["unrestricted_optimum" if packing == "sentence" else "closed_optimum"] if diagnostic else None
    greedy_utility = sum(utility[key] for key in selected)
    return dict(answer=answer, supports=sorted(supports), metrics=metrics, required_coordinates=len(required),
                retrieved_coordinates=len(retrieved), unrestricted_coordinates=unrestricted, closed_coordinates=closed,
                packed_coordinates=len(packed), cited_coordinates=len(required & cited),
                reader_correct=any(candidate_correct), published=payload is not None, published_correct=correct,
                strict_success=success, category=category, prompt_tokens=attempt.get("packing", {}).get("tokens", 0),
                greedy_utility=greedy_utility, optimal_utility=optimum[0] if optimum and diagnostic["exhaustive"] else None)


HOTPOT_PACKERS = ("closure", "sentence", "coalesced")


def hotpot_serving_id(key):
    return digest(encode(["hotpot-public-v1", key]))


def hotpot_grid(census):
    return dict(schema=1, source_sha256=census["raw_sha256"], cells=[
        [hotpot_serving_id(key), track, packing] for key in census["offered"] for track in ("native", "expanded")
        for packing in HOTPOT_PACKERS])


def hotpot_cohort(raw_bytes, *, count, external, panel_ids, protected_panel=None, reserved_groups=None):
    source_sha = digest(raw_bytes)
    require(protected_panel is None or source_sha == protected_panel["source_sha256"], "HotpotQA release changed after authorization")
    raw_rows = read_json(raw_bytes)
    scoped = panel_ids is not None
    external = set(external)
    panel_ids = set(panel_ids) if scoped else None
    require(len({row["_id"] for row in raw_rows}) == len(raw_rows), "duplicate Hotpot question ID")
    by_id, expansion, census = {}, {}, Counter()
    for item in raw_rows:
        try:
            records, sentences = hotpot_context(item)
        except (KeyError, TypeError, ValueError, IndexError):
            census["malformed_context"] += 1
            continue
        key = item["_id"]
        if {key, *(record["source_id"] for record in records)}.intersection(external):
            census["prior_exposure"] += 1
            continue
        for record in records:
            previous = expansion.get(record["source_id"])
            if previous and previous["revision"] != record["revision"]:
                census["conflicting_expansion_occurrences"] += 1
            if previous is None or record["revision"] < previous["revision"]:
                expansion[record["source_id"]] = record
        support = None
        if not scoped:
            try:
                support = hotpot_support(item, sentences)
            except (KeyError, TypeError, ValueError, IndexError):
                census["malformed_offsets"] += 1
                continue
        by_id[key] = item, records, sentences, support
    groups = connected_groups(list(by_id), ((key, ["p:" + normalize(item["question"]),
                              *("t:" + record["source_id"] for record in records)])
                             for key, (item, records, _, _) in by_id.items()))
    if protected_panel is not None:
        require(reserved_groups is None, "HotpotQA got two family assignments")
        reserved_groups = protected_panel["locked_groups"]
    if reserved_groups is not None:
        require(panel_ids is not None and panel_ids == reserved_groups.keys(), "HotpotQA approved family assignment differs")
        groups.update(reserved_groups)
    ordered = sorted(by_id, key=lambda key: (digest(encode([17, groups[key], key])), key))
    if panel_ids is not None:
        require(panel_ids <= by_id.keys(), "development Hotpot panel contains an ineligible question")
        ordered = [key for key in ordered if key in panel_ids]
    selected = ordered[:count]
    require(len(selected) == count, "Hotpot eligible cohort smaller than registered count")
    census["eligible"] = len(ordered)
    census["independent_groups_selected"] = len({groups[key] for key in selected})
    return by_id, expansion, dict(counts=dict(census), grouped=groups, offered=selected, raw_sha256=source_sha,
                                  external_registry_supplied=bool(external) or protected_panel is not None)


def hotpot_tracks(records, key, expansion, expansion_count=300):
    contextual = {(row["source_id"], row["revision"]): row for row in records}
    extras = sorted(expansion, key=lambda title: digest(encode([17, key, title])))
    titles = {row["source_id"] for row in records}
    expanded = contextual | {(title, expansion[title]["revision"]): expansion[title]
                              for title in extras[:expansion_count] if title not in titles}
    return (("native", contextual, "native_dense"), ("expanded", expanded, "prefix"))


def hotpot_cell(demand, track, policy, packing, corpus):
    require(track == "native" or len(corpus) >= 100, "Hotpot expansion needs 100 distinct public documents")
    arm = ARMS["C"] | {"retrieval": policy, "packing": packing}
    return dict(demands=[demand], events=[], arm=arm, caps=LIMITS, corpus_sha256=digest(encode(corpus)))


def hotpot_panel(raw, out, serving, *, count=200, external=(), exact_limit=10, expansion_count=300,
                 panel_ids=None, exact_panel_ns=None, protected_panel=None, reserved_groups=None):
    """Keep the native distractor corpus and blind expansion as distinct tracks."""
    from .split_progress import publish

    out.mkdir(parents=True)
    trace_root = out / "traces"
    trace_root.mkdir()
    by_id, expansion, census = hotpot_cohort(Path(raw).read_bytes(), count=count, external=external,
                                            panel_ids=panel_ids, protected_panel=protected_panel, reserved_groups=reserved_groups)
    write_json(out / "census.json", census)
    scoped = panel_ids is not None
    selected, groups = census["offered"], census["grouped"]
    methods = HOTPOT_PACKERS
    predictions = {(track, packing): {"answer": {}, "sp": {}}
                   for track in ("native", "expanded") for packing in methods}
    def capture(key, demand, track, policy, packing, corpus):
        public = list(corpus.values())
        spec = hotpot_cell(demand, track, policy, packing, public)
        trace = run_trace(public, spec["demands"], [], serving.attempt, spec["arm"], LIMITS, drain=False, ready_delay_ns=0)
        audit = audit_trace(trace, spec["demands"], [], spec["arm"], LIMITS)
        audit_inference(trace, spec, public)
        filename = digest(encode([key, track, packing])) + ".json"
        seal(trace_root, filename, dict(inputs=spec, trace=trace, audit=audit))
        return trace["rows"][0], filename

    captured = {}
    if scoped:
        seal(out, "public-grid.json", hotpot_grid(census))
        group_remaining = Counter(groups[key] for key in selected)
        completed = 0
        publish("transfer", completed=0, total=len(group_remaining), unit="groups")
        for ordinal, key in enumerate(selected, 1):
            item, records, _, _ = by_id[key]
            demand = dict(id=hotpot_serving_id(key), question=item["question"], arrival=0, deadline=24 * 3600 * NS)
            print(f"Progress {ordinal}/{count} {demand['id']}", flush=True)
            for track, corpus, policy in hotpot_tracks(records, key, expansion, expansion_count):
                for packing in methods:
                    _, filename = capture(key, demand, track, policy, packing, corpus)
                    captured[key, track, packing] = filename, file_hash(trace_root / filename)
            group_remaining[groups[key]] -= 1
            if group_remaining[groups[key]] == 0:
                completed += 1
                publish("transfer", completed=completed, total=len(group_remaining), unit="groups")
        publish("audit", completed=completed, total=len(group_remaining), unit="groups")

    results = []
    for ordinal, key in enumerate(selected, 1):
        exact_spent = 0
        item, records, sentences, support = by_id[key]
        if scoped:
            support = hotpot_support(item, sentences)
        else:
            print(f"Progress {ordinal}/{count} {key}", flush=True)
        question = item["question"]
        demand = dict(id=key, question=question, arrival=0, deadline=24 * 3600 * NS)
        required = coordinates(support)
        for track, corpus, policy in hotpot_tracks(records, key, expansion, expansion_count):
            observed, diagnostics = {}, {}
            for packing in methods:
                if scoped:
                    filename, pin = captured[key, track, packing]
                    raw_trace = (trace_root / filename).read_bytes()
                    require(digest(raw_trace) == pin, "sealed HotpotQA capture changed before scoring")
                    terminal, = read_json(raw_trace)["trace"]["rows"]
                else:
                    terminal, filename = capture(key, demand, track, policy, packing, corpus)
                attempt, = terminal["attempts"]
                ranking = tuple(tuple(ref) for ref in attempt.get("ranking", ()))
                if ranking and ranking not in diagnostics:
                    exact_started = perf_counter_ns()
                    sources = [Source(f"S{i}", ref[0], ref[1], corpus[ref]["text"]) for i, ref in enumerate(ranking)]
                    atoms = atomize(sources)[:exact_limit]
                    graph, utilities = graph_for(sources, atoms), utility_scores(question, sources, atoms)
                    diagnostics[ranking] = {layout: exact_packing(question, sources, atoms, graph, utilities, serving.count,
                         LIMITS["prompt_tokens"], required, packing=layout,
                         timeout_ns=max(0, exact_panel_ns - exact_spent - (perf_counter_ns() - exact_started))
                         if exact_panel_ns is not None else 15 * NS)
                         for layout in ("per_atom", "coalesced", "shared_metadata")}
                    exact_spent += perf_counter_ns() - exact_started
                layouts = diagnostics.get(ranking, {})
                result = evidence_outcome(terminal, item, sentences, support,
                                          layouts.get("coalesced" if packing == "coalesced" else "per_atom"), packing=packing)
                observed[packing] = dict(result, trace=filename, trace_sha256=file_hash(trace_root / filename), diagnostics=layouts)
                predictions[track, packing]["answer"][key] = result["answer"]
                predictions[track, packing]["sp"][key] = result["supports"]
            result = dict(id=key, group=groups[key], track=track, arms=observed)
            if exact_panel_ns is not None:
                result["cumulative_diagnostic_ns"] = exact_spent
            results.append(result)
    prediction_hashes = {}
    for (track, packing), value in predictions.items():
        name = track if packing == "closure" else f"{track}.{packing}"
        filename = f"{name}.predictions.json"
        write_json(out / filename, value)
        prediction_hashes[filename] = file_hash(out / filename)
    write_json(out / "gold-subset.json", [by_id[key][0] for key in selected])
    results_summary = defaultdict(dict)
    for track, packing in predictions:
        arms = [row["arms"][packing] for row in results if row["track"] == track]
        results_summary[track][packing] = dict(
            {metric: sum(arm["metrics"][metric] for arm in arms) / count for metric in arms[0]["metrics"]},
            strict_successes=sum(arm["strict_success"] for arm in arms), categories=dict(Counter(arm["category"] for arm in arms)))
    receipt = dict(offered=count, metrics={track: arms["closure"] for track, arms in results_summary.items()},
                   packing_metrics=dict(results_summary), rows=results,
                   gold_sha256=file_hash(out / "gold-subset.json"), census_sha256=file_hash(out / "census.json"),
                   prediction_hashes=prediction_hashes,
                   coverage_reason=None if external or protected_panel is not None else "upstream Hotpot exposure registry unavailable")
    if scoped:
        receipt["public_grid_sha256"] = file_hash(out / "public-grid.json")
    write_json(out / "receipt.json", receipt)
    return receipt


def controlled_correction_cases(prepared, count):
    public_path, truth_path = (prepared / f"development.{kind}.json" for kind in ("public", "truth"))
    cases = read_json(public_path.read_bytes())["units"]
    label = wiki_labels(truth_path)
    deduplicated = {case["group"]: case for case in sorted(cases, key=lambda item: digest(encode(item["id"])), reverse=True)}
    controlled = list(deduplicated.values())[:count]
    require(count > 0 and controlled, "controlled correction needs development lineages")
    results = []
    for unit in controlled:
        initial, edit = unit["initial"], unit["edit"]
        gold_demand = {"lineage": unit["id"]}
        before, after = (label(gold_demand, {unit["id"]: record}, {}) for record in (initial, edit))
        require(all(len(item["aliases"]) == 1 and item["support_sets"] == [[citation(record)]]
                    for item, record in ((before, initial), (after, edit))), "controlled fact differs from separate gold")
        claim = initial["text"]
        cut = claim.index(" | ") + len(" | ")
        supporting = [citation(initial, 0, cut), citation(initial, cut)]
        alternative = source(f"controlled-support:{initial['source_id']}", initial["revision"], claim, initial["effective_at"])
        records = {(record["source_id"], record["revision"]): record for record in (initial, alternative)}
        correct = dict(request=unit["id"], frontier=0, answer=before["aliases"][0], claims=[claim], citations=supporting)
        variants = dict(wrong_answer=correct | {"answer": after["aliases"][0]},
                        wrong_version=correct | {"citations": [citation(edit)]},
                        missing_support=correct | {"citations": supporting[1:]},
                        contradicted=correct | {"claims": [edit["text"]]},
                        correct_alternative=correct | {"citations": [citation(alternative)]})
        offers = [dict(id=unit["id"], group=unit["group"], track="controlled", perturbation=name,
                       candidates=[modified, correct], diagnostic_tape=[False], proposal_labels=[name == "correct_alternative", True])
                  for name, modified in variants.items()]
        results.append((unit["question"], records, offers))
    return results


def correction_panel(prepared, out, serving, *, count=200, reviewed_natural=None):
    out.mkdir(parents=True)
    public_path, truth_path = (prepared / f"development.{kind}.json" for kind in ("public", "truth"))
    controlled = controlled_correction_cases(prepared, count)
    natural, judgments, review_scope = reviewed_natural if reviewed_natural else ([], None, None)
    timed_directory = out / "timed-traces"
    natural_directory = out / "natural-captures"
    if reviewed_natural:
        require(natural and len({case["deadline_ns"] for case in natural}) == 1, "B06 review needs a nonempty roster with one deadline")
        timed_directory.mkdir()
        natural_directory.mkdir()
        seal(out, "natural-public.json", dict(schema=1, cases=natural))
        require(file_hash(out / "natural-public.json") == review_scope["public_sha256"],
                "B06 public roster differs from the approved bytes")
        seal(out, "natural-plan.json", dict(schema=1, review=review_scope, offered=[case["id"] for case in natural]))
    planned = len(controlled) + len(natural)
    rows = []
    confirm_caps = {key: LIMITS[key] for key in ("work", "applications", "verifications", "primitives", "bytes")}
    for i, (question, records, offers) in enumerate(controlled, 1):
        print(f"Progress {i}/{planned} {offers[0]['id']}", flush=True)
        for case in offers:
            runs = verifier_case(case, serving, confirm_caps, None, question=question, records=records,
                                 labels=case["proposal_labels"])
            rows.append(dict(case, runs=runs))
    natural_captures = {}
    for i, case in enumerate(natural, len(controlled) + 1):
        print(f"Progress {i}/{planned} {case['id']}", flush=True)
        records = {(row["source_id"], row["revision"]): row for row in case["records"]}
        require(len(records) == len(case["records"]) and case["group"], "duplicate natural evidence or missing group")
        for record in records.values():
            validate_source(record)
        result = capture_verifier(case, serving, confirm_caps, question=case["question"], records=records)
        timed = timed_correction(case, serving, list(records.values()), timed_directory)
        capture = digest(encode(case["id"])) + ".json"
        seal(natural_directory, capture, dict(case=case["id"], candidates_sha256=digest(encode(case["candidates"])),
                                              runs=result, timed=timed))
        natural_captures[capture] = file_hash(natural_directory / capture)
    scope = {}
    if reviewed_natural:
        plan_sha = file_hash(out / "natural-plan.json")
        seal(out, "natural-inference.json", dict(schema=1, plan_sha256=plan_sha, captures=natural_captures))
        scope = dict(natural_inference_sha256=file_hash(out / "natural-inference.json"))
        truth = judgments()
        require(file_hash(out / "natural-plan.json") == plan_sha
                and file_hash(out / "natural-inference.json") == scope["natural_inference_sha256"],
                "B06 natural inference seal changed")
        seal(out, "natural-judgments.json", dict(schema=1, public_sha256=review_scope["public_sha256"], cases=truth))
        require(file_hash(out / "natural-judgments.json") == review_scope["truth_sha256"],
                "B06 sealed judgments differ from the approved bytes")
        for case in natural:
            id = case["id"]
            filename = digest(encode(id)) + ".json"
            raw = (natural_directory / filename).read_bytes()
            require(digest(raw) == natural_captures[filename], "sealed B06 confirmation capture changed")
            captured = read_json(raw)
            labels = truth[id]["correct"]
            candidates = case["candidates"]
            label_map = {encode(item): correct for item, correct in zip(candidates, labels, strict=True)}
            runs = score_verifier(candidates, captured["runs"], labels)
            timed = []
            for item in captured["timed"]:
                raw_trace = (timed_directory / item["trace"]).read_bytes()
                require(digest(raw_trace) == item["sha256"], "sealed timed B06 trace changed")
                timed.append(item | timed_decision(read_json(raw_trace)["trace"], label_map))
            rows.append(dict(id=id, group=case["group"], track="natural", perturbation="natural",
                             candidates=candidates, proposal_labels=labels, diagnostic_tape=[], runs=runs, timed=timed))
    by_track = {track: confirmation_totals([row for row in rows if row["track"] == track], reviewed=bool(scope))
                for track in sorted({row["track"] for row in rows})}
    natural_rows = [row for row in rows if row["track"] == "natural"]
    natural_groups = len({row["group"] for row in natural_rows})
    frame = (review_scope or {}).get("independence")
    if frame:
        natural_groups = frame["independent_groups"]
    pending = sum(item["needs_adjudication"] for row in natural_rows for item in row["timed"])
    coverage = []
    if natural_rows and not frame:
        coverage.append("B06 group labels lack an independent exposure frame")
    if frame and frame["pending"]:
        coverage.append("B06 packet still has pending judgments")
    if natural_groups < 200:
        coverage.append(f"B06 has {natural_groups}/200 independent blinded natural proposal groups")
    if pending:
        coverage.append(f"{pending} timed B06 offers contain independently unreviewed outputs")
    receipt = dict(cases=len(rows), natural_cases=len(natural_rows), natural_groups=natural_groups,
                   coverage_reason=" / ".join(coverage) if coverage else None,
                   controlled_public_sha256=file_hash(public_path), controlled_truth_sha256=file_hash(truth_path),
                   natural_input_sha256=review_scope["import_sha256"] if scope else None,
                   totals=confirmation_totals(rows, reviewed=bool(scope)), by_track=by_track, rows=rows, **scope)
    write_json(out / "receipt.json", receipt)
    return receipt


def audit_controlled_correction(prepared, directory, count):
    receipt = read_json((directory / "receipt.json").read_bytes())
    require(receipt["natural_cases"] == receipt["natural_groups"] == 0 and receipt["natural_input_sha256"] is None
            and receipt["controlled_public_sha256"] == file_hash(prepared / "development.public.json")
            and receipt["controlled_truth_sha256"] == file_hash(prepared / "development.truth.json"),
            "B06 controlled replay differs from the exposed inputs or review scope")
    expected = [case for _, _, cases in controlled_correction_cases(prepared, count) for case in cases]
    rows = receipt["rows"]
    require(receipt["cases"] == len(rows) == len(expected) == 5 * count, "B06 controlled offer denominator differs")
    for offer, saved in zip(expected, rows, strict=True):
        capture = {arm: {key: row[key] for key in ("artifact", "confirmation", "elapsed_ns")}
                   for arm, row in saved["runs"].items()}
        require(capture["incumbent"]["artifact"] in (None, offer["candidates"][0])
                and capture["sham"]["artifact"] == capture["ordinary"]["artifact"]
                and saved == dict(offer, runs=score_verifier(offer["candidates"], capture, offer["proposal_labels"])),
                "B06 proposal, response or outcome differs from independent replay")
    totals = confirmation_totals(rows)
    require(receipt["totals"] == totals and receipt["by_track"] == {"controlled": totals},
            "B06 aggregate differs from the recomputed outcomes")
    return receipt


def timed_correction(case, serving, records, directory):
    identity = case["id"]
    demand = dict(id=identity, group=case["group"], question=case["question"], arrival=0, deadline=case["deadline_ns"])
    seal(directory, digest(encode(identity)) + ".public.json", records)
    outcomes = []
    for name, recheck in (("ordinary", False), ("recheck", True)):
        arm = ARMS["B"] | {"retrieval": "native_dense", "recheck": recheck}
        spec = dict(demands=[demand], events=[], caps=LIMITS, arm=arm, corpus_sha256=digest(encode(records)))
        serving.prepare_cell(records)
        trace = run_trace(records, spec["demands"], [], serving.attempt, arm, LIMITS, drain=False)
        audit = audit_trace(trace, spec["demands"], [], arm, LIMITS)
        audit_inference(trace, spec, records)
        filename = digest(encode([identity, name])) + ".json"
        seal(directory, filename, dict(inputs=spec, trace=trace, audit=audit))
        outcomes.append(dict(arm=name, trace=filename, sha256=file_hash(directory / filename)))
    return outcomes


def timed_decision(trace, labels):
    terminal, = trace["rows"]
    candidates = terminal["attempts"][0].get("candidates", []) if terminal["attempts"] else []
    initial = labels.get(encode(candidates[0])) if candidates else None
    published = terminal["artifact"] is not None
    final = labels.get(terminal["artifact"].encode("utf-8")) if published else None
    return dict(elapsed_ns=terminal["terminal_at"], outcome=terminal["outcome"], used=terminal["used"], published=published,
                initial_correct=initial, final_correct=final,
                needs_adjudication=(bool(candidates) and initial is None) or (published and final is None))


def verify_reviewed_correction(directory, receipt):
    raw = (directory / "natural-inference.json").read_bytes()
    inference = read_json(raw)
    plan_raw = (directory / "natural-plan.json").read_bytes()
    plan = read_json(plan_raw)
    review = plan["review"]
    rows = [row for row in receipt["rows"] if row["track"] == "natural"]
    if "independence" in review:
        frame = review["independence"]
        require(receipt["natural_groups"] == frame["independent_groups"] <= len({row["group"] for row in rows})
                and (receipt["coverage_reason"] or not (frame["pending"] or frame["missing_groups"])),
                "B06 independent group coverage changed")
    public_raw = (directory / "natural-public.json").read_bytes()
    score_raw = (directory / "natural-judgments.json").read_bytes()
    public = read_json(public_raw)
    judgments = read_json(score_raw)
    require(digest(raw) == receipt["natural_inference_sha256"] and inference["plan_sha256"] == digest(plan_raw)
            and inference["schema"] == plan["schema"] == 1
            and plan["offered"] == [row["id"] for row in rows]
            and receipt["natural_cases"] == len(rows) == len(set(plan["offered"]))
            and review["import_sha256"] == receipt["natural_input_sha256"]
            and digest(public_raw) == review["public_sha256"] and digest(score_raw) == review["truth_sha256"]
            and [case["id"] for case in public["cases"]] == plan["offered"]
            and judgments["cases"].keys() == set(plan["offered"]),
            "B06 natural inference scope changed")
    filenames = {digest(encode(row["id"])) + ".json": (row, case)
                 for row, case in zip(rows, public["cases"], strict=True)}
    require(inference["captures"].keys() == filenames.keys(), "B06 natural inference capture coverage differs")
    for filename, (row, case) in filenames.items():
        captured = (directory / "natural-captures" / filename).read_bytes()
        require(digest(captured) == inference["captures"][filename], "B06 natural inference capture changed")
        saved = read_json(captured)
        require(saved["case"] == row["id"] and row["group"] == case["group"]
                and row["candidates"] == case["candidates"] and row["proposal_labels"] == judgments["cases"][row["id"]]["correct"]
                and saved["candidates_sha256"] == digest(encode(row["candidates"]))
                and score_verifier(row["candidates"], saved["runs"], row["proposal_labels"]) == row["runs"]
                and saved["timed"] == [{key: item[key] for key in ("arm", "trace", "sha256")} for item in row["timed"]],
                "B06 natural result differs from its fixed proposal or timed capture")


def confirmation_totals(rows, *, reviewed=False):
    totals = {}
    for arm in ("ordinary", "incumbent", "recheck", "sham"):
        result = [row["runs"][arm] for row in rows]
        transitions = Counter(row["transition"] for row in result)
        correct = sum(row["incumbent_correct"] for row in result)
        resources = Counter()
        for row in result:
            resources.update(row["confirmation"]["used"])
        nli, faults, confusion = [], Counter(), Counter()
        for case, run in zip(rows, result, strict=True):
            if run["final_correct"] is False:
                faults[case["perturbation"]] += 1
            for event in run["confirmation"]["observations"]:
                if event["final"] and event["obligation"] == "joint_entailment":
                    target = case["proposal_labels"][event["candidate"]]
                    prediction = event["passed"]
                    confusion[("true_" if target == prediction else "false_") + ("positive" if prediction else "negative")] += 1
                    nli.append((min(event["probabilities"]), target))
        curve = []
        for threshold in (0, 0.25, 0.5, 0.75, 1):
            accepted = [target for score, target in nli if score >= threshold]
            curve.append(dict(threshold=threshold, evaluated=len(nli), accepted=len(accepted),
                              risk=1 - sum(accepted) / len(accepted) if accepted else None))
        repairs = transitions["faulty_to_correct"]
        totals[arm] = dict(transitions=dict(transitions), offered=len(rows), correct_starts=correct, faulty_starts=len(result) - correct,
                           harm=transitions["correct_to_wrong"] / correct if correct else None,
                           repair=repairs / (len(result) - correct) if correct < len(result) else None,
                           correct_publications=sum(row["final_correct"] is True for row in result),
                           wrong_publications=sum(row["final_correct"] is False for row in result),
                           elapsed_ns=sum(row["elapsed_ns"] for row in result), false_approvals_by_perturbation=dict(faults),
                           semantic_confusion=dict(confusion), threshold_risk=curve, used=dict(resources),
                           work_per_repair=resources["work"] / repairs if repairs else None)
        if reviewed:
            item = totals[arm]
            publications = item["correct_publications"] + item["wrong_publications"]
            item.update(refusals=len(result) - publications,
                        precision=item["correct_publications"] / publications if publications else None)
    return totals
